"""
Moteur tarifaire et calendrier serveur V6 RC3 (source de vérité unique).

Implémente exactement la section 3 du CAHIER_DES_CHARGES_UNIQUE.md :
- Standard ponctuel : 60 DH/h/intervenante, 1–8 pers, 4–8 h (40 combinaisons), dès 240 DH hors suppléments.
- Standard abonnement : même base, 1–7/semaine, remises 10/15/15/20/20/25/25 % sur main-d'œuvre seule.
- Grand autonome : ponctuel, 70 DH/h/intervenante, 2–8 pers, 4–8 h (35 combinaisons), dès 560 DH.
- Grand intégré : remplace le dernier passage du mois choisi (current/next/recurring), remise fréquence appliquée.
- Options B2C : +90 DH kit produits, +40 DH textiles ; en abonnement 1 fois au démarrage (1er mois actif), sans remise.
- Bureaux (HT) : 60 DH HT/h/pers, 1–8 pers, 4–8 h ponctuel, 2–8 h abonnement, mêmes remises 10–25 % (y compris 2–3 h),
  produits +90 DH HT/passage sans remise, suggestion RH/360 à partir de 40 h-personnes/semaine.
- Transport : 0 ou 50 DH/intervenante/passage selon Referentiel_zones_VALIDE.json (HT en Bureaux), jamais remisé.
  Zones à fee=null / "other" / inconnues : hors déplacement, jamais 0 implicite.
- Services sur devis : Fin chantier B2C/B2B, Gestion RH, Gestion 360°, Post-sinistre B2C/B2B, Airbnb -> is_devis=True, prix=None.
- Calendrier civil Africa/Casablanca : date passée interdite, abonnement borné au dernier jour du mois suivant,
  heure fixe obligatoire si scheduling_type == 'fixed', 5e occurrence comptée, 0 passage jamais présenté comme gratuit.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from site_settings.zones import get_zones_referentiel, lookup_zone, normalize_zone_text

CASABLANCA_TZ = ZoneInfo("Africa/Casablanca")

# Règles horaires publiques RES-01 / RES-02 (heure serveur Africa/Casablanca)
MORNING_CUTOFF_HOUR = 20        # Clôture demain matin à 20h00 heure du Maroc (inclus), sans réouverture à minuit
MORNING_END_HOUR = 13           # Définition métier existante : matin < 13h00 (08h-12h59), après-midi >= 13h00
AFTERNOON_FLEX_END_HOUR = 18    # Fin de fenêtre après-midi flexible le jour même
EVENING_FLEX_END_HOUR = 22      # Fin de fenêtre "Après fermeture" (Bureaux) le jour même

MSG_MORNING_TOMORROW_CLOSED = (
    "Les réservations pour demain matin sont closes à partir de 20 h. "
    "Choisissez un autre créneau."
)
MSG_MORNING_TODAY_CLOSED = (
    "Les réservations pour ce matin sont closes depuis 20 h la veille. "
    "Choisissez l'après-midi ou une date ultérieure."
)
MSG_SLOT_PAST = (
    "Ce créneau horaire est déjà passé. Veuillez choisir un horaire ultérieur ou une autre date."
)

SLOT_BOOKING_SERVICES = {
    "menage_standard",
    "grand_menage",
    "menage_bureaux",
}

STANDARD_HOURLY_RATE = Decimal("60")
GRAND_HOURLY_RATE = Decimal("70")
BUREAUX_HOURLY_RATE_HT = Decimal("60")

KIT_PRODUCTS_B2C = Decimal("90")
CLOTHS_B2C = Decimal("40")
PRODUCTS_BUREAUX_HT = Decimal("90")

SUBSCRIPTION_DISCOUNT_RATES: dict[int, Decimal] = {
    1: Decimal("0.10"),
    2: Decimal("0.15"),
    3: Decimal("0.15"),
    4: Decimal("0.20"),
    5: Decimal("0.20"),
    6: Decimal("0.25"),
    7: Decimal("0.25"),
}

MONTH_NAMES_FR = (
    "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
    "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
)

# Convention JS (alignée sur les maquettes RC3) : 0=Dimanche, 1=Lundi ... 6=Samedi
WEEKDAY_ALIASES: dict[str, int] = {
    "0": 0, "dim": 0, "dimanche": 0, "sun": 0, "sunday": 0,
    "1": 1, "lun": 1, "lundi": 1, "mon": 1, "monday": 1,
    "2": 2, "mar": 2, "mardi": 2, "tue": 2, "tuesday": 2,
    "3": 3, "mer": 3, "mercredi": 3, "wed": 3, "wednesday": 3,
    "4": 4, "jeu": 4, "jeudi": 4, "thu": 4, "thursday": 4,
    "5": 5, "ven": 5, "vendredi": 5, "fri": 5, "friday": 5,
    "6": 6, "sam": 6, "samedi": 6, "sat": 6, "saturday": 6,
}

TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class PricingValidationError(ValueError):
    """Erreur métier de validation tarifaire ou calendaire (retourne HTTP 400)."""

    def __init__(self, message: str, field: str = "pricing"):
        super().__init__(message)
        self.message = message
        self.field = field


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_number(value: Decimal):
    rounded = _round_money(value)
    if rounded == int(rounded):
        return int(rounded)
    return float(rounded)


def now_casablanca(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(CASABLANCA_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=CASABLANCA_TZ)
    return now.astimezone(CASABLANCA_TZ)


def today_casablanca(now: datetime | None = None) -> date:
    return now_casablanca(now).date()


def add_months_first_day(base: date, offset: int) -> date:
    month_index = (base.month - 1) + offset
    year = base.year + (month_index // 12)
    month = (month_index % 12) + 1
    return date(year, month, 1)


def last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def last_day_of_next_month(base: date) -> date:
    next_first = add_months_first_day(base, 1)
    return last_day_of_month(next_first.year, next_first.month)


def python_weekday_to_js(d: date) -> int:
    """Convertit Python weekday() (0=Lun..6=Dim) en JS getDay() (0=Dim..6=Sam)."""
    return (d.weekday() + 1) % 7


def parse_iso_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(CASABLANCA_TZ).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise PricingValidationError("Veuillez choisir une date valide.", field="date_intervention") from exc


def parse_weekdays(raw_weekdays) -> list[int]:
    if not raw_weekdays:
        return []
    if isinstance(raw_weekdays, str):
        items = [x.strip() for x in raw_weekdays.split(",") if x.strip()]
    elif isinstance(raw_weekdays, (list, tuple, set)):
        items = list(raw_weekdays)
    else:
        raise PricingValidationError("Veuillez sélectionner des jours valides dans le calendrier.", field="weekdays")

    result: list[int] = []
    for item in items:
        if isinstance(item, bool):
            raise PricingValidationError("Veuillez sélectionner des jours valides dans le calendrier.", field="weekdays")
        if isinstance(item, int):
            if 0 <= item <= 6:
                val = item
            else:
                raise PricingValidationError("Veuillez sélectionner des jours valides dans le calendrier.", field="weekdays")
        else:
            key = normalize_zone_text(str(item))
            if key not in WEEKDAY_ALIASES:
                raise PricingValidationError("Veuillez sélectionner des jours valides dans le calendrier.", field="weekdays")
            val = WEEKDAY_ALIASES[key]
        if val not in result:
            result.append(val)
    return sorted(result)


def resolve_service_code(service_name: str, segment: str = "") -> str:
    """Normalise le nom du service vers une clé canonique V6 RC3."""
    norm = normalize_zone_text(service_name)
    norm_seg = normalize_zone_text(segment)
    is_entreprise = norm_seg in ("entreprise", "pro", "professionnel") or "entreprise" in norm

    if "airbnb" in norm or "air bnb" in norm:
        return "airbnb"
    if "bureaux" in norm or "bureau" in norm:
        return "menage_bureaux"
    if "gestion 360" in norm or "360" in norm or "nettoyage cle en main" in norm or "cle en main" in norm:
        return "gestion_360"
    if "gestion rh" in norm or "placement" in norm or norm == "rh" or "personnel de menage dedie" in norm or "personnel dedie" in norm:
        return "gestion_rh"
    if "chantier" in norm or "travaux" in norm:
        return "fin_chantier_b2b" if is_entreprise else "fin_chantier_b2c"
    if "sinistre" in norm:
        return "post_sinistre_b2b" if is_entreprise else "post_sinistre_b2c"
    if "grand" in norm:
        return "grand_menage"
    if "standard" in norm or "abonnement" in norm:
        return "menage_standard"
    return "unknown"


QUOTE_ONLY_SERVICES = {
    "fin_chantier_b2c",
    "fin_chantier_b2b",
    "gestion_rh",
    "gestion_360",
    "post_sinistre_b2c",
    "post_sinistre_b2b",
    "airbnb",
}


def find_first_subscription_occurrence(
    start_date: date,
    weekdays: list[int],
    max_date: date,
) -> date | None:
    """Retourne la première date réelle >= start_date correspondant aux jours d'abonnement."""
    if not weekdays:
        return None
    cursor = start_date
    while cursor <= max_date:
        if python_weekday_to_js(cursor) in weekdays:
            return cursor
        cursor += timedelta(days=1)
    return None


