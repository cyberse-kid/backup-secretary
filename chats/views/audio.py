import os
import tempfile
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser
from ..repository import (
    create_interaction,
    update_bot_response,
)
from ..groq_service import get_response
from ..audio_service import transcribe
from .base import TenantMixin

# ÔöÇÔöÇ Audio gen├®rico (testing) ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class AudioTranscribeView(TenantMixin, APIView):
    """
    POST /api/audio/transcribe/
    Transcripci├│n directa para testing. En producci├│n usar /api/whatsapp/audio/.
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
