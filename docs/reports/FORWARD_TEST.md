# Turtle Soup — forward test runbook

Frozen model, frozen threshold, frozen strategy config. This document is the
contract for the observation period. Read it before starting a run, and do not
change anything in it after the first live signal.

---

## 1. Status

| item | value |
|---|---|
| model | `ts_model.txt`, 400 trees, 11,600 nodes |
| sha256 | `1b404643dc9bde0c2140b532...` |
| threshold | `p >= 0.678385` (top 5% of training distribution) |
| trained on | 2021-01-06 .. 2026-11-24, 13,158 trades |
| in-sample AUC | 0.7770 |
| walk-forward net EV | **+0.2413R** (95% CI +0.1227 .. +0.3543, n=314) |
| parity gate | **PASS** on all three pairs |
| pre-flight audit | **PASS**, all 10 items — `AUDIT.md` |
| configuration hash | `4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0` |
| verdict | promising, not proven. See section 9. |

The walk-forward estimate is the only performance number in this document.
Anything the model produces on data before 2026-11-24 is in-sample and the
monitor will say so.

---

## 2. Frozen configuration

| pair | timeframe | RR | session | risk |
|---|---|---|---|---|
| EURUSD | M15 | 0.9 | server 10:00–23:59 | 1.0% |
| AUDUSD | M15 | 0.9 | all | 1.0% |
| GBPUSD | M15 | 1.5 | all | 1.0% |

EURUSD is the only pair with a session gate, and that gate is expressed on the
**broker clock** (`InpSessionTz = FWD_TZ_SERVER`). Expressing it in New York
time silently removes 86 trades a year and was worth catching.

Stop loss is anchored on the signal candle: long `low - 5 pips`, short
`high + 5 pips`. The 5 pips is a buffer, not the stop distance. Take profit is
`RR x` the realised stop distance.

Inputs that must match the table above:

```
InpMode        = FWD_LOG_ONLY      // 0
InpRiskPct     = 1.0
InpRR          = 0.9 / 0.9 / 1.5   // EURUSD / AUDUSD / GBPUSD
InpUseSession  = true (EURUSD only)
InpSessionTz   = 1  (FWD_TZ_SERVER, EURUSD only)
InpSessionStart= "10:00"           // EURUSD only
InpSessionEnd  = "23:59"           // EURUSD only
InpObserveFrom = 2026.11.25        // see section 4
```

---

## 3. Pre-flight

Run these in order. The forward test does not start until step 4 passes.

1. **Rebuild the model only if the feature pipeline changed.** Otherwise use
   the frozen file and check its hash:

   ```
   Get-FileHash ts_model.txt -Algorithm SHA256
   ```

   It must equal `ts_model_meta.json -> sha256`.

2. **Copy the model into the terminal common folder.** The EA reads
   `FILE_COMMON`, not the project directory:

   ```
   Copy-Item ts_model.txt "$env:APPDATA\MetaQuotes\Terminal\Common\Files\ts_model.txt" -Force
   ```

3. **Compile the EA.**

   ```
   metaeditor64.exe /compile:<terminal>\MQL5\Experts\TS_Forward.mq5
   ```

   Expect `0 errors, 0 warnings`.

4. **Run the parity gate.**

   ```
   python ts_gate.py
   ```

   Expected:

   ```
       pair   matched      eval     exact   state    max   costR
     EURUSD     99.9%   0.0e+00   100.0%   0.018    2.0   0.536  PASS
     AUDUSD     99.9%   0.0e+00   100.0%   0.036    3.0   0.765  PASS
     GBPUSD    100.0%   0.0e+00   100.0%   0.048    7.0   0.593  PASS
   GATE: PASS - harness ready for the observation period
   ```

   The gate fails if the MQL5 tree walk disagrees with the exported ensemble by
   more than 1e-9, if any market feature differs, if the stateful features
   drift, or if the EA matches fewer than 95% of research signals. A failing
   gate means the live probabilities are not the ones that were validated.

   The gate also fails on any unmatched signal in the **interior** of the run,
   so a real logic difference cannot hide inside the 95% tolerance. Six
   boundary rows are expected and individually explained in `AUDIT.md`
   section 5: four from the sweep detector's cold start on 2024-01-02, two from
   the data vintage on the final bar.

