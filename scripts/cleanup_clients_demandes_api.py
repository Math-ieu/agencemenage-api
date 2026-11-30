#!/usr/bin/env python3
"""
Script de nettoyage via l'API Agence Ménage (Classique + Airbnb).

Supprime UNIQUEMENT (dans l'ordre des dépendances) :
  1. Les commandes Airbnb (/api/airbnb/commandes/) — libère la contrainte PROTECT sur les biens
  2. Les biens Airbnb (/api/airbnb/biens/) — rattachés aux clients Airbnb
  3. Les demandes classiques (/api/demandes/) — séances filles puis demandes mères
  4. Les clients (/api/clients/) — classiques et Airbnb

Toutes les autres données (femmes de ménage/profils, utilisateurs, configuration
et grilles tarifaires Airbnb, blog, marketing, paramètres, jours fériés, etc.)
restent intactes.

Exemples d'utilisation :
  # Aperçu sans rien supprimer (dry-run)
  python3 scripts/cleanup_clients_demandes_api.py \
      --base-url https://agencemenage-api.up.railway.app \
      --email admin@example.com \
      --dry-run

  # Exécution réelle (avec confirmation interactive)
  python3 scripts/cleanup_clients_demandes_api.py \
      --base-url https://agencemenage-api.up.railway.app \
      --email admin@example.com

  # Exécution non interactive via variables d'environnement
  API_BASE_URL=http://localhost:8000 API_EMAIL=admin@example.com API_PASSWORD='...' \
      python3 scripts/cleanup_clients_demandes_api.py --yes
"""

import argparse
import getpass
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


class ApiClient:
    def __init__(self, base_url: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookie_jar)
        )
        self.access_token: Optional[str] = None

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if extra:
            headers.update(extra)
        return headers

    def request(
        self,
        method: str,
        path_or_url: str,
        payload: Optional[Dict[str, Any]] = None,
        retry_refresh: bool = True,
    ) -> Tuple[int, Any]:
        url = (
            path_or_url
            if path_or_url.startswith(("http://", "https://"))
            else f"{self.base_url}{path_or_url}"
        )
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers=self._headers(),
            method=method.upper(),
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw) if raw else None
                return resp.status, parsed
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and retry_refresh and "/api/auth/" not in url:
                if self.refresh_token():
                    return self.request(method, path_or_url, payload=payload, retry_refresh=False)
            raw = exc.read().decode("utf-8", errors="replace").strip()
            try:
                parsed = json.loads(raw) if raw else raw
            except json.JSONDecodeError:
                parsed = raw
            return exc.code, parsed

    def login(self, email: str, password: str) -> Dict[str, Any]:
        status, data = self.request(
            "POST",
            "/api/auth/login/",
            payload={"email": email, "password": password},
            retry_refresh=False,
        )
        if status != 200:
            raise RuntimeError(f"Échec de connexion (HTTP {status}) : {data}")
        if isinstance(data, dict) and data.get("access"):
            self.access_token = data["access"]
        return data if isinstance(data, dict) else {}

    def refresh_token(self) -> bool:
        status, data = self.request(
            "POST",
            "/api/auth/refresh/",
            payload={},
            retry_refresh=False,
        )
        if status == 200:
            if isinstance(data, dict) and data.get("access"):
                self.access_token = data["access"]
            return True
        return False

    def list_all(self, endpoint: str) -> List[Dict[str, Any]]:
        """Récupère tous les objets d'un endpoint DRF (avec no_page puis fallback pagination)."""
        sep = "&" if "?" in endpoint else "?"
        status, data = self.request("GET", f"{endpoint}{sep}no_page=true")
        if status != 200:
            raise RuntimeError(f"Erreur lecture {endpoint} (HTTP {status}) : {data}")

        if isinstance(data, list):
            return data

        if isinstance(data, dict) and isinstance(data.get("results"), list):
            items: List[Dict[str, Any]] = list(data["results"])
            next_url = data.get("next")
            while next_url:
                st, page_data = self.request("GET", next_url)
                if st != 200 or not isinstance(page_data, dict):
                    raise RuntimeError(f"Erreur pagination {next_url} (HTTP {st}) : {page_data}")
                items.extend(page_data.get("results") or [])
                next_url = page_data.get("next")
            return items

        raise RuntimeError(f"Format de réponse inattendu pour {endpoint} : {type(data)}")


