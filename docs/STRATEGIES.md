# Strategy Library

Strategies are data, not hard-coded branches. Each strategy is a
registry entry (see `backend/strategy_schema.json` and the registry
format at the bottom of this file) defining its concepts, entry
conditions, confirmation rules, invalidation point and stop-loss
rule. The engine evaluates every setup against the trader's saved
plan only.

The operational rules for each strategy live in code in
`backend/rulebook.py` — that module is the source of truth for what
goes into the analysis prompt. This document explains the same
rules in the same order. If the two ever disagree, the rulebook
module wins and this document must be fixed to match it.

Shipped first: **ICT** and **SMC**. Both are price-action, liquidity
and market-structure frameworks. They overlap heavily; the
differences are in vocabulary and in which confirmation each trader
demands. Price action, supply and demand, Fibonacci, Wyckoff and
trend following are also in the rulebook — a plan selects any
combination of the seven, and only the selected strategies are
injected into the analysis prompt.

## How the rulebook reaches the model (Feature 4)

- The active plan selects strategies (`strategies` — a multi-select
  list of rulebook keys: `ict`, `smc`, `price_action`,
  `supply_demand`, `fibonacci`, `wyckoff`, `trend_following`).
  Only those strategies' rules are injected into the analysis
  prompt, in rulebook order (ICT, SMC, price action, supply and
  demand, Fibonacci, Wyckoff, trend following).
- The universal rules always follow the selected strategies.
- The trader's own entry rules (`entry_rules` — free text on the
  plan) are injected AFTER the generic rules, under the marker
  `TRADER'S OWN ENTRY RULES — THESE OVERRIDE ALL GENERIC RULES
  ABOVE`. Where the trader's rules and a generic rule disagree, the
  trader's rules win. Where the trader's rules are silent, the
  generic rules still apply.
- A plan saved before the `strategies` field existed, or one with
  an empty selection, falls back to mapping its legacy `strategy`
  text (a name mentioning ICT/SMC/Wyckoff/price action/supply and
  demand/Fibonacci/trend maps to that strategy); a name matching
  none of them falls back to ICT + SMC — which is what the prompt
  injected before the rulebook existed.
- Fibonacci levels are computed by the backend from the swing
  anchors the model gives (`from` / `to`), never by the model.
  The model gives the anchor; the backend gives the prices.

## Shared foundations

### Market structure

- **Higher highs / higher lows** = bullish structure. **Lower highs /
  lower lows** = bearish structure.
- A **swing high** is a high with lower highs on both sides; a **swing
  low** is a low with higher lows on both sides.
- Structure is read top-down: daily/4H bias first, then 1H, then the
  execution timeframe. A lower-timeframe signal against higher-timeframe
  structure is not a setup — it is a veto (or a wait).

### Liquidity

- Liquidity is where stop losses cluster: above swing highs (buy-side
  liquidity) and below swing lows (sell-side liquidity), and around
  obvious equal highs / equal lows.
- A **liquidity sweep** (also called a stop hunt / raid) is a move that
  takes out that liquidity and then closes back — the sweep itself is
  not an entry signal. It is the first half of a setup; the second half
  is what price does after the sweep.

### Market structure shift (MSS)

- A **market structure shift** is the first break of structure against
  the previous direction after a sweep: in a bearish move, price sweeps
  the lows, then breaks above the last lower high. That break is the
  shift.
- No shift, no entry. The shift is the confirmation that the sweep was
  a reversal attempt rather than continuation.

### Order blocks (OB)

- An **order block** is the last opposing candle (or zone) before a
  strong impulsive move (displacement) away from a level. Bullish OB:
  the last down candle before a strong move up. Bearish OB: the last up
  candle before a strong move down.
- Entries are taken on a **retest/tap of the order block**, not in the
  middle of the move. If price never returns to the block, there is no
  entry — do not chase.

### Fair value gaps (FVG)

- An **FVG** is a three-candle imbalance: the gap between the first
  candle's high and the third candle's low (bullish) or the first
  candle's low and the third candle's high (bearish). It marks a zone
  where price moved too fast and may return to "fill".
- FVGs are used as entry zones (on a tap) and as targets. An FVG that
  has been fully filled is spent.

### Displacement

- **Displacement** is a strong, impulsive move away from a level,
  usually with large-bodied candles and FVGs left behind. It is the
  evidence that the order block / shift is real. A weak, overlapping
  move is not displacement — and without displacement, the setup is
  not confirmed.

### Invalidation

- Every setup has an **invalidation point**: the level which, if price
  closes beyond it, proves the idea wrong. The stop loss goes beyond
  the invalidation point — never inside it, never at a round number
  chosen for comfort.
- If the stop loss required by the invalidation point makes the
  risk-to-reward fall below the plan's minimum, the setup is vetoed.
  Do not move the stop loss closer to "make the numbers work".

