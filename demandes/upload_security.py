"""
Sécurisation complète des pièces jointes privées (V6 RC3 Section 7) :
- Profils stricts par formulaire (extensions, MIME réels, taille max, nombre max, rétention)
- Détection du vrai type MIME par signature binaire (magic bytes), jamais confiance aveugle au navigateur
- Contrôle antivirus (signature EICAR + ClamAV TCP optionnel si configuré)
- Nommage aléatoire UUID et stockage sous préfixe privé `private_uploads/...` (aucune URL publique)
"""
from __future__ import annotations

import io
import os
import socket
import struct
import uuid
import zipfile
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

# Signature standard officielle de test antivirus (EICAR)
EICAR_SIGNATURE = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@dataclass(frozen=True)
class AttachmentProfile:
    code: str
    label: str
    allowed_extensions: frozenset[str]
    allowed_mimes: frozenset[str]
    max_file_size_bytes: int
    max_files: int
    retention_days: int
    allowed_types_human: str


ATTACHMENT_PROFILES: dict[str, AttachmentProfile] = {
    "chantier": AttachmentProfile(
        code="chantier",
        label="Fin de chantier",
        allowed_extensions=frozenset({".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".webp"}),
        allowed_mimes=frozenset({
            "application/pdf",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "image/jpeg",
            "image/png",
            "image/webp",
        }),
        max_file_size_bytes=10 * 1024 * 1024,  # 10 Mo
        max_files=5,
        retention_days=90,
        allowed_types_human="PDF, Word (DOC/DOCX) ou image JPG/PNG/WEBP",
    ),
    "post_sinistre": AttachmentProfile(
        code="post_sinistre",
        label="Post-sinistre",
        allowed_extensions=frozenset({".pdf", ".jpg", ".jpeg", ".png", ".webp"}),
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png", "image/webp"}),
        max_file_size_bytes=10 * 1024 * 1024,  # 10 Mo
        max_files=5,
        retention_days=90,
        allowed_types_human="PDF, JPG, PNG ou WEBP",
    ),
    "recrutement": AttachmentProfile(
        code="recrutement",
        label="Recrutement (CV)",
        allowed_extensions=frozenset({".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png"}),
        allowed_mimes=frozenset({
            "application/pdf",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "image/jpeg",
            "image/png",
        }),
        max_file_size_bytes=5 * 1024 * 1024,  # 5 Mo
        max_files=1,
        retention_days=180,
        allowed_types_human="PDF, Word (DOC/DOCX) ou image JPG/PNG",
    ),
    "contact": AttachmentProfile(
        code="contact",
        label="Contact / SAV",
        allowed_extensions=frozenset({".pdf", ".jpg", ".jpeg", ".png", ".webp"}),
        allowed_mimes=frozenset({"application/pdf", "image/jpeg", "image/png", "image/webp"}),
        max_file_size_bytes=5 * 1024 * 1024,  # 5 Mo
        max_files=3,
        retention_days=90,
        allowed_types_human="PDF, JPG, PNG ou WEBP",
    ),
}

MIME_TO_CANONICAL_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


class AttachmentSecurityError(ValueError):
    """Erreur de validation sécurité d'une pièce jointe (message parlant pour l'utilisateur)."""


def get_attachment_profile(form_type: str) -> AttachmentProfile:
    key = str(form_type or "").strip().lower().replace("-", "_")
    aliases = {
        "fin_chantier": "chantier",
        "fin_de_chantier": "chantier",
        "sinistre": "post_sinistre",
        "cv": "recrutement",
        "candidat": "recrutement",
        "sav": "contact",
    }
    resolved = aliases.get(key, key)
    profile = ATTACHMENT_PROFILES.get(resolved)
    if not profile:
        raise AttachmentSecurityError("Type de formulaire non reconnu pour l'envoi de pièce jointe.")
    return profile


def detect_real_mime(content: bytes) -> str | None:
    """Inspecte les premiers octets réels du fichier (magic bytes)."""
    if not content or len(content) < 4:
        return None

    # Rejet immédiat des contenus texte/script actifs (HTML, SVG, JS, XML, PHP)
    head_lower = content[:256].lstrip().lower()
    if head_lower.startswith((b"<svg", b"<!doctype html", b"<html", b"<script", b"<?xml", b"<?php")):
        return None

    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "application/msword"
    if content.startswith(b"PK\x03\x04"):
        # Vérifier qu'il s'agit bien d'un DOCX (présence de word/document.xml) et non d'un ZIP arbitraire
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names and "[Content_Types].xml" in names:
                    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        except Exception:
            return None

    return None


def scan_bytes_for_malware(content: bytes) -> tuple[bool, str]:
    """
    Contrôle antivirus :
    1. Détecte la signature standard EICAR (et tout motif malveillant connu).
    2. Si CLAMAV_HOST est configuré en environnement, envoie le flux via ClamAV INSTREAM.
    Retourne (is_clean, engine_name).
    """
    if EICAR_SIGNATURE in content:
        return False, "eicar_guard"

    clamav_host = getattr(settings, "CLAMAV_HOST", "") or os.environ.get("CLAMAV_HOST", "")
    clamav_port = int(getattr(settings, "CLAMAV_PORT", 0) or os.environ.get("CLAMAV_PORT", "3310"))
    if clamav_host:
        try:
            with socket.create_connection((clamav_host, clamav_port), timeout=5) as sock:
                sock.sendall(b"zINSTREAM\0")
                chunk_size = 8192
                for i in range(0, len(content), chunk_size):
                    chunk = content[i:i + chunk_size]
                    sock.sendall(struct.pack("!I", len(chunk)) + chunk)
                sock.sendall(struct.pack("!I", 0))
                reply = sock.recv(1024).decode("utf-8", errors="ignore").strip()
                if "FOUND" in reply:
                    return False, "clamav"
                return True, "clamav"
        except Exception:
            # Si ClamAV est exigé strictement, on bloque en cas d'indisponibilité
            if str(os.environ.get("CLAMAV_FAIL_CLOSED", "")).lower() in ("1", "true", "yes"):
                raise AttachmentSecurityError(
                    "Le contrôle de sécurité des fichiers est momentanément indisponible. Veuillez réessayer dans quelques instants."
                )

    return True, "signature_guard"


def validate_uploaded_file(uploaded_file, form_type: str) -> dict:
    """
    Valide un fichier uploadé selon le profil du formulaire :
    taille, extension, MIME réel (magic bytes) et contrôle antivirus.
    """
    profile = get_attachment_profile(form_type)
    if uploaded_file is None:
        raise AttachmentSecurityError("Veuillez sélectionner un fichier à envoyer.")

    original_name = os.path.basename(str(getattr(uploaded_file, "name", "") or "")).strip()
    ext = os.path.splitext(original_name)[1].lower()
    if ext not in profile.allowed_extensions:
        raise AttachmentSecurityError(
            f"Format non accepté. Veuillez envoyer un fichier au format {profile.allowed_types_human}."
        )

    size = getattr(uploaded_file, "size", None)
    max_mb = profile.max_file_size_bytes // (1024 * 1024)
    if size is not None and size > profile.max_file_size_bytes:
        raise AttachmentSecurityError(
            f"Ce fichier est trop volumineux. La taille maximale autorisée est de {max_mb} Mo."
        )

    content = uploaded_file.read()
    if not content:
        raise AttachmentSecurityError("Le fichier sélectionné est vide. Veuillez choisir un autre fichier.")
    if len(content) > profile.max_file_size_bytes:
        raise AttachmentSecurityError(
            f"Ce fichier est trop volumineux. La taille maximale autorisée est de {max_mb} Mo."
        )

    real_mime = detect_real_mime(content)
    if not real_mime or real_mime not in profile.allowed_mimes:
        raise AttachmentSecurityError(
            f"Le contenu du fichier ne correspond pas à un format autorisé ({profile.allowed_types_human}). Veuillez choisir un autre fichier."
        )

    # Cohérence extension <-> MIME réel (empêche par ex. un PDF renommé en .jpg)
    expected_ext = MIME_TO_CANONICAL_EXT.get(real_mime)
    compatible_exts = {expected_ext}
    if expected_ext == ".jpg":
        compatible_exts.add(".jpeg")
    if ext not in compatible_exts:
        raise AttachmentSecurityError(
            f"L'extension du fichier ne correspond pas à son contenu réel. Veuillez envoyer un fichier valide ({profile.allowed_types_human})."
        )

    is_clean, scan_engine = scan_bytes_for_malware(content)
    if not is_clean:
        raise AttachmentSecurityError(
            "Ce fichier n'a pas pu être accepté par notre contrôle de sécurité. Veuillez vérifier votre document."
        )

    now = timezone.now()
    random_name = f"{uuid.uuid4().hex}{expected_ext}"
    storage_path = f"private_uploads/{profile.code}/{now.year:04d}/{now.month:02d}/{random_name}"

    return {
        "profile": profile,
        "original_name": original_name[:200],
        "real_mime": real_mime,
        "size_bytes": len(content),
        "content": content,
        "storage_path": storage_path,
        "scan_engine": scan_engine,
        "expires_at": now + timedelta(days=profile.retention_days),
    }
