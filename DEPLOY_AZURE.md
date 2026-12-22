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
| `MONGO_URI`, `MONGO_DB_NAME` | MongoDB Atlas (cadena `mongodb+srv://...`) |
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

## Chequeo rápido de salud

```text
https://backup-secretary-api-hwcybuc8grhjcjar.chilecentral-01.azurewebsites.net/api/health/
```

Responde `200` si PostgreSQL y MongoDB están OK. Si responde `503`, mira cuál
falla:

```json
{
  "status": "error",
  "postgres": "ok",
  "mongo": "error",
  "mongo_error": "ServerSelectionTimeoutError"
}
```

## Si sigue sin entrar

| Síntoma | Causa probable | Solución |
|---|---|---|
| 503 / Application Error | La app no arranca | Revisa **Log stream**. Casi siempre falta `SECRET_KEY` o la base de datos no responde |
| 500 en la app y luego timeouts | Azure no puede llegar a MongoDB Atlas | En Atlas: **Network Access → Add IP Address** y agrega las IPs de salida del App Service (ver abajo) |
| `/api/health/` dice `mongo: error` | Atlas bloquea la IP de Azure, o `MONGO_URI` falta | Revisa `MONGO_URI`, `MONGO_DB_NAME` y la lista de IPs de Atlas |
| `DisallowedHost` | `ALLOWED_HOSTS` mal configurado | Bórralo en Azure para usar el valor por defecto, o pon el host exacto |
| `CSRF verification failed` | Origen no confiable | Borra `CSRF_TRUSTED_ORIGINS` en Azure (el código ya agrega `https://*.azurewebsites.net`) |
| El login vuelve al formulario en bucle | Cookies `Secure` y Azure no envía `X-Forwarded-Proto` | Agrega `SESSION_COOKIE_SECURE=False` y `CSRF_COOKIE_SECURE=False` temporalmente |
| `relation "auth_user" does not exist` | No corrieron las migraciones | Verifica que el startup sea `bash startup.sh` y revisa los logs |
| `could not connect to server` | Firewall de PostgreSQL | En el servidor PostgreSQL: **Networking → Allow public access from any Azure service** (o agrega la IP de salida del App Service) |
| Admin sin estilos | No corrió `collectstatic` | Revisa el startup command y el log de `collectstatic` |
| Entra al admin pero no hay superusuario | No se configuraron `DJANGO_SUPERUSER_*` | Agrégalas y reinicia, o créalo por SSH: `python manage.py createsuperuser` |

## MongoDB Atlas: permitir la IP de Azure

Si `/api/health/` dice `mongo: error` con `ServerSelectionTimeoutError`, casi
siempre Atlas está bloqueando la IP de salida del App Service.

1. En Azure Portal, entra al App Service → **Networking** → **Outbound traffic**
   (o **Properties → Outbound IP addresses**). Copia **todas** las IPs, incluidas
   las "Additional Outbound IP addresses".
2. En https://cloud.mongodb.com entra al proyecto → **Network Access**.
3. **Add IP Address** y agrega cada IP de Azure como `/32`.
4. Guarda y espera 1-2 minutos.
5. Reinicia el App Service y prueba de nuevo `/api/health/`.

Para una prueba rápida (no recomendado para producción) puedes agregar
`0.0.0.0/0` en Atlas, confirmar que funciona y después reemplazarlo por las IPs
específicas de Azure.

Si el clúster de Atlas está en la capa gratuita, revisa también que no esté
pausado por inactividad y que no haya superado el límite de conexiones o
almacenamiento.

## Costos en Azure

### Medicion de referencia (noviembre 2026)

| Servicio | Costo del mes |
|---|---|
| Azure App Service | USD 14,68 |
| Storage | USD 5,79 |
| Virtual Network | USD 3,10 |
| SQL Database (Azure SQL) | USD 1,75 |
| Azure Database for PostgreSQL | USD 0,00 |
| **Total** | **USD 25,32** |

Dos hallazgos:

