"""Price-feed provider interface for the monitoring loop (Phase 4).

The monitoring loop needs prices and candles from an authorised
broker or licensed market-data feed — the feed is the source of truth
for prices, never the pixels of a chart screenshot. This module is
the feed half of the provider pattern already used for vision
(``vision.py``): a small interface, a deterministic simulated feed
for tests and demos, and a generic REST adapter skeleton for the real
feed the trader chooses.

Configuration is by environment variable only — no key is ever
committed:

* ``FEED_PROVIDER`` — a label for the chosen feed (e.g. ``oanda``,
  ``broker-name``). Informational; the adapter is generic.
* ``FEED_API_KEY`` — required for live mode. Without it, a live
  session refuses honestly with HTTP 503.
* ``FEED_BASE_URL`` — the feed's REST base URL.

Honesty rules, enforced in code:

* **Simulation is labelled, always.** Every price a simulated feed
  returns carries ``simulated: True`` and the label
  ``"SIMULATED — not live market data"``. Simulated prices are never
  presented as live market data.
* **Live mode with no key refuses.** A live session cannot be
  created without ``FEED_API_KEY`` (HTTP 503), and a live tick with
  no configured feed is a 503 — it never falls back to simulation
  silently.
* **The REST adapter is a skeleton.** It documents the request and
  response shapes it expects (``GET {base}/price?instrument=...``
  returning ``{"price": ...}``, ``GET {base}/candles`` returning
  ``{"candles": [...]}``). A real provider's shapes will differ —
  adapt the adapter to the chosen provider before trading on it.
  Until then, use the simulated feed for demos and tests.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from typing import Protocol

import httpx

SIMULATED_LABEL = "SIMULATED — not live market data"

DEFAULT_FEED_TIMEOUT_SECONDS = 10.0


class FeedNotConfiguredError(Exception):
    """No price feed is configured (no API key in the environment)."""


FEED_NOT_CONFIGURED_MESSAGE = (
    "Price feed is not configured. Set FEED_API_KEY on the backend "
    "(see backend/.env.example). Live monitoring cannot run without "
    "an authorised broker or licensed market-data feed. Use the "
    "simulated feed for demos and tests instead."
)


class FeedError(Exception):
    """The feed call failed — network error, auth error, bad status."""


@dataclass
class Candle:
    """One OHLC candle from the feed."""

    time: str
    open: float
    high: float
    low: float
    close: float


@dataclass
class PriceQuote:
    """One price from the feed, with its honesty label attached."""

    instrument: str
    price: float
    simulated: bool
    label: str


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
    """A generic REST adapter skeleton for a real authorised feed.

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


def get_price_feed() -> RestFeedAdapter:
    """Return the configured live price feed.

    Raises:
        FeedNotConfiguredError: no API key is configured.
    """
    return RestFeedAdapter.from_env()
