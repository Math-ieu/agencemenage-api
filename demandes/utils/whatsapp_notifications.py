"""
Orchestration des notifications WhatsApp (360Dialog) lors des réservations / demandes publiques :
- Client : template `confirmation_reservation` (9 paramètres)
- Agence : template `notification_interne` (6 paramètres) sur les numéros configurés dans SiteConfig
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.conf import settings

from demandes.utils.whatsapp import WhatsAppService

logger = logging.getLogger(__name__)

CASABLANCA_TZ = ZoneInfo("Africa/Casablanca")
DEFAULT_AGENCY_WHATSAPP_NUMBERS = [
    "+212664331463",
    "+212664267811",
    "+212664226790",
    "+212619900923",
]

DAY_PREFIX_FR = {
    0: "Lun.",
    1: "Mar.",
    2: "Mer.",
    3: "Jeu.",
    4: "Ven.",
    5: "Sam.",
    6: "Dim.",
}


def get_agency_whatsapp_recipients() -> list[str]:
    """
    Récupère les numéros WhatsApp internes depuis SiteConfig.whatsapp_notification_numbers,
    avec repli sur settings.AGENCY_WHATSAPP_NOTIFICATION_NUMBERS puis les numéros historiques.
    """
    raw_numbers: list[str] = []
    try:
        from site_settings.views import get_site_config
        config = get_site_config()
        val = getattr(config, "whatsapp_notification_numbers", None)
        if isinstance(val, list):
            raw_numbers = [str(n).strip() for n in val if str(n).strip()]
    except Exception as exc:
        logger.warning("Impossible de lire SiteConfig.whatsapp_notification_numbers : %s", exc)

    if not raw_numbers:
        env_nums = getattr(settings, "AGENCY_WHATSAPP_NOTIFICATION_NUMBERS", None) or []
        raw_numbers = [str(n).strip() for n in env_nums if str(n).strip()]

    if not raw_numbers:
        raw_numbers = list(DEFAULT_AGENCY_WHATSAPP_NUMBERS)

    seen: set[str] = set()
    out: list[str] = []
    for num in raw_numbers:
        key = num.replace(" ", "")
        if key not in seen:
            seen.add(key)
            out.append(num)
    return out


def _format_money_number(val) -> str:
    num = Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if num == int(num):
        return f"{int(num):,}".replace(",", " ")
    return f"{num:,.2f}".replace(",", " ").replace(".", ",")


def _format_date_with_day(val) -> str:
    if not val:
        return "À définir"
    if isinstance(val, datetime):
        d = val.astimezone(CASABLANCA_TZ).date() if val.tzinfo else val.date()
    elif isinstance(val, date):
        d = val
    else:
        raw = str(val).strip()[:10]
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            return str(val).strip() or "À définir"
    prefix = DAY_PREFIX_FR.get(d.weekday(), "")
    return f"{prefix} {d.strftime('%d/%m/%Y')}".strip()


def _format_time_slot(demande, fd: dict) -> str:
    fixed = (demande.heure_intervention or fd.get("fixed_time") or "").strip()
    if fixed:
        return fixed
    pref = (demande.preference_horaire or fd.get("scheduling_slot") or fd.get("scheduling_type") or "").strip()
    aliases = {
        "matin": "Le matin",
        "apres": "L'après-midi",
        "apres_midi": "L'après-midi",
        "flexible": "Flexible",
        "Flexible": "Flexible",
    }
    return aliases.get(pref, pref or "-")


def _format_duration(fd: dict, server_quote: dict) -> str:
    raw = server_quote.get("hours") if server_quote.get("hours") is not None else fd.get("hours")
    if raw is None or raw == "":
        return "-"
    try:
        num = float(raw)
        if num == int(num):
            n_int = int(num)
            return f"{n_int} {'heures' if n_int > 1 else 'heure'}"
        return f"{raw} heures"
    except (ValueError, TypeError):
        return str(raw).strip() or "-"


def _format_people(fd: dict, server_quote: dict) -> str:
    raw = (
        server_quote.get("people")
        if server_quote.get("people") is not None
        else (fd.get("people") if fd.get("people") is not None else fd.get("agents"))
    )
    if raw is None or raw == "":
        return "-"
    return str(raw).strip() or "-"


def _format_options(fd: dict, is_b2b: bool) -> str:
    opts: list[str] = []
    if fd.get("products"):
        opts.append("Produits de ménage" if is_b2b else "Kit produits ménagers")
    if fd.get("cloths") and not is_b2b:
        opts.append("Torchons et lavettes")
    if fd.get("grand_enabled"):
        opts.append("Grand Ménage mensuel associé")
    for list_key in ("special_works", "extras"):
        items = fd.get(list_key)
        if isinstance(items, list):
            opts.extend(str(item).strip() for item in items if str(item).strip())
    return ", ".join(opts) if opts else "Aucun"


def _format_price_for_whatsapp(demande, fd: dict, server_quote: dict, is_b2b: bool) -> str:
    from demandes.pricing_engine import extract_subscription_prorata_info

    if demande.is_devis or demande.prix is None:
        return "Sur devis HT" if is_b2b else "Sur devis"

    is_sub = demande.frequency == demande.ABONNEMENT
    prorata_info = (
        extract_subscription_prorata_info(server_quote, fd, fallback_date=getattr(demande, "date_intervention", None))
        if is_sub
        else None
    )
    is_prorata = bool(prorata_info and prorata_info.get("is_start_month_prorata"))
    recurring_total = prorata_info.get("recurring_monthly_total") if prorata_info else None
    excludes_travel = bool(server_quote.get("price_excludes_travel") or fd.get("price_excludes_travel"))
    travel_note = " (hors déplacement)" if excludes_travel else ""
    tax_mode = server_quote.get("tax_mode") or fd.get("tax_mode") or ("HT" if is_b2b else "TTC")

    if is_sub and is_prorata:
        s_name = prorata_info.get("start_month_name") or "1er mois"
        s_cnt = prorata_info.get("start_month_count") or 0
        cnt_lbl = f"{s_cnt} passage{'s' if s_cnt > 1 else ''}" if s_cnt else "prorata"
        if tax_mode == "HT":
            ht_dec = Decimal(str(demande.prix)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ttc_dec = (ht_dec * Decimal("1.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            rec_part = ""
            if recurring_total is not None:
                rec_ht = Decimal(str(recurring_total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rec_ttc = (rec_ht * Decimal("1.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rec_part = f" — Mensuel récurrent : {_format_money_number(rec_ttc)} MAD TTC/mois ({_format_money_number(rec_ht)} MAD HT)"
            return f"{_format_money_number(ttc_dec)} MAD TTC ({_format_money_number(ht_dec)} MAD HT + TVA 20%, prorata {s_name} · {cnt_lbl}){rec_part}{travel_note}"

        rec_part = ""
        if recurring_total is not None:
            rec_part = f" — Mensuel récurrent : {_format_money_number(recurring_total)} MAD TTC/mois"
        return f"{_format_money_number(demande.prix)} MAD TTC (prorata {s_name} · {cnt_lbl}){rec_part}{travel_note}"

    sub_suffix = "/mois" if is_sub else ""
    if tax_mode == "HT":
        ht_dec = Decimal(str(demande.prix)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ttc_dec = (ht_dec * Decimal("1.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{_format_money_number(ttc_dec)} MAD TTC{sub_suffix} ({_format_money_number(ht_dec)} MAD HT + TVA 20%){travel_note}"

    return f"{_format_money_number(demande.prix)} MAD TTC{sub_suffix}{travel_note}"


def build_demande_whatsapp_jobs(demande_id: int) -> list[dict]:
    """
    Construit la liste des messages WhatsApp à envoyer pour une nouvelle Demande :
    - 1 message client (`confirmation_reservation`)
    - N messages agence (`notification_interne`)
    """
    from demandes.models import Demande

    demande = Demande.objects.select_related("client").filter(pk=demande_id).first()
    if not demande:
        return []

    client = demande.client
    fd = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
    server_quote = fd.get("server_pricing_v6") if isinstance(fd.get("server_pricing_v6"), dict) else {}
    is_b2b = demande.segment == Demande.ENTREPRISE
    is_sub = demande.frequency == demande.ABONNEMENT

    person_name = f"{client.first_name or ''} {client.last_name or ''}".strip() if client else ""
    entity_name = ((client.entity_name if client else "") or fd.get("company") or "").strip()
    if entity_name and person_name and entity_name != person_name:
        display_name = f"{entity_name} ({person_name})"
    else:
        display_name = entity_name or person_name or (client.display_name if client else "Client")

    service_name = demande.service or "Prestation"
    frequency_display = (
        demande.frequency_label
        or ("Abonnement" if is_sub else "Une fois")
    )
    duration_display = _format_duration(fd, server_quote)
    people_display = _format_people(fd, server_quote)
    date_display = _format_date_with_day(demande.date_intervention or fd.get("start_date") or fd.get("deadline"))
    time_display = _format_time_slot(demande, fd)
    options_display = _format_options(fd, is_b2b)
    price_display = _format_price_for_whatsapp(demande, fd, server_quote, is_b2b)

    jobs: list[dict] = []

    # 1. Notification client (`confirmation_reservation` — 9 paramètres)
    client_target = ((client.whatsapp if client else "") or (client.phone if client else "")).strip()
    if client_target:
        jobs.append({
            "role": "client",
            "to": client_target,
            "template_name": "confirmation_reservation",
            "variables": [
                display_name,
                service_name,
                frequency_display,
                duration_display,
                people_display,
                date_display,
                time_display,
                options_display,
                price_display,
            ],
        })

    # 2. Notifications agence (`notification_interne` — 6 paramètres)
    city = ((client.city if client else "") or fd.get("city") or fd.get("cities") or "").strip()
    neighborhood = ((client.neighborhood if client else "") or fd.get("quartier") or "").strip()
    if city and neighborhood and neighborhood != city:
        location_display = f"{city} - {neighborhood}"
    else:
        location_display = city or neighborhood or "Non précisé"

    when_display = f"{date_display} à {time_display}" if date_display != "À définir" else (time_display if time_display != "-" else "Date à définir")
    agency_service = f"[ABONNEMENT] {service_name}" if is_sub else service_name
    client_phone_display = ((client.phone if client else "") or client_target or "-").strip()

    for staff_number in get_agency_whatsapp_recipients():
        jobs.append({
            "role": "agency",
            "to": staff_number,
            "template_name": "notification_interne",
            "variables": [
                display_name,
                client_phone_display,
                agency_service,
                when_display,
                location_display,
                price_display,
            ],
        })

    return jobs


def execute_whatsapp_job(job: dict) -> bool:
    result = WhatsAppService.send_template_message(
        to=job["to"],
        template_name=job["template_name"],
        variables=job["variables"],
    )
    return bool(result)
