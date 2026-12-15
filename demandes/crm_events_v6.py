"""
Socle CRM & Finance P2 — Émission atomique des 12 transitions internes & calcul CPL / CAC / ROAS.
Références : Avenant Tracking RC3 V1.0 — TR-13, TR-14, A1_Matrice_evenements.csv, R64 à R68.

Règles strictes :
- Aucun nouvel événement `generate_lead` lors des transitions CRM.
- Aucune donnée sensible ou texte libre (`avis_annulation`, `commercial_notes`, etc.) dans les payloads.
- Aucun recalcul de ROAS/CPL/CAC à partir de conversions déclarées par les régies ; tout en MAD.
- Dénominateur à 0 -> `None` (affiché N/A en front).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .attribution import normalize_marketing_attribution
from .models import BusinessEvent, ContactLead, Demande
from .outbox import record_business_event_and_outbox_atomic
from .tracking_v6 import generate_event_id

logger = logging.getLogger(__name__)

ALLOWED_CANCEL_REASONS = {
    "client_request",
    "price_objection",
    "schedule_conflict",
    "intervention_only",
    "quality_issue",
    "duplicate",
    "no_show",
    "other",
}

ALLOWED_LOST_REASONS = {
    "unreachable",
    "budget",
    "outside_zone",
    "no_need",
    "competitor",
    "duplicate",
    "archived",
    "other",
}

ALLOWED_REFUND_REASONS = {
    "refund",
    "facture_cancelled",
    "commercial_gesture",
    "overpayment",
    "other",
}


def _to_float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(Decimal(str(val)))
        return round(num, 2)
    except Exception:
        return None


def safe_reason_code(raw: str | None, *, kind: str = "cancel") -> str:
    """Normalise un motif en code fermé strict sans jamais exposer de texte libre."""
    text = str(raw or "").strip().lower()
    if kind == "lost":
        if text in ALLOWED_LOST_REASONS:
            return text
        if any(k in text for k in ("injoignable", "repond pas", "répond pas", "no answer")):
            return "unreachable"
        if any(k in text for k in ("prix", "budget", "cher", "tarif")):
            return "budget"
        if any(k in text for k in ("zone", "ville", "hors secteur")):
            return "outside_zone"
        if any(k in text for k in ("doublon", "duplicate")):
            return "duplicate"
        if any(k in text for k in ("concurren",)):
            return "competitor"
        if text:
            return "archived"
        return "other"

    if kind == "refund":
        if text in ALLOWED_REFUND_REASONS:
            return text
        if "annul" in text:
            return "facture_cancelled"
        if "geste" in text:
            return "commercial_gesture"
        if "trop" in text or "overpay" in text:
            return "overpayment"
        return "refund"

    if text in ALLOWED_CANCEL_REASONS:
        return text
    if text == "intervention":
        return "intervention_only"
    if any(k in text for k in ("prix", "tarif", "cher", "budget")):
        return "price_objection"
    if any(k in text for k in ("date", "horaire", "report", "disponib")):
        return "schedule_conflict"
    if any(k in text for k in ("doublon", "duplicate")):
        return "duplicate"
    if any(k in text for k in ("absent", "no_show", "no show")):
        return "no_show"
    if any(k in text for k in ("qualit",)):
        return "quality_issue"
    if text or text == "besoin":
        return "client_request"
    return "other"


def _extract_demande_city(demande: Demande) -> str:
    fdata = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
    city = (
        fdata.get("city")
        or fdata.get("ville")
        or (demande.client.city if demande.client_id and demande.client else "")
        or ""
    )
    return str(city).strip()[:80]


def resolve_attribution_for_demande(demande: Demande | None) -> dict:
    if not demande:
        return {}
    raw = demande.marketing_attribution if isinstance(demande.marketing_attribution, dict) else {}
    if not raw and demande.parent_demande_id and demande.parent_demande:
        parent_attr = demande.parent_demande.marketing_attribution
        if isinstance(parent_attr, dict):
            raw = parent_attr
    return raw


def resolve_attribution_for_lead(lead: ContactLead | None) -> dict:
    if not lead:
        return {}
    raw = lead.marketing_attribution if isinstance(lead.marketing_attribution, dict) else {}
    if raw and raw.get("source_label"):
        return raw
    return normalize_marketing_attribution(
        raw,
        fallback_fields={
            "utm_source": lead.utm_source,
            "utm_medium": lead.utm_medium,
            "utm_campaign": lead.utm_campaign,
            "utm_content": lead.utm_content,
            "utm_term": lead.utm_term,
            "gclid": lead.gclid,
            "gbraid": lead.gbraid,
            "wbraid": lead.wbraid,
            "fbclid": lead.fbclid,
            "landing_url": lead.landing_url,
            "referrer": lead.referrer,
        },
    )


def resolve_attribution_for_facture(facture) -> dict:
    if getattr(facture, "demande_id", None) and facture.demande:
        attr = resolve_attribution_for_demande(facture.demande)
        if attr:
            return attr
    if getattr(facture, "client_id", None) and facture.client:
        first_dem = (
            facture.client.demandes.filter(parent_demande__isnull=True)
            .exclude(marketing_attribution={})
            .order_by("created_at")
            .first()
        )
        if first_dem and isinstance(first_dem.marketing_attribution, dict):
            return first_dem.marketing_attribution
    return {}


def emit_lead_qualified(lead: ContactLead, *, occurred_at=None) -> BusinessEvent | None:
    if not lead or not lead.pk or not lead.is_commercial_lead:
        return None
    if lead.statut not in (ContactLead.QUALIFIE, ContactLead.CONVERTI):
        return None
    payload = {
        "lead_id": lead.pk,
        "service": str(lead.service or "")[:120],
        "segment": str(lead.segment or "")[:32],
        "city": str(lead.city or "")[:80],
        "channel": str(lead.channel or "")[:32],
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="lead_qualified",
        entity_namespace="contact_lead",
        entity_id=lead.pk,
        transition_key="lead_qualified",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(lead, "request_id", "") or ""),
        attribution=resolve_attribution_for_lead(lead),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_lead_lost(lead: ContactLead, *, reason_raw: str = "", occurred_at=None) -> BusinessEvent | None:
    if not lead or not lead.pk or not lead.is_commercial_lead:
        return None
    if lead.converted_demande_id is not None:
        return None
    if lead.statut != ContactLead.ARCHIVE:
        return None
    payload = {
        "lead_id": lead.pk,
        "service": str(lead.service or "")[:120],
        "segment": str(lead.segment or "")[:32],
        "city": str(lead.city or "")[:80],
        "reason_code": safe_reason_code(reason_raw, kind="lost"),
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="lead_lost",
        entity_namespace="contact_lead",
        entity_id=lead.pk,
        transition_key="lead_lost",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(lead, "request_id", "") or ""),
        attribution=resolve_attribution_for_lead(lead),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_quote_sent(demande: Demande, *, occurred_at=None) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    if demande.devis_statut != Demande.DEVIS_ENVOYE:
        return None
    quote_val = _to_float_or_none(demande.montant_devis if demande.montant_devis is not None else demande.prix)
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "quote_value": quote_val,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="quote_sent",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key="quote_sent",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_quote_accepted(demande: Demande, *, occurred_at=None) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    if demande.devis_statut != Demande.DEVIS_ACCEPTE:
        return None
    quote_val = _to_float_or_none(demande.montant_devis if demande.montant_devis is not None else demande.prix)
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "quote_value": quote_val,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="quote_accepted",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key="quote_accepted",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_booking_confirmed(demande: Demande, *, occurred_at=None) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    confirmed_statuts = (Demande.ENCOURS, Demande.PRES_CONFIRMEE, Demande.TERMINE)
    if demande.statut not in confirmed_statuts:
        return None
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "frequency": str(demande.frequency or "")[:32],
        "booking_value": _to_float_or_none(demande.prix),
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="booking_confirmed",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key="booking_confirmed",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_subscription_created(demande: Demande, *, realized_value=None, occurred_at=None) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    if demande.frequency != Demande.ABONNEMENT:
        return None
    val = _to_float_or_none(realized_value if realized_value is not None else demande.prix)
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "value": val,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="subscription_created",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key="subscription_created",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_subscription_renewed(
    demande: Demande,
    *,
    cycle_key: str,
    realized_value=None,
    occurred_at=None,
) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    if demande.frequency != Demande.ABONNEMENT:
        return None
    clean_cycle = str(cycle_key or "").strip()[:36]
    if not clean_cycle:
        return None
    val = _to_float_or_none(realized_value if realized_value is not None else demande.prix)
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "cycle_key": clean_cycle,
        "value": val,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="subscription_renewed",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key=f"subscription_renewed:{clean_cycle}",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_booking_cancelled(
    demande: Demande,
    *,
    reason_raw: str = "",
    cancel_type: str = "",
    occurred_at=None,
) -> BusinessEvent | None:
    if not demande or not demande.pk or demande.parent_demande_id is not None:
        return None
    if demande.statut not in (Demande.ANNULE, Demande.RESILIE):
        return None
    reason_code = safe_reason_code(cancel_type or reason_raw, kind="cancel")
    payload = {
        "demande_id": demande.pk,
        "client_id": demande.client_id,
        "service": str(demande.service or "")[:120],
        "segment": str(demande.segment or "")[:32],
        "city": _extract_demande_city(demande),
        "reason_code": reason_code,
        "cancelled_status": demande.statut,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="booking_cancelled",
        entity_namespace="demande",
        entity_id=demande.pk,
        transition_key="booking_cancelled",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or ""),
        attribution=resolve_attribution_for_demande(demande),
        payload=payload,
        eligibility=True,
    )
    return event


def emit_customer_acquired(
    client,
    *,
    sale_id: int | None = None,
    attribution: dict | None = None,
    service: str = "",
    segment: str = "",
    city: str = "",
    value: float | None = None,
    occurred_at=None,
) -> BusinessEvent | None:
    if not client or not getattr(client, "pk", None):
        return None

    from finance.models import Facture

    prior_sales = Facture.objects.filter(client_id=client.pk, montant_total__gt=0).exclude(statut=Facture.ANNULE)
    if sale_id is not None:
        prior_sales = prior_sales.exclude(pk=sale_id)
    if prior_sales.exists():
        return None

    payload = {
        "client_id": client.pk,
        "first_sale_id": sale_id,
        "service": str(service or "")[:120],
        "segment": str(segment or getattr(client, "segment", "") or "")[:32],
        "city": str(city or getattr(client, "city", "") or "")[:80],
        "value": value,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="customer_acquired",
        entity_namespace="client",
        entity_id=client.pk,
        transition_key="customer_acquired",
        occurred_at=occurred_at or timezone.now(),
        attribution=attribution or {},
        payload=payload,
        eligibility=True,
    )
    return event


def emit_sale_recorded(facture, *, occurred_at=None) -> BusinessEvent | None:
    if not facture or not getattr(facture, "pk", None):
        return None

    from finance.models import Facture

    if facture.statut == Facture.ANNULE:
        return None
    amount = _to_float_or_none(facture.montant_total)
    if amount is None or amount <= 0:
        return None

    demande = getattr(facture, "demande", None)
    client = getattr(facture, "client", None)
    service = str(demande.service if demande else facture.source or "")[:120]
    segment = str(demande.segment if demande else getattr(client, "segment", "") or "")[:32]
    city = _extract_demande_city(demande) if demande else str(getattr(client, "city", "") or "")[:80]
    attribution = resolve_attribution_for_facture(facture)
    ts = occurred_at or timezone.now()

    payload = {
        "facture_id": facture.pk,
        "facture_numero": str(facture.numero or "")[:50],
        "demande_id": facture.demande_id,
        "client_id": facture.client_id,
        "service": service,
        "segment": segment,
        "city": city,
        "value": amount,
        "currency": "MAD",
    }

    with transaction.atomic():
        event, _ = record_business_event_and_outbox_atomic(
            event_id=generate_event_id(),
            event_type="sale_recorded",
            entity_namespace="facture",
            entity_id=facture.pk,
            transition_key="sale_recorded",
            occurred_at=ts,
            request_id=str(getattr(demande, "request_id", "") or "") if demande else "",
            attribution=attribution,
            payload=payload,
            eligibility=True,
        )

        if client:
            emit_customer_acquired(
                client,
                sale_id=facture.pk,
                attribution=attribution,
                service=service,
                segment=segment,
                city=city,
                value=amount,
                occurred_at=ts,
            )

        # Si lié à un abonnement parent : 1ère facture assure subscription_created, factures suivantes = subscription_renewed
        if demande and demande.parent_demande_id is None and demande.frequency == Demande.ABONNEMENT:
            prior_sub_sales = (
                Facture.objects.filter(demande_id=demande.pk, montant_total__gt=0)
                .exclude(statut=Facture.ANNULE)
                .exclude(pk=facture.pk)
            )
            if prior_sub_sales.exists():
                emit_subscription_renewed(
                    demande,
                    cycle_key=f"facture:{facture.pk}",
                    realized_value=amount,
                    occurred_at=ts,
                )
            else:
                emit_subscription_created(demande, realized_value=amount, occurred_at=ts)

    return event


def emit_payment_received(paiement, facture=None, *, occurred_at=None) -> BusinessEvent | None:
    if not paiement or not getattr(paiement, "pk", None):
        return None
    fact = facture or getattr(paiement, "facture", None)
    if not fact:
        return None
    amount = _to_float_or_none(paiement.montant)
    if amount is None or amount <= 0:
        return None

    demande = getattr(fact, "demande", None)
    client = getattr(fact, "client", None)
    service = str(demande.service if demande else fact.source or "")[:120]
    segment = str(demande.segment if demande else getattr(client, "segment", "") or "")[:32]
    city = _extract_demande_city(demande) if demande else str(getattr(client, "city", "") or "")[:80]
    attribution = resolve_attribution_for_facture(fact)

    payload = {
        "paiement_id": paiement.pk,
        "facture_id": fact.pk,
        "demande_id": fact.demande_id,
        "client_id": fact.client_id,
        "mode": str(paiement.mode or "")[:20],
        "service": service,
        "segment": segment,
        "city": city,
        "value": amount,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="payment_received",
        entity_namespace="paiement",
        entity_id=paiement.pk,
        transition_key="payment_received",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(demande, "request_id", "") or "") if demande else "",
        attribution=attribution,
        payload=payload,
        eligibility=True,
    )
    return event


def emit_refund_recorded(
    *,
    refund_key: str,
    amount,
    facture=None,
    demande: Demande | None = None,
    client=None,
    reason_raw: str = "refund",
    occurred_at=None,
) -> BusinessEvent | None:
    val = _to_float_or_none(amount)
    if val is None or val <= 0:
        return None

    fact_demande = getattr(facture, "demande", None) if facture else None
    dem = demande or fact_demande
    cli = client or (getattr(facture, "client", None) if facture else (getattr(dem, "client", None) if dem else None))

    if facture:
        attribution = resolve_attribution_for_facture(facture)
    elif dem:
        attribution = resolve_attribution_for_demande(dem)
    else:
        attribution = {}

    service = str(
        (dem.service if dem else "")
        or (getattr(facture, "source", "") if facture else "")
        or ""
    )[:120]
    segment = str((dem.segment if dem else "") or (getattr(cli, "segment", "") if cli else "") or "")[:32]
    city = _extract_demande_city(dem) if dem else str(getattr(cli, "city", "") if cli else "")[:80]

    payload = {
        "facture_id": getattr(facture, "pk", None),
        "demande_id": getattr(dem, "pk", None),
        "client_id": getattr(cli, "pk", None),
        "service": service,
        "segment": segment,
        "city": city,
        "reason_code": safe_reason_code(reason_raw, kind="refund"),
        "value": val,
        "currency": "MAD",
    }
    event, _ = record_business_event_and_outbox_atomic(
        event_id=generate_event_id(),
        event_type="refund_recorded",
        entity_namespace="refund",
        entity_id=str(refund_key)[:64],
        transition_key="refund_recorded",
        occurred_at=occurred_at or timezone.now(),
        request_id=str(getattr(dem, "request_id", "") or "") if dem else "",
        attribution=attribution,
        payload=payload,
        eligibility=True,
    )
    return event


def _ratio_or_none(numerator: float, denominator: float) -> float | None:
    if not denominator or denominator <= 0:
        return None
    return round(numerator / denominator, 2)


def _new_bucket() -> dict[str, Any]:
    return {
        "ad_spend_mad": 0.0,
        "leads_generated": 0,
        "contacts_received": 0,
        "leads_qualified": 0,
        "leads_lost": 0,
        "quotes_sent": 0,
        "quotes_accepted": 0,
        "bookings_confirmed": 0,
        "bookings_cancelled": 0,
        "subscriptions_created": 0,
        "subscriptions_renewed": 0,
        "customers_acquired": 0,
        "sales_count": 0,
        "realized_revenue_mad": 0.0,
        "collected_revenue_mad": 0.0,
        "refunds_mad": 0.0,
    }


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    spend = round(float(bucket["ad_spend_mad"]), 2)
    realized = round(float(bucket["realized_revenue_mad"]), 2)
    collected = round(float(bucket["collected_revenue_mad"]), 2)
    refunds = round(float(bucket["refunds_mad"]), 2)
    net_realized = round(realized - refunds, 2)
    net_collected = round(collected - refunds, 2)
    margin = round(net_realized - spend, 2)
    leads_total = int(bucket["leads_generated"])
    customers_total = int(bucket["customers_acquired"])

    out = dict(bucket)
    out["ad_spend_mad"] = spend
    out["realized_revenue_mad"] = realized
    out["collected_revenue_mad"] = collected
    out["refunds_mad"] = refunds
    out["net_realized_revenue_mad"] = net_realized
    out["net_collected_mad"] = net_collected
    out["margin_mad"] = margin
    out["cpl_mad"] = _ratio_or_none(spend, leads_total)
    out["cac_mad"] = _ratio_or_none(spend, customers_total)
    out["roas"] = _ratio_or_none(net_realized, spend)
    return out


def compute_cohort_roas_report(
    *,
    month: str | None = None,
    channel: str | None = None,
    service: str | None = None,
    city: str | None = None,
    environment: str | None = None,
) -> dict[str, Any]:
    """
    Agrège uniquement les faits CRM (`BusinessEvent`) et les dépenses (`AdSpendEntry`) en MAD.
    Jamais de somme de conversions déclarées par les régies ; tout dénominateur à 0 retourne `None`.
    """
    from marketing.models import AdSpendEntry

    clean_month = str(month or "").strip()
    clean_channel = str(channel or "").strip()
    clean_service = str(service or "").strip()
    clean_city = str(city or "").strip()

    raw_env = str(environment or getattr(settings, "TRACKING_ENVIRONMENT", "test") or "test").strip().lower()
    ev_qs = BusinessEvent.objects.all()
    if raw_env != "all":
        ev_qs = ev_qs.filter(environment="production" if raw_env == "production" else "test")

    spend_qs = AdSpendEntry.objects.all()
    if clean_month:
        spend_qs = spend_qs.filter(month=clean_month)
    if clean_channel:
        spend_qs = spend_qs.filter(channel__iexact=clean_channel)
    if clean_service:
        spend_qs = spend_qs.filter(service__iexact=clean_service)
    if clean_city:
        spend_qs = spend_qs.filter(city__iexact=clean_city)

    cohort_buckets: dict[tuple[str, str, str, str], dict[str, Any]] = defaultdict(_new_bucket)
    channel_buckets: dict[str, dict[str, Any]] = defaultdict(_new_bucket)
    summary_bucket = _new_bucket()

    def _accumulate_bucket(target: dict[str, Any], event_type: str, val: float):
        if event_type == "generate_lead":
            target["leads_generated"] += 1
        elif event_type == "contact_received":
            target["contacts_received"] += 1
        elif event_type == "lead_qualified":
            target["leads_qualified"] += 1
        elif event_type == "lead_lost":
            target["leads_lost"] += 1
        elif event_type == "quote_sent":
            target["quotes_sent"] += 1
        elif event_type == "quote_accepted":
            target["quotes_accepted"] += 1
        elif event_type == "booking_confirmed":
            target["bookings_confirmed"] += 1
        elif event_type == "booking_cancelled":
            target["bookings_cancelled"] += 1
        elif event_type == "subscription_created":
            target["subscriptions_created"] += 1
        elif event_type == "subscription_renewed":
            target["subscriptions_renewed"] += 1
        elif event_type == "customer_acquired":
            target["customers_acquired"] += 1
        elif event_type == "sale_recorded":
            target["sales_count"] += 1
            target["realized_revenue_mad"] += val
        elif event_type == "payment_received":
            target["collected_revenue_mad"] += val
        elif event_type == "refund_recorded":
            target["refunds_mad"] += val

    for entry in spend_qs:
        key = (
            entry.month,
            str(entry.channel or "Inconnue").strip() or "Inconnue",
            str(entry.service or "").strip(),
            str(entry.city or "").strip(),
        )
        amt = float(entry.spend_mad or 0)
        cohort_buckets[key]["ad_spend_mad"] += amt
        channel_buckets[key[1]]["ad_spend_mad"] += amt
        summary_bucket["ad_spend_mad"] += amt

    for ev in ev_qs.iterator(chunk_size=500):
        dt = ev.occurred_at or ev.created_at
        try:
            ev_month = timezone.localtime(dt).strftime("%Y-%m")
        except Exception:
            ev_month = dt.strftime("%Y-%m") if isinstance(dt, datetime) else ""
        attr = ev.attribution_snapshot if isinstance(ev.attribution_snapshot, dict) else {}
        payload = ev.payload if isinstance(ev.payload, dict) else {}

        ev_channel = str(attr.get("source_label") or "Inconnue").strip() or "Inconnue"
        ev_service = str(payload.get("service") or payload.get("service_category") or "").strip()
        ev_city = str(payload.get("city") or "").strip()

        if clean_month and ev_month != clean_month:
            continue
        if clean_channel and ev_channel.lower() != clean_channel.lower():
            continue
        if clean_service and ev_service.lower() != clean_service.lower():
            continue
        if clean_city and ev_city.lower() != clean_city.lower():
            continue

        val = float(_to_float_or_none(payload.get("value")) or 0.0)
        key = (ev_month, ev_channel, ev_service, ev_city)
        _accumulate_bucket(cohort_buckets[key], ev.event_type, val)
        _accumulate_bucket(channel_buckets[ev_channel], ev.event_type, val)
        _accumulate_bucket(summary_bucket, ev.event_type, val)

    cohorts = []
    for (m, ch, srv, ct), bucket in sorted(cohort_buckets.items(), key=lambda item: item[0], reverse=True):
        row = _finalize_bucket(bucket)
        row.update({"month": m, "channel": ch, "service": srv or "Tous services", "city": ct or "Toutes villes"})
        cohorts.append(row)

    by_channel = []
    for ch, bucket in sorted(channel_buckets.items(), key=lambda item: (-item[1]["realized_revenue_mad"], item[0])):
        row = _finalize_bucket(bucket)
        row["channel"] = ch
        by_channel.append(row)

    return {
        "currency": "MAD",
        "environment": raw_env,
        "filters": {
            "month": clean_month or None,
            "channel": clean_channel or None,
            "service": clean_service or None,
            "city": clean_city or None,
        },
        "summary": _finalize_bucket(summary_bucket),
        "by_channel": by_channel,
        "cohorts": cohorts,
    }
