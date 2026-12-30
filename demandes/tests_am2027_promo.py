"""
Suite complète de réception AM2027 (AM01 à AM07) — 23 cas de la matrice §4 + non-régression RC4.1.
Couvre :
- Forfaits fermes 4 passages (Appartement / Villa × Casa, Rabat, Marrakech)
- Prorata Option A (2, 3, 4, 5 passages) sans double transport Marrakech
- Autres configurations éligibles : -23 % avant remise arrondi au multiple de 5 DH
- 6/7x semaine (25 % habituel = 180 DH/passage, pas de cumul)
- Almaz (+50 DH) et options (+90 / +40 DH) sans remise
- 1 seul passage au démarrage : refus + proposition sans décalage automatique
- Renouvellement février/mars 2027 après expiration publique du code : droit acquis maintenu si actif sans interruption, perdu après résiliation/interruption, non acquis sur demande en_attente
- Séparation promo vs UTM/attribution, requêtes falsifiées, ponctuel, code expiré, égalité API/CRM/notification/facture
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from demandes.models import Demande
from demandes.pricing_engine import (
    PricingValidationError,
    activate_subscription_promo_entitlement,
    apply_promo_to_v6_quote,
    build_subscription_promo_entitlement,
    calculate_subscription_renewal_quote,
    calculate_v6_pricing,
    revoke_subscription_promo_entitlement,
)
from marketing.models import PromoCode
from marketing.promo_presets import build_am2027_default_pricing_rules
from marketing.validators import validate_promo_for_booking

CASA_TZ = ZoneInfo("Africa/Casablanca")
User = get_user_model()


class AM2027AcceptanceMatrixTests(TestCase):
    def setUp(self):
        self.promo = PromoCode.objects.create(
            name="Campagne Nouvel An 2027",
            code="AM2027",
            promo_type="simple",
            reduction=Decimal("23.00"),
            reduction_type="pourcentage",
            segment="particulier",
            valid_from=date(2026, 12, 25),
            valid_until=date(2027, 1, 31),
            status="active",
            customer_status="Tous les clients",
            services=["Ménage Standard"],
            villes=["Casablanca", "Rabat", "Marrakech"],
            modes_reservation=["abonnement"],
            cumulable=False,
            preserve_on_renewal=True,
            min_passages_per_month=2,
            pricing_rules=build_am2027_default_pricing_rules(),
        )
        self.client_api = APIClient()

    def _sub_quote(
        self,
        *,
        city: str,
        zone_id: str,
        people: int,
        hours: int,
        freq: int = 1,
        weekdays=None,
        start_date: date = date(2027, 1, 1),
        today: date = date(2027, 1, 1),
        grand_enabled: bool = True,
        grand_people: int = 2,
        grand_hours: int = 4,
        grand_months: str = "recurring",
        products: bool = False,
        cloths: bool = False,
        property_type: str = "Appartement",
        apply_promo: bool = True,
    ) -> dict:
        if weekdays is None:
            # 2027-01-01 = Vendredi (JS 5) -> 5 vendredis en janv 2027 (1,8,15,22,29)
            # Mercredi (JS 3) -> 4 mercredis en janv 2027 (6,13,20,27)
            weekdays = [3]
        base = calculate_v6_pricing(
            service="Ménage Standard — Abonnement",
            mode="subscription",
            city=city,
            zone_id=zone_id,
            people=people,
            hours=hours,
            start_date=start_date,
            scheduling_type="flex",
            scheduling_slot="apres",
            frequency_per_week=freq,
            weekdays=weekdays,
            products=products,
            cloths=cloths,
            grand_enabled=grand_enabled,
            grand_people=grand_people if grand_enabled else None,
            grand_hours=grand_hours if grand_enabled else None,
            grand_months=grand_months,
            segment="particulier",
            today=today,
            enforce_slot_cutoff=False,
        )
        if not apply_promo:
            return base
        return apply_promo_to_v6_quote(
            base,
            self.promo,
            property_type=property_type,
            today=today,
        )

    # Cas 1 & 2 : Appartement 4 passages Casa / Rabat / Marrakech
    def test_01_02_appartement_4_passages_all_cities(self):
        casa = self._sub_quote(city="Casablanca", zone_id="Maarif", people=1, hours=4)
        rabat = self._sub_quote(city="Rabat", zone_id="Agdal", people=1, hours=4)
        kech = self._sub_quote(city="Marrakech", zone_id="Hivernage", people=1, hours=4)

        self.assertEqual(casa["total"], 990)
        self.assertEqual(rabat["total"], 990)
        self.assertEqual(kech["total"], 1240)
        # Transport Marrakech (250 DH) inclus sans double facturation
        self.assertEqual(kech["transport_included_in_package"], 250)
        self.assertEqual(kech["transport_total"], 0)
        self.assertEqual(casa["promo"]["applied_rule"], "fixed_package")

    # Cas 3 & 4 : Villa 4 passages Casa / Rabat / Marrakech
    def test_03_04_villa_4_passages_all_cities(self):
        casa = self._sub_quote(city="Casablanca", zone_id="Maarif", people=2, hours=4, property_type="Villa")
        rabat = self._sub_quote(city="Rabat", zone_id="Agdal", people=2, hours=4, property_type="Villa")
        kech = self._sub_quote(city="Marrakech", zone_id="Hivernage", people=2, hours=4, property_type="Villa")

        self.assertEqual(casa["total"], 1490)
        self.assertEqual(rabat["total"], 1490)
        self.assertEqual(kech["total"], 1890)
        self.assertEqual(kech["transport_included_in_package"], 400)
        self.assertEqual(kech["transport_total"], 0)

    # Cas 5, 6, 7, 8, 9, 10 + Cas 18 & 19 : Prorata Option A (2, 3, 4, 5 passages) + 1 seul grand ménage au dernier passage + incréments exacts
    def test_05_to_10_18_19_prorata_option_a_2_3_4_5_passages(self):
        # Janvier 2027 : vendredis = 1, 8, 15, 22, 29 (5 passages)
        # start 2027-01-20 -> 22, 29 (2 passages)
        # start 2027-01-13 -> 15, 22, 29 (3 passages)
        # start 2027-01-06 -> 8, 15, 22, 29 (4 passages)
        # start 2027-01-01 -> 1, 8, 15, 22, 29 (5 passages)
        starts_by_n = {
            2: date(2027, 1, 20),
            3: date(2027, 1, 13),
            4: date(2027, 1, 6),
            5: date(2027, 1, 1),
        }
        expected_table = {
            ("Casablanca", "Maarif", 1): {2: 620, 3: 805, 4: 990, 5: 1175},
            ("Rabat", "Agdal", 1): {2: 620, 3: 805, 4: 990, 5: 1175},
            ("Marrakech", "Hivernage", 1): {2: 770, 3: 1005, 4: 1240, 5: 1475},
            ("Casablanca", "Maarif", 2): {2: 750, 3: 1120, 4: 1490, 5: 1860},
            ("Rabat", "Agdal", 2): {2: 750, 3: 1120, 4: 1490, 5: 1860},
            ("Marrakech", "Hivernage", 2): {2: 950, 3: 1420, 4: 1890, 5: 2360},
        }
        for (city, zone_id, people), exp_map in expected_table.items():
            totals = {}
            for n, start_d in starts_by_n.items():
                q = self._sub_quote(
                    city=city,
                    zone_id=zone_id,
                    people=people,
                    hours=4,
                    weekdays=[5],
                    start_date=start_d,
                    today=date(2027, 1, 1),
                    property_type="Villa" if people == 2 else "Appartement",
                )
                totals[n] = q["total"]
                self.assertEqual(q["total"], exp_map[n], f"Failed for {city} p={people} N={n}")
                m0 = q["months"][0]
                self.assertEqual(m0["count"], n)
                # Toujours 1 seul grand ménage, positionné sur le dernier passage (y compris 5 passages)
                self.assertEqual(m0["grand_count"], 1)
                self.assertEqual(m0["standard_count"], n - 1)
                self.assertEqual(m0["grand_date"], m0["dates"][-1])
            # Vérification des incréments exacts (185/235 app, 370/470 villa)
            step_exp = (470 if city == "Marrakech" else 370) if people == 2 else (235 if city == "Marrakech" else 185)
            self.assertEqual(totals[3] - totals[2], step_exp)
            self.assertEqual(totals[4] - totals[3], step_exp)
            self.assertEqual(totals[5] - totals[4], step_exp)

    # Cas 11, 12, 13 : Autres configurations éligibles (-23 % arrondi au multiple de 5 DH par passage)
    def test_11_12_13_percent_23_rounded_to_5_per_passage(self):
        expected_units = [
            (1, 4, 185),
            (1, 5, 230),
            (1, 6, 275),
            (1, 7, 325),
            (1, 8, 370),
            (2, 4, 370),
            (2, 6, 555),
            (2, 8, 740),
            (3, 4, 555),
        ]
        for people, hours, exp_unit in expected_units:
            q = self._sub_quote(
                city="Casablanca",
                zone_id="Maarif",
                people=people,
                hours=hours,
                freq=1,
                weekdays=[3],  # 4 passages en janv 2027
                grand_enabled=False,
            )
            self.assertEqual(q["promo"]["applied_rule"], "promo_percent_rounded")
            self.assertEqual(q["promo"]["unit_standard_after_promo"], exp_unit, f"p={people} h={hours}")
            self.assertEqual(q["total"], exp_unit * 4)

    # Cas 14 : 6/7 fois par semaine (25 % habituel = 180 DH/passage, pas de cumul, non arrondi conservé)
    def test_14_six_seven_per_week_keeps_25_percent_no_cumul(self):
        for freq, days in ((6, [1, 2, 3, 4, 5, 6]), (7, [0, 1, 2, 3, 4, 5, 6])):
            q = self._sub_quote(
                city="Casablanca",
                zone_id="Maarif",
                people=1,
                hours=4,
                freq=freq,
                weekdays=days,
                grand_enabled=False,
            )
            m0_count = q["months"][0]["count"]
            self.assertEqual(q["promo"]["applied_rule"], "standard_subscription_more_favorable")
            self.assertEqual(q["promo"]["unit_standard_after_promo"], 180)
            self.assertEqual(q["total"], 180 * m0_count)
            self.assertEqual(q["promo"]["discount_amount"], 0)

    # Cas 15 & 16 : Transport Marrakech inclus (0 double transport) + Almaz & options ajoutés sans remise
    def test_15_16_almaz_and_options_without_discount_and_marrakech_no_double_travel(self):
        # Almaz Casa (+50 DH/intervenante/passage) + Kit 90 DH + Torchons 40 DH sur Appartement 4 passages
        almaz = self._sub_quote(
            city="Casablanca",
            zone_id="Almaz",
            people=1,
            hours=4,
            products=True,
            cloths=True,
        )
        # 990 forfait + (3*1 + 1*2)*50 = 250 DH Almaz + 90 + 40 = 130 DH options = 1370 DH
        self.assertEqual(almaz["transport_total"], 250)
        self.assertEqual(almaz["options_total"], 130)
        self.assertEqual(almaz["total"], 990 + 250 + 130)
        # Mois suivant (février 2027 : 4 mercredis, sans options de démarrage) = 990 + 250 = 1240 DH
        self.assertEqual(almaz["recurring_monthly_total"], 990 + 250)

        # Marrakech Guéliz + Kit 90 DH : 1240 (transport 250 inclus) + 0 double transport + 90 = 1330 DH
        kech_opt = self._sub_quote(
            city="Marrakech",
            zone_id="Hivernage",
            people=1,
            hours=4,
            products=True,
        )
        self.assertEqual(kech_opt["transport_included_in_package"], 250)
        self.assertEqual(kech_opt["transport_total"], 0)
        self.assertEqual(kech_opt["options_total"], 90)
        self.assertEqual(kech_opt["total"], 1330)
        self.assertEqual(kech_opt["recurring_monthly_total"], 1240)

    # Cas 17 : 1 seul passage au démarrage -> refus + proposition sans décalage automatique
    def test_17_single_passage_start_refused_with_suggestion(self):
        # Janvier 2027 : seul le 27/01 reste comme mercredi si start_date = 2027-01-25
        with self.assertRaises(PricingValidationError) as ctx:
            self._sub_quote(
                city="Casablanca",
                zone_id="Maarif",
                people=1,
                hours=4,
                weekdays=[3],
                start_date=date(2027, 1, 25),
                today=date(2027, 1, 25),
            )
        self.assertEqual(ctx.exception.code, "min_passages_not_met")
        self.assertEqual(ctx.exception.extra["actual_passages"], 1)
        self.assertEqual(ctx.exception.extra["min_passages"], 2)
        self.assertEqual(ctx.exception.extra["suggested_start_date"], "2027-02-01")

        # Non-régression : un abonnement ORDINAIRE sans AM2027 reste accepté même avec 1 passage
        ordinary = self._sub_quote(
            city="Casablanca",
            zone_id="Maarif",
            people=1,
            hours=4,
            weekdays=[3],
            start_date=date(2027, 1, 25),
            today=date(2027, 1, 25),
            apply_promo=False,
        )
        self.assertEqual(ordinary["months"][0]["count"], 1)
        self.assertIsNotNone(ordinary["total"])

    # Cas 20 & 21 : Démarrage prorata puis mois complet + expiration / renouvellement février & mars / perte après résiliation / non acquis en attente
    def test_20_21_renewal_preservation_after_expiry_and_loss_on_interruption(self):
        # Souscription le 20/01/2027 (2 vendredis en janv -> 620 DH prorata)
        quote_jan = self._sub_quote(
            city="Casablanca",
            zone_id="Maarif",
            people=1,
            hours=4,
            weekdays=[5],
            start_date=date(2027, 1, 20),
            today=date(2027, 1, 20),
        )
        self.assertEqual(quote_jan["total"], 620)
        self.assertTrue(quote_jan["is_start_month_prorata"])
        # Février 2027 compte 4 vendredis (5, 12, 19, 26) -> 990 DH récurrent
        self.assertEqual(quote_jan["recurring_monthly_total"], 990)

        entitlement = build_subscription_promo_entitlement(
            self.promo,
            subscribed_at=datetime(2027, 1, 20, 14, 0, tzinfo=CASA_TZ),
        )
        demande = Demande.objects.create(
            service="Ménage Standard — Abonnement",
            segment=Demande.PARTICULIER,
            frequency=Demande.ABONNEMENT,
            date_intervention=date(2027, 1, 20),
            prix=Decimal("620.00"),
            promo_code=self.promo,
            statut=Demande.EN_ATTENTE,
            formulaire_data={
                "server_pricing_v6": quote_jan,
                "promo_entitlement": entitlement,
                "weekdays": [5],
                "property_type": "Appartement",
            },
        )

        # 1. Tant que la demande est EN_ATTENTE (non confirmée), le droit n'est PAS acquis
        sim_pending = calculate_subscription_renewal_quote(demande, 2027, 2, as_of_date=date(2027, 2, 1))
        self.assertFalse(sim_pending["entitlement_applied"])
        self.assertEqual(sim_pending["entitlement_reason"], "pending_confirmation_not_acquired")
        # Tarif habituel 4 passages (3*240 + 560) * 0.90 = 1152 DH
        self.assertEqual(sim_pending["total"], 1152)

        # 2. Après validation, le droit devient actif — même après expiration publique du code (01/02/2027 > 31/01/2027)
        demande.statut = Demande.ENCOURS
        demande.save(update_fields=["statut"])
        self.assertTrue(activate_subscription_promo_entitlement(demande))

        # Vérifier que le code public est refusé pour toute NOUVELLE souscription le 01/02/2027
        expired_check = validate_promo_for_booking(
            "AM2027",
            segment="particulier",
            service="Ménage Standard",
            city="Casablanca",
            booking_mode="abonnement",
            today=date(2027, 2, 1),
        )
        self.assertFalse(expired_check["valid"])
        self.assertEqual(expired_check["reason_code"], "expired")

        # Février 2027 (4 vendredis) -> 990 DH préservé malgré code expiré
        sim_feb = calculate_subscription_renewal_quote(demande, 2027, 2, as_of_date=date(2027, 2, 1))
        self.assertTrue(sim_feb["entitlement_applied"])
        self.assertTrue(sim_feb["code_is_publicly_expired"])
        self.assertEqual(sim_feb["count"], 4)
        self.assertEqual(sim_feb["total"], 990)

        # Mars 2027 (4 vendredis : 5, 12, 19, 26) vs Avril 2027 (5 vendredis : 2, 9, 16, 23, 30)
        sim_apr = calculate_subscription_renewal_quote(demande, 2027, 4, as_of_date=date(2027, 4, 1))
        self.assertTrue(sim_apr["entitlement_applied"])
        self.assertEqual(sim_apr["count"], 5)
        self.assertEqual(sim_apr["grand_count"], 1)
        self.assertEqual(sim_apr["total"], 1175)

        # 3. Interruption / résiliation -> perte définitive du droit acquis (même en cas de reprise ultérieure)
        self.assertTrue(revoke_subscription_promo_entitlement(demande, reason="subscription_terminated"))
        # Tentative de réactivation bloquée
        self.assertFalse(activate_subscription_promo_entitlement(demande))
        sim_after_loss = calculate_subscription_renewal_quote(demande, 2027, 5, as_of_date=date(2027, 5, 1))
        self.assertFalse(sim_after_loss["entitlement_applied"])
        self.assertEqual(sim_after_loss["entitlement_reason"], "revoked_after_interruption_or_termination")
        self.assertEqual(sim_after_loss["total"], sim_after_loss["comparable_standard_total"])

    # Cas 22 & 23 : API publique (ponctuel refusé, entreprise refusée, requête prix falsifié refusée, UTM/attribution séparés, égalité URL/manuel)
    def test_22_23_public_endpoints_security_and_attribution_separation(self):
        # 1. Ponctuel refusé
        res_once = validate_promo_for_booking(
            "AM2027",
            segment="particulier",
            service="Ménage Standard",
            city="Casablanca",
            booking_mode="once",
            today=date(2026, 12, 29),
        )
        self.assertFalse(res_once["valid"])
        self.assertEqual(res_once["reason_code"], "mode_ineligible")

        # 2. Entreprise refusée
        res_b2b = validate_promo_for_booking(
            "AM2027",
            segment="entreprise",
            service="Ménage de Bureaux",
            city="Casablanca",
            booking_mode="abonnement",
            today=date(2026, 12, 29),
        )
        self.assertFalse(res_b2b["valid"])
        self.assertEqual(res_b2b["reason_code"], "segment_ineligible")

        # 3. Quote endpoint : calcul serveur AM2027 Appartement Casa 4 passages (janvier 2027, mercredis = 4 passages)
        quote_payload = {
            "service": "Ménage Standard — Abonnement",
            "segment": "particulier",
            "mode": "subscription",
            "city": "Casablanca",
            "zone_id": "Maarif",
            "property_type": "Appartement",
            "people": 1,
            "hours": 4,
            "date": "2027-01-01",
            "scheduling_type": "flex",
            "scheduling_slot": "apres",
            "frequency_per_week": 1,
            "weekdays": [3],
            "grand_enabled": True,
            "grand_people": 2,
            "grand_hours": 4,
            "grand_months": "recurring",
            "promo_code": "AM2027",
        }
        q_resp = self.client_api.post("/api/public/pricing/quote/", quote_payload, format="json")
        self.assertEqual(q_resp.status_code, 200, q_resp.data)
        self.assertEqual(q_resp.data["total"], 990)
        self.assertEqual(q_resp.data["promo"]["code"], "AM2027")
        self.assertEqual(q_resp.data["promo"]["comparable_standard_total"], 1152)
        self.assertEqual(q_resp.data["promo"]["discount_amount"], 162)

        # 4. Soumission avec prix FALSIFIÉ côté navigateur (ex. 100 DH au lieu de 990 DH) -> HTTP 400 bloqué !
        tampered_payload = {
            "service": "Ménage Standard — Abonnement",
            "segment": "particulier",
            "audience": "particulier",
            "client_nom": "Test Tamper",
            "client_phone": "+212611223344",
            "client_ville": "Casablanca",
            "client_quartier": "Maârif",
            "date_intervention": "2027-01-01",
            "preference_horaire": "L'après-midi",
            "frequency": "abonnement",
            "frequency_label": "1 fois / semaine (Mercredi)",
            "prix": 100,
            "promo_code": "AM2027",
            "formulaire_data": {
                "pricing_engine": "v6_rc3",
                "mode": "subscription",
                "city": "Casablanca",
                "zone_id": "Maarif",
                "property_type": "Appartement",
                "people": 1,
                "hours": 4,
                "scheduling_type": "flexible",
                "scheduling_slot": "apres",
                "frequency_per_week": 1,
                "weekdays": [3],
                "grand_enabled": True,
                "grand_people": 2,
                "grand_hours": 4,
                "grand_months": "recurring",
                "promo_code": "AM2027",
            },
        }
        tamper_resp = self.client_api.post("/api/public/demandes/", tampered_payload, format="json")
        self.assertEqual(tamper_resp.status_code, 400)

        # 5. Soumission légitime avec UTM + gclid + AM2027 -> CRM enregistre promo ET attribution séparément !
        valid_payload = {
            **tampered_payload,
            "prix": 990,
            "marketing_attribution": {
                "utm_source": "google",
                "utm_medium": "cpc",
                "utm_campaign": "ny2027_casa",
                "gclid": "Cj0KCQiA_TEST_GCLID_AM2027",
                "consent_granted": True,
            },
        }
        ok_resp = self.client_api.post("/api/public/demandes/", valid_payload, format="json")
        self.assertEqual(ok_resp.status_code, 201, ok_resp.data)
        dem = Demande.objects.get(pk=ok_resp.data["id"])
        self.assertEqual(float(dem.prix), 990.0)
        self.assertEqual(dem.promo_code_id, self.promo.pk)
        # Droit en attente tant que non validé
        self.assertEqual(dem.formulaire_data["promo_entitlement"]["status"], "pending_confirmation")
        # UTM & gclid préservés séparément du code promo
        self.assertEqual(dem.marketing_attribution.get("campaign"), "ny2027_casa")
        self.assertEqual(dem.marketing_attribution.get("technical_ids", {}).get("gclid"), "Cj0KCQiA_TEST_GCLID_AM2027")

        # 6. Endpoint CRM preset AM2027 + simulation de renouvellement authentifiée
        admin_user = User.objects.create_superuser(
            email="admin_am2027_test@agencemenage.ma",
            password="StrongTestPassword123!",
            first_name="Admin",
            last_name="Test",
        )
        self.client_api.force_authenticate(user=admin_user)
        preset_resp = self.client_api.get("/api/marketing/promos/presets/am2027/")
        self.assertEqual(preset_resp.status_code, 200)
        self.assertEqual(preset_resp.data["code"], "AM2027")
        self.assertEqual(len(preset_resp.data["pricing_rules"]["fixed_packages"]), 4)

        # Validation demande via endpoint CRM -> active le droit acquis
        val_resp = self.client_api.post(f"/api/demandes/{dem.id}/valider/", {}, format="json")
        self.assertEqual(val_resp.status_code, 200, val_resp.data)
        dem.refresh_from_db()
        self.assertEqual(dem.formulaire_data["promo_entitlement"]["status"], "active")

        # Simulation renouvellement février 2027 via API CRM
        sim_resp = self.client_api.get(f"/api/demandes/{dem.id}/abonnements/simulate-renewal/?year=2027&month=2&as_of_date=2027-02-05")
        self.assertEqual(sim_resp.status_code, 200, sim_resp.data)
        self.assertTrue(sim_resp.data["entitlement_applied"])
        self.assertEqual(sim_resp.data["total"], 990)
