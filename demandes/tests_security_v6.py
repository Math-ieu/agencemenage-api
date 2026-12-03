import io
import logging
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import RolePermission
from clients.models import Client
from config.logging_filters import SecretRedactionFilter, redact_secrets
from demandes.models import AppNotification, ContactLead, Demande, PrivateAttachment
from demandes.upload_security import EICAR_SIGNATURE
from demandes.validators_v6 import normalize_and_validate_phone
from site_settings.models import SiteConfig

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class Step2SecurityIdempotencyRoutingTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.today = timezone.localdate()
        self.tomorrow = (self.today + timedelta(days=1)).isoformat()

        user_model = get_user_model()
        self.admin_user = user_model.objects.create_user(
            username="admin_sec",
            email="admin_sec@agencemenage.ma",
            password="StrongPassword123!",
            role="admin",
            is_staff=True,
            is_superuser=True,
        )
        self.commercial_user = user_model.objects.create_user(
            username="comm_sec",
            email="comm_sec@agencemenage.ma",
            password="StrongPassword123!",
            role="commercial",
        )
        RolePermission.objects.update_or_create(
            role="commercial",
            defaults={"permissions": ["consulter_demandes", "traiter_demandes_affectees", "creer_demande"]},
        )
        self.runner_user = user_model.objects.create_user(
            username="runner_sec",
            email="runner_sec@agencemenage.ma",
            password="StrongPassword123!",
            role="runner",
        )

    # ------------------------------------------------------------------
    # 2.1 Normalisation téléphone (chiffres arabes + international) & Idempotence
    # ------------------------------------------------------------------
    def test_phone_normalization_arabic_digits_and_international(self):
        self.assertEqual(normalize_and_validate_phone("06 64 22 67 90"), "+212664226790")
        self.assertEqual(normalize_and_validate_phone("٠٦٦٤٢٢٦٧٩٠"), "+212664226790")
        self.assertEqual(normalize_and_validate_phone("+33 6 12 34 56 78"), "+33612345678")
        self.assertEqual(normalize_and_validate_phone("0034 612 345 678"), "+34612345678")

        for bad in ("abc", "1234", "+212664abc790", ""):
            with self.assertRaises(ValueError):
                normalize_and_validate_phone(bad)

        # Rejet "abc" sur l'API publique
        resp_bad = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage standard",
                "frequency": "oneshot",
                "date_intervention": self.tomorrow,
                "client_nom": "Test",
                "client_phone": "abc",
                "formulaire_data": {},
            },
            format="json",
        )
        self.assertEqual(resp_bad.status_code, 400)
        self.assertIn("client_phone", resp_bad.json())

    def test_atomic_idempotency_demande_and_lead(self):
        # 1. Demande avec Idempotency-Key -> 1er envoi 201, 2e envoi 200 même ID sans doublon
        payload = {
            "service": "Ménage standard",
            "frequency": "oneshot",
            "date_intervention": self.tomorrow,
            "prix": 240,
            "client_nom": "Idem Test",
            "client_phone": "٠٦١١٢٢٣٣٤٤",
            "client_ville": "Casablanca",
            "client_quartier": "Maârif",
            "formulaire_data": {
                "pricing_engine": "v6_rc3",
                "people": 1,
                "hours": 4,
                "zone_id": "Maârif",
            },
        }
        headers = {"HTTP_IDEMPOTENCY_KEY": "booking-key-2026-0001"}
        r1 = self.client.post("/api/public/demandes/", payload, format="json", **headers)
        self.assertEqual(r1.status_code, 201, r1.json())
        self.assertFalse(r1.json()["idempotent_replay"])

        r2 = self.client.post("/api/public/demandes/", payload, format="json", **headers)
        self.assertEqual(r2.status_code, 200, r2.json())
        self.assertTrue(r2.json()["idempotent_replay"])
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(Demande.objects.count(), 1)
        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(Client.objects.get().phone, "+212611223344")

        # 2. Lead avec idempotency_key -> même garantie
        lead_payload = {
            "segment": "entreprise",
            "channel": "b2b_quote_modal",
            "entity_name": "Idem Corp",
            "phone": "+33 6 99 88 77 66",
            "city": "Rabat",
            "service": "Gestion RH",
            "idempotency_key": "lead-key-2026-0001",
        }
        lr1 = self.client.post("/api/public/leads/", lead_payload, format="json")
        self.assertEqual(lr1.status_code, 201)
        self.assertTrue(lr1.json()["is_commercial_lead"])
        lr2 = self.client.post("/api/public/leads/", lead_payload, format="json")
        self.assertEqual(lr2.status_code, 200)
        self.assertTrue(lr2.json()["idempotent_replay"])
        self.assertEqual(lr1.json()["id"], lr2.json()["id"])
        self.assertEqual(ContactLead.objects.count(), 1)

    # ------------------------------------------------------------------
    # 2.2 Routage CRM strict B2C / B2B / SAV / Recrutement
    # ------------------------------------------------------------------
    def test_post_sinistre_routes_on_real_audience_and_blocks_candidat_on_demandes(self):
        # Post-sinistre soumis depuis page particuliers mais avec audience="entreprise" -> segment=entreprise
        r_b2b = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage post-sinistre",
                "audience": "entreprise",
                "client_nom": "Entrepôt Nord",
                "client_phone": "0661223344",
                "client_ville": "Casablanca",
                "formulaire_data": {
                    "source_page": "/services/particulier/menage-post-sinistre",
                    "audience": "entreprise",
                },
            },
            format="json",
        )
        self.assertEqual(r_b2b.status_code, 201, r_b2b.json())
        d = Demande.objects.get(pk=r_b2b.json()["id"])
        self.assertEqual(d.segment, Demande.ENTREPRISE)
        self.assertTrue(d.is_devis)
        self.assertIsNone(d.prix)
        self.assertEqual(d.formulaire_data["source_page"], "/services/particulier/menage-post-sinistre")

        # Candidat envoyé sur /api/public/demandes/ -> bloqué 400
        r_cand = self.client.post(
            "/api/public/demandes/",
            {
                "service": "Ménage standard",
                "audience": "candidat",
                "client_nom": "Candidat Test",
                "client_phone": "0661223399",
            },
            format="json",
        )
        self.assertEqual(r_cand.status_code, 400)

    def test_candidat_and_sav_leads_cannot_convert_to_commercial_demande(self):
        # 1. Candidature recrutement
        r_job = self.client.post(
            "/api/public/leads/",
            {
                "segment": "job",
                "channel": "recruitment_form",
                "entity_name": "Khadija El Amrani",
                "phone": "0663112233",
                "city": "Casablanca",
                "service": "Femme de ménage",
            },
            format="json",
        )
        self.assertEqual(r_job.status_code, 201, r_job.json())
        self.assertFalse(r_job.json()["is_commercial_lead"])
        job_id = r_job.json()["id"]

        # 2. Demande SAV avec référence de réservation
        r_sav = self.client.post(
            "/api/public/leads/",
            {
                "segment": "existing",
                "channel": "sav_form",
                "entity_name": "Nadia Benali",
                "phone": "0663445566",
                "booking_reference": "DEV-2026-0042",
                "notes": "Question sur le prochain passage",
            },
            format="json",
        )
        self.assertEqual(r_sav.status_code, 201, r_sav.json())
        self.assertFalse(r_sav.json()["is_commercial_lead"])
        sav_id = r_sav.json()["id"]
        self.assertEqual(ContactLead.objects.get(pk=sav_id).booking_reference, "DEV-2026-0042")

        # Notifications séparées (pas vers les commerciaux)
        rh_notif = AppNotification.objects.filter(lien_url="/leads?channel=recruitment_form").first()
        self.assertIsNotNone(rh_notif)
        self.assertNotIn("commercial", rh_notif.target_roles)

        # Tentative de conversion commerciale par admin -> bloquée 400 pour candidat et SAV
        self.client.force_authenticate(user=self.admin_user)
        conv_job = self.client.post(f"/api/leads/{job_id}/convert/", {}, format="json")
        self.assertEqual(conv_job.status_code, 400)
        conv_sav = self.client.post(f"/api/leads/{sav_id}/convert/", {}, format="json")
        self.assertEqual(conv_sav.status_code, 400)
        self.assertEqual(Demande.objects.count(), 0)

    # ------------------------------------------------------------------
    # 2.3 Sécurisation des pièces jointes privées (MIME, antivirus, RBAC, purge)
    # ------------------------------------------------------------------
    def test_private_attachment_security_mime_antivirus_rbac_and_purge(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                # 1. Rejet MIME frauduleux (HTML renommé en .jpg)
                fake_jpg = SimpleUploadedFile("malicious.jpg", b"<html><script>alert(1)</script></html>", content_type="image/jpeg")
                r_fake = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "chantier", "file": fake_jpg},
                    format="multipart",
                )
                self.assertEqual(r_fake.status_code, 400)

                # 2. Rejet antivirus (signature EICAR dans un PDF factice)
                eicar_pdf = SimpleUploadedFile("virus.pdf", b"%PDF-1.4\n" + EICAR_SIGNATURE, content_type="application/pdf")
                r_virus = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "recrutement", "file": eicar_pdf},
                    format="multipart",
                )
                self.assertEqual(r_virus.status_code, 400)

                # 3. Rejet dépassement nombre max (> 1 CV sur recrutement)
                cv1 = SimpleUploadedFile("cv1.pdf", VALID_PDF_BYTES, content_type="application/pdf")
                cv2 = SimpleUploadedFile("cv2.pdf", VALID_PDF_BYTES, content_type="application/pdf")
                r_too_many = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "recrutement", "files": [cv1, cv2]},
                    format="multipart",
                )
                self.assertEqual(r_too_many.status_code, 400)

                # 4. Upload légitime (vrai PNG sur chantier) -> 201 sans URL publique
                good_png = SimpleUploadedFile("photo_chantier.png", VALID_PNG_BYTES, content_type="image/png")
                r_ok = self.client.post(
                    "/api/public/attachments/",
                    {"form_type": "chantier", "file": good_png},
                    format="multipart",
                )
                self.assertEqual(r_ok.status_code, 201, r_ok.json())
                att_info = r_ok.json()["attachments"][0]
                self.assertNotIn("url", att_info)
                att_id = att_info["id"]
                att_obj = PrivateAttachment.objects.get(pk=att_id)
                self.assertTrue(att_obj.storage_path.startswith("private_uploads/chantier/"))

                # 5. Accès anonyme bloqué (401) tant sur l'endpoint download que sur /api/media/private_uploads/...
                self.assertEqual(self.client.get(f"/api/attachments/{att_id}/download/").status_code, 401)
                self.assertEqual(self.client.get(f"/api/media/{att_obj.storage_path}").status_code, 401)

                # 6. Accès par rôle Airbnb-only (runner) bloqué (403)
                self.client.force_authenticate(user=self.runner_user)
                self.assertEqual(self.client.get(f"/api/attachments/{att_id}/download/").status_code, 403)

                # 7. Accès par commercial autorisé -> 200 + headers sécurisés
                self.client.force_authenticate(user=self.commercial_user)
                r_dl = self.client.get(f"/api/attachments/{att_id}/download/")
                self.assertEqual(r_dl.status_code, 200)
                self.assertEqual(r_dl["Cache-Control"], "private, no-store")
                self.assertEqual(r_dl["X-Content-Type-Options"], "nosniff")
                self.assertIn("attachment;", r_dl["Content-Disposition"])
                r_dl.close()

                # 8. Expiration + commande purge_expired_attachments
                att_obj.expires_at = timezone.now() - timedelta(days=1)
                att_obj.save(update_fields=["expires_at"])
                self.assertEqual(self.client.get(f"/api/attachments/{att_id}/download/").status_code, 410)

                call_command("purge_expired_attachments", stdout=io.StringIO())
                self.assertFalse(PrivateAttachment.objects.filter(pk=att_id).exists())
                self.assertFalse(default_storage.exists(att_obj.storage_path))

    # ------------------------------------------------------------------
    # 2.4 Masquage des secrets dans les logs & test sauvegarde/restauration
    # ------------------------------------------------------------------
    def test_secret_redaction_and_backup_restore_cycle(self):
        raw = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig password=SuperSecret123 api_key=sk_live_999"
        redacted = redact_secrets(raw)
        self.assertNotIn("SuperSecret123", redacted)
        self.assertNotIn("sk_live_999", redacted)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", redacted)

        flt = SecretRedactionFilter()
        rec = logging.LogRecord("test", logging.INFO, __file__, 1, "token=%s", ("my_secret_token",), None)
        flt.filter(rec)
        self.assertNotIn("my_secret_token", rec.getMessage())
        self.assertIn("[MASQUE]", rec.getMessage())

        # Test sauvegarde (dumpdata) -> suppression -> restauration (loaddata) sur ContactLead & SiteConfig
        SiteConfig.objects.create(phone_mobile_1="06 64 22 67 90")
        lead = ContactLead.objects.create(
            entity_name="Backup Restore SARL",
            phone="+212661998877",
            city="Casablanca",
            service="Gestion 360°",
        )
        with tempfile.NamedTemporaryFile(mode="w+", suffix=".json", delete=True) as dump_file:
            call_command("dumpdata", "demandes.ContactLead", "site_settings.SiteConfig", stdout=dump_file)
            dump_file.flush()
            lead_id = lead.id
            ContactLead.objects.all().delete()
            SiteConfig.objects.all().delete()
            self.assertEqual(ContactLead.objects.count(), 0)

            call_command("loaddata", dump_file.name, stdout=io.StringIO())
            restored = ContactLead.objects.get(pk=lead_id)
            self.assertEqual(restored.entity_name, "Backup Restore SARL")
            self.assertEqual(SiteConfig.objects.count(), 1)
