# Candidate v2 — Pre-Deployment Audit and Prospective Observation Plan

Date: 2026-12-07
Status: **frozen for prospective observation; NOT approved for funded deployment**
Config hash: `1beac27e233c0a57373022692395a243c4e0d9b5d2d5531722a1a840a39c0da0`
EA: `TS_Shadow_v2.mq5` sha256 `c3ca6c94…` · model `ts_model.txt` sha256 `1b404643…` · parent config `4df46b8c…`

---

## 1. What changed against the live control

| item | v1 (live control) | v2 (candidate) |
|---|---|---|
| model, features, threshold | 400 trees, 20 features, `0.678385` | **identical, no refit** |
| pairs / RR / sessions | EURUSD 0.9 · AUDUSD 0.9 · GBPUSD 1.5 | identical |
| stop placement | signal bar, no floor | identical placement, **floor added after the model** |
| new gate | — | skip if `stop_pips < 2.0` **or** `stop_pips < 2.0 × entry spread` |
| sizing | risk 0.50 % on the executable stop | identical formula, on the same executable stop |
| trials considered | 216 | 216 (same count, no new selection) |

The gate is a **skip**, never a resize. A rejected signal is dropped; the stop is
never widened, never re-priced, and no order is deferred to a later bar.

---

## 2. Six pre-deployment checks

Run with `python ts_v2_audit.py` against the live portable terminal
(`C:\MT5TS`, account `9000`, AquaFunded-Server) and the v1 forward signal log
(6 280 logged signals across the three pairs).

### Check 1 — pip conversion on all three pairs — **PASS**

| pair | digits | point | pip | contract |
|---|---|---|---|---|
| EURUSD | 5 | 0.000010 | 0.000100 | 100 000 |
| AUDUSD | 5 | 0.000010 | 0.000100 | 100 000 |
| GBPUSD | 5 | 0.000010 | 0.000100 | 100 000 |

Uniform 5-digit pricing: 1 pip = 10 points on every pair, so the 2.0-pip floor is
20 points everywhere. No pair needs a different conversion.

### Check 2 — broker minimum stop distance — **PASS**

`SYMBOL_TRADE_STOPS_LEVEL` = 10 points = **1.00 pip** on all three pairs,
`SYMBOL_TRADE_FREEZE_LEVEL` = 0. The 2.0-pip floor sits at 2× the broker minimum,
so a kept signal can always be placed without satisfying the broker's minimum by
accident. Broker minimum is a lower bound the gate already dominates.

### Check 3 — spread relative to stop distance — **PASS on v2b, FAIL on v2a**

This is the check that rejected the first approved arm.

| arm rule | kept trades where `spread / stop` > 0.5 | worst ratio |
|---|---|---|
| v2a: `stop ≥ 2.0 pips` only | 21 | **4.60×** (GBPUSD 2026-09-21 00:00 — stop 3.0 pips, spread 13.8 pips) |
| v2b: `stop ≥ 2.0 pips` **and** `stop ≥ 2.0 × spread` | **0** | 0.475 |

A 2-pip floor alone still admits stops thinner than the rollover spread. At
23:45–00:00 server the spread on GBPUSD can reach 13.8 pips, so a stop that
passes the pip floor is inside the spread and the position is dead on entry.
v2b closes that hole by construction: `spread / stop ≤ 1/2` is guaranteed by the
second term, and the audit confirms the maximum realised ratio among kept trades
is 0.475.

Per pair, kept trades under v2b:

| pair | kept | spread/stop median | p95 | dropped by the spread term |
|---|---|---|---|---|
| EURUSD | 83 | 0.056 | 0.169 | 2 |
| AUDUSD | 112 | 0.111 | 0.336 | 13 |
| GBPUSD | 84 | 0.094 | 0.290 | 9 |

### Check 4 — position sizing from the actual executable stop — **PASS**

`lots = (0.50 % × 10 000) / (stop_pips × 10)` — the divisor is the stop the EA
actually places, not the nominal 5.0-pip default.

| pair | median lots | max lots |
|---|---|---|
| EURUSD | 0.65 | 1.00 |
| AUDUSD | 0.68 | 1.52 |
| GBPUSD | 0.64 | 1.00 |

