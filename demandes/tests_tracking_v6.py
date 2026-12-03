from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import RolePermission
from demandes.models import ContactLead, Demande


class TrackingMarketingV6Tests(TestCase):
    """Couvre les 5 scénarios obligatoires de tracking.md + consentement Loi 09-08 + export CSV."""

    def setUp(self):
        self.client = APIClient()
        self.tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()

        user_model = get_user_model()
        self.commercial_user = user_model.objects.create_user(
            username="comm_track",
            email="comm_track@agencemenage.ma",
            password="StrongPassword123!",
            role="commercial",
        )
        RolePermission.objects.update_or_create(
            role="commercial",
            defaults={"permissions": ["consulter_demandes", "traiter_demandes_affectees", "creer_demande"]},
        )
        self.runner_user = user_model.objects.create_user(
            username="runner_track",
            email="runner_track@agencemenage.ma",
            password="StrongPassword123!",
            role="runner",
        )

    def _book(self, phone: str, attribution: dict):
        return self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage standard",
                "frequency": "oneshot",
                "date_intervention": self.tomorrow,
                "prix": 240,
                "client_nom": "Client Tracking",
                "client_phone": phone,
                "client_ville": "Casablanca",
                "client_quartier": "Maârif",
                "marketing_attribution": attribution,
                "formulaire_data": {
                    "pricing_engine": "v6_rc3",
                    "people": 1,
                    "hours": 4,
                    "zone_id": "Maârif",
                },
            },
            format="json",
        )

    def test_five_tracking_scenarios_and_csv_export(self):
        # Scénario 1 : Google Ads + gclid/gbraid/wbraid
        r1 = self._book(
            "0661000001",
            {
                "utm_source": "google",
                "utm_medium": "cpc",
                "utm_campaign": "casa_menage_search",
                "utm_content": "annonce_1",
                "gclid": "GCLID_TEST_001",
                "gbraid": "GBRAID_001",
                "wbraid": "WBRAID_001",
                "landing_url": "/?utm_source=google&utm_medium=cpc&gclid=GCLID_TEST_001",
                "consent_granted": True,
            },
        )
        self.assertEqual(r1.status_code, 201, r1.json())
        # Aucun identifiant technique exposé sur la réponse publique
        self.assertNotIn("gclid", r1.json())
        d1 = Demande.objects.get(pk=r1.json()["id"])
        self.assertEqual(d1.marketing_attribution["source_label"], "Google Ads")
        self.assertEqual(d1.marketing_attribution["campaign"], "casa_menage_search")
        self.assertEqual(d1.marketing_attribution["technical_ids"]["gclid"], "GCLID_TEST_001")
        self.assertEqual(d1.marketing_attribution["technical_ids"]["gbraid"], "GBRAID_001")
        self.assertEqual(d1.marketing_attribution["technical_ids"]["wbraid"], "WBRAID_001")

        # Scénario 2 : Meta Ads + fbclid
        r2 = self._book(
            "0661000002",
            {
                "utm_source": "instagram",
                "utm_medium": "paid_social",
                "utm_campaign": "meta_retargeting_casa",
                "fbclid": "FBCLID_TEST_002",
                "landing_url": "/services/particulier/menage-standard?fbclid=FBCLID_TEST_002",
                "consent_granted": True,
            },
        )
        self.assertEqual(r2.status_code, 201)
        d2 = Demande.objects.get(pk=r2.json()["id"])
        self.assertEqual(d2.marketing_attribution["source_label"], "Meta Ads")
        self.assertEqual(d2.marketing_attribution["technical_ids"]["fbclid"], "FBCLID_TEST_002")

        # Scénario 3 : Recherche Google naturelle (organic)
        r3 = self._book(
            "0661000003",
            {
                "landing_url": "/services/particulier/grand-menage",
                "referrer": "https://www.google.com/search?q=femme+de+menage+casablanca",
                "consent_granted": True,
            },
        )
        self.assertEqual(r3.status_code, 201)
        d3 = Demande.objects.get(pk=r3.json()["id"])
        self.assertEqual(d3.marketing_attribution["source_label"], "Google naturel")

        # Scénario 4 : Visite directe sans paramètre ni referrer
        r4 = self._book(
            "0661000004",
            {
                "landing_url": "/",
                "referrer": "",
                "consent_granted": True,
            },
        )
        self.assertEqual(r4.status_code, 201)
        d4 = Demande.objects.get(pk=r4.json()["id"])
        self.assertEqual(d4.marketing_attribution["source_label"], "Direct")

        # Scénario 5 : Visite pub multi-pages avec 1re source (Google Ads) et dernière source (Meta Ads)
        r5 = self._book(
            "0661000005",
            {
                "first_touch": {
                    "utm_source": "google",
                    "utm_medium": "cpc",
                    "utm_campaign": "first_google_camp",
                    "gclid": "GCLID_FIRST",
                    "landing_url": "/?gclid=GCLID_FIRST",
                },
                "last_touch": {
                    "utm_source": "facebook",
                    "utm_medium": "paid_social",
                    "utm_campaign": "last_meta_camp",
                    "fbclid": "FBCLID_LAST",
                    "landing_url": "/services/particulier/menage-standard?fbclid=FBCLID_LAST",
                },
                "consent_granted": True,
            },
        )
        self.assertEqual(r5.status_code, 201)
        d5 = Demande.objects.get(pk=r5.json()["id"])
        self.assertEqual(d5.marketing_attribution["first_source_label"], "Google Ads")
        self.assertEqual(d5.marketing_attribution["last_source_label"], "Meta Ads")
        self.assertEqual(d5.marketing_attribution["source_label"], "Meta Ads")
        self.assertEqual(d5.marketing_attribution["campaign"], "last_meta_camp")

        # Export CSV back-office : anonyme 401, runner 403, commercial 200 avec toutes les colonnes
        self.assertEqual(self.client.get("/api/demandes/export-csv/").status_code, 401)
        self.client.force_authenticate(user=self.runner_user)
        self.assertEqual(self.client.get("/api/demandes/export-csv/").status_code, 403)

        self.client.force_authenticate(user=self.commercial_user)
        csv_resp = self.client.get("/api/demandes/export-csv/")
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.content.decode("utf-8-sig")
        self.assertIn("Source marketing", csv_text)
        self.assertIn("Google Ads", csv_text)
        self.assertIn("Meta Ads", csv_text)
        self.assertIn("Google naturel", csv_text)
        self.assertIn("Direct", csv_text)
        self.assertIn("casa_menage_search", csv_text)
        self.assertIn("GCLID_TEST_001", csv_text)
        self.assertIn("FBCLID_TEST_002", csv_text)

    def test_consent_refusal_purges_click_ids_and_never_invents_source(self):
        r_refused = self._book(
            "0661000009",
            {
                "utm_source": "google",
                "utm_medium": "cpc",
                "gclid": "SHOULD_BE_PURGED",
                "fbclid": "SHOULD_BE_PURGED_2",
                "consent_granted": False,
            },
        )
        self.assertEqual(r_refused.status_code, 201)
        d = Demande.objects.get(pk=r_refused.json()["id"])
        self.assertEqual(d.marketing_attribution["source_label"], "Inconnue")
        self.assertEqual(d.marketing_attribution["technical_ids"]["gclid"], "")
        self.assertEqual(d.marketing_attribution["technical_ids"]["fbclid"], "")
        self.assertFalse(d.marketing_attribution["consent_granted"])

        # Même règle sur ContactLead
        rl = self.client.post(
            "/api/public/leads/",
            {
                "segment": "entreprise",
                "channel": "b2b_quote_modal",
                "entity_name": "Société Consent Refusé",
                "phone": "0661000010",
                "city": "Rabat",
                "gclid": "PURGE_LEAD_GCLID",
                "fbclid": "PURGE_LEAD_FBCLID",
                "marketing_attribution": {"consent_granted": False},
            },
            format="json",
        )
        self.assertEqual(rl.status_code, 201)
        lead = ContactLead.objects.get(pk=rl.json()["id"])
        self.assertEqual(lead.gclid, "")
        self.assertEqual(lead.fbclid, "")
        self.assertEqual(lead.marketing_attribution["source_label"], "Inconnue")
