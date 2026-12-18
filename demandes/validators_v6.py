"""
Validateurs d'entrées V6 RC4 (C11 / C12 / Arbitrage A07 Option A) :
- Normalisation des chiffres arabes/persans (٠-٩, ۰-۹ -> 0-9)
- Validation internationale stricte par pays via `phonenumbers` (+212 par défaut)
- Normalisation canonique E.164 (ex. +212612345678, +33612345678)
- Extraction et contrôle de la clé d'idempotence (Section 7 du CDC)
"""
from __future__ import annotations

import re

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat

ARABIC_DIGITS_MAP = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# Lettres ou caractères manifestement non téléphoniques
VALID_PHONE_CHARS_RE = re.compile(r"^\+?[\d\s().\-]+$")

IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:@/-]{4,128}$")


def normalize_arabic_digits(value: str) -> str:
    if not value:
        return ""
    return str(value).translate(ARABIC_DIGITS_MAP)


def normalize_and_validate_phone(
    raw_phone: str,
    *,
    allow_blank: bool = False,
    default_region: str = "MA",
) -> str:
    """
    Valide par pays (via `phonenumbers`) et normalise tout numéro marocain ou international
    (y compris saisi en chiffres arabes, 00..., espaces ou tirets).
    Retourne le numéro canonique au format E.164 (+212..., +33..., +1...) ou lève ValueError
    avec un message explicite pour l'utilisateur.
    """
    raw = normalize_arabic_digits(str(raw_phone or "")).strip()
    if not raw:
        if allow_blank:
            return ""
        raise ValueError("Veuillez saisir votre numéro de téléphone.")

    if not VALID_PHONE_CHARS_RE.match(raw):
        raise ValueError(
            "Veuillez saisir un numéro de téléphone valide (chiffres uniquement, avec indicatif pays si hors Maroc)."
        )

    cleaned = re.sub(r"[\s().\-]+", "", raw)
    if not cleaned:
        if allow_blank:
            return ""
        raise ValueError("Veuillez saisir votre numéro de téléphone.")

    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]

    # Cas courant marocain saisi avec +21206... ou 2126... sans le +
    if re.match(r"^\+2120[5-7]\d{8}$", cleaned):
        cleaned = "+212" + cleaned[5:]
    elif re.match(r"^212[5-7]\d{8}$", cleaned):
        cleaned = "+" + cleaned
    elif re.match(r"^2120[5-7]\d{8}$", cleaned):
        cleaned = "+212" + cleaned[4:]

    # Garde-fou : rejeter tout numéro trop court (ex. 6 chiffres) ou trop long (> 15 chiffres E.164)
    digits_only = cleaned.lstrip("+")
    if len(digits_only) < 8 or len(digits_only) > 15:
        raise ValueError(
            "Veuillez saisir un numéro de téléphone complet et valide (marocain ou international)."
        )

    try:
        parsed = phonenumbers.parse(cleaned, None if cleaned.startswith("+") else default_region)
    except NumberParseException as exc:
        raise ValueError(
            "Numéro de téléphone invalide : vérifiez l'indicatif pays et le nombre de chiffres."
        ) from exc

    if not phonenumbers.is_possible_number(parsed) or not phonenumbers.is_valid_number(parsed):
        raise ValueError(
            "Ce numéro de téléphone n'est pas valide pour le pays sélectionné. Vérifiez le format saisi."
        )

    return phonenumbers.format_number(parsed, PhoneNumberFormat.E164)


def get_phone_lookup_variants(e164_phone: str) -> list[str]:
    """
    Retourne les variantes de recherche CRM pour un numéro E.164 canonique (ex. +212612345678 ->
    ['+212612345678', '0612345678', '212612345678']) afin d'assurer la continuité avec
    d'anciennes fiches CRM sans créer de doublons.
    """
    clean = (e164_phone or "").strip()
    if not clean:
        return []
    variants = [clean]
    if clean.startswith("+212") and len(clean) == 13:
        variants.append("0" + clean[4:])
        variants.append(clean[1:])
    elif clean.startswith("+"):
        variants.append(clean[1:])
    return list(dict.fromkeys(variants))


def build_phone_search_variants(raw_query: str) -> list[str]:
    """
    Génère les variantes de recherche téléphone normalisées E.164 / local marocain (CRM-A08 / C12).
    Permet par ex. à une recherche `06 64 33 14 63` ou `0664` de retrouver `+212664331463` et vice-versa.
    """
    normalized = normalize_arabic_digits(str(raw_query or "")).strip()
    if not normalized:
        return []
    compact = re.sub(r"[\s().\-]+", "", normalized)
    if not re.match(r"^\+?\d{3,}$", compact):
        return []

    variants: list[str] = [compact]
    if compact.startswith("00") and len(compact) > 4:
        variants.append("+" + compact[2:])
        variants.append(compact[2:])
        compact = "+" + compact[2:]

    if compact.startswith("+2120") and len(compact) >= 6:
        rest = compact[5:]
        variants.extend([f"+212{rest}", f"212{rest}", f"0{rest}", rest])
    elif compact.startswith("+212") and len(compact) >= 5:
        rest = compact[4:]
        variants.extend([f"212{rest}", f"0{rest}", rest])
    elif compact.startswith("2120") and len(compact) >= 5:
        rest = compact[4:]
        variants.extend([f"+212{rest}", f"212{rest}", f"0{rest}", rest])
    elif compact.startswith("212") and len(compact) >= 4:
        rest = compact[3:]
        variants.extend([f"+{compact}", f"0{rest}", rest])
    elif compact.startswith("0") and len(compact) >= 3 and compact[1] in "5678":
        rest = compact[1:]
        variants.extend([f"+212{rest}", f"212{rest}", rest])
    elif compact.startswith("+") and len(compact) >= 4:
        variants.append(compact[1:])

    return list(dict.fromkeys(v for v in variants if len(v) >= 3))


def extract_idempotency_key(request=None, data=None) -> str | None:
    """
    Extrait la clé d'idempotence depuis l'en-tête HTTP `Idempotency-Key` / `X-Idempotency-Key`
    ou le champ `idempotency_key` du corps de requête.
    """
    raw = None
    if request is not None:
        raw = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    if not raw and isinstance(data, dict):
        raw = data.get("idempotency_key") or data.get("idempotencyKey")

    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    if not IDEMPOTENCY_KEY_RE.match(cleaned):
        raise ValueError(
            "Votre demande n'a pas pu être identifiée correctement. Veuillez actualiser la page et réessayer."
        )
    return cleaned
