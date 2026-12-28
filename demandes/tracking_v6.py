"""
Contrat serveur AM 1.0 (Avenant technique RC3 Tracking V1.0 — TR-02, TR-03, TR-06, TR-09, TR-10) :
- Empreinte canonique de payload pour détecter les conflits d'idempotence (409 Conflict).
- Génération d'identifiants opaques avec namespace sans PK brute (`request_id`, `event_id`).
- Construction du bloc `tracking_event` conforme à F1_Datalayer.schema.json (sans PII).
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.conf import settings
from django.utils import timezone


def generate_opaque_request_id(namespace: str) -> str:
    """Ex. `req_dem_<16hex>` ou `req_lead_<16hex>` — sans exposer la PK séquentielle."""
    ns = re.sub(r"[^a-z0-9_]+", "", str(namespace or "obj").lower())[:16] or "obj"
    return f"req_{ns}_{uuid.uuid4().hex[:16]}"


def generate_event_id() -> str:
    """Identifiant UUID stable côté serveur pour déduplication navigateur/CAPI."""
    return f"evt_{uuid.uuid4().hex}"


def _strip_accents(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def sanitize_tracking_slug(value: str | None, max_len: int = 64) -> str | None:
    if not value:
        return None
    cleaned = _strip_accents(str(value)).lower().strip()
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", cleaned).strip("_")
    cleaned = cleaned[:max_len]
    return cleaned or None


def normalize_segment_code(raw_segment: str | None) -> str:
    val = str(raw_segment or "").strip().lower()
    if val in ("entreprise", "pro", "business", "b2b"):
        return "b2b"
    return "b2c"


def resolve_service_code(raw_service: str | None, segment_code: str, formula_code: str | None) -> str:
    norm = _strip_accents(str(raw_service or "")).lower().strip()
    if norm == "abonnement" or "abonnement" in norm:
        return "abonnement"
    if norm == "menage_standard" or "menage standard" in norm:
        return "abonnement" if formula_code == "abonnement" else "menage_standard"
    if norm == "grand_menage" or "grand menage" in norm:
        return "grand_menage"
    if norm == "fin_chantier_b2b" or ("fin de chantier" in norm and segment_code == "b2b"):
        return "fin_chantier_b2b"
    if norm == "fin_chantier_b2c" or "fin de chantier" in norm or "fin-de-chantier" in norm:
        return "fin_chantier_b2b" if segment_code == "b2b" else "fin_chantier_b2c"
    if norm == "airbnb_conciergerie" or ("airbnb" in norm and segment_code == "b2b"):
        return "airbnb_conciergerie"
    if norm == "airbnb_hote" or "airbnb" in norm:
        return "airbnb_conciergerie" if segment_code == "b2b" else "airbnb_hote"
    if norm == "post_sinistre_b2b" or (("sinistre" in norm or "urgence" in norm) and segment_code == "b2b"):
        return "post_sinistre_b2b"
    if norm == "post_sinistre_b2c" or "sinistre" in norm or "urgence" in norm:
        return "post_sinistre_b2b" if segment_code == "b2b" else "post_sinistre_b2c"
    if norm == "menage_bureaux" or "bureaux" in norm:
        return "menage_bureaux"
    if (
        norm == "gestion_rh"
        or "gestion rh" in norm
        or "placement" in norm
        or "personnel de menage dedie" in norm
        or "personnel dedie" in norm
    ):
        return "gestion_rh"
    if (
        norm == "gestion_360"
        or "360" in norm
        or "nettoyage cle en main" in norm
        or "cle en main" in norm
    ):
        return "gestion_360"
    return "contact_commercial"


def infer_lead_type(service_code: str, formula_code: str | None) -> str:
    if service_code == "abonnement" or formula_code == "abonnement":
        return "subscription_request"
    if service_code in {
        "fin_chantier_b2c",
        "fin_chantier_b2b",
        "post_sinistre_b2c",
        "post_sinistre_b2b",
        "gestion_rh",
        "gestion_360",
    }:
        return "quote_request"
    if service_code in {"contact_commercial", "airbnb_conciergerie"}:
        return "commercial_contact"
    return "booking_request"


def _normalize_hash_value(val):
    if val is None:
        return ""
    if isinstance(val, (int, float, Decimal)):
        return str(val)
    if isinstance(val, dict):
        return {str(k): _normalize_hash_value(v) for k, v in sorted(val.items())}
    if isinstance(val, list):
        return [_normalize_hash_value(v) for v in val]
    return str(val).strip()


def compute_idempotency_payload_hash(payload: dict, kind: str) -> str:
    """
    Calcule un hash SHA-256 déterministe du contenu métier logique soumis afin de détecter
    toute réutilisation d'une Idempotency-Key avec un contenu incompatible (409 Conflict).
    """
    data = payload if isinstance(payload, dict) else {}
    if kind == "demande":
        fd = data.get("formulaire_data") if isinstance(data.get("formulaire_data"), dict) else {}
        canonical = {
            "kind": "demande",
            "service": _normalize_hash_value(data.get("service")),
            "segment": _normalize_hash_value(data.get("audience") or data.get("segment")),
            "frequency": _normalize_hash_value(data.get("frequency")),
            "date_intervention": _normalize_hash_value(data.get("date_intervention")),
            "heure_intervention": _normalize_hash_value(data.get("heure_intervention")),
            "client_phone": _normalize_hash_value(data.get("client_phone")),
            "client_nom": _normalize_hash_value(data.get("client_nom")),
            "client_ville": _normalize_hash_value(data.get("client_ville")),
            "client_quartier": _normalize_hash_value(data.get("client_quartier")),
            "prix": _normalize_hash_value(data.get("prix")),
            "promo_code": _normalize_hash_value(data.get("promo_code")),
            "zone_id": _normalize_hash_value(fd.get("zone_id")),
            "people": _normalize_hash_value(fd.get("people")),
            "hours": _normalize_hash_value(fd.get("hours")),
        }
    else:
        canonical = {
            "kind": "lead",
            "segment": _normalize_hash_value(data.get("segment")),
            "channel": _normalize_hash_value(data.get("channel")),
            "entity_name": _normalize_hash_value(data.get("entity_name")),
            "contact_name": _normalize_hash_value(data.get("contact_name")),
            "phone": _normalize_hash_value(data.get("phone")),
            "email": _normalize_hash_value(data.get("email")),
            "city": _normalize_hash_value(data.get("city")),
            "service": _normalize_hash_value(data.get("service")),
            "booking_reference": _normalize_hash_value(data.get("booking_reference")),
            "notes": _normalize_hash_value(data.get("notes")),
        }

    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _get_tracking_environment() -> str:
    env = str(getattr(settings, "TRACKING_ENVIRONMENT", "") or "").strip().lower()
    if env == "production":
        return "production"
    return "test"


def build_demande_tracking_event(demande) -> dict | None:
    """Construit le bloc `tracking_event` conforme à F1_Datalayer.schema.json (sans PII)."""
    if not demande or not getattr(demande, "event_id", None) or not getattr(demande, "request_id", None):
        return None

    segment_code = normalize_segment_code(getattr(demande, "segment", None))
    formula_raw = getattr(demande, "frequency", None)
    if formula_raw == "abonnement":
        formula_code = "abonnement"
    elif formula_raw == "oneshot":
        formula_code = "ponctuel"
    else:
        formula_code = sanitize_tracking_slug(formula_raw)

    service_code = resolve_service_code(getattr(demande, "service", None), segment_code, formula_code)
    lead_type = infer_lead_type(service_code, formula_code)

    city_raw = None
    if getattr(demande, "client", None) and getattr(demande.client, "city", None):
        city_raw = demande.client.city
    city_code = sanitize_tracking_slug(city_raw)

    estimated_value = None
    currency = None
    if not getattr(demande, "is_devis", False) and getattr(demande, "prix", None) is not None:
        try:
            val = float(demande.prix)
            if val >= 0:
                estimated_value = round(val, 2)
                currency = "MAD"
        except (TypeError, ValueError):
            estimated_value = None
            currency = None

    created = getattr(demande, "created_at", None) or timezone.now()
    event_ts = created.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "event": "generate_lead",
        "schema_version": "1.0",
        "event_id": demande.event_id,
        "request_id": demande.request_id,
        "service": service_code,
        "segment": segment_code,
        "city": city_code,
        "formula": formula_code,
        "lead_type": lead_type,
        "estimated_value": estimated_value,
        "currency": currency,
        "location": None,
        "cta_location": None,
        "event_timestamp": event_ts,
        "environment": _get_tracking_environment(),
    }


def build_contact_lead_tracking_event(lead) -> dict | None:
    """
    Construit le bloc `tracking_event` conforme à F1_Datalayer.schema.json pour un ContactLead commercial.
    Retourne None pour SAV et Candidat (TR-05).
    """
    if not lead or not getattr(lead, "is_commercial_lead", False):
        return None
    if not getattr(lead, "event_id", None) or not getattr(lead, "request_id", None):
        return None

    segment_code = normalize_segment_code(getattr(lead, "segment", None))
    service_code = resolve_service_code(getattr(lead, "service", None), segment_code, None)
    lead_type = infer_lead_type(service_code, None)

    city_raw = getattr(lead, "city", None)
    if city_raw and "," in str(city_raw):
        city_code = "multi"
    else:
        city_code = sanitize_tracking_slug(city_raw)

    created = getattr(lead, "created_at", None) or timezone.now()
    event_ts = created.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "event": "generate_lead",
        "schema_version": "1.0",
        "event_id": lead.event_id,
        "request_id": lead.request_id,
        "service": service_code,
        "segment": segment_code,
        "city": city_code,
        "formula": None,
        "lead_type": lead_type,
        "estimated_value": None,
        "currency": None,
        "location": None,
        "cta_location": None,
        "event_timestamp": event_ts,
        "environment": _get_tracking_environment(),
    }
