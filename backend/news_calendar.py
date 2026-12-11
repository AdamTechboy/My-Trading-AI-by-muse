"""News / economic-calendar guard (audit fix Step 3).

Deterministic code, never the model: scheduled high-impact releases
(CPI, NFP, rate decisions, ...) open a blackout window around the
release time. Inside the window a new ENTER is downgraded to WAIT
with the event named; an open trade gets a warning, never a forced
exit. The guard only ever downgrades — it never upgrades a WAIT.

Provider reality, confirmed 11 Dec 2026 from the providers' own
pricing pages (see docs/NEWS_CALENDAR.md for sources):

* Finnhub free ($0, 60 calls/min) does NOT include the economic
  calendar; it is in Economic-1 ($50/month billed quarterly,
  150 calls/min) or All-In-One.
* Financial Modeling Prep (FMP) Basic free ($0, 250 calls/day)
  does NOT include the Economic Data Releases Calendar ("Not
  included"); Starter ($29/month, $19/month billed yearly,
  300 calls/min, 1-year calendar range) is the cheapest tier
  that does.

So there is no free live calendar. This module implements the
provider interface plus a real FMP adapter (the cheaper unlock)
whose parsing is proven against recorded-shape fixtures in
``test_news_calendar.py``; live verification needs a paid key and
is listed in the checklist's Not done. Until ``CALENDAR_API_KEY``
is set the guard fails CLOSED: news data is reported unavailable
and new ENTERs are blocked unless the plan sets
``news_filter="off"``. "Unconfigured" (no key / unknown provider)
and "provider down" (configured but the call failed, including a
402/403 from a plan without calendar access) are distinct states
in the API and UI — never silently treated as "no events".

Env (server only, never in the client or repo):
``CALENDAR_PROVIDER`` (default ``fmp``), ``CALENDAR_API_KEY``.

Cache: one calendar response covers a 9-day window (yesterday
through +7 days) and is cached in-process for
``CACHE_TTL_SECONDS`` (1 hour). At most ~24 provider calls/day —
far inside FMP Starter's 300 calls/min and Finnhub
Economic-1's 150 calls/min. Event times are UTC end to end; the
UI renders them in Africa/Lagos.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

import httpx

CACHE_TTL_SECONDS = 3600.0
# Window fetched per provider call: enough to cover a blackout
# that started yesterday and the UI's upcoming-events list.
WINDOW_DAYS_BEFORE = 1
WINDOW_DAYS_AFTER = 7

IMPACT_RANK = {"low": 1, "medium": 2, "high": 3}

# ISO currencies the guard recognises in FX pairs. An instrument
# that does not map is a clear failure (fail closed), never a guess.
KNOWN_CURRENCIES = frozenset(
    {
        "USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD",
        "CNH", "CNY", "SEK", "NOK", "DKK", "PLN", "HUF", "CZK",
        "ZAR", "MXN", "SGD", "HKD", "KRW", "INR", "BRL", "TRY",
        "ILS", "THB", "IDR", "PHP", "MYR", "TWD", "RUB", "AED",
        "SAR", "NGN", "KES", "GHS",
    }
)

# Non-FX instruments the app/plan actually uses, mapped to the
# currency whose releases move them. Gold/silver are quoted in USD
# and driven by USD releases; US indices likewise.
_SPECIAL_INSTRUMENTS: dict[str, tuple[str, ...]] = {
    "XAUUSD": ("USD",), "XAU": ("USD",), "GOLD": ("USD",),
    "XAGUSD": ("USD",), "XAG": ("USD",), "SILVER": ("USD",),
    "US30": ("USD",), "DJ30": ("USD",), "WS30": ("USD",),
    "NAS100": ("USD",), "USTEC": ("USD",), "US100": ("USD",),
    "SPX500": ("USD",), "US500": ("USD",), "SP500": ("USD",),
    "GER40": ("EUR",), "DE40": ("EUR",), "DAX40": ("EUR",),
    "UK100": ("GBP",), "FTSE100": ("GBP",),
    "JP225": ("JPY",), "JPN225": ("JPY",),
    "BTCUSD": ("USD",), "ETHUSD": ("USD",),
    "WTIUSD": ("USD",), "WTICOUSD": ("USD",), "XTIUSD": ("USD",),
    "BCOUSD": ("USD",), "XBRUSD": ("USD",),
}


class UnmappableInstrumentError(ValueError):
    """The instrument cannot be mapped to currencies — fail clear."""


class CalendarNotConfiguredError(RuntimeError):
    """No CALENDAR_API_KEY (or unknown provider): unconfigured."""


class CalendarProviderError(RuntimeError):
    """Configured, but the provider call failed: provider down."""


def currencies_for_instrument(instrument: str) -> tuple[str, ...]:
    """Map an instrument to the currencies whose news moves it.

    EUR/USD, EURUSD and EUR_USD all map to (EUR, USD); XAUUSD to
    (USD,); indices to their home currency. A trailing broker
    suffix (EURUSDm, EURUSD.pro) is stripped. Anything else
    raises :class:`UnmappableInstrumentError` — the caller fails
    closed rather than guessing.
    """
    raw = (instrument or "").strip().upper()
    if not raw:
        raise UnmappableInstrumentError("instrument is empty")
    # Strip a broker suffix after '.' (EURUSD.pro) and separators.
    compact = raw.split(".")[0].replace("/", "").replace("_", "").replace("-", "").replace(" ", "")
    if compact in _SPECIAL_INSTRUMENTS:
        return _SPECIAL_INSTRUMENTS[compact]
    # Broker 'm'/'M' suffix on a 6-letter pair (EURUSDM).
    candidate = compact
    if len(candidate) == 7 and candidate.endswith("M"):
        candidate = candidate[:6]
    if len(candidate) == 6:
        base, quote = candidate[:3], candidate[3:]
        if base in KNOWN_CURRENCIES and quote in KNOWN_CURRENCIES:
            if base == quote:
                raise UnmappableInstrumentError(
                    f"instrument {instrument!r} maps to one currency twice"
                )
            return (base, quote)
        # Metal/crypto quoted in a known currency (XAUUSD handled
        # above; this covers e.g. BTCUSD variants already listed).
        if quote in KNOWN_CURRENCIES and base in ("XAU", "XAG", "BTC", "ETH"):
            return (quote,)
    raise UnmappableInstrumentError(
        f"cannot map instrument {instrument!r} to currencies — "
        "news guard fails closed; set news_filter=off on the plan "
        "or use a mappable instrument (FX pair, XAUUSD, US30, ...)"
    )


@dataclass(frozen=True)
class EconomicEvent:
    """One scheduled release. ``starts_at`` is always UTC."""

    name: str
    currency: str
    impact: str  # "high" | "medium" | "low" (normalised)
    starts_at: datetime
    country: str = ""
    actual: float | None = None
    estimate: float | None = None
    previous: float | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "currency": self.currency,
            "country": self.country,
            "impact": self.impact,
            "starts_at_utc": self.starts_at.astimezone(timezone.utc).isoformat(),
            "actual": self.actual,
            "estimate": self.estimate,
            "previous": self.previous,
        }


class CalendarProvider(Protocol):
    """A calendar source. Implementations raise
    :class:`CalendarNotConfiguredError` when unconfigured and
    :class:`CalendarProviderError` when the call fails."""

    name: str

    def fetch_events(
        self, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        ...


def _parse_fmp_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def parse_fmp_events(payload: object) -> list[EconomicEvent]:
    """Parse an FMP economic-calendar payload (recorded shape).

    Rows missing a parseable UTC date, event name or currency are
    skipped — a malformed row must not invent an event. Impact is
    normalised to high/medium/low; an unknown impact string is
    kept at "low" so it cannot open a high-impact blackout by
    accident, and is still visible in the upcoming list when the
    plan's minimum impact allows it.
    """
    if not isinstance(payload, list):
        raise CalendarProviderError(
            "calendar provider returned an unexpected payload shape"
        )
    events: list[EconomicEvent] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        starts_at = _parse_fmp_datetime(row.get("date"))
        name = str(row.get("event") or "").strip()
        currency = str(row.get("currency") or "").strip().upper()
        if starts_at is None or not name or len(currency) != 3:
            continue
        impact_raw = str(row.get("impact") or "").strip().lower()
        impact = impact_raw if impact_raw in IMPACT_RANK else "low"
        events.append(
            EconomicEvent(
                name=name,
                currency=currency,
                impact=impact,
                starts_at=starts_at,
                country=str(row.get("country") or "").strip().upper(),
                actual=_as_float(row.get("actual")),
                estimate=_as_float(row.get("estimate")),
                previous=_as_float(row.get("previous")),
            )
        )
    events.sort(key=lambda e: e.starts_at)
    return events


class FmpCalendarProvider:
    """Financial Modeling Prep economic calendar (real adapter).

    Endpoint: ``GET https://financialmodelingprep.com/stable/economic-calendar``
    with ``from``/``to`` (YYYY-MM-DD, UTC) and ``apikey``. The
    legacy ``api/v3/economic_calendar`` endpoint was retired
    2025-08-31 (403 Legacy Endpoint). Calendar access needs FMP
    Starter or above — a Basic (free) key gets 402, which this
    adapter surfaces as provider-down with the reason named,
    never as an empty calendar. Live verification is Not done
    until a paid key exists (see docs/NEWS_CALENDAR.md).
    """

    name = "fmp"
    BASE_URL = "https://financialmodelingprep.com/stable/economic-calendar"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._api_key = api_key
        self._transport = transport
        self._timeout = timeout_seconds

    @classmethod
    def from_env(cls) -> "FmpCalendarProvider":
        return cls(api_key=os.environ.get("CALENDAR_API_KEY") or None)

    def fetch_events(
        self, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        if not self._api_key:
            raise CalendarNotConfiguredError(
                "CALENDAR_API_KEY is not set — news data unavailable "
                "(unconfigured). FMP's free Basic plan does not "
                "include the economic calendar; Starter or above "
                "is required (see docs/NEWS_CALENDAR.md)."
            )
        params = {
            "from": start.astimezone(timezone.utc).date().isoformat(),
            "to": end.astimezone(timezone.utc).date().isoformat(),
            "apikey": self._api_key,
        }
        try:
            with httpx.Client(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = client.get(self.BASE_URL, params=params)
        except httpx.HTTPError as exc:
            raise CalendarProviderError(
                f"calendar provider unreachable: {exc.__class__.__name__}"
            ) from exc
        if response.status_code in (401, 402, 403):
            raise CalendarProviderError(
                "calendar provider refused the key "
                f"(HTTP {response.status_code}) — the plan likely "
                "does not include the economic calendar "
                "(FMP Basic/free excludes it; Starter+ required)"
            )
        if response.status_code != 200:
            raise CalendarProviderError(
                f"calendar provider returned HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise CalendarProviderError(
                "calendar provider returned non-JSON"
            ) from exc
        return parse_fmp_events(payload)


class FixtureCalendarProvider:
    """Recorded-fixture adapter for tests. Never used in prod."""

    name = "fixture"

    def __init__(self, events: list[EconomicEvent]) -> None:
        self._events = list(events)
        self.calls = 0

    def fetch_events(
        self, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        self.calls += 1
        return [
            e for e in self._events if start <= e.starts_at <= end
        ]


class FailingCalendarProvider:
    """Test double: configured but down."""

    name = "failing"

    def fetch_events(
        self, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        raise CalendarProviderError("calendar provider unreachable: test")


@dataclass
class NewsGuardResult:
    """The guard's verdict for one instrument at one moment.

    ``status``: ``ok`` | ``blackout`` | ``unconfigured`` |
    ``provider_down`` | ``unmappable`` | ``off``.
    ``blocked`` is True when a new ENTER must downgrade to WAIT
    (blackout, or news data unavailable — fail closed).
    ``warning`` is the open-trade message (never a forced exit).
    """

    status: str
    blocked: bool
    instrument: str
    currencies: tuple[str, ...] = ()
    event: EconomicEvent | None = None
    blackout_starts_at: datetime | None = None
    blackout_ends_at: datetime | None = None
    upcoming: list[EconomicEvent] = field(default_factory=list)
    detail: str = ""

    @property
    def warning(self) -> str | None:
        if self.status == "blackout" and self.event is not None:
            return (
                f"news warning: {self.event.currency} "
                f"{self.event.name} at "
                f"{self.event.starts_at.astimezone(timezone.utc).strftime('%H:%M UTC')} "
                "— open trade, no forced exit; expect volatility"
            )
        if self.status in ("unconfigured", "provider_down", "unmappable"):
            return (
                "news warning: news data unavailable "
                f"({self.status}) — open trade, no forced exit"
            )
        return None

    def block_reason(self) -> str:
        """Instruction-grade reason naming event + time (UTC)."""
        if self.status == "blackout" and self.event is not None:
            when = self.event.starts_at.astimezone(timezone.utc)
            ends = (
                self.blackout_ends_at.astimezone(timezone.utc)
                if self.blackout_ends_at
                else when
            )
            return (
                f"news blackout: {self.event.currency} "
                f"{self.event.name} at {when.strftime('%Y-%m-%d %H:%M UTC')} "
                f"({self.event.impact} impact) — WAIT until "
                f"{ends.strftime('%H:%M UTC')}"
            )
        return (
            f"news data unavailable ({self.status}) — WAIT; "
            "new entries are blocked until the calendar is "
            "available or the plan sets news_filter=off. "
            f"{self.detail}".strip()
        )

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "blocked": self.blocked,
            "instrument": self.instrument,
            "currencies": list(self.currencies),
            "detail": self.detail,
            "warning": self.warning,
            "block_reason": self.block_reason() if self.blocked else None,
            "blackout_event": self.event.to_dict() if self.event else None,
            "blackout_starts_at_utc": (
                self.blackout_starts_at.astimezone(timezone.utc).isoformat()
                if self.blackout_starts_at
                else None
            ),
            "blackout_ends_at_utc": (
                self.blackout_ends_at.astimezone(timezone.utc).isoformat()
                if self.blackout_ends_at
                else None
            ),
            "upcoming_events": [e.to_dict() for e in self.upcoming],
            "display_timezone": "Africa/Lagos",
        }


class NewsCalendarService:
    """Cached calendar access + blackout evaluation.

    One process-wide instance (see :func:`get_news_service`) so
    the cache survives across requests and the monitoring loop
    does not hammer the provider on every tick.
    """

    def __init__(
        self,
        provider: CalendarProvider,
        *,
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
        clock=time.monotonic,
    ) -> None:
        self.provider = provider
        self.cache_ttl_seconds = cache_ttl_seconds
        self._clock = clock
        self._cache: tuple[float, list[EconomicEvent]] | None = None
        self._lock = threading.Lock()

    def _events(self, now: datetime) -> list[EconomicEvent]:
        with self._lock:
            hit = self._cache
            if hit is not None and self._clock() - hit[0] < self.cache_ttl_seconds:
                return list(hit[1])
        start = now - timedelta(days=WINDOW_DAYS_BEFORE)
        end = now + timedelta(days=WINDOW_DAYS_AFTER)
        events = self.provider.fetch_events(start, end)
        with self._lock:
            self._cache = (self._clock(), list(events))
        return list(events)

    def clear_cache(self) -> None:
        with self._lock:
            self._cache = None

    def evaluate(
        self,
        *,
        instrument: str,
        news_filter: str = "on",
        blackout_minutes_before: int = 30,
        blackout_minutes_after: int = 15,
        min_impact: str = "high",
        now: datetime | None = None,
    ) -> NewsGuardResult:
        """Evaluate the blackout for ``instrument`` at ``now`` (UTC).

        Window maths: an event at T blocks the inclusive interval
        [T - before, T + after]. Only events in the instrument's
        currencies at or above ``min_impact`` count. Unavailable
        data blocks (fail closed) unless ``news_filter == "off"``.
        """
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if news_filter == "off":
            return NewsGuardResult(
                status="off", blocked=False, instrument=instrument,
                detail="news_filter=off on the plan — guard disabled",
            )
        try:
            currencies = currencies_for_instrument(instrument)
        except UnmappableInstrumentError as exc:
            return NewsGuardResult(
                status="unmappable", blocked=True,
                instrument=instrument, detail=str(exc),
            )
        try:
            events = self._events(now)
        except CalendarNotConfiguredError as exc:
            return NewsGuardResult(
                status="unconfigured", blocked=True,
                instrument=instrument, currencies=currencies,
                detail=str(exc),
            )
        except CalendarProviderError as exc:
            return NewsGuardResult(
                status="provider_down", blocked=True,
                instrument=instrument, currencies=currencies,
                detail=str(exc),
            )
        min_rank = IMPACT_RANK.get((min_impact or "high").lower(), 3)
        relevant = [
            e
            for e in events
            if e.currency in currencies
            and IMPACT_RANK.get(e.impact, 1) >= min_rank
        ]
        upcoming = [e for e in relevant if e.starts_at >= now - timedelta(
            minutes=blackout_minutes_after
        )][:20]
        for event in relevant:
            starts = event.starts_at - timedelta(minutes=blackout_minutes_before)
            ends = event.starts_at + timedelta(minutes=blackout_minutes_after)
            if starts <= now <= ends:
                return NewsGuardResult(
                    status="blackout", blocked=True,
                    instrument=instrument, currencies=currencies,
                    event=event, blackout_starts_at=starts,
                    blackout_ends_at=ends, upcoming=upcoming,
                    detail=(
                        f"{event.currency} {event.name} blackout "
                        f"{starts.strftime('%H:%M')}-"
                        f"{ends.strftime('%H:%M UTC')}"
                    ),
                )
        return NewsGuardResult(
            status="ok", blocked=False, instrument=instrument,
            currencies=currencies, upcoming=upcoming,
            detail="no blackout event in window",
        )


_service_cache: dict[tuple[str, bool], NewsCalendarService] = {}
_service_lock = threading.Lock()


def get_news_service() -> NewsCalendarService:
    """The configured service (process-wide, env-keyed).

    ``CALENDAR_PROVIDER`` currently supports ``fmp`` (default).
    An unknown provider yields a service whose every evaluation
    is ``unconfigured`` with the reason named — fail closed,
    never a silent empty calendar.
    """
    provider_name = (os.environ.get("CALENDAR_PROVIDER") or "fmp").strip().lower()
    has_key = bool(os.environ.get("CALENDAR_API_KEY"))
    key = (provider_name, has_key)
    with _service_lock:
        cached = _service_cache.get(key)
        if cached is not None:
            return cached
        if provider_name == "fmp":
            provider: CalendarProvider = FmpCalendarProvider.from_env()
        else:
            provider = _UnknownProvider(provider_name)
        service = NewsCalendarService(provider)
        _service_cache.clear()
        _service_cache[key] = service
        return service


class _UnknownProvider:
    def __init__(self, name: str) -> None:
        self.name = name

    def fetch_events(
        self, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        raise CalendarNotConfiguredError(
            f"CALENDAR_PROVIDER={self.name!r} is not supported — "
            "news data unavailable (unconfigured). Supported: fmp."
        )


def clear_news_service_cache() -> None:
    """Drop the cached service (tests / env changes)."""
    with _service_lock:
        _service_cache.clear()


def evaluate_for_plan(plan, instrument: str, now: datetime | None = None,
                      service: NewsCalendarService | None = None) -> NewsGuardResult:
    """Evaluate using a TradingPlan's news fields (defaults if a
    plan saved before Step 3 lacks them — pydantic fills them)."""
    svc = service or get_news_service()
    return svc.evaluate(
        instrument=instrument,
        news_filter=getattr(plan, "news_filter", "on"),
        blackout_minutes_before=getattr(plan, "news_blackout_minutes_before", 30),
        blackout_minutes_after=getattr(plan, "news_blackout_minutes_after", 15),
        min_impact=getattr(plan, "news_min_impact", "high"),
        now=now,
    )
