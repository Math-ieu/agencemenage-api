from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from demandes.email_notifications import _render_server_pricing_section
from demandes.pricing_engine import calculate_v6_pricing, extract_subscription_prorata_info
from demandes.utils.whatsapp_notifications import _format_price_for_whatsapp


class SubscriptionProrataStab02Tests(SimpleTestCase):
    def test_standard_mid_month_prorata_matches_demande_170_scenario(self):
        quote = calculate_v6_pricing(
            service="Ménage Standard",
            mode="subscription",
            city="Casablanca",
            zone_id="Aïn Chock",
            people=1,
            hours=5,
            start_date="2026-12-28",
            scheduling_type="matin",
            frequency_per_week=2,
            weekdays=[1, 4],
            today=date(2026, 12, 25),
        )
        self.assertTrue(quote["is_start_month_prorata"])
        self.assertEqual(quote["start_month_name"], "Décembre 2026")
        self.assertEqual(quote["start_month_count"], 2)
        self.assertEqual(quote["total"], 510)
        self.assertEqual(quote["recurring_monthly_total"], 2040)
        self.assertEqual(quote["recurring_month_name"], "Janvier 2027")
        self.assertEqual(quote["recurring_month_count"], 8)

    def test_full_month_start_is_not_marked_prorata(self):
        # 1er janvier 2027 avec 1x/semaine Vendredi (5 vendredis en janv., 4 en févr.) -> pas de prorata
        quote = calculate_v6_pricing(
            service="Ménage Standard",
            mode="subscription",
            city="Casablanca",
            zone_id="Maârif",
            people=1,
            hours=4,
            start_date="2027-01-01",
            scheduling_type="matin",
            frequency_per_week=1,
            weekdays=[5],
            today=date(2027, 1, 1),
        )
        self.assertFalse(quote["is_start_month_prorata"])

    def test_bureaux_mid_month_prorata_ht(self):
        quote = calculate_v6_pricing(
            service="Ménage de bureaux",
            mode="subscription",
            city="Casablanca",
            zone_id="Maârif",
            people=1,
            hours=4,
            start_date="2026-12-28",
            scheduling_type="Flexible",
            frequency_per_week=1,
            weekdays=[1],
            products=True,
            today=date(2026, 12, 25),
        )
        self.assertTrue(quote["is_start_month_prorata"])
        self.assertEqual(quote["start_month_count"], 1)
        self.assertEqual(quote["recurring_month_count"], 4)
        self.assertGreater(quote["recurring_monthly_total"], quote["total"])

    def test_legacy_server_pricing_v6_without_explicit_prorata_flag(self):
        legacy_quote = {
            "mode": "subscription",
            "currency": "DH",
            "tax_mode": "TTC_A_CONFIRMER",
            "primary_month_offset": 0,
            "primary_month_name": "Décembre 2026",
            "date": "2026-12-28",
            "weekdays": [1, 4],
            "total": 510,
            "months": [
                {"offset": 0, "name": "Décembre 2026", "count": 2, "dates": ["2026-12-28", "2026-12-31"], "total": 510},
                {"offset": 1, "name": "Janvier 2027", "count": 8, "dates": ["2027-01-04"], "total": 2040},
            ],
        }
        info = extract_subscription_prorata_info(legacy_quote)
        self.assertIsNotNone(info)
        self.assertTrue(info["is_start_month_prorata"])
        self.assertEqual(info["start_month_name"], "Décembre 2026")
        self.assertEqual(info["start_month_count"], 2)
        self.assertEqual(info["recurring_monthly_total"], 2040)
        self.assertEqual(info["recurring_month_name"], "Janvier 2027")
        self.assertEqual(info["recurring_month_count"], 8)

        fake_demande = SimpleNamespace(
            segment="particulier",
            ENTREPRISE="entreprise",
            ABONNEMENT="abonnement",
            frequency="abonnement",
            is_devis=False,
            prix=Decimal("510.00"),
            date_intervention=date(2026, 12, 28),
        )
        wa_text = _format_price_for_whatsapp(fake_demande, {}, legacy_quote, is_b2b=False)
        self.assertNotIn("510 MAD TTC/mois", wa_text)
        self.assertIn("prorata Décembre 2026", wa_text)
        self.assertIn("2 040 MAD TTC/mois", wa_text)

        email_html = _render_server_pricing_section(fake_demande, legacy_quote, {})
        self.assertIn("Prorata de démarrage", email_html)
        self.assertIn("Total 1er mois (prorata Décembre 2026", email_html)
        self.assertIn("Montant mensuel récurrent (Janvier 2027", email_html)
        self.assertIn("2 040 DH TTC/mois", email_html)