def _parse_hhmm(raw_time: str) -> tuple[int, int] | None:
    ft = str(raw_time or "").strip()
    if not ft:
        return None
    m = TIME_RE.match(ft)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _classify_flexible_slot(
    scheduling_type: str = "",
    scheduling_slot: str = "",
    preference_horaire: str = "",
) -> str:
    """
    Classe un créneau non fixe en :
    - 'morning'   : matin explicite ou flexible autorisant implicitement un début le matin
                    (ex. 'Le matin', 'Matin flexible', 'Avant ouverture', 'Flexible', 'Pendant les heures de travail')
    - 'afternoon' : après-midi explicite ('L'après-midi', 'Après-midi flexible')
    - 'evening'   : après fermeture (Bureaux)
    - 'unspecified': aucun indice horaire fourni
    """
    tokens = [
        normalize_zone_text(scheduling_slot),
        normalize_zone_text(preference_horaire),
        normalize_zone_text(scheduling_type),
    ]
    combined = " ".join(t for t in tokens if t).strip()
    if not combined:
        return "unspecified"

    if "apres fermeture" in combined or "fermeture" in combined:
        return "evening"
    if "apres" in combined:
        return "afternoon"
    if (
        "matin" in combined
        or "avant ouverture" in combined
        or "ouverture" in combined
        or "pendant les heures" in combined
        or "heures de travail" in combined
        or "flexible" in combined
        or combined == "flex"
    ):
        return "morning"
    return "unspecified"


