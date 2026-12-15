"""
Commande persistante Railway pour traiter la file Outbox CAPI (TR-21).
Exemples :
  python manage.py run_outbox_worker
  python manage.py run_outbox_worker --once
  python manage.py run_outbox_worker --poll-seconds 5 --batch-size 25
"""
from __future__ import annotations

import os
import signal
import socket
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from demandes.outbox import run_worker_cycle


class Command(BaseCommand):
    help = "Exécute le worker persistant Outbox pour les livraisons CAPI (Google, Meta, OpenAI)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Exécute un seul cycle puis s'arrête (utile pour cron ou tests).",
        )
        parser.add_argument(
            "--poll-seconds",
            type=int,
            default=int(getattr(settings, "OUTBOX_WORKER_POLL_SECONDS", 5)),
            help="Délai d'attente entre deux cycles lorsque la file est vide.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=int(getattr(settings, "OUTBOX_WORKER_BATCH_SIZE", 25)),
            help="Nombre maximal de tâches prises en charge par cycle.",
        )
        parser.add_argument(
            "--lease-seconds",
            type=int,
            default=int(getattr(settings, "OUTBOX_WORKER_LEASE_SECONDS", 60)),
            help="Durée de lease (secondes) avant reprise après crash.",
        )
        parser.add_argument(
            "--max-cycles",
            type=int,
            default=0,
            help="Nombre maximal de cycles (0 = infini).",
        )

    def handle(self, *args, **options):
        worker_id = f"{socket.gethostname()}:{os.getpid()}"[:64]
        stop_requested = False

        def _handle_signal(signum, _frame):
            nonlocal stop_requested
            stop_requested = True
            self.stdout.write(f"[outbox-worker:{worker_id}] Signal {signum} reçu, arrêt propre en cours...")

        signal.signal(signal.SIGTERM, _handle_signal)
        signal.signal(signal.SIGINT, _handle_signal)

        run_once = bool(options["once"])
        poll_seconds = max(1, int(options["poll_seconds"]))
        batch_size = max(1, int(options["batch_size"]))
        lease_seconds = max(10, int(options["lease_seconds"]))
        max_cycles = max(0, int(options["max_cycles"]))

        cycles = 0
        self.stdout.write(
            f"[outbox-worker:{worker_id}] Démarré (batch={batch_size}, lease={lease_seconds}s, poll={poll_seconds}s)"
        )

        while not stop_requested:
            processed = run_worker_cycle(
                batch_size=batch_size,
                lease_seconds=lease_seconds,
                worker_id=worker_id,
            )
            cycles += 1

            if run_once or (max_cycles and cycles >= max_cycles):
                self.stdout.write(
                    f"[outbox-worker:{worker_id}] Cycle terminé ({processed} livraisons traitées)."
                )
                break

            if processed == 0:
                time.sleep(poll_seconds)
