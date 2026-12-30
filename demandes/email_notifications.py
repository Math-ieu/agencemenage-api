"""
Construction et envoi des e-mails Resend complets à l'agence pour les 13 formulaires V6 RC3
(Demande de prestation / devis et ContactLead / SAV / Recrutement).

Garanties :
- Echappement HTML strict de 100 % des saisies utilisateur (`html.escape`)
- Rendu structuré complet + filet de sécurité ("Catch-All") affichant toute clé résiduelle
- Envoi réel des pièces jointes privées (`PrivateAttachment`) jusqu'à 20 Mo bruts cumulés par e-mail
- Aucun lien direct non authentifié vers le stockage privé (AM43)
"""
from __future__ import annotations

import base64
import html
import logging
import os
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils import timezone

from accounts.emails import get_base_html_template, send_resend_email
from demandes.pricing_engine import extract_subscription_prorata_info

logger = logging.getLogger(__name__)

CASABLANCA_TZ = ZoneInfo("Africa/Casablanca")
DEFAULT_AGENCY_NOTIFICATION_EMAIL = "notification@agencemenage.ma"
MAX_RESEND_ATTACHMENTS_RAW_BYTES = 20 * 1024 * 1024  # 20 Mo bruts -> < 28 Mo Base64 (plafond Resend 40 Mo)

WEEKDAY_NAMES_FR = {
    0: "Dimanche",
    1: "Lundi",
    2: "Mardi",
    3: "Mercredi",
    4: "Jeudi",
    5: "Vendredi",
    6: "Samedi",
}

WEEKDAY_SHORT_FR = {
    0: "Lun.",
    1: "Mar.",
    2: "Mer.",
    3: "Jeu.",
    4: "Ven.",
    5: "Sam.",
    6: "Dim.",
}

GRAND_MONTHS_LABELS = {
    "current": "Ce mois-ci",
    "next": "Le mois prochain",
    "recurring": "Chaque mois (récurrent)",
}

SCHEDULING_SLOT_LABELS = {
    "matin": "Le matin",
    "apres": "L'après-midi",
    "fixed": "Heure fixe",
    "flexible": "Flexible",
}

DIRTINESS_LABELS = {
    "light": "Légèrement sale",
    "medium": "Moyennement sale",
    "heavy": "Très sale",
}

FORMULAIRE_FIELD_LABELS = {
    "mode": "Formule",
    "city": "Ville",
    "ville": "Ville",
    "zone_label": "Quartier / Zone",
    "custom_zone": "Quartier précisé",
    "quartier": "Quartier",
    "property_type": "Type de bien / logement",
    "building_type": "Type de bâtiment",
    "site_type": "Type de sites",
    "surface_m2": "Surface (m²)",
    "surface_band": "Tranche de surface",
    "housing_state_indicative": "État indicatif du logement",
    "dirtiness_level": "État des lieux / salissure",
    "condition": "État du chantier",
    "work_type": "Nature des travaux",
    "work_nature": "Nature des travaux",
    "glazing": "Vitrerie / baies",
    "organization_mode": "Organisation souhaitée",
    "special_works": "Prestations complémentaires",
    "extras": "Options / Prestations complémentaires",
    "sinistre_kind": "Nature du sinistre",
    "safety_label": "Sécurisation des lieux",
    "description": "Description détaillée",
    "access_details": "Contraintes d'accès",
    "access_constraints": "Contraintes d'accès",
    "deadline": "Date de livraison souhaitée",
    "desired_date": "Date d'intervention souhaitée",
    "start_date": "Date de démarrage souhaitée",
    "company": "Entreprise / Raison sociale",
    "sector": "Secteur d'activité",
    "cities": "Ville(s) d'intervention",
    "agents": "Effectif souhaité (agents)",
    "sites": "Nombre de sites",
    "people": "Nombre d'intervenants",
    "hours": "Durée par passage (heures)",
    "scheduling_type": "Type d'horaire",
    "scheduling_slot": "Créneau souhaité",
    "fixed_time": "Heure précise souhaitée",
    "frequency_per_week": "Passages par semaine",
    "weekdays": "Jours d'intervention",
    "products": "Option Produits ménagers",
    "cloths": "Option Torchons & lavettes",
    "grand_enabled": "Grand Ménage associé à l'abonnement",
    "grand_people": "Intervenants (Grand Ménage associé)",
    "grand_hours": "Heures (Grand Ménage associé)",
    "grand_months": "Fréquence du Grand Ménage associé",
    "promo_code": "Code promo saisi",
    "landmark": "Point de repère / indications",
    "ice": "ICE",
    "suggest_rh_360": "Volume >= 40h/sem (éligible Personnel de ménage dédié / Nettoyage clé en main)",
    "notes": "Remarques / précisions client",
}

