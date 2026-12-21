# MT5 Historical Execution Audit — ICT Turtle Soup top-5% configuration

**Date:** 2026-12-05
**Scope:** execution audit only. No parameter, model, threshold or pair-set change was made or evaluated as a candidate.
**Configuration hash:** `4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0`

---

## 0. Verdict

**CLASSIFICATION: FRAGILE**

The locked strategy keeps a positive expectancy when its frozen decisions are repriced at real executable quotes — `+0.2038R` per trade over 314 trades, block-bootstrap 95% CI `[+0.0619R, +0.3170R]`, `P(E≤0)=0.2%`. That is not nothing: the research estimate of `+0.2413R` was not an artefact of midpoint pricing.

It is not VALIDATED, for four reasons that all point the same way:

1. **The edge does not survive a cost increase it could plausibly meet.** At `+1.00 pip` adverse slippage per fill the expectancy is `−0.0839R`. At `2× spread` it is `+0.0055R`. Realised slippage on the tick-accurate subset already averages `+0.554` pips at entry.
2. **One of the three locked pairs is a loss-maker.** AUDUSD contributes `−0.0867R` per trade over 119 trades, `P(E≤0)=70.7%`. The entire pooled result comes from EURUSD (`+0.4924R`, n=72) and GBPUSD (`+0.3160R`, n=123).
3. **Four trades carry 160% of the maximum drawdown.** Four signals produced stops of `0.7–1.8` pips. Their combined loss is `−26.33R` against a peak-to-trough drawdown of `16.44R`. Without them the strategy reads `+0.2914R` with a `6.66R` drawdown — which is either the true picture, or evidence that the R denominator is unbounded below and the risk model is not safe.
4. **Multiple-testing correction does not clear the bar.** Deflated Sharpe at 60 prior trials is `52.6%`; at 200 trials it is `40.5%`. Coin-flip territory.

Nothing was falsified. The signal is real and the filter does work — the all-signal population averages `−0.1145R` and the selection beats a random draw of the same size at `p<0.0001`. But this configuration, as frozen, is not a machine that survives contact with a funded account.

---

## 1. Phase 1 — data inventory

Terminal: portable install, server `AquaFunded-Server`, leverage 1:100, broker clock EET/EEST (verified: every trading week opens at 00:00 server in both winter and summer).

| | EURUSD | AUDUSD | GBPUSD |
|---|---|---|---|
| M1 bars | 2,952,887 | 2,948,830 | 2,949,885 |
| M5 bars | 591,094 | 591,000 | 591,017 |
| M15 bars | 197,147 | 197,147 | 197,151 |
| Span (all TFs) | 2018-12-31 18:30 → 2026-12-04 23:59 | same | same |
| M1 zero-spread | 29.9% | 6.8% | 12.7% |
| M1 median spread | 2 pts | 4 pts | 4 pts |
| M5 zero-spread | 34.4% | 10.7% | 17.8% |
| M15 zero-spread | 37.8% | 13.7% | 21.9% |

**Zero-spread is missing data, not free execution.** It concentrates in hours 14–18 (EURUSD ~11.6–12.0k bars in each of those hours) and spreads across all weekdays. By year, EURUSD M1: 65.3% (2023), 22.4% (2024), 5.6% (2025), 0.0% (2026). GBPUSD: 28.0%, 13.3%, 0.0%, 0.0%. AUDUSD ≈0.1% throughout.

**Tick history starts 2025-02-11 17:14:09**, not 2025-01-01. `copy_ticks_range` fails the whole call if the requested start precedes the first available tick — it does not return partial data. Last tick 2026-12-04 23:59:59. ~2M ticks per pair per month.

**Data holes:** the only gaps longer than two days are weekends — 157 across three years, one per week. No missing trading sessions.

**Commission:** not present anywhere in MT5 history. Held at the frozen `$7/lot` round trip (`0.7 pip` at contract 100,000).

**Consequence for this audit:** tick-accurate reconstruction is possible only from 2025-02-11. Everything before that is M1-bar approximation and is labelled as such in every table.

---

## 2. Phase 2 — reconstructed ledger

File: `tsx_ledger.csv`, 314 rows, all resolved, one per accepted signal.

Method: the strategy's **decisions** are frozen and read from the research ledger — entry level, stop level, direction, exit level (recovered exactly as `entry_level + dir × gross × risk`), exit reason. Only the **fills** are recomputed against real quotes:

