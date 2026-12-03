from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from clients.models import Client
from demandes.models import Demande
from demandes.pricing_engine import (
    PricingValidationError,
    apply_promo_to_v6_quote,
    calculate_v6_pricing,
    today_casablanca,
)
from marketing.models import PromoCode
from site_settings.models import SiteConfig
from site_settings.serializers import SiteConfigSerializer
from site_settings.zones import default_zones_referentiel, lookup_zone


class V6RC3ZonesAndPricingTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.today = today_casablanca()

    # ------------------------------------------------------------------
    # 1.1 Référentiel des 194 zones
    # ------------------------------------------------------------------
    def test_public_zones_endpoint_exposes_194_validated_zones(self):
        resp = self.client.get("/api/public/zones/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total"], 194)
        self.assertEqual(set(data["cities"]), {"Casablanca", "Rabat", "Marrakech"})
        self.assertEqual(len(data["zones"]["Casablanca"]), 79)
        self.assertEqual(len(data["zones"]["Rabat"]), 64)
        self.assertEqual(len(data["zones"]["Marrakech"]), 51)

        resp_casa = self.client.get("/api/public/zones/?city=casablanca")
        self.assertEqual(resp_casa.status_code, 200)
        self.assertEqual(resp_casa.json()["city"], "Casablanca")
        self.assertEqual(resp_casa.json()["count"], 79)

    def test_zone_lookup_accent_insensitive_and_never_implicit_zero(self):
        z_maarif = lookup_zone("Casablanca", "maarif")
        self.assertEqual(z_maarif["id"], "Maârif")
        self.assertEqual(z_maarif["fee"], 0)
        self.assertFalse(z_maarif["requires_review"])

        z_bouskoura = lookup_zone("Casablanca", "Bouskoura")
        self.assertEqual(z_bouskoura["fee"], 50)
        self.assertFalse(z_bouskoura["requires_review"])

        for city, raw_zone in [
            ("Marrakech", "Tamansourt"),
            ("Rabat", "Skhirat"),
            ("Casablanca", "other"),
            ("Casablanca", "Quartier Inconnu XYZ"),
        ]:
            z = lookup_zone(city, raw_zone)
            self.assertIsNone(z["fee"])
            self.assertTrue(z["requires_review"])

    def test_site_config_zones_referentiel_validation_rejects_bad_fee(self):
        cfg = SiteConfig.objects.create()
        serializer = SiteConfigSerializer(
            cfg,
            data={"zones_referentiel": {"Casablanca": [{"id": "Test", "label": "Test", "fee": 25}]}},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("zones_referentiel", serializer.errors)

    # ------------------------------------------------------------------
    # 1.2 & 1.3 Grilles complètes (40 Standard, 35 Grand, Bureaux HT, 194 zones)
    # ------------------------------------------------------------------
    def test_standard_40_combinations_and_grand_35_combinations(self):
        ref_today = date(2026, 11, 28)
        d = date(2026, 12, 2)

        # 40 combinaisons Standard (1-8 pers x 4-8 h)
        count_std = 0
        for people in range(1, 9):
            for hours in range(4, 9):
                q = calculate_v6_pricing(
                    service="Ménage standard",
                    mode="once",
                    city="Casablanca",
                    zone_id="Maârif",
                    people=people,
                    hours=hours,
                    start_date=d,
                    today=ref_today,
                )
                self.assertEqual(q["total"], people * hours * 60)
                self.assertTrue(q["has_complete_price"])
                count_std += 1
        self.assertEqual(count_std, 40)

        # 35 combinaisons Grand (2-8 pers x 4-8 h)
        count_grand = 0
        for people in range(2, 9):
            for hours in range(4, 9):
                q = calculate_v6_pricing(
                    service="Grand ménage",
                    mode="once",
                    city="Casablanca",
                    zone_id="Bouskoura",
                    people=people,
                    hours=hours,
                    start_date=d,
                    today=ref_today,
                )
                self.assertEqual(q["total"], people * hours * 70 + people * 50)
                self.assertEqual(q["transport_total"], people * 50)
                count_grand += 1
        self.assertEqual(count_grand, 35)

        # Grand avec 1 seule personne refusé
        with self.assertRaises(PricingValidationError):
            calculate_v6_pricing(
                service="Grand ménage",
                mode="once",
                city="Casablanca",
                zone_id="Maârif",
                people=1,
                hours=4,
                start_date=d,
                today=ref_today,
            )

    def test_all_194_zones_never_implicit_zero(self):
        ref = default_zones_referentiel()
        ref_today = date(2026, 11, 28)
        d = date(2026, 12, 2)
        tested = 0
        for city, rows in ref.items():
            for row in rows:
                q = calculate_v6_pricing(
                    service="Ménage standard",
                    mode="once",
                    city=city,
                    zone_id=row["id"],
                    people=1,
                    hours=4,
                    start_date=d,
                    today=ref_today,
                    referentiel=ref,
                )
                if row["fee"] is None:
                    self.assertFalse(q["has_complete_price"])
                    self.assertTrue(q["price_excludes_travel"])
                    self.assertIsNone(q["transport_total"])
                    self.assertEqual(q["total"], 240)
                else:
                    self.assertTrue(q["has_complete_price"])
                    self.assertEqual(q["transport_total"], row["fee"])
                    self.assertEqual(q["total"], 240 + row["fee"])
                tested += 1
        self.assertEqual(tested, 194)

    def test_cdc_official_examples_december_2026(self):
        """
        Exemples contractuels exacts du CAHIER_DES_CHARGES_UNIQUE.md (Section 3) :
        - Décembre 2026 (5 mercredis), Marrakech Guéliz (fee=50), Standard 1x4h + Grand intégré 2x4h :
          4 * 240 * 90% + 560 * 90% + (4*1 + 1*2)*50 = 864 + 504 + 300 = 1 668 DH
          Avec kit (+90) et textiles (+40) au démarrage : 1 798 DH
          À Salé (fee=0) avec options : 1 498 DH
        - Bureaux Marrakech 1x2h, 1/semaine, 4 lundis décembre 2026 + produits (+90 HT/passage) :
          4 * (120 * 90% + 90 + 50) = 992 DH HT
        """
        ref_today = date(2026, 11, 28)

        # 1. Standard Abonnement Marrakech sans options -> 1 668 DH
        q_marrakech = calculate_v6_pricing(
            service="Ménage standard",
            mode="subscription",
            city="Marrakech",
            zone_id="Guéliz",
            people=1,
            hours=4,
            start_date="2026-12-01",
            frequency_per_week=1,
            weekdays=[3],  # Mercredi
            grand_enabled=True,
            grand_people=2,
            grand_hours=4,
            grand_months="recurring",
            products=False,
            cloths=False,
            today=ref_today,
        )
        self.assertEqual(q_marrakech["primary_month_offset"], 1)
        self.assertEqual(q_marrakech["months"][0]["count"], 0)
        self.assertEqual(q_marrakech["months"][0]["status_label"], "Aucun passage")
        self.assertIsNone(q_marrakech["months"][0]["total"])
        self.assertEqual(q_marrakech["months"][1]["count"], 5)
        self.assertEqual(q_marrakech["months"][1]["standard_count"], 4)
        self.assertEqual(q_marrakech["months"][1]["grand_count"], 1)
        self.assertEqual(q_marrakech["months"][1]["grand_date"], "2026-12-30")
        self.assertEqual(q_marrakech["total"], 1668)

        # 2. Avec kit (+90) et textiles (+40) -> 1 798 DH (appliqués une fois sur le 1er mois actif)
        q_marrakech_opt = calculate_v6_pricing(
            service="Ménage standard",
            mode="subscription",
            city="Marrakech",
            zone_id="Guéliz",
            people=1,
            hours=4,
            start_date="2026-12-01",
            frequency_per_week=1,
            weekdays=[3],
            grand_enabled=True,
            grand_people=2,
            grand_hours=4,
            grand_months="recurring",
            products=True,
            cloths=True,
            today=ref_today,
        )
        self.assertEqual(q_marrakech_opt["total"], 1798)
        self.assertEqual(q_marrakech_opt["months"][0]["options_total"], 0)
        self.assertEqual(q_marrakech_opt["months"][1]["options_total"], 130)

        # 3. Salé (fee=0) avec options -> 1 498 DH
        q_sale = calculate_v6_pricing(
            service="Ménage standard",
            mode="subscription",
            city="Rabat",
            zone_id="Salé",
            people=1,
            hours=4,
            start_date="2026-12-01",
            frequency_per_week=1,
            weekdays=[3],
            grand_enabled=True,
            grand_people=2,
            grand_hours=4,
            grand_months="recurring",
            products=True,
            cloths=True,
            today=ref_today,
        )
        self.assertEqual(q_sale["total"], 1498)
        self.assertEqual(q_sale["transport_total"], 0)

        # 4. Bureaux Marrakech 1x2h, 1/semaine, 4 lundis décembre 2026 + produits -> 992 DH HT
        q_bureaux = calculate_v6_pricing(
            service="Ménage de bureaux",
            mode="subscription",
            city="Marrakech",
            zone_id="Guéliz",
            people=1,
            hours=2,
            start_date="2026-12-01",
            frequency_per_week=1,
            weekdays=[1],  # Lundi
            products=True,
            today=ref_today,
        )
        self.assertEqual(q_bureaux["tax_mode"], "HT")
        self.assertEqual(q_bureaux["primary_month_offset"], 1)
        self.assertEqual(q_bureaux["months"][1]["count"], 4)
        self.assertEqual(q_bureaux["total"], 992)
        self.assertFalse(q_bureaux["suggest_rh_360"])

        # 5. Suggestion RH/360 à 40 h-personnes/semaine (2 pers x 4h x 5/sem = 40)
        q_bureaux_large = calculate_v6_pricing(
            service="Ménage de bureaux",
            mode="subscription",
            city="Casablanca",
            zone_id="Maârif",
            people=2,
            hours=4,
            start_date="2026-12-01",
            frequency_per_week=5,
            weekdays=[1, 2, 3, 4, 5],
            today=ref_today,
        )
        self.assertTrue(q_bureaux_large["suggest_rh_360"])

    # ------------------------------------------------------------------
    # 1.4 Calendrier Africa/Casablanca, Anti-falsification & Services sur devis
    # ------------------------------------------------------------------
    def test_calendar_bounds_february_year_end_and_fixed_time(self):
        # Date passée interdite
        with self.assertRaises(PricingValidationError):
            calculate_v6_pricing(
                service="Ménage standard",
                mode="once",
                city="Casablanca",
                zone_id="Maârif",
                people=1,
                hours=4,
                start_date="2020-01-01",
                today=date(2026, 12, 2),
            )

        # Abonnement en 2099 interdit (> fin du mois suivant)
        with self.assertRaises(PricingValidationError):
            calculate_v6_pricing(
                service="Ménage standard",
                mode="subscription",
                city="Casablanca",
                zone_id="Maârif",
                people=1,
                hours=4,
                start_date="2099-01-05",
                frequency_per_week=1,
                weekdays=[1],
                today=date(2026, 12, 2),
            )

        # Heure fixe vide interdite si scheduling_type == fixed
        with self.assertRaises(PricingValidationError):
            calculate_v6_pricing(
                service="Grand ménage",
                mode="once",
                city="Casablanca",
                zone_id="Maârif",
                people=2,
                hours=4,
                start_date="2026-12-10",
                scheduling_type="fixed",
                fixed_time="",
                today=date(2026, 12, 2),
            )

        # Passage fin d'année (décembre 2026 -> janvier 2027) et février 2027
        q_year = calculate_v6_pricing(
            service="Ménage standard",
            mode="subscription",
            city="Casablanca",
            zone_id="Maârif",
            people=1,
            hours=4,
            start_date="2027-01-01",
            frequency_per_week=1,
            weekdays=[5],  # Vendredi : 5 vendredis en janvier 2027 (1,8,15,22,29)
            today=date(2026, 12, 15),
        )
        self.assertEqual(q_year["months"][1]["name"], "Janvier 2027")
        self.assertEqual(q_year["months"][1]["count"], 5)

        q_feb = calculate_v6_pricing(
            service="Ménage standard",
            mode="subscription",
            city="Casablanca",
            zone_id="Maârif",
            people=1,
            hours=4,
            start_date="2027-02-01",
            frequency_per_week=1,
            weekdays=[1],  # 4 lundis en février 2027 (1,8,15,22)
            today=date(2027, 1, 20),
        )
        self.assertEqual(q_feb["months"][1]["name"], "Février 2027")
        self.assertEqual(q_feb["months"][1]["count"], 4)

    def test_booking_api_rejects_falsified_price_and_forces_devis_on_quote_services(self):
        tomorrow = (self.today + timedelta(days=1)).isoformat()

        # 1. Prix falsifié par le client (100 DH au lieu de 290 DH pour 1x4h Bouskoura) -> HTTP 400
        resp_tampered = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage standard",
                "frequency": "oneshot",
                "date_intervention": tomorrow,
                "prix": 100,
                "client_nom": "Test",
                "client_phone": "+212611223344",
                "client_ville": "Casablanca",
                "client_quartier": "Bouskoura",
                "formulaire_data": {
                    "pricing_engine": "v6_rc3",
                    "people": 1,
                    "hours": 4,
                    "zone_id": "Bouskoura",
                },
            },
            format="json",
        )
        self.assertEqual(resp_tampered.status_code, 400)
        self.assertIn("prix", resp_tampered.json())
        self.assertEqual(Demande.objects.count(), 0)
        self.assertEqual(Client.objects.count(), 0)

        # 2. Prix exact (290 DH) accepté et certifié côté serveur
        resp_valid = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage standard",
                "frequency": "oneshot",
                "date_intervention": tomorrow,
                "prix": 290,
                "client_nom": "Test",
                "client_phone": "+212611223344",
                "client_ville": "Casablanca",
                "client_quartier": "Bouskoura",
                "formulaire_data": {
                    "pricing_engine": "v6_rc3",
                    "people": 1,
                    "hours": 4,
                    "zone_id": "Bouskoura",
                },
            },
            format="json",
        )
        self.assertEqual(resp_valid.status_code, 201)
        demande = Demande.objects.get()
        self.assertEqual(float(demande.prix), 290.0)
        self.assertEqual(demande.formulaire_data["server_pricing_v6"]["total"], 290)

        # 3. Prestation sur devis (Fin de chantier) : prix forcé à None et is_devis=True même si prix envoyé
        resp_devis = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Nettoyage fin de chantier",
                "frequency": "oneshot",
                "date_intervention": tomorrow,
                "prix": 1500,
                "client_nom": "Chantier",
                "client_phone": "+212622334455",
                "client_ville": "Casablanca",
                "formulaire_data": {},
            },
            format="json",
        )
        self.assertEqual(resp_devis.status_code, 201)
        devis_demande = Demande.objects.get(pk=resp_devis.json()["id"])
        self.assertTrue(devis_demande.is_devis)
        self.assertIsNone(devis_demande.prix)

    # ------------------------------------------------------------------
    # 1.5 Promotions désactivées par défaut, blocage DEMO* & hors transport
    # ------------------------------------------------------------------
    def test_demo_codes_all_blocked_and_promo_never_applies_to_transport(self):
        # Aucune campagne active par défaut
        cfg = SiteConfig.objects.create()
        self.assertFalse(cfg.promo_banner_enabled)

        # Tout code commençant par DEMO est bloqué
        for code in ("DEMO", "DEMO10", "demo10", "DEMO-BF26", "DEMO-NY27", "DEMO_TEST"):
            resp = self.client.post("/api/public/promos/validate/", {"code": code}, format="json")
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["reason_code"], "demo_code")

        # Promo réelle 10 % appliquée UNIQUEMENT sur la main-d'œuvre (240 DH), JAMAIS sur le transport (50 DH)
        promo = PromoCode.objects.create(
            name="Promo Réelle 10%",
            code="REAL10",
            reduction="10.00",
            reduction_type="pourcentage",
            segment="particulier",
            valid_from=self.today - timedelta(days=1),
            valid_until=self.today + timedelta(days=10),
            status="active",
            customer_status="Tous les clients",
        )
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        resp_quote = self.client.post(
            "/api/public/pricing/quote/",
            {
                "service": "Ménage standard",
                "mode": "once",
                "city": "Casablanca",
                "zone_id": "Bouskoura",
                "people": 1,
                "hours": 4,
                "date": tomorrow,
                "promo_code": "REAL10",
            },
            format="json",
        )
        self.assertEqual(resp_quote.status_code, 200)
        q = resp_quote.json()
        # 240 main-d'œuvre + 50 transport = 290 ; -10% sur 240 = -24 (pas -29) -> 266 DH
        self.assertEqual(q["total_before_promo"], 290)
        self.assertEqual(q["promo"]["discount_amount"], 24)
        self.assertEqual(q["promo"]["applied_on"], "labor_only_excluding_transport")
        self.assertEqual(q["total"], 266)
