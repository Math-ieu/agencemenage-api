import mimetypes
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import Storage, default_storage, storages
from django.utils.deconstruct import deconstructible
from storages.backends.s3boto3 import S3Boto3Storage

STORAGE_BACKEND_DEFAULT = "default"
STORAGE_BACKEND_VERCEL_BLOB_FR = "vercel_blob_cdg1"


class ProxyS3Boto3Storage(S3Boto3Storage):
    """
    Custom S3 storage backend that generates URLs pointing to our API proxy
    instead of directly to the S3 bucket.
    
    URL pattern: /api/media/path/to/file
    """
    
    def _clean_name(self, name):
        """
        Normalize the name for S3 storage.
        """
        return name.replace('\\', '/')

    def url(self, name, parameters=None, expire=None, http_method=None):
        """
        Return the proxy URL for the given file name.
        """
        # We ensure name is clean for URLs
        name = self._clean_name(name)
        
        # We append name to MEDIA_URL (which should be '/api/media/')
        return f"{settings.MEDIA_URL}{name}"


@deconstructible
class VercelPrivateBlobStorage(Storage):
    """
    Backend Django Storage dédié aux pièces jointes strictement privées (CV recrutement)
    stockées sur Vercel Blob (région France `cdg1`, access='private').
    Aucune URL publique n'est jamais exposée.
    """

    def __init__(self, token: str | None = None):
        self._explicit_token = (token or "").strip()

    @property
    def token(self) -> str:
        tok = self._explicit_token or getattr(settings, "CV_BLOB_READ_WRITE_TOKEN", "")
        tok = (tok or "").strip()
        if not tok:
            raise ImproperlyConfigured(
                "CV_BLOB_READ_WRITE_TOKEN (ou BLOB_READ_WRITE_TOKEN) est requis pour VercelPrivateBlobStorage."
            )
        return tok

    def _clean_name(self, name: str) -> str:
        return name.replace("\\", "/").lstrip("/")

    def get_available_name(self, name: str, max_length: int | None = None) -> str:
        # Les noms PrivateAttachment intègrent déjà un UUID aléatoire et put_blob utilise allow_overwrite=False.
        return self._clean_name(name)

    def _build_session(self):
        from vercel._internal.core.session import session as vercel_session
        from vercel.blob._internal.credentials import store_from_read_write_token
        from vercel.blob.models import BlobCredentials, CredentialKind
        from vercel.blob.sync import SyncBlobServiceOptions

        tok = self.token
        store_id = store_from_read_write_token(tok)
        creds = BlobCredentials(tok, store_id, CredentialKind.READ_WRITE)
        return vercel_session(
            service_options=[
                SyncBlobServiceOptions(credentials_factory=lambda: creds),
            ]
        )

    def _save(self, name: str, content) -> str:
        from vercel.blob import sync as blob_sync

        clean_name = self._clean_name(name)
        if hasattr(content, "seek"):
            try:
                content.seek(0)
            except Exception:
                pass
        data = content.read()
        if isinstance(data, str):
            data = data.encode("utf-8")

        content_type = getattr(content, "content_type", None) or mimetypes.guess_type(clean_name)[0] or "application/octet-stream"
        with self._build_session():
            blob_sync.put_blob(
                clean_name,
                data,
                access="private",
                content_type=content_type,
                add_random_suffix=False,
                allow_overwrite=False,
            )
        return clean_name

    def _open(self, name: str, mode: str = "rb"):
        from vercel.blob import sync as blob_sync
        from vercel.blob.errors import BlobNotFoundError

        clean_name = self._clean_name(name)
        with self._build_session():
            try:
                result = blob_sync.get_blob(clean_name, access="private")
            except BlobNotFoundError as exc:
                raise FileNotFoundError(f"Blob privé introuvable : {clean_name}") from exc
        return ContentFile(result.body, name=clean_name)

    def exists(self, name: str) -> bool:
        from vercel.blob import sync as blob_sync
        from vercel.blob.errors import BlobNotFoundError

        clean_name = self._clean_name(name)
        with self._build_session():
            try:
                blob_sync.head_blob(clean_name)
                return True
            except BlobNotFoundError:
                return False

    def delete(self, name: str) -> None:
        from vercel.blob import sync as blob_sync

        clean_name = self._clean_name(name)
        with self._build_session():
            blob_sync.delete_blob(clean_name)

    def size(self, name: str) -> int:
        from vercel.blob import sync as blob_sync

        clean_name = self._clean_name(name)
        with self._build_session():
            meta = blob_sync.head_blob(clean_name)
        return int(meta.size)

    def url(self, name: str) -> str:
        raise NotImplementedError(
            "Accès public interdit sur VercelPrivateBlobStorage : téléchargement uniquement via /api/attachments/<id>/download/."
        )


def is_cv_vercel_blob_configured() -> bool:
    return bool(getattr(settings, "CV_BLOB_READ_WRITE_TOKEN", "").strip())


def resolve_upload_storage_for_form_type(form_type: str) -> tuple[str, Storage]:
    """
    Route les CV de recrutement vers le store privé Vercel Blob France (`cdg1`) dès qu'un token est configuré,
    tout en conservant `default_storage` pour les autres pièces jointes (chantier, sinistre, contact)
    et pour le développement local sans token.
    """
    if (form_type or "").strip().lower() == "recrutement" and is_cv_vercel_blob_configured():
        return STORAGE_BACKEND_VERCEL_BLOB_FR, storages["private_cv"]
    return STORAGE_BACKEND_DEFAULT, default_storage


def get_private_attachment_storage(storage_backend: str | None = STORAGE_BACKEND_DEFAULT) -> Storage:
    """
    Retourne le backend exact où est stockée une `PrivateAttachment` donnée
    (assure la rétrocompatibilité avec les anciens fichiers sur Tigris pendant la transition).
    """
    if storage_backend == STORAGE_BACKEND_VERCEL_BLOB_FR:
        return storages["private_cv"]
    return default_storage