- long: enter at the first tick where `ask ≥ entry_level`, exit at the first tick where `bid` reaches the frozen exit level
- short: enter at the first tick where `bid ≤ entry_level`, exit at the first tick where `ask` reaches it
- R denominator: `|entry_level − sl_level|`, unchanged
- spread enters through the executable side, never as a separate subtraction — no double counting

Entry search window `[signal_time, +15 min)`; exit search window `[exit_t, +15 min)`.

| tier | n | pairs | source |
|---|---|---|---|
| TICKS | 171 | EURUSD 44, GBPUSD 61, AUDUSD 66 | first real tick crossing |
| M1BARS | 143 | EURUSD 28, GBPUSD 62, AUDUSD 53 | crossing M1 bar, that bar's spread |

Spread provenance in the M1BARS tier: 235 measured, 7 nearest-neighbour within ±2 h, 9 annual-median fallback. Every row carries `price_src_entry` and `price_src_exit`; **no value was silently interpolated and none was filled from the outcome.**

**Tick-to-tick location caveat.** The MT5 Python bridge converts datetimes it is handed from local time to UTC, while the stored epochs are server wall clock. Measured offset on this machine: `−5.50 h`, constant in winter and summer (host clock UTC+5:30, server clock EET/EEST — the gap does not move with DST). `tsx_ledger.py` compensates with `api_time()` and additionally clips every returned window to the requested server range. Without that correction the first pass produced 19.1-pip mean entry slippage and `−0.61R` on the tick tier; with it, `+0.266R` and 0.55-pip slippage.

**Realised execution quality, tick tier (n=171):**

| | mean | p95 | max |
|---|---|---|---|
| entry slippage (pips) | +0.554 | +0.19 | +30.10 |
| exit slippage (pips) | +0.281 | +0.19 | +15.88 |
| entry spread (pts) | 5.85 | 5.0 | 126.0 |
| exit spread (pts) | 5.39 | 5.0 | 126.0 |

Median entry slippage is `+0.10` pips and median entry spread `4 pts` — the tail, not the centre, carries the cost. Research assumed a median `3 pts` spread; realised median is `4 pts`, mean `7.7 pts`.

---

## 3. Phase 3 — `cost_r` audit

`cost_r` is the only feature that can leak the label, because the natural implementation of a cost estimate touches the exit.

**Research** (`ts_master.py:177`):

```
cost_est_px = se * POINT + SLIP_PIPS * PIP + COMMISSION / CONTRACT
cost_r      = cost_est_px / risk
```

`se = lookup_spread(sp, et)` — the M1 spread at the **entry** timestamp. `SLIP_PIPS = 0.2` and `COMMISSION = 7.0` are constants. `sx` (exit spread) and `is_stop` exist in the file but appear only in `cost_px`, the *label* construction path, never in `cost_est_px`. The `cost_r` expression is a pure function of entry-time information.

**Forward EA** (`TS_Forward.mq5:732`):

```
double costPx = spreadPts * FWD_POINT + FWD_SLIP_PIPS * FWD_PIP
                + FWD_COMMISSION / FWD_CONTRACT;
f[17] = costPx / risk;
```

`spreadPts` is read at `L1170–1179`, before `OnSignal()` fires, from the live `bid`/`ask` at signal time, falling back to `SYMBOL_SPREAD` only if the quote is stale. Same formula, same three terms, same denominator.

**Result: PASS.** Research and EA implement the identical entry-time-only definition. No exit spread, no future spread, no future slippage, no stop-branch term, nothing derived from the outcome. The two differ numerically only because the EA reads the tester's modelled spread while the research reads M1 history (`corr 0.536–0.765` across pairs) — an expected, documented input difference, not a definition difference. No retraining was performed and none is implied.

---

## 4. Phase 4 — performance at real prices

Ordered by entry time, 2024-01-05 → 2026-11-23. Commission `$7/lot` RT included in every figure.

| | all | 2024 | 2025 | 2026 |
|---|---|---|---|---|
| trades | 314 | 107 | 111 | 96 |
| win rate | 66.56% | 63.6% | 68.5% | 67.7% |
| avg win | +0.9947R | | | |
| avg loss | −1.3704R | | | |
| net expectancy | **+0.2038R** | +0.2343R | +0.1946R | +0.1805R |
| total | +64.01R | +25.07R | +21.60R | +17.33R |
| profit factor | 1.445 | 1.55 | 1.36 | 1.45 |
| max DD | 16.44R | 4.79R | 16.44R | 6.61R |
| max consec losses | 4 | 3 | 3 | 4 |
| best month | +7.94R | +5.03R | +7.94R | +6.51R |
| worst month | −7.73R | −2.51R | −7.73R | −2.76R |

