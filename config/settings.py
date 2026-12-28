"""
Django settings for agencemenage-api project.
"""
from datetime import timedelta
from pathlib import Path
from decouple import config
from corsheaders.defaults import default_headers
from django.core.exceptions import ImproperlyConfigured
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY', default='django-insecure-changeme')
# True en local (.env), False en production
DEBUG = config('DEBUG', default=False, cast=bool)
_REQUIRED_ALLOWED_HOSTS = (
    'test-backoffice.agencemenage.ma',
    'app.agencemenage.ma',
)
_env_allowed_hosts = [
    h.strip() for h in config(
        'ALLOWED_HOSTS',
        default='localhost,127.0.0.1,testserver,.railway.app,test-backoffice.agencemenage.ma,app.agencemenage.ma'
    ).split(',') if h.strip()
]
ALLOWED_HOSTS = list(dict.fromkeys([*_env_allowed_hosts, *_REQUIRED_ALLOWED_HOSTS]))

# Reverse-proxy TLS (Railway / Cloudflare) : préserve https:// dans build_absolute_uri
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Third-party
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'django_filters',
    'drf_spectacular',
    'storages',

    # Local apps
    'accounts',
    'clients',
    'agents',
    'demandes',
    'missions',
    'finance',
    'feedback',
    'blog',
    'marketing',
    'airbnb',
    'site_settings',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'config.middleware.CurrentUserMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database — PostgreSQL in production (Railway DATABASE_URL), SQLite fallback for dev