## ICT (Inner Circle Trader)

Core ICT concepts (rulebook selection is by plan keys in code; this list is the concept catalogue, not a runtime registry):

1. **Bias (HTF):** daily/4H market structure + premium vs discount.
   Price in premium (upper half of the dealing range) favours shorts;
   price in discount (lower half) favours longs. The bias follows the
   draw on liquidity: bullish when the higher timeframe is drawing
   price toward buy-side liquidity (above the highs), bearish when
   toward sell-side liquidity (below the lows).
2. **Premium / discount:** the dealing range runs from the last swing
   low to the last swing high; its 50% line (equilibrium) splits it.
   When bullish, buy ONLY in discount; when bearish, sell ONLY in
   premium. A long in premium or a short in discount is not a setup.
3. **Liquidity:** identify the pool the market is likely to sweep
   (equal highs/lows, recent swing highs/lows, session highs/lows —
   London/New York session levels matter in ICT).
4. **Sweep:** wait for the liquidity raid — price wicks through the
   pool and closes back. The sweep is not an entry.
5. **Market structure shift:** after the sweep, the shift confirms
   intent — and only with displacement (a strong impulsive move with
   large-bodied candles and FVGs left behind). A weak, overlapping
   break is not displacement, and without displacement there is no
   MSS.
6. **FVG / order block:** the entry zone is the FVG or OB created by
   the displacement. Consequent encroachment (CE) is the 50% line of
   the FVG: if price closes beyond the CE into the gap, the FVG is
   invalidated as an entry zone. A **breaker** is an order block
   that failed — price closed through it and it flipped role; trade
   its retest in the new role.
7. **OTE (optimal trade entry):** the 62%-79% retracement zone of the
   dealing range / impulse leg. The entry retrace should land in the
   OTE zone overlapping an FVG or OB — that confluence is the entry.
8. **Entry model, in order:** (1) sweep of the liquidity pool,
   (2) displacement + MSS, (3) retrace into the FVG/OB (OTE zone).
   All three, in that order. If any step is missing, the status is
   WAIT.
9. **Stop loss:** beyond the sweep swing (the invalidation point).
10. **Target:** the next liquidity pool in the direction of the trade
    (the opposing liquidity), or the next HTF level. Minimum RR from
    the plan (default 1:2).
11. **Time:** ICT places weight on session timing (killzones, New
    York time): London 02:00-05:00, New York AM 07:00-10:00, silver
    bullets 03:00-04:00, 10:00-11:00, 14:00-15:00. Setups inside a
    killzone carry more weight; a setup outside one is weaker. Only
    when the plan lists a killzone as an entry condition is a setup
    outside it vetoed.

**No sweep / no displacement / no MSS = WAIT.**

## SMC (Smart Money Concepts)

SMC uses the same structure and liquidity logic with its own
vocabulary. Core checks:

1. **Structure:** BOS (break of structure = continuation) vs CHoCH
   (change of character = potential reversal). A BOS is a candle
   BODY close beyond the last swing with the trend; a CHoCH is the
   FIRST body close against the trend. Wick-only breaks are
   liquidity grabs, not BOS/CHoCH.
2. **Internal vs swing structure:** internal structure is the minor
   breaks inside one swing leg; swing structure is the higher/lower
   highs and lows that set the bias. Trade off swing structure; use
   internal structure only for timing inside a point of interest.
3. **Strong / weak highs and lows:** a high/low that caused a BOS is
   strong (protected); one that failed to cause a BOS is weak (the
   liquidity the market will likely sweep next).
4. **Liquidity grab:** sweep of equal highs/lows or a swing point.
5. **Valid point of interest (POI):** a supply/demand zone or order
   block counts only if ALL hold: (a) it caused a BOS/CHoCH when
   price left it, (b) it left an imbalance (FVG) behind, (c) it is
   unmitigated, (d) it sits in the correct premium/discount half
   for the direction.
6. **Wait for inducement:** before the real move, price often makes
   a small liquidity grab (inducement) into or just past the POI.
   Do not enter on the inducement — wait for price to return to
   the POI after it.
7. **LTF CHoCH inside the POI:** entry needs a lower-timeframe
   CHoCH inside the POI — the first body close against the move
   into the zone. Without it, the zone is unconfirmed: WAIT.
8. **Order block / mitigation:** entry on the retest of the OB (or a
   breaker block — a failed OB that flips role).
9. **Stop loss:** beyond the liquidity grab extreme (invalidation).
10. **Target:** opposing liquidity / next supply or demand zone.
    Minimum RR from the plan (default 1:2).

## Price action

- **Trend:** higher highs/higher lows = bullish; lower highs/lower
  lows = bearish. Trade with the higher-timeframe trend. A
  lower-timeframe setup against the higher-timeframe trend is NO
  TRADE.