Trades/month `8.97` over 35 active months; `77%` of months positive. SD of R `1.4815`.

Per pair (`tsx_pair_report.csv`):

| pair | n | win | netEV | total | PF | maxDD | 95% CI | P(E≤0) |
|---|---|---|---|---|---|---|---|---|
| EURUSD | 72 | 81.9% | **+0.4924R** | +35.45R | 3.69 | 3.30R | [+0.2769, +0.6229] | 0.0% |
| GBPUSD | 123 | 58.5% | **+0.3160R** | +38.87R | 1.62 | 8.42R | [+0.1177, +0.5503] | 0.1% |
| AUDUSD | 119 | 65.5% | **−0.0867R** | −10.31R | 0.85 | 25.70R | [−0.4213, +0.1821] | 71.9% |

Pair × year expectancy:

| | AUDUSD | EURUSD | GBPUSD |
|---|---|---|---|
| 2024 | −0.0060 | +0.5730 | +0.2588 |
| 2025 | −0.6062 | +0.3034 | +0.6582 |
| 2026 | +0.1824 | +0.7074 | −0.2081 |

EURUSD positive in all three blocks. GBPUSD positive in two of three, negative in 2026. AUDUSD positive once. Excluding AUDUSD: `n=195, +0.3811R, CI [+0.2305, +0.5195], P(E≤0)=0.0%` — but that is a *new configuration requiring fresh frozen validation*, not a result available to this audit, and it is reported as an observation only.

By execution tier: TICKS `n=171, +0.2659R, PF 1.65`; M1BARS `n=143, +0.1297R, PF 1.25`. The bar-approximated tier is weaker, as expected — it is also the tier with no tick confirmation.

**Concentration.** Top 5 trades contribute `+10.78R` of `+64.01R` (17%). Removing them leaves `+0.1723R` per trade. The result is not carried by a handful of lucky trades; it *is* carried by one pair.

**The degenerate-stop defect.** Four trades had stop distances of `1.4, 0.7, 1.0, 1.8` pips:

| pair | entry | risk (pips) | gross R | net R | exit |
|---|---|---|---|---|---|
| AUDUSD | 2024-07-08 00:00 | 1.4 | −1.24 | −1.74 | TP |
| AUDUSD | 2025-05-26 00:01 | 0.7 | −15.10 | −16.10 | TP |
| AUDUSD | 2025-09-22 16:45 | 1.0 | −0.40 | −1.10 | TP |
| AUDUSD | 2025-10-13 00:00 | 1.8 | −7.00 | −7.39 | TP |

Total `−26.33R`, against a `16.44R` maximum drawdown. **Every one of them is an AUDUSD short or long entering at 00:00–00:01, and every one is logged as a take-profit hit** — the target was so close, in R terms, that spread alone crossed it backwards. Excluding them: `n=310, +0.2914R, PF 1.77, maxDD 6.66R`.

This is a structural defect, not a statistical one: entry is set from the sweep candle and stop from `low − 5 pips` / `high + 5 pips`, so a candle whose low sits almost at the entry produces a stop a fraction of a pip away. There is no minimum stop distance and no maximum R denominator. It is reported, **not fixed** — a minimum-stop filter would be a new configuration and would require its own frozen validation. It must be fixed before any funded deployment.

Exit split: 218 TP at `+0.7987R`, 96 SL at `−1.1469R`.

---

## 5. Phase 5 — execution stress

Applied to the realised returns. Slippage scenarios subtract the same adverse amount from both fills. Spread scenarios add the extra half-spread on each side, scaled per trade by its own `risk_price`.

| scenario | netEV | total R | PF | max DD |
|---|---|---|---|---|
| **actual execution (ticks/bars)** | **+0.2038** | +64.01 | 1.44 | 16.44 |
| +0.25 pip slip per fill | +0.1319 | +41.42 | 1.27 | 17.50 |
| +0.50 pip slip per fill | +0.0599 | +18.82 | 1.12 | 19.29 |
| +1.00 pip slip per fill | **−0.0839** | −26.36 | 0.85 | 37.15 |
| +2.00 pip slip per fill | **−0.3717** | −116.73 | 0.45 | 119.35 |
| spread ×1.5 | +0.1047 | +32.86 | 1.20 | 24.55 |
| spread ×2.0 | **+0.0055** | +1.72 | 1.01 | 35.02 |

Commission sensitivity (separate from spread, as required):

| commission | netEV | PF |
|---|---|---|
| zero | +0.3046R | 1.72 |
| $7/lot RT (frozen) | +0.2038R | 1.44 |
| $14/lot RT | +0.1031R | 1.21 |