def sort_demandes_children_first(demandes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Supprime d'abord les séances filles (abonnements) avant les demandes mères."""
    children = [d for d in demandes if d.get("parent_demande")]
    parents = [d for d in demandes if not d.get("parent_demande")]
    return children + parents


def delete_items(
    client: ApiClient,
    endpoint: str,
    items: List[Dict[str, Any]],
    label: str,
    dry_run: bool,
) -> Tuple[int, int, int]:
    deleted = 0
    already_gone = 0
    errors = 0

    for item in items:
        item_id = item.get("id")
        if item_id is None:
            continue
        if dry_run:
            print(f"  [DRY-RUN] DELETE {endpoint}{item_id}/")
            deleted += 1
            continue

        status, body = client.request("DELETE", f"{endpoint}{item_id}/")
        if status in (200, 202, 204):
            deleted += 1
        elif status == 404:
            # Peut arriver si un objet a déjà été supprimé en cascade
            already_gone += 1
        else:
            errors += 1
            print(f"  [ERREUR] {label} #{item_id} -> HTTP {status} : {body}", file=sys.stderr)

    return deleted, already_gone, errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Nettoie uniquement les clients, demandes, commandes Airbnb et biens Airbnb via l'API."
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("API_BASE_URL", "http://localhost:8000"),
        help="URL de base de l'API (défaut: http://localhost:8000 ou $API_BASE_URL)",
    )
    parser.add_argument(
        "--email",
        default=os.environ.get("API_EMAIL"),
        help="Email du compte administrateur (ou $API_EMAIL)",
    )
    parser.add_argument(
        "--password",
        default=os.environ.get("API_PASSWORD"),
        help="Mot de passe du compte administrateur (ou $API_PASSWORD ; sinon demandé)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Affiche ce qui serait supprimé sans effectuer aucune suppression",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Ne pas demander de confirmation interactive",
    )
    parser.add_argument(
        "--skip-airbnb",
        action="store_true",
        help="Ne pas toucher aux commandes et biens Airbnb",
    )
    parser.add_argument(
        "--only-airbnb",
        action="store_true",
        help="Nettoyer uniquement les commandes et biens Airbnb (sans toucher aux demandes/clients classiques)",
    )
    parser.add_argument(
        "--only-demandes",
        action="store_true",
        help="Nettoyer uniquement les demandes classiques et commandes Airbnb",
    )
    parser.add_argument(
        "--only-clients",
        action="store_true",
        help="Nettoyer uniquement les clients (et leurs biens Airbnb si présents)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    exclusive_flags = sum(
        bool(flag)
        for flag in (args.only_demandes, args.only_clients, args.only_airbnb)
    )
    if exclusive_flags > 1:
        print(
            "Erreur : --only-demandes, --only-clients et --only-airbnb sont mutuellement exclusifs.",
            file=sys.stderr,
        )
        return 1
    if args.skip_airbnb and args.only_airbnb:
        print("Erreur : --skip-airbnb et --only-airbnb sont incompatibles.", file=sys.stderr)
        return 1

    if args.only_airbnb:
        clean_airbnb_commandes = True
        clean_airbnb_biens = True
        clean_demandes = False
        clean_clients = False
    elif args.only_demandes:
        clean_airbnb_commandes = not args.skip_airbnb
        clean_airbnb_biens = False
        clean_demandes = True
        clean_clients = False
    elif args.only_clients:
        clean_airbnb_commandes = False
        clean_airbnb_biens = not args.skip_airbnb
        clean_demandes = False
        clean_clients = True
    else:
        clean_airbnb_commandes = not args.skip_airbnb
        clean_airbnb_biens = not args.skip_airbnb
        clean_demandes = True
        clean_clients = True

    email = args.email or input("Email admin : ").strip()
    password = args.password or getpass.getpass("Mot de passe : ")
    if not email or not password:
        print("Erreur : email et mot de passe requis.", file=sys.stderr)
        return 1

    api = ApiClient(args.base_url)
    print(f"Connexion à {api.base_url} en tant que {email}...")
    api.login(email, password)
    print("Authentification réussie.")

    airbnb_commandes: List[Dict[str, Any]] = []
    airbnb_biens: List[Dict[str, Any]] = []
    demandes: List[Dict[str, Any]] = []
    clients: List[Dict[str, Any]] = []

    if clean_airbnb_commandes:
        airbnb_commandes = api.list_all("/api/airbnb/commandes/")
    if clean_airbnb_biens:
        airbnb_biens = api.list_all("/api/airbnb/biens/")
    if clean_demandes:
        demandes = sort_demandes_children_first(api.list_all("/api/demandes/"))
    if clean_clients:
        clients = api.list_all("/api/clients/")

    print("\nRésumé des éléments trouvés :")
    if clean_airbnb_commandes:
        print(f"  - Commandes Airbnb : {len(airbnb_commandes)}")
    if clean_airbnb_biens:
        print(f"  - Biens Airbnb     : {len(airbnb_biens)}")
    if clean_demandes:
        print(f"  - Demandes         : {len(demandes)}")
    if clean_clients:
        print(f"  - Clients          : {len(clients)}")
    print(
        "  (Les profils/femmes de ménage, utilisateurs, config/grilles Airbnb, blog, "
        "marketing et paramètres ne seront PAS touchés.)"
    )

    if not any((airbnb_commandes, airbnb_biens, demandes, clients)):
        print("\nRien à nettoyer.")
        return 0

    if not args.dry_run and not args.yes:
        confirm = input(
            f"\nConfirmer la suppression de {len(airbnb_commandes)} commande(s) Airbnb, "
            f"{len(airbnb_biens)} bien(s) Airbnb, {len(demandes)} demande(s) et "
            f"{len(clients)} client(s) sur {api.base_url} ? (tapez 'OUI') : "
        ).strip()
        if confirm != "OUI":
            print("Opération annulée.")
            return 0

    total_errors = 0

    if clean_airbnb_commandes and airbnb_commandes:
        print(f"\n1. Suppression des commandes Airbnb ({len(airbnb_commandes)})...")
        ok, gone, err = delete_items(
            api, "/api/airbnb/commandes/", airbnb_commandes, "Commande Airbnb", args.dry_run
        )
        total_errors += err
        print(f"   Commandes Airbnb -> supprimées: {ok}, déjà absentes: {gone}, erreurs: {err}")

    if clean_airbnb_biens and airbnb_biens:
        print(f"\n2. Suppression des biens Airbnb ({len(airbnb_biens)})...")
        ok, gone, err = delete_items(
            api, "/api/airbnb/biens/", airbnb_biens, "Bien Airbnb", args.dry_run
        )
        total_errors += err
        print(f"   Biens Airbnb -> supprimés: {ok}, déjà absents: {gone}, erreurs: {err}")

    if clean_demandes and demandes:
        print(f"\n3. Suppression des demandes ({len(demandes)})...")
        ok, gone, err = delete_items(
            api, "/api/demandes/", demandes, "Demande", args.dry_run
        )
        total_errors += err
        print(f"   Demandes -> supprimées: {ok}, déjà absentes (cascade): {gone}, erreurs: {err}")

    if clean_clients and clients:
        print(f"\n4. Suppression / archivage des clients ({len(clients)})...")
        ok, gone, err = delete_items(
            api, "/api/clients/", clients, "Client", args.dry_run
        )
        total_errors += err
        print(f"   Clients -> supprimés/archivés: {ok}, déjà absents: {gone}, erreurs: {err}")

    if args.dry_run:
        print("\nMode --dry-run terminé : aucune donnée n'a été modifiée.")
    elif total_errors == 0:
        print("\nNettoyage terminé avec succès.")
    else:
        print(f"\nNettoyage terminé avec {total_errors} erreur(s).", file=sys.stderr)

    return 1 if total_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
