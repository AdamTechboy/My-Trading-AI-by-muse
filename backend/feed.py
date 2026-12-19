"""Price-feed providers for the monitoring loop (Phase 4 + Step 2).

The monitoring loop needs prices and candles from an authorised
broker or licensed market-data feed — the feed is the source of truth
for prices, never the pixels of a chart screenshot.

Providers behind one interface (``latest_price`` / ``recent_candles``):

* :class:`OandaFeed` — the real provider (Step 2): OANDA v20,
  read-only. It only ever issues GETs to the pricing, instruments
  and candles endpoints. Configured by ``OANDA_API_KEY``,
  ``OANDA_ACCOUNT_ID`` and ``OANDA_BASE_URL`` (practice host by
  default). Candles are cached briefly so the monitor loop does not
  hammer the API.
* :class:`SimulatedFeed` — deterministic, for tests and demos.
* :class:`RestFeedAdapter` — the legacy generic REST skeleton,
  kept as a fallback when only ``FEED_API_KEY`` is configured.
  OANDA wins when both are configured.

Configuration is by environment variable only — no key is ever
committed, and no key ever reaches the client.

Honesty rules, enforced in code:

* **Simulation is labelled, always.** Every price a simulated feed
  returns carries ``simulated: True`` and the label
  ``"SIMULATED — not live market data"``.
* **Live mode with nothing configured refuses.** A live session
  cannot be created without a configured feed (HTTP 503), and a
  live tick with no configured feed is a 503 — it never falls back
  to simulation silently.
* **Never fabricate.** A failed, empty or unreadable provider
  response is a :class:`FeedError`, never a guessed price or candle.
  An instrument or timeframe this module cannot map to OANDA fails
  clearly instead of being guessed.
"""

from __future__ import annotations

import os
import random
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx

SIMULATED_LABEL = "SIMULATED — not live market data"

DEFAULT_FEED_TIMEOUT_SECONDS = 10.0


class FeedNotConfiguredError(Exception):
    """No price feed is configured (no API key in the environment)."""


FEED_NOT_CONFIGURED_MESSAGE = (
    "Price feed is not configured. Set OANDA_API_KEY and "
    "OANDA_ACCOUNT_ID on the backend for the OANDA v20 read-only "
    "feed (see backend/.env.example), or FEED_API_KEY for the "
    "generic REST feed. Live monitoring cannot run without an "
    "authorised broker or licensed market-data feed. Use the "
    "simulated feed for demos and tests instead."
)


class FeedError(Exception):
    """The feed call failed — network error, auth error, bad status."""


class UnmappableSymbolError(FeedError):
    """The instrument has no known OANDA mapping — never guessed."""


class UnsupportedTimeframeError(FeedError):
    """The timeframe has no OANDA granularity — never guessed."""


@dataclass
class Candle:
    """One OHLC candle from the feed."""

    time: str
    open: float
    high: float
    low: float
    close: float
    volume: int | None = None
    complete: bool | None = None


@dataclass
class PriceQuote:
    """One price from the feed, with its honesty label attached.

    ``price`` is the mid price when the provider gives a spread;
    ``bid`` / ``ask`` carry the spread itself when known.
    """

    instrument: str
    price: float
    simulated: bool
    label: str
    bid: float | None = None
    ask: float | None = None
    time: str | None = None
    source: str | None = None


class PriceFeed(Protocol):
    """Latest price + recent candles for an instrument and timeframe."""

    def latest_price(self, instrument: str) -> PriceQuote:
        """The most recent price for the instrument."""
        ...

    def recent_candles(
        self, instrument: str, timeframe: str, limit: int = 20
    ) -> list[Candle]:
        """The most recent candles, oldest first."""
        ...


