# chats/audio_service.py
import os
import subprocess
import tempfile
import logging
from pathlib import Path

import whisper

logger = logging.getLogger(__name__)
_model = whisper.load_model('small')

SUPPORTED = {'.ogg', '.m4a', '.mp4', '.wav', '.mp3', '.webm'}


def _to_wav(path: str) -> str:
    """Convierte cualquier formato a WAV 16kHz mono usando ffmpeg directamente."""
    ext = Path(path).suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Formato no soportado: {ext}")

    tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
    tmp.close()

    cmd = [
        'ffmpeg', '-y',
        '-i', path,
        '-ar', '16000',    # 16kHz — formato nativo de Whisper
        '-ac', '1',        # mono
        '-f', 'wav',
        tmp.name
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        os.unlink(tmp.name)
        raise RuntimeError(f"ffmpeg falló: {result.stderr}")

    return tmp.name


def transcribe(audio_path: str, language: str = 'es') -> dict:
    wav_path = None
    try:
        wav_path = _to_wav(audio_path)
        result   = _model.transcribe(wav_path, language=language, fp16=False)

        segments   = result.get('segments', [])
        confidence = 0.0
        if segments:
            avg        = sum(s.get('avg_logprob', -1) for s in segments) / len(segments)
            confidence = round(min(1.0, max(0.0, 1 + avg)), 3)

        return {
            'text':       result['text'].strip(),
            'language':   result.get('language', language),
            'confidence': confidence,
        }
    finally:
        if wav_path and os.path.exists(wav_path):
            os.unlink(wav_path)