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

    def __init__(self, message: str, field: str = "pricing", *, code: str = "", extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.field = field
        self.code = code
        self.extra = dict(extra) if isinstance(extra, dict) else {}


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _round_to_step(value: Decimal, step: int) -> Decimal:
    """Arrondit au multiple de `step` le plus proche (ROUND_HALF_UP, ex. multiple de 5 DH)."""
    if step <= 1:
        return _round_money(value)
    step_dec = Decimal(int(step))
    return (value / step_dec).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step_dec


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


def _extract_promo_spec(promo_or_snapshot) -> dict | None:
    """
    Normalise soit une instance ORM `PromoCode`, soit un snapshot versionné dict (`rule_snapshot`).
    """
    if promo_or_snapshot is None:
        return None
    if isinstance(promo_or_snapshot, dict):
        rules = promo_or_snapshot.get("pricing_rules")
        if not isinstance(rules, dict):
            rules = {}
        min_p = promo_or_snapshot.get("min_passages_per_month")
        if min_p is None and rules.get("min_start_passages") is not None:
            min_p = rules.get("min_start_passages")
        return {
            "promo_id": promo_or_snapshot.get("promo_id") or promo_or_snapshot.get("id"),
            "code": str(promo_or_snapshot.get("code") or "").strip(),
            "name": str(promo_or_snapshot.get("name") or "").strip(),
            "version": int(promo_or_snapshot.get("version") or 1),
            "reduction": Decimal(str(promo_or_snapshot.get("reduction") or 0)),
            "reduction_type": str(promo_or_snapshot.get("reduction_type") or "pourcentage"),
            "plafond_reduction": (
                Decimal(str(promo_or_snapshot["plafond_reduction"]))
                if promo_or_snapshot.get("plafond_reduction") is not None
                else None
            ),
            "cumulable": bool(promo_or_snapshot.get("cumulable", False)),
            "preserve_on_renewal": bool(
                promo_or_snapshot.get("preserve_on_renewal") or rules.get("preserve_on_renewal")
            ),
            "min_passages_per_month": int(min_p) if min_p is not None else None,
            "pricing_rules": rules,
        }

    rules = getattr(promo_or_snapshot, "pricing_rules", None)
    if not isinstance(rules, dict):
        rules = {}
    min_p = getattr(promo_or_snapshot, "min_passages_per_month", None)
    if min_p is None and rules.get("min_start_passages") is not None:
        min_p = rules.get("min_start_passages")
    return {
        "promo_id": getattr(promo_or_snapshot, "pk", None),
        "code": str(getattr(promo_or_snapshot, "code", "") or "").strip(),
        "name": str(getattr(promo_or_snapshot, "name", "") or "").strip(),
        "version": int(getattr(promo_or_snapshot, "version", 1) or 1),
        "reduction": Decimal(str(getattr(promo_or_snapshot, "reduction", 0) or 0)),
        "reduction_type": str(getattr(promo_or_snapshot, "reduction_type", "pourcentage") or "pourcentage"),
        "plafond_reduction": (
            Decimal(str(promo_or_snapshot.plafond_reduction))
            if getattr(promo_or_snapshot, "plafond_reduction", None) is not None
            else None
        ),
        "cumulable": bool(getattr(promo_or_snapshot, "cumulable", False)),
        "preserve_on_renewal": bool(
            getattr(promo_or_snapshot, "preserve_on_renewal", False) or rules.get("preserve_on_renewal")
        ),
        "min_passages_per_month": int(min_p) if min_p is not None else None,
        "pricing_rules": rules,
    }


def _suggest_min_passages_start_date(
    *,
    ref_today: date,
    weekdays: list[int],
    min_passages: int,
    primary_offset: int,
) -> str | None:
    """
    Propose une date de démarrage admissible (>= min_passages dans le mois) SANS modifier
    automatiquement la sélection de l'utilisateur.
    """
    max_allowed = last_day_of_next_month(ref_today)
    # 1. Essayer le 1er jour du mois suivant (cas typique d'une souscription en fin de mois courant)
    if primary_offset == 0:
        next_first = add_months_first_day(ref_today, 1)
        if next_first <= max_allowed:
            _, next_dates = _month_dates_for_offset(ref_today, next_first, weekdays, 1)
            if len(next_dates) >= min_passages:
                return next_first.isoformat()
    # 2. Essayer dès aujourd'hui dans le mois courant si cela offre assez de passages
    _, cur_dates = _month_dates_for_offset(ref_today, ref_today, weekdays, 0)
    if len(cur_dates) >= min_passages:
        return ref_today.isoformat()
    # 3. Sinon, 1er jour du mois suivant si dans les bornes
    next_first = add_months_first_day(ref_today, 1)
    if next_first <= max_allowed:
        _, next_dates = _month_dates_for_offset(ref_today, next_first, weekdays, 1)
        if len(next_dates) >= min_passages:
            return next_first.isoformat()
    return None


def _match_fixed_package(
    *,
    fixed_packages: list,
    city_norm: str,
    frequency_per_week: int,
    people: int,
    hours: int,
    grand_count: int,
    grand_people: int,
    grand_hours: int,
    passages_count: int,
    property_type: str = "",
) -> dict | None:
    prop_norm = normalize_zone_text(property_type)
    for pkg in fixed_packages:
        if not isinstance(pkg, dict):
            continue
        pkg_cities = [normalize_zone_text(c) for c in (pkg.get("cities") or []) if str(c or "").strip()]
        if pkg_cities and city_norm not in pkg_cities:
            continue
        pkg_props = [normalize_zone_text(p) for p in (pkg.get("property_types") or []) if str(p or "").strip()]
        if pkg_props and prop_norm and prop_norm not in pkg_props:
            continue
        if int(pkg.get("frequency_per_week") or 0) != int(frequency_per_week):
            continue
        if int(pkg.get("people") or 0) != int(people):
            continue
        if int(pkg.get("hours") or 0) != int(hours):
            continue
        pkg_grand = bool(pkg.get("grand_enabled", True))
        if pkg_grand != (grand_count == 1):
            continue
        if pkg_grand:
            if int(pkg.get("grand_people") or 0) != int(grand_people):
                continue
            if int(pkg.get("grand_hours") or 0) != int(grand_hours):
                continue
        min_p = int(pkg.get("min_passages") if pkg.get("min_passages") is not None else 2)
        max_p = int(pkg.get("max_passages") if pkg.get("max_passages") is not None else 5)
        if passages_count < min_p or passages_count > max_p:
            continue
        return pkg
    return None


def _evaluate_subscription_month_with_advanced_promo(
    *,
    std_count: int,
    grand_count: int,
    people: int,
    hours: int,
    grand_people: int,
    grand_hours: int,
    frequency_per_week: int,
    discount_rate: Decimal,
    city_norm: str,
    zone_fee: Decimal | None,
    options_total: Decimal,
    promo_spec: dict,
    property_type: str = "",
) -> dict:
    """
    Évalue un mois d'abonnement Ménage Standard selon une règle promotionnelle avancée
    (forfaits fixes + prorata Option A, ou -X % avant remise arrondi au pas configuré,
    comparé au tarif abonnement habituel sans cumul).
    """
    count = std_count + grand_count
    rules = promo_spec.get("pricing_rules") or {}
    rounding_step = int(rules.get("rounding_step") or 5)
    fixed_packages = rules.get("fixed_packages") if isinstance(rules.get("fixed_packages"), list) else []

    std_gross_unit = Decimal(people) * Decimal(hours) * STANDARD_HOURLY_RATE
    grand_gross_unit = (
        Decimal(grand_people) * Decimal(grand_hours) * GRAND_HOURLY_RATE
        if grand_count > 0
        else Decimal("0")
    )

    # Tarif habituel comparable à périmètre égal (sans remise promo)
    std_sub_unit = std_gross_unit * (Decimal("1") - discount_rate)
    grand_sub_unit = grand_gross_unit * (Decimal("1") - discount_rate) if grand_count > 0 else Decimal("0")
    standard_labor_net = Decimal(std_count) * std_sub_unit + Decimal(grand_count) * grand_sub_unit
    standard_transport = (
        (Decimal(std_count * people) + Decimal(grand_count * grand_people)) * zone_fee
        if zone_fee is not None
        else None
    )
    comparable_standard_total = _round_money(
        standard_labor_net + (standard_transport if standard_transport is not None else Decimal("0")) + options_total
    )

    matched_pkg = _match_fixed_package(
        fixed_packages=fixed_packages,
        city_norm=city_norm,
        frequency_per_week=frequency_per_week,
        people=people,
        hours=hours,
        grand_count=grand_count,
        grand_people=grand_people,
        grand_hours=grand_hours,
        passages_count=count,
        property_type=property_type,
    )

    if matched_pkg is not None:
        base_passages = int(matched_pkg.get("base_passages") or 4)
        fixed_price_base = Decimal(str(matched_pkg["fixed_price_4"]))
        extra_std_price = Decimal(str(matched_pkg["extra_standard_passage_price"]))
        # Option A : forfait ferme 4 passages + (N - 4) × passage standard supplémentaire (sans arrondi)
        package_amount = fixed_price_base + Decimal(count - base_passages) * extra_std_price

        includes_city_transport = bool(matched_pkg.get("includes_city_base_transport", False))
        if includes_city_transport:
            # Ex. Marrakech : les 50 DH/intervenante/passage sont déjà compris dans le forfait fixe
            if zone_fee is not None:
                transport_included = (Decimal(std_count * people) + Decimal(grand_count * grand_people)) * zone_fee
                transport_extra = Decimal("0")
                labor_effective = package_amount - transport_included
            else:
                transport_included = Decimal("0")
                transport_extra = None
                labor_effective = package_amount
        else:
            # Ex. Casa/Rabat : suppléments de zone (ex. Almaz +50 DH) ajoutés sans remise
            transport_included = Decimal("0")
            transport_extra = standard_transport
            labor_effective = package_amount

        final_total = _round_money(
            package_amount + (transport_extra if transport_extra is not None else Decimal("0")) + options_total
        )
        real_discount = _round_money(max(Decimal("0"), comparable_standard_total - final_total))

        return {
            "applied_rule": "fixed_package",
            "package_code": str(matched_pkg.get("code") or ""),
            "package_label": str(matched_pkg.get("label") or ""),
            "comparable_standard_total": comparable_standard_total,
            "comparable_standard_labor": _round_money(standard_labor_net),
            "labor_after_promo": _round_money(labor_effective),
            "package_amount": _round_money(package_amount),
            "transport_included_in_package": _round_money(transport_included),
            "transport_extra": _round_money(transport_extra) if transport_extra is not None else None,
            "options_total": _round_money(options_total),
            "total": final_total,
            "real_discount_amount": real_discount,
            "unit_standard_after_promo": _round_money(extra_std_price),
            "is_better_than_standard": real_discount > Decimal("0"),
        }

    # Autres configurations éligibles :
    # Calculer sur le tarif normal avant remise -> appliquer X % -> arrondir au multiple de 5 DH par passage ->
    # comparer au tarif habituel de l'abonnement (sans cumul) et retenir le plus avantageux.
    promo_pct = promo_spec["reduction"] if promo_spec["reduction_type"] == "pourcentage" else Decimal("0")
    promo_std_unit = _round_to_step(std_gross_unit * (Decimal("1") - promo_pct / Decimal("100")), rounding_step)
    promo_grand_unit = (
        _round_to_step(grand_gross_unit * (Decimal("1") - promo_pct / Decimal("100")), rounding_step)
        if grand_count > 0
        else Decimal("0")
    )
    promo_labor_total = Decimal(std_count) * promo_std_unit + Decimal(grand_count) * promo_grand_unit

    if promo_spec.get("plafond_reduction") is not None:
        max_disc = Decimal(str(promo_spec["plafond_reduction"]))
        gross_total = Decimal(std_count) * std_gross_unit + Decimal(grand_count) * grand_gross_unit
        if gross_total - promo_labor_total > max_disc:
            promo_labor_total = max(Decimal("0"), gross_total - max_disc)

    compare_std = bool(rules.get("compare_with_standard_subscription", True))
    if compare_std and standard_labor_net <= promo_labor_total:
        # Conserver le tarif abonnement habituel NON arrondi s'il est plus avantageux ou égal (ex. 6/7x/sem = 25% -> 180 DH)
        chosen_labor = _round_money(standard_labor_net)
        applied_rule = "standard_subscription_more_favorable"
        unit_std_final = _round_money(std_sub_unit)
    else:
        chosen_labor = _round_money(promo_labor_total)
        applied_rule = "promo_percent_rounded"
        unit_std_final = _round_money(promo_std_unit)

    final_total = _round_money(
        chosen_labor + (standard_transport if standard_transport is not None else Decimal("0")) + options_total
    )
    real_discount = _round_money(max(Decimal("0"), comparable_standard_total - final_total))

    return {
        "applied_rule": applied_rule,
        "package_code": None,
        "package_label": None,
        "comparable_standard_total": comparable_standard_total,
        "comparable_standard_labor": _round_money(standard_labor_net),
        "labor_after_promo": chosen_labor,
        "package_amount": None,
        "transport_included_in_package": Decimal("0"),
        "transport_extra": _round_money(standard_transport) if standard_transport is not None else None,
        "options_total": _round_money(options_total),
        "total": final_total,
        "real_discount_amount": real_discount,
        "unit_standard_after_promo": unit_std_final,
        "is_better_than_standard": real_discount > Decimal("0"),
    }


def apply_promo_to_v6_quote(
    quote: dict,
    promo,
    *,
    property_type: str = "",
    today: date | None = None,
    enforce_min_passages: bool = True,
) -> dict:
    """
    Applique une promotion validée au devis serveur V6.
    - Pour une promo classique (`pricing_rules` vide) : remise sur la main-d'œuvre tarifée uniquement (hors transport).
    - Pour une promo avancée réutilisable (`strategy == 'best_of_fixed_or_percent'`, ex. AM2027) :
      forfaits fermes 4 passages + prorata Option A (2–5 passages) ou -X % avant remise arrondi au pas configuré
      comparé sans cumul au tarif habituel de l'abonnement, sur tous les mois actifs du devis.
    """
    promo_spec = _extract_promo_spec(promo)
    if not promo_spec or quote.get("is_devis") or quote.get("total") is None:
        return quote

    rules = promo_spec.get("pricing_rules") or {}
    strategy = str(rules.get("strategy") or "standard").strip()

    # Vérification du nombre minimum de passages au démarrage si configuré (ex. AM2027 : min 2 passages)
    min_start = promo_spec.get("min_passages_per_month")
    if (
        enforce_min_passages
        and min_start is not None
        and quote.get("mode") == "subscription"
        and quote.get("service_code") == "menage_standard"
    ):
        months_raw = quote.get("months") or []
        primary_off = int(quote.get("primary_month_offset") or 0)
        primary_m = next((m for m in months_raw if m.get("offset") == primary_off), None)
        if primary_m and int(primary_m.get("count") or 0) < int(min_start):
            ref_today = today if today is not None else today_casablanca()
            suggested = _suggest_min_passages_start_date(
                ref_today=ref_today,
                weekdays=list(quote.get("weekdays") or []),
                min_passages=int(min_start),
                primary_offset=primary_off,
            )
            msg = (
                f"L'offre {promo_spec['code']} nécessite au minimum {min_start} passages sur le mois de démarrage "
                f"({primary_m.get('count', 0)} passage prévu actuellement). "
                "Veuillez ajuster votre date de démarrage ou choisir un démarrage le mois suivant."
            )
            raise PricingValidationError(
                msg,
                field="date_intervention",
                code="min_passages_not_met",
                extra={
                    "reason_code": "min_passages_not_met",
                    "min_passages": int(min_start),
                    "actual_passages": int(primary_m.get("count") or 0),
                    "suggested_start_date": suggested,
                },
            )

    # Stratégie avancée pour abonnement Ménage Standard (ex. AM2027)
    if (
        strategy == "best_of_fixed_or_percent"
        and quote.get("mode") == "subscription"
        and quote.get("service_code") == "menage_standard"
    ):
        zone_info = quote.get("zone") if isinstance(quote.get("zone"), dict) else {}
        city_norm = normalize_zone_text(zone_info.get("city") or "")
        zone_fee_raw = zone_info.get("fee")
        zone_fee = Decimal(str(zone_fee_raw)) if zone_fee_raw in (0, 50) else None
        people = int(quote.get("people") or 1)
        hours = int(quote.get("hours") or 4)
        freq = int(quote.get("frequency_per_week") or 1)
        discount_rate = Decimal(str(quote.get("discount_rate") or 0))
        grand_people = int(quote.get("grand_people") or 0)
        grand_hours = int(quote.get("grand_hours") or 0)

        enriched = dict(quote)
        new_months = []
        primary_off = int(quote.get("primary_month_offset") or 0)
        primary_eval = None
        next_eval = None

        for m in (quote.get("months") or []):
            m_copy = dict(m)
            cnt = int(m_copy.get("count") or 0)
            if cnt <= 0:
                new_months.append(m_copy)
                continue

            std_cnt = int(m_copy.get("standard_count") or 0)
            grd_cnt = int(m_copy.get("grand_count") or 0)
            m_opts = Decimal(str(m_copy.get("options_total") or 0))

            ev = _evaluate_subscription_month_with_advanced_promo(
                std_count=std_cnt,
                grand_count=grd_cnt,
                people=people,
                hours=hours,
                grand_people=grand_people,
                grand_hours=grand_hours,
                frequency_per_week=freq,
                discount_rate=discount_rate,
                city_norm=city_norm,
                zone_fee=zone_fee,
                options_total=m_opts,
                promo_spec=promo_spec,
                property_type=property_type,
            )

            m_copy["comparable_standard_total"] = _to_number(ev["comparable_standard_total"])
            m_copy["real_discount_amount"] = _to_number(ev["real_discount_amount"])
            m_copy["total_before_promo"] = _to_number(ev["comparable_standard_total"])
            m_copy["total"] = _to_number(ev["total"])
            m_copy["labor_after_promo"] = _to_number(ev["labor_after_promo"])
            m_copy["applied_rule"] = ev["applied_rule"]
            m_copy["package_code"] = ev["package_code"]
            m_copy["package_label"] = ev["package_label"]
            m_copy["transport_included_in_package"] = _to_number(ev["transport_included_in_package"])
            m_copy["transport_extra"] = (
                _to_number(ev["transport_extra"]) if ev["transport_extra"] is not None else None
            )
            m_copy["transport_total"] = (
                _to_number(ev["transport_extra"]) if ev["transport_extra"] is not None else None
            )
            m_copy["unit_standard_after_promo"] = _to_number(ev["unit_standard_after_promo"])
            new_months.append(m_copy)

            if m_copy.get("offset") == primary_off:
                primary_eval = ev
            elif m_copy.get("offset") == 1:
                next_eval = ev

        if primary_eval is None:
            return quote

        # Calcul du mensuel récurrent (avec avantage promo maintenu sur mois complet suivant)
        recurring_total = None
        recurring_comparable = None
        if primary_off == 0 and next_eval is not None:
            recurring_total = _to_number(next_eval["total"])
            recurring_comparable = _to_number(next_eval["comparable_standard_total"])
        elif primary_off == 1:
            # Recalculer un mois complet (offset 1 complet, hors options de démarrage) avec la règle promo
            rec_cnt = quote.get("recurring_month_count")
            if rec_cnt and int(rec_cnt) > 0:
                g_rec = 1 if (quote.get("grand_enabled") and quote.get("grand_months") == "recurring") else 0
                s_rec = int(rec_cnt) - g_rec
                rec_ev = _evaluate_subscription_month_with_advanced_promo(
                    std_count=s_rec,
                    grand_count=g_rec,
                    people=people,
                    hours=hours,
                    grand_people=grand_people,
                    grand_hours=grand_hours,
                    frequency_per_week=freq,
                    discount_rate=discount_rate,
                    city_norm=city_norm,
                    zone_fee=zone_fee,
                    options_total=Decimal("0"),
                    promo_spec=promo_spec,
                    property_type=property_type,
                )
                recurring_total = _to_number(rec_ev["total"])
                recurring_comparable = _to_number(rec_ev["comparable_standard_total"])

        comp_std = primary_eval["comparable_standard_total"]
        final_tot = primary_eval["total"]
        real_disc = primary_eval["real_discount_amount"]
        eff_pct = (
            float(_round_money((real_disc / comp_std) * Decimal("100")))
            if comp_std > 0 and real_disc > 0
            else 0.0
        )

        enriched["months"] = new_months
        enriched["total_before_promo"] = _to_number(comp_std)
        enriched["comparable_standard_total"] = _to_number(comp_std)
        enriched["total"] = _to_number(final_tot)
        enriched["transport_total"] = (
            _to_number(primary_eval["transport_extra"])
            if primary_eval["transport_extra"] is not None
            else None
        )
        enriched["transport_included_in_package"] = _to_number(primary_eval["transport_included_in_package"])
        if recurring_total is not None:
            enriched["recurring_monthly_total"] = recurring_total
            enriched["recurring_comparable_standard_total"] = recurring_comparable
        enriched["promo"] = {
            "code": promo_spec["code"],
            "name": promo_spec["name"],
            "version": promo_spec["version"],
            "strategy": strategy,
            "applied_rule": primary_eval["applied_rule"],
            "package_code": primary_eval["package_code"],
            "package_label": primary_eval["package_label"],
            "reduction_type": promo_spec["reduction_type"],
            "reduction_value": float(promo_spec["reduction"]),
            "discount_amount": _to_number(real_disc),
            "effective_discount_percent": eff_pct,
            "applied_on": "prestations_before_discount_best_of",
            "comparable_standard_total": _to_number(comp_std),
            "total_before_promo": _to_number(comp_std),
            "total_after_promo": _to_number(final_tot),
            "transport_included_in_package": _to_number(primary_eval["transport_included_in_package"]),
            "unit_standard_after_promo": _to_number(primary_eval["unit_standard_after_promo"]),
            "is_better_than_standard": primary_eval["is_better_than_standard"],
            "preserve_on_renewal": promo_spec["preserve_on_renewal"],
            "recurring_monthly_total": recurring_total,
            "recurring_comparable_standard_total": recurring_comparable,
        }
        return enriched

    # Stratégie standard historique (main-d'œuvre tarifée uniquement, hors transport)
    eligible = Decimal(str(quote.get("labor_eligible_for_promo") or 0))
    if eligible <= 0:
        return quote

    if promo_spec["reduction_type"] == "pourcentage":
        discount = (eligible * promo_spec["reduction"]) / Decimal("100")
    else:
        discount = promo_spec["reduction"]

    if promo_spec["plafond_reduction"] is not None:
        cap = promo_spec["plafond_reduction"]
        if discount > cap:
            discount = cap

    if discount > eligible:
        discount = eligible

    discount = _round_money(discount)
    total_before = Decimal(str(quote["total"]))
    total_after = _round_money(max(Decimal("0"), total_before - discount))

    enriched = dict(quote)
    enriched["promo"] = {
        "code": promo_spec["code"],
        "name": promo_spec["name"],
        "version": promo_spec["version"],
        "strategy": "standard",
        "applied_rule": "standard_promo",
        "reduction_type": promo_spec["reduction_type"],
        "reduction_value": float(promo_spec["reduction"]),
        "discount_amount": _to_number(discount),
        "applied_on": "labor_only_excluding_transport",
        "comparable_standard_total": _to_number(total_before),
        "total_before_promo": _to_number(total_before),
        "total_after_promo": _to_number(total_after),
        "preserve_on_renewal": promo_spec["preserve_on_renewal"],
    }
    enriched["total_before_promo"] = _to_number(total_before)
    enriched["comparable_standard_total"] = _to_number(total_before)
    enriched["total"] = _to_number(total_after)
    return enriched


def build_subscription_promo_entitlement(promo, *, subscribed_at: datetime | None = None) -> dict | None:
    """
    Crée l'état versionné initial du droit promotionnel rattaché à une demande d'abonnement.
    Statut initial = `pending_confirmation` (ne jamais assimiler une demande non confirmée
    à un avantage acquis — AM03).
    """
    if promo is None:
        return None
    snapshot = promo.build_rule_snapshot() if hasattr(promo, "build_rule_snapshot") else _extract_promo_spec(promo)
    if not snapshot:
        return None
    now_dt = now_casablanca(subscribed_at)
    return {
        "promo_id": snapshot.get("promo_id"),
        "code": snapshot.get("code"),
        "name": snapshot.get("name"),
        "promo_version": int(snapshot.get("version") or 1),
        "preserve_on_renewal": bool(snapshot.get("preserve_on_renewal")),
        "status": "pending_confirmation",
        "subscribed_at": now_dt.isoformat(),
        "acquired_at": None,
        "lost_at": None,
        "lost_reason": None,
        "valid_from": snapshot.get("valid_from"),
        "valid_until": snapshot.get("valid_until"),
        "rule_snapshot": snapshot,
    }


def activate_subscription_promo_entitlement(demande, *, now: datetime | None = None) -> bool:
    """
    Passe un droit promotionnel `pending_confirmation` à `active` lors de la validation
    effective de l'abonnement. Ne réactive JAMAIS un droit déjà `revoked`.
    """
    if demande is None or not isinstance(demande.formulaire_data, dict):
        return False
    ent = demande.formulaire_data.get("promo_entitlement")
    if not isinstance(ent, dict):
        return False
    if ent.get("status") != "pending_confirmation":
        return False
    fd = dict(demande.formulaire_data)
    updated_ent = dict(ent)
    updated_ent["status"] = "active"
    updated_ent["acquired_at"] = now_casablanca(now).isoformat()
    fd["promo_entitlement"] = updated_ent
    demande.formulaire_data = fd
    demande.save(update_fields=["formulaire_data"])
    return True


def revoke_subscription_promo_entitlement(
    demande,
    *,
    reason: str = "subscription_interrupted",
    now: datetime | None = None,
) -> bool:
    """
    Révoque définitivement l'avantage promotionnel d'un abonnement suite à une résiliation
    ou une interruption. Aucune modification rétroactive des documents existants.
    """
    if demande is None or not isinstance(demande.formulaire_data, dict):
        return False
    ent = demande.formulaire_data.get("promo_entitlement")
    if not isinstance(ent, dict):
        return False
    if ent.get("status") == "revoked":
        return False
    fd = dict(demande.formulaire_data)
    updated_ent = dict(ent)
    updated_ent["status"] = "revoked"
    updated_ent["lost_at"] = now_casablanca(now).isoformat()
    updated_ent["lost_reason"] = str(reason or "subscription_interrupted")
    fd["promo_entitlement"] = updated_ent
    demande.formulaire_data = fd
    demande.save(update_fields=["formulaire_data"])
    return True


def calculate_subscription_renewal_quote(
    demande,
    target_year: int,
    target_month: int,
    *,
    as_of_date: date | None = None,
    referentiel: dict | None = None,
) -> dict:
    """
    Calcule le tarif officiel d'un mois de renouvellement (ex. février / mars 2027)
    d'après le calendrier réel du mois cible :
    - Préserve l'avantage promotionnel versionné si l'abonnement est actif sans interruption
      (même après expiration publique du code promo).
    - N'applique PAS l'avantage si la demande n'est pas confirmée (`en_attente`) ou si
      l'abonnement a été interrompu / suspendu / résilié.
    - N'inclut pas les options de démarrage (facturées 1 seule fois au 1er mois).
    """
    fd = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
    base_quote = fd.get("server_pricing_v6") if isinstance(fd.get("server_pricing_v6"), dict) else {}
    if not base_quote or base_quote.get("mode") != "subscription":
        raise PricingValidationError(
            "Impossible de simuler le renouvellement : cette demande ne dispose pas d'une configuration d'abonnement V6.",
            field="demande",
        )

    first_of_target = date(int(target_year), int(target_month), 1)
    end_of_target = last_day_of_month(int(target_year), int(target_month))
    weekdays = parse_weekdays(base_quote.get("weekdays") or fd.get("weekdays") or [])
    if not weekdays:
        raise PricingValidationError("Aucun jour récurrent configuré sur cet abonnement.", field="weekdays")

    dates: list[date] = []
    for day_num in range(1, end_of_target.day + 1):
        d = date(int(target_year), int(target_month), day_num)
        if python_weekday_to_js(d) in weekdays:
            dates.append(d)

    count = len(dates)
    service_code = str(base_quote.get("service_code") or "menage_standard")
    people = int(base_quote.get("people") or 1)
    hours = int(base_quote.get("hours") or 4)
    freq = int(base_quote.get("frequency_per_week") or len(weekdays))
    discount_rate = SUBSCRIPTION_DISCOUNT_RATES.get(freq, Decimal(str(base_quote.get("discount_rate") or 0)))

    zone_info = base_quote.get("zone") if isinstance(base_quote.get("zone"), dict) else None
    if zone_info is None:
        ref = referentiel if referentiel is not None else get_zones_referentiel()
        zone_info = lookup_zone(
            fd.get("city") or (demande.client.city if demande.client else ""),
            fd.get("zone_id") or fd.get("quartier") or "",
            referentiel=ref,
        )
    zone_fee = Decimal(str(zone_info["fee"])) if zone_info and zone_info.get("fee") in (0, 50) else None
    has_complete_price = zone_fee is not None

    grand_enabled = bool(base_quote.get("grand_enabled", False))
    grand_months = normalize_zone_text(base_quote.get("grand_months") or "recurring")
    grand_people = int(base_quote.get("grand_people") or max(2, people)) if grand_enabled else 0
    grand_hours = int(base_quote.get("grand_hours") or hours) if grand_enabled else 0
    grand_count = 1 if (grand_enabled and grand_months == "recurring" and count > 0) else 0
    std_count = count - grand_count
    grand_date = dates[-1].isoformat() if grand_count else None

    std_gross = Decimal(people) * Decimal(hours) * STANDARD_HOURLY_RATE
    grand_gross = Decimal(grand_people) * Decimal(grand_hours) * GRAND_HOURLY_RATE if grand_count else Decimal("0")
    standard_labor_net = (
        Decimal(std_count) * std_gross * (Decimal("1") - discount_rate)
        + grand_gross * (Decimal("1") - discount_rate)
    )
    standard_transport = (
        (Decimal(std_count * people) + Decimal(grand_count * grand_people)) * zone_fee
        if zone_fee is not None
        else None
    )
    comparable_total = _round_money(
        standard_labor_net + (standard_transport if standard_transport is not None else Decimal("0"))
    )

    # Évaluer le droit acquis AM03 (distinct de l'expiration publique du code)
    ent = fd.get("promo_entitlement") if isinstance(fd.get("promo_entitlement"), dict) else None
    next_month_status = normalize_zone_text(fd.get("statut_mois_prochain") or "")
    is_demande_terminated_or_unconfirmed = demande.statut in ("en_attente", "annule", "resilie")
    is_interrupted = next_month_status in ("suspendu", "stand-by", "standby", "resilie")

    entitlement_applied = False
    entitlement_reason = "no_promo_entitlement"
    applied_rule = "standard_subscription"
    package_code = None
    package_label = None
    final_total = comparable_total
    real_discount = Decimal("0")
    transport_included = Decimal("0")
    transport_extra = standard_transport
    unit_std_after = _round_money(std_gross * (Decimal("1") - discount_rate))
    code_is_publicly_expired = False

    if ent:
        ref_date = as_of_date if as_of_date is not None else first_of_target
        raw_until = ent.get("valid_until")
        if raw_until:
            try:
                code_is_publicly_expired = ref_date > date.fromisoformat(str(raw_until)[:10])
            except ValueError:
                code_is_publicly_expired = False

        if demande.statut == "en_attente" or ent.get("status") == "pending_confirmation":
            entitlement_reason = "pending_confirmation_not_acquired"
        elif ent.get("status") == "revoked" or is_demande_terminated_or_unconfirmed or is_interrupted:
            entitlement_reason = "revoked_after_interruption_or_termination"
        elif not ent.get("preserve_on_renewal"):
            entitlement_reason = "promo_not_preserving_on_renewal"
        elif ent.get("status") == "active" and service_code == "menage_standard" and count > 0:
            snap = ent.get("rule_snapshot") if isinstance(ent.get("rule_snapshot"), dict) else None
            promo_spec = _extract_promo_spec(snap)
            if promo_spec:
                strategy = str((promo_spec.get("pricing_rules") or {}).get("strategy") or "standard")
                if strategy == "best_of_fixed_or_percent":
                    ev = _evaluate_subscription_month_with_advanced_promo(
                        std_count=std_count,
                        grand_count=grand_count,
                        people=people,
                        hours=hours,
                        grand_people=grand_people,
                        grand_hours=grand_hours,
                        frequency_per_week=freq,
                        discount_rate=discount_rate,
                        city_norm=normalize_zone_text(zone_info.get("city") or ""),
                        zone_fee=zone_fee,
                        options_total=Decimal("0"),
                        promo_spec=promo_spec,
                        property_type=str(fd.get("property_type") or ""),
                    )
                    entitlement_applied = True
                    entitlement_reason = (
                        "acquired_preserved_after_public_expiry"
                        if code_is_publicly_expired
                        else "acquired_active"
                    )
                    applied_rule = ev["applied_rule"]
                    package_code = ev["package_code"]
                    package_label = ev["package_label"]
                    final_total = ev["total"]
                    real_discount = ev["real_discount_amount"]
                    transport_included = ev["transport_included_in_package"]
                    transport_extra = ev["transport_extra"]
                    unit_std_after = ev["unit_standard_after_promo"]
                else:
                    # Promo classique avec preserve_on_renewal=True
                    if promo_spec["reduction_type"] == "pourcentage":
                        disc = (standard_labor_net * promo_spec["reduction"]) / Decimal("100")
                    else:
                        disc = promo_spec["reduction"]
                    if promo_spec["plafond_reduction"] is not None:
                        disc = min(disc, promo_spec["plafond_reduction"])
                    disc = _round_money(min(disc, standard_labor_net))
                    final_total = _round_money(max(Decimal("0"), comparable_total - disc))
                    real_discount = disc
                    entitlement_applied = True
                    entitlement_reason = (
                        "acquired_preserved_after_public_expiry"
                        if code_is_publicly_expired
                        else "acquired_active"
                    )
                    applied_rule = "standard_promo"

    month_label = f"{MONTH_NAMES_FR[int(target_month) - 1]} {int(target_year)}"
    return {
        "demande_id": demande.pk,
        "target_year": int(target_year),
        "target_month": int(target_month),
        "month_name": month_label,
        "count": count,
        "standard_count": std_count,
        "grand_count": grand_count,
        "grand_date": grand_date,
        "dates": [d.isoformat() for d in dates],
        "has_complete_price": has_complete_price,
        "comparable_standard_total": _to_number(comparable_total),
        "real_discount_amount": _to_number(real_discount),
        "total": _to_number(final_total),
        "transport_included_in_package": _to_number(transport_included),
        "transport_extra": _to_number(transport_extra) if transport_extra is not None else None,
        "options_total": 0,
        "unit_standard_after_promo": _to_number(unit_std_after),
        "applied_rule": applied_rule,
        "package_code": package_code,
        "package_label": package_label,
        "promo_code": ent.get("code") if ent else None,
        "promo_version": ent.get("promo_version") if ent else None,
        "entitlement_status": ent.get("status") if ent else "none",
        "entitlement_applied": entitlement_applied,
        "entitlement_reason": entitlement_reason,
        "code_is_publicly_expired": code_is_publicly_expired,
    }
