"""Mock vision provider for tests and offline demos (Phase 2).

This provider never calls a real model. It returns a pre-built reading
dict (or raises :class:`VisionParseError` to simulate a model that
returned malformed JSON). It is injected through FastAPI's dependency
override in tests — production code paths never use it unless it is
explicitly injected.

The last prompt it received is kept on ``last_prompt`` so tests can
assert the prompt was built from the active plan. For multi-image
calls the images it received are kept on ``last_images`` as
``(size_bytes, mime_type, label)`` tuples, in the order sent.
"""

from __future__ import annotations

from vision import VisionImage, VisionParseError


class MockVisionProvider:
    """A vision provider that returns a canned reading."""

    def __init__(
        self,
        reading: dict | None = None,
        *,
        raise_parse_error: bool = False,
    ) -> None:
        self._reading = reading if reading is not None else {}
        self.raise_parse_error = raise_parse_error
        self.last_prompt: str | None = None
        self.last_mime_type: str | None = None
        self.last_image_size: int | None = None
        self.last_images: list[tuple[int, str, str]] = []
        # The tool definitions the last call was forced to use
        # (Feature 3), so tests can assert the structured call.
        self.last_tools: list[dict] | None = None

    def analyse(
        self,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        return self.analyse_multi(
            [VisionImage(image_bytes, mime_type)], prompt, tools=tools
        )

    def analyse_multi(
        self,
        images: list[VisionImage],
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        self.last_prompt = prompt
        self.last_tools = tools
        self.last_images = [
            (len(img.image_bytes), img.mime_type, img.label)
            for img in images
        ]
        if images:
            self.last_mime_type = images[0].mime_type
            self.last_image_size = len(images[0].image_bytes)
        if self.raise_parse_error:
            raise VisionParseError(
                "mock provider: model returned malformed JSON"
            )
        return dict(self._reading)