def validate_schedule_constraints(
    *,
    start_date: date | None,
    is_subscription: bool,
    scheduling_type: str = "",
    fixed_time: str = "",
    scheduling_slot: str = "",
    preference_horaire: str = "",
    service_code: str = "",
    weekdays=None,
    today: date | None = None,
    now: datetime | None = None,
    require_date: bool = True,
    enforce_slot_cutoff: bool = True,
    strict_unspecified_slot: bool = False,
) -> date | None:
    if now is not None:
        ref_now: datetime | None = now_casablanca(now)
        ref_today = ref_now.date()
    elif today is not None:
        ref_now = None
        ref_today = today
    else:
        ref_now = now_casablanca()
        ref_today = ref_now.date()

    if start_date is None:
        if require_date:
            raise PricingValidationError("Veuillez choisir une date d'intervention.", field="date_intervention")
    else:
        if start_date < ref_today:
            raise PricingValidationError(
                "Veuillez choisir une date à partir d'aujourd'hui.",
                field="date_intervention",
            )
        if is_subscription:
            max_date = last_day_of_next_month(ref_today)
            if start_date > max_date:
                raise PricingValidationError(
                    f"Votre abonnement peut démarrer au plus tard le {max_date.strftime('%d/%m/%Y')}.",
                    field="date_intervention",
                )

    sched = normalize_zone_text(scheduling_type)
    is_fixed_mode = sched in ("fixed", "fixe", "heure fixe", "heure precise")
    ft = str(fixed_time or "").strip()

    if is_fixed_mode:
        if not ft or not TIME_RE.match(ft):
            raise PricingValidationError(
                "Veuillez sélectionner une heure précise pour votre intervention.",
                field="heure_intervention",
            )
    elif ft and not TIME_RE.match(ft):
        raise PricingValidationError(
            "Veuillez sélectionner une heure valide au format HH:MM.",
            field="heure_intervention",
        )

    # Contrôles horaires RES-01 & RES-02 (heure serveur Africa/Casablanca)
    # Applicables uniquement aux réservations avec créneau horaire (pas aux simples devis sans horaire).
    if (
        enforce_slot_cutoff
        and ref_now is not None
        and start_date is not None
        and service_code not in QUOTE_ONLY_SERVICES
    ):
        effective_date = start_date
        if is_subscription and weekdays:
            try:
                parsed_wd = parse_weekdays(weekdays)
            except PricingValidationError:
                parsed_wd = []
            if parsed_wd:
                first_occ = find_first_subscription_occurrence(
                    start_date,
                    parsed_wd,
                    last_day_of_next_month(ref_today),
                )
                if first_occ is not None:
                    effective_date = first_occ

        ref_tomorrow = ref_today + timedelta(days=1)

        # Déterminer si une heure précise est fournie (explicitement ou via preference_horaire)
        parsed_hm = _parse_hhmm(ft)
        if parsed_hm is None and preference_horaire:
            parsed_hm = _parse_hhmm(str(preference_horaire))

        if parsed_hm is not None:
            slot_h, slot_m = parsed_hm
            slot_minutes = slot_h * 60 + slot_m
            now_minutes = ref_now.hour * 60 + ref_now.minute
            is_morning_hour = slot_h < MORNING_END_HOUR

            if effective_date == ref_today:
                if slot_minutes <= now_minutes:
                    raise PricingValidationError(MSG_SLOT_PAST, field="heure_intervention")
                if is_morning_hour:
                    raise PricingValidationError(MSG_MORNING_TODAY_CLOSED, field="heure_intervention")
            elif effective_date == ref_tomorrow:
                if is_morning_hour and ref_now.hour >= MORNING_CUTOFF_HOUR:
                    raise PricingValidationError(MSG_MORNING_TOMORROW_CLOSED, field="heure_intervention")
        else:
            slot_kind = _classify_flexible_slot(
                scheduling_type=scheduling_type,
                scheduling_slot=scheduling_slot,
                preference_horaire=preference_horaire,
            )
            if slot_kind == "unspecified" and strict_unspecified_slot:
                slot_kind = "morning"

            if slot_kind == "morning":
                if effective_date == ref_today:
                    raise PricingValidationError(MSG_MORNING_TODAY_CLOSED, field="preference_horaire")
                if effective_date == ref_tomorrow and ref_now.hour >= MORNING_CUTOFF_HOUR:
                    raise PricingValidationError(MSG_MORNING_TOMORROW_CLOSED, field="preference_horaire")
            elif slot_kind == "afternoon":
                if effective_date == ref_today and ref_now.hour >= AFTERNOON_FLEX_END_HOUR:
                    raise PricingValidationError(MSG_SLOT_PAST, field="preference_horaire")
            elif slot_kind == "evening":
                if effective_date == ref_today and ref_now.hour >= EVENING_FLEX_END_HOUR:
                    raise PricingValidationError(MSG_SLOT_PAST, field="preference_horaire")

    return start_date


FIELD_LABELS_FR: dict[str, str] = {
    "people": "le nombre d'intervenantes",
    "hours": "la durée d'intervention (en heures)",
    "frequency_per_week": "le nombre de passages par semaine",
    "grand_people": "le nombre d'intervenantes pour le grand ménage",
    "grand_hours": "la durée du grand ménage (en heures)",
}