DATABASES = {
    'default': dj_database_url.config(
        default=config('DATABASE_URL', default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTH_USER_MODEL = 'accounts.User'

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Casablanca'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# ─── Storage Configuration (Railway Bucket / S3) ───────────────────────────
AWS_ACCESS_KEY_ID = config('AWS_ACCESS_KEY_ID', default=None)
AWS_SECRET_ACCESS_KEY = config('AWS_SECRET_ACCESS_KEY', default=None)
AWS_STORAGE_BUCKET_NAME = config('AWS_STORAGE_BUCKET_NAME', default=config('AWS_S3_BUCKET_NAME', default=None))
_raw_endpoint = config('AWS_S3_ENDPOINT_URL', default=config('AWS_ENDPOINT_URL', default=None))
AWS_S3_ENDPOINT_URL = _raw_endpoint.rstrip('/') if _raw_endpoint else None
AWS_S3_REGION_NAME = config('AWS_S3_REGION_NAME', default=config('AWS_DEFAULT_REGION', default='auto'))
AWS_S3_FILE_OVERWRITE = False
# Tigris (Railway) ne supporte pas les ACLs d'objets (comme 'public-read')
AWS_DEFAULT_ACL = None
AWS_QUERYSTRING_AUTH = False
AWS_S3_VERIFY = True

# ─── Stockage privé dédié CV en France (Vercel Blob cdg1 / Paris) ──────────
CV_BLOB_READ_WRITE_TOKEN = config(
    'CV_BLOB_READ_WRITE_TOKEN',
    default=config('BLOB_READ_WRITE_TOKEN', default=''),
).strip()

if AWS_STORAGE_BUCKET_NAME:
    STORAGES = {
        "default": {
            "BACKEND": "config.storage_backends.ProxyS3Boto3Storage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    MEDIA_URL = '/api/media/'
else:
    if not DEBUG:
        raise ImproperlyConfigured(
            "AWS_STORAGE_BUCKET_NAME est requis en production pour éviter le stockage local."
        )
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    MEDIA_ROOT = BASE_DIR / 'media'
    MEDIA_URL = '/media/'

if CV_BLOB_READ_WRITE_TOKEN:
    STORAGES["private_cv"] = {
        "BACKEND": "config.storage_backends.VercelPrivateBlobStorage",
        "OPTIONS": {
            "token": CV_BLOB_READ_WRITE_TOKEN,
        },
    }
else:
    STORAGES["private_cv"] = STORAGES["default"]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ─── Django REST Framework ─────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'accounts.authentication.CookieJWTAuthentication',
        'accounts.authentication.ThreadSafeJWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_PAGINATION_CLASS': 'config.pagination.CustomPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': config('THROTTLE_ANON', default='120/min'),
        'user': config('THROTTLE_USER', default='600/min'),
        'auth_forgot_password': config('THROTTLE_AUTH_FORGOT', default='5/hour'),
        'auth_reset_password': config('THROTTLE_AUTH_RESET', default='10/hour'),
        'public_write': config('THROTTLE_PUBLIC_WRITE', default='60/min'),
        'public_promo_validate': config('THROTTLE_PUBLIC_PROMO', default='60/min'),
    },
}

# ─── JWT ──────────────────────────────────────────────────────────────────
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=config('JWT_ACCESS_TOKEN_LIFETIME_MINUTES', default=60, cast=int)),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=config('JWT_REFRESH_TOKEN_LIFETIME_DAYS', default=7, cast=int)),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': False,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# ─── Auth Cookies ─────────────────────────────────────────────────────────────
AUTH_COOKIE_SECURE = not DEBUG
AUTH_COOKIE_HTTP_ONLY = True
AUTH_COOKIE_SAMESITE = 'None' if not DEBUG else 'Lax'
AUTH_COOKIE_PARTITIONED = not DEBUG

# ─── CORS ─────────────────────────────────────────────────────────────────
_REQUIRED_AGENCEMENAGE_ORIGINS = (
    'https://agencemenage.ma',
    'https://www.agencemenage.ma',
    'https://testsiteweb.agencemenage.ma',
    'https://test-backoffice.agencemenage.ma',
    'https://app.agencemenage.ma',
)

_env_cors_origins = [
    origin.rstrip('/') for origin in config(
        'CORS_ALLOWED_ORIGINS',
        default='http://localhost:3000,http://localhost:5173,http://localhost:8080,https://agencemenage.ma,https://www.agencemenage.ma,https://testsiteweb.agencemenage.ma,https://app.agencemenage.ma,https://profil.agencemenage.ma,https://feedback.agencemenage.ma'
    ).split(',') if origin
]
CORS_ALLOWED_ORIGINS = list(dict.fromkeys([*_env_cors_origins, *_REQUIRED_AGENCEMENAGE_ORIGINS]))

CORS_ALLOW_CREDENTIALS = True

CORS_ALLOW_HEADERS = [
    *default_headers,
    'idempotency-key',
    'x-idempotency-key',
]

_env_csrf_origins = [
    origin.rstrip('/') for origin in config(
        'CSRF_TRUSTED_ORIGINS',
        default='http://localhost:3000,http://localhost:5173,http://localhost:8080,https://agencemenage.ma,https://www.agencemenage.ma,https://testsiteweb.agencemenage.ma,https://app.agencemenage.ma,https://profil.agencemenage.ma,https://feedback.agencemenage.ma'
    ).split(',') if origin
]
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([*_env_csrf_origins, *_REQUIRED_AGENCEMENAGE_ORIGINS]))

# ─── DRF Spectacular (OpenAPI) ────────────────────────────────────────────
SPECTACULAR_SETTINGS = {
    'TITLE': 'Agence Ménage API',
    'DESCRIPTION': 'API pour la gestion du back-office de agencemenage.ma',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SERVE_PERMISSIONS': ['accounts.permissions.IsAdminOrDebugOnly'],
    'SERVE_PUBLIC': DEBUG,
}
# ─── 360 Dialog WhatsApp Integration ───────────────────────────────────────
D360_API_KEY = config('D360_API_KEY', default='')
API_BASE_URL = config('API_BASE_URL', default='http://localhost:8000').rstrip('/')
D360_API_URL = config('D360_API_URL', default='https://waba-v2.360dialog.io/messages')
AGENCY_WHATSAPP_NOTIFICATION_NUMBERS = [
    num.strip()
    for num in config('AGENCY_WHATSAPP_NOTIFICATION_NUMBERS', default='').split(',')
    if num.strip()
]