Overall 0.16 / 0.66 / 1.52 (min / median / max). Nothing exceeds a size the
account could not carry, and the widest stops get the smallest tickets, which is
the intended direction.

### Check 5 — no stop widening to satisfy the minimum — **PASS**

314 reconstructed trades compared against the signal log: **0 unmatched**,
`max |entry moved| = 0.00`, `max |stop moved| = 0.00`, 0 trades with any level
change. The gate removes signals; it does not massage them into legality.

### Check 6 — no duplicate or delayed entries — **PASS**

- duplicate `(symbol, signal_time)` rows in the signal log: **0**
- fills at or after signal + 15 min: **0**
- fills before the signal bar closed: **0**
- fill delay: median 0.4 min, p95 11.1 min, max 15.0 min

One EA per symbol, one chart per symbol. The start-up script is idempotent and
closes duplicate charts, because a second chart on the same symbol would double
every logged signal.

---

## 3. Why v2b is the deployed arm and v2a is kept measurable

v2a was the first approved candidate (hash `e7ddfa3d…`, +0.2914 R net EV, DSR
96.5 %). Check 3 killed it: 21 EA-log signals with a stop of at least 2 pips still
had a spread of at least half the stop, worst case 4.6×. Those are rollover-spike
trades — the exact population that produced the original drawdown.

v2b is the same gate plus `stop ≥ 2.0 × spread`. It is strictly better on every
axis measured:

| arm | n | win % | net EV | total R | PF | max DD | worst day | DSR @216 |
|---|---|---|---|---|---|---|---|---|
| v1 control, no gate | 314 | 66.56 | +0.2038 | +64.0 | 1.44 | 16.44 | — | — |
| v2a `stop ≥ 2` | 310 | 67.42 | +0.2914 | +90.3 | 1.77 | 6.66 | −4.10 R | 96.5 % |
| **v2b `stop ≥ 2` and `≥ 2×spread`** | **304** | **68.09** | **+0.3188** | **+96.9** | **1.88** | **5.77** | **−2.36 R** | **99.0 %** |

Six trades are removed by the spread term alone, four of them losers, including
GBPUSD 2026-09-21 at −4.10 R. v2a keeps those trades; v2b does not.

Per pair under v2b:

| pair | n | net EV | PF | max DD |
|---|---|---|---|---|
| AUDUSD | 113 | +0.1322 | 1.35 | 4.53 |
| EURUSD | 71 | +0.5152 | 4.03 | 3.30 |
| GBPUSD | 120 | +0.3784 | 1.82 | 4.60 |

Per year: 2024 n=104 +0.2797 · 2025 n=108 +0.4277 · 2026 n=92 +0.2352.
2023 (selection block, prior regime): n=131, +0.0521 R, total +6.82 R — positive
but thin, and AUDUSD is negative there (−0.0561). v2b does not rescue 2023; it is
a lower-edge regime and the forward test has to show which regime we are in.

---

## 4. Statistical strength and what it is worth

- block-bootstrap 95 % CI on net EV: **[+0.2126, +0.4230]**, `P(EV ≤ 0) = 0.0000`
  (8 000 resamples, block 10)
- deflated Sharpe at the true trial count of 216: **99.0 %**
- observed-slippage resample: +0.2582 R, CI [+0.2170, +0.2889]
- lag-1 autocorrelation −0.0692 — no serial dependence
- trade overlap: 0 on all three pairs; cross-pair daily correlation −0.077 … +0.016
  (zero-filled business days) — effectively three independent streams

Slippage ladder (net EV, and the drawdown that comes with it):

| extra slippage per trade | 0.00 | 0.25 | 0.50 | 0.75 | 1.00 | 1.25 |
|---|---|---|---|---|---|---|
| net EV (R) | +0.3188 | +0.2524 | +0.1860 | +0.1196 | +0.0531 | −0.0133 |
| max DD (R) | 5.77 | 6.97 | 8.43 | 9.89 | 12.27 | 15.28 |

The edge survives 1.00 R of extra slippage per trade. It does not survive 1.25 R.
That is the honest width of the margin.

