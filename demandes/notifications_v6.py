"""
Orchestrateur centralisé des notifications externes V6 RC3 (Email Resend + WhatsApp 360Dialog).
Exécuté post-commit de manière non-bloquante : une erreur réseau sur un fournisseur
n'annule ni n'altère jamais l'enregistrement en base.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from demandes.email_notifications import (
    build_contact_lead_agency_email_job,
    build_demande_agency_email_job,
    execute_resend_email_job,
)
from demandes.utils.whatsapp_notifications import (
    build_demande_whatsapp_jobs,
    execute_whatsapp_job,
)

logger = logging.getLogger(__name__)


def _run_jobs_safely(tasks: list[tuple[str, callable]]) -> dict:
    """
    Exécute une liste de tâches HTTP indépendantes sans jamais accéder à l'ORM
    dans les threads workers et sans lever d'exception vers l'appelant.
    """
    summary = {"total": len(tasks), "succeeded": 0, "failed": 0}
    if not tasks:
        return summary

    if len(tasks) == 1:
        label, fn = tasks[0]
        try:
            ok = bool(fn())
            summary["succeeded" if ok else "failed"] += 1
        except Exception:
            logger.exception("Notification %s failed unexpectedly", label)
            summary["failed"] += 1
        return summary

    with ThreadPoolExecutor(max_workers=min(5, len(tasks))) as executor:
        future_map = [(label, executor.submit(fn)) for label, fn in tasks]
        for label, fut in future_map:
            try:
                ok = bool(fut.result())
                summary["succeeded" if ok else "failed"] += 1
            except Exception:
                logger.exception("Notification %s failed unexpectedly", label)
                summary["failed"] += 1

    return summary


def dispatch_public_demande_notifications(demande_id: int) -> dict:
    """Envoie l'e-mail Resend complet à l'agence et les WhatsApp client + agence pour une Demande."""
    tasks: list[tuple[str, callable]] = []

    try:
        email_job = build_demande_agency_email_job(demande_id)
        if email_job:
            tasks.append((
                f"resend_demande_{demande_id}",
                lambda j=email_job: execute_resend_email_job(j),
            ))
    except Exception:
        logger.exception("Erreur préparation e-mail Resend pour Demande #%s", demande_id)

    try:
        wa_jobs = build_demande_whatsapp_jobs(demande_id)
        for idx, wa_job in enumerate(wa_jobs):
            tasks.append((
                f"wa_{wa_job['role']}_{demande_id}_{idx}",
                lambda j=wa_job: execute_whatsapp_job(j),
            ))
    except Exception:
        logger.exception("Erreur préparation WhatsApp pour Demande #%s", demande_id)

    return _run_jobs_safely(tasks)


def dispatch_public_contact_lead_notifications(lead_id: int) -> dict:
    """Envoie l'e-mail Resend complet à l'agence pour un ContactLead (Contact, SAV, Airbnb, Entreprise, Recrutement)."""
    tasks: list[tuple[str, callable]] = []

    try:
        email_job = build_contact_lead_agency_email_job(lead_id)
        if email_job:
            tasks.append((
                f"resend_lead_{lead_id}",
                lambda j=email_job: execute_resend_email_job(j),
            ))
    except Exception:
        logger.exception("Erreur préparation e-mail Resend pour ContactLead #%s", lead_id)

    return _run_jobs_safely(tasks)
