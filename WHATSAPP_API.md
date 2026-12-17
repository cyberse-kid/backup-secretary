# API de WhatsApp — contrato y anti-duplicados

> Hay dos entradas que usan la misma lógica (`process_whatsapp_message`):
> la app Android (`POST /api/whatsapp/message/`, abajo) y la **WhatsApp Cloud
> API de Meta** (`/api/whatsapp/webhook/`). Por la Cloud API, cada texto
> entrante pasa por los mismos comandos, pausas y anti-duplicados, y la
> respuesta se envía con la Graph API (`WHATSAPP_ACCESS_TOKEN`,
> `WHATSAPP_PHONE_NUMBER_ID`). Por ahora solo se responden mensajes de texto.

Endpoint: `POST /api/whatsapp/message/` (requiere JWT con `tenant_id`).

## Qué manda la app Android

| Campo | Obligatorio | Descripción |
|---|---|---|
| `contact_phone` | Sí | Teléfono real del cliente de WhatsApp (idealmente el JID sin `@s.whatsapp.net`). Si la app no lo consigue, puede mandar el nombre visible o el LID (`123456789012345@lid`): el backend lo usa como identificador de la conversación. |
| `message` | Sí | Texto recibido |
| `contact_name` | No | Nombre del contacto |
| `message_type` | No | `text` por defecto |
| `message_id` / `wamid` | No (recomendado) | ID único del mensaje de WhatsApp |
| `from_me` / `is_outgoing` | No (recomendado) | `true` si el mensaje lo envió el propio negocio |

## Qué devuelve

Respuesta normal:

```json
{
  "reply": "¡Hola! ¿Qué tipo de negocio tienes?",
  "is_lead": false,
  "wants_call": false,
  "interview_complete": false,
  "interaction_id": "..."
}
```

Mensaje ignorado (eco o duplicado):

```json
{
  "reply": "",
  "ignored": true,
  "reason": "own_message | duplicate | outgoing_message",
  "interaction_id": "...",
  "is_lead": false,
  "wants_call": false,
  "interview_complete": false
}
```

> **Importante para la app:** si `reply` viene vacío o `ignored` es `true`,
> **no escribas nada en WhatsApp**. Eso evita las respuestas dobles y los bucles
> en los que la app se lee a sí misma.

## Reiniciar un chat (solo testing)

Se puede reiniciar el historial de una conversación de dos formas. Ambas usan la
contraseña configurada en la variable de entorno `CHAT_RESET_PASSWORD`. Si la
variable está vacía, el reinicio queda deshabilitado.

### 1. Desde WhatsApp

El tester escribe desde el teléfono del cliente:

```text
#reset TU_CONTRASEÑA
```

También funciona con `/reset`, `!reset` o `reiniciar chat`:

```text
/reset TU_CONTRASEÑA
reiniciar chat TU_CONTRASEÑA
```

Para reiniciar el chat de un cliente específico desde tu propio teléfono, agrega
su número antes de la contraseña:

```text
#reset +56912345678 TU_CONTRASEÑA
```

Así no tienes que enviar el comando desde el teléfono del cliente. El backend
busca todas las sesiones de ese número (con o sin `+`, con o sin espacios) y las
borra.

El comando se intercepta **antes** de las guardas anti-eco/anti-duplicados, no se
guarda en MongoDB y no consume Groq. La respuesta viene con `reset: true`:

```json
{
  "reply": "Listo, reinicié este chat. Borré 6 mensajes. Puedes escribir de nuevo para empezar.",
  "reset": true,
  "deleted": 6,
  "session_id": "tenant_+56911111111",
  "is_lead": false,
  "wants_call": false,
  "interview_complete": false
}
```

> Si usas `#reset TU_CONTRASEÑA` sin número, el tester debe enviarlo **desde el
> teléfono del cliente**, porque la app solo reenvía los mensajes entrantes. Si
> usas `#reset +569XXXXXXXX TU_CONTRASEÑA`, puedes enviarlo desde tu propio
> teléfono y se reinicia el chat de ese cliente. El mensaje de confirmación lo
> escribe la app; luego el backend lo descarta como eco.

### 2. Por API

`POST /api/whatsapp/reset/` (requiere JWT con `tenant_id`).

Borrar una conversación:

```json
{
  "password": "TU_CONTRASEÑA",
  "contact_phone": "+56911111111"
}
```

Borrar todas las conversaciones del tenant:

```json
{
  "password": "TU_CONTRASEÑA",
  "all": true
}
```

Respuesta:

```json
{
  "reset": true,
  "scope": "session",
  "session_id": "tenant_+56911111111",
  "deleted": 6
}
```

Errores: `403` si la contraseña es incorrecta o el reinicio está deshabilitado;
`400` si falta `contact_phone` y no se envió `all: true`.

## Mostrar todos los comandos (`#admin`)

```text
#admin TU_CONTRASEÑA
```

Devuelve la lista de comandos disponibles y el estado actual:

```text
*Comandos del bot*

*#admin CLAVE*
Muestra esta ayuda.

*#reset CLAVE*
Reinicia el chat actual.

*#reset +569XXXXXXXX CLAVE*
Reinicia el chat de ese cliente.

*#stop +569XXXXXXXX CLAVE*
Pausa el bot para ese cliente (respondes tú).

*#start +569XXXXXXXX CLAVE*
Reactiva el bot para ese cliente.

*#status CLAVE*
Muestra los chats pausados.

*Estado actual*
Reinicio: activado
Control: activado
Chats pausados: 2

También sirven #help, #comandos y #ayuda.
```

