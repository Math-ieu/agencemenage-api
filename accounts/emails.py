import os
import html
import json
import urllib.request
import urllib.error
import logging
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


def _sanitize_subject(subject: str) -> str:
    return ' '.join(str(subject or '').replace('\r', ' ').replace('\n', ' ').split())


def _normalize_recipients(to_email):
    """Normalize a single email, comma/semicolon-separated string, or iterable into a deduplicated list."""
    if isinstance(to_email, (list, tuple, set)):
        raw_items = to_email
    else:
        raw_items = str(to_email or '').replace(';', ',').split(',')

    seen = set()
    recipients = []
    for item in raw_items:
        addr = str(item or '').strip()
        if addr and addr.lower() not in seen and '@' in addr and '\r' not in addr and '\n' not in addr:
            seen.add(addr.lower())
            recipients.append(addr)
    return recipients


def send_resend_email(to_email, subject, html_content, *, attachments=None, reply_to=None):
    """
    Sends an email using Resend API (optionally with Base64 attachments and Reply-To).
    """
    if getattr(settings, 'NOTIFICATIONS_DISABLED', False):
        logger.info("Resend email suppressed by NOTIFICATIONS_DISABLED (preprod isolation). Subject=%s", _sanitize_subject(subject))
        return False

    api_key = getattr(settings, 'RESEND_API_KEY', None)
    if not api_key:
        logger.warning("RESEND_API_KEY is not set. Cannot send email.")
        return False

    override_email = (getattr(settings, 'NOTIFICATION_TEST_EMAIL_OVERRIDE', '') or '').strip()
    if override_email:
        recipients = _normalize_recipients(override_email)
        subject = f"[PREPROD TEST] {subject}"
    else:
        recipients = _normalize_recipients(to_email)

    # I08 — Liste blanche fail-closed au dernier adaptateur hors production
    from config.preprod_guards import get_qa_email_whitelist, is_production_tracking_env
    if not is_production_tracking_env():
        whitelist = get_qa_email_whitelist()
        blocked = [r for r in recipients if r.lower() not in whitelist]
        recipients = [r for r in recipients if r.lower() in whitelist]
        if blocked:
            logger.warning(
                "[PREPROD_WHITELIST_BLOCKED] E-mail bloqué vers %d destinataire(s) hors liste blanche QA (Subject=%s).",
                len(blocked),
                _sanitize_subject(subject),
            )
        if not recipients:
            return False

    if not recipients:
        logger.warning("No valid recipient address provided. Cannot send email.")
        return False

    from_email = (getattr(settings, 'RESEND_FROM_EMAIL', None) or '').strip() or 'notification@agencemenage.ma'
    url = 'https://api.resend.com/emails'
    payload = {
        'from': from_email,
        'to': recipients if len(recipients) > 1 else recipients[0],
        'subject': _sanitize_subject(subject),
        'html': html_content,
    }

    if reply_to:
        reply_list = _normalize_recipients(reply_to)
        if reply_list:
            payload['reply_to'] = reply_list[0] if len(reply_list) == 1 else reply_list

    if attachments:
        clean_attachments = [
            {
                'filename': str(att['filename']),
                'content': str(att['content']),
            }
            for att in attachments
            if isinstance(att, dict) and att.get('filename') and att.get('content')
        ]
        if clean_attachments:
            payload['attachments'] = clean_attachments

    req_data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=req_data,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0'
        },
        method='POST'
    )

    timeout_seconds = 25 if payload.get('attachments') else 15
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as response:
            res_body = response.read().decode('utf-8')
            logger.info(f"Resend success: {res_body}")
            return True
    except urllib.error.HTTPError as e:
        logger.error(f"Resend HTTP Error {e.code}: {e.read().decode('utf-8')}")
        return False
    except Exception as e:
        logger.error(f"Resend unexpected error: {str(e)}")
        return False


