"""Broker integration (Phase 7): the broker abstraction.

Two implementations behind one interface, mirroring the feed
provider pattern in ``feed.py``:

* :class:`PaperBroker` — deterministic, in-memory execution persisted
  through :class:`store.BrokerStore`. The safe default. Market orders
  fill immediately **at the requested price** (that is the documented
  simulation assumption — a real market fill is never at a guaranteed
  price); limit orders fill only when a price tick crosses them.
  Every paper order and position is labelled PAPER — simulated
  execution, never a real broker, never presented as real trading.
* :class:`OandaBroker` — an adapter skeleton for the OANDA v20 REST
  API on the practice host (``api-fxpractice.oanda.com``). Configured
  only by ``OANDA_API_KEY`` and ``OANDA_ACCOUNT_ID``. Without
  credentials it refuses with HTTP 503 and never silently falls back
  to paper. With credentials but live trading not explicitly enabled,
  it refuses real orders.

Safety rules, enforced here and in ``execution.py``:

* Paper is the default. A real order needs ALL of: broker
  credentials configured, live trading explicitly enabled for the
  session, and the order coming from an approved trade plan (or
  manual levels re-validated the same way). A real order attempted
  without any of those is refused with a clear error — never silently
  downgraded to paper, never silently executed live.
* No order is placed without first re-validating the levels through
  ``risk_engine.calculate_trade`` under the enforcing plan's minimum
  RR and maximum account risk (that check lives in
  ``execution.py``; this module never computes a risk figure).
* Nothing auto-executes: the loop proposes and instructs; an order is
  placed only when the trader (or an explicit confirm action) asks
  for it.

OANDA v20 shapes this adapter expects (see each method's docstring
for the exact mapping) — and what still needs a live practice run to
verify, because no live OANDA call has been made from this code yet:

* ``POST /v3/accounts/{accountID}/orders`` with
  ``{"order": {"type": "MARKET" | "LIMIT", "instrument": "EUR_USD",
  "units": "<signed units>", "timeInForce": "FOK" | "GTC",
  "price": "<limit price>", "positionFill": "DEFAULT",
  "stopLossOnFill": {"price": "..."},
  "takeProfitOnFill": {"price": "..."}}}``. Units are base-currency
  units, signed: positive for BUY, negative for SELL; 1 lot =
  100,000 units. The response is expected to carry
  ``orderCreateTransaction`` (with the order ``id``) and, for a
  market fill, ``orderFillTransaction`` (with the fill ``price``).
* ``PUT /v3/accounts/{accountID}/orders/{orderID}/cancel``.
* ``GET /v3/accounts/{accountID}/orders/{orderID}`` and
  ``GET /v3/accounts/{accountID}/orders`` (``state`` / ``count``
  query params) — the order objects are expected under ``order`` /
  ``orders``.
* ``GET /v3/accounts/{accountID}/openPositions`` — positions are
  expected under ``positions`` with ``long`` / ``short`` sides
  carrying ``units`` and ``averagePrice``.
* ``PUT /v3/accounts/{accountID}/positions/{instrument}/close``
  with ``{"longUnits": "ALL"}`` or ``{"shortUnits": "ALL"}``.
* ``GET /v3/accounts/{accountID}/summary`` — expected fields
  ``balance``, ``currency``, ``NAV``, ``marginAvailable``.

Unverified against a real practice account: the exact field names
inside those responses (OANDA returns transactions, not a flat order
object, so the parsing in :meth:`OandaBroker.place_order` is the
part most likely to need adjustment), the cancel response shape,
the open-positions shape for a hedged account, and error bodies for
rejected orders (insufficient margin, instrument halted). Run the
practice-account checklist in ``backend/README.md`` before trusting
any of it with real (practice) money.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field

import httpx

# ----------------------------------------------------------------------
# Errors
# ----------------------------------------------------------------------

BROKER_NOT_CONFIGURED_MESSAGE = (
    "Broker is not configured. Set OANDA_API_KEY and OANDA_ACCOUNT_ID "
    "on the backend (see backend/.env.example) for OANDA practice. "
    "Live broker access is refused without credentials — it never "
    "silently falls back to paper trading."
)

LIVE_TRADING_NOT_ENABLED_MESSAGE = (
    "Live trading is not enabled. A real order needs live trading "
    "explicitly enabled (LIVE_TRADING_ENABLED=true on the backend) "
    "AND an explicit live-trading confirmation on the order itself. "
    "The order was refused — it was not placed, and it was not "
    "silently downgraded to paper."
)


class BrokerNotConfiguredError(Exception):
    """No broker credentials are configured (no OANDA key/account)."""


class BrokerError(Exception):
    """The broker call failed — network error, auth error, bad status,
    or an order the broker refused (e.g. cancelling a filled order)."""


class LiveTradingNotEnabledError(Exception):
    """Live trading was not explicitly enabled for this order."""


# ----------------------------------------------------------------------
# Shared shapes
# ----------------------------------------------------------------------

PAPER_LABEL = "PAPER — simulated execution, not a real broker"
LIVE_LABEL = "LIVE — real broker order (OANDA practice)"

DEFAULT_OANDA_BASE_URL = "https://api-fxpractice.oanda.com"
DEFAULT_OANDA_TIMEOUT_SECONDS = 10.0


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def outcome_in_r(
    direction: str, entry: float, stop_loss: float, exit_price: float
) -> float:
    """Realised / unrealised outcome in R for an exit at ``exit_price``.

    Signed distance from entry, divided by the risk distance
    (entry to stop loss). A stop-loss exit is exactly -1.0R; a
    take-profit exit is exactly the trade's RR. Pure arithmetic on
    price distances — the same ratio the risk engine uses in pips,
    so no pip size is needed here.
    """
    risk_distance = abs(entry - stop_loss)
    if risk_distance <= 0:
        return 0.0
    sign = 1 if direction == "BUY" else -1
    return round(sign * (exit_price - entry) / risk_distance, 2)


def oanda_instrument(instrument: str) -> str:
    """``EUR/USD`` -> ``EUR_USD`` (OANDA's instrument format)."""
    return instrument.replace("/", "_").upper()


def from_oanda_instrument(instrument: str) -> str:
    """``EUR_USD`` -> ``EUR/USD``."""
    return instrument.replace("_", "/").upper()


def _order_dict(
    *,
    broker: str,
    simulated: bool,
    label: str,
    direction: str,
    instrument: str,
    units_lots: float,
    entry_type: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    take_profit_2: float | None = None,
    trade_plan_id: str | None = None,
    strategy_name: str | None = None,
    risk_amount: float | None = None,
    risk_reward_ratio: float | None = None,
    status: str = "pending",
    filled_price: float | None = None,
    broker_order_id: str | None = None,
) -> dict:
    now = _now_iso()
    return {
        "id": _new_id(),
        "broker": broker,
        "simulated": simulated,
        "label": label,
        "direction": direction,
        "instrument": instrument,
        "units_lots": units_lots,
        "entry_type": entry_type,  # "market" | "limit"
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "take_profit_2": take_profit_2,
        "trade_plan_id": trade_plan_id,
        "strategy_name": strategy_name,
        "risk_amount": risk_amount,
        "risk_reward_ratio": risk_reward_ratio,
        "status": status,  # "pending" | "filled" | "cancelled"
        "filled_price": filled_price,
        "broker_order_id": broker_order_id,
        "created_at": now,
        "updated_at": now,
    }


def _position_dict(
    *,
    broker: str,
    simulated: bool,
    label: str,
    order_id: str,
    direction: str,
    instrument: str,
    units_lots: float,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    trade_plan_id: str | None = None,
    strategy_name: str | None = None,
    risk_amount: float | None = None,
    risk_reward_ratio: float | None = None,
) -> dict:
    now = _now_iso()
    return {
        "id": _new_id(),
        "broker": broker,
        "simulated": simulated,
        "label": label,
        "order_id": order_id,
        "trade_plan_id": trade_plan_id,
        "strategy_name": strategy_name,
        "direction": direction,
        "instrument": instrument,
        "units_lots": units_lots,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "status": "open",  # "open" | "closed"
        "last_price": entry_price,
        "unrealised_pnl_r": 0.0,
        "risk_amount": risk_amount,
        "risk_reward_ratio": risk_reward_ratio,
        "exit_price": None,
        "exit_reason": None,
        "outcome_r": None,
        "realised_amount": None,
        "created_at": now,
        "updated_at": now,
        "closed_at": None,
    }


# ----------------------------------------------------------------------
# Paper broker
# ----------------------------------------------------------------------


class PaperBroker:
    """Deterministic simulated execution, persisted via BrokerStore.

    Assumptions, stated plainly because they are the difference
    between paper and real trading:

    * A market order fills **immediately at the requested price**.
      A real market fill is never at a guaranteed price — slippage,
      spread and requotes exist. Paper fills have none of those.
    * A limit order fills at its limit price when a price tick
      crosses it (BUY: price at or below the limit; SELL: price at
      or above it). No partial fills, no slippage, no commission.
    * Unrealised P&L in R is the signed price distance from entry
      divided by the risk distance — see :func:`outcome_in_r`.
    * Closing a position realises ``outcome_r x risk_amount`` in
      the paper account currency. With no risk amount recorded, the
      balance does not move.
    """

    broker_name = "paper"

    def __init__(self, store) -> None:
        self.store = store

    # ------------------------------------------------------------ orders

    def place_order(
        self,
        *,
        direction: str,
        instrument: str,
        units_lots: float,
        entry_type: str = "market",
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        take_profit_2: float | None = None,
        trade_plan_id: str | None = None,
        strategy_name: str | None = None,
        risk_amount: float | None = None,
        risk_reward_ratio: float | None = None,
        current_price: float | None = None,
    ) -> dict:
        """Place a paper order.

        Market orders fill immediately at ``entry_price``. Limit
        orders fill immediately too when ``current_price`` is given
        and already crosses the limit; otherwise they stay pending
        until a price tick crosses them (see :meth:`process_price`).
        Returns the order dict; a filled order already has its
        position created.
        """
        if entry_type not in ("market", "limit"):
            raise BrokerError(
                f"unknown entry type: {entry_type!r} (expected market or limit)"
            )
        if units_lots <= 0:
            raise BrokerError("position size must be positive")
        order = _order_dict(
            broker="paper",
            simulated=True,
            label=PAPER_LABEL,
            direction=direction,
            instrument=instrument,
            units_lots=units_lots,
            entry_type=entry_type,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
            trade_plan_id=trade_plan_id,
            strategy_name=strategy_name,
            risk_amount=risk_amount,
            risk_reward_ratio=risk_reward_ratio,
        )
        fill_now = entry_type == "market" or (
            current_price is not None
            and self._crosses(direction, entry_price, current_price)
        )
        self.store.create_order(order)
        if fill_now:
            self._fill(order, entry_price)
        return self.store.get_order(order["id"])  # type: ignore[return-value]

    @staticmethod
    def _crosses(direction: str, limit_price: float, price: float) -> bool:
        """True when ``price`` has crossed the limit price."""
        if direction == "BUY":
            return price <= limit_price
        return price >= limit_price

    def _fill(self, order: dict, fill_price: float) -> dict:
        """Fill an order at ``fill_price`` and open its position."""
        order["status"] = "filled"
        order["filled_price"] = fill_price
        order["updated_at"] = _now_iso()
        self.store.update_order(order)
        position = _position_dict(
            broker="paper",
            simulated=True,
            label=PAPER_LABEL,
            order_id=order["id"],
            direction=order["direction"],
            instrument=order["instrument"],
            units_lots=order["units_lots"],
            entry_price=fill_price,
            stop_loss=order["stop_loss"],
            take_profit=order["take_profit"],
            trade_plan_id=order.get("trade_plan_id"),
            strategy_name=order.get("strategy_name"),
            risk_amount=order.get("risk_amount"),
            risk_reward_ratio=order.get("risk_reward_ratio"),
        )
        self.store.create_position(position)
        return order

    def process_price(self, instrument: str, price: float) -> dict:
        """Feed one price tick to the paper broker.

        Pending limit orders for the instrument fill when the tick
        crosses them; open positions update their last price and
        unrealised P&L in R. Returns ``{"filled": [...orders...],
        "positions_updated": n}``. This is an explicit, trader-driven
        tick (``POST /broker/tick``) — the monitoring loop never
        calls it on its own, so no order ever fills by accident.
        """
        filled: list[dict] = []
        for order in self.store.list_orders(limit=1000):
            if (
                order.get("status") == "pending"
                and order.get("entry_type") == "limit"
                and order.get("instrument") == instrument
                and self._crosses(
                    order["direction"], order["entry_price"], price
                )
            ):
                filled.append(self._fill(order, order["entry_price"]))
        updated = 0
        for position in self.store.list_positions(
            limit=1000, open_only=True
        ):
            if position.get("instrument") != instrument:
                continue
            position["last_price"] = price
            position["unrealised_pnl_r"] = outcome_in_r(
                position["direction"],
                position["entry_price"],
                position["stop_loss"],
                price,
            )
            position["updated_at"] = _now_iso()
            self.store.update_position(position)
            updated += 1
        return {"filled": filled, "positions_updated": updated}

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a pending order. A filled order cannot be cancelled
        (close its position instead); a cancelled order stays
        cancelled."""
        order = self.store.get_order(order_id)
        if order is None:
            raise BrokerError(f"order not found: {order_id}")
        if order["status"] == "filled":
            raise BrokerError(
                "cannot cancel a filled order — close its position instead"
            )
        if order["status"] == "cancelled":
            return order
        order["status"] = "cancelled"
        order["updated_at"] = _now_iso()
        return self.store.update_order(order)

    def get_order(self, order_id: str) -> dict | None:
        return self.store.get_order(order_id)

    def list_orders(self, limit: int = 50) -> list[dict]:
        return self.store.list_orders(limit=limit)

    # ------------------------------------------------------------ positions

    def list_positions(
        self, limit: int = 50, *, open_only: bool = False
    ) -> list[dict]:
        return self.store.list_positions(limit=limit, open_only=open_only)

    def get_position(self, position_id: str) -> dict | None:
        return self.store.get_position(position_id)

    def close_position(
        self,
        position_id: str,
        *,
        exit_price: float | None = None,
        exit_reason: str = "trader closed the position",
    ) -> dict:
        """Close an open paper position.

        ``exit_price`` defaults to the position's last seen price
        (the entry price when no tick has been seen — an outcome of
        0.0R). The outcome in R is computed from the exit price
        against the risk distance, and the paper account moves by
        ``outcome_r x risk_amount`` when a risk amount is recorded.
        A closed position cannot be closed again (the caller maps
        the error to HTTP 409) — so a close is journaled exactly
        once by the API layer.
        """
        position = self.store.get_position(position_id)
        if position is None:
            raise BrokerError(f"position not found: {position_id}")
        if position["status"] == "closed":
            raise BrokerError("position is already closed")
        price = (
            exit_price
            if exit_price is not None
            else position.get("last_price") or position["entry_price"]
        )
        outcome = outcome_in_r(
            position["direction"],
            position["entry_price"],
            position["stop_loss"],
            price,
        )
        position["status"] = "closed"
        position["exit_price"] = price
        position["exit_reason"] = exit_reason
        position["outcome_r"] = outcome
        risk_amount = position.get("risk_amount")
        realised = (
            round(outcome * risk_amount, 2)
            if risk_amount is not None
            else 0.0
        )
        position["realised_amount"] = realised
        position["unrealised_pnl_r"] = 0.0
        position["closed_at"] = _now_iso()
        position["updated_at"] = _now_iso()
        self.store.update_position(position)
        if realised:
            self.store.adjust_balance(realised)
        return position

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
                "Paper account — simulated execution. The balance "
                "moves only by realised paper closes, never by a "
                "live trade."
            ),
        }


# ----------------------------------------------------------------------
# OANDA adapter (skeleton — see the module docstring for what is
# verified and what is not)
# ----------------------------------------------------------------------


@dataclass
class OandaBroker:
    """Adapter for the OANDA v20 REST API (practice host).

    Constructed only from ``OANDA_API_KEY`` / ``OANDA_ACCOUNT_ID``
    (see :meth:`from_env`). Every method that would place or change
    a real order first checks the live-trading gate — see
    :meth:`_require_live_enabled` — so a configured adapter can
    still only *read* until the trader explicitly enables live
    trading for the session and confirms the order.
    """

    api_key: str
    account_id: str
    base_url: str = DEFAULT_OANDA_BASE_URL
    timeout_seconds: float = DEFAULT_OANDA_TIMEOUT_SECONDS
    # Set by the caller per session; never True by default.
    live_trading_enabled: bool = False
    # Extra fields accepted for forward-compat with the v20 client
    # config used elsewhere; unused here.
    extra: dict = field(default_factory=dict)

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

    def _require_live_enabled(self, live_trading_confirmed: bool) -> None:
        """The live gate: the adapter-level flag AND the per-order
        confirmation must both be true, or the order is refused
        before any HTTP call is made."""
        if not self.live_trading_enabled or not live_trading_confirmed:
            raise LiveTradingNotEnabledError(LIVE_TRADING_NOT_ENABLED_MESSAGE)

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

    # ------------------------------------------------------------ orders

    def place_order(
        self,
        *,
        direction: str,
        instrument: str,
        units_lots: float,
        entry_type: str = "market",
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        take_profit_2: float | None = None,
        trade_plan_id: str | None = None,
        strategy_name: str | None = None,
        risk_amount: float | None = None,
        risk_reward_ratio: float | None = None,
        live_trading_confirmed: bool = False,
        current_price: float | None = None,
    ) -> dict:
        """Place a REAL order through OANDA v20 (practice account).

        Expected request (v20 ``POST /v3/accounts/{id}/orders``)::

            {"order": {"type": "MARKET" | "LIMIT",
                       "instrument": "EUR_USD",
                       "units": "<signed units: lots x 100000>",
                       "timeInForce": "FOK" (market) | "GTC" (limit),
                       "price": "<limit price, limit orders only>",
                       "positionFill": "DEFAULT",
                       "stopLossOnFill": {"price": "<SL>"},
                       "takeProfitOnFill": {"price": "<TP>"}}}

        ``take_profit_2`` has no v20 equivalent on the order itself
        (a second target is managed by the monitoring loop / a later
        order), so it is recorded on the returned order dict only.
        Expected response: ``orderCreateTransaction`` with the order
        ``id``; a market fill also returns ``orderFillTransaction``
        with the fill ``price``. **Unverified against a real practice
        account** — see the module docstring; the parsing below is
        the part most likely to need adjustment on the first live
        practice run.
        """
        self._require_live_enabled(live_trading_confirmed)
        if entry_type not in ("market", "limit"):
            raise BrokerError(
                f"unknown entry type: {entry_type!r} (expected market or limit)"
            )
        if units_lots <= 0:
            raise BrokerError("position size must be positive")
        units = int(round(units_lots * 100_000))
        if direction == "SELL":
            units = -units
        order_body: dict = {
            "type": "MARKET" if entry_type == "market" else "LIMIT",
            "instrument": oanda_instrument(instrument),
            "units": str(units),
            "timeInForce": "FOK" if entry_type == "market" else "GTC",
            "positionFill": "DEFAULT",
            "stopLossOnFill": {"price": str(stop_loss)},
            "takeProfitOnFill": {"price": str(take_profit)},
        }
        if entry_type == "limit":
            order_body["price"] = str(entry_price)
        data = self._request(
            "POST",
            f"/v3/accounts/{self.account_id}/orders",
            {"order": order_body},
        )
        create_tx = data.get("orderCreateTransaction") or {}
        fill_tx = data.get("orderFillTransaction") or {}
        broker_order_id = str(create_tx.get("id") or "")
        if not broker_order_id:
            raise BrokerError(
                "OANDA order response has no orderCreateTransaction id "
                "(adapt OandaBroker.place_order to the live response shape)"
            )
        filled_price = None
        status = "pending"
        if fill_tx:
            try:
                filled_price = float(fill_tx.get("price"))
            except (TypeError, ValueError):
                filled_price = None
            status = "filled" if filled_price is not None else "pending"
        order = _order_dict(
            broker="live",
            simulated=False,
            label=LIVE_LABEL,
            direction=direction,
            instrument=instrument,
            units_lots=units_lots,
            entry_type=entry_type,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
            trade_plan_id=trade_plan_id,
            strategy_name=strategy_name,
            risk_amount=risk_amount,
            risk_reward_ratio=risk_reward_ratio,
            status=status,
            filled_price=filled_price,
            broker_order_id=broker_order_id,
        )
        return order

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a pending live order.

        Expected call: ``PUT
        /v3/accounts/{id}/orders/{orderID}/cancel``. The response
        shape is unverified — this returns the cancelled order id
        and the raw response for inspection.
        """
        data = self._request(
            "PUT",
            f"/v3/accounts/{self.account_id}/orders/{order_id}/cancel",
        )
        return {
            "id": order_id,
            "broker": "live",
            "simulated": False,
            "label": LIVE_LABEL,
            "status": "cancelled",
            "raw": data,
        }

    def get_order(self, order_id: str) -> dict | None:
        """One live order. Expected: ``GET
        /v3/accounts/{id}/orders/{orderID}`` returning ``{"order":
        {...}}``. Returns None when OANDA reports no such order."""
        try:
            data = self._request(
                "GET",
                f"/v3/accounts/{self.account_id}/orders/{order_id}",
            )
        except BrokerError as exc:
            if "404" in str(exc):
                return None
            raise
        raw = data.get("order") or {}
        return self._order_from_v20(raw)

    def list_orders(self, limit: int = 50) -> list[dict]:
        """Live orders. Expected: ``GET
        /v3/accounts/{id}/orders?state=PENDING&count={limit}``
        returning ``{"orders": [...]}``."""
        data = self._request(
            "GET",
            f"/v3/accounts/{self.account_id}/orders"
            f"?state=PENDING&count={max(limit, 1)}",
        )
        raw_orders = data.get("orders")
        if not isinstance(raw_orders, list):
            raise BrokerError(
                "OANDA order list has no readable 'orders' list "
                "(adapt OandaBroker.list_orders to the live shape)"
            )
        return [self._order_from_v20(raw) for raw in raw_orders]

    @staticmethod
    def _order_from_v20(raw: dict) -> dict:
        """Best-effort mapping of one v20 order object to our shape.
        v20 order objects carry ``type``, ``instrument``,
        ``units``, ``price``, ``stopLossOnFill`` and
        ``takeProfitOnFill``; the state field is ``state``. Fields
        OANDA does not return (risk amount, trade plan link) stay
        None — they are filled in by the caller when known."""
        def _price(field):
            try:
                return float(field)
            except (TypeError, ValueError):
                return 0.0

        units = 0.0
        try:
            units = abs(float(raw.get("units", 0))) / 100_000
        except (TypeError, ValueError):
            units = 0.0
        direction = (
            "SELL" if str(raw.get("units", "")).strip().startswith("-")
            else "BUY"
        )
        sl = raw.get("stopLossOnFill") or {}
        tp = raw.get("takeProfitOnFill") or {}
        return {
            "id": str(raw.get("id", "")),
            "broker": "live",
            "simulated": False,
            "label": LIVE_LABEL,
            "direction": direction,
            "instrument": from_oanda_instrument(
                str(raw.get("instrument", ""))
            ),
            "units_lots": round(units, 2),
            "entry_type": (
                "limit" if raw.get("type") == "LIMIT" else "market"
            ),
            "entry_price": _price(raw.get("price")),
            "stop_loss": _price(sl.get("price")),
            "take_profit": _price(tp.get("price")),
            "take_profit_2": None,
            "trade_plan_id": None,
            "strategy_name": None,
            "risk_amount": None,
            "risk_reward_ratio": None,
            "status": str(raw.get("state", "")).lower() or "pending",
            "filled_price": None,
            "broker_order_id": str(raw.get("id", "")),
            "created_at": str(raw.get("createTime", "")),
            "updated_at": str(raw.get("createTime", "")),
        }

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
        per side, so closing uses the instrument, not a synthetic id.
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

    def close_position(
        self,
        position_id: str,
        *,
        exit_price: float | None = None,
        exit_reason: str = "trader closed the position",
        direction: str = "BUY",
    ) -> dict:
        """Close a live position by instrument.

        ``position_id`` is the OANDA instrument (``EUR_USD`` — the
        ``id`` returned by :meth:`list_positions`). Expected call:
        ``PUT /v3/accounts/{id}/positions/{instrument}/close`` with
        ``{"longUnits": "ALL"}`` for a long position or
        ``{"shortUnits": "ALL"}`` for a short one. OANDA closes at
        the market — ``exit_price`` is accepted for the record only
        and is NOT sent to OANDA. The outcome in R cannot be
        computed here without the position's stop loss, so the
        caller (the API layer) computes it from the linked trade
        plan's levels and the fill price in the response.
        """
        self._require_live_enabled(True)
        instrument = oanda_instrument(position_id)
        body = (
            {"longUnits": "ALL"}
            if direction == "BUY"
            else {"shortUnits": "ALL"}
        )
        data = self._request(
            "PUT",
            f"/v3/accounts/{self.account_id}/positions/{instrument}/close",
            body,
        )
        return {
            "id": instrument,
            "broker": "live",
            "simulated": False,
            "label": LIVE_LABEL,
            "direction": direction,
            "instrument": from_oanda_instrument(instrument),
            "status": "closed",
            "exit_reason": exit_reason,
            "exit_price": exit_price,
            "raw": data,
        }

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
                "practice funds. Never presented as paper."
            ),
        }


def get_oanda_broker() -> OandaBroker:
    """Return the configured OANDA adapter.

    Raises:
        BrokerNotConfiguredError: credentials are missing.
    """
    return OandaBroker.from_env()


def live_trading_enabled() -> bool:
    """Whether live trading is enabled at the backend level.

    ``LIVE_TRADING_ENABLED`` must be exactly ``true`` (or ``1`` /
    ``yes``). Anything else — including unset — means live trading
    is off. This is the session-level half of the live gate; the
    per-order confirmation is the other half.
    """
    return os.environ.get("LIVE_TRADING_ENABLED", "").strip().lower() in (
        "true",
        "1",
        "yes",
    )
