"""
Moteur transactionnel Outbox & Worker persistant Railway (Avenant RC3 Tracking V1.0 — TR-20 à TR-23).
- Insertion atomique de BusinessEvent + OutboxDelivery dans la même transaction que la demande/transition.
- Prise en charge concurrente via `SELECT ... FOR UPDATE SKIP LOCKED` (et reprise des leases expirées).
- Libération systématique du verrou DB avant tout appel HTTP externe.
- Réévaluation du consentement, des flags et de l'expiration juste avant chaque envoi.
- Backoff exponentiel avec jitter + respect de Retry-After, sans jamais altérer event_id ni occurred_at.
"""
from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, Min, Q
from django.utils import timezone

from .models import BusinessEvent, OutboxDelivery

logger = logging.getLogger(__name__)

# Fenêtres d'expiration par régie (TR-21 / O1 / M1 / G3)
DESTINATION_EXPIRY_DAYS = {
    OutboxDelivery.DEST_GOOGLE: 90,
    OutboxDelivery.DEST_META: 7,
    OutboxDelivery.DEST_OPENAI: 7,
}

PII_REDACTION_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"access_token=[^&\s]+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\+?\d[\d\s.\-]{7,16}\d"),
]


@dataclass
class DeliveryResult:
    outcome: str  # accepted | confirmed | retry | failed | blocked
    provider_request_id: str = ""
    error_code: str = ""
    error_message: str = ""
    retry_after_seconds: int | None = None


def sanitize_log_text(raw: str | None, max_len: int = 250) -> str:
    """Expurge toute PII potentielle (e-mail, téléphone) et tout token avant persistance/log."""
    if not raw:
        return ""
    text = str(raw).strip()
    for pat in PII_REDACTION_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text[:max_len]


def is_destination_enabled(destination: str) -> bool:
    if destination == OutboxDelivery.DEST_GOOGLE:
        return bool(getattr(settings, "TRACKING_CAPI_GOOGLE_ENABLED", False))
    if destination == OutboxDelivery.DEST_META:
        return bool(getattr(settings, "TRACKING_CAPI_META_ENABLED", False))
    if destination == OutboxDelivery.DEST_OPENAI:
        return bool(getattr(settings, "TRACKING_CAPI_OPENAI_ENABLED", False))
    return False


def get_enabled_destinations() -> list[str]:
    return [
        dest
        for dest in (
            OutboxDelivery.DEST_GOOGLE,
            OutboxDelivery.DEST_META,
            OutboxDelivery.DEST_OPENAI,
        )
        if is_destination_enabled(dest)
    ]


# G09 — Liste positive stricte des 13 codes de services commerciaux autorisés pour generate_lead
COMMERCIAL_LEAD_SERVICE_CODES = frozenset({
    "menage_standard",
    "abonnement",
    "grand_menage",
    "fin_chantier_b2c",
    "airbnb_hote",
    "airbnb_conciergerie",
    "post_sinistre_b2c",
    "menage_bureaux",
    "gestion_rh",
    "gestion_360",
    "fin_chantier_b2b",
    "post_sinistre_b2b",
    "contact_commercial",
})


def resolve_destination_action(destination: str, event_type: str, service_code: str | None = None) -> str | None:
    """
    Résout l'action cible figée pour une destination donnée.
    Retourne None si la combinaison n'est pas mappée (bloquant par défaut — TR-16 / G09).
    """
    if event_type == "generate_lead":
        normalized_service = str(service_code or "").strip().lower()
        # G09 : bloquer tout flux hors liste positive des 13 services commerciaux
        # (SAV, recrutement, service inconnu ou vide) sur TOUTES les destinations (Google, Meta, OpenAI).
        if normalized_service not in COMMERCIAL_LEAD_SERVICE_CODES:
            return None
        if destination == OutboxDelivery.DEST_META:
            return "Lead"
        if destination == OutboxDelivery.DEST_OPENAI:
            return "lead_created"
        if destination == OutboxDelivery.DEST_GOOGLE:
            # Mapping Google Ads numérique chargé depuis settings (vide par défaut avant Phase 5)
            google_map = getattr(settings, "GOOGLE_ADS_CONVERSION_ACTION_IDS", None) or {}
            action_id = str(google_map.get(normalized_service) or "").strip()
            if action_id:
                return action_id
            # En environnement test / validate_only, permettre une clé logique explicite pour les services connus
            if normalized_service != "gestion_360" and getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True):
                return f"google_lead:{normalized_service}"
            return None

    # Futures transitions P2 (mapping CRM dédié)
    p2_meta = {
        "sale_recorded": "Purchase",
        "subscription_created": "Subscribe",
        "booking_confirmed": "booking_confirmed",
        "lead_qualified": "lead_qualified",
    }
    p2_openai = {
        "sale_recorded": "order_created",
        "subscription_created": "subscription_created",
        "booking_confirmed": "booking_confirmed",
        "lead_qualified": "lead_qualified",
    }
    if destination == OutboxDelivery.DEST_META:
        return p2_meta.get(event_type)
    if destination == OutboxDelivery.DEST_OPENAI:
        return p2_openai.get(event_type)
    if destination == OutboxDelivery.DEST_GOOGLE:
        google_crm_map = getattr(settings, "GOOGLE_ADS_CRM_ACTION_IDS", None) or {}
        action_id = str(google_crm_map.get(event_type) or "").strip()
        return action_id or None
    return None


