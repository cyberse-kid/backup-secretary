"""
Django settings for core project.
Configurado para entornos locales y despliegues en Microsoft Azure.
"""

from pathlib import Path
from decouple import config
from datetime import timedelta
import urllib.parse

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Quick-start development settings - unsuitable for production
SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', default=False, cast=bool)
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
=======
=======
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs

# Azure App Service preserves the public host in the request. Keep it in the
# safe defaults so the admin remains reachable even when ALLOWED_HOSTS was not
# configured in the Azure environment. Additional domains can be provided as a
# comma-separated ALLOWED_HOSTS application setting.
AZURE_APP_SERVICE_HOST = (
    'backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net'
)


def _csv_setting(name, default):
    values = config(name, default=default).split(',')
    return [value.strip() for value in values if value.strip()]


ALLOWED_HOSTS = _csv_setting(
    'ALLOWED_HOSTS',
    f'localhost,127.0.0.1,{AZURE_APP_SERVICE_HOST}',
)

# Required when the Django admin posts its login form from the HTTPS Azure URL.
# Override with CSRF_TRUSTED_ORIGINS to add custom production domains.
CSRF_TRUSTED_ORIGINS = _csv_setting(
    'CSRF_TRUSTED_ORIGINS',
    f'https://{AZURE_APP_SERVICE_HOST}',
)

# Azure terminates TLS before forwarding the request to Django. This lets
# Django recognize the original HTTPS request for secure cookies and CSRF.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
>>>>>>> theirs

# Azure App Service preserves the public host in the request. Keep it in the
# safe defaults so the admin remains reachable even when ALLOWED_HOSTS was not
# configured in the Azure environment. Additional domains can be provided as a
# comma-separated ALLOWED_HOSTS application setting.
AZURE_APP_SERVICE_HOST = (
    'backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net'
)


def _csv_setting(name, default):
    values = config(name, default=default).split(',')
    return [value.strip() for value in values if value.strip()]


ALLOWED_HOSTS = _csv_setting(
    'ALLOWED_HOSTS',
    f'localhost,127.0.0.1,{AZURE_APP_SERVICE_HOST}',
)

# Required when the Django admin posts its login form from the HTTPS Azure URL.
# Override with CSRF_TRUSTED_ORIGINS to add custom production domains.
CSRF_TRUSTED_ORIGINS = _csv_setting(
    'CSRF_TRUSTED_ORIGINS',
    f'https://{AZURE_APP_SERVICE_HOST}',
)

# Azure terminates TLS before forwarding the request to Django. This lets
# Django recognize the original HTTPS request for secure cookies and CSRF.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

>>>>>>> theirs
=======

>>>>>>> theirs
=======

>>>>>>> theirs
=======

>>>>>>> theirs
=======

>>>>>>> theirs

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Terceros
    'corsheaders',
    'rest_framework',

    # Propias
    'chats',
    'notifications',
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
]

ROOT_URLCONF = 'core.urls'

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

WSGI_APPLICATION = 'core.wsgi.application'


# ── Database (PostgreSQL / Azure Database for PostgreSQL) ───────
# Soporta tanto DATABASE_URL completa como variables POSTGRES_* individuales.
# En Azure Flexible Server se requiere SSL obligatorio (sslmode=require).

DATABASE_URL = config('DATABASE_URL', default=None)

if DATABASE_URL:
    url = urllib.parse.urlparse(DATABASE_URL)
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': url.path.lstrip('/'),
            'USER': url.username or '',
            'PASSWORD': url.password or '',
            'HOST': url.hostname or 'localhost',
            'PORT': str(url.port or 5432),
            'OPTIONS': {
                'sslmode': config('POSTGRES_SSLMODE', default='require'),
            },
            'CONN_MAX_AGE': config('DB_CONN_MAX_AGE', default=60, cast=int),
        }
    }
else:
    # Para desarrollo local puede ser 'prefer' o 'disable', en Azure Flexible Server debe ser 'require'
    postgres_sslmode = config('POSTGRES_SSLMODE', default='prefer' if DEBUG else 'require')
    db_options = {}
    if postgres_sslmode:
        db_options['sslmode'] = postgres_sslmode

    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME':     config('POSTGRES_DB', default=''),
            'USER':     config('POSTGRES_USER', default=''),
            'PASSWORD': config('POSTGRES_PASSWORD', default=''),
            'HOST':     config('POSTGRES_HOST', default='localhost'),
            'PORT':     config('POSTGRES_PORT', default='5432'),
            'OPTIONS':  db_options,
            'CONN_MAX_AGE': config('DB_CONN_MAX_AGE', default=60, cast=int),
        }
    }


# ── MongoDB — PyMongo directo, sin ORM ──────────────────────────
MONGO_URI     = config('MONGO_URI', default='')
MONGO_DB_NAME = config('MONGO_DB_NAME', default='backup_secretary')


# ── Groq API ────────────────────────────────────────────────────
GROQ_API_KEY  = config('GROQ_API_KEY', default='')
GROQ_MODEL    = config('GROQ_MODEL', default='openai/gpt-oss-120b')


# ── Firebase ────────────────────────────────────────────────────
FIREBASE_CREDENTIALS_PATH = config('FIREBASE_CREDENTIALS_PATH', default='firebase.json')


# ── Celery & Redis ──────────────────────────────────────────────
# En Azure Cache for Redis se suele usar rediss:// (con SSL en puerto 6380)
CELERY_BROKER_URL     = config('REDIS_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = CELERY_BROKER_URL


# ── Password validation ─────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# ── Internationalization ────────────────────────────────────────
LANGUAGE_CODE = 'es-mx'
TIME_ZONE     = 'America/Mexico_City'
USE_I18N      = True
USE_TZ        = True


# ── DRF + SimpleJWT (multi-tenant) ──────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME':  timedelta(hours=8),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
}


# ── Static files & WhiteNoise ───────────────────────────────────
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

if DEBUG:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
else:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
        },
    }

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ── Hosts & Dominios permitidos en Azure ────────────────────────
allowed_hosts_raw = config(
    "ALLOWED_HOSTS",
    default="localhost,127.0.0.1"
)
ALLOWED_HOSTS = [h.strip() for h in allowed_hosts_raw.split(",") if h.strip()]

# Permitir subdominios de Azure App Service y Azure Container Apps automáticamente
for azure_domain in ['.azurewebsites.net', '.azurecontainerapps.io']:
    if azure_domain not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(azure_domain)


# ── CSRF & Orígenes de confianza ────────────────────────────────
csrf_origins_raw = config("CSRF_TRUSTED_ORIGINS", default="")
CSRF_TRUSTED_ORIGINS = [orig.strip() for orig in csrf_origins_raw.split(",") if orig.strip()]

for default_csrf in ['https://*.azurewebsites.net', 'https://*.azurecontainerapps.io']:
    if default_csrf not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(default_csrf)


# ── Proxy SSL para Azure (Reverse Proxy / Load Balancer) ────────
# Azure App Service y Container Apps terminan SSL en el balanceador y reenvían HTTP internamente.
# Esta cabecera le indica a Django que la solicitud original provino de HTTPS.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True


# ── CORS (Cross-Origin Resource Sharing) ────────────────────────
CORS_ALLOW_ALL_ORIGINS = config('CORS_ALLOW_ALL_ORIGINS', default=DEBUG, cast=bool)
cors_origins_raw = config('CORS_ALLOWED_ORIGINS', default="")
CORS_ALLOWED_ORIGINS = [orig.strip() for orig in cors_origins_raw.split(",") if orig.strip()]