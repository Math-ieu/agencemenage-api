import base64
import io
import json
import tempfile
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from demandes.models import ContactLead, Demande, PrivateAttachment
from demandes.serializers import ContactLeadSerializer, DemandeSerializer
from demandes.validators_v6 import normalize_and_validate_phone
from site_settings.models import SiteConfig

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def make_minimal_docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class V6AllFormsNotificationsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.today = timezone.localdate()
        self.tomorrow = (self.today + timedelta(days=1)).isoformat()
        self.config = SiteConfig.objects.create(
            email_notifications="ops@agencemenage.ma, direction@agencemenage.ma",
            whatsapp_notification_numbers=["+212661111111", "+212662222222"],
        )

    def _capture_http_dispatcher(self):
        resend_calls = []
        wa_calls = []

        def fake_urlopen(req, timeout=15):
            url = req.full_url
            data = json.loads(req.data.decode("utf-8"))
            if "api.resend.com/emails" in url:
                resend_calls.append(data)
                return _FakeHttpResponse({"id": f"email_{len(resend_calls)}"})
            if "360dialog" in url:
                wa_calls.append(data)
                return _FakeHttpResponse({"messages": [{"id": f"wa_{len(wa_calls)}"}]})
            raise AssertionError(f"Unexpected URL: {url}")

        return resend_calls, wa_calls, fake_urlopen

    def test_phone_normalization_strips_redundant_zero_after_212(self):
        self.assertEqual(normalize_and_validate_phone("+212 06 12 34 56 78"), "+212612345678")
        self.assertEqual(normalize_and_validate_phone("00212 07 00 11 22 33"), "+212700112233")
        self.assertEqual(normalize_and_validate_phone("0612345678"), "+212612345678")

    @override_settings(
        RESEND_API_KEY="re_test_key",
        RESEND_FROM_EMAIL="notification@agencemenage.ma",
        D360_API_KEY="d360_test_key",
        D360_API_URL="https://waba-v2.360dialog.io/messages",
    )
    def test_menage_standard_subscription_sends_complete_resend_and_client_plus_agency_whatsapp(self):
        from marketing.models import PromoCode

        PromoCode.objects.create(
            code="PROMO10",
            name="Promo 10%",
            reduction_type="pourcentage",
            reduction=10,
            segment="tous",
            valid_from=self.today,
            customer_status="Tous les clients",
            services=["Ménage Standard"],
            status="active",
        )

        resend_calls, wa_calls, fake_urlopen = self._capture_http_dispatcher()
        payload = {
            "service": "Ménage Standard — Abonnement",
            "segment": "particulier",
            "audience": "particulier",
            "client_nom": "Salma Bennani <script>alert(1)</script>",
            "client_phone": "+212 06 12 34 56 78",
            "client_whatsapp": "+212 06 99 88 77 66",
            "client_ville": "Casablanca",
            "client_quartier": "Maârif",
            "client_address": "Près du Twin Center, Maârif",
            "date_intervention": self.tomorrow,
            "heure_intervention": "09:30",
            "preference_horaire": "09:30",
            "frequency": "abonnement",
            "frequency_label": "2 fois / semaine (Lundi, Jeudi)",
            "source": "Site Web V6 — Abonnement",
            "idempotency_key": "std-sub-001",
            "formulaire_data": {
                "pricing_engine": "v6_rc3",
                "mode": "subscription",
                "city": "Casablanca",
                "zone_id": "casablanca_maarif",
                "quartier": "Maârif",
                "property_type": "Appartement",
                "housing_state_indicative": "medium",
                "people": 2,
                "hours": 4,
                "scheduling_type": "fixed",
                "scheduling_slot": "fixed",
                "fixed_time": "09:30",
                "frequency_per_week": 2,
                "weekdays": [1, 4],
                "products": True,
                "cloths": True,
                "grand_enabled": True,
                "grand_people": 3,
                "grand_hours": 5,
                "grand_months": "recurring",
                "promo_code": "PROMO10",
                "landmark": "Interphone 4B",
                "accepted_scope": True,
                "champ_personnalise_test": "Valeur CatchAll 42",
            },
            "marketing_attribution": {
                "utm_source": "google",
                "utm_medium": "cpc",
                "utm_campaign": "casa_abo_2026",
                "gclid": "gclid-xyz-123",
                "consent_granted": True,
            },
        }

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.post("/api/public/demand/", payload, format="json")

        self.assertEqual(res.status_code, 201, res.json())
        self.assertEqual(len(resend_calls), 1)

        email = resend_calls[0]
        self.assertEqual(email["to"], ["ops@agencemenage.ma", "direction@agencemenage.ma"])
        self.assertNotIn("TTC_A_CONFIRMER", email["subject"])
        self.assertIn("DH TTC", email["subject"])
        html = email["html"]
        self.assertNotIn("TTC_A_CONFIRMER", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("+212612345678", html)
        self.assertIn("+212699887766", html)
        self.assertIn("Interphone 4B", html)
        self.assertIn("PROMO10", html)
        self.assertIn("Grand Ménage", html)
        self.assertIn("Lundi, Jeudi", html)
        self.assertIn("Google Ads", html)
        self.assertIn("casa_abo_2026", html)
        self.assertIn("Valeur CatchAll 42", html)

        # WhatsApp: 1 client + 2 agency recipients
        self.assertEqual(len(wa_calls), 3)
        client_wa = [c for c in wa_calls if c["to"] == "212699887766"][0]
        self.assertEqual(client_wa["template"]["name"], "confirmation_reservation")
        client_params = [p["text"] for p in client_wa["template"]["components"][0]["parameters"]]
        self.assertEqual(len(client_params), 9)
        self.assertIn("Ménage Standard", client_params[1])
        self.assertEqual(client_params[3], "4 heures")
        self.assertEqual(client_params[4], "2")
        self.assertEqual(client_params[6], "09:30")
        self.assertIn("Kit produits ménagers", client_params[7])
        self.assertTrue(all(param.strip() and "\n" not in param for param in client_params))

        agency_targets = {c["to"] for c in wa_calls if c["template"]["name"] == "notification_interne"}
        self.assertEqual(agency_targets, {"212661111111", "212662222222"})
        first_agency_wa = [c for c in wa_calls if c["template"]["name"] == "notification_interne"][0]
        agency_params = [p["text"] for p in first_agency_wa["template"]["components"][0]["parameters"]]
        self.assertEqual(len(agency_params), 6)
        self.assertEqual(agency_params[1], "+212612345678")
        self.assertIn("Casablanca", agency_params[4])

        # Idempotent replay MUST NOT re-send Email or WhatsApp
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.captureOnCommitCallbacks(execute=True):
                res_replay = self.client.post("/api/public/demand/", payload, format="json")

        self.assertEqual(res_replay.status_code, 200)
        self.assertTrue(res_replay.json()["idempotent_replay"])
        self.assertEqual(len(resend_calls), 1)
        self.assertEqual(len(wa_calls), 3)

        # Verify promo validation endpoint matches 'Ménage Standard' and 'Ménage Standard — Abonnement'
        r_promo = self.client.post(
            "/api/public/promos/validate/",
            {
                "code": "PROMO10",
                "segment": "particulier",
                "service": "Ménage Standard",
                "city": "Casablanca",
                "booking_mode": "subscription",
            },
            format="json",
        )
        self.assertEqual(r_promo.status_code, 200, r_promo.content)
        self.assertTrue(r_promo.json()["valid"])

    @override_settings(RESEND_API_KEY="re_test_key", D360_API_KEY="d360_test_key")
    def test_remaining_demande_forms_cover_all_fields_and_docx_attachments(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                docx_file = SimpleUploadedFile(
                    "cahier_charges.docx",
                    make_minimal_docx_bytes(),
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
                r_up = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "chantier", "files": [docx_file]},
                    format="multipart",
                )
                self.assertEqual(r_up.status_code, 201, r_up.json())
                docx_att_id = r_up.json()["attachments"][0]["id"]

                png_file = SimpleUploadedFile("sinistre.png", VALID_PNG_BYTES, content_type="image/png")
                r_up_ps = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "post_sinistre", "files": [png_file]},
                    format="multipart",
                )
                self.assertEqual(r_up_ps.status_code, 201, r_up_ps.json())
                ps_att_id = r_up_ps.json()["attachments"][0]["id"]

                resend_calls, wa_calls, fake_urlopen = self._capture_http_dispatcher()

                demande_cases = [
                    (
                        "grand_menage",
                        {
                            "service": "Grand Ménage",
                            "segment": "particulier",
                            "client_nom": "Nadia Alami",
                            "client_phone": "0622334455",
                            "client_ville": "Rabat",
                            "client_quartier": "Agdal",
                            "date_intervention": self.tomorrow,
                            "preference_horaire": "Matin flexible",
                            "frequency": "oneshot",
                            "formulaire_data": {
                                "pricing_engine": "v6_rc3",
                                "mode": "once",
                                "city": "Rabat",
                                "zone_id": "rabat_agdal",
                                "property_type": "Villa",
                                "surface_band": "120-180 m²",
                                "people": 3,
                                "hours": 5,
                                "products": False,
                                "cloths": True,
                                "accepted_scope": True,
                            },
                        },
                        ["120-180 m²", "Villa", "Rabat", "Agdal"],
                    ),
                    (
                        "menage_bureaux",
                        {
                            "service": "Ménage de bureaux",
                            "segment": "entreprise",
                            "audience": "entreprise",
                            "client_nom": "Karim Tazi",
                            "client_entity": "Atlas Tech SARL",
                            "client_phone": "0633445566",
                            "client_email": "karim@atlastech.ma",
                            "client_address": "12 Bd Zerktouni, Casablanca",
                            "client_ville": "Casablanca",
                            "client_quartier": "Gauthier",
                            "date_intervention": self.tomorrow,
                            "frequency": "oneshot",
                            "formulaire_data": {
                                "pricing_engine": "v6_rc3",
                                "tax_mode": "HT",
                                "mode": "once",
                                "city": "Casablanca",
                                "zone_id": "casablanca_gauthier",
                                "people": 5,
                                "hours": 8,
                                "products": True,
                                "surface_m2": 450,
                                "ice": "001234567000089",
                                "notes": "Accès badge à l'accueil",
                            },
                        },
                        ["Atlas Tech SARL", "001234567000089", "450", "TVA 20 %", "Accès badge", "Volume >= 40 h/semaine"],
                    ),
                    (
                        "fin_chantier_b2b",
                        {
                            "service": "Fin de chantier",
                            "segment": "entreprise",
                            "audience": "entreprise",
                            "client_nom": "Youssef Chraibi",
                            "client_entity": "BuildPro Maroc",
                            "client_phone": "0644556677",
                            "client_email": "youssef@buildpro.ma",
                            "client_ville": "Tanger",
                            "date_intervention": self.tomorrow,
                            "is_devis": True,
                            "attachment_ids": [docx_att_id],
                            "formulaire_data": {
                                "service_code": "fin_chantier_b2b",
                                "tax_mode": "HT",
                                "building_type": "Showroom",
                                "surface_m2": 800,
                                "work_nature": "Rénovation lourde",
                                "condition": "Travaux terminés",
                                "glazing": "Grandes vitrines 6m",
                                "organization_mode": "Équipe de nuit",
                                "extras": ["Décapage sol", "Vitrines hauteur"],
                                "access_details": "Monte-charge disponible",
                                "notes": "Livraison urgente",
                            },
                        },
                        ["BuildPro Maroc", "Showroom", "Grandes vitrines 6m", "Décapage sol", "cahier_charges.docx"],
                    ),
                    (
                        "post_sinistre",
                        {
                            "service": "Post-sinistre",
                            "segment": "particulier",
                            "audience": "particulier",
                            "client_nom": "Houda Idrissi",
                            "client_phone": "0655667788",
                            "client_email": "houda@example.com",
                            "client_ville": "Marrakech",
                            "client_quartier": "Guéliz",
                            "is_devis": True,
                            "attachment_ids": [ps_att_id],
                            "formulaire_data": {
                                "service_code": "post_sinistre_b2c",
                                "sinistre_kind": "Dégât des eaux",
                                "safety_label": "Eau et électricité coupées",
                                "property_type": "Appartement",
                                "surface_m2": 95,
                                "description": "Salon et deux chambres touchés",
                                "access_constraints": "3e étage sans ascenseur",
                            },
                        },
                        ["Dégât des eaux", "Eau et électricité coupées", "Salon et deux chambres touchés", "sinistre.png"],
                    ),
                    (
                        "gestion_rh",
                        {
                            "service": "Gestion RH",
                            "segment": "entreprise",
                            "audience": "entreprise",
                            "client_nom": "Meryem Fassi",
                            "client_entity": "Clinique Centrale",
                            "client_phone": "0666778899",
                            "client_email": "rh@clinique.ma",
                            "client_ville": "Casablanca, Rabat",
                            "is_devis": True,
                            "formulaire_data": {
                                "service_code": "gestion_rh",
                                "company": "Clinique Centrale",
                                "sector": "Santé & cliniques",
                                "cities": "Casablanca, Rabat",
                                "agents": "À définir",
                                "sites": 3,
                                "hours": "07h-19h",
                                "notes": "Besoin en remplaçants polyvalents",
                            },
                        },
                        ["Clinique Centrale", "Santé &amp; cliniques", "07h-19h", "remplaçants polyvalents"],
                    ),
                    (
                        "gestion_360",
                        {
                            "service": "Gestion intégrale 360°",
                            "segment": "entreprise",
                            "audience": "entreprise",
                            "client_nom": "Omar Berrada",
                            "client_entity": "Campus Nord",
                            "client_phone": "0677889900",
                            "client_email": "omar@campus.ma",
                            "client_ville": "Kénitra",
                            "is_devis": True,
                            "formulaire_data": {
                                "service_code": "gestion_360",
                                "company": "Campus Nord",
                                "sector": "Éducation",
                                "cities": "Kénitra",
                                "agents": 12,
                                "sites": 2,
                                "surface_m2": 3200,
                                "site_type": "Campus universitaire",
                                "hours": "6j/7",
                            },
                        },
                        ["Campus Nord", "Campus universitaire", "3200", "Éducation"],
                    ),
                ]

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    with self.captureOnCommitCallbacks(execute=True):
                        for label, data, expected_tokens in demande_cases:
                            res = self.client.post("/api/public/demand/", data, format="json")
                            self.assertEqual(res.status_code, 201, f"{label} failed: {res.content}")

                self.assertEqual(len(resend_calls), len(demande_cases))
                for idx, (label, _, expected_tokens) in enumerate(demande_cases):
                    html = resend_calls[idx]["html"]
                    for tok in expected_tokens:
                        self.assertIn(tok, html, f"Token '{tok}' missing in email for {label}")

                # Check real attachments on Fin de chantier B2B (#2) and Post-sinistre (#3)
                fc_email = resend_calls[2]
                self.assertEqual(len(fc_email["attachments"]), 1)
                self.assertEqual(fc_email["attachments"][0]["filename"], "cahier_charges.docx")
                self.assertEqual(fc_email["reply_to"], "youssef@buildpro.ma")
                self.assertEqual(
                    base64.b64decode(fc_email["attachments"][0]["content"]),
                    make_minimal_docx_bytes(),
                )

                ps_email = resend_calls[3]
                self.assertEqual(len(ps_email["attachments"]), 1)
                self.assertEqual(ps_email["attachments"][0]["filename"], "sinistre.png")

                # Check private_attachments metadata exposed read-only without public URL
                demande_fc = Demande.objects.get(client__email="youssef@buildpro.ma")
                ser_data = DemandeSerializer(demande_fc).data
                self.assertEqual(len(ser_data["private_attachments"]), 1)
                self.assertNotIn("url", ser_data["private_attachments"][0])
                self.assertEqual(
                    ser_data["private_attachments"][0]["download_path"],
                    f"/api/attachments/{docx_att_id}/download/",
                )

                self.assertIn("Clinique Centrale", resend_calls[4]["html"])
                self.assertEqual(len(wa_calls), len(demande_cases) * 3)

    @override_settings(RESEND_API_KEY="re_test_key", D360_API_KEY="d360_test_key")
    def test_fin_chantier_particulier_and_oversized_attachment_fallback(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                pdf_file = SimpleUploadedFile("plan_appartement.pdf", VALID_PDF_BYTES, content_type="application/pdf")
                r_up = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "chantier", "files": [pdf_file]},
                    format="multipart",
                )
                self.assertEqual(r_up.status_code, 201)
                pdf_att_id = r_up.json()["attachments"][0]["id"]

                resend_calls, wa_calls, fake_urlopen = self._capture_http_dispatcher()
                payload = {
                    "service": "Ménage Fin de chantier",
                    "segment": "particulier",
                    "audience": "particulier",
                    "client_nom": "Samira Kabbaj",
                    "client_phone": "0611112233",
                    "client_whatsapp": "0611112233",
                    "client_ville": "Casablanca",
                    "client_quartier": "Anfa",
                    "date_intervention": self.tomorrow,
                    "frequency": "oneshot",
                    "is_devis": True,
                    "attachment_ids": [pdf_att_id],
                    "formulaire_data": {
                        "pricing_engine": "v6_rc3",
                        "is_devis": True,
                        "property_type": "Appartement",
                        "surface_m2": "140",
                        "work_type": "Peinture et parquet",
                        "dirtiness_level": "heavy",
                        "special_works": ["Décapage vitres", "Évacuation cartons"],
                        "notes": "Clés chez le gardien",
                    },
                }

                # Simuler un plafond pièce jointe très bas pour tester le repli sans crash ni perte de lien
                with patch("demandes.email_notifications.MAX_RESEND_ATTACHMENTS_RAW_BYTES", 5):
                    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                        with self.captureOnCommitCallbacks(execute=True):
                            res = self.client.post("/api/public/demand/", payload, format="json")

                self.assertEqual(res.status_code, 201)
                self.assertEqual(len(resend_calls), 1)
                email = resend_calls[0]
                self.assertNotIn("attachments", email)
                self.assertIn("plan_appartement.pdf", email["html"])
                self.assertIn(f"/api/attachments/{pdf_att_id}/download/", email["html"])
                self.assertIn("Peinture et parquet", email["html"])
                self.assertIn("Très sale", email["html"])
                self.assertIn("Clés chez le gardien", email["html"])
                self.assertEqual(len(wa_calls), 3)

    @override_settings(RESEND_API_KEY="re_test_key", D360_API_KEY="d360_test_key")
    def test_all_contact_lead_forms_send_resend_with_cv_and_no_whatsapp(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                cv_file = SimpleUploadedFile("cv_khadija.pdf", VALID_PDF_BYTES, content_type="application/pdf")
                r_up = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "recrutement", "files": [cv_file]},
                    format="multipart",
                )
                self.assertEqual(r_up.status_code, 201)
                cv_att_id = r_up.json()["attachments"][0]["id"]

                resend_calls, wa_calls, fake_urlopen = self._capture_http_dispatcher()
                leads = [
                    {
                        "segment": "entreprise",
                        "channel": "airbnb_form",
                        "entity_name": "Atlas Conciergerie",
                        "contact_name": "Hicham",
                        "phone": "0611223344",
                        "email": "hicham@conciergerie.ma",
                        "city": "Casablanca, Marrakech",
                        "service": "Ménage Airbnb",
                        "notes": "Profil : Conciergerie (3+ biens)\nNombre de logements : 8\nRotations mensuelles estimées : 32",
                        "source_page": "/services/menage-airbnb",
                    },
                    {
                        "segment": "entreprise",
                        "channel": "contact_form",
                        "entity_name": "LogisPro",
                        "contact_name": "Sanaa",
                        "phone": "0622334455",
                        "email": "sanaa@logispro.ma",
                        "city": "Tanger, Kénitra",
                        "service": "Gestion 360°",
                        "notes": "Secteur : Logistique\nMode de contact souhaité : whatsapp",
                        "source_page": "/entreprise",
                    },
                    {
                        "segment": "sav",
                        "channel": "sav_form",
                        "entity_name": "SAV — Rachid",
                        "contact_name": "Rachid",
                        "phone": "0633445566",
                        "email": "rachid@example.com",
                        "city": "Rabat",
                        "service": "Modifier une prestation",
                        "booking_reference": "CMD-4088",
                        "notes": "Décaler le passage de mardi à mercredi",
                        "source_page": "/contact",
                    },
                    {
                        "segment": "candidat",
                        "channel": "recruitment_form",
                        "entity_name": "Khadija El Amrani",
                        "contact_name": "Khadija El Amrani",
                        "phone": "0644556677",
                        "city": "Casablanca",
                        "service": "Femme de ménage",
                        "notes": "Langue du formulaire : الدارجة (Darija)\nQuartier : Hay Hassani",
                        "attachment_ids": [cv_att_id],
                        "source_page": "/espace-employe",
                    },
                ]

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    with self.captureOnCommitCallbacks(execute=True):
                        for item in leads:
                            res = self.client.post("/api/public/leads/", item, format="json")
                            self.assertEqual(res.status_code, 201, res.content)

                self.assertEqual(len(resend_calls), 4)
                self.assertEqual(len(wa_calls), 0)  # Aucun WhatsApp sur ContactLead / SAV / Recrutement

                self.assertIn("Atlas Conciergerie", resend_calls[0]["html"])
                self.assertIn("LogisPro", resend_calls[1]["html"])
                self.assertIn("CMD-4088", resend_calls[2]["html"])
                self.assertIn("Décaler le passage de mardi à mercredi", resend_calls[2]["html"])

                rec_email = resend_calls[3]
                self.assertIn("Hay Hassani", rec_email["html"])
                self.assertEqual(len(rec_email["attachments"]), 1)
                self.assertEqual(rec_email["attachments"][0]["filename"], "cv_khadija.pdf")
                self.assertEqual(
                    base64.b64decode(rec_email["attachments"][0]["content"]),
                    VALID_PDF_BYTES,
                )

                rec_lead = ContactLead.objects.get(entity_name="Khadija El Amrani")
                ser_lead = ContactLeadSerializer(rec_lead).data
                self.assertEqual(len(ser_lead["private_attachments"]), 1)
                self.assertNotIn("url", ser_lead["private_attachments"][0])

    @override_settings(RESEND_API_KEY="re_test_key", D360_API_KEY="d360_test_key")
    def test_provider_errors_never_block_http_201_and_fallback_wa_numbers_work(self):
        # Vider whatsapp_notification_numbers pour tester le repli sur les 4 numéros historiques
        self.config.whatsapp_notification_numbers = []
        self.config.save(update_fields=["whatsapp_notification_numbers"])

        from demandes.utils.whatsapp_notifications import DEFAULT_AGENCY_WHATSAPP_NUMBERS, get_agency_whatsapp_recipients

        self.assertEqual(get_agency_whatsapp_recipients(), DEFAULT_AGENCY_WHATSAPP_NUMBERS)

        def always_fail(req, timeout=15):
            raise OSError("Simulated upstream network failure")

        payload = {
            "service": "Gestion RH",
            "segment": "entreprise",
            "client_nom": "Test Résilience",
            "client_entity": "Résilience SA",
            "client_phone": "0612345678",
            "client_ville": "Casablanca",
            "is_devis": True,
            "formulaire_data": {"company": "Résilience SA", "sector": "IT"},
        }
        with patch("urllib.request.urlopen", side_effect=always_fail):
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.post("/api/public/demand/", payload, format="json")

        self.assertEqual(res.status_code, 201)
        self.assertTrue(Demande.objects.filter(pk=res.json()["id"]).exists())

    def test_cors_preflight_allows_idempotency_key_header_for_public_forms(self):
        for origin in ("http://localhost:3000", "https://testsiteweb.agencemenage.ma", "https://www.agencemenage.ma"):
            for endpoint in ("/api/public/demand/", "/api/public/leads/"):
                res = self.client.options(
                    endpoint,
                    HTTP_ORIGIN=origin,
                    HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
                    HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type,idempotency-key",
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(
                    res.headers.get("Access-Control-Allow-Origin"),
                    origin,
                    f"CORS preflight did not allow origin {origin} on {endpoint}",
                )
                allowed = res.headers.get("Access-Control-Allow-Headers", "").lower()
                self.assertIn("idempotency-key", allowed, f"CORS preflight blocked Idempotency-Key on {endpoint}: {allowed}")