5. **Confirm the configuration hash.**

   ```
   python ts_hash.py
   ```

   It must print
   `4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0`.
   That hash covers `ts_model.txt` and `ts_frozen_config.json` together, so it
   changes if either the model or any frozen input changes.

6. **Clear old ledgers** before a fresh run. The EA appends.

   ```
   Remove-Item "$env:APPDATA\MetaQuotes\Terminal\Common\Files\ts_fwd_*.csv"
   ```

7. **Read `AUDIT.md`.** Ten items, all passing, with the residual risks listed
   at the bottom. Do not start until that document says PASS.

### Running the tester when another MT5 job is active

A second job on this machine launches `terminal64` with its own config and will
kill any instance it did not start. Use the portable copy instead — it has its
own data directory and does not compete:

```
.\run_tester_portable.ps1 -Expert TS_Forward -Symbol EURUSD ...
```

`C:\MT5TS` holds a portable install plus EURUSD/AUDUSD/GBPUSD history. It reads
the model from the shared common folder, so both runners see the same file.

---

## 4. Starting the observation period

Set `InpObserveFrom` to the first bar of the live period. Signals before that
timestamp are written with `phase = warmup` and are excluded from every number
in the monitor. This exists because `loss_streak` and `roll20` are built from
the EA's own resolved outcomes; at a cold start they are wrong for the first
~20 signals.

The model was trained through 2026-11-24. The observation period therefore
starts at **2026-11-25** and the first six months run to **2027-05-25**.

Three ledgers per symbol, all in the common folder:

| file | contents |
|---|---|
| `ts_fwd_signals_<SYMBOL>.csv` | every signal, accepted and rejected, with all 19 features, the probability, the threshold and the reject reason |
| `ts_fwd_outcomes_<SYMBOL>.csv` | simulated resolution of every signal in log-only mode: gross R, exit price, net R, spread |
| `ts_fwd_exec_<SYMBOL>.csv` | real fills, only in `FWD_DEMO` mode |

---

## 5. The six-month rule

**No retraining, no threshold change, no feature change, no pair added or
removed, for the first six months.** The point of the period is to find out
whether the frozen object behaves as advertised. Every change resets the clock
and destroys the only clean sample this strategy will ever get.

The one exception is a hard stop from section 8, which halts the test rather
than modifying it.

---

## 6. What the monitor measures

```
python ts_monitor.py
```

Reads the ledgers, writes `ts_monitor_report.md`, prints the report.

- **Checkpoints at 100 / 200 / 300 accepted trades.** Net EV, gross EV, win
  rate, profit factor, drawdown, AUC, Brier. At the observed rate of ~105
  trades a year, 100 trades is about twelve months.
- **Monthly** net EV, cost, win rate, AUC, Brier, mean predicted probability vs
  realised win rate.
- **Per pair.** EURUSD carried the walk-forward (+0.443R over 72 trades),
  AUDUSD was flat (+0.063R over 119). A pair going persistently negative is a
  finding, not a bug.
- **Predicted vs realised by probability decile.** If the top decile does not
  beat the bottom decile, the ranking has stopped working regardless of P&L.
- **Feature drift (PSI)** against `ts_reference.json`. `loss_streak` and
  `roll20` are excluded on purpose: they measure how long the EA has been
  running, not whether the market moved.
- **Execution cost.** Median all-in cost in R, against the walk-forward median
  of `0.2139R`. Median, not mean — a handful of 4-pip stops dominate the mean.
- **Rolling 100-trade window.** Net EV, PF, win rate, AUC.

### Alerts and what each one means

