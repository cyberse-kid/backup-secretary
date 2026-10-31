# chats/views.py
import os
import tempfile
import traceback
import logging
from django.conf import settings

logger = logging.getLogger(__name__)

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, JSONParser

from .repository import (
    create_interaction,
    update_bot_response,
    list_leads,
    get_interaction,
)
from .groq_service import get_response
from .audio_service import transcribe


# ── Mixin compartido ─────────────────────────────────────────────────────────

class TenantMixin:
    """Extrae el tenant_id del payload JWT en cada request."""
    def get_tenant_id(self):
        return getattr(self.request.auth, 'payload', {}).get('tenant_id', 'default')


# ── Webhook genérico (testing / integraciones externas) ──────────────────────

class ChatWebhookView(TenantMixin, APIView):
    """
    POST /api/webhook/chat/
    Recibe mensaje de texto, llama a Groq y guarda en Mongo.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        data       = request.data
        tenant_id  = self.get_tenant_id()
        session_id = data.get('session_id', '')
        message    = data.get('text_content', '').strip()

        if not session_id or not message:
            return Response(
                {'error': 'session_id y text_content requeridos'},
                status=400
            )

        interaction_id = create_interaction({
            'tenant_id':    tenant_id,
            'session_id':   session_id,
            'message_type': 'text',
            'platform':     data.get('platform', 'api'),
            'sender_phone': data.get('sender_phone', ''),
            'sender_name':  data.get('sender_name', ''),
            'text_content': message,
        })

        result = get_response(session_id, message)
        update_bot_response(
            interaction_id,
            result['response'],
            result['is_lead'],
            result.get('wants_call', False),
            result.get('interview_complete', False),
        )

        if result['is_lead']:
            from notifications.fcm_service import notify_new_lead
            notify_new_lead(
                tenant_id, interaction_id,
                data.get('sender_name', ''), message
            )

        return Response({
            'interaction_id': interaction_id,
            'response':       result['response'],
            'is_lead':        result['is_lead'],
        })


# ── WhatsApp — llamados desde la app Android ─────────────────────────────────

class WhatsAppMessageView(TenantMixin, APIView):
    """
    POST /api/whatsapp/message/
    La app Android manda aquí cada mensaje de texto que llega a WhatsApp.
    Groq genera la respuesta y la app la escribe automáticamente.
    """
    parser_classes = [JSONParser]

    def post(self, request):
<<<<<<< ours
        try:
            data          = request.data
            tenant_id     = self.get_tenant_id()
            contact_name  = data.get('contact_name', '')
            contact_phone = data.get('contact_phone', '')
            message       = data.get('message', '').strip()
            message_type  = data.get('message_type', 'text')

            if not message:
                return Response({'error': 'message requerido'}, status=400)
=======
        data          = request.data
        tenant_id     = self.get_tenant_id()
        contact_name  = data.get('contact_name', '').strip()
        contact_phone = data.get('contact_phone', '').strip()
        message       = data.get('message', '').strip()
        message_type  = data.get('message_type', 'text')

        if not contact_phone:
            return Response({'error': 'contact_phone requerido'}, status=400)
        if not message:
            return Response({'error': 'message requerido'}, status=400)

        session_id = f"{tenant_id}_{contact_phone}"

        interaction_id = create_interaction({
            'tenant_id':    tenant_id,
            'session_id':   session_id,
            'message_type': message_type,
            'platform':     'whatsapp',
            'sender_phone': contact_phone,
            'sender_name':  contact_name,
            'text_content': message,
        })

        result = get_response(session_id, message)
        update_bot_response(
            interaction_id,
            result['response'],
            result['is_lead'],
            result.get('wants_call', False),
            result.get('interview_complete', False),
        )
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs

            session_id = f"{tenant_id}_{contact_phone}"
=======
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs
=======
>>>>>>> theirs

        # ── Notificaciones según el estado del lead ──────────────────────
        from notifications.fcm_service import notify_new_lead
>>>>>>> theirs

            interaction_id = create_interaction({
                'tenant_id':    tenant_id,
                'session_id':   session_id,
                'message_type': message_type,
                'platform':     'whatsapp',
                'sender_phone': contact_phone,
                'sender_name':  contact_name,
                'text_content': message,
            })

            result = get_response(session_id, message)
            update_bot_response(interaction_id, result['response'], result['is_lead'])

            return Response({
                'reply':             result['response'],
                'is_lead':           result['is_lead'],
                'wants_call':        result['wants_call'],
                'interview_complete': result['interview_complete'],
                'interaction_id':    interaction_id,
            })

        except Exception as e:
            logger.exception("Error en WhatsAppMessageView")
            return Response({
                "error": str(e),
                "traceback": traceback.format_exc(),
            }, status=500)


class WhatsAppAudioView(TenantMixin, APIView):
    """
    POST /api/whatsapp/audio/
    La app Android manda un audio de WhatsApp (.ogg / .m4a).
    Whisper transcribe, Groq responde, la app escribe la respuesta.
    """
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio_file    = request.FILES.get('audio')
        contact_phone = request.data.get('contact_phone', '').strip()
        contact_name  = request.data.get('contact_name', '').strip()
        tenant_id     = self.get_tenant_id()

        if not contact_phone:
            return Response({'error': 'contact_phone requerido'}, status=400)
        if not audio_file:
            return Response({'error': 'audio requerido'}, status=400)

        fmt = audio_file.name.split('.')[-1].lower()
        tmp = tempfile.NamedTemporaryFile(suffix=f'.{fmt}', delete=False)
        for chunk in audio_file.chunks():
            tmp.write(chunk)
        tmp.close()

        try:
            transcription = transcribe(tmp.name)
            message       = transcription['text']
            session_id    = f"{tenant_id}_{contact_phone}"

            interaction_id = create_interaction({
                'tenant_id':    tenant_id,
                'session_id':   session_id,
                'message_type': 'audio',
                'platform':     'whatsapp',
                'sender_phone': contact_phone,
                'sender_name':  contact_name,
                'text_content': message,
                'audio': {
                    'original_filename':        audio_file.name,
                    'format':                   fmt,
                    'storage_url':              '',
                    'transcription':            message,
                    'transcription_confidence': transcription['confidence'],
                },
            })

            result = get_response(session_id, message)
            update_bot_response(
                interaction_id,
                result['response'],
                result['is_lead'],
                result.get('wants_call', False),
                result.get('interview_complete', False),
            )

            if result['is_lead']:
                from notifications.fcm_service import notify_new_lead
                notify_new_lead(tenant_id, interaction_id, contact_name, message)

            return Response({
                'transcription':      message,
                'reply':              result['response'],
                'is_lead':            result['is_lead'],
                'wants_call':         result['wants_call'],
                'interview_complete': result['interview_complete'],
                'interaction_id':     interaction_id,
            })
        finally:
            os.unlink(tmp.name)


# ── Audio genérico (testing) ──────────────────────────────────────────────────

class AudioTranscribeView(TenantMixin, APIView):
    """
    POST /api/audio/transcribe/
    Transcripción directa para testing. En producción usar /api/whatsapp/audio/.
    """
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio_file = request.FILES.get('audio')
        session_id = request.data.get('session_id', '')

        if not audio_file or not session_id:
            return Response(
                {'error': 'audio y session_id requeridos'},
                status=400
            )

        fmt = audio_file.name.split('.')[-1].lower()
        tmp = tempfile.NamedTemporaryFile(suffix=f'.{fmt}', delete=False)
        for chunk in audio_file.chunks():
            tmp.write(chunk)
        tmp.close()

        try:
            transcription  = transcribe(tmp.name)
            message        = transcription['text']
            tenant_id      = self.get_tenant_id()

            interaction_id = create_interaction({
                'tenant_id':    tenant_id,
                'session_id':   session_id,
                'message_type': 'audio',
                'platform':     request.data.get('platform', 'api'),
                'sender_phone': request.data.get('sender_phone', ''),
                'text_content': message,
                'audio': {
                    'original_filename':        audio_file.name,
                    'format':                   fmt,
                    'storage_url':              '',
                    'transcription':            message,
                    'transcription_confidence': transcription['confidence'],
                },
            })

            result = get_response(session_id, message)
            update_bot_response(
                interaction_id,
                result['response'],
                result['is_lead'],
                result.get('wants_call', False),
                result.get('interview_complete', False),
            )

            return Response({
                'interaction_id':      interaction_id,
                'transcription':       message,
                'response':            result['response'],
                'is_lead':             result['is_lead'],
                'wants_call':          result['wants_call'],
                'interview_complete':  result['interview_complete'],
            })
        finally:
            os.unlink(tmp.name)


# ── Leads ─────────────────────────────────────────────────────────────────────

class LeadListView(TenantMixin, APIView):
    """
    GET /api/leads/
    Lista paginada de leads del tenant. La app Android consulta esto.
    Query params: ?platform=whatsapp&page=1
    """
    def get(self, request):
        tenant_id = self.get_tenant_id()
        platform  = request.query_params.get('platform')
        page      = int(request.query_params.get('page', 1))

        leads = list_leads(tenant_id, platform=platform, page=page)
        for lead in leads:
            lead['created_at'] = lead['created_at'].isoformat()
            lead['updated_at'] = lead['updated_at'].isoformat()

        return Response({'results': leads, 'page': page})


class LeadDetailView(TenantMixin, APIView):
    """
    GET /api/leads/<interaction_id>/
    Detalle completo de un lead. La app Android lo usa al tocar un lead.
    """
    def get(self, request, interaction_id):
        tenant_id   = self.get_tenant_id()
        interaction = get_interaction(interaction_id)

        if not interaction:
            return Response({'error': 'No encontrado'}, status=404)

        if interaction.get('tenant_id') != tenant_id:
            return Response({'error': 'Sin acceso'}, status=403)

        interaction['_id']        = str(interaction['_id'])
        interaction['created_at'] = interaction['created_at'].isoformat()
        interaction['updated_at'] = interaction['updated_at'].isoformat()

        return Response(interaction)


class LeadStatusView(TenantMixin, APIView):
    """
    PUT /api/leads/<interaction_id>/status/
    La app Android actualiza el estado de un lead.
    Estados válidos: lead_captured → contacted → in_progress → closed | lost
    """
    parser_classes = [JSONParser]

    def put(self, request, interaction_id):
        from core.mongo import col
        from datetime import datetime, timezone

        tenant_id  = self.get_tenant_id()
        new_status = request.data.get('status', '').strip()

        VALID = ['lead_captured', 'contacted', 'in_progress', 'closed', 'lost']
        if new_status not in VALID:
            return Response(
                {'error': f'Status inválido. Opciones: {VALID}'},
                status=400
            )

        result = col('chat_interactions').update_one(
            {'_id': interaction_id, 'tenant_id': tenant_id},
            {'$set': {
                'status':     new_status,
                'updated_at': datetime.now(timezone.utc),
            }}
        )

        if result.matched_count == 0:
            return Response({'error': 'Lead no encontrado'}, status=404)

        return Response({
            'status':         new_status,
            'interaction_id': interaction_id,
        })


# ── Device Token ──────────────────────────────────────────────────────────────

class RegisterDeviceView(TenantMixin, APIView):
    """
    POST /api/auth/register-device/
    La app Android registra su token FCM al iniciar sesión.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        from chats.models import DeviceToken

        token = request.data.get('fcm_token', '').strip()
        if not token:
            return Response({'error': 'fcm_token requerido'}, status=400)

        try:
            vendedor = request.user.vendedor
        except Exception:
            return Response(
                {'error': 'Usuario sin vendedor asignado'},
                status=400
            )

        DeviceToken.objects.update_or_create(
            vendedor=vendedor,
            defaults={'token': token, 'is_active': True}
        )

        return Response({'status': 'token registrado'})