**Reading:** the strategy absorbs `0.5` pip of extra slippage (to `+0.06R`) and dies at `1.0` pip. It absorbs a 50% spread widening (to `+0.10R`) and is flat at double spread. On a retail ECN account with 0.2–0.5 pip typical slippage this survives; on anything with worse fills it does not. The realised tick-tier slip already averages `0.55` pips at entry, so the `+0.5 pip` row is not a hypothetical — it is roughly today's reality, giving a fair estimate of `+0.06R` rather than `+0.20R`.

---

## 6. Phase 6 — statistical validation

- **Block bootstrap**, 10-trade blocks, 20k iterations: `+0.2038R`, 95% CI `[+0.0619, +0.3170]`, `P(E≤0)=0.2%`.
- **20-trade blocks** (more conservative, preserves longer dependence): `[+0.0765, +0.2919]`, `P(E≤0)=0.1%`.
- **Random-selection permutation**: the null draws 314 signals from the 6,277-signal population (mean `−0.1145R`). Observed `+0.2038R`. `p < 0.0001`. The model's selection beats random selection of the same size — this is the cleanest evidence that the filter, not the market, is producing the result.
- **Deflated Sharpe** (accounting for the research trials already spent on this idea):

| prior trials | DSR |
|---|---|
| 4 | 84.2% |
| 12 | 71.1% |
| 60 | 52.6% |
| 200 | 40.5% |

- **Bootstrap max drawdown** (i.i.d. resample, 5,000 paths): median `17.99R`, p95 `35.06R`, p99 `45.57R`, `P(DD>10R)=82.1%`. The observed `16.44R` is a *typical* drawdown, not a worst case. At 1% risk per trade the p95 path is a `35%` account drawdown.
- **Profit concentration**: top 5 trades = 17% of total. Not fragile.
- **Pair contribution**: EURUSD 55% of total R from 23% of trades; AUDUSD negative. Pair-level CIs in §4.

Chronological dependence was preserved throughout (blocks are contiguous in entry order, not shuffled).

---

## 7. Phase 7 — AquaFunded Two Step Standard Monte Carlo

Rules read from the firm's own help centre (articles 15281226 and 17709019, fetched 2026-12-05):

- Step 1 target `8%`, step 2 target `5%`
- Daily loss limit `5%` of the higher of balance/equity at `00:00 UTC`
- Maximum loss `8%` static on the initial balance
- Minimum `3` trading days per step, each with at least `0.5%` profit
- `90%` profit split, payouts every `14` days, `3%` processing fee per payout
- No consistency rule on this model
- Fee `$472.98` list for `$100,000` (firm pricing page via Prop Navigator, 2026-11-05). The fee is refunded with the fourth payout; this model does **not** credit it back — the conservative reading.

**Two corrections versus the previous run.** The daily pool now spans every weekday in the sample (`752` days, `+0.0851R`/day) rather than only days that traded — sampling active days alone assumed a signal every day and roughly tripled the exposure the strategy actually carries. And the funded account opens at the starting balance, not at the balance the challenge finished on; the challenge profit is not carried over. Both corrections reduce the previous output by an order of magnitude.

| risk | P(pass) | seed range | P(payout) | net $/attempt | seed range |
|---|---|---|---|---|---|
| 0.25% | 57.7% | 57.5–57.8 | 55.7% | $1,241 | $1,233–1,264 |
| 0.50% | 70.9% | 70.8–71.1 | 67.8% | $3,718 | $3,710–3,731 |
| 0.75% | 66.6% | 66.2–66.8 | 62.4% | $5,240 | $5,218–5,272 |
| 1.00% | 72.4% | 72.1–72.7 | 67.4% | $7,773 | $7,753–7,804 |

The non-monotonicity around 0.75% is real, not Monte Carlo noise: the seed ranges are tight to a few tenths of a point. At `0.75%` risk a day needs `≥0.667R` to count toward the three-profitable-days rule; at `1.00%` it needs `≥0.5R`, so more days qualify and the step completes sooner.

**Estimation error is the dominant uncertainty, and the table above ignores it.** Resampling days inside a path reproduces within-path variance but not the uncertainty of the mean itself. The daily mean is `+0.0851R ± 0.0351R` (1 SE). Shifting the whole pool down and rerunning:

| risk | −1 SE | −2 SE | −3 SE |
|---|---|---|---|
| 0.25% | 25.2% | 5.1% | 0.3% |
| 0.50% | 56.1% | 30.3% | 8.6% |
| 0.75% | 56.1% | 38.5% | 17.1% |
| 1.00% | 62.5% | 46.2% | 24.5% |

