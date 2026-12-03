# Estado del proyecto

Fecha: 2026-12-03 · Rama: `fase-0` (base: `main`). Rama `fase-0` con el trabajo de la Fase 0; el tag `v0.1-alpha` se crea sobre el commit desplegado tras el merge a main.

Nota para retomar el proyecto en unos meses.

## Qué funciona hoy

- Webhook de texto y audio para la app Android (`/api/whatsapp/message/`, `/audio/`), con respuesta de Groq y transcripción Whisper.
- Autenticación JWT con claim `tenant_id`.
- Guardado de conversaciones en MongoDB y detección de leads con push FCM al vendedor.
- Control del bot por contacto: pausar/reanudar (`#stop`, `#start`, endpoints `/api/contacts/`), `#reset`, deduplicación y filtro de eco.
- Registro de token FCM, listado/estado de leads, `/api/health/`.
- Despliegue automático a Azure al hacer push a `main`.
- Logging JSON con `X-Request-ID` (`core/logging.py`, `core/middleware.py`) y CI en `.github/workflows/ci.yml` (check, makemigrations --check, 31 tests); el deploy corre los tests antes de desplegar.
- Refactor reciente: `views.py` dividido en `chats/views/` y control centralizado en `chats/services/control.py`.

## Deuda técnica y riesgos conocidos

Verificados en el código el 2026-12-03:

- **Tenant por defecto**: si el JWT no trae `tenant_id` se usa `'default'` (`core/jwt.py`, `chats/views/base.py`). Riesgo de mezclar datos.
- **Fallo de Groq**: si `get_response` falla, la interacción queda en `pending`; los reintentos de la app caen en la deduplicación y reciben una respuesta vacía.
- **Firebase puede tumbar la respuesta**: `notify_new_lead` se llama sin protección en la vista; si el JSON de credenciales existe pero es inválido, `_init_firebase` lanza excepción y el webhook responde 500 aunque Groq ya contestó.
- **500 del webhook devuelve traceback** al cliente (`chats/views/webhook.py`): filtra información interna.
- **LID y teléfono del mismo cliente son sesiones distintas** (`session_id = tenant_phone`), así que se parte la conversación.
- **Reset incompleto**: `/api/whatsapp/reset/` usa `contact_phone` tal cual (sin normalizar) y solo borra la sesión; no limpia pausas.
- **Un solo token FCM por vendedor**: `RegisterDeviceView` (`chats/views/devices.py`) usa `DeviceToken.objects.update_or_create(vendedor=vendedor, ...)`, así que registrar un segundo dispositivo sobrescribe el token del primero (el modelo admitiría varios). Además, si el token ya pertenece a otro vendedor, choca con el `unique` de `token` y la vista responde 500.
- **Leads por palabras clave** (`LEAD_KEYWORDS`, `CALL_KEYWORDS`, `INTERVIEW_COMPLETE_KEYWORDS` en `chats/groq_service.py`): frágil.
- **Prompt fijo** en código, no configurable por tenant.
- **`core/db.py` sin uso** (todo usa `core/mongo.py`).
- **Dependencias sin versión fija** en `requirements.txt` (salvo `django>=5.0`).
- **`firebase.json` no está en `.gitignore`**: riesgo de subir credenciales por error.
- **Sin Redis/Celery**: todo síncrono dentro del request (gunicorn con timeout de 600 s).

## Próximos pasos

- **Fase 1 – Multi-tenant real**: eliminar el fallback `'default'`, prompt y configuración por tenant, gestión de vendedores/dispositivos, sesiones unificadas por cliente.
- **Fase 2 – Meta Cloud API**: reemplazar la app Android por la API oficial de WhatsApp (webhooks de Meta), manteniendo el control del bot y las pausas; evaluar cola de tareas para el procesamiento.

## Checklist para retomar

- [ ] Credenciales (Groq, MongoDB, Postgres, Firebase JSON, `SECRET_KEY`, contraseñas de `#reset`/`#stop`): en el **gestor de contraseñas**, nunca en git. Confirmar que siguen vigentes.
- [ ] Backup de MongoDB: verificar que existe uno reciente y que se puede restaurar.
- [ ] APK de la app Android: ubicar la última versión compilada y su código fuente/firma.
- [ ] Crear `.env` local según el README y correr `check` y `test`.
- [ ] Revisar Azure (App Settings, logs) y que el último despliegue de `main` esté sano (`/api/health/`).
- [ ] Revisar los riesgos de arriba antes de abrir a nuevos clientes.