def _parse_int_in_range(raw, field: str, min_val: int, max_val: int) -> int:
    label = FIELD_LABELS_FR.get(field, field)
    if isinstance(raw, bool) or raw is None or raw == "":
        raise PricingValidationError(f"Veuillez indiquer {label}.", field=field)
    try:
        val = int(raw)
    except (ValueError, TypeError) as exc:
        raise PricingValidationError(f"Veuillez indiquer une valeur valide pour {label}.", field=field) from exc
    if val < min_val or val > max_val:
        raise PricingValidationError(
            f"Veuillez choisir {label} entre {min_val} et {max_val}.",
            field=field,
        )
    return val


def _month_dates_for_offset(ref_today: date, start_date: date, weekdays: list[int], offset: int) -> tuple[str, list[date]]:
    first_day = add_months_first_day(ref_today, offset)
    end_day = last_day_of_month(first_day.year, first_day.month)
    dates: list[date] = []
    for day_num in range(1, end_day.day + 1):
        d = date(first_day.year, first_day.month, day_num)
        if d >= start_date and python_weekday_to_js(d) in weekdays:
            dates.append(d)
    label = f"{MONTH_NAMES_FR[first_day.month - 1]} {first_day.year}"
    return label, dates


def _has_skipped_occurrences_in_month(start_date: date, weekdays: list[int], year: int, month: int) -> bool:
    """Retourne True si `start_date` tombe dans (year, month) après au moins un jour récurrent du mois."""
    if not weekdays or start_date.year != year or start_date.month != month or start_date.day <= 1:
        return False
    for day_num in range(1, start_date.day):
        if python_weekday_to_js(date(year, month, day_num)) in weekdays:
            return True
    return False


def _compute_subscription_prorata_meta(
    start_date: date,
    weekdays: list[int],
    months_out: list[dict],
    primary_month: dict,
    fallback_full_month_total: float | None = None,
    fallback_full_month_count: int | None = None,
) -> dict:
    """Détermine explicitement si le 1er mois actif est un prorata et quel est le montant mensuel récurrent."""
    primary_dates = primary_month.get("dates") or []
    is_prorata = False
    if primary_dates:
        try:
            first_d = date.fromisoformat(str(primary_dates[0])[:10])
            is_prorata = _has_skipped_occurrences_in_month(start_date, weekdays, first_d.year, first_d.month)
        except ValueError:
            is_prorata = False

    recurring_total = None
    recurring_name = None
    recurring_count = None

    if primary_month.get("offset") == 0 and len(months_out) > 1:
        next_m = months_out[1]
        if (next_m.get("count") or 0) > 0 and next_m.get("total") is not None:
            recurring_total = next_m["total"]
            recurring_name = next_m.get("name")
            recurring_count = int(next_m["count"])

    if recurring_total is None and fallback_full_month_total is not None:
        recurring_total = fallback_full_month_total
        recurring_name = primary_month.get("name")
        recurring_count = fallback_full_month_count

    return {
        "is_start_month_prorata": bool(is_prorata),
        "start_month_name": primary_month.get("name") or "",
        "start_month_count": int(primary_month.get("count") or 0),
        "recurring_monthly_total": recurring_total,
        "recurring_month_name": recurring_name,
        "recurring_month_count": recurring_count,
    }


def extract_subscription_prorata_info(
    quote: dict | None,
    fd: dict | None = None,
    fallback_date=None,
) -> dict | None:
    """
    Extrait les informations prorata vs mensuel récurrent depuis un `server_pricing_v6`
    (nouveau format avec champs explicites OU format historique contenant `months`).
    """
    if not isinstance(quote, dict) or quote.get("mode") != "subscription":
        return None

    months = quote.get("months") if isinstance(quote.get("months"), list) else []
    primary_offset = quote.get("primary_month_offset")
    primary_month = None
    for m in months:
        if isinstance(m, dict) and m.get("offset") == primary_offset:
            primary_month = m
            break
    if primary_month is None:
        primary_month = next((m for m in months if isinstance(m, dict) and (m.get("count") or 0) > 0), None)
    if primary_month is None and not quote.get("start_month_name"):
        return None

    start_name = quote.get("start_month_name") or (primary_month.get("name") if primary_month else "") or ""
    start_count = int(
        quote.get("start_month_count")
        if quote.get("start_month_count") is not None
        else ((primary_month.get("count") if primary_month else 0) or 0)
    )
    start_total = quote.get("total") if quote.get("total") is not None else (primary_month.get("total") if primary_month else None)

    recurring_total = quote.get("recurring_monthly_total")
    recurring_name = quote.get("recurring_month_name")
    recurring_count = quote.get("recurring_month_count")

    if recurring_total is None and primary_month is not None and primary_month.get("offset") == 0 and len(months) > 1:
        next_m = months[1]
        if isinstance(next_m, dict) and (next_m.get("count") or 0) > 0 and next_m.get("total") is not None:
            recurring_total = next_m.get("total")
            recurring_name = next_m.get("name")
            recurring_count = int(next_m["count"])

    if "is_start_month_prorata" in quote:
        is_prorata = bool(quote.get("is_start_month_prorata"))
    else:
        is_prorata = False
        raw_start = quote.get("date") or (fd.get("start_date") if isinstance(fd, dict) else None) or fallback_date
        parsed_start = None
        if isinstance(raw_start, date):
            parsed_start = raw_start
        elif raw_start:
            try:
                parsed_start = date.fromisoformat(str(raw_start).strip()[:10])
            except ValueError:
                parsed_start = None

        raw_weekdays = quote.get("weekdays") or (fd.get("weekdays") if isinstance(fd, dict) else None) or []
        weekdays: list[int] = []
        for w in raw_weekdays:
            try:
                weekdays.append(int(w))
            except (TypeError, ValueError):
                pass

        if parsed_start and weekdays and primary_month and (primary_month.get("dates") or []):
            try:
                first_d = date.fromisoformat(str(primary_month["dates"][0])[:10])
                is_prorata = _has_skipped_occurrences_in_month(parsed_start, weekdays, first_d.year, first_d.month)
            except ValueError:
                is_prorata = False
        elif (
            primary_month is not None
            and recurring_count is not None
            and start_count > 0
            and start_count < recurring_count
            and (parsed_start is None or parsed_start.day > 7 or start_count <= max(1, recurring_count - 2))
        ):
            is_prorata = True

    return {
        "is_start_month_prorata": is_prorata,
        "start_month_name": start_name,
        "start_month_count": start_count,
        "start_month_total": start_total,
        "recurring_monthly_total": recurring_total,
        "recurring_month_name": recurring_name,
        "recurring_month_count": int(recurring_count) if recurring_count is not None else None,
    }


