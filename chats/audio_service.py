# chats/audio_service.py
import os
import logging
from pathlib import Path
<<<<<<< ours
from groq import Groq
from django.conf import settings

logger = logging.getLogger(__name__)
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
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


logger = logging.getLogger(__name__)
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
=======
>>>>>>> theirs
_model = None

SUPPORTED = {'.ogg', '.m4a', '.mp4', '.wav', '.mp3', '.webm'}


def _get_model():
    """Carga Whisper bajo demanda para no bloquear imports, tests ni endpoints de texto."""
    global _model
    if _model is None:
        logger.info("Cargando modelo Whisper small")
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
<<<<<<< ours
=======
        import whisper

>>>>>>> theirs
=======
        import whisper

>>>>>>> theirs
=======
        import whisper

>>>>>>> theirs
=======
        import whisper

>>>>>>> theirs
=======
        import whisper

>>>>>>> theirs
        _model = whisper.load_model('small')
    return _model


def _to_wav(path: str) -> str:
    """Convierte cualquier formato a WAV 16kHz mono usando ffmpeg directamente."""
    ext = Path(path).suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Formato no soportado: {ext}")
>>>>>>> theirs

# Formatos soportados nativamente por Groq Whisper
SUPPORTED = {'.ogg', '.m4a', '.mp4', '.wav', '.mp3', '.webm', '.flac', '.mpeg', '.mpga'}


def _get_groq_client():
    return Groq(api_key=settings.GROQ_API_KEY)


def transcribe(audio_path: str, language: str = 'es') -> dict:
    """
    Transcribe audio usando la API de Groq (Whisper Large V3 Turbo).
    Ultrarrápido (~0.3s), sin necesidad de PyTorch, modelos pesados ni ffmpeg local en Azure.
    """
    ext = Path(audio_path).suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Formato no soportado: {ext}")

    client = _get_groq_client()
    filename = os.path.basename(audio_path)

    try:
<<<<<<< ours
        with open(audio_path, 'rb') as audio_file:
            transcription = client.audio.transcriptions.create(
                file=(filename, audio_file.read()),
                model="whisper-large-v3-turbo",
                response_format="verbose_json",
                language=language,
            )

        text = getattr(transcription, 'text', '') or ''
        lang = getattr(transcription, 'language', language) or language

        # Calcular confianza si los segmentos están disponibles
        segments = getattr(transcription, 'segments', None) or []
        confidence = 1.0
=======
        wav_path = _to_wav(audio_path)
        result   = _get_model().transcribe(wav_path, language=language, fp16=False)

        segments   = result.get('segments', [])
        confidence = 0.0
>>>>>>> theirs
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