1. **PostgreSQL cuesta USD 0.** La base relacional no es el problema: el ORM
   solo guarda usuarios, admin y tokens de dispositivo. No conviene cambiarla
   a SQLite.
2. El gasto real esta en **App Service (~58 %)** y en **Storage + Virtual
   Network + SQL Database (~42 %)**, que probablemente pertenecen a otro
   resource group (`vm-paper-server_group`) y no al bot.

### Como identificar que borrar

1. Cost analysis -> **Group by: Resource** (no "Service name").
2. Revisa la **suscripcion completa**, no un resource group filtrado.
3. Anota cada recurso con su costo y su resource group.
4. Repite por resource group para detectar los que no usa nadie.

### Candidatos a eliminar

- **SQL Database (Azure SQL)**: si no la reconoces, es de una prueba vieja.
  No es la PostgreSQL del bot.
- **Storage account**: revisa que contiene. Si es el disco de una VM apagada
  o un share sin uso, se elimina.
- **Virtual Network**: la red sola es gratis; se cobra el gateway, el NAT o los
  private endpoints. Revisa los recursos de red del grupo.
- **Managed disks** de VMs eliminadas: siguen cobrando si no se borran.
- **IPs publicas** sin asociar.

### Lo que NO conviene tocar

- **PostgreSQL**: cuesta USD 0 y el ORM lo usa.
- **MongoDB Atlas M0**: el plan gratuito alcanza para el volumen actual.

### Decision de tier del App Service (noviembre 2026)

El tier vive en el **App Service Plan**, no en la Web App. Cambiarlo afecta a
todas las apps del plan.

Regla adoptada:

| Situacion | Tier | Costo |
|---|---|---|
| Sin clientes escribiendo / app en pausa | **F1 Free** | USD 0 |
| Primero clientes reales (pilotos o venta) | **B1** | ~USD 14,68 |
| Varios clientes activos | B1 o superior | — |

Lo que se pierde en F1, y por que se acepta mientras no hay trafico:

| Limite | Efecto | Cuando importa |
|---|---|---|
| 60 min de CPU al dia | Al agotarse responde 403 hasta la medianoche UTC | Sirviendo clientes |
| Sin Always On | Se duerme a los ~20 min; arranque en frio de 20-30 s. Lo evita el ping propio de `send_reminders` cada 5 min; `.github/workflows/keep-awake.yml` la despierta si igual se durmio: borrarlo al pasar a B1 con Always On | Sirviendo clientes |
| 1 GB de disco | Suficiente (el artefacto son ~178 KB) | Nunca |
| Sin deployment slots | Hay que borrarlos antes de bajar de tier | Solo al migrar |

Riesgo concreto con el transporte actual: la app Android hace POST al backend y
espera respuesta. Con la app dormida, ese POST puede expirar **antes** de que
Gunicorn arranque. Por eso, en cuanto haya clientes reales, volver a B1 el
mismo dia.

**Bajar de tier no enciende la app.** Si la Web App estaba detenida, sigue
detenida: hay que pulsar **Start** despues del cambio.

#### Diagnosticar un 403

| Tiempo de respuesta | Causa | Accion |
|---|---|---|
| ~0,1 s, "This web app is stopped" | Web App detenida | Start en el portal |
| 20-30 s y luego responde | Dormida por inactividad (normal en F1) | Nada |
| ~0,1 s en bucle todo el dia | Cuota de CPU agotada | Esperar el reinicio diario (UTC) |

Volver a B1: App Service Plan -> **Scale up** -> **Production** -> **B1** ->
Apply. Es reversible en dos clics y no pierde configuracion ni codigo.

### Alerta de presupuesto

Cost Management -> **Budgets** -> crear un presupuesto mensual (por ejemplo
USD 15) con alerta al 80 % y 100 %. Asi un recurso olvidado no pasa un mes
completo cobrando.

> Nota: la suscripcion es **Azure for Students**. El consumo se descuenta del
> credito de USD 100. Cuando el credito se agota o vence el periodo, los
> recursos pasan a cobro normal. Conviene revisar el saldo en
> Cost Management -> **Credits**.
