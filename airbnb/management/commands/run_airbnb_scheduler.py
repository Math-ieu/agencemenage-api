"""
Orchestrateur périodique idempotent des 7 jobs Airbnb (N-03).
Compatible multi-réplica Railway grâce à la déduplication par créneau dans JournalAuditAirbnb.

Exemples :
  python manage.py run_airbnb_scheduler --once --dry-run
  python manage.py run_airbnb_scheduler --once
  python manage.py run_airbnb_scheduler
"""
import logging
import signal
import time
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction
from django.utils import timezone

from airbnb.models import JournalAuditAirbnb
from config.preprod_guards import should_block_auto_job

logger = logging.getLogger(__name__)
CASABLANCA_TZ = ZoneInfo("Africa/Casablanca")


def _due_jobs_for_now(now_casa) -> list:
    """
    Retourne la liste des tuples (command_name, slot_key) dus à l'instant `now_casa`.
    `slot_key` garantit qu'un même créneau n'est jamais exécuté deux fois.
    """
    day_key = now_casa.strftime("%Y-%m-%d")
    hour = now_casa.hour
    minute = now_casa.minute
    due = []

    # 1. Relances exécution toutes les 30 minutes
    half_slot = "00" if minute < 30 else "30"
    due.append(("relances_execution_airbnb", f"{day_key}T{hour:02d}:{half_slot}"))

    # 2. Synchro iCal 3×/jour (00h, 08h, 16h)
    ical_bucket = (hour // 8) * 8
    due.append(("sync_ical_turnovers", f"{day_key}T{ical_bucket:02d}:00"))

    # 3. Factures périodiques les 11 et 26 du mois dès 00h05
    if now_casa.day in (11, 26) and (hour > 0 or minute >= 5):
        due.append(("generer_factures_airbnb", f"{day_key}-cycle"))

    # 4. Suspensions & rappels J-1 dès 07h15
    if (hour, minute) >= (7, 15):
        due.append(("verifier_suspensions_clients", day_key))

    # 5. Seuil conciergerie 3 biens dès 07h30
    if (hour, minute) >= (7, 30):
        due.append(("verifier_seuil_conciergerie", day_key))

    # 6. Remontée TDB J+1 dès 18h00
    if hour >= 18:
        due.append(("remontee_tdb_18h", day_key))

    # 7. Dispatch WhatsApp fiches mission dès 20h00
    if hour >= 20:
        due.append(("dispatch_whatsapp_20h", day_key))

    return due


class Command(BaseCommand):
    help = "Exécute de façon idempotente les 7 tâches planifiées du module Airbnb (TZ Africa/Casablanca)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Exécute un seul passage de vérification puis quitte.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Affiche les tâches éligibles sans exécuter ni enregistrer d'audit.",
        )
        parser.add_argument(
            "--poll-seconds",
            type=int,
            default=60,
            help="Intervalle entre deux vérifications en mode démon (défaut : 60s).",
        )

    def _run_cycle(self, dry_run: bool = False) -> list:
        now_casa = timezone.now().astimezone(CASABLANCA_TZ)
        executed = []
        for cmd_name, slot_key in _due_jobs_for_now(now_casa):
            entite_id = f"{cmd_name}:{slot_key}"
            already_ran = JournalAuditAirbnb.objects.filter(
                entite="AirbnbCronSlot",
                entite_id=entite_id,
                action="cron_executed",
            ).exists()
            if already_ran:
                continue

            if dry_run:
                self.stdout.write(f"[DRY-RUN] Exécuterait {cmd_name} (slot={slot_key})")
                executed.append((cmd_name, slot_key))
                continue

            try:
                with transaction.atomic():
                    if JournalAuditAirbnb.objects.select_for_update().filter(
                        entite="AirbnbCronSlot",
                        entite_id=entite_id,
                        action="cron_executed",
                    ).exists():
                        continue
                    JournalAuditAirbnb.objects.create(
                        entite="AirbnbCronSlot",
                        entite_id=entite_id,
                        action="cron_executed",
                        motif=f"Exécution planifiée {cmd_name} ({slot_key})",
                        valeur_apres={"command": cmd_name, "slot": slot_key},
                    )
                call_command(cmd_name)
                executed.append((cmd_name, slot_key))
                self.stdout.write(self.style.SUCCESS(f"[OK] {cmd_name} ({slot_key})"))
            except IntegrityError:
                continue
            except Exception as exc:
                logger.exception("Erreur exécution cron %s (%s): %s", cmd_name, slot_key, exc)
                self.stderr.write(f"[ERR] {cmd_name} ({slot_key}): {exc}")
        return executed

    def handle(self, *args, **options):
        once = bool(options.get("once"))
        dry_run = bool(options.get("dry_run"))
        poll_seconds = max(10, int(options.get("poll_seconds") or 60))

        blocked, reason = should_block_auto_job("run_airbnb_scheduler", dry_run=dry_run)
        if blocked:
            self.stdout.write(self.style.WARNING(reason))
            return

        stop_requested = False

        def _on_signal(signum, _frame):
            nonlocal stop_requested
            stop_requested = True

        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)

        while not stop_requested:
            self._run_cycle(dry_run=dry_run)
            if once:
                break
            time.sleep(poll_seconds)