def _sanitize_attribution_snapshot(raw_attr: dict | None) -> dict:
    if not isinstance(raw_attr, dict):
        return {}
    tech = raw_attr.get("technical_ids") if isinstance(raw_attr.get("technical_ids"), dict) else {}
    return {
        "source_label": str(raw_attr.get("source_label") or "Inconnue")[:64],
        "first_source_label": str(raw_attr.get("first_source_label") or "Inconnue")[:64],
        "last_source_label": str(raw_attr.get("last_source_label") or "Inconnue")[:64],
        "campaign": str(raw_attr.get("campaign") or "")[:150],
        "medium": str(raw_attr.get("medium") or "")[:150],
        "landing_path": str(raw_attr.get("landing_path") or "")[:255],
        "referrer_host": str(raw_attr.get("referrer_host") or "")[:150],
        "client_user_agent": str(raw_attr.get("client_user_agent") or "")[:300]
        if raw_attr.get("consent_granted")
        else "",
        "technical_ids": {
            "gclid": str(tech.get("gclid") or "")[:255],
            "gbraid": str(tech.get("gbraid") or "")[:255],
            "wbraid": str(tech.get("wbraid") or "")[:255],
            "fbclid": str(tech.get("fbclid") or "")[:255],
            "fbc": str(tech.get("fbc") or "")[:255],
            "fbp": str(tech.get("fbp") or "")[:255],
            "oppref": str(tech.get("oppref") or "")[:255],
            "obref": str(tech.get("obref") or "")[:255],
        },
        "consent_granted": bool(raw_attr.get("consent_granted", False)),
        "consent_reference": str(raw_attr.get("consent_reference") or "")[:128],
    }


def record_business_event_and_outbox_atomic(
    *,
    event_id: str,
    event_type: str,
    entity_namespace: str,
    entity_id: str | int,
    transition_key: str,
    occurred_at,
    request_id: str = "",
    attribution: dict | None = None,
    payload: dict | None = None,
    eligibility: bool = True,
) -> tuple[BusinessEvent, list[OutboxDelivery]]:
    """
    À appeler à l'intérieur d'un bloc `transaction.atomic()`.
    Enregistre l'événement métier une seule fois (contrainte unique entity+transition),
    puis crée les lignes OutboxDelivery pour chaque destination activée et autorisée.
    """
    attr_snap = _sanitize_attribution_snapshot(attribution)
    consent_granted = bool(attr_snap.get("consent_granted", False))
    consent_reference = attr_snap.get("consent_reference", "")
    env = str(getattr(settings, "TRACKING_ENVIRONMENT", "test") or "test").strip().lower()
    if env != "production":
        env = "test"

    event, _ = BusinessEvent.objects.get_or_create(
        entity_namespace=str(entity_namespace)[:32],
        entity_id=str(entity_id)[:64],
        transition_key=str(transition_key)[:64],
        defaults={
            "event_id": str(event_id)[:64],
            "event_type": str(event_type)[:64],
            "occurred_at": occurred_at or timezone.now(),
            "request_id": str(request_id or "")[:64],
            "schema_version": "1.0",
            "attribution_snapshot": attr_snap,
            "eligibility": bool(eligibility),
            "consent_granted": consent_granted,
            "consent_reference": consent_reference,
            "environment": env,
            "payload": dict(payload or {}),
        },
    )

    deliveries: list[OutboxDelivery] = []
    if not event.eligibility or not event.consent_granted or event.consent_revoked_at is not None:
        return event, deliveries

    # Par défaut (P1 seul actif initialement), ne mettre en outbox CAPI que `generate_lead`,
    # sauf si TRACKING_CAPI_P2_ENABLED=True explicitement.
    if event.event_type != "generate_lead" and not bool(getattr(settings, "TRACKING_CAPI_P2_ENABLED", False)):
        return event, deliveries

    service_code = (event.payload or {}).get("service")
    now = timezone.now()
    max_attempts = int(getattr(settings, "OUTBOX_WORKER_MAX_ATTEMPTS", 8))

    for destination in get_enabled_destinations():
        action = resolve_destination_action(destination, event.event_type, service_code)
        if not action:
            logger.warning(
                "Outbox skipped unmapped action for destination=%s event_type=%s service=%s",
                destination,
                event.event_type,
                service_code,
            )
            continue
        expiry_days = DESTINATION_EXPIRY_DAYS.get(destination, 7)
        delivery, _ = OutboxDelivery.objects.get_or_create(
            event=event,
            destination=destination,
            destination_action=action,
            defaults={
                "routing_mode": "hybrid",
                "status": OutboxDelivery.STATUS_PENDING,
                "next_retry_at": now,
                "max_attempts": max_attempts,
                "expires_at": event.occurred_at + timedelta(days=expiry_days),
            },
        )
        deliveries.append(delivery)

    return event, deliveries


