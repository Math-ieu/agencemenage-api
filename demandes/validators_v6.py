"""
Validateurs d'entrées V6 RC3 :
- Normalisation des chiffres arabes/persans (٠-٩, ۰-۹ -> 0-9)
- Validation et normalisation des numéros de téléphone nationaux et internationaux (AM51)
- Extraction et contrôle de la clé d'idempotence (Section 7 du CDC)
"""
from __future__ import annotations

import re

ARABIC_DIGITS_MAP = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# Maroc national (05/06/07 + 8 chiffres) ou sans le 0 initial (5/6/7 + 8 chiffres)
MOROCCO_NATIONAL_RE = re.compile(r"^0([5-7]\d{8})$")
MOROCCO_SHORT_RE = re.compile(r"^([5-7]\d{8})$")
# Format international E.164 (8 à 15 chiffres après le +)
INTERNATIONAL_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")

IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:@/-]{4,128}$")


def normalize_arabic_digits(value: str) -> str:
    if not value:
        return ""
    return str(value).translate(ARABIC_DIGITS_MAP)


def normalize_and_validate_phone(raw_phone: str, *, allow_blank: bool = False) -> str:
    """
    Normalise un numéro marocain ou international (y compris saisi en chiffres arabes).
    Retourne le numéro normalisé au format E.164 (+212... ou +...) ou lève ValueError
    avec un message compréhensible pour le client.
    """
    raw = normalize_arabic_digits(str(raw_phone or "")).strip()
    if not raw:
        if allow_blank:
            return ""
        raise ValueError("Veuillez saisir votre numéro de téléphone.")

    # Nettoyer les séparateurs courants (espaces, tirets, points, parenthèses)
    cleaned = re.sub(r"[\s().\-]+", "", raw)

    # Interdire les lettres ou symboles non téléphoniques
    if not re.match(r"^\+?\d+$", cleaned):
        raise ValueError("Veuillez saisir un numéro de téléphone valide (chiffres uniquement, avec indicatif si nécessaire).")

    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]

    if re.match(r"^\+2120[5-7]\d{8}$", cleaned):
        cleaned = "+212" + cleaned[5:]

    m_nat = MOROCCO_NATIONAL_RE.match(cleaned)
    if m_nat:
        return "+212" + m_nat.group(1)

    m_short = MOROCCO_SHORT_RE.match(cleaned)
    if m_short:
        return "+212" + m_short.group(1)

    if cleaned.startswith("212") and len(cleaned) == 12 and cleaned[3] in "567":
        return "+" + cleaned

    if INTERNATIONAL_E164_RE.match(cleaned):
        return cleaned

    raise ValueError("Veuillez saisir un numéro de téléphone valide (marocain ou international).")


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
        raise ValueError("Votre demande n'a pas pu être identifiée correctement. Veuillez actualiser la page et réessayer.")
    return cleaned