IGNORED_CATCHALL_KEYS = {
    "facturation",
    "montant_facture",
    "montant_devis",
    "workflow_history",
    "date_overrides",
    "server_pricing_v6",
    "quote_v6",
    "pricing_engine",
    "service_code",
    "audience_selected",
    "source_url",
    "attachments_count",
    "zone_id",
    "zone_fee_ht",
    "price_excludes_travel",
    "zone_requires_review",
    "safety_status",
    "accepted_scope",
    "tax_mode",
    "estimated_total_ht",
    "estimated_tva_20",
    "estimated_total_ttc",
    "marketing_attribution",
    "client_request_id",
    "idempotency_key",
    "event_id",
    "request_id",
    "storage_backend",
    "storage_path",
    "consent_application",
    "consent_future_missions",
    "consent_reference",
    "consent_version",
    "consent_captured_at",
    "consent_language",
    "consent_policy_version",
}


def get_agency_notification_recipients() -> list[str]:
    """Retourne les adresses e-mail de réception agence depuis SiteConfig."""
    raw = ""
    try:
        from site_settings.views import get_site_config
        config = get_site_config()
        raw = getattr(config, "email_notifications", "") or ""
    except Exception as exc:
        logger.warning("Impossible de lire SiteConfig.email_notifications : %s", exc)

    recipients = [
        item.strip()
        for item in raw.replace(";", ",").split(",")
        if item.strip() and "@" in item
    ]
    return recipients or [DEFAULT_AGENCY_NOTIFICATION_EMAIL]


def _esc(val) -> str:
    return html.escape("" if val is None else str(val))


def _format_money(val, suffix: str = "DH") -> str:
    if val is None or val == "":
        return "—"
    try:
        num = Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if num == int(num):
            formatted = f"{int(num):,}".replace(",", " ")
        else:
            formatted = f"{num:,.2f}".replace(",", " ").replace(".", ",")
        return f"{formatted} {suffix}".strip()
    except Exception:
        return str(val)


def _format_date_fr(val) -> str:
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
            return str(val)
    day_prefix = WEEKDAY_SHORT_FR.get(d.weekday(), "")
    return f"{day_prefix} {d.strftime('%d/%m/%Y')}".strip()


def _format_datetime_casablanca(dt) -> str:
    if not dt:
        return "—"
    local_dt = timezone.localtime(dt, CASABLANCA_TZ) if timezone.is_aware(dt) else dt
    return local_dt.strftime("%d/%m/%Y à %H:%M")


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} o"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} Ko".replace(".", ",")
    return f"{size_bytes / (1024 * 1024):.2f} Mo".replace(".", ",")


def _phone_to_wa_digits(raw_phone: str) -> str:
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if digits.startswith("00"):
        digits = digits[2:]
    if re.match(r"^2120[5-7]\d{8}$", digits):
        digits = "212" + digits[4:]
    elif re.match(r"^0[5-7]\d{8}$", digits):
        digits = "212" + digits[1:]
    return digits


def _render_phone_html(phone: str) -> str:
    clean = str(phone or "").strip()
    if not clean:
        return "—"
    tel_href = html.escape(re.sub(r"\s+", "", clean))
    wa_digits = _phone_to_wa_digits(clean)
    wa_part = ""
    if len(wa_digits) >= 8:
        wa_part = (
            f' &nbsp;·&nbsp; <a href="https://wa.me/{html.escape(wa_digits)}" '
            f'style="color:#007e6d;font-weight:600;text-decoration:none;">WhatsApp →</a>'
        )
    return f'<a href="tel:{tel_href}" style="color:#0f172a;font-weight:700;text-decoration:none;">{_esc(clean)}</a>{wa_part}'


def _format_formulaire_value(key: str, val) -> str:
    if val is None or val == "" or val == []:
        return ""
    if isinstance(val, bool):
        return "Oui" if val else "Non"
    if key == "mode":
        return "Abonnement" if str(val) == "subscription" else "Ponctuel (Une fois)"
    if key == "weekdays" and isinstance(val, (list, tuple)):
        labels = [
            WEEKDAY_NAMES_FR.get(int(x), str(x)) if str(x).isdigit() else str(x)
            for x in val
        ]
        return ", ".join(labels)
    if key == "scheduling_slot":
        return SCHEDULING_SLOT_LABELS.get(str(val), str(val))
    if key == "grand_months":
        return GRAND_MONTHS_LABELS.get(str(val), str(val))
    if key == "dirtiness_level":
        return DIRTINESS_LABELS.get(str(val), str(val))
    if key in ("estimated_total_ht", "estimated_tva_20", "estimated_total_ttc", "zone_fee_ht"):
        return _format_money(val, "DH")
    if isinstance(val, (list, tuple)):
        parts = [str(item).strip() for item in val if str(item).strip()]
        return ", ".join(parts)
    if isinstance(val, dict):
        sub_parts = [f"{k}: {v}" for k, v in val.items() if v not in (None, "", [], {})]
        return " | ".join(sub_parts)
    return str(val).strip()