def calculate_v6_pricing(
    *,
    service: str,
    mode: str = "once",
    city: str = "",
    zone_id: str = "",
    people: int | None = None,
    hours: int | None = None,
    start_date=None,
    scheduling_type: str = "",
    fixed_time: str = "",
    scheduling_slot: str = "",
    preference_horaire: str = "",
    frequency_per_week: int | None = None,
    weekdays=None,
    products: bool = False,
    cloths: bool = False,
    grand_enabled: bool = False,
    grand_people: int | None = None,
    grand_hours: int | None = None,
    grand_months: str = "recurring",
    segment: str = "",
    today: date | None = None,
    now: datetime | None = None,
    referentiel: dict | None = None,
    enforce_slot_cutoff: bool = True,
    strict_unspecified_slot: bool = False,
) -> dict:
    """
    Calcule le tarif officiel V6 RC3 côté serveur.
    Ne retourne JAMAIS de montant falsifiable et n'applique JAMAIS de 0 DH implicite sur une zone inconnue/null.
    """
    if now is not None:
        ref_now = now_casablanca(now)
        ref_today = ref_now.date()
    elif today is not None:
        ref_now = None
        ref_today = today
    else:
        ref_now = now_casablanca()
        ref_today = ref_now.date()
    service_code = resolve_service_code(service, segment=segment)
    norm_mode = normalize_zone_text(mode).replace("-", "").replace("_", "").replace(" ", "")
    is_sub = norm_mode in ("sub", "subscription", "abonnement", "abonne", "recurrent", "recurring")

    parsed_date = parse_iso_date(start_date)

    # 1. Prestations exclusivement sur devis (jamais de total automatique)
    if service_code in QUOTE_ONLY_SERVICES:
        if parsed_date is not None:
            validate_schedule_constraints(
                start_date=parsed_date,
                is_subscription=False,
                scheduling_type=scheduling_type,
                fixed_time=fixed_time,
                service_code=service_code,
                today=ref_today if ref_now is None else None,
                now=ref_now,
                require_date=False,
                enforce_slot_cutoff=False,
            )
        return {
            "service_code": service_code,
            "mode": "quote",
            "currency": "DH",
            "tax_mode": "HT" if service_code in ("fin_chantier_b2b", "gestion_rh", "gestion_360", "post_sinistre_b2b") else "TTC_A_CONFIRMER",
            "is_devis": True,
            "has_complete_price": False,
            "total": None,
            "labor_eligible_for_promo": None,
            "transport_total": None,
            "options_total": None,
            "zone": lookup_zone(city, zone_id, referentiel=referentiel) if (city or zone_id) else None,
        }

    if service_code not in ("menage_standard", "grand_menage", "menage_bureaux"):
        raise PricingValidationError("Ce service n'est pas reconnu. Veuillez sélectionner une prestation dans la liste proposée.", field="service")

    # Grand ménage autonome est strictement ponctuel
    if service_code == "grand_menage" and is_sub:
        raise PricingValidationError(
            "Le Grand ménage seul est réservé aux interventions ponctuelles. Pour un abonnement, ajoutez l'option Grand ménage depuis la formule Ménage standard.",
            field="mode",
        )

    validate_schedule_constraints(
        start_date=parsed_date,
        is_subscription=is_sub,
        scheduling_type=scheduling_type,
        fixed_time=fixed_time,
        scheduling_slot=scheduling_slot,
        preference_horaire=preference_horaire,
        service_code=service_code,
        weekdays=weekdays,
        today=ref_today if ref_now is None else None,
        now=ref_now,
        require_date=True,
        enforce_slot_cutoff=enforce_slot_cutoff,
        strict_unspecified_slot=strict_unspecified_slot,
    )

    ref = referentiel if referentiel is not None else get_zones_referentiel()
    zone_info = lookup_zone(city, zone_id, referentiel=ref)
    zone_fee = Decimal(zone_info["fee"]) if zone_info["fee"] in (0, 50) else None
    has_complete_price = zone_fee is not None

    # 2. Ménage Standard (ponctuel & abonnement)
    if service_code == "menage_standard":
        p_count = _parse_int_in_range(people, "people", 1, 8)
        h_count = _parse_int_in_range(hours, "hours", 4, 8)
        base_standard = Decimal(p_count) * Decimal(h_count) * STANDARD_HOURLY_RATE
        options_startup = (KIT_PRODUCTS_B2C if products else Decimal("0")) + (CLOTHS_B2C if cloths else Decimal("0"))

        if not is_sub:
            travel = Decimal(p_count) * zone_fee if zone_fee is not None else None
            total = base_standard + options_startup + (travel if travel is not None else Decimal("0"))
            return {
                "service_code": "menage_standard",
                "mode": "once",
                "currency": "DH",
                "tax_mode": "TTC_A_CONFIRMER",
                "is_devis": False,
                "has_complete_price": has_complete_price,
                "price_excludes_travel": not has_complete_price,
                "people": p_count,
                "hours": h_count,
                "unit_labor": _to_number(base_standard),
                "labor_total": _to_number(base_standard),
                "labor_eligible_for_promo": _to_number(base_standard),
                "options_total": _to_number(options_startup),
                "transport_total": _to_number(travel) if travel is not None else None,
                "total": _to_number(total),
                "zone": zone_info,
                "date": parsed_date.isoformat(),
            }

        # Standard Abonnement
        freq = _parse_int_in_range(frequency_per_week, "frequency_per_week", 1, 7)
        parsed_days = parse_weekdays(weekdays)
        if len(parsed_days) != freq:
            raise PricingValidationError(
                f"Veuillez sélectionner exactement {freq} jour(s) par semaine (reçu : {len(parsed_days)}).",
                field="weekdays",
            )

        discount_rate = SUBSCRIPTION_DISCOUNT_RATES[freq]
        g_months = normalize_zone_text(grand_months or "recurring")
        if g_months not in ("recurring", "current", "next"):
            raise PricingValidationError("Veuillez choisir le mois souhaité pour votre option Grand ménage.", field="grand_months")

        if grand_enabled:
            gp = _parse_int_in_range(grand_people if grand_people is not None else max(2, p_count), "grand_people", 2, 8)
            gh = _parse_int_in_range(grand_hours if grand_hours is not None else h_count, "grand_hours", 4, 8)
            grand_unit_gross = Decimal(gp) * Decimal(gh) * GRAND_HOURLY_RATE
        else:
            gp = 0
            gh = 0
            grand_unit_gross = Decimal("0")

        m0_label, m0_dates = _month_dates_for_offset(ref_today, parsed_date, parsed_days, 0)
        m1_label, m1_dates = _month_dates_for_offset(ref_today, parsed_date, parsed_days, 1)

        months_out = []
        for offset, label, dates in ((0, m0_label, m0_dates), (1, m1_label, m1_dates)):
            count = len(dates)
            is_grand_month = grand_enabled and count > 0 and (
                g_months == "recurring"
                or (offset == 0 and g_months == "current")
                or (offset == 1 and g_months == "next")
            )
            grand_count = 1 if is_grand_month else 0
            std_count = count - grand_count
            grand_date = dates[-1].isoformat() if grand_count else None

            stand_price = Decimal(std_count) * base_standard * (Decimal("1") - discount_rate)
            grand_gross = grand_unit_gross if grand_count else Decimal("0")
            grand_net = grand_gross * (Decimal("1") - discount_rate)
            labor_net = stand_price + grand_net

            if zone_fee is not None:
                travel = (Decimal(std_count * p_count) + Decimal(grand_count * gp)) * zone_fee
            else:
                travel = None

            # Options B2C facturées 1 seule fois au démarrage (1er mois ayant au moins 1 passage)
            is_first_active_month = count > 0 and (offset == 0 or len(m0_dates) == 0)
            initial_options = options_startup if is_first_active_month else Decimal("0")

            month_sum = labor_net + (travel if travel is not None else Decimal("0")) + initial_options

            months_out.append({
                "offset": offset,
                "name": label,
                "count": count,
                "has_passages": count > 0,
                "standard_count": std_count,
                "grand_count": grand_count,
                "grand_date": grand_date,
                "dates": [d.isoformat() for d in dates],
                "standard_labor_net": _to_number(stand_price),
                "grand_labor_gross": _to_number(grand_gross),
                "grand_labor_net": _to_number(grand_net),
                "labor_net": _to_number(labor_net),
                "options_total": _to_number(initial_options),
                "transport_total": _to_number(travel) if travel is not None else None,
                "total": _to_number(month_sum) if count > 0 else None,
                "has_complete_price": has_complete_price,
                "status_label": "Aucun passage" if count == 0 else None,
            })

        # Mettre en avant le premier mois réellement actif (ne jamais afficher 0 DH comme gratuit)
        primary_month = months_out[0] if months_out[0]["count"] > 0 else months_out[1]
        if primary_month["count"] == 0:
            raise PricingValidationError(
                "Aucun passage ne correspond aux jours choisis à partir de cette date. Veuillez ajuster la date de début ou vos jours d'intervention.",
                field="date_intervention",
            )

        # Fallback mensuel complet si le démarrage a lieu en cours de mois suivant (offset 1)
        fallback_rec_total = None
        fallback_rec_count = None
        if primary_month["offset"] == 1:
            _, full_m1_dates = _month_dates_for_offset(ref_today, add_months_first_day(ref_today, 1), parsed_days, 1)
            full_cnt = len(full_m1_dates)
            if full_cnt > 0:
                g_rec = 1 if (grand_enabled and g_months == "recurring") else 0
                s_rec = full_cnt - g_rec
                rec_labor = Decimal(s_rec) * base_standard * (Decimal("1") - discount_rate) + (
                    grand_unit_gross * (Decimal("1") - discount_rate) if g_rec else Decimal("0")
                )
                rec_travel = (Decimal(s_rec * p_count) + Decimal(g_rec * gp)) * zone_fee if zone_fee is not None else Decimal("0")
                fallback_rec_total = _to_number(rec_labor + rec_travel)
                fallback_rec_count = full_cnt

        prorata_meta = _compute_subscription_prorata_meta(
            parsed_date,
            parsed_days,
            months_out,
            primary_month,
            fallback_full_month_total=fallback_rec_total,
            fallback_full_month_count=fallback_rec_count,
        )

        return {
            "service_code": "menage_standard",
            "mode": "subscription",
            "currency": "DH",
            "tax_mode": "TTC_A_CONFIRMER",
            "is_devis": False,
            "has_complete_price": has_complete_price,
            "price_excludes_travel": not has_complete_price,
            "people": p_count,
            "hours": h_count,
            "frequency_per_week": freq,
            "weekdays": parsed_days,
            "discount_rate": float(discount_rate),
            "grand_enabled": bool(grand_enabled),
            "grand_people": gp if grand_enabled else None,
            "grand_hours": gh if grand_enabled else None,
            "grand_months": g_months if grand_enabled else None,
            "primary_month_offset": primary_month["offset"],
            "primary_month_name": primary_month["name"],
            "labor_eligible_for_promo": primary_month["labor_net"],
            "options_total": primary_month["options_total"],
            "transport_total": primary_month["transport_total"],
            "total": primary_month["total"],
            **prorata_meta,
            "months": months_out,
            "zone": zone_info,
            "date": parsed_date.isoformat(),
        }

    # 3. Grand ménage autonome (ponctuel uniquement)
    if service_code == "grand_menage":
        p_count = _parse_int_in_range(people, "people", 2, 8)
        h_count = _parse_int_in_range(hours, "hours", 4, 8)
        labor = Decimal(p_count) * Decimal(h_count) * GRAND_HOURLY_RATE
        options_total = (KIT_PRODUCTS_B2C if products else Decimal("0")) + (CLOTHS_B2C if cloths else Decimal("0"))
        travel = Decimal(p_count) * zone_fee if zone_fee is not None else None
        total = labor + options_total + (travel if travel is not None else Decimal("0"))
        return {
            "service_code": "grand_menage",
            "mode": "once",
            "currency": "DH",
            "tax_mode": "TTC_A_CONFIRMER",
            "is_devis": False,
            "has_complete_price": has_complete_price,
            "price_excludes_travel": not has_complete_price,
            "people": p_count,
            "hours": h_count,
            "unit_labor": _to_number(labor),
            "labor_total": _to_number(labor),
            "labor_eligible_for_promo": _to_number(labor),
            "options_total": _to_number(options_total),
            "transport_total": _to_number(travel) if travel is not None else None,
            "total": _to_number(total),
            "zone": zone_info,
            "date": parsed_date.isoformat(),
        }

    # 4. Ménage de Bureaux (HT)
    p_count = _parse_int_in_range(people, "people", 1, 8)
    min_hours = 2 if is_sub else 4
    h_count = _parse_int_in_range(hours, "hours", min_hours, 8)
    base_ht = Decimal(p_count) * Decimal(h_count) * BUREAUX_HOURLY_RATE_HT
    options_per_passage_ht = PRODUCTS_BUREAUX_HT if products else Decimal("0")

    if not is_sub:
        travel_ht = Decimal(p_count) * zone_fee if zone_fee is not None else None
        total_ht = base_ht + options_per_passage_ht + (travel_ht if travel_ht is not None else Decimal("0"))
        weekly_person_hours = p_count * h_count
        return {
            "service_code": "menage_bureaux",
            "mode": "once",
            "currency": "DH",
            "tax_mode": "HT",
            "is_devis": False,
            "has_complete_price": has_complete_price,
            "price_excludes_travel": not has_complete_price,
            "people": p_count,
            "hours": h_count,
            "unit_labor": _to_number(base_ht),
            "labor_total": _to_number(base_ht),
            "labor_eligible_for_promo": _to_number(base_ht),
            "options_total": _to_number(options_per_passage_ht),
            "transport_total": _to_number(travel_ht) if travel_ht is not None else None,
            "total": _to_number(total_ht),
            "suggest_rh_360": weekly_person_hours >= 40,
            "weekly_person_hours": weekly_person_hours,
            "zone": zone_info,
            "date": parsed_date.isoformat(),
        }

    # Bureaux Abonnement (HT)
    freq = _parse_int_in_range(frequency_per_week, "frequency_per_week", 1, 7)
    parsed_days = parse_weekdays(weekdays)
    if len(parsed_days) != freq:
        raise PricingValidationError(
            f"Veuillez sélectionner exactement {freq} jour(s) par semaine (reçu : {len(parsed_days)}).",
            field="weekdays",
        )
    discount_rate = SUBSCRIPTION_DISCOUNT_RATES[freq]
    unit_labor_net_ht = base_ht * (Decimal("1") - discount_rate)
    unit_travel_ht = Decimal(p_count) * zone_fee if zone_fee is not None else None

    m0_label, m0_dates = _month_dates_for_offset(ref_today, parsed_date, parsed_days, 0)
    m1_label, m1_dates = _month_dates_for_offset(ref_today, parsed_date, parsed_days, 1)

    months_out = []
    for offset, label, dates in ((0, m0_label, m0_dates), (1, m1_label, m1_dates)):
        count = len(dates)
        labor_net_ht = Decimal(count) * unit_labor_net_ht
        options_ht = Decimal(count) * options_per_passage_ht
        travel_ht = Decimal(count) * unit_travel_ht if unit_travel_ht is not None else None
        month_sum_ht = labor_net_ht + options_ht + (travel_ht if travel_ht is not None else Decimal("0"))

        months_out.append({
            "offset": offset,
            "name": label,
            "count": count,
            "has_passages": count > 0,
            "dates": [d.isoformat() for d in dates],
            "labor_net": _to_number(labor_net_ht),
            "options_total": _to_number(options_ht),
            "transport_total": _to_number(travel_ht) if travel_ht is not None else None,
            "total": _to_number(month_sum_ht) if count > 0 else None,
            "has_complete_price": has_complete_price,
            "status_label": "Aucun passage" if count == 0 else None,
        })

    primary_month = months_out[0] if months_out[0]["count"] > 0 else months_out[1]
    if primary_month["count"] == 0:
        raise PricingValidationError(
            "Aucun passage ne correspond aux jours choisis à partir de cette date. Veuillez ajuster la date de début ou vos jours d'intervention.",
            field="date_intervention",
        )

    fallback_rec_total = None
    fallback_rec_count = None
    if primary_month["offset"] == 1:
        _, full_m1_dates = _month_dates_for_offset(ref_today, add_months_first_day(ref_today, 1), parsed_days, 1)
        full_cnt = len(full_m1_dates)
        if full_cnt > 0:
            rec_sum_ht = Decimal(full_cnt) * (
                unit_labor_net_ht + options_per_passage_ht + (unit_travel_ht if unit_travel_ht is not None else Decimal("0"))
            )
            fallback_rec_total = _to_number(rec_sum_ht)
            fallback_rec_count = full_cnt

    prorata_meta = _compute_subscription_prorata_meta(
        parsed_date,
        parsed_days,
        months_out,
        primary_month,
        fallback_full_month_total=fallback_rec_total,
        fallback_full_month_count=fallback_rec_count,
    )

    weekly_person_hours = p_count * h_count * freq
    return {
        "service_code": "menage_bureaux",
        "mode": "subscription",
        "currency": "DH",
        "tax_mode": "HT",
        "is_devis": False,
        "has_complete_price": has_complete_price,
        "price_excludes_travel": not has_complete_price,
        "people": p_count,
        "hours": h_count,
        "frequency_per_week": freq,
        "weekdays": parsed_days,
        "discount_rate": float(discount_rate),
        "primary_month_offset": primary_month["offset"],
        "primary_month_name": primary_month["name"],
        "labor_eligible_for_promo": primary_month["labor_net"],
        "options_total": primary_month["options_total"],
        "transport_total": primary_month["transport_total"],
        "total": primary_month["total"],
        **prorata_meta,
        "suggest_rh_360": weekly_person_hours >= 40,
        "weekly_person_hours": weekly_person_hours,
        "months": months_out,
        "zone": zone_info,
        "date": parsed_date.isoformat(),
    }


