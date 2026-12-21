"""
Garde-fous centralisés d'isolation Préproduction / QA (V6 RC4 Lot 1 : I05, I08, I10).

Garanties fail-closed hors production (`TRACKING_ENVIRONMENT != 'production'`) :
1. Aucun job automatique (facturation, relances, dispatch WhatsApp, suspensions, iCal)
   ne s'exécute en écriture/émission en préproduction tant que `PREPROD_AUTO_JOBS_DISABLED=True`.
2. Aucune notification sortante (Resend e-mail ou 360Dialog WhatsApp) ne peut atteindre
   un destinataire tiers hors liste blanche QA validée par la Direction.
"""
from __future__ import annotations

import logging
import re

from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_QA_EMAIL_WHITELIST = ("contact@agencemenage.ma",)
DEFAULT_QA_WHATSAPP_WHITELIST = ("212664331463",)


def is_production_tracking_env() -> bool:
    """Retourne True uniquement lorsque l'environnement applicatif est explicitement `production`."""
    env = str(getattr(settings, "TRACKING_ENVIRONMENT", "production") or "").strip().lower()
    return env == "production"


def _normalize_digits_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if re.match(r"^2120[5-7]\d{8}$", digits):
        digits = "212" + digits[4:]
    elif re.match(r"^0[5-7]\d{8}$", digits):
        digits = "212" + digits[1:]
    elif re.match(r"^[5-7]\d{8}$", digits):
        digits = "212" + digits
    return digits


def get_qa_email_whitelist() -> set[str]:
    configured = getattr(settings, "NOTIFICATION_QA_EMAIL_WHITELIST", None)
    if configured:
        items = configured if isinstance(configured, (list, tuple, set)) else str(configured).split(",")
        allowed = {str(x or "").strip().lower() for x in items if str(x or "").strip()}
        if allowed:
            return allowed
    override = str(getattr(settings, "NOTIFICATION_TEST_EMAIL_OVERRIDE", "") or "").strip()
    if override:
        return {x.strip().lower() for x in override.replace(";", ",").split(",") if x.strip()}
    return set(DEFAULT_QA_EMAIL_WHITELIST)


def get_qa_whatsapp_whitelist() -> set[str]:
    configured = getattr(settings, "NOTIFICATION_QA_WHATSAPP_WHITELIST", None)
    if configured:
        items = configured if isinstance(configured, (list, tuple, set)) else str(configured).split(",")
        allowed = {_normalize_digits_phone(x) for x in items if _normalize_digits_phone(x)}
        if allowed:
            return allowed
    override = str(getattr(settings, "NOTIFICATION_TEST_WHATSAPP_OVERRIDE", "") or "").strip()
    if override:
        norm = _normalize_digits_phone(override)
        if norm:
            return {norm}
    return set(DEFAULT_QA_WHATSAPP_WHITELIST)


def should_block_auto_job(
    command_name: str,
    *,
    dry_run: bool = False,
    allow_preprod: bool = False,
) -> tuple[bool, str]:
    """
    Évalue si une commande de traitement automatique doit être neutralisée.
    Retourne `(blocked, reason)`.
    """
    if dry_run:
        msg = f"[DRY-RUN] Commande '{command_name}' exécutée en mode simulation : aucune écriture, facture ni notification."
        logger.info(msg)
        return True, msg

    if not is_production_tracking_env():
        disabled = bool(getattr(settings, "PREPROD_AUTO_JOBS_DISABLED", True))
        if disabled and not allow_preprod:
            env = str(getattr(settings, "TRACKING_ENVIRONMENT", "preprod") or "preprod")
            msg = (
                f"[PREPROD_JOB_GUARD] Commande '{command_name}' neutralisée en environnement '{env}' "
                f"(PREPROD_AUTO_JOBS_DISABLED=True) : 0 facture, 0 relance, 0 envoi WhatsApp/e-mail."
            )
            logger.warning(msg)
            return True, msg

    return False, ""