def _render_kv_section(title: str, rows: list[tuple[str, str, bool]], accent: str = "#007e6d") -> str:
    """Construit une section HTML propre ; rows = [(label, html_or_plain_value, is_raw_html)]."""
    valid_rows = [(lbl, val, is_raw) for (lbl, val, is_raw) in rows if val not in (None, "")]
    if not valid_rows:
        return ""

    trs = []
    for idx, (label, value, is_raw) in enumerate(valid_rows):
        bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        rendered_val = value if is_raw else _esc(value).replace("\n", "<br>")
        trs.append(
            f'<tr style="background:{bg};border-bottom:1px solid #e2e8f0;">'
            f'<td style="padding:9px 12px;width:38%;color:#475569;font-size:13px;font-weight:600;vertical-align:top;">{_esc(label)}</td>'
            f'<td style="padding:9px 12px;color:#0f172a;font-size:13px;vertical-align:top;">{rendered_val}</td>'
            f'</tr>'
        )

    return (
        f'<div style="margin:0 0 22px 0;">'
        f'<h3 style="margin:0 0 8px 0;font-size:14px;text-transform:uppercase;letter-spacing:0.04em;'
        f'color:#0f172a;border-left:4px solid {accent};padding-left:10px;">{_esc(title)}</h3>'
        f'<table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;">'
        f'{"".join(trs)}'
        f'</table></div>'
    )


def _render_attribution_section(attr: dict | None, fallback_page: str = "") -> str:
    if not isinstance(attr, dict):
        attr = {}
    rows: list[tuple[str, str, bool]] = []
    source_lbl = attr.get("source_label")
    if source_lbl:
        rows.append(("Provenance", str(source_lbl), False))
    if attr.get("utm_campaign"):
        rows.append(("Campagne", str(attr["utm_campaign"]), False))

    if not rows:
        return ""
    return _render_kv_section("Provenance", rows, accent="#64748b")


def _prepare_attachment_bundle(attachments_qs) -> tuple[list[dict], list[dict]]:
    """
    Lit les pièces jointes privées depuis le stockage et prépare :
    - la liste `resend_attachments` encodée en Base64 (plafonnée à 20 Mo bruts)
      SAUF pour les CV de recrutement (`form_type == 'recrutement'`), qui ne sont jamais transmis
      en pièce jointe e-mail et restent consultables uniquement dans le CRM sécurisé.
    - la liste `meta_rows` pour affichage sobre et métier dans le mail HTML (sans détail technique)
    """
    from config.storage_backends import get_private_attachment_storage

    resend_attachments: list[dict] = []
    meta_rows: list[dict] = []
    cumulative_bytes = 0

    for att in attachments_qs:
        safe_name = os.path.basename(att.original_name or "piece-jointe").replace("\r", "").replace("\n", "")
        # Lien authentifié via le back-office CRM (même origine + session/cookie JWT + RBAC)
        download_url = f"{settings.FRONTEND_URL.rstrip('/')}/attachments/{att.id}"
        is_cv = (att.form_type or "").strip().lower() == "recrutement"
        attached = False
        status_note = ""

        if not is_cv:
            try:
                att_storage = get_private_attachment_storage(getattr(att, "storage_backend", "default"))
                if att_storage.exists(att.storage_path):
                    with att_storage.open(att.storage_path, "rb") as fh:
                        raw_bytes = fh.read()
                    if cumulative_bytes + len(raw_bytes) <= MAX_RESEND_ATTACHMENTS_RAW_BYTES:
                        resend_attachments.append({
                            "filename": safe_name,
                            "content": base64.b64encode(raw_bytes).decode("ascii"),
                        })
                        cumulative_bytes += len(raw_bytes)
                        attached = True
                        status_note = "Joint à cet e-mail"
            except Exception as exc:
                logger.warning("Lecture pièce jointe %s impossible pour Resend : %s", att.id, exc)

        meta_rows.append({
            "name": safe_name,
            "size_human": _format_size(att.size_bytes),
            "is_cv": is_cv,
            "attached": attached,
            "status_note": status_note,
            "download_url": download_url,
        })

    return resend_attachments, meta_rows