def apply_promo_to_v6_quote(quote: dict, promo) -> dict:
    """
    Applique une promotion validée UNIQUEMENT sur la main-d'œuvre tarifée (JAMAIS sur le transport).
    """
    if not promo or quote.get("is_devis") or quote.get("total") is None:
        return quote

    eligible = Decimal(str(quote.get("labor_eligible_for_promo") or 0))
    if eligible <= 0:
        return quote

    if promo.reduction_type == "pourcentage":
        discount = (eligible * Decimal(str(promo.reduction))) / Decimal("100")
    else:
        discount = Decimal(str(promo.reduction))

    if promo.plafond_reduction is not None:
        cap = Decimal(str(promo.plafond_reduction))
        if discount > cap:
            discount = cap

    if discount > eligible:
        discount = eligible

    discount = _round_money(discount)
    total_before = Decimal(str(quote["total"]))
    total_after = _round_money(max(Decimal("0"), total_before - discount))

    enriched = dict(quote)
    enriched["promo"] = {
        "code": promo.code,
        "reduction_type": promo.reduction_type,
        "reduction_value": float(promo.reduction),
        "discount_amount": _to_number(discount),
        "applied_on": "labor_only_excluding_transport",
        "total_before_promo": _to_number(total_before),
        "total_after_promo": _to_number(total_after),
    }
    enriched["total_before_promo"] = _to_number(total_before)
    enriched["total"] = _to_number(total_after)
    return enriched
