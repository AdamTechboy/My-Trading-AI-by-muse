"""Vision provider adapters for chart reading (Step 4: multi-model).

Two adapters sit behind the existing :class:`VisionProvider`
protocol, so the analysis endpoints never know which vendor read
the chart:

* :class:`OpenAIProvider` — any OpenAI-compatible chat-completions
  endpoint (the pre-Step-4 behaviour, preserved).
  ``OpenAICompatibleVisionProvider`` remains as an alias.
* :class:`AnthropicProvider` — Anthropic's native Messages API
  with base64 image input and forced tool use.

Configuration is by environment variable only — no key and **no
model name** is ever hard-coded in code, tests or fixtures:

* ``ANALYSIS_PRIMARY_PROVIDER`` — ``openai`` (default) or
  ``anthropic``. Put the strongest vision model available to you
  in the primary slot: it reads every chart, while the second
  model only confirms proposed entries.
* ``ANALYSIS_SECOND_PROVIDER`` — optional; same values. When set,
  a second opinion is required before an ENTER call stands (see
  ``analysis.compare_second_opinion``).
* OpenAI: ``OPENAI_API_KEY`` + ``OPENAI_VISION_MODEL`` (both
  required), ``OPENAI_BASE_URL`` (default
  ``https://api.openai.com/v1``).
* Anthropic: ``ANTHROPIC_API_KEY`` + ``ANTHROPIC_MODEL`` (both
  required), ``ANTHROPIC_BASE_URL`` (default
  ``https://api.anthropic.com``), ``ANTHROPIC_MAX_TOKENS``
  (default 4096).

A configured provider missing its key or model env var fails
clearly with :class:`VisionNotConfiguredError` (HTTP 503 at the
endpoint). There is never a hard-coded fallback model and never a
fabricated reading.

Each adapter records ``last_call`` after a call: provider name,
the env-configured model, input/output token counts from the
provider's own usage block (``None`` when the provider reports
none) and latency. ``ai_usage.py`` turns that into the tracked
per-call cost estimate — an estimate, never an exact bill.

The model interprets a chart screenshot and returns structured
observations. It never computes a risk figure: every number it
proposes is validated downstream by the deterministic risk engine
in ``risk_engine.py``.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com"
DEFAULT_TIMEOUT_SECONDS = 90.0
# Anthropic Messages API version header (an API version, not a model).
ANTHROPIC_API_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_MAX_TOKENS = 4096

#: Provider names accepted in ANALYSIS_*_PROVIDER.
PROVIDER_NAMES = ("openai", "anthropic")


class VisionNotConfiguredError(Exception):
    """A configured vision provider is missing key/model env vars."""


NOT_CONFIGURED_MESSAGE = (
    "Vision provider is not configured. Set ANALYSIS_PRIMARY_PROVIDER "
    "plus that provider's key and model env vars on the backend "
    "(OPENAI_API_KEY + OPENAI_VISION_MODEL, or ANTHROPIC_API_KEY + "
    "ANTHROPIC_MODEL — see backend/.env.example). Model names come "
    "from the environment only; there is no hard-coded fallback. "
    "No analysis can run without a configured provider."
)


class VisionProviderError(Exception):
    """The provider call failed — network error, auth error, bad status."""


class VisionParseError(Exception):
    """The model returned output that is not valid structured JSON."""


@dataclass
class VisionImage:
    """One chart image sent to the model, with its label.

    ``label`` names the image in the message — e.g. "D1 — captured
    45s ago" or "M15 — live frame" — so the model can tell the
    frames apart in a multi-timeframe call. Empty for a plain
    single-image call, where there is nothing to distinguish.
    """

    image_bytes: bytes
    mime_type: str
    label: str = ""


class VisionProvider(Protocol):
    """Chart images + one prompt in, one parsed JSON object out.

    ``tools`` is an optional list of OpenAI-compatible function
    definitions (Feature 3): when given, the provider forces one
    tool call and returns its arguments as the JSON object. Each
    adapter translates that shape to its vendor's native tool
    format — callers always pass the one shared shape.

    Adapters also expose ``provider_name``, ``model`` (from env)
    and ``last_call`` (usage/latency of the most recent call).
    """

    provider_name: str
    model: str
    last_call: dict | None

    def analyse(
        self,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        """Send one chart to the model and return its parsed JSON output.

        Raises:
            VisionParseError: the model returned malformed JSON.
            VisionProviderError: the provider call itself failed.
        """
        ...

    def analyse_multi(
        self,
        images: list[VisionImage],
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        """Send several labelled charts in one call and return parsed JSON.

        The images arrive in the order given (highest timeframe first
        for a multi-timeframe call); each is preceded in the message
        by its label text. Same raises as :meth:`analyse`.
        """
        ...


def _require_env(name: str, provider_label: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise VisionNotConfiguredError(
            f"{provider_label} provider is configured but {name} is "
            f"not set on the backend. Set {name} (see "
            "backend/.env.example) — there is no hard-coded "
            "fallback and no analysis can run without it."
        )
    return value


class _BaseProvider:
    """Shared call bookkeeping: identity + last-call usage/latency."""

    provider_name = "unknown"

    def __init__(self, *, model: str) -> None:
        if not model or not model.strip():
            raise VisionNotConfiguredError(
                f"{self.provider_name} provider needs a model name "
                "from the environment; none was given."
            )
        self.model = model.strip()
        self.last_call: dict | None = None

    def _record_call(
        self,
        started: float,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        ok: bool = True,
    ) -> None:
        self.last_call = {
            "provider": self.provider_name,
            "model": self.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "ok": ok,
        }

    def analyse(
        self,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        """One chart, no label — the single-image call."""
        return self.analyse_multi(
            [VisionImage(image_bytes, mime_type)], prompt, tools=tools
        )


class OpenAIProvider(_BaseProvider):
    """OpenAI-compatible chat-completions adapter (original behaviour).

    Sends the image as a base64 data URL. Without ``tools`` it
    forces a JSON response (``response_format: json_object``); with
    ``tools`` it forces one function call instead (the two are
    incompatible on OpenAI-compatible APIs). The returned object is
    parsed strictly — anything that is not valid JSON is a
    :class:`VisionParseError`, never a guessed verdict.
    """

    provider_name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = DEFAULT_OPENAI_BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(model=model)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def analyse_multi(
        self,
        images: list[VisionImage],
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        if not images:
            raise VisionProviderError(
                "vision provider called with no images"
            )
        started = time.monotonic()
        content: list[dict] = [{"type": "text", "text": prompt}]
        for image in images:
            if image.label:
                content.append({"type": "text", "text": image.label})
            data_url = (
                f"data:{image.mime_type};base64,"
                f"{base64.b64encode(image.image_bytes).decode('ascii')}"
            )
            content.append(
                {"type": "image_url", "image_url": {"url": data_url}}
            )
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = {
                "type": "function",
                "function": {"name": tools[0]["function"]["name"]},
            }
        else:
            payload["response_format"] = {"type": "json_object"}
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
            self._record_call(started, ok=False)
            raise VisionProviderError(
                f"vision provider request failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            self._record_call(started, ok=False)
            raise VisionProviderError(
                f"vision provider returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            body = resp.json()
            message = body["choices"][0]["message"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            self._record_call(started, ok=False)
            raise VisionParseError(
                "vision provider returned a response without readable content"
            ) from exc
        usage = body.get("usage") or {}
        self._record_call(
            started,
            input_tokens=_as_int(usage.get("prompt_tokens")),
            output_tokens=_as_int(usage.get("completion_tokens")),
        )
        tool_calls = message.get("tool_calls") or []
        if tool_calls:
            arguments = (
                tool_calls[0].get("function", {}).get("arguments", "")
            )
            return _parse_model_json(arguments)
        content_text = message.get("content")
        if isinstance(content_text, str) and content_text.strip():
            return _parse_model_json(content_text)
        raise VisionParseError(
            "vision provider returned a response without a tool call "
            "or readable content"
        )

    @classmethod
    def from_env(cls) -> "OpenAIProvider":
        """Build from OPENAI_API_KEY + OPENAI_VISION_MODEL (both required)."""
        return cls(
            api_key=_require_env("OPENAI_API_KEY", "OpenAI"),
            model=_require_env("OPENAI_VISION_MODEL", "OpenAI"),
            base_url=os.environ.get(
                "OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL
            ),
        )


#: Pre-Step-4 name, kept so existing imports keep working.
OpenAICompatibleVisionProvider = OpenAIProvider


class AnthropicProvider(_BaseProvider):
    """Anthropic native Messages API adapter with forced tool use.

    Images go as base64 ``image`` content blocks (label text block
    before each, same order as the OpenAI adapter). The shared
    OpenAI-shaped tool definition is translated to Anthropic's
    ``{name, description, input_schema}`` shape and forced with
    ``tool_choice: {type: tool, name: ...}``; the returned object
    is the ``tool_use`` block's ``input``. A reply with plain text
    instead is parsed strictly as JSON (same tolerance as the
    OpenAI adapter); anything else is a :class:`VisionParseError`.
    """

    provider_name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = DEFAULT_ANTHROPIC_BASE_URL,
        max_tokens: int = DEFAULT_ANTHROPIC_MAX_TOKENS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(model=model)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds

    def analyse_multi(
        self,
        images: list[VisionImage],
        prompt: str,
        tools: list[dict] | None = None,
    ) -> dict:
        if not images:
            raise VisionProviderError(
                "vision provider called with no images"
            )
        started = time.monotonic()
        content: list[dict] = [{"type": "text", "text": prompt}]
        for image in images:
            if image.label:
                content.append({"type": "text", "text": image.label})
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": image.mime_type,
                        "data": base64.b64encode(
                            image.image_bytes
                        ).decode("ascii"),
                    },
                }
            )
        payload: dict = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": 0,
            "messages": [{"role": "user", "content": content}],
        }
        if tools:
            function = tools[0].get("function") or {}
            tool_name = function.get("name") or "trading_analysis"
            payload["tools"] = [
                {
                    "name": tool_name,
                    "description": function.get("description", ""),
                    "input_schema": function.get("parameters")
                    or {"type": "object"},
                }
            ]
            payload["tool_choice"] = {"type": "tool", "name": tool_name}
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    f"{self.base_url}/v1/messages",
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": ANTHROPIC_API_VERSION,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            self._record_call(started, ok=False)
            raise VisionProviderError(
                f"vision provider request failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            self._record_call(started, ok=False)
            raise VisionProviderError(
                f"vision provider returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            body = resp.json()
            blocks = body["content"]
            if not isinstance(blocks, list):
                raise TypeError("content is not a list")
        except (KeyError, TypeError, ValueError) as exc:
            self._record_call(started, ok=False)
            raise VisionParseError(
                "vision provider returned a response without readable content"
            ) from exc
        usage = body.get("usage") or {}
        self._record_call(
            started,
            input_tokens=_as_int(usage.get("input_tokens")),
            output_tokens=_as_int(usage.get("output_tokens")),
        )
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tool_input = block.get("input")
                if isinstance(tool_input, dict):
                    return tool_input
                raise VisionParseError(
                    "vision provider tool call input was not an object"
                )
        text = "".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        if text.strip():
            return _parse_model_json(text)
        raise VisionParseError(
            "vision provider returned a response without a tool call "
            "or readable content"
        )

    @classmethod
    def from_env(cls) -> "AnthropicProvider":
        """Build from ANTHROPIC_API_KEY + ANTHROPIC_MODEL (both required)."""
        raw_max = os.environ.get("ANTHROPIC_MAX_TOKENS", "").strip()
        try:
            max_tokens = int(raw_max) if raw_max else DEFAULT_ANTHROPIC_MAX_TOKENS
        except ValueError:
            max_tokens = DEFAULT_ANTHROPIC_MAX_TOKENS
        return cls(
            api_key=_require_env("ANTHROPIC_API_KEY", "Anthropic"),
            model=_require_env("ANTHROPIC_MODEL", "Anthropic"),
            base_url=os.environ.get(
                "ANTHROPIC_BASE_URL", DEFAULT_ANTHROPIC_BASE_URL
            ),
            max_tokens=max(1, max_tokens),
        )


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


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


def build_provider(name: str) -> VisionProvider:
    """Build one adapter by provider name, from the environment.

    Raises:
        VisionNotConfiguredError: unknown name, or the provider's
            key/model env vars are missing (named in the message).
    """
    normalised = (name or "").strip().lower()
    if normalised == "openai":
        return OpenAIProvider.from_env()
    if normalised == "anthropic":
        return AnthropicProvider.from_env()
    raise VisionNotConfiguredError(
        f"Unknown analysis provider {name!r}. Set "
        "ANALYSIS_PRIMARY_PROVIDER / ANALYSIS_SECOND_PROVIDER to "
        f"one of: {', '.join(PROVIDER_NAMES)}."
    )


def get_vision_provider() -> VisionProvider:
    """Return the configured PRIMARY vision provider.

    ``ANALYSIS_PRIMARY_PROVIDER`` defaults to ``openai`` for
    backwards compatibility; the model name never defaults.
    Raises :class:`VisionNotConfiguredError` when the configured
    provider's key/model env vars are missing.
    """
    name = os.environ.get("ANALYSIS_PRIMARY_PROVIDER", "").strip() or "openai"
    return build_provider(name)


def get_second_vision_provider() -> VisionProvider | None:
    """Return the configured SECOND provider, or None when unset.

    ``ANALYSIS_SECOND_PROVIDER`` unset/empty means single-model
    mode (no second opinion). When it IS set but that provider's
    key/model env vars are missing, this raises
    :class:`VisionNotConfiguredError` naming the missing variable
    — a configured-but-broken second opinion must fail clearly,
    never silently degrade to one model.
    """
    name = os.environ.get("ANALYSIS_SECOND_PROVIDER", "").strip()
    if not name:
        return None
    return build_provider(name)