# ─── Resend & Frontend settings ──────────────────────────────────────────
RESEND_API_KEY = config('RESEND_API_KEY', default=None)
RESEND_FROM_EMAIL = config('RESEND_FROM_EMAIL', default='notification@agencemenage.ma')
FRONTEND_URL = config('FRONTEND_URL', default='https://app.agencemenage.ma').rstrip('/')

# ─── Isolation Préproduction (C04 / Lot 1 RC4 : I05, I08, C04-b) ─────────
# En préprod, neutraliser ou rediriger toute notification externe pour ne jamais contacter un tiers.
NOTIFICATIONS_DISABLED = config('NOTIFICATIONS_DISABLED', default=False, cast=bool)
NOTIFICATION_TEST_EMAIL_OVERRIDE = config('NOTIFICATION_TEST_EMAIL_OVERRIDE', default='').strip()
NOTIFICATION_TEST_WHATSAPP_OVERRIDE = config('NOTIFICATION_TEST_WHATSAPP_OVERRIDE', default='').strip()
NOTIFICATION_QA_EMAIL_WHITELIST = [
    addr.strip().lower()
    for addr in config('NOTIFICATION_QA_EMAIL_WHITELIST', default='contact@agencemenage.ma').split(',')
    if addr.strip()
]
NOTIFICATION_QA_WHATSAPP_WHITELIST = [
    num.strip()
    for num in config('NOTIFICATION_QA_WHATSAPP_WHITELIST', default='+212664331463').split(',')
    if num.strip()
]
# Exposition /admin/ configurable (C04-b) : activée par défaut, désactivable via DJANGO_ADMIN_ENABLED=False
DJANGO_ADMIN_ENABLED = config('DJANGO_ADMIN_ENABLED', default=True, cast=bool)
DJANGO_ADMIN_PATH = config('DJANGO_ADMIN_PATH', default='admin/').strip('/') + '/'
# Comptes techniques masqués des filtres/listes CRM (CRM-A12 : connexion conservée, nom masqué partout)
HIDDEN_TECHNICAL_USER_EMAILS = [
    addr.strip().lower()
    for addr in config('HIDDEN_TECHNICAL_USER_EMAILS', default='').split(',')
    if addr.strip()
]

