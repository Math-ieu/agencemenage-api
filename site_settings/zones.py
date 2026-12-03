import copy
import json
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / "data" / "referentiel_zones_valide.json"
OPERATIONAL_CITIES = ("Casablanca", "Rabat", "Marrakech")
ZONE_VERIFICATION_MESSAGE = (
    "Pour cette zone, notre équipe vérifiera la disponibilité et vous communiquera "
    "les frais de déplacement avant toute confirmation."
)


def normalize_zone_text(value: str) -> str:
    if not value:
        return ""
    text = str(value).strip()
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(text.lower().split())


@lru_cache(maxsize=1)
def _load_raw_default_zones() -> dict:
    with DATA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def default_zones_referentiel() -> dict:
    """Retourne une copie fraîche du référentiel validé des 194 zones."""
    return copy.deepcopy(_load_raw_default_zones())


def validate_zones_referentiel(value) -> dict:
    """Valide la structure du référentiel géographique administrable (fee ∈ {0, 50, None})."""
    if not isinstance(value, dict) or not value:
        raise ValueError("Veuillez renseigner la liste des quartiers par ville.")

    cleaned = {}
    for city, entries in value.items():
        city_name = str(city or "").strip()
        if not city_name:
            raise ValueError("Chaque groupe de quartiers doit indiquer un nom de ville valide.")
        if not isinstance(entries, list):
            raise ValueError(f"La liste des quartiers pour {city_name} est invalide.")

        city_list = []
        seen_ids = set()
        for idx, item in enumerate(entries):
            if not isinstance(item, dict):
                raise ValueError(f"Un quartier de {city_name} est mal renseigné.")
            zone_id = str(item.get("id") or "").strip()
            zone_label = str(item.get("label") or zone_id).strip()
            fee = item.get("fee", None)

            if not zone_id:
                raise ValueError(f"Chaque quartier de {city_name} doit avoir un nom.")
            if zone_id in seen_ids:
                raise ValueError(f"Le quartier « {zone_id} » apparaît en double dans {city_name}.")
            seen_ids.add(zone_id)

            if isinstance(fee, bool) or fee not in (0, 50, None):
                raise ValueError(
                    f"Les frais de déplacement pour « {zone_id} » ({city_name}) doivent être 0 DH, 50 DH ou à définir sur étude."
                )

            city_list.append({
                "id": zone_id,
                "label": zone_label,
                "fee": fee,
            })

        cleaned[city_name] = city_list

    return cleaned


def get_zones_referentiel() -> dict:
    """
    Charge le référentiel des zones depuis SiteConfig (administrable sans code),
    avec fallback garanti sur le JSON validé des 194 zones.
    """
    try:
        from .models import SiteConfig
        config = SiteConfig.objects.only("zones_referentiel").first()
        if config and isinstance(config.zones_referentiel, dict) and config.zones_referentiel:
            return config.zones_referentiel
    except Exception:
        pass
    return default_zones_referentiel()


def resolve_city_key(city: str, referentiel: dict | None = None) -> str | None:
    if not city:
        return None
    ref = referentiel if referentiel is not None else get_zones_referentiel()
    norm = normalize_zone_text(city)
    for key in ref.keys():
        if normalize_zone_text(key) == norm:
            return key
    return None


def lookup_zone(city: str, zone_id_or_label: str | None, referentiel: dict | None = None) -> dict:
    """
    Recherche une zone dans le référentiel validé.
    - Retourne fee = 0 ou 50 uniquement pour une zone connue tarifée.
    - Retourne fee = None et requires_review = True pour toute zone à fee=null,
      'other', 'Autre', vide ou introuvable (JAMAIS de 0 implicite).
    """
    ref = referentiel if referentiel is not None else get_zones_referentiel()
    city_key = resolve_city_key(city, ref)
    raw_zone = str(zone_id_or_label or "").strip()
    norm_zone = normalize_zone_text(raw_zone)

    if not city_key or not raw_zone or norm_zone in ("other", "autre", "autres"):
        return {
            "city": city_key or str(city or "").strip(),
            "id": "other" if norm_zone in ("other", "autre", "autres") else raw_zone,
            "label": raw_zone,
            "fee": None,
            "known": False,
            "requires_review": True,
            "notice": ZONE_VERIFICATION_MESSAGE,
        }

    for entry in ref.get(city_key, []):
        if (
            entry.get("id") == raw_zone
            or normalize_zone_text(entry.get("id", "")) == norm_zone
            or normalize_zone_text(entry.get("label", "")) == norm_zone
        ):
            fee = entry.get("fee")
            fee_val = fee if (not isinstance(fee, bool) and fee in (0, 50)) else None
            requires_review = fee_val is None
            return {
                "city": city_key,
                "id": entry.get("id"),
                "label": entry.get("label"),
                "fee": fee_val,
                "known": True,
                "requires_review": requires_review,
                "notice": ZONE_VERIFICATION_MESSAGE if requires_review else "",
            }

    return {
        "city": city_key,
        "id": raw_zone,
        "label": raw_zone,
        "fee": None,
        "known": False,
        "requires_review": True,
        "notice": ZONE_VERIFICATION_MESSAGE,
    }
