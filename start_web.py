"""
Lanceur Railway combinant le serveur web Gunicorn et le worker Outbox CAPI.

Démarre Gunicorn en premier (ouverture immédiate de $PORT), puis lance
`python manage.py run_outbox_worker` en parallèle dans le même conteneur
(désactivable via `OUTBOX_EMBEDDED_WORKER=false`).
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time


def _is_truthy(val: str | None, *, default: bool = True) -> bool:
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() not in {"0", "false", "no", "off"}


def _terminate_proc(proc: subprocess.Popen | None, name: str, timeout: float = 10.0) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"[start_web] {name} n'a pas répondu à SIGTERM, kill forcé.", file=sys.stderr, flush=True)
        proc.kill()
        proc.wait()
    except Exception:
        pass


def main() -> int:
    port = os.environ.get("PORT", "8000").strip() or "8000"
    run_worker = _is_truthy(os.environ.get("OUTBOX_EMBEDDED_WORKER"), default=True)

    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    gunicorn_cmd = [
        sys.executable,
        "-m",
        "gunicorn",
        "config.wsgi",
        "--bind",
        f"0.0.0.0:{port}",
        "--log-file",
        "-",
    ]
    worker_cmd = [sys.executable, "manage.py", "run_outbox_worker"]

    stop_requested = False

    def _on_signal(signum, _frame):
        nonlocal stop_requested
        stop_requested = True
        print(f"[start_web] Signal {signum} reçu, arrêt en cours...", flush=True)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    print(f"[start_web] Démarrage Gunicorn sur 0.0.0.0:{port}...", flush=True)
    web_proc = subprocess.Popen(gunicorn_cmd, env=env)
    worker_proc: subprocess.Popen | None = None
    worker_start_at = time.monotonic() + 2.0

    try:
        while not stop_requested:
            web_rc = web_proc.poll()
            if web_rc is not None:
                print(f"[start_web] Gunicorn arrêté (code={web_rc}), arrêt du worker...", file=sys.stderr, flush=True)
                _terminate_proc(worker_proc, "outbox-worker")
                return web_rc

            if run_worker and time.monotonic() >= worker_start_at:
                if worker_proc is None:
                    print("[start_web] Démarrage du worker Outbox intégré...", flush=True)
                    worker_proc = subprocess.Popen(worker_cmd, env=env)
                else:
                    w_rc = worker_proc.poll()
                    if w_rc is not None:
                        print(
                            f"[start_web] Worker Outbox arrêté (code={w_rc}), redémarrage dans 5 s...",
                            file=sys.stderr,
                            flush=True,
                        )
                        worker_proc = None
                        worker_start_at = time.monotonic() + 5.0

            time.sleep(0.5)
    finally:
        _terminate_proc(worker_proc, "outbox-worker")
        _terminate_proc(web_proc, "gunicorn")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