def revoke_consent_for_reference(consent_reference: str) -> int:
    """
    Révocation de consentement (TR-23 / R44) :
    - Marque les événements associés comme révoqués.
    - Passe toutes les livraisons `pending` / `retry` à `blocked` (jamais réactivées rétroactivement).
    """
    ref = str(consent_reference or "").strip()
    if not ref:
        return 0
    now = timezone.now()
    with transaction.atomic():
        events_qs = BusinessEvent.objects.filter(consent_reference=ref)
        events_qs.update(consent_granted=False, consent_revoked_at=now)
        updated = OutboxDelivery.objects.filter(
            event__consent_reference=ref,
            status__in=[OutboxDelivery.STATUS_PENDING, OutboxDelivery.STATUS_RETRY],
        ).update(
            status=OutboxDelivery.STATUS_BLOCKED,
            lease_until=None,
            last_error_code="consent_revoked",
            last_error_message="Consentement retiré avant transmission.",
        )
    return updated


def revoke_consent_for_event(event_id: str) -> int:
    now = timezone.now()
    with transaction.atomic():
        BusinessEvent.objects.filter(event_id=event_id).update(
            consent_granted=False,
            consent_revoked_at=now,
        )
        return OutboxDelivery.objects.filter(
            event_id=event_id,
            status__in=[OutboxDelivery.STATUS_PENDING, OutboxDelivery.STATUS_RETRY],
        ).update(
            status=OutboxDelivery.STATUS_BLOCKED,
            lease_until=None,
            last_error_code="consent_revoked",
            last_error_message="Consentement retiré avant transmission.",
        )


def compute_backoff_seconds(attempt_count: int, retry_after_seconds: int | None = None) -> int:
    """Backoff exponentiel borné (30s -> 3600s) avec jitter, respectant Retry-After."""
    if retry_after_seconds is not None and retry_after_seconds > 0:
        return min(int(retry_after_seconds), 7200)
    base = min(30 * (2 ** max(0, attempt_count - 1)), 3600)
    jitter = random.randint(0, max(5, int(base * 0.25)))
    return base + jitter


def claim_due_deliveries(
    *,
    batch_size: int | None = None,
    lease_seconds: int | None = None,
    worker_id: str = "worker-default",
) -> list[OutboxDelivery]:
    """
    Prend en charge un lot de tâches dues ou dont la lease a expiré (crash recovery — R42/R43).
    Utilise SELECT ... FOR UPDATE SKIP LOCKED sur PostgreSQL, puis libère le verrou DB
    avant tout appel HTTP.
    """
    batch = int(batch_size or getattr(settings, "OUTBOX_WORKER_BATCH_SIZE", 25))
    lease_sec = int(lease_seconds or getattr(settings, "OUTBOX_WORKER_LEASE_SECONDS", 60))
    now = timezone.now()
    lease_until = now + timedelta(seconds=lease_sec)

    with transaction.atomic():
        qs = (
            OutboxDelivery.objects.select_related("event")
            .filter(
                Q(status__in=[OutboxDelivery.STATUS_PENDING, OutboxDelivery.STATUS_RETRY], next_retry_at__lte=now)
                | Q(status=OutboxDelivery.STATUS_PROCESSING, lease_until__lte=now)
            )
            .order_by("next_retry_at", "created_at")
        )
        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)

        claimed = list(qs[:batch])
        if not claimed:
            return []

        for item in claimed:
            item.status = OutboxDelivery.STATUS_PROCESSING
            item.lease_until = lease_until
            item.worker_id = str(worker_id)[:64]
            item.attempt_count += 1
            item.save(update_fields=["status", "lease_until", "worker_id", "attempt_count"])

        return claimed


