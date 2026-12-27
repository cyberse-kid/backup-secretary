# Backup Secretary

API backend (Django + Django REST Framework) de un chatbot de ventas para WhatsApp. Responde a los clientes con IA (Groq), detecta leads, guarda las conversaciones y avisa al vendedor con notificaciones push.

Hoy **no hay integración directa con WhatsApp**: una app Android lee los mensajes del teléfono, llama a la API y escribe en WhatsApp la respuesta que recibe. Una app web consume la API para ver leads y pausar/reanudar el bot por contacto.

## Arquitectura

```mermaid
flowchart LR
    C[Cliente WhatsApp] --> A[App Android]
    A -->|POST /api/whatsapp/message/ y /audio/| API[API Django + DRF]
    API -->|texto / audio| G[Groq: LLM + Whisper]
    G --> API
    API --> M[(MongoDB: conversaciones, pausas, ecos)]
    API --> P[(PostgreSQL: Tenant, Vendedor, DeviceToken)]
    API -->|lead nuevo| F[Firebase FCM]
    F --> W[App web / vendedor]
    W -->|/api/leads/ /api/contacts/ /api/auth/register-device/| API
    API -->|respuesta| A
    A --> C
```

- **Multi-tenant**: el JWT emitido en `/api/auth/token/` lleva el claim `tenant_id` (`core/jwt.py`); todas las consultas se filtran por él.
- **Control del bot** (`chats/services/control.py`): pausas por contacto, comandos `#stop` / `#start` / `#reset`, deduplicación, filtro de eco (el bot no se responde a sí mismo) y freno de bucles (30 mensajes en 1 h u 80 en 24 h pausan el chat y avisan al negocio).
- **Todo es síncrono**: no hay Redis ni Celery.

## Estructura

```
core/           settings, urls, JWT con tenant (jwt.py), acceso a Mongo (mongo.py)
chats/          modelos Postgres (models.py), acceso a Mongo (repository.py),
                Groq (groq_service.py), Whisper (audio_service.py),
                services/control.py, views/ (webhook, audio, leads, contacts,
                devices, reset, health), management/commands/create_indexes.py
notifications/  envío de push FCM (fcm_service.py)
docs/           ESTADO_PROYECTO.md, DECISIONES.md
WHATSAPP_API.md contrato del webhook para la app Android
DEPLOY_AZURE.md guía de despliegue
startup.sh      arranque en Azure (migrate, collectstatic, create_indexes, gunicorn)
```

## Correr en local (Windows)

Requisitos: Python (ver `runtime.txt`), una instancia de PostgreSQL y una de MongoDB.

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
# crea un archivo .env en la raíz con las variables de la tabla de abajo
python manage.py migrate
python manage.py create_indexes
python manage.py runserver
```

Tests y chequeo:

```powershell
venv\Scripts\python manage.py check
venv\Scripts\python manage.py test
```

Para push FCM hace falta el JSON de credenciales de Firebase en la ruta de `FIREBASE_CREDENTIALS_PATH`; sin él las notificaciones quedan desactivadas (solo un warning). No lo subas a git.

## Variables de entorno

Se leen con `python-decouple` (archivo `.env` o variables del entorno). Solo se listan nombres; **nunca** subas valores reales a git.

| Variable | Para qué sirve |
|---|---|
| `SECRET_KEY` | Clave secreta de Django (obligatoria en producción). |
| `DEBUG` | Modo debug (`True`/`False`; por defecto `False`). |
| `ALLOWED_HOSTS` | Hosts permitidos, separados por coma. |
| `CSRF_TRUSTED_ORIGINS` | Orígenes confiables para CSRF, separados por coma. |
| `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | Cookies solo por HTTPS (con `DEBUG=False`). |
| `CORS_ALLOW_ALL_ORIGINS`, `CORS_ALLOWED_ORIGINS` | Configuración CORS para la app web. |
| `DATABASE_URL` | URL completa de PostgreSQL (alternativa a las `POSTGRES_*`). |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | Conexión a PostgreSQL por partes. |
| `POSTGRES_SSLMODE` | Modo SSL de PostgreSQL. |
| `DB_CONN_MAX_AGE` | Segundos que se reutiliza la conexión a Postgres. |
| `MONGO_URI`, `MONGO_DB_NAME` | Conexión y base de MongoDB. |
| `MONGO_SERVER_SELECTION_TIMEOUT_MS`, `MONGO_CONNECT_TIMEOUT_MS`, `MONGO_SOCKET_TIMEOUT_MS`, `MONGO_MAX_POOL_SIZE` | Timeouts y pool de Mongo. |
| `GROQ_API_KEY` | Clave de la API de Groq (LLM y Whisper). |
| `GROQ_MODEL` | Modelo de Groq principal; si se agota o falla se usan los de `FALLBACK_MODELS` (`chats/groq_service.py`). |
| `CHAT_RESET_PASSWORD` | Contraseña de `#reset` y `/api/whatsapp/reset/`; vacía = deshabilitado. |
| `CHAT_CONTROL_PASSWORD` | Contraseña de `#stop` / `#start`; si está vacía usa la de reset. |
| `WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS` | Ventana anti-eco de mensajes del propio bot. |
| `WHATSAPP_DUPLICATE_WINDOW_SECONDS` | Ventana para ignorar el mismo mensaje repetido. |
| `WHATSAPP_DEDUPE_BUCKET_SECONDS` | Tamaño del bloque del ID anti-duplicados concurrentes. |
| `WHATSAPP_CONVERSATION_RESET_HOURS` | Horas de inactividad tras las que la conversación se considera nueva. |
| `WHATSAPP_RESPONSE_DELAY_SECONDS` | Pausa opcional antes de responder. |
| `WHATSAPP_VERIFY_TOKEN` | Token que Meta envía al verificar el webhook (`GET /api/whatsapp/webhook/`); vacío = rechaza todo. |
| `WHATSAPP_APP_SECRET` | App Secret de Meta para validar la firma `X-Hub-Signature-256` de los eventos; vacío = rechaza todo. |
| `WHATSAPP_ACCESS_TOKEN` | Token (de usuario del sistema) para enviar respuestas por la Cloud API; vacío = no envía. |
| `WHATSAPP_PHONE_NUMBER_ID` | Phone number ID del número de WhatsApp en Meta. Es el número por defecto: cada cliente se asocia a su número con el campo Phone Number ID en el panel admin. |
| `WHATSAPP_GRAPH_VERSION` | Versión de la Graph API (por defecto `v23.0`). |
| `WHATSAPP_REMINDER_TEMPLATE`, `WHATSAPP_TEMPLATE_LANGUAGE` | Plantilla de Meta para recordar citas pasadas 24 h del último mensaje (cuerpo con `{{1}}` nombre, `{{2}}` negocio, `{{3}}` fecha y hora) y su idioma (por defecto `es`). Vacía = solo se recuerda dentro de las 24 h. |
| `WHATSAPP_TENANT_ID` | Tenant al que se asignan los mensajes de la Cloud API (por defecto `default`); se usa cuando el número que recibe el mensaje no está asignado a ningún cliente. |
| `FIREBASE_CREDENTIALS_PATH` | Ruta al JSON de credenciales de Firebase. |
| `DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_EMAIL`, `DJANGO_SUPERUSER_PASSWORD` | Opcionales: `startup.sh` crea el superusuario del admin. |
| `GUNICORN_WORKERS` | Workers de gunicorn en `startup.sh` (por defecto 2). |
| `PORT` / `WEBSITES_PORT` | Puerto de escucha (lo define Azure). |
| `LOG_LEVEL` | Nivel de logging (por defecto `INFO`). |

