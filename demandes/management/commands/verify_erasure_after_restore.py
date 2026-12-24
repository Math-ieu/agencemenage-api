"""
Contrôle CNDP-14 post-restauration de sauvegarde :
Vérifie qu'aucune entité inscrite dans `DataErasureRegistry` n'a réapparu après restauration
et supprime (sauf `--dry-run`) toute résurgence détectée.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from config.storage_backends import get_private_attachment_storage
from demandes.models import ContactLead, DataErasureRegistry, PrivateAttachment


class Command(BaseCommand):
    help = "Vérifie (et ré-efface si besoin) l'absence de réapparition des dossiers inscrits dans DataErasureRegistry."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Détecte les résurgences sans modifier la base.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        reappeared = []

        for entry in DataErasureRegistry.objects.all().iterator():
            if entry.entity_type == "contact_lead":
                qs = ContactLead.objects.filter(pk=entry.entity_id)
                if qs.exists():
                    reappeared.append(f"contact_lead#{entry.entity_id}")
                    if not dry_run:
                        qs.delete()
            elif entry.entity_type == "private_attachment":
                qs = PrivateAttachment.objects.filter(pk=entry.entity_id)
                if qs.exists():
                    reappeared.append(f"private_attachment#{entry.entity_id}")
                    if not dry_run:
                        for att in qs:
                            try:
                                att_storage = get_private_attachment_storage(att.storage_backend)
                                if att.storage_path and att_storage.exists(att.storage_path):
                                    att_storage.delete(att.storage_path)
                            except Exception:
                                pass
                            att.delete()

        if reappeared:
            mode = "DRY-RUN détecté" if dry_run else "Ré-effacé automatiquement"
            self.stdout.write(self.style.WARNING(f"[{mode}] {len(reappeared)} résurgence(s) : {', '.join(reappeared)}"))
        else:
            self.stdout.write(self.style.SUCCESS("0 résurgence détectée après contrôle DataErasureRegistry."))