AUTHENTICATION_BACKENDS = [
    'accounts.backends.EmailOrUsernameModelBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# ─── Tracking, Idempotence & Outbox CAPI (Avenant RC3 V1.0) ────────────────
REQUIRE_PUBLIC_IDEMPOTENCY_KEY = config('REQUIRE_PUBLIC_IDEMPOTENCY_KEY', default=False, cast=bool)
TRACKING_ENVIRONMENT = config('TRACKING_ENVIRONMENT', default='test' if DEBUG else 'production')
# Neutralisation fail-closed des jobs automatiques (factures, relances, dispatch) hors production (I05)
PREPROD_AUTO_JOBS_DISABLED = config(
    'PREPROD_AUTO_JOBS_DISABLED',
    default=(TRACKING_ENVIRONMENT != 'production'),
    cast=bool,
)

# Feature flags CAPI par régie — TOUS À FALSE PAR DÉFAUT (TR-23 / G2)
TRACKING_CAPI_GOOGLE_ENABLED = config('TRACKING_CAPI_GOOGLE_ENABLED', default=False, cast=bool)
TRACKING_CAPI_META_ENABLED = config('TRACKING_CAPI_META_ENABLED', default=False, cast=bool)
TRACKING_CAPI_OPENAI_ENABLED = config('TRACKING_CAPI_OPENAI_ENABLED', default=False, cast=bool)
TRACKING_CAPI_P2_ENABLED = config('TRACKING_CAPI_P2_ENABLED', default=False, cast=bool)
TRACKING_CAPI_VALIDATE_ONLY = config('TRACKING_CAPI_VALIDATE_ONLY', default=True, cast=bool)
TRACKING_CAPI_MIN_OCCURRED_AT = config('TRACKING_CAPI_MIN_OCCURRED_AT', default='').strip()

import json as _json

# Paramètres worker Outbox Railway (TR-21)
OUTBOX_WORKER_LEASE_SECONDS = config('OUTBOX_WORKER_LEASE_SECONDS', default=60, cast=int)
OUTBOX_WORKER_MAX_ATTEMPTS = config('OUTBOX_WORKER_MAX_ATTEMPTS', default=8, cast=int)
OUTBOX_WORKER_POLL_SECONDS = config('OUTBOX_WORKER_POLL_SECONDS', default=5, cast=int)
OUTBOX_WORKER_BATCH_SIZE = config('OUTBOX_WORKER_BATCH_SIZE', default=25, cast=int)

# Identifiants & secrets CAPI (à renseigner en Phase Dernière via secrets Railway)
GOOGLE_ADS_CUSTOMER_ID = config('GOOGLE_ADS_CUSTOMER_ID', default='')
GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON = config('GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_JSON', default='')
GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_FILE = config('GOOGLE_DATA_MANAGER_SERVICE_ACCOUNT_FILE', default='')
GOOGLE_DATA_MANAGER_OAUTH_SCOPE = config(
    'GOOGLE_DATA_MANAGER_OAUTH_SCOPE',
    default='https://www.googleapis.com/auth/datamanager',
)
GOOGLE_DATA_MANAGER_ACCESS_TOKEN = config('GOOGLE_DATA_MANAGER_ACCESS_TOKEN', default='')
GOOGLE_DATA_MANAGER_API_URL = config('GOOGLE_DATA_MANAGER_API_URL', default='https://datamanager.googleapis.com/v1/events:ingest')
try:
    GOOGLE_ADS_CONVERSION_ACTION_IDS = _json.loads(config('GOOGLE_ADS_CONVERSION_ACTION_IDS', default='{}') or '{}')
except ValueError:
    GOOGLE_ADS_CONVERSION_ACTION_IDS = {}
try:
    GOOGLE_ADS_CRM_ACTION_IDS = _json.loads(config('GOOGLE_ADS_CRM_ACTION_IDS', default='{}') or '{}')
except ValueError:
    GOOGLE_ADS_CRM_ACTION_IDS = {}

META_CAPI_PIXEL_ID = config('META_CAPI_PIXEL_ID', default='2002890073925127')
META_CAPI_ACCESS_TOKEN = config('META_CAPI_ACCESS_TOKEN', default='')
META_CAPI_API_VERSION = config('META_CAPI_API_VERSION', default='v25.0')
META_CAPI_TEST_EVENT_CODE = config('META_CAPI_TEST_EVENT_CODE', default='')

OPENAI_CAPI_PIXEL_ID = config('OPENAI_CAPI_PIXEL_ID', default='GB6MKPUMptKTXWQXG96jFA')
OPENAI_CAPI_SECRET_KEY = config('OPENAI_CAPI_SECRET_KEY', default='')
OPENAI_CAPI_BASE_URL = config('OPENAI_CAPI_BASE_URL', default='https://bzr.openai.com/v1/events')
OPENAI_ALLOW_OBREF = config('OPENAI_ALLOW_OBREF', default=True, cast=bool)

# ─── Logging avec masquage automatique des secrets (V6 RC3 Section 7) ─────
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'redact_secrets': {
            '()': 'config.logging_filters.SecretRedactionFilter',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'filters': ['redact_secrets'],
        },
    },
    'root': {
        'handlers': ['console'],
        'level': config('LOG_LEVEL', default='WARNING'),
    },
}