El workflow de despliegue usa secretos de GitHub de Azure (`AZUREAPPSERVICE_*`) definidos en el repositorio, no en el código.

## Endpoints principales

Contrato detallado del webhook en [WHATSAPP_API.md](WHATSAPP_API.md).

| Método y ruta | Uso |
|---|---|
| `POST /api/auth/token/` (+ `/refresh/`) | Login; JWT con `tenant_id`. |
| `POST /api/whatsapp/message/` | Webhook de texto (app Android). |
| `POST /api/whatsapp/audio/` | Webhook de audio (Whisper + Groq). |
| `GET/POST /api/whatsapp/webhook/` | Webhook de la WhatsApp Cloud API de Meta (eventos firmados; responde textos y audios). |
| `POST /api/whatsapp/reset/` | Reinicia un chat o todo el tenant (con contraseña). |
| `GET /api/leads/`, `/api/leads/<id>/`, `/api/leads/<id>/status/` | Leads para la app web. |
| `GET /api/contacts/`, `POST /api/contacts/pause/`, `POST /api/contacts/resume/` | Listar y pausar/reanudar el bot por contacto (`minutes` opcional: la pausa vence sola). |
| `GET /api/agent/activity/?days=&kind=`, `GET /api/admin/clients/<slug>/agent/` | Panel del agente: llamadas, citas, recordatorios, leads, derivaciones y mensajes. |
| `GET /api/contacts/messages/?session_id=`, `POST /api/contacts/reset/` | Ver la conversación de un contacto; hacer que el bot empiece de cero sin borrar mensajes. |
| `GET/POST /api/appointments/`, `PATCH /api/appointments/<id>/`, `GET/PUT /api/appointments/settings/` | Agenda: citas (`?from=&to=`), cambios y horario de atención (feriados chilenos y fechas bloqueadas incluidos). Los recordatorios los envía `send_reminders --loop`, que arranca `startup.sh`. |
| `GET /api/admin/clients/<slug>/appointments/` | La agenda de un cliente (solo staff). |
| `GET/PUT /api/admin/clients/<slug>/appointments/settings/` | El horario de un cliente (solo staff). |
| `POST /api/auth/register-device/` | Registra el token FCM del vendedor. |
| `GET /api/health/` | Estado de la API y de Mongo. |

También existen `/api/webhook/chat/` y `/api/audio/transcribe/` (endpoints más antiguos) y `/admin/`.

## Despliegue y operación

- Guía completa: [DEPLOY_AZURE.md](DEPLOY_AZURE.md). Azure App Service; GitHub Actions despliega al hacer push a `main`; `startup.sh` aplica migraciones, `collectstatic`, `create_indexes` y arranca gunicorn.
- **Logging**: JSON por stdout con campos `ts`, `level`, `logger`, `msg`, `request_id` (más extras). Cada respuesta devuelve el header `X-Request-ID`; se respeta el entrante si cumple `^[A-Za-z0-9-]{1,64}$`, si no se genera uno. Nivel con `LOG_LEVEL`. Código en `core/logging.py` y `core/middleware.py`.
- **CI**: `.github/workflows/ci.yml` corre `check`, `makemigrations --check --dry-run` y `manage.py test` (31 tests: chats + core) en cada PR y en push a ramas distintas de `main`. El workflow de deploy también corre los tests antes de desplegar; si fallan, no despliega.

Para el estado actual y deuda técnica ver [docs/ESTADO_PROYECTO.md](docs/ESTADO_PROYECTO.md); para decisiones de diseño, [docs/DECISIONES.md](docs/DECISIONES.md).
