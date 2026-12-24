from django.core.management.base import BaseCommand
from django.utils import timezone

from config.storage_backends import get_private_attachment_storage
from demandes.models import PrivateAttachment


class Command(BaseCommand):
    help = "Supprime définitivement les pièces jointes privées expirées (stockage et base de données)."

    def handle(self, *args, **options):
        now = timezone.now()
        expired = PrivateAttachment.objects.filter(expires_at__lt=now)
        count = 0
        for att in expired.iterator():
            try:
                att_storage = get_private_attachment_storage(att.storage_backend)
                if att.storage_path and att_storage.exists(att.storage_path):
                    att_storage.delete(att.storage_path)
            except Exception as exc:
                self.stderr.write(f"Impossible de supprimer le fichier {att.id}: {exc}")
            att.delete()
            count += 1
        self.stdout.write(self.style.SUCCESS(f"{count} pièce(s) jointe(s) expirée(s) supprimée(s)."))