def _render_attachments_section(meta_rows: list[dict]) -> str:
    if not meta_rows:
        return ""
    rows: list[tuple[str, str, bool]] = []
    for idx, item in enumerate(meta_rows, start=1):
        note_html = (
            f"<span style='color:#0f766e;font-size:12px;'>{_esc(item['status_note'])}</span><br>"
            if item.get("status_note")
            else ""
        )
        link_label = "Consulter le CV dans le back-office →" if item.get("is_cv") else "Consulter dans le back-office →"
        val_html = (
            f"<strong>{_esc(item['name'])}</strong> ({_esc(item['size_human'])})<br>"
            f"{note_html}"
            f'<a href="{_esc(item["download_url"])}" style="font-size:13px;color:#0369a1;font-weight:600;text-decoration:none;">'
            f"{link_label}</a>"
        )
        label = "CV" if item.get("is_cv") and len(meta_rows) == 1 else f"Pièce jointe #{idx}"
        rows.append((label, val_html, True))
    section_title = "CV du candidat" if len(meta_rows) == 1 and meta_rows[0].get("is_cv") else f"Pièces jointes ({len(meta_rows)})"
    return _render_kv_section(section_title, rows, accent="#0284c7")


def _normalize_tax_mode(raw, is_b2b: bool = False) -> str:
    val = str(raw or "").strip().upper()
    if val == "HT":
        return "HT"
    if val.startswith("TTC"):
        return "TTC"
    return "HT" if is_b2b else "TTC"