def get_base_html_template(title, content):
    """
    Generates a beautifully styled, responsive HTML email template using premium design tokens.
    """
    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(str(title or ''))}</title>
  <style>
    body {{
      font-family: 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      background-color: #f8fafc;
      color: #334155;
      margin: 0;
      padding: 0;
      -webkit-font-smoothing: antialiased;
    }}
    .wrapper {{
      width: 100%;
      table-layout: fixed;
      background-color: #f8fafc;
      padding: 40px 0;
    }}
    .container {{
      max-width: 600px;
      margin: 0 auto;
      background-color: #ffffff;
      border-radius: 16px;
      overflow: hidden;
      box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.05), 0 2px 4px -2px rgb(0 0 0 / 0.05);
      border: 1px solid #e2e8f0;
    }}
    .header {{
      background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%);
      padding: 40px 30px;
      text-align: center;
      border-bottom: 4px solid #d97706;
    }}
    .header h1 {{
      color: #ffffff;
      font-size: 24px;
      margin: 0;
      font-weight: 700;
      letter-spacing: -0.025em;
    }}
    .header p {{
      color: #94a3b8;
      font-size: 14px;
      margin: 8px 0 0 0;
    }}
    .content {{
      padding: 40px 30px;
      line-height: 1.6;
    }}
    .footer {{
      background-color: #f1f5f9;
      padding: 24px 30px;
      text-align: center;
      font-size: 12px;
      color: #64748b;
      border-top: 1px solid #e2e8f0;
    }}
    .btn {{
      display: inline-block;
      background-color: #d97706;
      color: #ffffff !important;
      text-decoration: none;
      padding: 12px 30px;
      border-radius: 8px;
      font-weight: 600;
      font-size: 15px;
      margin: 24px 0;
      box-shadow: 0 4px 6px -1px rgba(217, 119, 6, 0.2);
      transition: background-color 0.2s;
    }}
    .btn:hover {{
      background-color: #b45309;
    }}
    .card {{
      background-color: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 24px;
      margin: 20px 0;
    }}
    .card-title {{
      font-size: 16px;
      font-weight: 600;
      color: #0f172a;
      margin-top: 0;
      margin-bottom: 12px;
    }}
    .info-row {{
      display: flex;
      margin-bottom: 8px;
      font-size: 14px;
    }}
    .info-label {{
      width: 140px;
      color: #64748b;
      font-weight: 500;
    }}
    .info-value {{
      color: #0f172a;
      font-weight: 600;
    }}
    .otp-code {{
      font-size: 32px;
      font-weight: 700;
      letter-spacing: 6px;
      color: #d97706;
      text-align: center;
      margin: 20px 0;
      padding: 12px;
      background-color: #fef3c7;
      border: 1px dashed #f59e0b;
      border-radius: 8px;
    }}
    .divider {{
      height: 1px;
      background-color: #e2e8f0;
      margin: 24px 0;
    }}
  </style>
</head>
<body>
  <div class="wrapper">
    <div class="container">
      <div class="header">
        <h1>Agence Ménage</h1>
        <p>Votre partenaire propreté et confort</p>
      </div>
      <div class="content">
        {content}
      </div>
      <div class="footer">
        <p>Cet e-mail a été envoyé automatiquement. Merci de ne pas y répondre.</p>
        <p>&copy; {timezone.now().year} AGENCE MENAGE SARL AU — Capital 100 000 DH · RC Casablanca 704771 · IF 71002832 · ICE 003854034000063</p>
        <p style="margin-top:4px;">Siège social : 96, bd d'Anfa, Rés. Le Printemps d'Anfa, 7e ét., n° 71 · Accueil commercial : 36, bd d'Anfa, Rés. Anafee A, n° 78, Casablanca · contact@agencemenage.ma · 05 22 20 02 39</p>
      </div>
    </div>
  </div>
