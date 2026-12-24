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
    "zone_id": "Référence zone",
    "zone_label": "Zone / Quartier sélectionné",
    "custom_zone": "Quartier saisi manuellement",
    "quartier": "Quartier",
    "zone_fee_ht": "Frais de déplacement HT",
    "price_excludes_travel": "Zone hors barème fixe (déplacement à vérifier)",
    "zone_requires_review": "Zone à vérifier manuellement",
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
    "safety_label": "Statut de sécurisation des lieux",
    "safety_status": "Code sécurisation",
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
    "accepted_scope": "Périmètre & conditions acceptés",
    "tax_mode": "Régime fiscal affiché",
    "ice": "ICE",
    "estimated_total_ht": "Estimation client HT",
    "estimated_tva_20": "TVA 20 % estimée",
    "estimated_total_ttc": "Estimation client TTC",
    "suggest_rh_360": "Volume >= 40h/sem (éligible Gestion RH / 360°)",
    "notes": "Remarques / précisions client",
}

IGNORED_CATCHALL_KEYS = {
    "facturation",
    "montant_facture",
    "montant_devis",
    "workflow_history",
    "date_overrides",
    "server_pricing_v6",
    "pricing_engine",
    "service_code",
    "audience_selected",
    "source_url",
    "attachments_count",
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
    if fallback_page:
        rows.append(("Page source", fallback_page, False))
    source_lbl = attr.get("source_label")
    if source_lbl:
        rows.append(("Canal d'acquisition", str(source_lbl), False))
    for key, label in (
        ("utm_source", "UTM Source"),
        ("utm_medium", "UTM Medium"),
        ("utm_campaign", "Campagne (UTM Campaign)"),
        ("utm_content", "Contenu (UTM Content)"),
        ("utm_term", "Terme (UTM Term)"),
        ("landing_url", "URL d'arrivée"),
        ("referrer", "Référent"),
    ):
        if attr.get(key):
            rows.append((label, str(attr[key]), False))

    ad_ids = [name.upper() for name in ("gclid", "gbraid", "wbraid", "fbclid") if attr.get(name)]
    if ad_ids:
        rows.append(("Identifiants publicitaires", ", ".join(ad_ids), False))

    if not rows:
        return ""
    return _render_kv_section("Provenance & Suivi Marketing", rows, accent="#64748b")


def _prepare_attachment_bundle(attachments_qs) -> tuple[list[dict], list[dict]]:
    """
    Lit les pièces jointes privées depuis le stockage et prépare :
    - la liste `resend_attachments` encodée en Base64 (plafonnée à 20 Mo bruts)
      SAUF pour les CV de recrutement (`form_type == 'recrutement'`), qui ne sont jamais transmis
      en pièce jointe e-mail et restent consultables uniquement dans le CRM sécurisé.
    - la liste `meta_rows` pour affichage détaillé dans le mail HTML
    """
    from config.storage_backends import STORAGE_BACKEND_VERCEL_BLOB_FR, get_private_attachment_storage

    resend_attachments: list[dict] = []
    meta_rows: list[dict] = []
    cumulative_bytes = 0

    for att in attachments_qs:
        safe_name = os.path.basename(att.original_name or "piece-jointe").replace("\r", "").replace("\n", "")
        # Lien authentifié via le back-office CRM (même origine + session/cookie JWT + RBAC)
        download_url = f"{settings.FRONTEND_URL.rstrip('/')}/attachments/{att.id}"
        attached = False
        status_note = "Consultable dans le back-office"

        if (att.form_type or "").strip().lower() == "recrutement":
            if getattr(att, "storage_backend", "default") == STORAGE_BACKEND_VERCEL_BLOB_FR:
                status_note = "CV stocké en privé (Paris / France) — consultation sécurisée uniquement dans le CRM"
            else:
                status_note = "CV non transmis par e-mail — consultation sécurisée uniquement dans le CRM"
        else:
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
                        status_note = "Joint directement à cet e-mail"
                    else:
                        status_note = "Trop volumineux pour envoi mail (> 20 Mo cumulés) — à télécharger en back-office"
                else:
                    status_note = "Fichier introuvable sur le stockage"
            except Exception as exc:
                logger.warning("Lecture pièce jointe %s impossible pour Resend : %s", att.id, exc)
                status_note = "Lecture impossible lors de l'envoi mail — à télécharger en back-office"

        meta_rows.append({
            "name": safe_name,
            "mime": att.mime_type,
            "size_human": _format_size(att.size_bytes),
            "scan_status": att.scan_status,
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
        val_html = (
            f"<strong>{_esc(item['name'])}</strong> ({_esc(item['size_human'])} · {_esc(item['mime'])})<br>"
            f"<span style='color:#0f766e;font-size:12px;'>{_esc(item['status_note'])}</span><br>"
            f'<a href="{_esc(item["download_url"])}" style="font-size:12px;color:#0369a1;">'
            f"Téléchargement sécurisé (session back-office requise) →</a>"
        )
        rows.append((f"Pièce jointe #{idx}", val_html, True))
    return _render_kv_section(f"Pièces jointes ({len(meta_rows)})", rows, accent="#0284c7")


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
        rows.append((
            "Code promo appliqué",
            (
                f"<strong>{_esc(promo.get('code'))}</strong> : "
                f"-{_esc(_format_money(promo.get('discount_amount'), currency))} "
                f"(avant remise : {_esc(_format_money(promo.get('total_before_promo'), currency))})"
            ),
            True,
        ))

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

    months = quote.get("months") if isinstance(quote.get("months"), list) else []
    if months:
        m_lines = []
        for m in months:
            if not isinstance(m, dict):
                continue
            m_name = _esc(m.get("name") or "")
            m_cnt = int(m.get("count") or 0)
            m_tot = _format_money(m.get("total"), currency) if m.get("total") is not None else "—"
            m_dates = ", ".join(_format_date_fr(d) for d in (m.get("dates") or [])[:12])
            if len(m.get("dates") or []) > 12:
                m_dates += f" (+{len(m['dates']) - 12} dates)"
            m_lines.append(f"<strong>{m_name}</strong> : {m_cnt} passage(s) · {m_tot}<br><span style='color:#64748b;font-size:12px;'>{ _esc(m_dates) }</span>")
        if m_lines:
            rows.append(("Calendrier des passages", "<br>".join(m_lines), True))

    total_val = quote.get("total") if quote.get("total") is not None else demande.prix
    if total_val is not None:
        if tax_mode == "HT":
            ht_dec = Decimal(str(total_val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tva_dec = (ht_dec * Decimal("0.20")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ttc_dec = (ht_dec + tva_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            suffix_travel = " (hors déplacement)" if quote.get("price_excludes_travel") else ""
            rows.append((
                "Total calculé (serveur)",
                (
                    f'<strong style="font-size:15px;color:#007e6d;">{_esc(_format_money(ht_dec, "DH HT"))}{_esc(suffix_travel)}</strong><br>'
                    f'<span style="color:#475569;font-size:12px;">TVA 20 % : {_esc(_format_money(tva_dec, "DH"))} · '
                    f'<strong>Total TTC : {_esc(_format_money(ttc_dec, "DH TTC"))}</strong></span>'
                ),
                True,
            ))
        else:
            suffix_travel = " (hors déplacement)" if quote.get("price_excludes_travel") else ""
            rows.append((
                "Total calculé (serveur)",
                f'<strong style="font-size:15px;color:#007e6d;">{_esc(_format_money(total_val, "DH TTC"))}{_esc(suffix_travel)}</strong>',
                True,
            ))

    if quote.get("suggest_rh_360"):
        rows.append((
            "Alerte commerciale",
            '<strong style="color:#b45309;">Volume >= 40 h/semaine — proposer Gestion RH ou Gestion 360°</strong>',
            True,
        ))

    return _render_kv_section("Décomposition Tarifaire Serveur (V6 RC3)", rows, accent="#d97706")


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
    if demande.is_devis or demande.prix is None:
        price_badge = f"Sur devis{' HT' if is_b2b else ''}"
    elif server_quote.get("price_excludes_travel"):
        price_badge = f"{_format_money(demande.prix, f'DH {tax_mode}')} (hors déplacement)"
    else:
        price_badge = _format_money(demande.prix, f"DH {tax_mode}")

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
        f'<div style="font-size:14px;color:#007e6d;font-weight:700;">Tarif : {_esc(price_badge)}</div>'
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
        ("Statut identification CRM", demande.get_identification_statut_display() if hasattr(demande, "get_identification_statut_display") else demande.identification_statut, False),
    ]

    schedule_rows: list[tuple[str, str, bool]] = [
        ("Date souhaitée", _format_date_fr(demande.date_intervention) if demande.date_intervention else "Non précisée", False),
        ("Libellé fréquence", demande.frequency_label or "", False),
        ("Préférence horaire", demande.preference_horaire or "", False),
        ("Heure précise", demande.heure_intervention or "", False),
        ("Origine formulaire", demande.source or "", False),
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

    type_tag = "CANDIDATURE" if is_recruitment else ("SAV" if is_sav else "LEAD / CONTACT")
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
        f'<div style="font-size:12px;color:#64748b;">Référence Lead : #{lead.pk} · Reçue le {_esc(_format_datetime_casablanca(lead.created_at))}</div>'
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
        ("Page source", lead.source_page or "", False),
    ]

    notes_rows: list[tuple[str, str, bool]] = []
    if lead.notes:
        notes_rows.append(("Détails & message saisis", lead.notes, False))

    resend_attachments, att_meta = _prepare_attachment_bundle(lead.private_attachments.all())
    backoffice_path = "/leads?channel=recruitment_form" if is_recruitment else ("/leads?channel=sav_form" if is_sav else "/leads")
    backoffice_url = f"{settings.FRONTEND_URL}{backoffice_path}"

    body_html = (
        summary_banner
        + _render_kv_section("Coordonnées & Qualification", info_rows, accent=accent)
        + _render_kv_section("Contenu détaillé du formulaire", notes_rows, accent="#1e293b")
        + _render_attachments_section(att_meta)
        + _render_attribution_section(lead.marketing_attribution, fallback_page=lead.source_page or "")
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