| alert | trigger | meaning | action |
|---|---|---|---|
| in-sample dry run | signals predate training end | plumbing test only | ignore the returns |
| feature drift | PSI > 0.25 | market regime moved out of the training distribution | halt, investigate, do not retrain |
| feature warn | PSI > 0.10 | mild shift | watch |
| cost drift | median cost > 1.5x baseline | broker widened spreads or slippage got worse | halt if it persists 100 trades |
| entry slippage | mean > 0.5 pip | execution quality degraded | investigate |
| rolling net EV | < 0 over last 100 trades | edge not showing | see section 8 |
| rolling AUC | < 0.52 | ranking stopped working | see section 8 |
| select rate | outside 70–140% of 5% | model not firing as expected | check for a data or feature problem |
| calibration gap | \|predicted − realised\| > 0.10 | probability scale drifted | expected; the threshold is a rank cut, not a probability |

---

## 7. Reading the checkpoints

The frozen expectation is `+0.2413R` per accepted trade, with a 95% interval of
`+0.1227 .. +0.3543`, a median max drawdown of 8.3% at 1% risk, and a p99 of
17.2%.

At 100 trades the standard error of the mean is about `1.06 / sqrt(100) = 0.106`.
A run of `+0.03R` at 100 trades is therefore **inside one standard error of the
forecast** and is not evidence of failure. A run of `-0.15R` at 100 trades is
about 1.5 standard errors below and is the first genuinely worrying reading.

Do not declare success at 100 trades. Do not declare failure at 100 trades.
The checkpoints exist to catch a broken harness early, not to grade the edge.

---

## 8. Pre-registered stop rules

Written before the first live signal so the decision is not made in the moment.

Halt the programme and re-open the research if **any** of these holds:

1. Rolling 100-trade net EV is below zero at two consecutive checkpoints.
2. Rolling AUC is below 0.52 at two consecutive checkpoints.
3. Median all-in cost exceeds 1.5x the `0.2139R` baseline for 100 consecutive
   trades.
4. PSI exceeds 0.25 on `risk_atr` or `cost_r`.
5. Select rate falls below 3.5% for a full calendar month.
6. Any parity regression: the gate fails after a recompile.

Halt is not a licence to retune. It ends the test and sends the strategy back to
research with the failure recorded.

---

## 9. Why the verdict is still "not proven"

- **Calibration slope is 0.11 / 0.14 / 0.21** across the three forward years.
  The model's probabilities are far more spread out than reality. The threshold
  works as a rank cut, so the ranking can still be right, but any decision that
  reads the probability as a probability is wrong.
- **n = 314 selected trades.** The deflated Sharpe is 98.8% against 4 trials,
  88.9% against 12, 53.1% against 60, and 26.5% against 200. The search that
  produced this configuration touched far more than 60 combinations, so treat
  the edge as "probably not noise" rather than "established".
- **AUDUSD is flat** (+0.063R over 119 trades). Two of three pairs carry it.
- **Costs are inside a narrow envelope.** The old execution sweep showed the
  edge dying at 2 pips of slippage. Live slippage is the single most likely
  cause of failure, which is why the cost alerts exist.
- **The earlier +0.1044R figure is superseded**, not because the threshold moved
  but because a feature was broken (section 10). The higher number comes from a
  cleaner feature set, not from tuning.

---

## 10. Change log

**2026-12-05 — stateful feature fix.** `loss_streak` was computed as *all*
negative trades so far rather than the trailing run, and the history it walked
was shared across all three pairs. The column became a monotone proxy for
position in the sample (max 6,608, mean 1,659) instead of a streak. The EA
implements the pair-local trailing streak, so the parity gate caught a
2-of-20-feature disagreement before the test started. `roll20` had the same
cross-pair contamination.

Fixed in `ts_master.py` and backfilled into `ts_master.csv` by
`ts_fix_state.py`. Consequences:

- `loss_streak` importance fell to 1.5%, confirming it is now a weak feature
  rather than a time index.