def _render_server_pricing_section(demande, quote: dict, fd: dict) -> str:
    if not isinstance(quote, dict) or not quote:
        return ""

    currency = quote.get("currency") or "DH"
    tax_mode = _normalize_tax_mode(quote.get("tax_mode"), is_b2b=(demande.segment == demande.ENTREPRISE))
    rows: list[tuple[str, str, bool]] = [
        ("Formule tarifaire", "Abonnement" if quote.get("mode") == "subscription" else "Prestation ponctuelle", False),
        ("Régime", f"Tarifs {tax_mode}", False),
    ]

    if quote.get("people") is not None and quote.get("hours") is not None:
        rows.append(("Dimensionnement", f"{quote['people']} intervenant(e)(s) × {quote['hours']} h", False))

    if quote.get("mode") == "subscription":
        freq = quote.get("frequency_per_week")
        disc_pct = int(round(float(quote.get("discount_rate") or 0) * 100))
        if freq:
            rows.append(("Fréquence hebdomadaire", f"{freq} passage(s) / semaine (remise main-d'œuvre -{disc_pct}%)", False))
        if quote.get("weekdays"):
            rows.append(("Jours retenus", _format_formulaire_value("weekdays", quote["weekdays"]), False))

    labor = quote.get("labor_total") if quote.get("labor_total") is not None else quote.get("labor_eligible_for_promo")
    if labor is not None:
        rows.append((f"Main-d'œuvre ({tax_mode})", _format_money(labor, currency), False))

    if quote.get("options_total") not in (None, 0):
        rows.append((f"Options ({tax_mode})", _format_money(quote["options_total"], currency), False))

    zone_info = quote.get("zone") if isinstance(quote.get("zone"), dict) else {}
    if quote.get("price_excludes_travel"):
        rows.append((
            "Frais de déplacement",
            '<strong style="color:#b45309;">Zone hors barème fixe — déplacement à vérifier avec le client</strong>',
            True,
        ))
    elif quote.get("transport_total") is not None:
        rows.append((f"Déplacement ({tax_mode})", _format_money(quote["transport_total"], currency), False))
    elif zone_info.get("label"):
        rows.append(("Zone tarifaire", str(zone_info["label"]), False))

    promo = quote.get("promo") if isinstance(quote.get("promo"), dict) else None
    if promo:
        comp_total = promo.get("comparable_standard_total") or promo.get("total_before_promo")
        disc_amt = promo.get("discount_amount") or 0
        pkg_lbl = promo.get("package_label")
        rule_detail = f" — {_esc(pkg_lbl)}" if pkg_lbl else ""
        if promo.get("applied_rule") == "standard_subscription_more_favorable":
            promo_txt = (
                f"<strong>{_esc(promo.get('code'))}</strong> : tarif abonnement habituel conservé "
                f"(déjà plus avantageux, 0 DH de cumul)"
            )
        else:
            promo_txt = (
                f"<strong>{_esc(promo.get('code'))}</strong>{rule_detail} : "
                f"-{_esc(_format_money(disc_amt, currency))} "
                f"(tarif habituel comparable : {_esc(_format_money(comp_total, currency))})"
            )
        if promo.get("transport_included_in_package"):
            promo_txt += f" · déplacement inclus ({_esc(_format_money(promo.get('transport_included_in_package'), currency))})"
        rows.append(("Code promo appliqué", promo_txt, True))

    grand_info = quote.get("grand") if isinstance(quote.get("grand"), dict) else None
    if grand_info and grand_info.get("enabled"):
        rows.append((
            "Option Grand Ménage associé",
            (
                f"Oui — {grand_info.get('people')} pers. × {grand_info.get('hours')} h "
                f"({GRAND_MONTHS_LABELS.get(str(grand_info.get('months')), str(grand_info.get('months')))}), "
                f"supplément : {_format_money(grand_info.get('supplement'), currency)}"
            ),
            False,
        ))

    prorata_info = extract_subscription_prorata_info(quote, fd, fallback_date=getattr(demande, "date_intervention", None))
    is_prorata = bool(prorata_info and prorata_info.get("is_start_month_prorata"))
    recurring_total = prorata_info.get("recurring_monthly_total") if prorata_info else None
    recurring_name = (prorata_info.get("recurring_month_name") if prorata_info else None) or ""
    recurring_count = prorata_info.get("recurring_month_count") if prorata_info else None

    months = quote.get("months") if isinstance(quote.get("months"), list) else []
    if months:
        m_lines = []
        primary_off = quote.get("primary_month_offset", 0)
        for m in months:
            if not isinstance(m, dict):
                continue
            m_name = _esc(m.get("name") or "")
            m_cnt = int(m.get("count") or 0)
            m_tot = _format_money(m.get("total"), f"{currency} {tax_mode}".strip()) if m.get("total") is not None else "—"
            m_dates = ", ".join(_format_date_fr(d) for d in (m.get("dates") or [])[:12])
            if len(m.get("dates") or []) > 12:
                m_dates += f" (+{len(m['dates']) - 12} dates)"
            tag_html = ""
            if is_prorata and m.get("offset") == primary_off and m_cnt > 0:
                tag_html = ' <span style="background:#fef3c7;color:#92400e;font-size:11px;font-weight:700;padding:1px 6px;border-radius:999px;">Prorata de démarrage</span>'
            elif m.get("offset") == 1 and primary_off == 0 and m_cnt > 0:
                tag_html = ' <span style="background:#e0f2fe;color:#0369a1;font-size:11px;font-weight:700;padding:1px 6px;border-radius:999px;">Mois complet récurrent</span>'
            m_lines.append(
                f"<strong>{m_name}</strong>{tag_html} : {m_cnt} passage(s) · {m_tot}<br>"
                f"<span style='color:#64748b;font-size:12px;'>{_esc(m_dates)}</span>"
            )
        if m_lines:
            rows.append(("Calendrier des passages", "<br>".join(m_lines), True))

    total_val = quote.get("total") if quote.get("total") is not None else demande.prix
    if total_val is not None:
        suffix_travel = " (hors déplacement)" if quote.get("price_excludes_travel") else ""
        if is_prorata:
            s_name = prorata_info.get("start_month_name") or "1er mois"
            s_cnt = prorata_info.get("start_month_count") or 0
            total_label = f"Total 1er mois (prorata {s_name} · {s_cnt} passage{'s' if s_cnt > 1 else ''})"
        else:
            total_label = "Total estimé"

        if tax_mode == "HT":
            ht_dec = Decimal(str(total_val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tva_dec = (ht_dec * Decimal("0.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ttc_dec = (ht_dec + tva_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            rows.append((
                total_label,
                (
                    f'<strong style="font-size:15px;color:#007e6d;">{_esc(_format_money(ht_dec, "DH HT"))}{_esc(suffix_travel)}</strong><br>'
                    f'<span style="color:#475569;font-size:12px;">TVA 20 % : {_esc(_format_money(tva_dec, "DH"))} · '
                    f'<strong>Total TTC : {_esc(_format_money(ttc_dec, "DH TTC"))}</strong></span>'
                ),
                True,
            ))
        else:
            rows.append((
                total_label,
                f'<strong style="font-size:15px;color:#007e6d;">{_esc(_format_money(total_val, "DH TTC"))}{_esc(suffix_travel)}</strong>',
                True,
            ))

        if recurring_total is not None and (is_prorata or Decimal(str(recurring_total)) != Decimal(str(total_val))):
            rec_suffix_meta = f" ({recurring_name} · {recurring_count} passages)" if recurring_name and recurring_count else (f" ({recurring_name})" if recurring_name else "")
            if tax_mode == "HT":
                rec_ht = Decimal(str(recurring_total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rec_ttc = (rec_ht * Decimal("1.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rows.append((
                    f"Montant mensuel récurrent{rec_suffix_meta}",
                    (
                        f'<strong style="font-size:14px;color:#0f172a;">{_esc(_format_money(rec_ht, "DH HT"))}/mois{_esc(suffix_travel)}</strong><br>'
                        f'<span style="color:#475569;font-size:12px;">Soit {_esc(_format_money(rec_ttc, "DH TTC"))}/mois (TVA 20 %)</span>'
                    ),
                    True,
                ))
            else:
                rows.append((
                    f"Montant mensuel récurrent{rec_suffix_meta}",
                    f'<strong style="font-size:14px;color:#0f172a;">{_esc(_format_money(recurring_total, "DH TTC"))}/mois{_esc(suffix_travel)}</strong>',
                    True,
                ))

    if quote.get("suggest_rh_360"):
        rows.append((
            "Alerte commerciale",
            '<strong style="color:#b45309;">Volume >= 40 h/semaine — proposer Personnel de ménage dédié ou Nettoyage clé en main</strong>',
            True,
        ))

    return _render_kv_section("Détail du tarif", rows, accent="#d97706")


def build_demande_agency_email_job(demande_id: int) -> dict | None:
    """Prépare sur le thread principal l'e-mail Resend complet d'une Demande."""
    from demandes.models import Demande

    demande = (
        Demande.objects.select_related("client", "promo_code")
        .prefetch_related("private_attachments")
        .filter(pk=demande_id)
        .first()
    )
    if not demande:
        return None

    client = demande.client
    fd = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
    server_quote = fd.get("server_pricing_v6") if isinstance(fd.get("server_pricing_v6"), dict) else {}
    is_b2b = demande.segment == Demande.ENTREPRISE

    client_full_name = ""
    if client:
        client_full_name = f"{client.first_name or ''} {client.last_name or ''}".strip() or client.display_name
    entity_name = (client.entity_name if client else "") or fd.get("company") or ""
    display_who = f"{entity_name} ({client_full_name})" if entity_name and client_full_name and entity_name != client_full_name else (entity_name or client_full_name or "Client")

    tax_mode = _normalize_tax_mode(server_quote.get("tax_mode") or fd.get("tax_mode"), is_b2b=is_b2b)
    prorata_info = extract_subscription_prorata_info(server_quote, fd, fallback_date=demande.date_intervention)
    is_prorata = bool(prorata_info and prorata_info.get("is_start_month_prorata"))
    recurring_total = prorata_info.get("recurring_monthly_total") if prorata_info else None
    recurring_banner_html = ""

    if demande.is_devis or demande.prix is None:
        price_badge = f"Sur devis{' HT' if is_b2b else ''}"
    else:
        travel_suffix = " (hors déplacement)" if server_quote.get("price_excludes_travel") else ""
        base_price = _format_money(demande.prix, f"DH {tax_mode}")
        if is_prorata:
            s_name = prorata_info.get("start_month_name") or "1er mois"
            s_cnt = prorata_info.get("start_month_count") or 0
            price_badge = f"{base_price} (prorata {s_name} · {s_cnt} pass.){travel_suffix}"
            if recurring_total is not None:
                rec_str = _format_money(recurring_total, f"DH {tax_mode}")
                r_name = prorata_info.get("recurring_month_name") or ""
                r_cnt = prorata_info.get("recurring_month_count")
                r_meta = f" ({r_name} · {r_cnt} pass.)" if r_name and r_cnt else ""
                recurring_banner_html = (
                    f'<div style="font-size:13px;color:#0f172a;font-weight:700;margin-top:3px;">'
                    f'Mensuel récurrent : {_esc(rec_str)}/mois{_esc(r_meta)}{_esc(travel_suffix)}'
                    f'</div>'
                )
        else:
            price_badge = f"{base_price}{travel_suffix}"
            if recurring_total is not None and Decimal(str(recurring_total)) != Decimal(str(demande.prix)):
                rec_str = _format_money(recurring_total, f"DH {tax_mode}")
                recurring_banner_html = (
                    f'<div style="font-size:13px;color:#334155;font-weight:600;margin-top:3px;">'
                    f'Mensuel récurrent ensuite : {_esc(rec_str)}/mois{_esc(travel_suffix)}'
                    f'</div>'
                )

    city_display = (client.city if client else "") or fd.get("city") or fd.get("cities") or "Non précisée"
    segment_label = "Entreprise" if is_b2b else "Particulier"
    abo_tag = "[ABONNEMENT] " if demande.frequency == Demande.ABONNEMENT else ""
    subject = f"[Demande #{demande.pk}] {abo_tag}{demande.service} ({segment_label}) — {display_who} — {city_display} — {price_badge}"

    summary_banner = (
        f'<div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:10px;padding:14px 16px;margin:0 0 22px 0;">'
        f'<div style="font-size:12px;text-transform:uppercase;color:#166534;font-weight:700;letter-spacing:0.05em;">'
        f'{_esc(segment_label)} · {_esc(demande.get_frequency_display()) if hasattr(demande, "get_frequency_display") else _esc(demande.frequency)}'
        f'</div>'
        f'<div style="font-size:20px;font-weight:800;color:#0f172a;margin:4px 0;">{_esc(demande.service)}</div>'
        f'<div style="font-size:14px;color:#007e6d;font-weight:700;">{"1er mois (prorata)" if is_prorata else "Tarif"} : {_esc(price_badge)}</div>'
        f'{recurring_banner_html}'
        f'<div style="font-size:12px;color:#64748b;margin-top:4px;">Référence : #{demande.pk} · Reçue le {_esc(_format_datetime_casablanca(demande.created_at))}</div>'
        f'</div>'
    )

    client_rows: list[tuple[str, str, bool]] = [
        ("Raison sociale / Entreprise", entity_name, False),
        ("Nom & Prénom / Responsable", client_full_name, False),
        ("Téléphone principal", _render_phone_html(client.phone if client else ""), True),
        ("WhatsApp", _render_phone_html(client.whatsapp) if (client and client.whatsapp) else "", True),
        ("E-mail", f'<a href="mailto:{_esc(client.email)}" style="color:#0369a1;">{_esc(client.email)}</a>' if (client and client.email) else "Non renseigné", True),
        ("Ville(s)", city_display, False),
        ("Quartier / Zone", client.neighborhood if client else "", False),
        ("Adresse / Repère", client.address if client else "", False),
    ]

    schedule_rows: list[tuple[str, str, bool]] = [
        ("Date souhaitée", _format_date_fr(demande.date_intervention) if demande.date_intervention else "Non précisée", False),
        ("Fréquence", demande.frequency_label or "", False),
        ("Préférence horaire", demande.preference_horaire or "", False),
        ("Heure précise", demande.heure_intervention or "", False),
    ]

    # Détails du formulaire (toutes les clés connues + filet Catch-All pour 0 champ manquant)
    form_rows: list[tuple[str, str, bool]] = []
    seen_keys: set[str] = set()
    for key, label in FORMULAIRE_FIELD_LABELS.items():
        if key in fd:
            seen_keys.add(key)
            formatted = _format_formulaire_value(key, fd.get(key))
            if formatted:
                form_rows.append((label, formatted, False))

    for key, raw_val in fd.items():
        if key in seen_keys or key in IGNORED_CATCHALL_KEYS:
            continue
        formatted = _format_formulaire_value(key, raw_val)
        if formatted:
            pretty_key = key.replace("_", " ").capitalize()
            form_rows.append((pretty_key, formatted, False))

    resend_attachments, att_meta = _prepare_attachment_bundle(demande.private_attachments.all())
    backoffice_url = f"{settings.FRONTEND_URL}/demandes"

    body_html = (
        summary_banner
        + _render_kv_section("Coordonnées client / entreprise", client_rows, accent="#007e6d")
        + _render_kv_section("Planning & Modalités", schedule_rows, accent="#0f766e")
        + _render_server_pricing_section(demande, server_quote, fd)
        + _render_kv_section("Détails complets saisis dans le formulaire", form_rows, accent="#1e293b")
        + _render_attachments_section(att_meta)
        + _render_attribution_section(demande.marketing_attribution, fallback_page=fd.get("source_url") or "")
        + f'<div style="text-align:center;margin-top:24px;"><a class="btn" href="{_esc(backoffice_url)}">Ouvrir le back-office CRM →</a></div>'
    )

    html_content = get_base_html_template(f"Nouvelle demande #{demande.pk} — {demande.service}", body_html)
    reply_to = (client.email or "").strip() if client and getattr(client, "email", None) else None

    return {
        "to_email": get_agency_notification_recipients(),
        "subject": subject,
        "html_content": html_content,
        "attachments": resend_attachments,
        "reply_to": reply_to or None,
    }


def build_contact_lead_agency_email_job(lead_id: int) -> dict | None:
    """Prépare sur le thread principal l'e-mail Resend complet d'un ContactLead (Contact, SAV, Airbnb, Entreprise, Recrutement)."""
    from demandes.models import ContactLead

    lead = ContactLead.objects.prefetch_related("private_attachments").filter(pk=lead_id).first()
    if not lead:
        return None

    segment_label = lead.get_segment_display()
    channel_label = lead.get_channel_display()
    is_recruitment = lead.segment == ContactLead.CANDIDAT or lead.channel == ContactLead.CHANNEL_RECRUITMENT
    is_sav = lead.segment == ContactLead.SAV or lead.channel == ContactLead.CHANNEL_SAV

    type_tag = "CANDIDATURE" if is_recruitment else ("SAV" if is_sav else "CONTACT")
    service_part = lead.service or channel_label
    city_part = lead.city or "Ville non précisée"
    subject = f"[{type_tag} #{lead.pk}] {service_part} ({segment_label}) — {lead.entity_name} — {city_part}"

    accent = "#7c3aed" if is_recruitment else ("#b45309" if is_sav else "#007e6d")
    summary_banner = (
        f'<div style="background:#f8fafc;border:1px solid #cbd5e1;border-radius:10px;padding:14px 16px;margin:0 0 22px 0;">'
        f'<div style="font-size:12px;text-transform:uppercase;color:{accent};font-weight:700;letter-spacing:0.05em;">'
        f'{_esc(segment_label)} · {_esc(channel_label)}'
        f'</div>'
        f'<div style="font-size:20px;font-weight:800;color:#0f172a;margin:4px 0;">{_esc(service_part)}</div>'
        f'<div style="font-size:12px;color:#64748b;">Référence : #{lead.pk} · Reçue le {_esc(_format_datetime_casablanca(lead.created_at))}</div>'
        f'</div>'
    )

    info_rows: list[tuple[str, str, bool]] = [
        ("Nom / Entité", lead.entity_name, False),
        ("Contact / Responsable", lead.contact_name if (lead.contact_name and lead.contact_name != lead.entity_name) else "", False),
        ("Téléphone", _render_phone_html(lead.phone), True),
        ("E-mail", f'<a href="mailto:{_esc(lead.email)}" style="color:#0369a1;">{_esc(lead.email)}</a>' if lead.email else "Non renseigné", True),
        ("Ville(s)", lead.city or "Non précisée", False),
        ("Service / Motif", lead.service or channel_label, False),
        ("Secteur d'activité", getattr(lead, "secteur_activite", "") or "", False),
        ("Mode de contact préféré", getattr(lead, "mode_contact_prefere", "") or "", False),
        ("Référence de réservation (SAV)", lead.booking_reference or "", False),
    ]

    notes_rows: list[tuple[str, str, bool]] = []
    if lead.notes:
        notes_rows.append(("Détails & message saisis", lead.notes, False))

    resend_attachments, att_meta = _prepare_attachment_bundle(lead.private_attachments.all())
    backoffice_path = "/leads?channel=recruitment_form" if is_recruitment else ("/leads?channel=sav_form" if is_sav else "/leads")
    backoffice_url = f"{settings.FRONTEND_URL}{backoffice_path}"

    attribution_html = (
        ""
        if (is_recruitment or is_sav)
        else _render_attribution_section(lead.marketing_attribution)
    )
    body_html = (
        summary_banner
        + _render_kv_section("Coordonnées & Qualification", info_rows, accent=accent)
        + _render_kv_section("Contenu détaillé du formulaire", notes_rows, accent="#1e293b")
        + _render_attachments_section(att_meta)
        + attribution_html
        + f'<div style="text-align:center;margin-top:24px;"><a class="btn" href="{_esc(backoffice_url)}">Traiter dans le back-office →</a></div>'
    )

    html_content = get_base_html_template(f"{type_tag} #{lead.pk} — {service_part}", body_html)
    reply_to = (lead.email or "").strip() if lead.email else None

    return {
        "to_email": get_agency_notification_recipients(),
        "subject": subject,
        "html_content": html_content,
        "attachments": resend_attachments,
        "reply_to": reply_to or None,
    }


def execute_resend_email_job(job: dict | None) -> bool:
    if not job:
        return False
    return send_resend_email(
        job["to_email"],
        job["subject"],
        job["html_content"],
        attachments=job.get("attachments"),
        reply_to=job.get("reply_to"),
    )


def send_demande_agency_notification_email(demande_id: int) -> bool:
    return execute_resend_email_job(build_demande_agency_email_job(demande_id))


def send_contact_lead_agency_notification_email(lead_id: int) -> bool:
    return execute_resend_email_job(build_contact_lead_agency_email_job(lead_id))