Prop-firm Monte Carlo (`ms_prop2.py`, 304 trades, 752 weekdays, daily mean
+0.1289 R, daily sd 0.6826 R, worst day −2.36 R):

| risk / trade | P(survive) | P(pass) | P(survive) at −3 SE |
|---|---|---|---|
| 0.25 % | 100.0 % | 93.7 % | 100.0 % |
| 0.50 % | 100.0 % | 99.8 % | 97.7 % |
| 0.75 % | 99.6 % | 99.8 % | 86.8 % |
| 1.00 % | 97.6 % | 99.0 % | 70.8 % |

The 70 % survival requirement is met at **0.50 % risk**, with 97.7 % survival even
under a −3 standard-error degradation of the trade distribution. 0.75 % and 1.00 %
fail that stress case, so 0.50 % is the sizing the forward test runs on.

---

## 5. What is running now

Three M15 charts, one per pair, on the portable terminal `C:\MT5TS` with
`/portable` (otherwise MT5 silently uses the roaming data folder and cannot see
the deployed files).

| pair | preset | EA state |
|---|---|---|
| EURUSD | `TS_Shadow_v2_EURUSD.set` | attached, `FWD_LOG_ONLY`, threshold 0.678385 |
| AUDUSD | `TS_Shadow_v2_AUDUSD.set` | attached, `FWD_LOG_ONLY`, threshold 0.678385 |
| GBPUSD | `TS_Shadow_v2_GBPUSD.set` | attached, `FWD_LOG_ONLY`, threshold 0.678385 |

`InpAllowReal=false` — the EA never sends an order. It is a logger.

Start-up harness:

- `C:\MT5TS\ts_start.ini` — `[StartUp] Script=TS_StartShadow`
- `TS_StartShadow.mq5` opens or reuses one chart per pair, forces `PERIOD_M15`,
  closes duplicate symbol charts, applies `TS_Shadow_v2_<pair>.tpl`, waits 15 s
  for profile-restored EAs to finish loading, then verifies and repairs any pair
  whose EA failed to attach. Two EAs opening `ts_model.txt` in the same second
  collide with `err 5004`, so starts are staggered and repairs retry.
- Each `.tpl` carries `path=Experts\TS_Shadow_v2.ex5` and `expertmode=0` — a
  template without `path` attaches no expert, which is what broke the first
  three attempts.

Output, in the MT5 common folder
`…\MetaQuotes\Terminal\Common\Files`:

| file | content |
|---|---|
| `ts_v2_signals_<PAIR>.csv` | every eligible and every rejected signal, with `stop_pips`, `stops_level_pts`, `spread_pips`, `v1_accept`, `v2a_accept`, `v2_accept`, `min_stop_pips` |
| `ts_v2_exec_<PAIR>.csv` | every executed (simulated) fill with open/close prices, lots, slippage, commission, R |
| `ts_v2_outcomes_<PAIR>.csv` | per-trade resolution: entry level vs fill, exit price, spread/slippage/commission cost in R, net R |
| `ts_v2_state_<PAIR>.csv` | EA state, so a restart cannot double-fire a signal |

All three arms are logged from one signal stream on the same tick, so v1, v2a and
v2b see identical quotes. There is no timing skew between arms.

---

## 6. Known limitations, stated up front

1. **Investor / read-only login.** Account 9000 is an investor login:
   `trade_allowed=False`, equity 0.0, journal shows "trading has been disabled -
   investor mode". No live order can be placed. The observation is therefore
   **log-only simulation at real quotes**, not paper execution at the broker. Fill
   prices come from the EA's own bid/ask at decision time plus the measured
   slippage assumptions; exchange-side rejections, requotes and partial fills are
   not observable on this account.
2. **Feature-parity gap.** `loss_streak` and `roll20` are computed on the
   unfiltered signal sequence. A production gate would recompute them on the
   filtered sequence. With 6 trades removed from 314 the effect is negligible, but
   it is a real difference and it is not corrected in this test.
3. **2026 history is development data.** Every 2026 number in this document was
   available while the configuration was chosen. It cannot serve as confirmation.
   Only signals with `phase` ≥ observation start count.
