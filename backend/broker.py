"""Broker integration — READ-ONLY (Decision D2, 10 Dec 2026).

The co-pilot never places, modifies or cancels orders. There is no
execution path in this product at all: no execution gate, no order
placement, no ``LIVE_TRADING_ENABLED``. This module is only a
read-only view of broker state:

* :class:`PaperBroker` — the paper account summary (simulated
  balance only, labelled PAPER) and the stored paper positions
  (which can only ever be empty now — positions were created by
  filled orders, and no order can be placed).
* :class:`OandaBroker` — a read-only adapter for the OANDA v20 REST
  API on the practice host (``api-fxpractice.oanda.com``).
  Configured only by ``OANDA_API_KEY`` and ``OANDA_ACCOUNT_ID``.
  Without credentials it refuses with HTTP 503. It only ever
  *reads*: account summary and open positions. It can never place,
  modify or cancel anything.

OANDA v20 shapes this adapter expects (see each method's docstring
for the exact mapping):

* ``GET /v3/accounts/{accountID}/summary`` — expected fields
  ``balance``, ``currency``, ``NAV``, ``marginAvailable``.
* ``GET /v3/accounts/{accountID}/openPositions`` — positions are
  expected under ``positions`` with ``long`` / ``short`` sides
  carrying ``units`` and ``averagePrice``.

The open-positions shape for a hedged account is unverified
against a real practice account — adapt
:meth:`OandaBroker.list_positions` to the live shape if needed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

# ----------------------------------------------------------------------
# Errors
# ----------------------------------------------------------------------

BROKER_NOT_CONFIGURED_MESSAGE = (
    "Broker is not configured. Set OANDA_API_KEY and OANDA_ACCOUNT_ID "
    "on the backend (see backend/.env.example) for OANDA practice. "
    "Live broker access is refused without credentials."
)


class BrokerNotConfiguredError(Exception):
    """No broker credentials are configured (no OANDA key/account)."""


class BrokerError(Exception):
    """The broker call failed — network error, auth error, bad status,
    or a response shape this adapter cannot read."""


# ----------------------------------------------------------------------
# Shared shapes
# ----------------------------------------------------------------------

PAPER_LABEL = "PAPER — simulated execution, not a real broker"
LIVE_LABEL = "LIVE — real broker data (OANDA practice)"

DEFAULT_OANDA_BASE_URL = "https://api-fxpractice.oanda.com"
DEFAULT_OANDA_TIMEOUT_SECONDS = 10.0


def oanda_instrument(instrument: str) -> str:
    """``EUR/USD`` -> ``EUR_USD`` (OANDA's instrument format)."""
    return instrument.replace("/", "_").upper()


def from_oanda_instrument(instrument: str) -> str:
    """``EUR_USD`` -> ``EUR/USD``."""
    return instrument.replace("_", "/").upper()


# ----------------------------------------------------------------------
# Paper broker (read-only)
# ----------------------------------------------------------------------


class PaperBroker:
    """Read-only view of the paper account and stored positions.

    The paper account starts at ``PAPER_ACCOUNT_BALANCE`` (default
    10000) and never moves now — it only ever moved by realised
    paper closes, and positions can no longer be closed (or opened)
    by the app. The balance is simulated funds only, always labelled
    PAPER, never a live balance.
    """

    broker_name = "paper"

    def __init__(self, store) -> None:
        self.store = store

    # ------------------------------------------------------------ positions

    def list_positions(
        self, limit: int = 50, *, open_only: bool = False
    ) -> list[dict]:
        return self.store.list_positions(limit=limit, open_only=open_only)

    # ------------------------------------------------------------ account

    def get_account(self) -> dict:
        """Paper account summary — paper balances only, always
        labelled simulated. Never a live balance."""
        account = self.store.get_account()
        open_positions = self.store.list_positions(
            limit=1000, open_only=True
        )
        return {
            "broker": "paper",
            "simulated": True,
            "label": PAPER_LABEL,
            "balance": account["balance"],
            "currency": account["currency"],
            "open_positions": len(open_positions),
            "note": (
                "Paper account — simulated funds only. The app never "
                "places, modifies or cancels orders, so this balance "
                "never moves."
            ),
        }


# ----------------------------------------------------------------------
# OANDA adapter (read-only — see the module docstring)
# ----------------------------------------------------------------------


@dataclass
class OandaBroker:
    """Read-only adapter for the OANDA v20 REST API (practice host).

    Constructed only from ``OANDA_API_KEY`` / ``OANDA_ACCOUNT_ID``
    (see :meth:`from_env`). Every method here is a GET: account
    summary and open positions. Nothing in this class can place,
    modify or cancel an order or a position.
    """

    api_key: str
    account_id: str
    base_url: str = DEFAULT_OANDA_BASE_URL
    timeout_seconds: float = DEFAULT_OANDA_TIMEOUT_SECONDS

    broker_name = "live"

    # ------------------------------------------------------------ setup

    @classmethod
    def from_env(cls) -> "OandaBroker":
        """Build the adapter from the environment.

        Raises:
            BrokerNotConfiguredError: ``OANDA_API_KEY`` or
                ``OANDA_ACCOUNT_ID`` is missing.
        """
        api_key = os.environ.get("OANDA_API_KEY", "").strip()
        account_id = os.environ.get("OANDA_ACCOUNT_ID", "").strip()
        if not api_key or not account_id:
            raise BrokerNotConfiguredError(BROKER_NOT_CONFIGURED_MESSAGE)
        return cls(
            api_key=api_key,
            account_id=account_id,
            base_url=os.environ.get(
                "OANDA_BASE_URL", DEFAULT_OANDA_BASE_URL
            ).strip()
            or DEFAULT_OANDA_BASE_URL,
        )

    @classmethod
    def is_configured(cls) -> bool:
        """True when both OANDA credentials are present in the env."""
        return bool(
            os.environ.get("OANDA_API_KEY", "").strip()
            and os.environ.get("OANDA_ACCOUNT_ID", "").strip()
        )

    # ------------------------------------------------------------ HTTP

    def _request(
        self, method: str, path: str, payload: dict | None = None
    ) -> dict:
        """One v20 call. Raises :class:`BrokerError` on any failure —
        a failed broker call is never silently replaced with a
        guessed result."""
        url = f"{self.base_url.rstrip('/')}{path}"
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.request(
                    method,
                    url,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise BrokerError(f"OANDA request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise BrokerError(
                f"OANDA returned HTTP {resp.status_code}: "
                f"{resp.text[:500]}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise BrokerError(
                "OANDA returned a response that is not JSON"
            ) from exc
        if not isinstance(data, dict):
            raise BrokerError("OANDA returned JSON that is not an object")
        return data

    # ------------------------------------------------------------ positions

    def list_positions(
        self, limit: int = 50, *, open_only: bool = False
    ) -> list[dict]:
        """Open live positions. Expected: ``GET
        /v3/accounts/{id}/openPositions`` returning ``{"positions":
        [...]}`` with each position carrying ``instrument`` and
        ``long`` / ``short`` sides (``units``, ``averagePrice``).
        The returned position ``id`` is the OANDA instrument
        (``EUR_USD``) — OANDA aggregates one position per instrument
        per side. Read-only: nothing here can close a position.
        """
        data = self._request(
            "GET", f"/v3/accounts/{self.account_id}/openPositions"
        )
        raw_positions = data.get("positions")
        if not isinstance(raw_positions, list):
            raise BrokerError(
                "OANDA open-positions response has no readable "
                "'positions' list (adapt OandaBroker.list_positions "
                "to the live shape)"
            )
        out: list[dict] = []
        for raw in raw_positions[:limit]:
            for side in ("long", "short"):
                side_data = raw.get(side) or {}
                try:
                    units = float(side_data.get("units", 0))
                except (TypeError, ValueError):
                    units = 0.0
                if units == 0:
                    continue
                try:
                    avg = float(side_data.get("averagePrice", 0))
                except (TypeError, ValueError):
                    avg = 0.0
                out.append(
                    {
                        "id": str(raw.get("instrument", "")),
                        "broker": "live",
                        "simulated": False,
                        "label": LIVE_LABEL,
                        "order_id": None,
                        "trade_plan_id": None,
                        "strategy_name": None,
                        "direction": "BUY" if side == "long" else "SELL",
                        "instrument": from_oanda_instrument(
                            str(raw.get("instrument", ""))
                        ),
                        "units_lots": round(abs(units) / 100_000, 2),
                        "entry_price": avg,
                        "stop_loss": 0.0,
                        "take_profit": 0.0,
                        "status": "open",
                        "last_price": avg,
                        "unrealised_pnl_r": None,
                        "risk_amount": None,
                        "risk_reward_ratio": None,
                        "exit_price": None,
                        "exit_reason": None,
                        "outcome_r": None,
                        "realised_amount": None,
                        "created_at": "",
                        "updated_at": "",
                        "closed_at": None,
                    }
                )
        return out

    # ------------------------------------------------------------ account

    def get_account(self) -> dict:
        """Live account summary. Expected: ``GET
        /v3/accounts/{id}/summary`` returning ``balance``,
        ``currency``, ``NAV`` and ``marginAvailable``."""
        data = self._request(
            "GET", f"/v3/accounts/{self.account_id}/summary"
        )
        account = data.get("account") or data
        return {
            "broker": "live",
            "simulated": False,
            "label": LIVE_LABEL,
            "balance": account.get("balance"),
            "currency": account.get("currency"),
            "nav": account.get("NAV"),
            "margin_available": account.get("marginAvailable"),
            "note": (
                "Live OANDA practice account — real broker data, "
                "practice funds. Read-only: the app never places, "
                "modifies or cancels orders."
            ),
        }


def get_oanda_broker() -> OandaBroker:
    """Return the configured OANDA adapter.

    Raises:
        BrokerNotConfiguredError: credentials are missing.
    """
    return OandaBroker.from_env()
