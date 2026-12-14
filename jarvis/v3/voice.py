"""Kairo voice: speech-to-text (ElevenLabs Scribe) and spoken replies (ElevenLabs Flash v2.5).

The ElevenLabs key never leaves the server: the page sends the recorded command to /api/voice/stt and gets text back,
and asks /api/voice/say for an mp3 of the reply. If ElevenLabs is not configured or fails, the page uses the browser's
own speech recognition and speech synthesis instead (free, Chrome / Edge).

The wake phrase "Hey Kairo" is spotted in the browser (only while you have switched listening on; off by default).
Voice can navigate, start searches, answer questions and read things out - it can NEVER approve or submit an
application (see static/kairo-voice.js: those words are refused, and the submit endpoints need your click)."""
from __future__ import annotations

import os
import re

import httpx

API = "https://api.elevenlabs.io/v1"
STT_MODEL = os.environ.get("ELEVENLABS_STT_MODEL", "scribe_v2")
TTS_MODEL = os.environ.get("ELEVENLABS_TTS_MODEL", "eleven_flash_v2_5")
VOICE_ID = os.environ.get("KAIRO_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
WAKE = re.compile(r"\b(hey|hi|ok|okay)[,!.]?\s+(kairo|cairo|kyro|kiro|kyrie|kai ?ro|chiro|caro|kero|keiro|kairos)\b", re.I)
_SPEAK_MAX = 900           # characters per reply (Flash v2.5 costs ~0.5 credit per character)


def _key() -> str:
    return os.environ.get("ELEVENLABS_API_KEY", "")


def configured() -> bool:
    return bool(_key())


def config() -> dict:
    return {"elevenlabs": configured(), "stt_model": STT_MODEL if configured() else None,
            "tts_model": TTS_MODEL if configured() else None, "wake_phrase": "Hey Kairo",
            "fallback": "browser speech recognition and speech synthesis"}


def strip_wake(text: str) -> tuple[bool, str]:
    """(wake phrase heard, the command after it). Scribe often writes 'Kairo' as 'Cairo' - both count."""
    m = WAKE.search(text or "")
    if not m:
        return False, (text or "").strip()
    return True, (text[m.end():]).strip(" ,.!?")


async def transcribe(audio: bytes, mime: str = "audio/webm") -> dict:
    if not configured():
        raise RuntimeError("ElevenLabs is not configured")
    ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/wav": "wav"}.get(mime.split(";")[0], "webm")
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.post(f"{API}/speech-to-text", headers={"xi-api-key": _key()},
                         data={"model_id": STT_MODEL, "language_code": "en", "tag_audio_events": "false"},
                         files={"file": (f"command.{ext}", audio, mime.split(";")[0])})
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs speech-to-text {r.status_code}: {r.text[:160]}")
    text = (r.json() or {}).get("text") or ""
    woke, command = strip_wake(text)
    return {"text": text.strip(), "wake": woke, "command": command, "engine": f"ElevenLabs {STT_MODEL}"}


def speakable(text: str) -> str:
    t = re.sub(r"\[S\d+\]|\*\*|https?://\S+|[#`>]", "", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > _SPEAK_MAX:
        cut = t[:_SPEAK_MAX]
        t = cut[:cut.rfind(". ") + 1] or cut
    return t


async def speak(text: str) -> bytes:
    if not configured():
        raise RuntimeError("ElevenLabs is not configured")
    t = speakable(text)
    if not t:
        raise RuntimeError("nothing to say")
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(f"{API}/text-to-speech/{VOICE_ID}?output_format=mp3_44100_64", headers={"xi-api-key": _key()},
                         json={"text": t, "model_id": TTS_MODEL, "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}})
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs text-to-speech {r.status_code}: {r.text[:160]}")
    return r.content