Usa la misma contraseña que `#stop` (`CHAT_CONTROL_PASSWORD` o, si no existe,
`CHAT_RESET_PASSWORD`). Si ambas están vacías, los comandos quedan deshabilitados.

## Pausar / reactivar el bot para un contacto

Sirve para que el negocio responda manualmente a un cliente sin apagar toda la
app. Mientras un contacto está pausado, el backend **no llama a Groq ni guarda
mensajes** de esa conversación y devuelve `reply: ""` para que la app no escriba
nada. Los demás contactos siguen funcionando normal.

Estos comandos usan `CHAT_CONTROL_PASSWORD`; si esa variable está vacía, se usa
`CHAT_RESET_PASSWORD`. Si ambas están vacías, el control queda deshabilitado.

Todos se envían **por WhatsApp al número del negocio** (desde tu otro celular) y
se interceptan antes de las guardas anti-eco/anti-duplicados. No se guardan en
MongoDB.

### Pausar un contacto

```text
#stop +56912345678 TU_CONTRASEÑA
```

La contraseña va al final. El teléfono puede ir con `+`, sin `+` o con espacios.

> **Importante:** el backend pausa siempre la conversación desde la que se envió
> el comando, además del teléfono escrito. Así `#stop` funciona aunque la app
> identifique al contacto con un nombre o con un LID (`123456789012345@lid`) en
> vez del teléfono. Esa pausa queda ligada al teléfono, y `#start <teléfono>` la
> reactiva junto con la del número.

Respuesta:

```json
{
  "reply": "Listo, pausé el bot para +56912345678. Ahora puedes responder tú. Para reactivarlo: #start +56912345678 <contraseña>.",
  "control": "stop",
  "paused": true,
  "is_lead": false,
  "wants_call": false,
  "interview_complete": false
}
```

Desde ese momento, cuando ese cliente escriba, el backend responde:

```json
{
  "reply": "",
  "ignored": true,
  "reason": "paused",
  "paused": true,
  "is_lead": false,
  "wants_call": false,
  "interview_complete": false
}
```

La app **no debe escribir nada** cuando `reply` viene vacío.

### Reactivar un contacto

```text
#start +56912345678 TU_CONTRASEÑA
```

También funcionan `#pausar`, `#detener`, `#reanudar` y `#activar`.

> El historial no se borra al pausar ni al reactivar. Si mientras respondiste
> manualmente la conversación cambió mucho, conviene hacer `#reset` antes de
> `#start` para que el bot no arrastre contexto viejo.

### Ver contactos pausados

```text
#status TU_CONTRASEÑA
```

También funciona `#pausados` o `#estado`. Devuelve un texto como:

```text
Chats pausados:
+56912345678
+56987654321
```

## Cómo se evita el doble mensaje

1. **`from_me`**: si la app manda `from_me: true` para sus propios mensajes, el
   backend los descarta de inmediato. Esta es la solución más limpia: en Android,
   ignora las notificaciones de mensajes enviados por ti (o los JIDs que
   correspondan al número del negocio).
2. **Auto-eco**: si el texto recibido es idéntico a la última respuesta del bot
   (en la misma sesión o en cualquier sesión reciente del tenant), se ignora.
   Esto rompe el bucle aunque la app no mande `from_me`.
   Las respuestas de comandos (`#admin`, `#reset`, `#stop`, `#start`) no se
   guardan como interacciones, así que también se registran en
   `bot_outgoing_echoes` para reconocer su eco. La app debe ignorar además las
   notificaciones propias (título `Tú` / `You`) y enviar `from_me: true` cuando
   corresponda.
3. **`message_id`**: si llega dos veces el mismo ID de WhatsApp, solo se procesa
   la primera vez.
4. **Duplicado por texto + ventana de tiempo**: dos llamadas con el mismo mensaje
   dentro de `WHATSAPP_DUPLICATE_WINDOW_SECONDS` generan una sola respuesta.
5. **ID determinista**: dos llamadas concurrentes (incluso en workers distintos)
   para el mismo mensaje chocan contra el mismo `_id` en MongoDB; la segunda se
   descarta.

## Variables de entorno (opcionales)

| Variable | Default | Descripción |
|---|---|---|
| `WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS` | `180` | Ventana para detectar el auto-eco |
| `WHATSAPP_DUPLICATE_WINDOW_SECONDS` | `30` | Ventana para mensajes repetidos del cliente |
| `WHATSAPP_DEDUPE_BUCKET_SECONDS` | `10` | Bloque del ID determinista concurrente |
| `WHATSAPP_CONVERSATION_RESET_HOURS` | `12` | Si el cliente vuelve después de estas horas, se ignora el historial anterior |
| `WHATSAPP_RESPONSE_DELAY_SECONDS` | `0` | Pausa artificial antes de responder (no recomendada) |
| `CHAT_RESET_PASSWORD` | vacío | Contraseña para reiniciar chats. Vacío = reinicio deshabilitado |
| `CHAT_CONTROL_PASSWORD` | vacío | Contraseña para `#stop` / `#start` / `#status`. Vacío = usa `CHAT_RESET_PASSWORD` |

## Sobre agregar latencia

La latencia **no arregla** el problema de fondo: si la app vuelve a leer su propio
mensaje, lo va a leer igual aunque el backend tarde más. Lo correcto es filtrar
los mensajes salientes en Android (`from_me` / número del negocio) y, como red de
seguridad, dejar que el backend descarte el eco y los duplicados.

Si aun así quieres una pausa para que la app termine de marcar el mensaje como
enviado, configura en Azure:

```text
WHATSAPP_RESPONSE_DELAY_SECONDS=1.5
```
