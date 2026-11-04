# API de WhatsApp — contrato y anti-duplicados

Endpoint: `POST /api/whatsapp/message/` (requiere JWT con `tenant_id`).

## Qué manda la app Android

| Campo | Obligatorio | Descripción |
|---|---|---|
| `contact_phone` | Sí | Teléfono del cliente de WhatsApp |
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

## Cómo se evita el doble mensaje

1. **`from_me`**: si la app manda `from_me: true` para sus propios mensajes, el
   backend los descarta de inmediato. Esta es la solución más limpia: en Android,
   ignora las notificaciones de mensajes enviados por ti (o los JIDs que
   correspondan al número del negocio).
2. **Auto-eco**: si el texto recibido es idéntico a la última respuesta del bot
   (en la misma sesión o en cualquier sesión reciente del tenant), se ignora.
   Esto rompe el bucle aunque la app no mande `from_me`.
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