def default_capi_dispatcher(delivery: OutboxDelivery) -> DeliveryResult:
    """
    Point de branchement des 3 connecteurs CAPI (implémentés en Étape 3.2).
    Si appelé avant le branchement d'un connecteur, bloque proprement sans erreur silencieuse.
    """
    try:
        from .capi_connectors import dispatch_to_provider
        return dispatch_to_provider(delivery)
    except ImportError:
        return DeliveryResult(
            outcome=OutboxDelivery.STATUS_BLOCKED,
            error_code="connector_not_configured",
            error_message="Connecteur CAPI non encore configuré.",
        )


def process_claimed_delivery(
    delivery: OutboxDelivery,
    *,
    dispatcher: Callable[[OutboxDelivery], DeliveryResult] | None = None,
) -> OutboxDelivery:
    """
    Traite une livraison déjà prise en charge (hors verrou DB) :
    1. Réévalue consentement, révocation, feature flag et expiration.
    2. Appelle le dispatcher (même event_id et même occurred_at d'origine).
    3. Enregistre le statut final ou planifie le retry.
    """
    now = timezone.now()
    event = delivery.event

    # 1. Garde-fou consentement / révocation (TR-23 / R44)
    if not event.eligibility or not event.consent_granted or event.consent_revoked_at is not None:
        delivery.status = OutboxDelivery.STATUS_BLOCKED
        delivery.lease_until = None
        delivery.last_error_code = "consent_blocked"
        delivery.last_error_message = "Transmission bloquée (consentement absent ou retiré)."
        delivery.save(update_fields=["status", "lease_until", "last_error_code", "last_error_message"])
        return delivery

    # 1b. Garde-fou environnement (TR07) : en production, ne jamais rejouer un événement test/préprod
    current_env = str(getattr(settings, "TRACKING_ENVIRONMENT", "test") or "test").strip().lower()
    if current_env == "production" and event.environment != "production":
        delivery.status = OutboxDelivery.STATUS_BLOCKED
        delivery.lease_until = None
        delivery.last_error_code = "non_production_event_blocked"
        delivery.last_error_message = "Événement non-production bloqué sur l'environnement de production."
        delivery.save(update_fields=["status", "lease_until", "last_error_code", "last_error_message"])
        return delivery

    # 1c. Garde-fou horodatage minimal GO n°2 (TR07) : empêche toute reprise d'un stock historique antérieur sans purge DB
    min_occurred_raw = str(getattr(settings, "TRACKING_CAPI_MIN_OCCURRED_AT", "") or "").strip()
    if min_occurred_raw:
        from django.utils.dateparse import parse_datetime
        min_dt = parse_datetime(min_occurred_raw)
        if min_dt is not None:
            if timezone.is_naive(min_dt):
                min_dt = timezone.make_aware(min_dt, timezone.utc)
            if event.occurred_at < min_dt:
                delivery.status = OutboxDelivery.STATUS_BLOCKED
                delivery.lease_until = None
                delivery.last_error_code = "pre_go_live_cutoff"
                delivery.last_error_message = "Événement antérieur au seuil TRACKING_CAPI_MIN_OCCURRED_AT (0 reprise historique)."
                delivery.save(update_fields=["status", "lease_until", "last_error_code", "last_error_message"])
                return delivery

    # 2. Garde-fou feature flag par destination (circuit-breaker TR-23)
    if not is_destination_enabled(delivery.destination):
        delivery.status = OutboxDelivery.STATUS_BLOCKED
        delivery.lease_until = None
        delivery.last_error_code = "destination_disabled"
        delivery.last_error_message = "Destination désactivée par configuration."
        delivery.save(update_fields=["status", "lease_until", "last_error_code", "last_error_message"])
        return delivery

    # 3. Garde-fou expiration fenêtre régie (TR-21 / R46 — ne jamais modifier occurred_at)
    if now >= delivery.expires_at:
        delivery.status = OutboxDelivery.STATUS_EXPIRED
        delivery.lease_until = None
        delivery.last_error_code = "window_expired"
        delivery.last_error_message = "Fenêtre d'acceptation de la régie dépassée."
        delivery.save(update_fields=["status", "lease_until", "last_error_code", "last_error_message"])
        return delivery

    # 4. Appel externe hors transaction DB
    dispatch_fn = dispatcher or default_capi_dispatcher
    try:
        result = dispatch_fn(delivery)
    except Exception as exc:
        logger.warning(
            "Outbox dispatch transient error delivery=%s dest=%s err=%s",
            delivery.delivery_id,
            delivery.destination,
            sanitize_log_text(str(exc)),
        )
        result = DeliveryResult(
            outcome=OutboxDelivery.STATUS_RETRY,
            error_code="dispatch_exception",
            error_message=sanitize_log_text(str(exc)),
        )

    delivery.lease_until = None
    delivery.provider_request_id = str(result.provider_request_id or "")[:128]
    delivery.last_error_code = str(result.error_code or "")[:64]
    delivery.last_error_message = sanitize_log_text(result.error_message)

    if result.outcome == OutboxDelivery.STATUS_ACCEPTED:
        delivery.status = OutboxDelivery.STATUS_ACCEPTED
        delivery.sent_at = now
        delivery.last_error_code = ""
        delivery.last_error_message = ""
    elif result.outcome == OutboxDelivery.STATUS_CONFIRMED:
        delivery.status = OutboxDelivery.STATUS_CONFIRMED
        delivery.sent_at = delivery.sent_at or now
        delivery.confirmed_at = now
        delivery.last_error_code = ""
        delivery.last_error_message = ""
    elif result.outcome == OutboxDelivery.STATUS_BLOCKED:
        delivery.status = OutboxDelivery.STATUS_BLOCKED
    elif result.outcome == OutboxDelivery.STATUS_RETRY:
        if delivery.attempt_count >= delivery.max_attempts:
            delivery.status = OutboxDelivery.STATUS_FAILED
            if not delivery.last_error_code:
                delivery.last_error_code = "max_attempts_exceeded"
        else:
            delay_sec = compute_backoff_seconds(delivery.attempt_count, result.retry_after_seconds)
            candidate_next = now + timedelta(seconds=delay_sec)
            if candidate_next >= delivery.expires_at:
                delivery.status = OutboxDelivery.STATUS_EXPIRED
                delivery.last_error_code = "window_expired"
            else:
                delivery.status = OutboxDelivery.STATUS_RETRY
                delivery.next_retry_at = candidate_next
    else:
        delivery.status = OutboxDelivery.STATUS_FAILED

    delivery.save(
        update_fields=[
            "status",
            "lease_until",
            "next_retry_at",
            "provider_request_id",
            "last_error_code",
            "last_error_message",
            "sent_at",
            "confirmed_at",
        ]
    )
    return delivery