- **Support / resistance flips:** a level that breaks and is retested
  from the other side flips role — broken resistance becomes support,
  broken support becomes resistance. The retest must hold (a close
  back on the correct side); a close back through the level means
  the flip failed.
- **Confirmation candles at a level:** an engulfing candle, a pin
  bar, or an inside-bar break counts ONLY when the candle closes
  beyond the level. A wick touching the level with a close back
  inside is not confirmation — it is a rejection wick.
- **False break = sweep:** a break of a level that closes back inside
  the range is a failed break. Do not chase the break; trade the
  reversal only after a confirmation candle closes back inside.
- **No trade in the middle of a range:** entries belong at the edges
  of a range, with confirmation. A setup in the middle of a range
  has no edge and no invalidation — WAIT.
- **Invalidation:** beyond the swing that defines the setup (the last
  swing low for a long, the last swing high for a short).

## Supply and demand

- **A zone is valid only if the move away was strong:** price must
  have left the zone with displacement (large-bodied candles, an
  FVG left behind). A weak, overlapping drift away from a level is
  not a zone — it is noise.
- **Fresh / unmitigated zones only:** a zone price has never returned
  to is fresh and tradable. A zone tested once is weakened; a zone
  tested twice is spent. Never enter on a spent zone.
- **Entry:** on the FIRST tap of a fresh zone, in the
  higher-timeframe direction, with a lower-timeframe confirmation
  (CHoCH or a confirmation candle closing in the trade direction).
  No confirmation, no entry — WAIT.
- **Flip zones:** a supply zone broken by a BOS flips to demand (and
  a demand zone broken by a BOS flips to supply) — but only after
  the BOS closes through it. A wick through a zone is a sweep, not
  a flip.
- **Invalidation:** beyond the far edge of the zone (the edge
  furthest from current price).

## Correct Fibonacci usage

Fibonacci is a measurement tool, not a prediction. Rules the engine
enforces:

- **Drawing direction:** in an uptrend draw from the swing LOW to
  the swing HIGH; in a downtrend draw from the swing HIGH to the
  swing LOW. Never draw the other way round.
- **Anchor:** anchor to the swing that caused the latest
  BOS/displacement — the impulse leg, not a range and not a guess.
  Use the WICKS (the extreme of the swing candle), not the candle
  bodies.
- **Retracement levels used:** 0.382, 0.5, 0.618, 0.705, 0.786. The
  0.618–0.65 zone is the "golden pocket" — the premium entry zone
  for retracement entries; it is a **confluence** with an order
  block or FVG, never a standalone entry reason.
- **Extension / target levels:** -0.27, -0.618, -1.0, -1.618 —
  targets beyond the swing extreme, in the trend direction.
- **Formulas** (the backend computes the levels from the model's
  anchors; the model gives the anchor swing, never the level
  prices):
  - Uptrend level = high − (high − low) × ratio
  - Downtrend level = low + (high − low) × ratio
- **A fib level alone is never an entry:** a retracement level
  needs confluence — an order block, an FVG, or a support/
  resistance level at the same price. Price sitting on 0.618 with
  nothing else there is WAIT.
- **Invalidation still rules:** a Fibonacci level does not move the
  invalidation point or the stop loss. If the stop loss implied by
  the structure fails the minimum RR, the setup is vetoed even if
  price is sitting exactly on 0.618.
- **No Fibonacci, no problem:** a setup that satisfies the strategy
  rules without Fibonacci confluence is still valid. Fibonacci adds
  confluence; it never creates a setup by itself.

## Wyckoff

- **Phases:** accumulation (A–E) then markup; distribution (A–E)
  then markdown. Trade the markup/markdown — never trade inside
  the trading range without a confirmed phase change.
- **Spring (accumulation):** price sweeps below the range support
  and closes back inside the range. A spring is the first sign
  accumulation is ending — it is NOT an entry by itself.
- **Upthrust (distribution):** the mirror of the spring — price
  sweeps above range resistance and closes back inside. Same rule:
  not an entry by itself.
- **SOS / SOW (sign of strength / weakness):** a strong move through
  the range boundary with expanding range and strong closes — SOS
  up through resistance (markup beginning), SOW down through
  support (markdown beginning). A weak, overlapping break is not an
  SOS/SOW.
- **LPS (last point of support):** after an SOS, the retest of the
  broken resistance (now support) — that retest is the entry. STOP
  LOSS below the LPS low. LPSY (last point of supply) mirrors it
  after an SOW.
- **Test after the spring:** after a spring, a successful test
  (price returns toward the spring low and holds, closing back up)
  confirms accumulation. A test that closes below the spring low
  invalidates the idea.
- **Range-bound = WAIT:** inside the trading range with no
  spring/upthrust and no SOS/SOW, there is no setup.

## Trend following

