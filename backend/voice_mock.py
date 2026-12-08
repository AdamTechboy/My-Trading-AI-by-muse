"""Mock voice provider for tests and offline demos (Phase 5).

This provider never calls a real model. ``transcribe`` returns a
pre-built transcript; ``synthesize`` returns canned audio bytes
(the reply text, prefixed, so tests can tell the audio came from
this provider). It is injected through FastAPI's dependency
override in tests — production code paths never use it unless it
is explicitly injected.

The last transcript and the last synthesised text are kept on
``last_transcript`` / ``last_synthesised_text`` so tests can assert
what the provider was asked to do.
"""

from __future__ import annotations


class MockVoiceProvider:
    """A voice provider that returns canned transcripts and audio."""

    def __init__(
        self,
        transcript: str = "",
        *,
        audio_prefix: bytes = b"MOCK-AUDIO:",
    ) -> None:
        self.transcript = transcript
        self.audio_prefix = audio_prefix
        self.last_audio_size: int | None = None
        self.last_mime_type: str | None = None
        self.last_synthesised_text: str | None = None
        self.transcribe_calls = 0
        self.synthesize_calls = 0

    def transcribe(self, audio_bytes: bytes, mime_type: str) -> str:
        self.transcribe_calls += 1
        self.last_audio_size = len(audio_bytes)
        self.last_mime_type = mime_type
        return self.transcript

    def synthesize(self, text: str) -> tuple[bytes, str]:
        self.synthesize_calls += 1
        self.last_synthesised_text = text
        return self.audio_prefix + text.encode("utf-8"), "audio/mpeg"
