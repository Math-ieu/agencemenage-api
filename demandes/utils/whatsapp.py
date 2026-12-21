import json
import logging
import re
import urllib.request
import urllib.error
from urllib.parse import urlsplit
from django.conf import settings

logger = logging.getLogger(__name__)


def _normalize_whatsapp_recipient(raw_phone: str) -> str:
    """Normalize a Moroccan or international phone number to 360Dialog digits-only E.164 format."""
    if not raw_phone:
        return ''
    digits = re.sub(r'\D', '', str(raw_phone))
    if not digits:
        return ''
    if digits.startswith('00'):
        digits = digits[2:]
    if re.match(r'^2120[5-7]\d{8}$', digits):
        digits = '212' + digits[4:]
    elif re.match(r'^0[5-7]\d{8}$', digits):
        digits = '212' + digits[1:]
    elif re.match(r'^[5-7]\d{8}$', digits):
        digits = '212' + digits
    return digits if len(digits) >= 8 else ''


def _sanitize_template_var(value) -> str:
    """Sanitize WhatsApp template body parameters for 360Dialog (no empty strings, newlines, or tabs)."""
    cleaned = re.sub(r'\s+', ' ', str('' if value is None else value).replace('\r', ' ').replace('\n', ' ').replace('\t', ' ')).strip()
    if not cleaned:
        return '-'
    return cleaned[:950]


class WhatsAppService:
    @staticmethod
    def send_template_message(to: str, template_name: str, media_url: str = None, media_type: str = 'document', variables: list = None):
        """
        Sends a WhatsApp template message via 360 Dialog using urllib.
        """
        if getattr(settings, 'NOTIFICATIONS_DISABLED', False):
            logger.info("WhatsApp suppressed by NOTIFICATIONS_DISABLED (preprod isolation). template=%s", template_name)
            return None

        if not settings.D360_API_KEY:
            logger.error("WhatsApp Error: D360_API_KEY is not configured.")
            return None

        override_wa = (getattr(settings, 'NOTIFICATION_TEST_WHATSAPP_OVERRIDE', '') or '').strip()
        if override_wa:
            to = override_wa

        to = _normalize_whatsapp_recipient(to)
        if not to:
            logger.warning("WhatsApp skipped: invalid target phone number for template %s.", template_name)
            return None

        # I08 — Liste blanche fail-closed au dernier adaptateur hors production
        from config.preprod_guards import get_qa_whatsapp_whitelist, is_production_tracking_env
        if not is_production_tracking_env():
            wa_whitelist = get_qa_whatsapp_whitelist()
            if to not in wa_whitelist:
                logger.warning(
                    "[PREPROD_WHITELIST_BLOCKED] WhatsApp bloqué vers un numéro hors liste blanche QA (template=%s).",
                    template_name,
                )
                return None

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {
                    "code": "fr"
                },
                "components": []
            }
        }

        if media_url:
            filename = urlsplit(media_url).path.rstrip('/').split('/')[-1] or 'document'
            header_param = {
                "type": media_type,
                media_type: {
                    "link": media_url
                }
            }
            if media_type == 'document':
                header_param['document']['filename'] = filename

            payload["template"]["components"].append({
                "type": "header",
                "parameters": [header_param]
            })

        if variables:
            body_params = [{"type": "text", "text": _sanitize_template_var(v)} for v in variables]
            payload["template"]["components"].append({
                "type": "body",
                "parameters": body_params
            })

        data = json.dumps(payload).encode('utf-8')
        headers = {
            "D360-API-KEY": settings.D360_API_KEY,
            "Content-Type": "application/json"
        }

        req = urllib.request.Request(settings.D360_API_URL, data=data, headers=headers, method='POST')

        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                res_data = response.read().decode('utf-8')
                logger.info(f"WhatsApp Success: Message sent to {to} using template {template_name}")
                return json.loads(res_data)
        except urllib.error.HTTPError as e:
            error_body = e.read().decode('utf-8')
            logger.error(f"WhatsApp API HTTP Error: {e.code} - {error_body}")
            return None
        except Exception as e:
            logger.error(f"WhatsApp API Error: {str(e)}")
            return None


def get_commercial_for_demande(demande, user=None):
    """
    Returns (commercial_user, phone_number) responsible for a demande.
    Checks:
    1. demande.assigned_to (if phone exists)
    2. demande.client.assigned_commercial (if phone exists)
    3. user (if provided and phone exists)
    """
    if demande:
        if getattr(demande, 'assigned_to', None) and getattr(demande.assigned_to, 'phone', None) and demande.assigned_to.phone.strip():
            return demande.assigned_to, demande.assigned_to.phone.strip()
        if getattr(demande, 'client', None) and getattr(demande.client, 'assigned_commercial', None) and getattr(demande.client.assigned_commercial, 'phone', None) and demande.client.assigned_commercial.phone.strip():
            return demande.client.assigned_commercial, demande.client.assigned_commercial.phone.strip()
    if user and getattr(user, 'phone', None) and user.phone.strip():
        return user, user.phone.strip()
    return None, None


def get_commercial_for_client(client, user=None):
    """
    Returns (commercial_user, phone_number) responsible for a client.
    Checks:
    1. client.assigned_commercial (if phone exists)
    2. user (if provided and phone exists)
    """
    if client and getattr(client, 'assigned_commercial', None) and getattr(client.assigned_commercial, 'phone', None) and client.assigned_commercial.phone.strip():
        return client.assigned_commercial, client.assigned_commercial.phone.strip()
    if user and getattr(user, 'phone', None) and user.phone.strip():
        return user, user.phone.strip()
    return None, None