- **Trade in the higher-timeframe trend only:** higher highs/higher
  lows (bullish) or lower highs/lower lows (bearish) on the higher
  timeframe. A counter-trend setup is not a setup unless the higher
  timeframe itself confirms the reversal.
- **Trend confirmation:** the trend is confirmed by structure
  (HH/HL or LH/LL) AND price holding on the correct side of the
  higher-timeframe moving averages (above a rising average in an
  uptrend, below a falling one in a downtrend). Structure alone
  without the averages is a weaker trend.
- **Entries on pullbacks:** enter on a pullback to structure — the
  last swing, a flipped support/resistance level, or a dynamic
  average — with a reversal candle or a lower-timeframe MSS
  confirming the pullback is over. Never chase a move that is
  already extended away from structure.
- **Exit:** on an opposing CHoCH/MSS, or a close beyond the trailing
  structure (the last swing low in a long, the last swing high in
  a short). A trend trade that loses its structure is exited.
- **Invalidation:** the last swing low (long) / swing high (short).

## Universal rules

- **Every entry needs entry, stop loss and take profit** — all three
  readable on the chart. If any one cannot be read clearly, the
  status is WAIT. Never invent a level or a price.
- **Stop loss at the invalidation point**, never an arbitrary pip
  count, never a round number chosen for comfort.
- **Default management (Step 6 rule, one shared implementation in
  `backend/trailing.py`):** 50% partial at TP1, stop to breakeven
  exactly at entry, then trail 2 pips beyond the latest confirmed
  lower-timeframe swing, favour-only, never loosening. Exit on an
  opposing CHoCH / MSS. The stop loss never moves further from
  entry. The same rule runs in monitor, backtest and scorecard.
- **Higher timeframe beats lower timeframe:** a lower-timeframe
  setup against the higher-timeframe bias is NO TRADE.
- **Most of the time the right answer is WAIT:** a setup that is not
  fully confirmed, a chart that cannot be read, or a price that
  cannot be read is WAIT — never an entry.

## Entry / confirmation rules (per strategy)

| Check | ICT | SMC |
| --- | --- | --- |
| HTF bias set | Yes — structure + premium/discount | Yes — structure + supply/demand |
| Liquidity identified | Yes — pools, session levels | Yes — equal highs/lows, swings |
| Sweep / grab | Required | Required |
| Shift / CHoCH | Required (MSS) | Required (CHoCH) |
| Displacement | Required | Required |
| Entry zone | OB / FVG retest | OB / breaker / mitigation |
| Invalidation | Beyond sweep extreme | Beyond grab extreme |
| Minimum RR | Plan minimum (default 1:2) | Plan minimum (default 1:2) |

If any required check is missing, the verdict is WAITING (still
forming) or NO TRADE (invalidated) — never CONFIRMATION.

## Strategy registry format (JSON)

New plan rulebooks are data (plan keys selected in code), not a runtime plugin registry: add one JSON object to
the registry. Fields:

```json
{
  "id": "ict",
  "name": "ICT",
  "description": "Inner Circle Trader: liquidity, market structure shift, order blocks, premium/discount.",
  "concepts": ["market_structure", "liquidity_sweep", "order_block", "fair_value_gap", "premium_discount", "killzone"],
  "entry_conditions": [
    "liquidity_sweep",
    "market_structure_shift",
    "displacement",
    "order_block_retest"
  ],
  "confirmation_rules": [
    "htf_bias_agrees",
    "shift_candle_closes_beyond_structure",
    "entry_zone_untouched_before_retest"
  ],
  "invalidation": "beyond_sweep_extreme",
  "stop_loss_rule": "beyond_invalidation_point",
  "minimum_rr": 2.0,
  "timeframes": ["1H", "15M", "5M"],
  "fibonacci": {
    "retracement_levels": [0.382, 0.5, 0.618, 0.705, 0.786],
    "entry_zone": [0.618, 0.65],
    "extension_targets": [-0.27, -0.618, -1.0, -1.618]
  }
}
```

- `entry_conditions`: all must be true for CONFIRMATION. A partially
  true list means WAITING.
- `confirmation_rules`: additional gates the engine checks after entry
  conditions.
- `invalidation` / `stop_loss_rule`: how the engine derives the stop
  loss. The deterministic risk engine validates the resulting levels.
- `minimum_rr`: the plan may raise it; it may never lower it below
  the strategy's stated minimum without an explicit override note.
- The rulebook keys a plan can select (`strategies`) are: `ict`,
  `smc`, `price_action`, `supply_demand`, `fibonacci`, `wyckoff`,
  `trend_following` — see `backend/rulebook.py`.

## Data-first validation (Phase R4)

Vision output is validated against structure-engine facts before any verdict; a material conflict is WAIT with both readings shown. See docs/DATA_FIRST_ANALYSIS.md.
