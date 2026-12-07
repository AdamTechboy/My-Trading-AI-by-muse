# Strategy Library

Strategies are data, not hard-coded branches. Each strategy is a registry
entry (see `backend/strategy_schema.json` and the registry format at the
bottom of this file) defining its concepts, entry conditions,
confirmation rules, invalidation point and stop-loss rule. The engine
evaluates every setup against the trader's saved plan only.

Shipped first: **ICT** and **SMC**. Both are price-action, liquidity and
market-structure frameworks. They overlap heavily; the differences are
in vocabulary and in which confirmation each trader demands.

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

Core ICT concepts, in the order the engine checks them:

1. **Bias (HTF):** daily/4H market structure + premium vs discount.
   Price in premium (upper half of the dealing range) favours shorts;
   price in discount (lower half) favours longs.
2. **Liquidity:** identify the pool the market is likely to sweep
   (equal highs/lows, recent swing highs/lows, session highs/lows —
   London/New York session levels matter in ICT).
3. **Sweep:** wait for the liquidity raid.
4. **Market structure shift:** after the sweep, the shift confirms
   intent.
5. **Entry:** on the retest of the order block / FVG created by the
   displacement, or on the shift candle's retracement — per the plan.
6. **Stop loss:** beyond the sweep low/high (the invalidation point).
7. **Target:** the next liquidity pool in the direction of the trade,
   or the next HTF level. Minimum RR from the plan (default 1:2).
8. **Time:** ICT places weight on session timing (killzones). If the
   plan enables killzones, setups outside them are vetoed.

## SMC (Smart Money Concepts)

SMC uses the same structure and liquidity logic with its own
vocabulary. Core checks:

1. **Structure:** BOS (break of structure = continuation) vs CHoCH
   (change of character = potential reversal). CHoCH after a sweep is
   the SMC equivalent of the ICT market structure shift.
2. **Liquidity grab:** sweep of equal highs/lows or a swing point.
3. **CHoCH:** the first structure break against the prior direction.
4. **Order block / mitigation:** entry on the retest of the OB (or a
   breaker block — a failed OB that flips role).
5. **Stop loss:** beyond the liquidity grab extreme (invalidation).
6. **Target:** opposing liquidity / next supply or demand zone.
   Minimum RR from the plan (default 1:2).

## Correct Fibonacci usage

Fibonacci is a measurement tool, not a prediction. Rules the engine
enforces:

- **Retracement:** anchor the tool on a real impulse leg — swing low to
  swing high (bullish) or swing high to swing low (bearish). Never
  anchor on a range, a guess, or a leg that has not completed.
- **Levels used:** 0.382, 0.5, 0.618 (the "golden pocket" is 0.618–0.65),
  0.786. The 0.618–0.65 zone is the premium entry zone for retracement
  entries; it is a **confluence** with an order block or FVG, never a
  standalone entry reason.
- **Extension:** for targets, use 1.272 and 1.618 extensions of the
  impulse leg — as targets, not as entry signals.
- **Invalidation still rules:** a Fibonacci level does not move the
  invalidation point or the stop loss. If the stop loss implied by the
  structure fails the minimum RR, the setup is vetoed even if price is
  sitting exactly on 0.618.
- **No Fibonacci, no problem:** a setup that satisfies the strategy
  rules without Fibonacci confluence is still valid. Fibonacci adds
  confluence; it never creates a setup by itself.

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

New strategies plug in without code changes: add one JSON object to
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
    "retracement_levels": [0.382, 0.5, 0.618, 0.786],
    "entry_zone": [0.618, 0.65],
    "extension_targets": [1.272, 1.618]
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
