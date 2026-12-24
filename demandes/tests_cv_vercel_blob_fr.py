"""
Tests unitaires — Stockage privé dédié CV en France (Vercel Blob cdg1)
et suppression des pièces jointes CV dans les e-mails Resend.
"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from config.storage_backends import (
    STORAGE_BACKEND_DEFAULT,
    STORAGE_BACKEND_VERCEL_BLOB_FR,
    VercelPrivateBlobStorage,
    resolve_upload_storage_for_form_type,
)
from demandes.email_notifications import build_contact_lead_agency_email_job
from demandes.models import ContactLead, PrivateAttachment

User = get_user_model()

VALID_PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [] /Count 0 >> endobj\n%%EOF\n"
)


class _InMemoryPrivateBlobStorage:
    """Stub en mémoire simulant VercelPrivateBlobStorage (access='private')."""

    def __init__(self):
        self.files: dict[str, bytes] = {}

    def save(self, name: str, content) -> str:
        clean = name.replace("\\", "/").lstrip("/")
        data = content.read()
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.files[clean] = data
        return clean

    def exists(self, name: str) -> bool:
        return name.replace("\\", "/").lstrip("/") in self.files

    def open(self, name: str, mode: str = "rb"):
        clean = name.replace("\\", "/").lstrip("/")
        return ContentFile(self.files[clean], name=clean)

    def delete(self, name: str) -> None:
        self.files.pop(name.replace("\\", "/").lstrip("/"), None)


class VercelPrivateBlobStorageUnitTests(TestCase):
    def test_storage_calls_vercel_blob_with_private_access_and_blocks_public_url(self):
        fake_token = "vercel_blob_rw_storetest12345_secretvalue999"
        storage = VercelPrivateBlobStorage(token=fake_token)

        with self.assertRaises(NotImplementedError):
            storage.url("private_uploads/recrutement/test.pdf")

        with (
            patch("vercel.blob.sync.put_blob") as mock_put,
            patch("vercel.blob.sync.get_blob") as mock_get,
            patch("vercel.blob.sync.head_blob") as mock_head,
            patch("vercel.blob.sync.delete_blob") as mock_delete,
        ):
            mock_put.return_value = SimpleNamespace(pathname="private_uploads/recrutement/cv.pdf")
            mock_get.return_value = SimpleNamespace(body=VALID_PDF_BYTES)
            mock_head.return_value = SimpleNamespace(size=len(VALID_PDF_BYTES))

            f = ContentFile(VALID_PDF_BYTES, name="cv.pdf")
            f.content_type = "application/pdf"
            saved = storage.save("private_uploads/recrutement/cv.pdf", f)
            self.assertEqual(saved, "private_uploads/recrutement/cv.pdf")
            mock_put.assert_called_once()
            _, kwargs = mock_put.call_args
            self.assertEqual(kwargs["access"], "private")
            self.assertFalse(kwargs["add_random_suffix"])
            self.assertFalse(kwargs["allow_overwrite"])
            self.assertEqual(kwargs["content_type"], "application/pdf")

            self.assertTrue(storage.exists(saved))
            mock_head.assert_called_once_with(saved)

            with storage.open(saved, "rb") as fh:
                self.assertEqual(fh.read(), VALID_PDF_BYTES)
            mock_get.assert_called_once_with(saved, access="private")

            storage.delete(saved)
            mock_delete.assert_called_once_with(saved)


class CVRoutingAndEmailPolicyTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin-cv-test@example.invalid",
            password="TestPassword123!",
            role="admin",
            first_name="Admin",
            last_name="Test",
            is_staff=True,
        )
        self.client_api = APIClient()

    @override_settings(CV_BLOB_READ_WRITE_TOKEN="vercel_blob_rw_storetest12345_secretvalue999")
    def test_recrutement_upload_download_email_and_purge_use_private_cv_store(self):
        mem_cv_store = _InMemoryPrivateBlobStorage()

        with patch("config.storage_backends.storages", {"private_cv": mem_cv_store}):
            # 1. Routing : recrutement -> vercel_blob_cdg1 ; chantier -> default
            backend_rh, storage_rh = resolve_upload_storage_for_form_type("recrutement")
            self.assertEqual(backend_rh, STORAGE_BACKEND_VERCEL_BLOB_FR)
            self.assertIs(storage_rh, mem_cv_store)

            backend_ch, _ = resolve_upload_storage_for_form_type("chantier")
            self.assertEqual(backend_ch, STORAGE_BACKEND_DEFAULT)

            # 2. Upload public d'un CV recrutement
            uploaded = SimpleUploadedFile("cv_test.pdf", VALID_PDF_BYTES, content_type="application/pdf")
            res = self.client_api.post(
                "/api/public/attachments/",
                {"form_type": "recrutement", "file": uploaded},
                format="multipart",
            )
            self.assertEqual(res.status_code, 201, res.content)
            att_id = res.json()["attachments"][0]["id"]
            att = PrivateAttachment.objects.get(id=att_id)
            self.assertEqual(att.storage_backend, STORAGE_BACKEND_VERCEL_BLOB_FR)
            self.assertTrue(mem_cv_store.exists(att.storage_path))

            # 3. Téléchargement anonyme refusé (401), admin autorisé (200) depuis private_cv
            res_anon = self.client_api.get(f"/api/attachments/{att.id}/download/")
            self.assertEqual(res_anon.status_code, 401)

            self.client_api.force_authenticate(user=self.admin)
            res_ok = self.client_api.get(f"/api/attachments/{att.id}/download/")
            self.assertEqual(res_ok.status_code, 200)
            body = b"".join(res_ok.streaming_content)
            self.assertEqual(body, VALID_PDF_BYTES)

            # 4. E-mail Resend recrutement : 0 pièce jointe Base64 (lien CRM uniquement)
            lead = ContactLead.objects.create(
                channel="recruitment_form",
                segment=ContactLead.CANDIDAT,
                entity_name="Candidat Test",
                phone="+212600000099",
                email="candidat-test@example.invalid",
                city="Casablanca",
                service="Recrutement",
            )
            att.contact_lead = lead
            att.save(update_fields=["contact_lead"])

            job = build_contact_lead_agency_email_job(lead.pk)
            self.assertEqual(job["attachments"], [])
            self.assertIn(f"/attachments/{att.id}", job["html_content"])
            self.assertNotIn(f"/api/attachments/{att.id}/download/", job["html_content"])
            # Aucun détail technique (lieu de stockage, MIME brut, jargon interne) dans le mail
            self.assertNotIn("Paris / France", job["html_content"])
            self.assertNotIn("application/pdf", job["html_content"])
            self.assertNotIn("stocké", job["html_content"])
            self.assertNotIn("V6 RC3", job["html_content"])

            # 5. Purge expirée supprime bien le blob sur private_cv
            PrivateAttachment.objects.filter(pk=att.pk).update(
                expires_at=timezone.now() - timedelta(days=1)
            )
            call_command("purge_expired_attachments")
            self.assertFalse(PrivateAttachment.objects.filter(pk=att.pk).exists())
            self.assertFalse(mem_cv_store.exists(att.storage_path))