def run_worker_cycle(
    *,
    batch_size: int | None = None,
    lease_seconds: int | None = None,
    worker_id: str = "worker-default",
    dispatcher: Callable[[OutboxDelivery], DeliveryResult] | None = None,
) -> int:
    claimed = claim_due_deliveries(
        batch_size=batch_size,
        lease_seconds=lease_seconds,
        worker_id=worker_id,
    )
    for delivery in claimed:
        process_claimed_delivery(delivery, dispatcher=dispatcher)
    return len(claimed)


def get_outbox_health_metrics() -> dict:
    """
    Indicateurs d'observabilité technique sans aucune PII (TR-22 / R48).
    """
    now = timezone.now()
    rows = (
        OutboxDelivery.objects.values("destination", "status")
        .annotate(count=Count("delivery_id"))
        .order_by("destination", "status")
    )
    by_destination: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    for row in rows:
        dest = row["destination"]
        st = row["status"]
        cnt = row["count"]
        by_destination.setdefault(dest, {})[st] = cnt
        totals[st] = totals.get(st, 0) + cnt

    oldest_pending = (
        OutboxDelivery.objects.filter(
            status__in=[OutboxDelivery.STATUS_PENDING, OutboxDelivery.STATUS_RETRY]
        )
        .aggregate(oldest=Min("created_at"))
        .get("oldest")
    )
    oldest_pending_age_sec = (
        int((now - oldest_pending).total_seconds()) if oldest_pending else 0
    )

    accepted_total = totals.get(OutboxDelivery.STATUS_ACCEPTED, 0) + totals.get(
        OutboxDelivery.STATUS_CONFIRMED, 0
    )
    terminal_errors = totals.get(OutboxDelivery.STATUS_FAILED, 0) + totals.get(
        OutboxDelivery.STATUS_EXPIRED, 0
    )
    denominator = accepted_total + terminal_errors
    acceptance_rate = round((accepted_total / denominator) * 100, 2) if denominator > 0 else None

    return {
        "enabled_destinations": get_enabled_destinations(),
        "tracking_flags": {
            "environment": str(getattr(settings, "TRACKING_ENVIRONMENT", "test") or "test").strip().lower(),
            "validate_only": bool(getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True)),
            "p2_enabled": bool(getattr(settings, "TRACKING_CAPI_P2_ENABLED", False)),
            "min_occurred_at": str(getattr(settings, "TRACKING_CAPI_MIN_OCCURRED_AT", "") or "").strip() or None,
            "destinations": {
                "google": is_destination_enabled(OutboxDelivery.DEST_GOOGLE),
                "meta": is_destination_enabled(OutboxDelivery.DEST_META),
                "openai": is_destination_enabled(OutboxDelivery.DEST_OPENAI),
            },
        },
        "totals_by_status": totals,
        "by_destination": by_destination,
        "oldest_pending_age_seconds": oldest_pending_age_sec,
        "acceptance_rate_percent": acceptance_rate,
        "generated_at": now.isoformat(),
    }


