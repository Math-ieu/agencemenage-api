"""
Commande de diagnostic sécurisé Phase 5 Tracking (zéro secret affiché, zéro fausse conversion).
Usage :
  python manage.py check_tracking_phase5
  python manage.py check_tracking_phase5 --test-google-auth
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from demandes.capi_connectors import get_google_data_manager_access_token, verify_capi_credentials

EXPECTED_COMMERCIAL_SERVICES = (
    "menage_standard",
    "abonnement",
    "grand_menage",
    "fin_chantier_b2c",
    "airbnb_hote",
    "airbnb_conciergerie",
    "post_sinistre_b2c",
    "menage_bureaux",
    "gestion_rh",
    "gestion_360",
    "fin_chantier_b2b",
    "post_sinistre_b2b",
    "contact_commercial",
)

FORBIDDEN_SERVER_CTIDS = {"7944719912", "7944719915"}  # WhatsApp / Téléphone secondaires navigateur


class Command(BaseCommand):
    help = "Vérifie la configuration Phase 5 Tracking (Google Data Manager, Meta CAPI, OpenAI CAPI) sans exposer de secrets."

    def add_arguments(self, parser):
        parser.add_argument(
            "--test-google-auth",
            action="store_true",
            help="Tente l'acquisition d'un jeton OAuth2 Google Data Manager via le compte de service (aucune conversion envoyée).",
        )
        parser.add_argument(
            "--test-all-auth",
            action="store_true",
            help="Vérifie l'authentification des 3 connecteurs (Google OAuth2, Meta GET pixel, OpenAI validate_only=True) sans aucune conversion réelle.",
        )

    def handle(self, *args, **options):
        env_name = getattr(settings, "TRACKING_ENVIRONMENT", "unknown")
        validate_only = bool(getattr(settings, "TRACKING_CAPI_VALIDATE_ONLY", True))

        self.stdout.write(f"=== Diagnostic Tracking Phase 5 (env={env_name}, validate_only={validate_only}) ===")
        self.stdout.write(
            f"Flags CAPI : google={getattr(settings, 'TRACKING_CAPI_GOOGLE_ENABLED', False)} | "
            f"meta={getattr(settings, 'TRACKING_CAPI_META_ENABLED', False)} | "
            f"openai={getattr(settings, 'TRACKING_CAPI_OPENAI_ENABLED', False)} | "
            f"p2={getattr(settings, 'TRACKING_CAPI_P2_ENABLED', False)}"
        )

        # 1. Google Ads mapping
        customer_id = str(getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", "") or "").strip()
        action_map = getattr(settings, "GOOGLE_ADS_CONVERSION_ACTION_IDS", None) or {}
        missing_services = [s for s in EXPECTED_COMMERCIAL_SERVICES if not str(action_map.get(s) or "").strip().isdigit()]
        distinct_ids = {str(action_map.get(s) or "").strip() for s in EXPECTED_COMMERCIAL_SERVICES if str(action_map.get(s) or "").strip().isdigit()}
        bad_secondary = [k for k, v in action_map.items() if str(v).strip() in FORBIDDEN_SERVER_CTIDS]
        self.stdout.write(f"Google Ads Customer ID : {'OK (' + customer_id + ')' if customer_id else 'ABSENT'}")
        self.stdout.write(
            f"Google Ads ctId mappés : {len(EXPECTED_COMMERCIAL_SERVICES) - len(missing_services)}/{len(EXPECTED_COMMERCIAL_SERVICES)} "
            f"services commerciaux ({len(distinct_ids)} ctId distincts)"
        )
        if missing_services:
            self.stdout.write(self.style.WARNING(f"  Services manquants : {', '.join(missing_services)}"))
        if bad_secondary:
            self.stdout.write(self.style.ERROR(f"  ERREUR : actions secondaires WhatsApp/Téléphone présentes côté serveur : {bad_secondary}"))

        sa_json_set = bool(str(getattr(settings, "GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON", "") or "").strip())
        sa_file_set = bool(str(getattr(settings, "GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_FILE", "") or "").strip())
        static_tok_set = bool(str(getattr(settings, "GOOGLE_DATA_MANAGER_ACCESS_TOKEN", "") or "").strip())
        self.stdout.write(
            f"Google Data Manager Auth : service_account_json={'SET' if sa_json_set else 'EMPTY'} | "
            f"service_account_file={'SET' if sa_file_set else 'EMPTY'} | "
            f"static_token={'SET' if static_tok_set else 'EMPTY'}"
        )

        if options.get("test_google_auth"):
            token, err, mode = get_google_data_manager_access_token(force_refresh=True)
            if err or not token:
                self.stdout.write(self.style.ERROR(f"  Test OAuth2 Google ÉCHOUÉ (mode={mode}, err={err})"))
            else:
                self.stdout.write(self.style.SUCCESS(f"  Test OAuth2 Google OK (mode={mode}, token_len={len(token)})"))

        # 2. Meta CAPI
        meta_pixel = str(getattr(settings, "META_CAPI_PIXEL_ID", "") or "").strip()
        meta_token_set = bool(str(getattr(settings, "META_CAPI_ACCESS_TOKEN", "") or "").strip())
        meta_test_code = str(getattr(settings, "META_CAPI_TEST_EVENT_CODE", "") or "").strip()
        self.stdout.write(
            f"Meta CAPI : pixel={meta_pixel or 'ABSENT'} | token={'SET' if meta_token_set else 'EMPTY'} | "
            f"test_event_code={meta_test_code or '(vide)'}"
        )
        if env_name == "production" and meta_test_code:
            self.stdout.write(self.style.WARNING("  ATTENTION : META_CAPI_TEST_EVENT_CODE est défini en production (ignoré par le connecteur, à vider)."))

        # 3. OpenAI CAPI
        openai_pixel = str(getattr(settings, "OPENAI_CAPI_PIXEL_ID", "") or "").strip()
        openai_secret_set = bool(str(getattr(settings, "OPENAI_CAPI_SECRET_KEY", "") or "").strip())
        self.stdout.write(
            f"OpenAI CAPI : pixel={openai_pixel or 'ABSENT'} | secret_key={'SET' if openai_secret_set else 'EMPTY'} | "
            f"allow_obref={getattr(settings, 'OPENAI_ALLOW_OBREF', True)}"
        )

        if options.get("test_all_auth"):
            res = verify_capi_credentials()
            for provider in ("google", "meta", "openai"):
                info = res[provider]
                status_txt = "OK" if info.get("ok") else "ECHEC"
                line = f"  [{provider.upper()}] {status_txt} | enabled={info.get('enabled')} | http={info.get('http_status', '-')} | {info.get('detail')}"
                self.stdout.write(self.style.SUCCESS(line) if info.get("ok") else self.style.ERROR(line))
