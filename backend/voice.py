"""Voice provider abstraction for speech-to-text and text-to-speech
(Phase 5).

Voice is the primary interface during live monitoring: the trader
speaks, the assistant answers out loud, and monitoring events become
spoken alerts. This phase is HTTP-based voice (browser recording +
provider STT/TTS). Full WebRTC transport is a later phase and is not
faked here.

The provider is any OpenAI-compatible audio endpoint, configured
only by environment variables — no key is ever committed:

* ``OPENAI_API_KEY`` — required, shared with the vision provider.
  Without it, STT and TTS refuse honestly with HTTP 503; they never
  return a fabricated transcript or fake audio.
* ``OPENAI_BASE_URL`` — default ``https://api.openai.com/v1``.
* ``VOICE_STT_MODEL`` — default ``whisper-1``.
* ``VOICE_TTS_MODEL`` — default ``tts-1``.
* ``VOICE_TTS_VOICE`` — default ``alloy``.

The provider only turns audio into text and text into audio. What
the assistant *says* is decided by the grounded command handler in
``voice_commands.py`` — never by the provider, and never by a
free-form model.
"""

from __future__ import annotations

import os
from typing import Protocol

import httpx

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_STT_MODEL = "whisper-1"
DEFAULT_TTS_MODEL = "tts-1"
DEFAULT_TTS_VOICE = "alloy"
DEFAULT_TIMEOUT_SECONDS = 60.0


class VoiceNotConfiguredError(Exception):
    """No voice provider is configured (no API key in the environment)."""


VOICE_NOT_CONFIGURED_MESSAGE = (
    "Voice provider is not configured. Set OPENAI_API_KEY "
    "on the backend (see backend/.env.example). Speech-to-text and "
    "text-to-speech cannot run without a configured provider."
)


class VoiceProviderError(Exception):
    """The provider call failed — network error, auth error, bad status."""


class VoiceProvider(Protocol):
    """Audio in, text out (STT) — and text in, audio out (TTS)."""

    def transcribe(self, audio_bytes: bytes, mime_type: str) -> str:
        """Turn recorded audio into a transcript.

        Raises:
            VoiceProviderError: the provider call itself failed, or
                the response carried no readable transcript.
        """
        ...

    def synthesize(self, text: str) -> tuple[bytes, str]:
        """Turn text into spoken audio.

        Returns ``(audio_bytes, content_type)`` — e.g. MP3 bytes
        with ``audio/mpeg``. Raises :class:`VoiceProviderError` on
        any provider failure.
        """
        ...


class OpenAIVoiceProvider:
    """A voice provider over any OpenAI-compatible audio API.

    STT is ``POST {base}/audio/transcriptions`` (multipart: file +
    model, response JSON ``{"text": ...}``). TTS is
    ``POST {base}/audio/speech`` (JSON ``{"model", "input",
    "voice"}``, response is raw audio bytes).
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        stt_model: str = DEFAULT_STT_MODEL,
        tts_model: str = DEFAULT_TTS_MODEL,
        tts_voice: str = DEFAULT_TTS_VOICE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.stt_model = stt_model
        self.tts_model = tts_model
        self.tts_voice = tts_voice
        self.timeout_seconds = timeout_seconds

    def transcribe(self, audio_bytes: bytes, mime_type: str) -> str:
        # OpenAI's transcription endpoint wants a filename; the
        # extension only needs to match the container. Browsers
        # record webm/opus by default; keep the uploaded type.
        ext = {
            "audio/webm": "webm",
            "audio/mpeg": "mp3",
            "audio/mp3": "mp3",
            "audio/wav": "wav",
            "audio/x-wav": "wav",
            "audio/ogg": "ogg",
            "audio/mp4": "mp4",
            "audio/x-m4a": "m4a",
        }.get(mime_type, "webm")
        files = {"file": (f"voice.{ext}", audio_bytes, mime_type)}
        data = {"model": self.stt_model}
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    f"{self.base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    files=files,
                    data=data,
                )
        except httpx.HTTPError as exc:
            raise VoiceProviderError(
                f"speech-to-text request failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            raise VoiceProviderError(
                f"speech-to-text returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            text = resp.json()["text"]
        except (KeyError, TypeError, ValueError) as exc:
            raise VoiceProviderError(
                "speech-to-text returned a response without readable text"
            ) from exc
        if not isinstance(text, str):
            raise VoiceProviderError(
                "speech-to-text returned a transcript that is not text"
            )
        return text

    def synthesize(self, text: str) -> tuple[bytes, str]:
        payload = {
            "model": self.tts_model,
            "input": text,
            "voice": self.tts_voice,
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    f"{self.base_url}/audio/speech",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise VoiceProviderError(
                f"text-to-speech request failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            raise VoiceProviderError(
                f"text-to-speech returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        content_type = resp.headers.get("content-type", "audio/mpeg")
        return resp.content, content_type

    @classmethod
    def from_env(cls) -> "OpenAIVoiceProvider":
        """Build the provider from the environment.

        Raises:
            VoiceNotConfiguredError: no ``OPENAI_API_KEY`` is set.
        """
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise VoiceNotConfiguredError(VOICE_NOT_CONFIGURED_MESSAGE)
        return cls(
            api_key=api_key,
            base_url=os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE_URL),
            stt_model=os.environ.get("VOICE_STT_MODEL", DEFAULT_STT_MODEL),
            tts_model=os.environ.get("VOICE_TTS_MODEL", DEFAULT_TTS_MODEL),
            tts_voice=os.environ.get("VOICE_TTS_VOICE", DEFAULT_TTS_VOICE),
        )


def get_voice_provider() -> VoiceProvider:
    """Return the configured voice provider.

    Raises:
        VoiceNotConfiguredError: no API key is configured.
    """
    return OpenAIVoiceProvider.from_env()
