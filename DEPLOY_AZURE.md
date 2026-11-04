# Despliegue en Azure App Service — backup-secretary

## Qué estaba roto

1. **`core/settings.py`, `chats/views.py` y `chats/audio_service.py` tenían
   marcadores de conflicto de Git guardados en el repositorio**
   (`<<<<<<< ours`, `=======`, `>>>>>>> theirs`).
   Eso provoca un `SyntaxError` al arrancar: la app no cargaba **nada**,
   ni la API ni `/admin/`.
2. **El `Procfile` arrancaba Gunicorn en `127.0.0.1:8000`** (loopback), por lo que
   Azure no podía alcanzar el proceso → error 503. Ahora escucha en `0.0.0.0`.
3. **No se ejecutaban migraciones ni `collectstatic` al desplegar**, por lo que
   las tablas de `auth`/`sessions` y los archivos CSS/JS del admin podían no existir.
4. **La vista de leads en el admin devolvía una lista en `get_queryset()`**, lo que
   rompe el paginador del admin. Ahora devuelve un `QuerySet` vacío y los leads se
   muestran desde MongoDB con una plantilla propia.

## Pasos para desplegar

### 1. Sube los cambios

```bash
git add .
git commit -m "Fix admin de Django y arranque en Azure"
git push origin main
```

El workflow de GitHub Actions despliega automáticamente a `backup-secretary-api`.

### 2. Configura las Application Settings

En **Azure Portal → App Service `backup-secretary-api` → Configuration →
Application settings**, revisa/agrega:

| Variable | Valor |
|---|---|
| `SECRET_KEY` | Una clave larga y aleatoria (obligatoria) |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | `backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net` (opcional; el código ya acepta `*.azurewebsites.net`) |
| `CSRF_TRUSTED_ORIGINS` | `https://backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net` (opcional; el código ya acepta `https://*.azurewebsites.net`) |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | Datos de Azure Database for PostgreSQL (o usa `DATABASE_URL`) |
| `POSTGRES_SSLMODE` | `require` |
| `MONGO_URI`, `MONGO_DB_NAME` | Azure Cosmos DB for MongoDB |
| `GROQ_API_KEY`, `GROQ_MODEL` | API de Groq |
| `CHAT_RESET_PASSWORD` | Contraseña para reiniciar chats desde WhatsApp (`#reset <clave>`) o por API. Si se omite, el reinicio queda deshabilitado |
| `CHAT_CONTROL_PASSWORD` | Opcional. Contraseña para pausar/reactivar el bot por contacto (`#stop`, `#start`, `#status`). Si se omite, se usa `CHAT_RESET_PASSWORD` |
| `REDIS_URL` | Azure Cache for Redis (`rediss://...`) |
| `DJANGO_SUPERUSER_USERNAME` | Usuario del admin que quieras crear |
| `DJANGO_SUPERUSER_EMAIL` | Correo del admin |
| `DJANGO_SUPERUSER_PASSWORD` | Contraseña inicial del admin |

> El superusuario se crea **solo la primera vez**. Cuando ya puedas entrar,
> puedes borrar `DJANGO_SUPERUSER_PASSWORD` de Azure.
>
> Si ya tienes un superusuario en la base de datos, no necesitas estas 3 variables.

### 3. Configura el comando de arranque (solo si es necesario)

En **Configuration → General settings → Startup Command** pon:

```bash
bash startup.sh
```

El `Procfile` ya apunta a `startup.sh`, pero si Azure no lo detecta, este ajuste
lo fuerza. `startup.sh` ejecuta, en orden:

```text
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py create_indexes
python manage.py createsuperuser --noinput   (si hay variables DJANGO_SUPERUSER_*)
gunicorn --bind 0.0.0.0:${PORT:-8000} core.wsgi:application
```

### 4. Reinicia y revisa los logs

**App Service → Overview → Restart**, luego **Log stream**. Debes ver las
migraciones, `collectstatic` y `Booting worker`.

### 5. Entra al admin

```text
https://backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net/admin/
```

Importante: la URL lleva **barra final** (`/admin/`).

## Si sigue sin entrar

| Síntoma | Causa probable | Solución |
|---|---|---|
| 503 / Application Error | La app no arranca | Revisa **Log stream**. Casi siempre falta `SECRET_KEY` o la base de datos no responde |
| `DisallowedHost` | `ALLOWED_HOSTS` mal configurado | Bórralo en Azure para usar el valor por defecto, o pon el host exacto |
| `CSRF verification failed` | Origen no confiable | Borra `CSRF_TRUSTED_ORIGINS` en Azure (el código ya agrega `https://*.azurewebsites.net`) |
| El login vuelve al formulario en bucle | Cookies `Secure` y Azure no envía `X-Forwarded-Proto` | Agrega `SESSION_COOKIE_SECURE=False` y `CSRF_COOKIE_SECURE=False` temporalmente |
| `relation "auth_user" does not exist` | No corrieron las migraciones | Verifica que el startup sea `bash startup.sh` y revisa los logs |
| `could not connect to server` | Firewall de PostgreSQL | En el servidor PostgreSQL: **Networking → Allow public access from any Azure service** (o agrega la IP de salida del App Service) |
| Admin sin estilos | No corrió `collectstatic` | Revisa el startup command y el log de `collectstatic` |
| Entra al admin pero no hay superusuario | No se configuraron `DJANGO_SUPERUSER_*` | Agrégalas y reinicia, o créalo por SSH: `python manage.py createsuperuser` |
