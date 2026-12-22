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
SECRET_KEY = config('SECRET_KEY', default='django-insecure-build-time-key-placeholder')
DEBUG = config('DEBUG', default=False, cast=bool)

# Host público de Azure App Service. Se mantiene como valor por defecto para que
# el admin siga siendo accesible aunque ALLOWED_HOSTS no esté configurado en el
# entorno de Azure. Se pueden añadir más dominios con la variable ALLOWED_HOSTS
# (lista separada por comas).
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
for azure_domain in ('.azurewebsites.net', '.azurecontainerapps.io'):
    if azure_domain not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(azure_domain)

# Necesario para que el formulario de login del admin (HTTPS en Azure) pase la
# comprobación CSRF. Se puede ampliar con CSRF_TRUSTED_ORIGINS.
CSRF_TRUSTED_ORIGINS = _csv_setting(
    'CSRF_TRUSTED_ORIGINS',
    f'https://{AZURE_APP_SERVICE_HOST}',
)
for default_csrf in (
    'https://*.azurewebsites.net',
    'https://*.azurecontainerapps.io',
):
    if default_csrf not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(default_csrf)

# Azure termina TLS antes de reenviar la petición a Django. Esto permite a
# Django reconocer la petición HTTPS original (cookies seguras y CSRF).
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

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
    'core.middleware.AzureWarmupMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'core.middleware.RequestIdMiddleware',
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
                'connect_timeout': config(
                    'POSTGRES_CONNECT_TIMEOUT', default=5, cast=int
                ),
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
    db_options['connect_timeout'] = config(
        'POSTGRES_CONNECT_TIMEOUT', default=5, cast=int
    )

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
# Si Mongo/Atlas no responde, fallar rápido en vez de dejar la app colgada.
MONGO_SERVER_SELECTION_TIMEOUT_MS = config(
    'MONGO_SERVER_SELECTION_TIMEOUT_MS', default=5000, cast=int
)
MONGO_CONNECT_TIMEOUT_MS = config(
    'MONGO_CONNECT_TIMEOUT_MS', default=5000, cast=int
)
MONGO_SOCKET_TIMEOUT_MS = config(
    'MONGO_SOCKET_TIMEOUT_MS', default=20000, cast=int
)
MONGO_MAX_POOL_SIZE = config('MONGO_MAX_POOL_SIZE', default=20, cast=int)


# ── Groq API ────────────────────────────────────────────────────
GROQ_API_KEY  = config('GROQ_API_KEY', default='')
GROQ_MODEL    = config('GROQ_MODEL', default='openai/gpt-oss-120b')


