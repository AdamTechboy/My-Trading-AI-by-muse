"""Pydantic models for Trading AI Phase 1.

These models mirror ``strategy_schema.json`` exactly — the JSON schema is
the contract, these classes are its Python form. Field names, enums and
bounds match the schema, with one deliberate tightening documented below:

* ``minimum_rr`` must be >= 1.0. The schema only requires > 0, but a
  plan that demands less reward than risk (RR below 1:1) is not a
  trading plan — it is a guaranteed way to lose money slowly. The API
  rejects it with a 422. The same bound applies to the schema's
  ``exclusiveMinimum: 0`` examples; the API is stricter on purpose.

No risk numbers are computed here. All arithmetic lives in
``risk_engine.py``.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

from rulebook import validate_strategy_keys


class TradingStyle(str, Enum):
    SCALPING = "Scalping"
    DAY_TRADING = "Day trading"
    SWING_TRADING = "Swing trading"
    POSITION_TRADING = "Position trading"


class Market(str, Enum):
    FOREX = "Forex"
    CRYPTO = "Crypto"
    STOCKS = "Stocks"
    INDICES = "Indices"
    COMMODITIES = "Commodities"
    MULTIPLE = "Multiple"


class StopLossRule(str, Enum):
    BEYOND_INVALIDATION = "beyond_invalidation_point"
    BEYOND_STRUCTURE = "beyond_structure"
    FIXED_PIPS = "fixed_pips"
    ATR_MULTIPLE = "atr_multiple"


# ----------------------------------------------------------------------
# Trade plans (Phase 3)
#
# A trade plan is an approved setup packaged as an executable plan:
# direction, levels, engine numbers and the management rules the
# Phase 4 monitoring loop will later act on. Every number here comes
# from ``risk_engine.calculate_trade`` — this module computes nothing.
# ----------------------------------------------------------------------


class TradePlanStatus(str, Enum):
    PLANNED = "planned"  # created, not yet entered
    ACTIVE = "active"  # entered, trade is open
    MANAGED = "managed"  # open and being managed (partial taken / SL moved)
    CLOSED = "closed"  # exited — outcome in R is recorded


class ManagementRules(BaseModel):
    """Deterministic management rules for one trade plan.

    All trigger prices are derived from the engine numbers: the
    breakeven trigger is entry +/- 1R (one risk distance in the
    trade's favour), the partial is taken at TP1, and the trailing
    rule locks in +1R once TP1 is hit. These are rules, not live
    prices — Phase 4 acts on them as the market moves.
    """

    breakeven_trigger: float = Field(
        description="Price at which the stop loss moves to entry (breakeven): entry +/- 1R."
    )
    breakeven_action: str = "Move stop loss to entry (breakeven)"
    partial_target: float = Field(
        description="Price of the first take-profit target (TP1): the partial is taken here."
    )
    partial_percent: float = Field(
        default=50.0,
        description="% of the position closed at the partial target.",
    )
    partial_action: str = "Close the partial % of the position at TP1"
    trailing_trigger: float = Field(
        description="Price at which trailing starts: TP1."
    )
    trailing_rule: str = Field(
        description="What happens after TP1: move the stop loss to lock in +1R, then trail it behind the latest structure. Never move it further from entry."
    )
    exit_rule: str = Field(
        description="When to exit: a close beyond the invalidation level ends the setup premise."
    )


class TradePlanCreateRequest(BaseModel):
    """Create a trade plan from an approved analysis or manual levels.

    Exactly one source must be given: ``analysis_id`` (the levels,
    instrument and timeframe come from that analysis) or manual
    levels (``direction``, ``instrument``, ``timeframe``, ``entry``,
    ``stop_loss``, ``take_profit``). Either way the levels are
    re-validated by the risk engine under the plan's rules before a
    trade plan is created — a vetoed setup never becomes a plan.
    """

    analysis_id: str | None = None
    strategy_id: str | None = Field(
        default=None,
        description=(
            "Plan to enforce. Defaults to the analysis's plan, or the "
            "active plan for manual levels."
        ),
    )
    direction: str | None = Field(default=None, pattern="^(BUY|SELL)$")
    instrument: str | None = None
    timeframe: str | None = None
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    take_profit_2: float | None = Field(
        default=None,
        description="Optional second target, beyond TP1 in the trade direction.",
    )
    invalidation: float | None = Field(
        default=None,
        description=(
            "Invalidation level. Defaults to the stop loss when not "
            "supplied separately."
        ),
    )
    account_balance: float = Field(default=10000.0, gt=0)
    risk_percent: float = Field(default=1.0, gt=0, le=100)
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)
    partial_percent: float = Field(default=50.0, gt=0, lt=100)
    notes: str = ""


class TradePlanStatusUpdate(BaseModel):
    """Move a trade plan through its lifecycle.

    ``outcome_r`` is required when closing (the realised result in R,
    e.g. +1.5 or -1.0) and must be absent otherwise.
    """

    status: TradePlanStatus
    outcome_r: float | None = None


class TradePlanStatusEntry(BaseModel):
    status: TradePlanStatus
    at: str


# ----------------------------------------------------------------------
# Backtests (Phase 6)
#
# A backtest replays a saved plan over historical candles. The
# request names the plan and the candle source; the engine in
# ``backtest.py`` does the work. ``candle_source`` is "simulated"
# (the deterministic simulated feed — labelled, for tests and
# demos) or "live" (the configured price feed's candles, which
# requires FEED_API_KEY; a live run is a 503 without it).
# ----------------------------------------------------------------------


class BacktestCreateRequest(BaseModel):
    """Run a backtest: replay a saved plan over historical candles."""

    strategy_id: str | None = Field(
        default=None,
        description="Saved plan to test. Defaults to the active plan.",
    )
    instrument: str = Field(default="EUR/USD", min_length=1)
    timeframe: str = Field(default="15M", min_length=1)
    candle_source: str = Field(
        default="simulated",
        pattern="^(simulated|live|supplied)$",
        description=(
            '"simulated" uses the deterministic simulated feed '
            '(labelled); "live" uses the configured price feed; '
            '"supplied" replays the candles in this request — the '
            "MT5 bridge candles the frontend fetched, which the "
            "backend cannot reach itself."
        ),
    )
    candles: list[StructureCandle] | None = Field(
        default=None,
        description=(
            "Candles to replay, oldest first, when candle_source "
            "is 'supplied'. At least 20, at most 500 — the same "
            "bounds as candle_limit. Ignored for other sources."
        ),
    )
    candle_limit: int = Field(
        default=100, ge=20, le=500, description="How many candles to replay."
    )
    account_balance: float = Field(default=10000.0, gt=0)
    risk_percent: float = Field(default=1.0, gt=0, le=100)
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)
    spread_pips: float = Field(
        default=0.0,
        ge=0,
        le=50,
        description=(
            "Spread charged against the entry fill, in pips. 0.0 "
            "is an explicit zero, recorded on the run."
        ),
    )
    slippage_pips: float = Field(
        default=0.0,
        ge=0,
        le=50,
        description=(
            "Adverse slippage on entry and exit fills, in pips. "
            "0.0 is an explicit zero, recorded on the run."
        ),
    )


class StructureCandle(BaseModel):
    """One OHLC candle, as the MT5 bridge returns it.

    The same field shape as ``feed.Candle`` and the frontend's
    ``MT5Candle``. OHLC sanity is enforced: high is the extreme,
    low is the extreme, and every price is finite. A malformed
    candle is a 422 — it is never silently repaired into
    structure.
    """

    time: str = Field(min_length=1)
    open: float
    high: float
    low: float
    close: float

    @field_validator("open", "high", "low", "close")
    @classmethod
    def _finite(cls, value: float) -> float:
        import math

        if not math.isfinite(value):
            raise ValueError("candle prices must be finite numbers")
        return value

    @model_validator(mode="after")
    def _ohlc_shape(self) -> "StructureCandle":
        if self.high < self.low:
            raise ValueError("candle high is below its low")
        if self.high < max(self.open, self.close):
            raise ValueError("candle high is below its open/close")
        if self.low > min(self.open, self.close):
            raise ValueError("candle low is above its open/close")
        return self


class StructureAnalyseRequest(BaseModel):
    """Analyse market structure over supplied MT5 candles.

    The backend cannot reach the MT5 bridge (it lives on the
    user's machine), so the candles arrive in the request body —
    the frontend sends what ``getBridgeCandles`` returned. At
    least 3 candles (no structure can form in fewer), at most
    ``structure.MAX_STRUCTURE_CANDLES``.
    """

    symbol: str = Field(default="", description="e.g. EUR/USD")
    timeframe: str = Field(default="", description="e.g. 15M")
    candles: list[StructureCandle] = Field(
        min_length=3,
        max_length=1000,
        description="Oldest first, in backend Candle shape.",
    )
    liquidity_tolerance: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "Price tolerance for grouping equal highs/lows into "
            "one liquidity pool (0 = exact price match)."
        ),
    )


class TradePlan(BaseModel):
    """A stored, executable trade plan."""

    id: str
    created_at: str
    updated_at: str
    analysis_id: str | None = None
    strategy_id: str
    strategy_name: str
    direction: str
    instrument: str
    timeframe: str
    entry: float
    stop_loss: float
    take_profit: float
    take_profit_2: float | None = None
    invalidation: float
    account_balance: float
    risk_percent: float
    pip_size: float
    pip_value_per_lot: float
    risk_pips: float
    reward_pips: float
    risk_reward_ratio: float
    risk_amount: float
    position_size_lots: float
    reward_pips_2: float | None = None
    risk_reward_ratio_2: float | None = None
    management: ManagementRules
    status: TradePlanStatus = TradePlanStatus.PLANNED
    outcome_r: float | None = None
    closed_at: str | None = None
    status_history: list[TradePlanStatusEntry] = Field(default_factory=list)
    notes: str = ""


# ----------------------------------------------------------------------
# Monitoring sessions (Phase 4)
#
# A monitoring session watches one instrument and timeframe against
# one trading plan, continuously, through the states in
# ``docs/MONITORING_LOOP.md``:
# IDLE -> WATCHING -> WAITING -> CONFIRMATION -> IN_TRADE -> MANAGING
# -> EXITED. The session document holds everything the loop needs:
# the state, the per-rule condition statuses, what is missing while
# WAITING, the engine-validated levels once confirmed, the open
# trade's management triggers, and the append-only instruction log.
# No risk number is computed here — all arithmetic lives in
# ``risk_engine.py``.
# ----------------------------------------------------------------------


class MonitoringState(str, Enum):
    IDLE = "IDLE"
    WATCHING = "WATCHING"
    WAITING = "WAITING"
    CONFIRMATION = "CONFIRMATION"
    IN_TRADE = "IN_TRADE"
    MANAGING = "MANAGING"
    EXITED = "EXITED"


class MonitoringFeedMode(str, Enum):
    SIMULATED = "simulated"
    LIVE = "live"


class MonitoringConditionStatus(BaseModel):
    """One entry condition as last observed on a tick."""

    rule: str
    passed: bool
    evidence: str = ""


class MonitoringInstructionEntry(BaseModel):
    """One line of the append-only instruction log.

    Every instruction names the rule that triggered it — an
    instruction without a rule is a bug, not a feature.
    """

    at: str
    state: MonitoringState
    instruction: str
    rule: str
    reasons: list[str] = Field(default_factory=list)


class MonitoringSessionCreate(BaseModel):
    """Start a monitoring session.

    ``strategy_id`` defaults to the active plan. ``trade_plan_id``
    links an existing trade plan — its levels and management rules
    are what the loop manages once the trade is entered. ``feed_mode``
    is ``simulated`` (deterministic, labelled — for demos and tests)
    or ``live`` (requires FEED_API_KEY on the backend; without it
    session creation is a 503). ``trades_today`` is how many trades
    the trader has already taken today, outside this session — the
    daily limit counts the trader's day, not one session.
    """

    strategy_id: str | None = None
    trade_plan_id: str | None = None
    instrument: str | None = Field(
        default=None,
        description=(
            "Instrument to watch. Defaults to the linked trade plan's "
            "instrument, otherwise EUR/USD."
        ),
    )
    timeframe: str | None = Field(
        default=None,
        description=(
            "Timeframe to watch. Defaults to the linked trade plan's "
            "timeframe, otherwise 15M."
        ),
    )
    feed_mode: MonitoringFeedMode = MonitoringFeedMode.SIMULATED
    account_balance: float = Field(default=10000.0, gt=0)
    risk_percent: float = Field(default=1.0, gt=0, le=100)
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)
    trades_today: int = Field(default=0, ge=0)
    simulation_prices: list[float] | None = Field(
        default=None,
        description=(
            "Optional scripted price path for the simulated feed — "
            "one price per tick. When given, ticks step through it."
        ),
    )
    simulation_seed: int = Field(default=42)
    simulation_start_price: float = Field(default=1.0850)


class MonitoringTickCondition(BaseModel):
    """One entry condition as observed on this tick."""

    rule: str
    passed: bool
    evidence: str = ""


class MonitoringTickRequest(BaseModel):
    """One observation fed to the loop.

    ``price`` comes from the feed when omitted: the simulated feed
    steps its script (or seeded walk) forward one tick, the live
    feed asks the configured provider. ``conditions`` are the
    per-rule observations for this tick (from vision, or entered by
    the trader); ``direction`` is the setup direction the
    observation supports. ``screenshot_analysis_id`` pulls
    conditions, direction and levels from a Phase 2 analysis instead
    of the inline fields. ``invalidation`` is the level that kills
    the forming setup; it defaults to the stop loss.
    """

    price: float | None = None
    conditions: list[MonitoringTickCondition] | None = None
    direction: str | None = Field(default=None, pattern="^(BUY|SELL|NONE)$")
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    htf_bias: str | None = Field(
        default=None,
        pattern="^(bullish|bearish|neutral|conflicting)$",
    )
    excluded_present: list[str] = Field(default_factory=list)
    vision_conflicts_feed: bool = False
    instrument_identifiable: bool = True
    invalidation: float | None = None
    screenshot_analysis_id: str | None = None


class CloseTradeRequest(BaseModel):
    """Close the open trade at the trader's exit price (Feature 11).

    The exit price is the only input — and it is a price, not a
    result. The realised outcome in R is computed by the backend
    risk engine from the session's validated entry/stop loss and
    this exit price; it is never supplied by the caller.
    """

    exit_price: float = Field(gt=0)


class MonitoringSession(BaseModel):
    """A stored monitoring session document."""

    id: str
    created_at: str
    updated_at: str
    strategy_id: str
    strategy_name: str
    trade_plan_id: str | None = None
    instrument: str
    timeframe: str
    feed_mode: MonitoringFeedMode
    feed_label: str
    state: MonitoringState = MonitoringState.WATCHING
    stopped: bool = False
    direction: str | None = None
    conditions: list[MonitoringConditionStatus] = Field(default_factory=list)
    missing_conditions: list[str] = Field(default_factory=list)
    watch_for: str = ""
    kill_conditions: list[str] = Field(default_factory=list)
    levels: dict | None = None
    risk: dict | None = None
    trade: dict | None = None
    vetoes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    trades_today: int = 0
    last_price: float | None = None
    price_simulated: bool = True
    outcome_r: float | None = None
    exit_reason: str | None = None
    account_balance: float = 10000.0
    risk_percent: float = 1.0
    pip_size: float = 0.0001
    pip_value_per_lot: float = 10.0
    simulation_prices: list[float] | None = None
    simulation_seed: int = 42
    simulation_start_price: float = 1.0850
    feed_cursor: int = 0
    invalidation: float | None = None
    # Paused by the trader (voice command or API): the loop holds —
    # ticks are refused with a 409 until resumed. A paused session
    # is not stopped; its state is preserved.
    paused: bool = False
    instruction_log: list[MonitoringInstructionEntry] = Field(
        default_factory=list
    )


# ----------------------------------------------------------------------
# Voice sessions (Phase 5)
#
# A voice session is a push-to-talk (default) or continuous voice
# conversation with the assistant, optionally linked to a monitoring
# session. The assistant's replies come from the grounded command
# handler in ``voice_commands.py`` — never from a free-form model.
# The transcript (trader + assistant turns) is always kept: it is
# the record of what was said, and voice is never the only record of
# an instruction. Audio files are stored only when recording is
# enabled (opt-in, off by default) — see ``store.VoiceSessionStore``.
# ----------------------------------------------------------------------


class VoiceTurn(BaseModel):
    """One turn of a voice conversation."""

    speaker: str  # "trader" | "assistant"
    text: str
    at: str
    # Relative path of the stored audio file, when recording is on
    # (trader audio, or the assistant's spoken reply). None when the
    # turn was not recorded as audio.
    audio_file: str | None = None


class VoiceSessionCreate(BaseModel):
    """Start a voice session.

    ``monitoring_session_id`` links a monitoring session — the voice
    commands are answered from its live state. ``recording_enabled``
    is off by default (opt-in, per docs/VOICE.md). ``mode`` is
    push-to-talk by default; continuous must be explicitly enabled.
    """

    monitoring_session_id: str | None = None
    recording_enabled: bool = False
    mode: str = Field(default="push_to_talk", pattern="^(push_to_talk|continuous)$")


class VoiceSession(BaseModel):
    """A stored voice session document."""

    id: str
    created_at: str
    updated_at: str
    ended_at: str | None = None
    status: str = "active"  # "active" | "ended"
    monitoring_session_id: str | None = None
    recording_enabled: bool = False
    mode: str = "push_to_talk"
    turns: list[VoiceTurn] = Field(default_factory=list)
    journal_entry_ids: list[str] = Field(default_factory=list)


class SpeakRequest(BaseModel):
    """Speak one instruction out loud (spoken alerts)."""

    text: str = Field(min_length=1, max_length=1000)


class VoiceCommandRequest(BaseModel):
    """Send a voice command as text (quick-command buttons).

    Same path as a spoken turn — the transcript is the command text
    — without recording audio. The reply is still synthesised, so
    the trader hears it.
    """

    text: str = Field(min_length=1, max_length=1000)


# ----------------------------------------------------------------------
# Notifications (Phase 5)
#
# In-app by default; an optional webhook (NOTIFY_WEBHOOK_URL)
# forwards them. A notification is created when the monitoring loop
# issues a CONFIRMATION, a management instruction, or an EXITED
# outcome, and when a chart analysis returns a verdict.
# ----------------------------------------------------------------------


class NotificationType(str, Enum):
    CONFIRMATION = "confirmation"
    MANAGEMENT = "management"
    EXIT = "exit"
    ANALYSIS = "analysis"


class Notification(BaseModel):
    """A stored notification."""

    id: str
    created_at: str
    type: NotificationType
    title: str
    body: str
    monitoring_session_id: str | None = None
    trade_plan_id: str | None = None
    analysis_id: str | None = None
    read: bool = False


class TradingPlanCreate(BaseModel):
    """A trading plan as submitted by the trader (no id yet)."""

    name: str = "Default plan"
    trading_style: TradingStyle = TradingStyle.SCALPING
    market: Market = Market.FOREX
    timeframes: list[str] = Field(default=["15M", "5M"], min_length=1)
    strategy: str = "Market structure + liquidity + order blocks"
    # Rulebook strategies the plan selects (Feature 4 — the
    # multi-select Feature 5's Trade Plans page will set). Only
    # these are injected into the analysis prompt. Empty means
    # "derive from the legacy `strategy` text" (see
    # ``rulebook.selected_strategy_keys``) — plans saved before
    # this field existed keep behaving exactly as they did.
    strategies: list[str] = Field(default_factory=list)
    # The trader's own entry rules, in their own words. Injected
    # into the analysis prompt AFTER the generic rulebook rules,
    # under an explicit override marker: where they disagree with
    # a generic rule, the trader's rules win.
    entry_rules: str = ""
    entry_conditions: list[str] = Field(
        default=["liquidity_sweep", "market_structure_shift"], min_length=1
    )

    @field_validator("strategies", mode="after")
    @classmethod
    def _validate_strategies(cls, value: list[str]) -> list[str]:
        """Each selected strategy must exist in the rulebook.

        An unknown key is a 422 — a plan must not select a strategy
        the rulebook cannot inject, or the prompt would silently
        drop it.
        """
        return validate_strategy_keys(value)
    excluded_conditions: list[str] = Field(default_factory=list)
    stop_loss_rule: StopLossRule = StopLossRule.BEYOND_INVALIDATION
    minimum_rr: float = Field(default=2.0, ge=1.0)
    max_account_risk_percent: float = Field(default=1.0, gt=0, le=100)
    max_trades_per_day: int = Field(default=3, ge=1)
    # Maximum NET loss for the day, in R (Feature 3 hard guard).
    # When today's closed trades net to this loss or worse, the
    # guards take no new entries — ENTER downgrades to WAIT, or to
    # STOP TRADING while a trade is open. 2.0R is the default; the
    # trader changes it on the plan, never per call.
    #
    # Feature 5 naming note: the brief calls this "max daily loss %",
    # but R is the enforced unit and stays canonical — the guard sums
    # realised journal outcomes in R, and a % would need a reference
    # balance the plan does not own (balance is per session / per
    # request). No separate % field is stored: at 1% risk per trade,
    # 2R is 2% of the balance; the editor says so. Do not add a %
    # field without also changing the Feature 3 guard to enforce it.
    max_daily_loss_r: float = Field(default=2.0, gt=0)
    # Trading sessions the plan trades (Feature 5). Free-form names
    # the trader recognises — "London", "New York", "Asian". The
    # rulebook's killzones are London and New York, so those are the
    # defaults. A plan that trades no session is meaningless, so at
    # least one is required.
    sessions: list[str] = Field(default=["London", "New York"], min_length=1)
    # Instruments the plan trades, e.g. ["EUR/USD", "GBP/USD"].
    instruments: list[str] = Field(default=["EUR/USD"], min_length=1)
    # The trader's own notes — bad habits to watch, reminders.
    notes: str = Field(default="", max_length=2000)

    @field_validator("sessions", "instruments", mode="after")
    @classmethod
    def _validate_list_items(cls, value: list[str]) -> list[str]:
        """Session / instrument entries must be non-blank, short text."""
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("entries must not be blank")
        if any(len(item) > 50 for item in cleaned):
            raise ValueError("entries must be 50 characters or fewer")
        return cleaned


class TradingPlan(TradingPlanCreate):
    """A stored trading plan: the submitted fields plus its id."""

    id: str


class TradingPlanOut(TradingPlan):
    """A stored plan as returned by the API, with its active flag."""

    active: bool = False


class RiskRequest(BaseModel):
    direction: str = Field(pattern="^(BUY|SELL)$")
    entry: float
    stop_loss: float
    take_profit: float
    account_balance: float = Field(gt=0)
    risk_percent: float = Field(gt=0, le=100)
    min_rr: float = Field(default=2.0, gt=0)
    max_risk_percent: float | None = None
    # Manual overrides. When omitted, pip size and pip value are
    # derived from ``symbol`` by the risk engine (JPY 0.01, XAU/USD
    # 0.1, indices 1; USDxxx pairs divide by ``price``; crosses need
    # ``quote_rate`` or the MT5 tick value, otherwise the response
    # carries rate_needed instead of a guessed lot size). With
    # neither a symbol nor overrides, the historical defaults
    # 0.0001 / $10.00 apply.
    pip_size: float | None = Field(default=None, gt=0)
    pip_value_per_lot: float | None = Field(default=None, gt=0)
    symbol: str | None = None
    price: float | None = Field(
        default=None,
        gt=0,
        description="Current price of ``symbol`` — needed to size USDxxx pairs.",
    )
    quote_rate: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Price of one unit of the quote currency in account "
            "currency — needed to size crosses (e.g. GBP/USD for EUR/GBP)."
        ),
    )
    tick_value: float | None = Field(
        default=None,
        gt=0,
        description="MT5 SYMBOL_TRADE_TICK_VALUE for one lot — needed for indices.",
    )
    tick_size: float | None = Field(
        default=None,
        gt=0,
        description="MT5 SYMBOL_TRADE_TICK_SIZE — used with tick_value.",
    )
    strategy_id: str | None = Field(
        default=None,
        description=(
            "Optional id of a saved plan. When given, the calculation "
            "uses that plan's minimum RR and maximum account risk % for "
            "vetoes, and the response names the plan enforced."
        ),
    )


# ----------------------------------------------------------------------
# Broker orders (Phase 7)
#
# An order is placed only through the execution gate
# (``execution.py``): from an approved trade plan, or from manual
# levels re-validated the same way. Paper is the default; a live
# order needs credentials configured, live trading explicitly
# enabled, and ``live_trading_confirmed`` true on the order itself.
# ----------------------------------------------------------------------


class BrokerOrderCreate(BaseModel):
    """Place an order through the execution gate.

    Exactly one source: ``trade_plan_id`` (the levels, instrument
    and sizing come from that plan) or manual levels (``direction``,
    ``instrument``, ``entry``, ``stop_loss``, ``take_profit``).
    ``broker`` is ``paper`` by default; ``live`` is refused without
    credentials (503) or without live trading enabled + confirmed
    (403) — never silently downgraded to paper.
    """

    trade_plan_id: str | None = None
    strategy_id: str | None = Field(
        default=None,
        description=(
            "Plan to enforce for manual levels. Defaults to the "
            "active plan."
        ),
    )
    broker: str = Field(default="paper", pattern="^(paper|live)$")
    entry_type: str = Field(default="market", pattern="^(market|limit)$")
    direction: str | None = Field(default=None, pattern="^(BUY|SELL)$")
    instrument: str | None = None
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    take_profit_2: float | None = None
    account_balance: float = Field(default=10000.0, gt=0)
    risk_percent: float = Field(default=1.0, gt=0, le=100)
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)
    current_price: float | None = Field(
        default=None,
        description=(
            "Current price, when known. A limit order fills "
            "immediately when this price already crosses it."
        ),
    )
    live_trading_confirmed: bool = Field(
        default=False,
        description=(
            "Explicit confirmation that this is a REAL broker order. "
            "Required for live orders, ignored for paper."
        ),
    )


class BrokerPositionCloseRequest(BaseModel):
    """Close a broker position.

    ``exit_price`` defaults to the position's last seen price (the
    entry price when no tick has been seen — an outcome of 0.0R).
    """

    exit_price: float | None = None
    exit_reason: str = "trader closed the position"
    direction: str | None = Field(
        default=None,
        pattern="^(BUY|SELL)$",
        description=(
            "Required only for a live close: OANDA closes by "
            "instrument and side (long/short)."
        ),
    )


class BrokerTickRequest(BaseModel):
    """Feed one price tick to the paper broker (fills pending limit
    orders whose limit the tick crosses, updates open positions'
    unrealised P&L in R). An explicit trader-driven tick — the
    monitoring loop never calls it on its own."""

    instrument: str = Field(min_length=1)
    price: float


# ----------------------------------------------------------------------
# The seeded default plan — the brief's example, exactly as specified.
# Kept here (not only in the seed JSON) so the store can always fall
# back to it when no data files exist yet.
# ----------------------------------------------------------------------

DEFAULT_PLAN_ID = "default"

DEFAULT_PLAN = TradingPlan(
    id=DEFAULT_PLAN_ID,
    name="Default plan",
    trading_style=TradingStyle.SCALPING,
    market=Market.FOREX,
    timeframes=["15M", "5M"],
    strategy="Market structure + liquidity + order blocks",
    strategies=["ict", "smc"],
    entry_rules="",
    entry_conditions=["liquidity_sweep", "market_structure_shift"],
    excluded_conditions=[],
    stop_loss_rule=StopLossRule.BEYOND_INVALIDATION,
    minimum_rr=2.0,
    max_account_risk_percent=1.0,
    max_trades_per_day=3,
    max_daily_loss_r=2.0,
    sessions=["London", "New York"],
    instruments=["EUR/USD"],
    notes="",
)