class SimulatedFeed:
    """A deterministic simulated feed — for tests and demos only.

    Two modes, both deterministic (same inputs, same prices):

    * **Scripted** — ``prices`` is the exact price path, one price
      per tick. ``price_at(i)`` returns ``prices[min(i, len-1)]``:
      the walk holds the last price once the script runs out.
    * **Random walk** — when no script is given, a seeded walk from
      ``start_price``: each step moves by a seeded random amount of
      up to ``step_pips`` pips. The same ``(start_price, seed,
      pip_size)`` always produces the same walk, so a session can be
      replayed exactly.

    Every quote this feed returns is labelled simulated. It must
    never be presented as live market data.
    """

    def __init__(
        self,
        start_price: float = 1.0850,
        *,
        seed: int = 42,
        pip_size: float = 0.0001,
        step_pips: float = 5.0,
        prices: list[float] | None = None,
    ) -> None:
        self.start_price = start_price
        self.seed = seed
        self.pip_size = pip_size
        self.step_pips = step_pips
        self.prices = list(prices) if prices else None

    def price_at(self, index: int) -> float:
        """The price at tick ``index`` (0-based), deterministically."""
        if self.prices is not None:
            if not self.prices:
                return self.start_price
            return self.prices[min(max(index, 0), len(self.prices) - 1)]
        return self._walk_price(index)

    def _walk_price(self, index: int) -> float:
        rng = random.Random(self.seed)
        price = self.start_price
        for _ in range(max(index, 0)):
            # Seeded step: -step_pips .. +step_pips, in whole pips.
            step = rng.randint(-int(self.step_pips), int(self.step_pips))
            price = round(price + step * self.pip_size, 5)
        return price

    def latest_price(self, instrument: str) -> PriceQuote:
        # latest_price without an index is the start price — ticks use
        # price_at(cursor) so the walk advances deterministically.
        return PriceQuote(
            instrument=instrument,
            price=self.start_price,
            simulated=True,
            label=SIMULATED_LABEL,
        )

    def recent_candles(
        self, instrument: str, timeframe: str, limit: int = 20
    ) -> list[Candle]:
        # Candles are derived from the walk: one candle per tick,
        # the open at the walk price, the close at the next walk
        # price (so the series is continuous), and a small
        # deterministic wick each side so the candles have a real
        # range — structure (swings, sweeps, shifts) can actually
        # form, which a flat candle series could never produce.
        # Deterministic: the same (start_price, seed, pip_size)
        # always produces the same candles. Labelled simulated.
        candles: list[Candle] = []
        for i in range(max(limit, 0)):
            open_price = self._walk_price(i)
            close = self._walk_price(i + 1)
            wick_rng = random.Random(self.seed * 1000 + i)
            wick = wick_rng.randint(0, 3) * self.pip_size
            candles.append(
                Candle(
                    time=f"simulated-tick-{i}",
                    open=open_price,
                    high=round(max(open_price, close) + wick, 5),
                    low=round(min(open_price, close) - wick, 5),
                    close=close,
                )
            )
        return candles