def get_outbox_detailed_inventory() -> dict:
    """
    Inventaire quantifié complet sans aucune PII (TR07 & TR04) :
    - BusinessEvent par environnement / type / origine / service / consentement / jour
    - OutboxDelivery par régie / statut / environnement / jour / origine / consentement / motif
    - Compteurs anonymes d'exclusion SAV & Recrutement (ContactLead vs BusinessEvent)
    - Politique de reprise exacte du worker (zéro reprise historique non autorisée)
    """
    from collections import Counter
    from .models import ContactLead

    now = timezone.now()
    be_rows = []
    be_counter = Counter()
    be_services = Counter()

    for ev in BusinessEvent.objects.all().only(
        "event_id", "event_type", "entity_namespace", "occurred_at",
        "environment", "eligibility", "consent_granted", "consent_revoked_at", "payload"
    ):
        day = ev.occurred_at.date().isoformat() if ev.occurred_at else "unknown"
        svc = str((ev.payload or {}).get("service") or "none").strip().lower()
        revoked = ev.consent_revoked_at is not None
        be_counter[(ev.environment, ev.event_type, ev.entity_namespace, svc, bool(ev.eligibility), bool(ev.consent_granted), revoked, day)] += 1
        be_services[svc] += 1

    for (env, etype, ns, svc, elig, cg, rev, day), cnt in sorted(be_counter.items()):
        be_rows.append({
            "environment": env,
            "event_type": etype,
            "origin": ns,
            "service": svc,
            "eligibility": elig,
            "consent_granted": cg,
            "consent_revoked": rev,
            "day": day,
            "count": cnt,
        })

    deliv_counter = Counter()
    oldest_pending_item = None
    next_due_retry = None
    total_deliveries = 0

    for d in OutboxDelivery.objects.select_related("event").order_by("created_at"):
        total_deliveries += 1
        ev = d.event
        day = ev.occurred_at.date().isoformat() if ev.occurred_at else "unknown"
        svc = str((ev.payload or {}).get("service") or "none").strip().lower()
        reason = d.last_error_code or ("none" if d.status in (OutboxDelivery.STATUS_ACCEPTED, OutboxDelivery.STATUS_CONFIRMED) else d.status)
        deliv_counter[(d.destination, d.status, ev.environment, day, ev.entity_namespace, svc, bool(ev.consent_granted), reason)] += 1

        if d.status in (OutboxDelivery.STATUS_PENDING, OutboxDelivery.STATUS_RETRY):
            if oldest_pending_item is None:
                oldest_pending_item = {
                    "destination": d.destination,
                    "status": d.status,
                    "environment": ev.environment,
                    "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                    "attempt_count": d.attempt_count,
                    "next_retry_at": d.next_retry_at.isoformat() if d.next_retry_at else None,
                    "expires_at": d.expires_at.isoformat() if d.expires_at else None,
                }
            if d.next_retry_at and (next_due_retry is None or d.next_retry_at < next_due_retry):
                next_due_retry = d.next_retry_at

    deliv_rows = [
        {
            "destination": dest,
            "status": st,
            "environment": env,
            "day": day,
            "origin": ns,
            "service": svc,
            "consent_granted": cg,
            "reason": reason,
            "count": cnt,
        }
        for (dest, st, env, day, ns, svc, cg, reason), cnt in sorted(deliv_counter.items())
    ]

    excluded_leads_counts = {
        "sav_leads_total": ContactLead.objects.filter(Q(segment=ContactLead.SAV) | Q(channel=ContactLead.CHANNEL_SAV)).count(),
        "recruitment_leads_total": ContactLead.objects.filter(Q(segment=ContactLead.CANDIDAT) | Q(channel=ContactLead.CHANNEL_RECRUITMENT)).count(),
        "excluded_leads_with_event_id": ContactLead.objects.filter(
            Q(segment__in=[ContactLead.SAV, ContactLead.CANDIDAT]) | Q(channel__in=[ContactLead.CHANNEL_SAV, ContactLead.CHANNEL_RECRUITMENT])
        ).exclude(event_id__isnull=True).exclude(event_id="").count(),
        "business_events_for_non_commercial_service": sum(
            cnt for svc, cnt in be_services.items() if svc not in COMMERCIAL_LEAD_SERVICE_CODES
        ),
    }

    return {
        "generated_at": now.isoformat(),
        "business_events_total": sum(be_counter.values()),
        "business_events_breakdown": be_rows,
        "outbox_deliveries_total": total_deliveries,
        "outbox_deliveries_breakdown": deliv_rows,
        "oldest_pending_or_retry": oldest_pending_item,
        "next_retry_at": next_due_retry.isoformat() if next_due_retry else None,
        "exclusion_proof_counts": excluded_leads_counts,
        "replay_policy": {
            "claims_only_statuses": ["pending", "retry", "processing(expired_lease)"],
            "never_replays_statuses": ["blocked", "accepted", "confirmed", "failed", "expired"],
            "enqueues_when_destination_disabled": False,
            "blocks_non_production_events_in_prod": True,
            "min_occurred_at_cutoff": str(getattr(settings, "TRACKING_CAPI_MIN_OCCURRED_AT", "") or "").strip() or None,
            "expiry_windows_days": DESTINATION_EXPIRY_DAYS,
            "rechecks_before_every_http_call": [
                "eligibility",
                "consent_granted",
                "consent_revoked_at is None",
                "environment == production",
                "occurred_at >= TRACKING_CAPI_MIN_OCCURRED_AT (if set)",
                "destination_enabled_flag",
                "now < expires_at",
            ],
        },
    }


