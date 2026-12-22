# chats/audio_service.py
import os
import logging
from pathlib import Path
from groq import Groq
from django.conf import settings

logger = logging.getLogger(__name__)

# Formatos soportados nativamente por Groq Whisper
SUPPORTED = {'.ogg', '.m4a', '.mp4', '.wav', '.mp3', '.webm', '.flac', '.mpeg', '.mpga'}

# WhatsApp puede guardar notas de voz como .opus/.oga, que en realidad son
# contenedores Ogg. Se aceptan y se envían a Groq con extensión .ogg.
GROQ_EXTENSION_OVERRIDES = {'.opus': '.ogg', '.oga': '.ogg'}


# Límites por modelo: si el primero se agota, sigue el segundo.
WHISPER_MODELS = ['whisper-large-v3-turbo', 'whisper-large-v3']


def _get_groq_client():
    return Groq(api_key=settings.GROQ_API_KEY, max_retries=0)


def transcribe(audio_path: str, language: str = 'es') -> dict:
    """
    Transcribe audio usando la API de Groq (Whisper Large V3 Turbo).
    Ultrarrápido (~0.3s), sin necesidad de PyTorch, modelos pesados ni ffmpeg local en Azure.
    """
    ext = Path(audio_path).suffix.lower()
    if ext not in SUPPORTED and ext not in GROQ_EXTENSION_OVERRIDES:
        raise ValueError(f"Formato no soportado: {ext}")

    client = _get_groq_client()
    filename = os.path.basename(audio_path)
    if ext in GROQ_EXTENSION_OVERRIDES:
        filename = f"{Path(filename).stem}{GROQ_EXTENSION_OVERRIDES[ext]}"

    try:
        with open(audio_path, 'rb') as audio_file:
            content = audio_file.read()
        for model in WHISPER_MODELS:
            try:
                transcription = client.audio.transcriptions.create(
                    file=(filename, content),
                    model=model,
                    response_format="verbose_json",
                    language=language,
                )
                break
            except Exception as e:
                if model == WHISPER_MODELS[-1]:
                    raise
                logger.warning("Modelo %s falló, pruebo el siguiente: %s", model, e)

        text = getattr(transcription, 'text', '') or ''
        lang = getattr(transcription, 'language', language) or language

        # Calcular confianza si los segmentos están disponibles
        segments = getattr(transcription, 'segments', None) or []
        confidence = 1.0
        if segments:
            avg_logprobs = [
                s.get('avg_logprob') if isinstance(s, dict) else getattr(s, 'avg_logprob', -0.2)
                for s in segments
                if (isinstance(s, dict) and s.get('avg_logprob') is not None) or getattr(s, 'avg_logprob', None) is not None
            ]
            if avg_logprobs:
                avg = sum(avg_logprobs) / len(avg_logprobs)
                confidence = round(min(1.0, max(0.0, 1 + avg)), 3)

        return {
            'text': text.strip(),
            'language': lang,
            'confidence': confidence,
        }
    except Exception as e:
        logger.exception("Error al transcribir audio con Groq Whisper: %s", str(e))
        raise