class RestFeedAdapter:
    """Legacy generic REST adapter skeleton for a real authorised feed.

    Kept as a fallback when only ``FEED_API_KEY`` is configured;
    :class:`OandaFeed` is the real provider and wins when both
    are configured.

    Expected shapes (adapt to the chosen provider — every provider
    differs, and this skeleton does not pretend otherwise):

    * ``GET {base_url}/price?instrument=EUR/USD``
      → ``{"price": 1.08500}``
    * ``GET {base_url}/candles?instrument=EUR/USD&timeframe=15M&limit=20``
      → ``{"candles": [{"time": "...", "open": ..., "high": ...,
      "low": ..., "close": ...}]}``

    Authentication is a Bearer key (``FEED_API_KEY``). The adapter
    raises :class:`FeedError` on any failure — a failed feed call is
    never silently replaced with a guessed price.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        provider: str = "",
        timeout_seconds: float = DEFAULT_FEED_TIMEOUT_SECONDS,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.provider = provider
        self.timeout_seconds = timeout_seconds

    def _get(self, path: str, params: dict) -> dict:
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(
                    f"{self.base_url}{path}",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    params=params,
                )
        except httpx.HTTPError as exc:
            raise FeedError(f"price feed request failed: {exc}") from exc
        if resp.status_code != 200:
            raise FeedError(
                f"price feed returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise FeedError(
                "price feed returned a response that is not JSON"
            ) from exc
        if not isinstance(data, dict):
            raise FeedError("price feed returned JSON that is not an object")
        return data

    def latest_price(self, instrument: str) -> PriceQuote:
        data = self._get("/price", {"instrument": instrument})
        try:
            price = float(data["price"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FeedError(
                "price feed response has no readable 'price' field "
                "(adapt RestFeedAdapter to the chosen provider's shape)"
            ) from exc
        return PriceQuote(
            instrument=instrument,
            price=price,
            simulated=False,
            label="LIVE — authorised broker / licensed market-data feed",
        )

    def recent_candles(
        self, instrument: str, timeframe: str, limit: int = 20
    ) -> list[Candle]:
        data = self._get(
            "/candles",
            {"instrument": instrument, "timeframe": timeframe, "limit": limit},
        )
        raw = data.get("candles")
        if not isinstance(raw, list):
            raise FeedError(
                "price feed response has no readable 'candles' list "
                "(adapt RestFeedAdapter to the chosen provider's shape)"
            )
        candles: list[Candle] = []
        for item in raw:
            try:
                candles.append(
                    Candle(
                        time=str(item["time"]),
                        open=float(item["open"]),
                        high=float(item["high"]),
                        low=float(item["low"]),
                        close=float(item["close"]),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise FeedError(
                    "price feed returned a candle that could not be read"
                ) from exc
        return candles

    @classmethod
    def from_env(cls) -> "RestFeedAdapter":
        """Build the adapter from the environment.

        Raises:
            FeedNotConfiguredError: no ``FEED_API_KEY`` is set.
        """
        api_key = os.environ.get("FEED_API_KEY", "").strip()
        if not api_key:
            raise FeedNotConfiguredError(FEED_NOT_CONFIGURED_MESSAGE)
        return cls(
            api_key=api_key,
            base_url=os.environ.get("FEED_BASE_URL", "").strip(),
            provider=os.environ.get("FEED_PROVIDER", "").strip(),
        )


# ----------------------------------------------------------------------
# OANDA v20 read-only feed (Step 2)
# ----------------------------------------------------------------------
# Only three read endpoints are ever called, all GETs:
#   GET /v3/accounts/{accountID}/pricing?instruments=EUR_USD
#   GET /v3/accounts/{accountID}/instruments
#   GET /v3/instruments/{instrument}/candles?granularity=M15&count=100&price=M
# Nothing in this section can change account state.

DEFAULT_OANDA_BASE_URL = "https://api-fxpractice.oanda.com"
OANDA_LIVE_LABEL = "LIVE — OANDA v20 read-only feed"
OANDA_PRACTICE_LABEL = "LIVE — OANDA v20 read-only feed (practice)"

# Currency / metal codes the app's plans actually use. A six-letter
# symbol only maps when both halves are in this set — anything else
# fails clearly rather than being guessed into a wrong instrument.
_KNOWN_CODES = {
    "EUR", "USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF",
    "SEK", "NOK", "DKK", "PLN", "HUF", "CZK", "SGD", "HKD",
    "MXN", "ZAR", "TRY", "ILS", "CNH", "THB",
    "XAU", "XAG", "XPT", "XPD",
}

# Index / crypto names the app uses that are not currency pairs.
# Explicit table only — an unlisted name is unmappable, not guessed.
_EXPLICIT_INSTRUMENTS = {
    "US30": "US30_USD",
    "NAS100": "NAS100_USD",
    "SPX500": "SPX500_USD",
    "GER40": "DE30_EUR",
    "DE30": "DE30_EUR",
    "UK100": "UK100_GBP",
    "JP225": "JP225_USD",
    "AUS200": "AU200_AUD",
    "EU50": "EU50_EUR",
    "FR40": "FR40_EUR",
    "HK33": "HK33_HKD",
    "BTCUSD": "BTC_USD",
    "ETHUSD": "ETH_USD",
    "LTCUSD": "LTC_USD",
    "BCHUSD": "BCH_USD",
}

# App timeframe spellings -> OANDA granularity. The app writes
# "15M" / "5M" / "1H" / "4H" / "D1" (number first) and the bridge
# writes "M15" / "H1" (letter first); both are accepted. "1M" is
# one minute in the app's number-first convention — monthly is
# "M", "MN" or "1MN", never "1M".
_GRANULARITIES = {
    "M1": "M1", "1M": "M1",
    "M5": "M5", "5M": "M5",
    "M15": "M15", "15M": "M15",
    "M30": "M30", "30M": "M30",
    "H1": "H1", "1H": "H1",
    "H4": "H4", "4H": "H4",
    "D": "D", "D1": "D", "1D": "D",
    "W": "W", "W1": "W", "1W": "W",
    "M": "M", "MN": "M", "1MN": "M", "MONTHLY": "M",
}

SUPPORTED_GRANULARITIES = ("M1", "M5", "M15", "M30", "H1", "H4", "D", "W", "M")


def oanda_instrument(symbol: str) -> str:
    """Map an app symbol to OANDA form: ``EURUSD``/``EUR/USD`` ->
    ``EUR_USD``, ``XAUUSD`` -> ``XAU_USD``, ``US30`` -> ``US30_USD``.

    Raises :class:`UnmappableSymbolError` for anything without a
    known mapping — the caller must surface that, never guess.
    """
    raw = str(symbol or "").strip().upper()
    if not raw:
        raise UnmappableSymbolError("instrument is empty — nothing to map to OANDA")
    if raw in _EXPLICIT_INSTRUMENTS:
        return _EXPLICIT_INSTRUMENTS[raw]
    # Already OANDA form, e.g. EUR_USD / US30_USD.
    if re.fullmatch(r"[A-Z0-9]+_[A-Z]{3}", raw):
        base, quote = raw.split("_")
        if base in _KNOWN_CODES and quote in _KNOWN_CODES:
            return raw
        if raw in _EXPLICIT_INSTRUMENTS.values():
            return raw
        raise UnmappableSymbolError(
            f"instrument {symbol!r} has no known OANDA mapping"
        )
    compact = raw.replace("/", "").replace("-", "").replace(" ", "")
    if compact in _EXPLICIT_INSTRUMENTS:
        return _EXPLICIT_INSTRUMENTS[compact]
    if len(compact) == 6 and compact.isalpha():
        base, quote = compact[:3], compact[3:]
        if base in _KNOWN_CODES and quote in _KNOWN_CODES:
            return f"{base}_{quote}"
    raise UnmappableSymbolError(
        f"instrument {symbol!r} has no known OANDA mapping — "
        "use a currency/metal pair (EURUSD, XAU/USD) or a listed "
        "index (US30, NAS100, SPX500, GER40)"
    )


def oanda_granularity(timeframe: str) -> str:
    """Map an app timeframe to an OANDA granularity.

    Supports M1, M5, M15, M30, H1, H4, D, W, M (plus the app's
    number-first spellings). Anything else raises
    :class:`UnsupportedTimeframeError`.
    """
    key = str(timeframe or "").strip().upper()
    try:
        return _GRANULARITIES[key]
    except KeyError:
        raise UnsupportedTimeframeError(
            f"timeframe {timeframe!r} has no OANDA granularity — "
            f"supported: {', '.join(SUPPORTED_GRANULARITIES)}"
        ) from None


class OandaFeed:
    """Read-only OANDA v20 market-data provider.

    Live prices (bid/ask/mid), the account's instrument list, and
    historical mid-price candles. Retries transient failures
    (transport errors, HTTP 429, HTTP 5xx) with backoff; a 4xx is
    surfaced immediately with OANDA's reason. Candles are cached
    for ``cache_ttl_seconds`` per instrument/timeframe/count so
    the monitor loop does not hit rate limits. Only completed
    candles are returned unless ``include_incomplete=True`` — the
    structure engine must measure closed bars, not a forming one.
    """

    provider = "oanda"

    def __init__(
        self,
        api_key: str,
        account_id: str,
        base_url: str = DEFAULT_OANDA_BASE_URL,
        timeout_seconds: float = DEFAULT_FEED_TIMEOUT_SECONDS,
        max_retries: int = 2,
        cache_ttl_seconds: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key.strip() or not account_id.strip():
            raise FeedNotConfiguredError(FEED_NOT_CONFIGURED_MESSAGE)
        self.api_key = api_key.strip()
        self.account_id = account_id.strip()
        self.base_url = (base_url or DEFAULT_OANDA_BASE_URL).rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.cache_ttl_seconds = cache_ttl_seconds
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._cache: dict[tuple, tuple[float, list[Candle]]] = {}
        self._cache_lock = threading.Lock()

    @property
    def label(self) -> str:
        if "fxpractice" in self.base_url:
            return OANDA_PRACTICE_LABEL
        return OANDA_LIVE_LABEL

    @classmethod
    def from_env(cls) -> "OandaFeed":
        """Build from ``OANDA_API_KEY`` / ``OANDA_ACCOUNT_ID`` /
        ``OANDA_BASE_URL`` (practice host by default).

        Raises :class:`FeedNotConfiguredError` when the key or the
        account id is missing — the honest 503 upstream.
        """
        api_key = os.environ.get("OANDA_API_KEY", "").strip()
        account_id = os.environ.get("OANDA_ACCOUNT_ID", "").strip()
        if not api_key or not account_id:
            raise FeedNotConfiguredError(FEED_NOT_CONFIGURED_MESSAGE)
        return cls(
            api_key=api_key,
            account_id=account_id,
            base_url=os.environ.get("OANDA_BASE_URL", "").strip()
            or DEFAULT_OANDA_BASE_URL,
        )

    @classmethod
    def is_configured(cls) -> bool:
        return bool(
            os.environ.get("OANDA_API_KEY", "").strip()
            and os.environ.get("OANDA_ACCOUNT_ID", "").strip()
        )

    # ------------------------------------------------------------ HTTP

    def _get(self, path: str, params: dict | None = None) -> dict:
        """One read-only GET with retries on transient failure."""
        url = f"{self.base_url}{path}"
        last_error: FeedError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(
                    timeout=self.timeout_seconds, transport=self._transport
                ) as client:
                    resp = client.get(
                        url,
                        headers={
                            "Authorization": f"Bearer {self.api_key}",
                            "Accept-Datetime-Format": "RFC3339",
                        },
                        params=params or {},
                    )
            except httpx.HTTPError as exc:
                last_error = FeedError(f"OANDA feed request failed: {exc}")
                if attempt < self.max_retries:
                    self._sleep(0.5 * (2 ** attempt))
                    continue
                raise last_error from exc
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise FeedError(
                        "OANDA feed returned a response that is not JSON"
                    ) from exc
                if not isinstance(data, dict):
                    raise FeedError(
                        "OANDA feed returned JSON that is not an object"
                    )
                return data
            detail = resp.text[:500]
            last_error = FeedError(
                f"OANDA feed returned HTTP {resp.status_code}: {detail}"
            )
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if retryable and attempt < self.max_retries:
                delay = 0.5 * (2 ** attempt)
                retry_after = resp.headers.get("Retry-After", "")
                try:
                    delay = min(max(float(retry_after), delay), 5.0)
                except (TypeError, ValueError):
                    pass
                self._sleep(delay)
                continue
            raise last_error
        raise last_error or FeedError("OANDA feed request failed")

    # ------------------------------------------------------------ prices

    def latest_prices(self, instruments: list[str]) -> list[PriceQuote]:
        """Live bid/ask/mid for each instrument, in request order."""
        mapped = [oanda_instrument(item) for item in instruments]
        if not mapped:
            raise FeedError("no instruments given for OANDA pricing")
        data = self._get(
            f"/v3/accounts/{self.account_id}/pricing",
            {"instruments": ",".join(mapped)},
        )
        raw_prices = data.get("prices")
        if not isinstance(raw_prices, list) or not raw_prices:
            raise FeedError(
                "OANDA pricing response has no readable 'prices' list"
            )
        by_instrument = {
            str(item.get("instrument", "")): item
            for item in raw_prices
            if isinstance(item, dict)
        }
        quotes: list[PriceQuote] = []
        for original, name in zip(instruments, mapped):
            item = by_instrument.get(name)
            if item is None:
                raise FeedError(
                    f"OANDA pricing response has no price for {name}"
                )
            if item.get("tradeable") is False:
                raise FeedError(
                    f"OANDA reports {name} as not tradeable right now "
                    f"(status {item.get('status', 'unknown')})"
                )
            try:
                bid = float(item["bids"][0]["price"])
                ask = float(item["asks"][0]["price"])
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise FeedError(
                    f"OANDA pricing response for {name} has no "
                    "readable bid/ask"
                ) from exc
            quotes.append(
                PriceQuote(
                    instrument=original,
                    price=(bid + ask) / 2,
                    simulated=False,
                    label=self.label,
                    bid=bid,
                    ask=ask,
                    time=str(item.get("time") or data.get("time") or "") or None,
                    source="oanda",
                )
            )
        return quotes

    def latest_price(self, instrument: str) -> PriceQuote:
        return self.latest_prices([instrument])[0]

    # ------------------------------------------------------------ instruments

    def instruments(self) -> list[dict]:
        """Instruments available to the account (name/type/display)."""
        data = self._get(f"/v3/accounts/{self.account_id}/instruments")
        raw = data.get("instruments")
        if not isinstance(raw, list):
            raise FeedError(
                "OANDA instruments response has no readable "
                "'instruments' list"
            )
        out: list[dict] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            out.append(
                {
                    "name": str(item["name"]),
                    "type": str(item.get("type", "")),
                    "display_name": str(item.get("displayName", "")),
                    "minimum_size": item.get("minimumTradeSize"),
                    "pip_location": item.get("pipLocation"),
                }
            )
        return out

    # ------------------------------------------------------------ candles

    def recent_candles(
        self,
        instrument: str,
        timeframe: str,
        limit: int = 20,
        *,
        include_incomplete: bool = False,
    ) -> list[Candle]:
        """Most recent mid-price candles, oldest first.

        Only completed candles unless ``include_incomplete`` — the
        forming bar is dropped (one extra bar is requested so the
        caller still gets ``limit`` closed bars). Results are
        cached briefly; a cached copy is returned, never the
        cached list itself.
        """
        if limit < 1:
            raise FeedError(f"candle limit must be at least 1, got {limit}")
        limit = min(limit, 5000)
        name = oanda_instrument(instrument)
        granularity = oanda_granularity(timeframe)
        cache_key = (name, granularity, limit, include_incomplete)
        now = self._clock()
        with self._cache_lock:
            hit = self._cache.get(cache_key)
            if hit is not None and now - hit[0] < self.cache_ttl_seconds:
                return list(hit[1])
        count = limit if include_incomplete else min(limit + 1, 5000)
        data = self._get(
            f"/v3/instruments/{name}/candles",
            {"granularity": granularity, "count": count, "price": "M"},
        )
        candles = self._parse_candles(data, include_incomplete)
        candles = candles[-limit:]
        if not candles:
            raise FeedError(
                f"OANDA returned no completed {granularity} candles "
                f"for {name}"
            )
        with self._cache_lock:
            self._cache[cache_key] = (self._clock(), list(candles))
        return candles

    @staticmethod
    def _parse_candles(
        data: dict, include_incomplete: bool = False
    ) -> list[Candle]:
        """Parse an OANDA candles payload; unreadable = FeedError."""
        raw = data.get("candles")
        if not isinstance(raw, list):
            raise FeedError(
                "OANDA candles response has no readable 'candles' list"
            )
        candles: list[Candle] = []
        for item in raw:
            if not isinstance(item, dict):
                raise FeedError("OANDA returned a candle that is not an object")
            complete = bool(item.get("complete", True))
            if not complete and not include_incomplete:
                continue
            mid = item.get("mid")
            try:
                candle = Candle(
                    time=str(item["time"]),
                    open=float(mid["o"]),
                    high=float(mid["h"]),
                    low=float(mid["l"]),
                    close=float(mid["c"]),
                    volume=int(item["volume"])
                    if item.get("volume") is not None
                    else None,
                    complete=complete,
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise FeedError(
                    "OANDA returned a candle that could not be read"
                ) from exc
            candles.append(candle)
        return candles

    def candles_from(
        self,
        instrument: str,
        timeframe: str,
        from_time: str,
        count: int = 500,
    ) -> list[Candle]:
        """Completed mid candles from ``from_time`` (RFC3339), oldest first.

        Step 5 Scorecard resolution needs the bars *after a past
        call*, however old — ``recent_candles`` cannot reach them
        once the call is older than its window. OANDA's ``from`` +
        ``count`` returns the series starting at that time, so the
        caller knows the history is complete from the call. An
        empty list is a real answer (weekend / call too recent),
        not an error — unlike ``recent_candles`` this never raises
        for "no bars yet". Read-only GET, like every feed call.
        """
        if count < 1:
            raise FeedError(f"candle count must be at least 1, got {count}")
        name = oanda_instrument(instrument)
        granularity = oanda_granularity(timeframe)
        data = self._get(
            f"/v3/instruments/{name}/candles",
            {
                "granularity": granularity,
                "price": "M",
                "from": from_time,
                "count": min(count, 5000),
            },
        )
        return self._parse_candles(data)

    def historical_candles(
        self, instrument: str, timeframe: str, limit: int = 100
    ) -> list[Candle]:
        """Historical completed candles (alias of recent_candles)."""
        return self.recent_candles(instrument, timeframe, limit)


# One process-wide feed instance so the candle cache survives
# across requests (the dependency is resolved per request). Keyed
# by the env configuration so a changed env builds a fresh feed.
_feed_cache: dict[tuple, object] = {}
_feed_cache_lock = threading.Lock()


def clear_price_feed_cache() -> None:
    """Drop the cached feed instance (tests / env changes)."""
    with _feed_cache_lock:
        _feed_cache.clear()


def get_oanda_feed() -> OandaFeed:
    """Return the configured OANDA feed (process-wide, cached).

    Raises :class:`FeedNotConfiguredError` when unconfigured.
    """
    key = (
        "oanda",
        os.environ.get("OANDA_API_KEY", "").strip(),
        os.environ.get("OANDA_ACCOUNT_ID", "").strip(),
        os.environ.get("OANDA_BASE_URL", "").strip(),
    )
    if not key[1] or not key[2]:
        raise FeedNotConfiguredError(FEED_NOT_CONFIGURED_MESSAGE)
    with _feed_cache_lock:
        cached = _feed_cache.get(key)
        if cached is None:
            cached = OandaFeed.from_env()
            _feed_cache.clear()
            _feed_cache[key] = cached
        return cached  # type: ignore[return-value]


def get_price_feed():
    """Return the configured live price feed.

    OANDA (``OANDA_API_KEY`` + ``OANDA_ACCOUNT_ID``) wins; the
    generic REST adapter (``FEED_API_KEY``) is the fallback.

    Raises :class:`FeedNotConfiguredError` when neither is set.
    """
    if OandaFeed.is_configured():
        return get_oanda_feed()
    key = (
        "rest",
        os.environ.get("FEED_API_KEY", "").strip(),
        os.environ.get("FEED_BASE_URL", "").strip(),
        os.environ.get("FEED_PROVIDER", "").strip(),
    )
    if not key[1]:
        raise FeedNotConfiguredError(FEED_NOT_CONFIGURED_MESSAGE)
    with _feed_cache_lock:
        cached = _feed_cache.get(key)
        if cached is None:
            cached = RestFeedAdapter.from_env()
            _feed_cache.clear()
            _feed_cache[key] = cached
        return cached