</body>
</html>
"""


def send_account_creation_email(user):
    """
    Sends an email to the user upon account creation containing login credentials (username and email)
    and the application access link.
    """
    frontend_url = getattr(settings, 'FRONTEND_URL', 'https://app.agencemenage.ma')
    safe_url = html.escape(str(frontend_url), quote=True)
    safe_first = html.escape(str(user.first_name or ''))
    safe_last = html.escape(str(user.last_name or ''))
    safe_username = html.escape(str(user.username or ''))
    safe_email = html.escape(str(user.email or ''))

    subject = "Création de votre compte - Agence Ménage"

    content = f"""
      <h2 style="margin-top: 0; color: #0f172a; font-size: 20px;">Bienvenue chez Agence Ménage !</h2>
      <p>Bonjour {safe_first} {safe_last},</p>
      <p>Votre compte a été créé avec succès par un administrateur. Voici vos informations de connexion pour accéder à la plateforme :</p>
      
      <div class="card">
        <h3 class="card-title">Vos identifiants de connexion</h3>
        <div class="info-row">
          <span class="info-label">Nom d'utilisateur :</span>
          <span class="info-value">{safe_username}</span>
        </div>
        <div class="info-row">
          <span class="info-label">Adresse e-mail :</span>
          <span class="info-value">{safe_email}</span>
        </div>
      </div>
      
      <p>Vous pouvez vous connecter en utilisant indifféremment votre nom d'utilisateur ou votre adresse e-mail, associés au mot de passe qui vous a été communiqué.</p>
      
      <div style="text-align: center;">
        <a href="{safe_url}" class="btn">Accéder à l'application</a>
      </div>
      
      <p style="font-size: 13px; color: #64748b; margin-top: 20px;">Si le bouton ci-dessus ne fonctionne pas, copiez et collez le lien suivant dans votre navigateur : <br>
      <a href="{safe_url}" style="color: #d97706;">{safe_url}</a></p>
    """

    html_content = get_base_html_template(subject, content)
    return send_resend_email(user.email, subject, html_content)


def send_password_reset_email(user, reset_code):
    """
    Sends a password reset email containing a 6-digit OTP code.
    """
    subject = "Réinitialisation de votre mot de passe - Agence Ménage"
    safe_name = html.escape(str(user.first_name or user.username or ''))
    safe_code = html.escape(str(reset_code or ''))

    content = f"""
      <h2 style="margin-top: 0; color: #0f172a; font-size: 20px;">Demande de réinitialisation de mot de passe</h2>
      <p>Bonjour {safe_name},</p>
      <p>Nous avons reçu une demande de réinitialisation de mot de passe pour votre compte.</p>
      
      <div class="card">
        <h3 class="card-title">Votre code de réinitialisation</h3>
        <p style="margin: 0; font-size: 14px; color: #475569;">Saisissez le code de validation à 6 chiffres suivant dans l'application pour modifier votre mot de passe :</p>
        <div class="otp-code">{safe_code}</div>
      </div>
      
      <div class="divider"></div>
      
      <p style="font-size: 13px; color: #ef4444; font-weight: 500;">Attention : Ce code de récupération expirera dans 15 minutes.</p>
      <p style="font-size: 13px; color: #64748b;">Si vous n'êtes pas à l'origine de cette demande, vous pouvez ignorer cet e-mail en toute sécurité.</p>
    """

    html_content = get_base_html_template(subject, content)
    return send_resend_email(user.email, subject, html_content)


def send_holiday_suspension_email(commercial, client_name, fete_label, debut, fin, passage):
    """
    Sends an email to a commercial agent notifying them of a holiday suspension for a client in their portfolio.
    Also falls back to Django standard send_mail if Resend is not configured.
    """
    email = getattr(commercial, 'email', None)
    if not email:
        return False

    raw_name = f"{getattr(commercial, 'first_name', '')} {getattr(commercial, 'last_name', '')}".strip() or getattr(commercial, 'username', 'Commercial')
    safe_name = html.escape(str(raw_name))
    safe_client = html.escape(str(client_name or ''))
    safe_fete = html.escape(str(fete_label or ''))
    safe_debut = html.escape(str(debut or ''))
    safe_fin = html.escape(str(fin or ''))
    safe_passage = html.escape(str(passage or ''))
    subject = _sanitize_subject(f"🔔 Alerte Jour Férié ({fete_label}) — Client : {client_name}")

    content = f"""
      <h2 style="margin-top: 0; color: #0f172a; font-size: 20px;">Alerte Suspension Jour Férié</h2>
      <p>Bonjour <strong>{safe_name}</strong>,</p>
      <p>Une période de suspension liée à <strong>{safe_fete}</strong> est planifiée du <strong>{safe_debut}</strong> au <strong>{safe_fin}</strong>.</p>
      
      <div class="card">
        <h3 class="card-title">Intervention concernée dans votre portefeuille</h3>
        <div class="info-row">
          <span class="info-label">Client :</span>
          <span class="info-value">{safe_client}</span>
        </div>
        <div class="info-row">
          <span class="info-label">Date du passage :</span>
          <span class="info-value">{safe_passage}</span>
        </div>
        <div class="info-row">
          <span class="info-label">Période fériée :</span>
          <span class="info-value">{safe_debut} au {safe_fin}</span>
        </div>
      </div>
      
      <p><strong>Action requise :</strong> Merci de contacter votre client pour lui proposer une date de report ou valider l'annulation du passage, puis de mettre à jour le statut dans le backoffice.</p>
    """

    html_content = get_base_html_template(subject, content)

    # I08 : ne jamais contourner send_resend_email (qui porte NOTIFICATIONS_DISABLED,
    # NOTIFICATION_TEST_EMAIL_OVERRIDE et la liste blanche QA fail-closed).
    return send_resend_email(email, subject, html_content)