- The validation block re-selected the threshold at top 5% instead of top 10%.
- Walk-forward net EV moved from +0.1044R to +0.2413R.
- Model re-exported, threshold now `0.678385`.

The fix was made because the pipeline disagreed with itself, not because the
old result was unattractive. No other change was made in response to results.

**2026-12-05 — EURUSD session corrected.** The frozen EURUSD config runs on the
broker clock, 10:00–23:59. The EA previously forced every session through a
New York clock, which dropped 86 trades a year and broke parity on 3% of
signals. `InpSessionTz` was added.

**2026-12-05 — cost baseline corrected.** The monitor compared against
`0.1265R`, the all-signal mean cost, which is a different trade mix and
produced a false cost-drift alert on every run. The baseline is now `0.2139R`,
the median cost of the walk-forward selected set.

**2026-12-05 — pre-flight audit completed.** All ten items pass, written up in
`AUDIT.md` with evidence per item. Configuration hash recorded:
`4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0`.

Changes made *because of* the audit, all correctness fixes, none performance
related:

- `TS_Forward.mq5` now refuses to load a model whose `FEATURE_ORDER` line does
  not match the hard-coded build order. A re-export with reordered columns would
  previously have produced plausible but wrong probabilities.
- `PlaceDemoOrder()` gained an internal `if(InpMode != FWD_DEMO) return;` guard,
  so a future edit to the call site cannot submit orders from log-only mode.
- The outcome ledger now separates `spread_r`, `slip_r`, `comm_r` and records
  `entry_exec` (ask for longs, bid for shorts) beside `entry_level`.
- `ts_gate.py` now compares research to the EA only inside the window the EA
  actually walked, and fails on any interior mismatch rather than tolerating
  up to 5% of them.

Two residuals accepted rather than fixed, both documented in `AUDIT.md`:
short-side trigger tests fire on bid bars (up to one spread optimistic, bounded
at 0.046–0.145R), and `cost_r` uses the tester's modelled spread while research
uses M1 history (correlation 0.536–0.765).

No parameter, threshold, pair, or feature was changed in response to any
performance number. The frozen model hash is unchanged.

---

## 11. Files

| file | role |
|---|---|
| `TS_Forward.mq5` | the EA. log-only by default, refuses live accounts unless `InpAllowReal` |
| `ts_model.txt` | frozen 400-tree ensemble + threshold, parsed at init |
| `ts_model_meta.json` | hash, training window, expected select rate, baseline AUC |
| `ts_reference.json` | per-feature decile bins + training histogram, drives PSI |
| `ts_master.csv` | 13,158 research trades with real per-trade spread |
| `ts_chrono.py` | expanding-window walk-forward, writes `ts_forward_selected.csv` |
| `ts_chrono_stats.py` | bootstrap, permutation, deflated Sharpe, calibration, stability |
| `ts_export_model.py` | rebuilds the frozen model, meta and reference |
| `ts_parity.py` | single-pair feature and evaluator diff |
| `ts_gate.py` | three-pair pass/fail gate. **Run before every live start.** |
| `ts_hash.py` | recomputes the configuration hash and file hashes |
| `ts_config_hash.json` | the recorded configuration hash for this observation period |
| `ts_frozen_config.json` | every frozen input in one machine-readable file |
| `AUDIT.md` | the ten-item pre-flight audit, with evidence and residuals |
| `run_tester_portable.ps1` | tester runner for `C:\MT5TS`, used when another MT5 job is active |
| `ts_monitor.py` | observation report and alerts |
| `ts_fix_state.py` | one-off repair of the stateful features in `ts_master.csv` |
| `ts_exec.py` | same-bar ambiguity check, execution scenario sweep |
| `ts_prop.py` | prop-firm career Monte Carlo |

---

## 12. The one-line version

Frozen model, frozen threshold, three pairs, one six-month window, a gate that
refuses to start if the EA and the research disagree, and a monitor that reports
what happened rather than what was hoped. Run `ts_gate.py`, set
`InpObserveFrom`, start the EA, and read the checkpoints without touching
anything.