# ── WhatsApp: anti-eco y anti-duplicados ────────────────────────
# Si la app Android vuelve a mandar el mensaje que el propio bot acaba de
# escribir, se ignora (evita que la app "se lea a sí misma").
WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS = config(
    'WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS', default=180, cast=int
)
# Si llega dos veces el mismo mensaje del cliente en esta ventana, se responde
# una sola vez.
WHATSAPP_DUPLICATE_WINDOW_SECONDS = config(
    'WHATSAPP_DUPLICATE_WINDOW_SECONDS', default=30, cast=int
)
# Tamaño del bloque para el ID determinista anti-duplicados concurrentes.
WHATSAPP_DEDUPE_BUCKET_SECONDS = config(
    'WHATSAPP_DEDUPE_BUCKET_SECONDS', default=10, cast=int
)
# Si el cliente vuelve después de estas horas, se considera una conversación
# nueva y no se usa el historial anterior como contexto.
WHATSAPP_CONVERSATION_RESET_HOURS = config(
    'WHATSAPP_CONVERSATION_RESET_HOURS', default=12, cast=int
)
# Contraseña para reiniciar un chat desde WhatsApp (#reset <password>) o por API.
# Si está vacía, la función de reinicio queda deshabilitada.
CHAT_RESET_PASSWORD = config('CHAT_RESET_PASSWORD', default='')
# Contraseña para pausar/reactivar el bot por contacto (#stop / #start).
# Si está vacía, se usa CHAT_RESET_PASSWORD.
CHAT_CONTROL_PASSWORD = config('CHAT_CONTROL_PASSWORD', default='')
# Pausa opcional antes de responder (segundos). 0 = sin pausa.
WHATSAPP_RESPONSE_DELAY_SECONDS = config(
    'WHATSAPP_RESPONSE_DELAY_SECONDS', default=0.0, cast=float
)
# WhatsApp Cloud API (Meta): token de verificación del webhook (GET) y
# App Secret para validar la firma X-Hub-Signature-256 (POST).
# Si están vacíos, el endpoint rechaza todo.
WHATSAPP_VERIFY_TOKEN = config('WHATSAPP_VERIFY_TOKEN', default='')
WHATSAPP_APP_SECRET = config('WHATSAPP_APP_SECRET', default='')
# Envío de respuestas por la Cloud API. Si faltan, el bot procesa pero no envía.
WHATSAPP_ACCESS_TOKEN = config('WHATSAPP_ACCESS_TOKEN', default='')
WHATSAPP_PHONE_NUMBER_ID = config('WHATSAPP_PHONE_NUMBER_ID', default='')
WHATSAPP_GRAPH_VERSION = config('WHATSAPP_GRAPH_VERSION', default='v23.0')
# Plantilla de recordatorio de citas aprobada en Meta ({{1}} nombre, {{2}} negocio, {{3}} fecha y hora).
WHATSAPP_REMINDER_TEMPLATE = config('WHATSAPP_REMINDER_TEMPLATE', default='')
WHATSAPP_TEMPLATE_LANGUAGE = config('WHATSAPP_TEMPLATE_LANGUAGE', default='es')
# Tenant al que pertenecen los mensajes que llegan por la Cloud API.
WHATSAPP_TENANT_ID = config('WHATSAPP_TENANT_ID', default='default')



# ── Firebase ────────────────────────────────────────────────────
FIREBASE_CREDENTIALS_PATH = config('FIREBASE_CREDENTIALS_PATH', default='firebase.json')


# ── Tareas en segundo plano ─────────────────────────────────────
# No hay Celery ni Redis: el procesamiento es sincrono en el request.
# Si en 1.0 hace falta una cola real, reintroducir aqui CELERY_* y REDIS_URL.


# ── Password validation ─────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# ── Internationalization ────────────────────────────────────────
LANGUAGE_CODE = 'es-cl'
TIME_ZONE     = 'America/Santiago'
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


# ── Cookies seguras ─────────────────────────────────────────────
# Se activan por defecto en producción. Si el login del admin entra en un
# bucle de redirección porque Azure no envía X-Forwarded-Proto, se pueden
# desactivar con SESSION_COOKIE_SECURE=False / CSRF_COOKIE_SECURE=False en las
# Application Settings de Azure.
if not DEBUG:
    SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=True, cast=bool)
    CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=True, cast=bool)


# ── CORS (Cross-Origin Resource Sharing) ────────────────────────
CORS_ALLOW_ALL_ORIGINS = config('CORS_ALLOW_ALL_ORIGINS', default=DEBUG, cast=bool)
cors_origins_raw = config('CORS_ALLOWED_ORIGINS', default="")
CORS_ALLOWED_ORIGINS = [orig.strip() for orig in cors_origins_raw.split(",") if orig.strip()]

# ── Logging estructurado (JSON por stdout, visible en los logs de Azure) ─────
LOG_LEVEL = config('LOG_LEVEL', default='INFO').upper()

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'request_id': {'()': 'core.logging.RequestIdFilter'},
    },
    'formatters': {
        'json': {'()': 'core.logging.JsonFormatter'},
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'json',
            'filters': ['request_id'],
        },
    },
    'root': {'handlers': ['console'], 'level': LOG_LEVEL},
    'loggers': {
        # Sin handlers propios (los de Django duplicarían líneas): propagan a root.
        'django': {'handlers': [], 'level': LOG_LEVEL, 'propagate': True},
        'django.request': {'handlers': [], 'propagate': True},
        'chats': {'handlers': [], 'level': LOG_LEVEL, 'propagate': True},
        'notifications': {'handlers': [], 'level': LOG_LEVEL, 'propagate': True},
        'core': {'handlers': [], 'level': LOG_LEVEL, 'propagate': True},
        'request': {'handlers': [], 'level': LOG_LEVEL, 'propagate': True},
    },
}