**The honest range for P(pass) is 30–62%, not 57–72%.** The point estimates assume the future daily mean equals the observed daily mean, which no one should assume. Expected net cash per attempt at the −1 SE level is a few hundred dollars against a `$473` fee — positive but thin.

For comparison, the same model fed the uncorrected research basis (`+0.2413R`, `+0.1007R/day`) reports `P(pass) 97–100%`. That output is not usable and has been withdrawn; it was the previous run's headline and it was wrong on two counts (day-pool inflation and profit carry-over).

---

## 8. What changed versus the research estimate

| | research | reconstructed | delta |
|---|---|---|---|
| netEV | +0.2413R | +0.2038R | **−0.0375R** |
| SD | 1.0566 | 1.4815 | +0.42 |
| min trade | −2.96R | −16.10R | — |
| max DD | 8.3R (median bootstrap) | 16.44R | ×2 |

The delta is driven almost entirely by the M1BARS tier (`−0.1693R` versus research) while the tick tier is *better* than research (`+0.0729R`). That is the expected pattern: the bar tier had no tick confirmation, and its `−16.10R` degenerate trade alone costs `0.05R` of pooled expectancy. It is also a warning — the pre-2025-02-11 half of this sample cannot be verified the way the tick half can.

SD rising from `1.06` to `1.48` matters more than the expectancy drop. Every drawdown statement built on the research SD understated risk by roughly 40%.

---

## 9. Deliverables

| file | contents |
|---|---|
| `tsx_ledger.csv` | 314-row trade ledger: signal ts, entry ts, entry level, entry fill, stop level, exit level, exit ts, exit fill, entry/exit spread, entry/exit slippage, tier, spread provenance, gross R, commission R, net R, research comparison |
| `tsx_ledger_analysis.csv` | same ledger with derived year/spread columns |
| `tsx_pair_report.csv` | per-pair performance with block-bootstrap CI and P(E≤0) |
| `tsx_analysis.txt` | Phase 4–6 console output, verbatim |
| `tsx_prop_results.csv` | Phase 7 Monte Carlo table |
| `tsx_ledger.py` | Phase 2 reconstruction |
| `tsx_analysis.py` | Phases 4–6 |
| `tsx_prop.py` | Phase 7 |

Reproduce in order: `tsx_ledger.py` → `tsx_analysis.py` → `tsx_pair.py` → `tsx_prop.py`. Python 3.13, `MetaTrader5`, `pandas`, `numpy`, `scipy`; MT5 terminal must be running with the three pairs' history present.

---

## 10. Residual limitations

- **Tick history starts 2025-02-11.** 143 of 314 trades (46%) are M1-bar approximations. Their expectancy is `+0.1297R` versus `+0.2659R` for the tick tier; the weaker half is also the unverified half.
- **No commission data in MT5 history.** `$7/lot` RT is frozen and tested at `$0` and `$14` in §5.
- **Short-side triggers test on bid bars** in the research replay, up to one spread optimistic (`0.046R` EURUSD, `0.145R` AUDUSD, `0.141R` GBPUSD). Not fixed, to preserve parity with the research estimate. Partly offset by the tick-accurate repricing here, which does use the correct side.
- **The +0.2038R comes from per-block refit models**, not the frozen full-history ensemble; the frozen model has no out-of-sample history yet. The forward observation is the only test of that.
- **Prop rules are as published on 2026-12-05** and are unverifiable against a live account without buying one. Fee, split and payout cadence should be re-checked at purchase.
- **No minimum stop distance exists.** Four trades in the sample prove the consequence. Reported, not fixed.

---

## 11. Recommendation

Do not deploy the three-pair configuration to a funded account. Start the six-month forward observation as planned — log-only, frozen hash, 100/200/300-trade review — and treat it as the test of whether the frozen ensemble reproduces the per-block refit result. Two things should be settled before any capital:

1. **A minimum stop distance** must be added as a new configuration, with its own frozen hash and its own forward window. The four degenerate trades are a design bug, not variance.
2. **AUDUSD** must be re-justified or dropped. It is the only pair with a negative point estimate, the widest CI, the largest drawdown, and all four degenerate stops. Keeping it is a decision that has to be defended, not a default.

Until then the correct description of this strategy is: **a real selection edge of roughly `+0.06R` to `+0.32R` per trade that is one pip of slippage away from zero, resting on two pairs, with a tail risk the R framework does not bound.**
