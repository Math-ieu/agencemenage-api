"""
Commande centrale de conservation et purge CNDP (V6 RC4 — CNDP-07, CNDP-10, CNDP-11, CNDP-14).
Respecte strictement le verrou fail-closed `PREPROD_AUTO_JOBS_DISABLED` (Lot 1 I05) et `--dry-run`.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from airbnb.models import Bien
from config.storage_backends import get_private_attachment_storage
from demandes.models import BusinessEvent, ContactLead, DataErasureRegistry, PrivateAttachment


class Command(BaseCommand):
    help = (
        "Applique les durées de conservation CNDP : CV <= 180 j, photos devis/SAV/qualité <= 90 j "
        "(hors gel litige), dossiers RH clos/expirés <= 2 ans, codes d'accès biens inactifs, journaux <= 90 j."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Mode simulation sans aucune suppression ni écriture.",
        )
        parser.add_argument(
            "--allow-preprod",
            action="store_true",
            help="Autorise explicitement l'exécution hors production (usage recette autorisée uniquement).",
        )

    def handle(self, *args, **options):
        from config.preprod_guards import should_block_auto_job

        dry_run = bool(options.get("dry_run"))
        allow_preprod = bool(options.get("allow_preprod"))
        blocked, reason = should_block_auto_job(
            "purge_cndp_retention",
            dry_run=dry_run,
            allow_preprod=allow_preprod,
        )
        if blocked:
            self.stdout.write(self.style.WARNING(reason))
            return

        now = timezone.now()
        stats = {
            "cv_purged": 0,
            "photos_purged": 0,
            "rh_leads_purged": 0,
            "access_codes_cleared": 0,
            "tech_events_purged": 0,
        }

        # 1. Pièces jointes privées expirées (CV <= 180 j ; devis/SAV/chantier <= 90 j), hors litigation_hold
        cv_cutoff = now - timedelta(days=180)
        photo_cutoff = now - timedelta(days=90)
        expired_atts = PrivateAttachment.objects.filter(litigation_hold=False).filter(
            Q(expires_at__lte=now)
            | Q(form_type="recrutement", created_at__lte=cv_cutoff)
            | (~Q(form_type="recrutement") & Q(created_at__lte=photo_cutoff))
        )
        for att in expired_atts.iterator():
            is_cv = att.form_type == "recrutement"
            try:
                att_storage = get_private_attachment_storage(att.storage_backend)
                if att.storage_path and att_storage.exists(att.storage_path):
                    att_storage.delete(att.storage_path)
            except Exception as exc:
                self.stderr.write(f"Impossible de supprimer le fichier {att.id}: {exc}")
            DataErasureRegistry.objects.update_or_create(
                entity_type="private_attachment",
                entity_id=str(att.id),
                defaults={"reason": "retention_expired"},
            )
            att.delete()
            if is_cv:
                stats["cv_purged"] += 1
            else:
                stats["photos_purged"] += 1

        # 2. Dossiers candidatures RH :
        # - clos sans accord futur (ou retrait après clôture) -> suppression immédiate
        # - avec accord futur -> suppression au plus tard à dépôt + 730 jours (sans redémarrage auto)
        rh_max_cutoff = now - timedelta(days=730)
        expired_rh_leads = ContactLead.objects.filter(segment=ContactLead.CANDIDAT).filter(
            Q(created_at__lte=rh_max_cutoff)
            | Q(retention_delete_after__isnull=False, retention_delete_after__lte=now)
            | (
                (Q(statut=ContactLead.ARCHIVE) | Q(closed_at__isnull=False))
                & (Q(consent_future_missions=False) | Q(consent_withdrawn_at__isnull=False))
            )
        )
        for lead in expired_rh_leads.iterator():
            subject_raw = f"{lead.phone}|{lead.email}".strip().lower()
            subject_hash = hashlib.sha256(subject_raw.encode("utf-8")).hexdigest() if subject_raw else ""
            # Supprimer d'abord les éventuelles PJ liées (hors gel litige)
            for att in lead.private_attachments.filter(litigation_hold=False):
                try:
                    att_storage = get_private_attachment_storage(att.storage_backend)
                    if att.storage_path and att_storage.exists(att.storage_path):
                        att_storage.delete(att.storage_path)
                except Exception:
                    pass
                DataErasureRegistry.objects.update_or_create(
                    entity_type="private_attachment",
                    entity_id=str(att.id),
                    defaults={"subject_hash": subject_hash, "reason": "closure_no_future_consent"},
                )
                att.delete()
            DataErasureRegistry.objects.update_or_create(
                entity_type="contact_lead",
                entity_id=str(lead.pk),
                defaults={"subject_hash": subject_hash, "reason": "retention_expired"},
            )
            lead.delete()
            stats["rh_leads_purged"] += 1

        # 3. Codes d'accès Airbnb retirés dès fin du besoin / bien inactif sans commande active
        inactive_biens = (
            Bien.objects.filter(is_active=False)
            .exclude(Q(acces_detail__isnull=True) | Q(acces_detail=""), Q(photo_acces__isnull=True) | Q(photo_acces=""))
            .exclude(commandes__statut__in=["saisie", "remontee_tdb", "assignee", "en_cours"])
            .distinct()
        )
        for bien in inactive_biens.iterator():
            bien.acces_detail = ""
            bien.photo_acces = ""
            bien.save(update_fields=["acces_detail", "photo_acces"])
            stats["access_codes_cleared"] += 1

        # 4. Journaux techniques BusinessEvent > 90 jours (cadrage A02 / CNDP-11)
        tech_cutoff = now - timedelta(days=90)
        old_events = BusinessEvent.objects.filter(occurred_at__lte=tech_cutoff)
        deleted_events_count, _ = old_events.delete()
        stats["tech_events_purged"] = deleted_events_count

        self.stdout.write(
            self.style.SUCCESS(
                "Purge CNDP terminée : "
                f"CV={stats['cv_purged']}, photos={stats['photos_purged']}, "
                f"dossiers_RH={stats['rh_leads_purged']}, "
                f"codes_acces_retires={stats['access_codes_cleared']}, "
                f"journaux_90j={stats['tech_events_purged']}."
            )
        )
