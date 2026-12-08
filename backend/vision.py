"""Vision provider abstraction for chart reading (Phase 2).

The vision model interprets a chart screenshot and returns structured
observations — instrument, structure, zones, a per-rule checklist and
proposed levels. It never computes a risk figure: every number it
proposes is validated downstream by the deterministic risk engine in
``risk_engine.py``.

Configuration is by environment variable only — no key is ever
committed:

* ``OPENAI_API_KEY`` — required. Without it, analysis fails honestly
  with HTTP 503; it never returns a fabricated analysis.
* ``OPENAI_BASE_URL`` — default ``https://api.openai.com/v1``. Any
  OpenAI-compatible chat-completions endpoint works.
* ``OPENAI_VISION_MODEL`` — default ``gpt-4o``.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Protocol

import httpx

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o"
DEFAULT_TIMEOUT_SECONDS = 90.0


class VisionNotConfiguredError(Exception):
    """No vision provider is configured (no API key in the environment)."""


NOT_CONFIGURED_MESSAGE = (
    "Vision provider is not configured. Set OPENAI_API_KEY "
    "on the backend (see backend/.env.example). No analysis "
    "can run without a configured provider."
)


class VisionProviderError(Exception):
    """The provider call failed — network error, auth error, bad status."""


class VisionParseError(Exception):
    """The model returned output that is not valid structured JSON."""


class VisionProvider(Protocol):
    """One chart image + one prompt in, one parsed JSON object out."""

    def analyse(self, image_bytes: bytes, mime_type: str, prompt: str) -> dict:
        """Send the chart to the model and return its parsed JSON output.

        Raises:
            VisionParseError: the model returned malformed JSON.
            VisionProviderError: the provider call itself failed.
        """
        ...


class OpenAICompatibleVisionProvider:
    """A vision provider over any OpenAI-compatible chat-completions API.

    Sends the image as a base64 data URL and forces a JSON response
    (``response_format: json_object``). The returned object is parsed
    strictly — anything that is not valid JSON is a
    :class:`VisionParseError`, never a guessed verdict.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def analyse(self, image_bytes: bytes, mime_type: str, prompt: str) -> dict:
        data_url = (
            f"data:{mime_type};base64,"
            f"{base64.b64encode(image_bytes).decode('ascii')}"
        )
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": data_url},
                        },
                    ],
                }
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise VisionProviderError(
                f"vision provider request failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            raise VisionProviderError(
                f"vision provider returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            content = resp.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise VisionParseError(
                "vision provider returned a response without readable content"
            ) from exc
        return _parse_model_json(content)

    @classmethod
    def from_env(cls) -> "OpenAICompatibleVisionProvider":
        """Build the provider from the environment.

        Raises:
            VisionNotConfiguredError: no ``OPENAI_API_KEY`` is set.
        """
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise VisionNotConfiguredError(NOT_CONFIGURED_MESSAGE)
        return cls(
            api_key=api_key,
            base_url=os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE_URL),
            model=os.environ.get("OPENAI_VISION_MODEL", DEFAULT_MODEL),
        )


def _parse_model_json(content: str) -> dict:
    """Parse the model's reply as a JSON object, strictly.

    The model is instructed to return JSON only, but models sometimes
    wrap it in a markdown fence — that is stripped. Anything else that
    does not parse as a JSON object is a :class:`VisionParseError`.
    """
    text = content.strip()
    if text.startswith("```"):
        # Strip a ```json ... ``` fence if the model added one.
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise VisionParseError(
            "vision model returned output that is not valid JSON"
        ) from exc
    if not isinstance(parsed, dict):
        raise VisionParseError(
            "vision model returned JSON that is not an object"
        )
    return parsed


def get_vision_provider() -> VisionProvider:
    """Return the configured vision provider.

    Raises:
        VisionNotConfiguredError: no API key is configured.
    """
    return OpenAICompatibleVisionProvider.from_env()
