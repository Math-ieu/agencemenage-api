"""
Connecteurs serveur CAPI (Avenant RC3 Tracking V1.0 — TR-24, TR-25, TR-26, Annexe F3) :
1. Google Data Manager API (`events.ingest`)
2. Meta Conversions API (`/{version}/{pixel_id}/events`)
3. OpenAI / ChatGPT Ads Conversions API (`https://bzr.openai.com/v1/events`)

Règles communes :
- Lecture à la volée des signaux de rapprochement depuis l'entité source (zéro duplication PII dans l'Outbox).
- Normalisation et hachage SHA-256 stricts selon la documentation de chaque régie.
- Jamais de valeur estimée envoyée comme achat (Purchase / order_created).
- Jamais d'IP proxy/worker envoyée comme IP utilisateur.
- Support natif de `validateOnly` / `validate_only` et des en-têtes `Retry-After`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Callable

from django.conf import settings

from .models import BusinessEvent, Demande, ContactLead, OutboxDelivery
from .outbox import DeliveryResult, sanitize_log_text


# Cache thread-safe des credentials Google Data Manager Service Account (Phase 5 §4.2)
_GOOGLE_AUTH_LOCK = threading.Lock()
_GOOGLE_AUTH_CACHE: dict[str, object] = {
    "fingerprint": None,
    "credentials": None,
}
_GOOGLE_TOKEN_REFRESH_BUFFER_SECONDS = 300


def clear_google_token_cache() -> None:
    """Vide le cache OAuth2 en mémoire (tests ou rotation de clé)."""
    with _GOOGLE_AUTH_LOCK:
        _GOOGLE_AUTH_CACHE["fingerprint"] = None
        _GOOGLE_AUTH_CACHE["credentials"] = None


def _load_google_service_account_info() -> tuple[dict | None, str | None]:
    """
    Charge le JSON du compte de service Google Cloud depuis :
    1. `GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON` (JSON brut ou encodé Base64)
    2. `GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_FILE` (chemin de fichier local)
    """
    raw_json = str(getattr(settings, "GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON", "") or "").strip()
    if raw_json:
        candidates = [raw_json]
        if not raw_json.startswith("{"):
            try:
                decoded = base64.b64decode(raw_json).decode("utf-8")
                candidates.insert(0, decoded)
            except Exception:
                pass
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict) and parsed.get("client_email") and parsed.get("private_key"):
                    return parsed, None
            except ValueError:
                continue
        return None, "invalid_google_service_account_json"

    sa_file = str(getattr(settings, "GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_FILE", "") or "").strip()
    if sa_file:
        if not os.path.isfile(sa_file):
            return None, "missing_google_service_account_file"
        try:
            with open(sa_file, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict) and parsed.get("client_email") and parsed.get("private_key"):
                return parsed, None
            return None, "invalid_google_service_account_file"
        except Exception:
            return None, "unreadable_google_service_account_file"

    return None, None


def get_google_data_manager_access_token(
    *,
    force_refresh: bool = False,
) -> tuple[str | None, str | None, str]:
    """
    Retourne `(access_token, error_code, auth_mode)`.
    Priorité :
    1. Compte de service GCP (`GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON` / `_FILE`)
       avec renouvellement OAuth2 automatique avant expiration (5 min de marge).
    2. Fallback jeton statique (`GOOGLE_DATA_MANAGER_ACCESS_TOKEN`) pour tests/dev.
    """
    sa_info, sa_err = _load_google_service_account_info()
    if sa_err:
        return None, sa_err, "service_account"

    if sa_info is not None:
        scope = str(
            getattr(
                settings,
                "GOOGLE_DATA_MANAGER_OAUTH_SCOPE",
                "https://www.googleapis.com/auth/datamanager",
            )
            or "https://www.googleapis.com/auth/datamanager"
        ).strip()
        fingerprint = sha256_hex(
            f"{sa_info.get('client_email', '')}|{sa_info.get('private_key_id', '')}|{scope}"
        )

        with _GOOGLE_AUTH_LOCK:
            creds = _GOOGLE_AUTH_CACHE.get("credentials")
            if _GOOGLE_AUTH_CACHE.get("fingerprint") != fingerprint or creds is None:
                try:
                    from google.oauth2 import service_account
                except ImportError:
                    return None, "missing_google_auth_package", "service_account"
                try:
                    creds = service_account.Credentials.from_service_account_info(
                        sa_info,
                        scopes=[scope],
                    )
                except Exception:
                    return None, "invalid_google_service_account_credentials", "service_account"
                _GOOGLE_AUTH_CACHE["fingerprint"] = fingerprint
                _GOOGLE_AUTH_CACHE["credentials"] = creds

            needs_refresh = force_refresh or not getattr(creds, "token", None) or bool(getattr(creds, "expired", True))
            expiry = getattr(creds, "expiry", None)
            if not needs_refresh and isinstance(expiry, datetime):
                now_utc = datetime.now(dt_timezone.utc).replace(tzinfo=None)
                exp_naive = expiry.replace(tzinfo=None) if expiry.tzinfo else expiry
                if exp_naive <= now_utc + timedelta(seconds=_GOOGLE_TOKEN_REFRESH_BUFFER_SECONDS):
                    needs_refresh = True

            if needs_refresh:
                try:
                    from google.auth.transport.requests import Request as GoogleAuthRequest
                    creds.refresh(GoogleAuthRequest())
                except Exception:
                    return None, "google_oauth_refresh_failed", "service_account"

            token = str(getattr(creds, "token", "") or "").strip()
            if not token:
                return None, "google_oauth_empty_token", "service_account"
            return token, None, "service_account"

    static_token = str(getattr(settings, "GOOGLE_DATA_MANAGER_ACCESS_TOKEN", "") or "").strip()
    if static_token:
        return static_token, None, "static_token"

    return None, "missing_credentials", "none"


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_email_for_hash(raw_email: str | None, *, google_gmail_rules: bool = False) -> str | None:
    if not raw_email:
        return None
    cleaned = str(raw_email).strip().lower()
    if "@" not in cleaned:
        return None
    local, domain = cleaned.split("@", 1)
    if not local or not domain:
        return None
    if google_gmail_rules and domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def normalize_phone_e164(raw_phone: str | None) -> str | None:
    if not raw_phone:
        return None
    cleaned = re.sub(r"[\s().\-]+", "", str(raw_phone).strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if not cleaned.startswith("+") and cleaned.isdigit():
        cleaned = "+" + cleaned
    if re.match(r"^\+[1-9]\d{7,14}$", cleaned):
        return cleaned
    return None


def normalize_phone_digits_no_plus(raw_phone: str | None) -> str | None:
    """Exigé par Meta CAPI et OpenAI CAPI : 8 à 15 chiffres sans '+' ni zéros initiaux."""
    e164 = normalize_phone_e164(raw_phone)
    if not e164:
        return None
    digits = e164.lstrip("+").lstrip("0")
    if re.match(r"^[1-9]\d{7,14}$", digits):
        return digits
    return None


def _resolve_entity_user_signals(event: BusinessEvent) -> dict:
    """
    Récupère les signaux de rapprochement depuis Demande / ContactLead à la volée.
    Retourne un dict de valeurs brutes en mémoire uniquement (jamais persistées en Outbox).
    """
    signals = {
        "phone": "",
        "email": "",
        "external_id": "",
        "source_url": "https://www.agencemenage.ma/",
        "client_user_agent": "",
    }
    attr = event.attribution_snapshot if isinstance(event.attribution_snapshot, dict) else {}
    landing_path = str(attr.get("landing_path") or "/").strip()
    if not landing_path.startswith("/"):
        landing_path = "/" + landing_path
    signals["source_url"] = f"https://www.agencemenage.ma{landing_path}"
    signals["client_user_agent"] = str(attr.get("client_user_agent") or "")[:300]

    try:
        entity_id_int = int(event.entity_id)
    except (TypeError, ValueError):
        return signals

    if event.entity_namespace == "demande":
        demande = Demande.objects.select_related("client").filter(pk=entity_id_int).first()
        if demande and demande.client:
            signals["phone"] = demande.client.phone or ""
            signals["email"] = demande.client.email or ""
            # ID client pseudonyme stable (jamais PK Demande ni téléphone brut)
            signals["external_id"] = f"cli_{demande.client_id}"
    elif event.entity_namespace == "contact_lead":
        lead = ContactLead.objects.filter(pk=entity_id_int).first()
        if lead:
            signals["phone"] = lead.phone or ""
            signals["email"] = lead.email or ""
            if lead.converted_demande_id and lead.converted_demande and lead.converted_demande.client_id:
                signals["external_id"] = f"cli_{lead.converted_demande.client_id}"

    return signals


def default_http_post_json(
    url: str,
    payload: dict,
    headers: dict[str, str] | None = None,
    timeout: int = 10,
) -> tuple[int, dict, dict[str, str]]:
    """Client HTTP JSON minimal basé sur urllib (aucune dépendance externe)."""
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "AgenceMenage-CAPI/1.0 (+https://www.agencemenage.ma)",
    }
    if headers:
        req_headers.update(headers)
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw else {}
            except ValueError:
                parsed = {"raw": raw[:250]}
            return status_code, parsed, resp_headers
    except urllib.error.HTTPError as err:
        resp_headers = {k.lower(): v for k, v in (err.headers.items() if err.headers else [])}
        raw = err.read().decode("utf-8", errors="replace") if err.fp else ""
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw": raw[:250]}
        return err.code, parsed, resp_headers


def _parse_retry_after(headers: dict[str, str]) -> int | None:
    val = headers.get("retry-after")
    if not val:
        return None
    try:
        sec = int(str(val).strip())
        return max(1, sec)
    except (TypeError, ValueError):
        return None


def _classify_http_response(
    status_code: int,
    body: dict,
    headers: dict[str, str],
    provider_req_id: str = "",
) -> DeliveryResult:
    if 200 <= status_code < 300:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_ACCEPTED,
            provider_request_id=provider_req_id,
        )
    if status_code == 429 or 500 <= status_code < 600:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_RETRY,
            provider_request_id=provider_req_id,
            error_code=f"http_{status_code}",
            error_message=sanitize_log_text(json.dumps(body, ensure_ascii=False)),
            retry_after_seconds=_parse_retry_after(headers),
        )
    return DeliveryResult(
        outcome=OutboxDelivery.STATUS_FAILED,
        provider_request_id=provider_req_id,
        error_code=f"http_{status_code}",
        error_message=sanitize_log_text(json.dumps(body, ensure_ascii=False)),
    )


# ---------------------------------------------------------------------------
# 1. Google Data Manager API (TR-24)
# ---------------------------------------------------------------------------

def build_google_data_manager_payload(delivery: OutboxDelivery) -> tuple[dict | None, str | None]:
    event = delivery.event
    customer_id = re.sub(r"[^0-9]", "", str(getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", "") or ""))
    if not customer_id:
        return None, "missing_google_customer_id"

    action_id = str(delivery.destination_action or "").strip()
    if not action_id.isdigit():
        return None, "missing_numeric_action_id"

    attr = event.attribution_snapshot if isinstance(event.attribution_snapshot, dict) else {}
    tech = attr.get("technical_ids") if isinstance(attr.get("technical_ids"), dict) else {}
    signals = _resolve_entity_user_signals(event)

    user_identifiers = []
    e164_phone = normalize_phone_e164(signals["phone"])
    if e164_phone:
        user_identifiers.append({"phoneNumber": sha256_hex(e164_phone)})
    norm_email = normalize_email_for_hash(signals["email"], google_gmail_rules=True)
    if norm_email:
        user_identifiers.append({"emailAddress": sha256_hex(norm_email)})

    ad_identifiers = {}
    if tech.get("gclid"):
        ad_identifiers["gclid"] = tech["gclid"]
    if tech.get("gbraid"):
        ad_identifiers["gbraid"] = tech["gbraid"]
    if tech.get("wbraid"):
        ad_identifiers["wbraid"] = tech["wbraid"]

    if not ad_identifiers and not user_identifiers:
        return None, "missing_matching_identifiers"

    event_obj: dict = {
        "destinationReferences": ["dest_0"],
        "transactionId": event.event_id,
        "eventTimestamp": event.occurred_at.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "consent": {
            "adUserData": "CONSENT_GRANTED",
            "adPersonalization": "CONSENT_GRANTED",
        },
    }
    if ad_identifiers:
        event_obj["adIdentifiers"] = ad_identifiers
    if user_identifiers:
        event_obj["userData"] = {"userIdentifiers": user_identifiers}

    # Montant uniquement pour les ventes réelles P2 (jamais de CA anticipé sur lead)
    payload_data = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type in ("sale_recorded", "subscription_created") and payload_data.get("realized_value") is not None:
        event_obj["conversionValue"] = float(payload_data["realized_value"])
        event_obj["currency"] = "MAD"

    body = {
        "destinations": [
            {
                "reference": "dest_0",
                "operatingAccount": {
                    "accountType": "GOOGLE_ADS",
                    "accountId": customer_id,
                },
                "productDestinationId": action_id,
            }
        ],
        "events": [event_obj],
        "encoding": "HEX",
        "validateOnly": bool(getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True)),
    }
    return body, None


def dispatch_google_data_manager(
    delivery: OutboxDelivery,
    *,
    http_post: Callable = default_http_post_json,
) -> DeliveryResult:
    access_token, auth_err, auth_mode = get_google_data_manager_access_token()
    if auth_err or not access_token:
        if auth_err == "google_oauth_refresh_failed":
            return DeliveryResult(
                outcome=OutboxDelivery.STATUS_RETRY,
                error_code=auth_err,
                error_message="Échec temporaire du renouvellement OAuth2 Google Data Manager.",
            )
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code=auth_err or "missing_credentials",
            error_message="Identifiants Google Data Manager absents ou invalides.",
        )

    payload, err = build_google_data_manager_payload(delivery)
    if err or payload is None:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code=err or "invalid_payload",
            error_message=f"Payload Google Data Manager non éligible ({err}).",
        )

    api_url = str(
        getattr(
            settings,
            "GOOGLE_DATA_MANAGER_API_URL",
            "https://datamanager.googleapis.com/v1/events:ingest",
        )
    ).strip()

    status_code, resp_body, resp_headers = http_post(
        api_url,
        payload,
        headers={"Authorization": f"Bearer {access_token}"},
    )

    # Si 401 avec compte de service : forcer un refresh OAuth2 immédiat et retenter une fois
    if status_code == 401 and auth_mode == "service_account":
        refreshed_token, refresh_err, _ = get_google_data_manager_access_token(force_refresh=True)
        if not refresh_err and refreshed_token:
            status_code, resp_body, resp_headers = http_post(
                api_url,
                payload,
                headers={"Authorization": f"Bearer {refreshed_token}"},
            )

    req_id = str(resp_body.get("requestId") or "")
    return _classify_http_response(status_code, resp_body, resp_headers, provider_req_id=req_id)


# ---------------------------------------------------------------------------
# 2. Meta Conversions API (TR-25)
# ---------------------------------------------------------------------------

def build_meta_capi_payload(delivery: OutboxDelivery) -> tuple[dict | None, str | None]:
    event = delivery.event
    attr = event.attribution_snapshot if isinstance(event.attribution_snapshot, dict) else {}
    tech = attr.get("technical_ids") if isinstance(attr.get("technical_ids"), dict) else {}
    signals = _resolve_entity_user_signals(event)

    user_data: dict = {}
    if signals["client_user_agent"]:
        user_data["client_user_agent"] = signals["client_user_agent"]

    phone_digits = normalize_phone_digits_no_plus(signals["phone"])
    if phone_digits:
        user_data["ph"] = [sha256_hex(phone_digits)]

    norm_email = normalize_email_for_hash(signals["email"])
    if norm_email:
        user_data["em"] = [sha256_hex(norm_email)]

    if signals["external_id"]:
        user_data["external_id"] = [sha256_hex(signals["external_id"])]

    if tech.get("fbc"):
        user_data["fbc"] = tech["fbc"]
    if tech.get("fbp"):
        user_data["fbp"] = tech["fbp"]

    if not any(k in user_data for k in ("ph", "em", "external_id", "fbc", "fbp")):
        return None, "missing_meta_user_data"

    event_obj: dict = {
        "event_name": delivery.destination_action,
        "event_time": int(event.occurred_at.timestamp()),
        "event_id": event.event_id,
        "action_source": "website",
        "event_source_url": signals["source_url"],
        "user_data": user_data,
    }

    payload_data = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type in ("sale_recorded", "subscription_created") and payload_data.get("realized_value") is not None:
        event_obj["custom_data"] = {
            "currency": "MAD",
            "value": float(payload_data["realized_value"]),
        }

    body: dict = {"data": [event_obj]}
    test_code = str(getattr(settings, "META_CAPI_TEST_EVENT_CODE", "") or "").strip()
    if test_code and event.environment != "production":
        body["test_event_code"] = test_code
    return body, None


def dispatch_meta_capi(
    delivery: OutboxDelivery,
    *,
    http_post: Callable = default_http_post_json,
) -> DeliveryResult:
    access_token = str(getattr(settings, "META_CAPI_ACCESS_TOKEN", "") or "").strip()
    pixel_id = str(getattr(settings, "META_CAPI_PIXEL_ID", "2002890073925127") or "").strip()
    api_version = str(getattr(settings, "META_CAPI_API_VERSION", "v25.0") or "v25.0").strip()

    if not access_token or not pixel_id:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code="missing_credentials",
            error_message="Jeton ou Pixel ID Meta CAPI absent.",
        )

    payload, err = build_meta_capi_payload(delivery)
    if err or payload is None:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code=err or "invalid_payload",
            error_message=f"Payload Meta CAPI non éligible ({err}).",
        )

    url = f"https://graph.facebook.com/{api_version}/{pixel_id}/events"
    status_code, resp_body, resp_headers = http_post(
        url,
        payload,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    req_id = str(resp_body.get("fbtrace_id") or "")
    return _classify_http_response(status_code, resp_body, resp_headers, provider_req_id=req_id)


# ---------------------------------------------------------------------------
# 3. OpenAI / ChatGPT Ads Conversions API (TR-26)
# ---------------------------------------------------------------------------

def build_openai_capi_payload(delivery: OutboxDelivery) -> tuple[dict | None, str | None]:
    event = delivery.event
    attr = event.attribution_snapshot if isinstance(event.attribution_snapshot, dict) else {}
    tech = attr.get("technical_ids") if isinstance(attr.get("technical_ids"), dict) else {}
    signals = _resolve_entity_user_signals(event)

    user_obj: dict = {}
    allow_obref = bool(getattr(settings, "OPENAI_ALLOW_OBREF", True))
    if allow_obref and tech.get("obref"):
        user_obj["obref"] = tech["obref"]

    phone_digits = normalize_phone_digits_no_plus(signals["phone"])
    if phone_digits:
        user_obj["phone_numbers_sha256"] = [sha256_hex(phone_digits)]

    norm_email = normalize_email_for_hash(signals["email"])
    if norm_email:
        user_obj["emails_sha256"] = [sha256_hex(norm_email)]

    if signals["external_id"]:
        user_obj["external_ids_sha256"] = [sha256_hex(signals["external_id"])]

    data_type = "customer_action"
    if delivery.destination_action == "order_created":
        data_type = "contents"
    elif delivery.destination_action == "subscription_created":
        data_type = "plan_enrollment"

    event_obj: dict = {
        "id": event.event_id,
        "type": delivery.destination_action,
        "timestamp_ms": int(event.occurred_at.timestamp() * 1000),
        "action_source": "web",
        "source_url": signals["source_url"],
        "data": {"type": data_type},
    }

    if tech.get("oppref"):
        event_obj["oppref"] = tech["oppref"]
    if user_obj:
        event_obj["user"] = user_obj

    payload_data = event.payload if isinstance(event.payload, dict) else {}
    if delivery.destination_action in ("order_created", "subscription_created") and payload_data.get("realized_value") is not None:
        minor_amount = int(round(float(payload_data["realized_value"]) * 100))
        event_obj["data"]["amount"] = minor_amount
        event_obj["data"]["currency"] = "MAD"

    body = {
        "validate_only": bool(getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True)),
        "events": [event_obj],
    }
    return body, None


def dispatch_openai_capi(
    delivery: OutboxDelivery,
    *,
    http_post: Callable = default_http_post_json,
) -> DeliveryResult:
    secret_key = str(getattr(settings, "OPENAI_CAPI_SECRET_KEY", "") or "").strip()
    pixel_id = str(getattr(settings, "OPENAI_CAPI_PIXEL_ID", "GB6MKPUMptKTXWQXG96jFA") or "").strip()
    if not secret_key or not pixel_id:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code="missing_credentials",
            error_message="Clé secrète ou Pixel ID OpenAI CAPI absent.",
        )

    payload, err = build_openai_capi_payload(delivery)
    if err or payload is None:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code=err or "invalid_payload",
            error_message=f"Payload OpenAI CAPI non éligible ({err}).",
        )

    base_url = str(getattr(settings, "OPENAI_CAPI_BASE_URL", "https://bzr.openai.com/v1/events")).rstrip("/")
    url = f"{base_url}?{urllib.parse.urlencode({'pid': pixel_id})}"

    status_code, resp_body, resp_headers = http_post(
        url,
        payload,
        headers={"Authorization": f"Bearer {secret_key}"},
    )
    req_id = str(resp_body.get("request_id") or resp_body.get("id") or "")
    return _classify_http_response(status_code, resp_body, resp_headers, provider_req_id=req_id)


def dispatch_to_provider(
    delivery: OutboxDelivery,
    *,
    http_post: Callable = default_http_post_json,
) -> DeliveryResult:
    if delivery.destination == OutboxDelivery.DEST_GOOGLE:
        return dispatch_google_data_manager(delivery, http_post=http_post)
    if delivery.destination == OutboxDelivery.DEST_META:
        return dispatch_meta_capi(delivery, http_post=http_post)
    if delivery.destination == OutboxDelivery.DEST_OPENAI:
        return dispatch_openai_capi(delivery, http_post=http_post)
    return DeliveryResult(
        outcome=OutboxDelivery.STATUS_FAILED,
        error_code="unknown_destination",
        error_message=f"Destination inconnue: {delivery.destination}",
    )


def verify_capi_credentials(*, timeout: int = 10) -> dict:
    """
    Vérifie l'authentification des 3 connecteurs serveur (Google Data Manager, Meta CAPI, OpenAI CAPI)
    SANS JAMAIS envoyer de conversion réelle et SANS JAMAIS exposer de secret :
    - Google : acquisition d'un jeton OAuth2 via le compte de service (0 appel events:ingest) + audit routage 13/13 ctId.
    - Meta : GET lecture seule des métadonnées du Pixel ; si le jeton CAPI moindre privilège (Events Manager)
      ne dispose pas d'ads_read (#100 Missing Permission sur GET), sonde zéro-événement POST /{pixel_id}/events
      avec data=[] qui vérifie l'authentification et l'autorisation d'écriture CAPI sans stocker aucun événement.
    - OpenAI : POST officiel `lead_created` avec validate_only=True (0 événement enregistré).
    """
    from .outbox import COMMERCIAL_LEAD_SERVICE_CODES

    env_name = str(getattr(settings, "TRACKING_ENVIRONMENT", "unknown") or "unknown").strip()
    validate_only = bool(getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True))

    # 1. Google Data Manager (OAuth2 token mint only — 0 event) + routage 13/13
    action_map = getattr(settings, "GOOGLE_ADS_CONVERSION_ACTION_IDS", None) or {}
    mapped_valid = {
        svc: str(action_map.get(svc) or "").strip()
        for svc in COMMERCIAL_LEAD_SERVICE_CODES
        if str(action_map.get(svc) or "").strip().isdigit()
    }
    missing_services = sorted(svc for svc in COMMERCIAL_LEAD_SERVICE_CODES if svc not in mapped_valid)
    distinct_action_ids = len(set(mapped_valid.values()))
    google_res: dict = {
        "enabled": bool(getattr(settings, "TRACKING_CAPI_GOOGLE_ENABLED", False)),
        "customer_id_set": bool(str(getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", "") or "").strip()),
        "ok": False,
        "conversion_routing": {
            "expected_services_count": len(COMMERCIAL_LEAD_SERVICE_CODES),
            "mapped_services_count": len(mapped_valid),
            "distinct_action_ids_count": distinct_action_ids,
            "missing_services": missing_services,
            "abonnement_action_id": mapped_valid.get("abonnement") or None,
            "airbnb_conciergerie_action_id": mapped_valid.get("airbnb_conciergerie") or None,
            "distinct_abonnement_from_standard": bool(
                mapped_valid.get("abonnement")
                and mapped_valid.get("menage_standard")
                and mapped_valid.get("abonnement") != mapped_valid.get("menage_standard")
            ),
            "distinct_conciergerie_from_hote": bool(
                mapped_valid.get("airbnb_conciergerie")
                and mapped_valid.get("airbnb_hote")
                and mapped_valid.get("airbnb_conciergerie") != mapped_valid.get("airbnb_hote")
            ),
        },
    }
    try:
        token, err, mode = get_google_data_manager_access_token(force_refresh=True)
        google_res["auth_mode"] = mode
        if token and not err:
            google_res["ok"] = True
            google_res["detail"] = "OAuth2 access token acquired (0 conversion sent)"
        else:
            google_res["detail"] = str(err or "missing_credentials")[:180]
    except Exception as exc:
        google_res["detail"] = f"exception:{type(exc).__name__}"

    # 2. Meta CAPI (read-only GET metadata, fallback to zero-event POST /{pixel_id}/events data=[] for CAPI-scoped tokens)
    meta_token = str(getattr(settings, "META_CAPI_ACCESS_TOKEN", "") or "").strip()
    meta_pixel = str(getattr(settings, "META_CAPI_PIXEL_ID", "2002890073925127") or "").strip()
    meta_api_ver = str(getattr(settings, "META_CAPI_API_VERSION", "v25.0") or "v25.0").strip()
    meta_test_code = str(getattr(settings, "META_CAPI_TEST_EVENT_CODE", "") or "").strip()
    meta_res: dict = {
        "enabled": bool(getattr(settings, "TRACKING_CAPI_META_ENABLED", False)),
        "pixel_id": meta_pixel,
        "api_version": meta_api_ver,
        "test_event_code_set": bool(meta_test_code),
        "token_set": bool(meta_token),
        "ok": False,
    }
    if not meta_token or not meta_pixel:
        meta_res["detail"] = "missing_credentials"
    else:
        url = f"https://graph.facebook.com/{meta_api_ver}/{meta_pixel}?fields=id,name"
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Authorization": f"Bearer {meta_token}",
                "Accept": "application/json",
                "User-Agent": "AgenceMenage-CAPI/1.0 (+https://www.agencemenage.ma)",
            },
        )
        need_capi_write_probe = False
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
                meta_res["http_status"] = resp.status
                meta_res["probe_mode"] = "graph_pixel_read"
                meta_res["ok"] = resp.status == 200 and str(parsed.get("id") or "") == meta_pixel
                meta_res["pixel_name"] = str(parsed.get("name") or "")[:80]
                meta_res["detail"] = "Read-only Graph API pixel lookup OK (0 event sent)"
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            meta_res["http_status"] = exc.code
            err_json = {}
            try:
                err_json = json.loads(err_body).get("error", {}) if err_body else {}
            except Exception:
                err_json = {}
            err_code = err_json.get("code")
            err_msg = str(err_json.get("message") or "")
            # Un jeton Conversions API généré depuis Events Manager n'a pas ads_read pour GET /{pixel_id},
            # Meta renvoie HTTP 400 (#100) Missing Permission sur GET mais autorise POST /{pixel_id}/events.
            if exc.code in (400, 403) and err_code in (100, 200):
                need_capi_write_probe = True
            else:
                meta_res["probe_mode"] = "graph_pixel_read"
                meta_res["detail"] = f"http_{exc.code}: {sanitize_log_text(err_msg, 140)}" if err_msg else f"http_{exc.code}"
        except Exception as exc:
            meta_res["probe_mode"] = "graph_pixel_read"
            meta_res["detail"] = f"network_error:{type(exc).__name__}"

        if need_capi_write_probe:
            events_url = f"https://graph.facebook.com/{meta_api_ver}/{meta_pixel}/events"
            try:
                ev_status, ev_body, _ = default_http_post_json(
                    events_url,
                    {"data": []},
                    headers={"Authorization": f"Bearer {meta_token}"},
                    timeout=timeout,
                )
                meta_res["http_status"] = ev_status
                meta_res["probe_mode"] = "capi_events_zero_event_probe"
                ev_err = ev_body.get("error", {}) if isinstance(ev_body, dict) and isinstance(ev_body.get("error"), dict) else {}
                ev_code = ev_err.get("code")
                ev_subcode = ev_err.get("error_subcode")
                ev_msg = str(ev_err.get("message") or "")
                ev_msg_low = ev_msg.lower()
                is_auth_or_perm_error = (
                    ev_code in (190, 200, 10, 294)
                    or "missing permission" in ev_msg_low
                    or "autorisation manquante" in ev_msg_low
                    or "permissions error" in ev_msg_low
                    or "access token" in ev_msg_low
                    or "unsupported post request" in ev_msg_low
                    or "does not exist" in ev_msg_low
                )
                # Sur POST /{pixel_id}/events avec data=[], Meta contrôle d'abord le jeton et l'accès au Pixel :
                # - Jeton invalide/expiré -> #190 (OAuthException)
                # - Pixel inaccessible / pas de droit CAPI -> #100 Missing Permission / #200 / Unsupported post request
                # - Jeton CAPI valide & autorisé sur ce Pixel -> #100 validation du paramètre `data` vide (0 événement créé)
                if 200 <= ev_status < 300:
                    meta_res["ok"] = True
                    meta_res["detail"] = "CAPI events endpoint accepted zero-event probe (0 event stored)"
                elif ev_status == 400 and ev_code == 100 and not is_auth_or_perm_error:
                    meta_res["ok"] = True
                    meta_res["provider_error_code"] = ev_code
                    if ev_subcode is not None:
                        meta_res["provider_error_subcode"] = ev_subcode
                    meta_res["detail"] = (
                        "CAPI token auth & pixel write scope verified via zero-event probe "
                        "(GET pixel metadata lacks ads_read as expected for Events Manager CAPI token; "
                        f"POST /events reached schema validation: {sanitize_log_text(ev_msg, 110)}; 0 event stored)"
                    )
                else:
                    meta_res["ok"] = False
                    meta_res["provider_error_code"] = ev_code
                    meta_res["detail"] = f"http_{ev_status}: {sanitize_log_text(ev_msg, 140)}" if ev_msg else f"http_{ev_status}"
            except Exception as exc:
                meta_res["probe_mode"] = "capi_events_zero_event_probe"
                meta_res["detail"] = f"network_error:{type(exc).__name__}"

    # 3. OpenAI CAPI (official validate_only=True dry-run with standard `lead_created` — 0 conversion stored)
    openai_key = str(getattr(settings, "OPENAI_CAPI_SECRET_KEY", "") or "").strip()
    openai_pixel = str(getattr(settings, "OPENAI_CAPI_PIXEL_ID", "GB6MKPUMptKTXWQXG96jFA") or "").strip()
    openai_base = str(getattr(settings, "OPENAI_CAPI_BASE_URL", "https://bzr.openai.com/v1/events")).rstrip("/")
    openai_res: dict = {
        "enabled": bool(getattr(settings, "TRACKING_CAPI_OPENAI_ENABLED", False)),
        "pixel_id": openai_pixel,
        "secret_set": bool(openai_key),
        "ok": False,
    }
    if not openai_key or not openai_pixel:
        openai_res["detail"] = "missing_credentials"
    else:
        probe_payload = {
            "validate_only": True,
            "events": [
                {
                    "id": f"evt_auth_probe_{int(time.time())}",
                    "type": "lead_created",
                    "timestamp_ms": int(time.time() * 1000),
                    "action_source": "web",
                    "source_url": "https://www.agencemenage.ma/",
                    "user": {
                        "emails_sha256": [sha256_hex("auth-probe@example.invalid")],
                    },
                    "data": {"type": "customer_action"},
                }
            ],
        }
        probe_url = f"{openai_base}?{urllib.parse.urlencode({'pid': openai_pixel})}"
        status_code, resp_body, _ = default_http_post_json(
            probe_url,
            probe_payload,
            headers={"Authorization": f"Bearer {openai_key}"},
            timeout=timeout,
        )
        openai_res["http_status"] = status_code
        openai_res["ok"] = 200 <= status_code < 300
        if openai_res["ok"]:
            openai_res["detail"] = "validate_only=True accepted for lead_created (0 conversion stored)"
        else:
            err_msg = ""
            if isinstance(resp_body, dict):
                err_obj = resp_body.get("error")
                if isinstance(err_obj, dict):
                    err_msg = str(err_obj.get("message") or err_obj.get("detail") or err_obj)
                else:
                    err_msg = str(err_obj or resp_body.get("message") or resp_body.get("detail") or "")
                err_msg = sanitize_log_text(err_msg, 160)
            openai_res["detail"] = f"http_{status_code}{(': ' + err_msg) if err_msg else ''}"

    return {
        "environment": env_name,
        "validate_only": validate_only,
        "google": google_res,
        "meta": meta_res,
        "openai": openai_res,
    }