def get_crm_and_cndp_audit_snapshot() -> dict:
    """
    Relevé strictement lecture seule et 100 % expurgé (0 PII) pour clore :
    - CRM01 : rapprochement indexé #169/#170/#171 (service, ville, fréquence, prix, statut, source, consentement, marqueurs).
    - CRM04 : dépendances des essais V5 #154–#161 / clients #132–#134 + compteurs anonymisés demandes / abonnements / ContactLead.
    - CNDP01 : inventaire anonymisé des pièces jointes privées (Vercel Blob Paris cdg1 vs Tigris).
    """
    from collections import Counter
    from .models import ContactLead, Demande, Document, NRPLog, PrivateAttachment
    from finance.models import Facture, Paiement

    now = timezone.now()

    # 1. CRM01 — Demandes #169, #170, #171 (strictement sans PII)
    recent_v6 = []
    for d in Demande.objects.select_related("client").filter(pk__in=[169, 170, 171]).order_by("pk"):
        attr = d.marketing_attribution if isinstance(d.marketing_attribution, dict) else {}
        tech = attr.get("technical_ids") if isinstance(attr.get("technical_ids"), dict) else {}
        fd = d.formulaire_data if isinstance(d.formulaire_data, dict) else {}
        recent_v6.append({
            "demande_id": d.pk,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "service": d.service,
            "segment": d.segment,
            "city": (d.client.city if d.client else "") or fd.get("city") or "",
            "frequency": d.frequency,
            "frequency_label": d.frequency_label,
            "prix": float(d.prix) if d.prix is not None else None,
            "is_devis": bool(d.is_devis),
            "statut": d.statut,
            "statut_paiement": d.statut_paiement,
            "stored_source_label": attr.get("source_label") or "",
            "utm_source": attr.get("utm_source") or "",
            "utm_medium": attr.get("utm_medium") or "",
            "has_utm_campaign": bool(attr.get("utm_campaign") or attr.get("campaign")),
            "consent_granted": attr.get("consent_granted"),
            "markers_present": {
                "gclid": bool(tech.get("gclid")),
                "gbraid": bool(tech.get("gbraid")),
                "wbraid": bool(tech.get("wbraid")),
                "fbclid": bool(tech.get("fbclid")),
                "oppref": bool(tech.get("oppref")),
                "obref": bool(tech.get("obref")),
            },
            "documents_count": d.documents.count(),
        })

    # 2. CRM04 — Inventaire dépendances essais V5 #154–#161 et clients #132–#134 (0 modification)
    test_ids = list(range(154, 162))
    test_client_ids = [132, 133, 134]
    test_demandes_qs = Demande.objects.filter(pk__in=test_ids)
    test_deps = {
        "demandes_found_ids": list(test_demandes_qs.order_by("pk").values_list("pk", flat=True)),
        "linked_client_ids": sorted(set(test_demandes_qs.exclude(client_id__isnull=True).values_list("client_id", flat=True))),
        "factures_count": Facture.objects.filter(Q(demande_id__in=test_ids) | Q(client_id__in=test_client_ids)).count(),
        "paiements_count": Paiement.objects.filter(
            Q(facture__demande_id__in=test_ids) | Q(facture__client_id__in=test_client_ids)
        ).count(),
        "child_demandes_count": Demande.objects.filter(parent_demande_id__in=test_ids).count(),
        "documents_count": Document.objects.filter(demande_id__in=test_ids).count(),
        "attachments_count": PrivateAttachment.objects.filter(demande_id__in=test_ids).count(),
        "nrp_logs_count": NRPLog.objects.filter(demande_id__in=test_ids).count(),
        "non_test_demandes_on_clients_132_134": Demande.objects.filter(client_id__in=test_client_ids).exclude(pk__in=test_ids).count(),
    }

    demande_statuts = dict(
        Counter(Demande.objects.values_list("statut", flat=True))
    )
    abo_counts = {
        "total_parent_abonnements": Demande.objects.filter(frequency=Demande.ABONNEMENT, parent_demande__isnull=True).count(),
        "active_validated_abonnements": Demande.objects.filter(
            frequency=Demande.ABONNEMENT,
            parent_demande__isnull=True,
        ).exclude(statut__in=[Demande.EN_ATTENTE, Demande.ANNULE, Demande.RESILIE]).count(),
        "pending_abonnements": Demande.objects.filter(
            frequency=Demande.ABONNEMENT,
            parent_demande__isnull=True,
            statut=Demande.EN_ATTENTE,
        ).count(),
    }
    leads_by_channel = dict(
        Counter(ContactLead.objects.values_list("channel", flat=True))
    )
    leads_converted_count = ContactLead.objects.filter(converted_demande__isnull=False).count()

    # 3. CNDP01 — Inventaire pièces jointes par type & backend (0 PII, 0 nom de fichier)
    att_breakdown = []
    att_counter = Counter()
    for att in PrivateAttachment.objects.all().only("form_type", "storage_backend", "expires_at", "created_at"):
        expired = bool(att.expires_at and att.expires_at < now)
        within_180d = bool(
            att.expires_at and att.created_at and (att.expires_at - att.created_at) <= timedelta(days=180, minutes=5)
        )
        att_counter[(att.form_type, att.storage_backend, expired, within_180d)] += 1
    for (ftype, backend, expired, w180), cnt in sorted(att_counter.items()):
        att_breakdown.append({
            "form_type": ftype,
            "storage_backend": backend,
            "is_expired": expired,
            "retention_le_180d": w180,
            "count": cnt,
        })

    return {
        "generated_at": now.isoformat(),
        "crm01_recent_demandes_169_171": recent_v6,
        "crm04_v5_tests_154_161_dependencies": test_deps,
        "crm04_counters": {
            "demandes_total": Demande.objects.count(),
            "demandes_by_statut": demande_statuts,
            "abonnements": abo_counts,
            "contact_leads_total": ContactLead.objects.count(),
            "contact_leads_by_channel": leads_by_channel,
            "contact_leads_converted_count": leads_converted_count,
        },
        "cndp01_private_attachments_inventory": att_breakdown,
    }
