# chats/views.py
import os, tempfile, requests
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.parsers import MultiPartParser, JSONParser

from .repository import create_interaction, update_bot_response, update_transcription, list_leads
from .groq_service import get_response
from .audio_service import transcribe


class TenantMixin:
    def get_tenant_id(self):
        # El JWT debe tener tenant_id en el payload — lo agregas al crear el token
        return getattr(self.request.auth, 'payload', {}).get('tenant_id', 'default')


class ChatWebhookView(TenantMixin, APIView):
    """
    POST /api/webhook/chat/
    Recibe mensaje de texto. Llama a Groq y guarda todo en Mongo.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        data       = request.data
        tenant_id  = self.get_tenant_id()
        session_id = data.get('session_id', '')
        message    = data.get('text_content', '').strip()

        if not session_id or not message:
            return Response({'error': 'session_id y text_content requeridos'}, status=400)

        # 1. Guardar mensaje del usuario
        interaction_id = create_interaction({
            'tenant_id':    tenant_id,
            'session_id':   session_id,
            'message_type': 'text',
            'platform':     data.get('platform', 'api'),
            'sender_phone': data.get('sender_phone', ''),
            'sender_name':  data.get('sender_name', ''),
            'text_content': message,
        })

        # 2. Obtener respuesta de Groq
        result = get_response(session_id, message)

        # 3. Actualizar con respuesta del bot
        update_bot_response(interaction_id, result['response'], result['is_lead'])

        # 4. Notificar si es lead (importación local para evitar circular)
        if result['is_lead']:
            from notifications.fcm_service import notify_new_lead
            notify_new_lead(tenant_id, interaction_id, data.get('sender_name', ''), message)

        return Response({
            'interaction_id': interaction_id,
            'response':       result['response'],
            'is_lead':        result['is_lead'],
        })


class AudioTranscribeView(TenantMixin, APIView):
    """
    POST /api/audio/transcribe/
    Recibe archivo .ogg o .m4a, transcribe con Whisper y responde con Groq.
    """
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio_file = request.FILES.get('audio')
        session_id = request.data.get('session_id', '')

        if not audio_file or not session_id:
            return Response({'error': 'audio y session_id requeridos'}, status=400)

        fmt = audio_file.name.split('.')[-1].lower()
        tmp = tempfile.NamedTemporaryFile(suffix=f'.{fmt}', delete=False)
        for chunk in audio_file.chunks():
            tmp.write(chunk)
        tmp.close()

        try:
            transcription = transcribe(tmp.name)
            message       = transcription['text']

            interaction_id = create_interaction({
                'tenant_id':    self.get_tenant_id(),
                'session_id':   session_id,
                'message_type': 'audio',
                'platform':     request.data.get('platform', 'api'),
                'sender_phone': request.data.get('sender_phone', ''),
                'text_content': message,
                'audio': {
                    'original_filename':         audio_file.name,
                    'format':                    fmt,
                    'storage_url':               '',
                    'transcription':             message,
                    'transcription_confidence':  transcription['confidence'],
                },
            })

            result = get_response(session_id, message)
            update_bot_response(interaction_id, result['response'], result['is_lead'])

            return Response({
                'interaction_id': interaction_id,
                'transcription':  message,
                'response':       result['response'],
                'is_lead':        result['is_lead'],
            })
        finally:
            os.unlink(tmp.name)


class LeadListView(TenantMixin, APIView):
    """
    GET /api/leads/
    La app Android consulta esto para ver los leads del tenant.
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