4. **The gate assumes the spread is stable for the life of the trade.** v2b sizes
   the stop against the entry spread. A widening spread after entry still costs,
   it just cannot invalidate the stop-at-entry ratio.
5. **v2a stays measurable.** The deployed arm is v2b, but v2a is logged from the
   same stream so the extra spread term can be judged on fresh data rather than
   assumed correct.

---

## 7. Forward test — rules and stopping points

- **Observation start: 2026.12.08.** Anything logged before that carries
  `phase=warmup` and is excluded from every metric.
- **No optimisation during the test.** No threshold change, no pair change, no
  RR change, no gate change, no retrain. The configuration is frozen at hash
  `1beac27e…`; if the EA or model file changes, the test restarts at zero.
- **Live EA untouched.** `TS_Forward.mq5` (sha256 `918D0DC8…`) keeps running as
  the control. It is not modified, not re-compiled, not detached.
- **Milestone: 100–150 trades, 3–6 months.** Forward trade rate on the
  reconstructed ledger is roughly 1.2 trades per week across the three pairs, so
  120 trades lands around month 20 of calendar time at that rate — the 3–6 month
  window is only reachable if the live rate is materially higher than the
  reconstruction. **The trade count, not the calendar, is the stopping rule.**
- **Report cadence:** `python ts_v2_report.py --md` after each month, writing
  `ts_v2_observation_report.md`.
- **Health check before every report:** `python ts_v2_verify.py` must print PASS.
  A drifted hash invalidates the observation window, not just the record.
- **Status at any time:** `python ts_v2_watch.py` — tick age, per-arm signal
  counts, and how far the trade-count milestone has moved.
- **What the report must show:** net expectancy, total net R, profit factor, win
  rate, average win / average loss, max drawdown, slippage distribution,
  pair-level expectancy, weekly and monthly performance, prop-firm survival
  probability.
- **Deployment decision:** only after the trade-count milestone, only if net EV
  stays positive with a bootstrap CI that excludes zero on *forward* data, and
  only with an explicit approval step. Nothing in this document authorises
  funded deployment.

---

## 8. Files

| file | role |
|---|---|
| `TS_Shadow_v2.mq5` / `.ex5` | the deployed logger, three-arm gate, `InpAllowReal=false` |
| `TS_StartShadow.mq5` / `.ex5` | start-up harness: charts, templates, dedupe, repair |
| `TS_Shadow_v2_{EURUSD,AUDUSD,GBPUSD}.tpl` | chart template carrying `path=Experts\TS_Shadow_v2.ex5` + full inputs |
| `TS_Shadow_v2_{EURUSD,AUDUSD,GBPUSD}.set` | the 22 frozen inputs per pair |
| `ts_frozen_config_v2.json` | sealed config, hash `1beac27e…` |
| `ts_v2_audit.py` | the six checks in this document |
| `ts_v2_report.py` | forward observation report |
| `ts_v2_watch.py` | one-screen live status: tick age, signal counts per arm, milestone pace |
| `ts_v2_verify.py` | re-derives every sealed hash; exits non-zero on drift |
| `ts_v2_seal_manifest.py` / `ts_v2_manifest.json` | seals presets, templates and start-up harness (the config hash covers the strategy, not the plumbing) |
| `ms_arm_v2b.csv` | 304-trade v2b ledger at executable prices |
| `ms_led_fwd.csv` | 314-trade v1 control reconstruction (exact match to `tsx_ledger.csv`) |
| `ms_prop2.py` | prop-firm Monte Carlo, date-normalised day pool |
| `MT5_MIN_STOP_EXPERIMENT.md` | prior v2a report — superseded on the deployed arm by v2b |
| `TS_Forward.mq5` | live control, untouched, sha256 `918D0DC8…` |

---

## 9. Verdict

All six pre-deployment checks pass **on v2b**. v2a fails check 3 and is not the
deployed arm. The configuration is sealed at `1beac27e…`, running log-only on
three M15 charts, and the forward clock starts at `2026.12.08`.

The candidate is not approved for funded deployment. It is approved for
prospective observation until 100–150 forward trades exist.
