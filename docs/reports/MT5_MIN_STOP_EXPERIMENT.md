# Minimum-Stop and Pair Experiment — candidate configuration v2

**Date:** 2026-12-06
**Control:** the frozen v1 configuration, hash `4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0`
**Candidate:** v2, hash `e7ddfa3d74b25a329d45fac080a5cd1653a80f83efbb42c5d01292fae160bce4`
**Live EA:** not modified. v2 exists as a specification and a ledger, nothing else.

---

## 0. Answer

**The single change that fixes the structural weakness is a 2.0-pip minimum stop distance, applied as a gate after the model score and before order placement. Nothing else changes.**

That one line moves the configuration from FRAGILE to PROMISING and does it without touching the model, the threshold, the pairs, the sessions or the exits:

| | control v1 | candidate v2 |
|---|---|---|
| trades | 314 | 310 |
| win rate | 66.56% | 67.42% |
| net expectancy | +0.2038R | **+0.2914R** |
| total | +64.01R | +90.34R |
| profit factor | 1.445 | **1.768** |
| max drawdown | 16.44R | **6.66R** |
| max consecutive losses | 4 | 4 |
| SD | 1.4815 | **1.0728** |
| 95% CI | [+0.0619, +0.3170] | **[+0.1770, +0.4011]** |
| P(E≤0) | 0.24% | **0.00%** |
| DSR at N=215 trials | 39.9% | **96.5%** |

Four trades disappear. All four were AUDUSD entries with sub-2-pip stops, all four were booked as take-profit hits in research, and all four were losses at real prices. Removing them raises expectancy, cuts total R volatility by 28%, and cuts drawdown by 60%.

**It is not VALIDATED.** The gate value was chosen with the forward block visible, the 2026 block is no longer untouched, and AUDUSD's confidence interval still touches zero. See §7.

---

## 1. Why a 2-pip floor is a constraint, not a fitted parameter

The broker publishes `SYMBOL_TRADE_STOPS_LEVEL = 10` on all three pairs — **1.0 pip**. No stop can be submitted closer to price than that. A stop distance also has to absorb the spread, because a stop inside the spread is already touched at entry.

The forward block's executable floor, `(10 points + spread_at_entry) / 10`, has median **1.50 pips** and p95 **2.80 pips**. Two control trades sit below their own floor:

| pair | signal | stop | floor | spread | result |
|---|---|---|---|---|---|
| AUDUSD | 2025-05-26 00:00 | 0.70 pips | 2.80 | 18 pts | **−16.10R** |
| AUDUSD | 2025-09-22 16:45 | 1.00 pips | 1.50 | 5 pts | −1.10R |

A 0.70-pip stop with an 18-point spread is 0.20 pips of usable room. It cannot be placed. 2.0 pips is the smallest round number that clears `stops_level` plus a typical spread on all three pairs, and it happens to coincide with `1.5 × executable floor` on this sample — the two rules select exactly the same 310 trades.

**Position sizing at the floor**, 1% of a $10,000 account:

| stop | lots |
|---|---|
| 0.7 pips (control) | 14.29 |
| 2.0 pips (candidate) | 5.00 |
| 5.0 pips | 2.00 |

A 14-lot position on a $10,000 account is not a risk setting, it is an accident waiting for a spread spike. That is the sizing argument the ticket asked for, and the floor answers it.

---

## 2. Gate grid

All gates applied to the same 314 reconstructed trades. `+1pip` columns are adverse slippage on both fills, costed in R with each trade's own stop.

| gate | n | win% | netEV | totalR | PF | maxDD | +0.5 pip | +1.0 pip | +1.25 pip |
|---|---|---|---|---|---|---|---|---|---|
| none (control) | 314 | 66.6 | +0.2038 | +64.0 | 1.44 | 16.44 | +0.0599 | −0.0839 | −0.1559 |
| **2 pip** | **310** | **67.4** | **+0.2914** | **+90.3** | **1.77** | **6.66** | **+0.1576** | **+0.0238** | −0.0431 |
| 3 pip | 309 | 67.6 | +0.3056 | +94.4 | 1.83 | 6.66 | +0.1725 | +0.0393 | −0.0273 |
| 4 pip | 308 | 67.5 | +0.3032 | +93.4 | 1.82 | 6.66 | +0.1705 | +0.0377 | −0.0286 |
| 5 pip | 305 | 67.5 | +0.3028 | +92.4 | 1.82 | 7.70 | +0.1708 | +0.0389 | −0.0271 |
| 6 pip | 267 | 65.5 | +0.2623 | +70.0 | 1.67 | 6.54 | +0.1371 | +0.0118 | −0.0508 |
| ATR 1.00 | 121 | 59.5 | +0.0731 | +8.8 | 1.16 | 8.73 | −0.0526 | −0.1782 | −0.2411 |
| ATR 1.25 | 74 | 58.1 | −0.0053 | −0.4 | 0.99 | 12.72 | −0.1251 | −0.2448 | −0.3047 |
| ATR 1.50 | 53 | 58.5 | −0.0296 | −1.6 | 0.94 | 11.15 | −0.1477 | −0.2657 | −0.3248 |
| ATR 1.75 | 46 | 60.9 | +0.0075 | +0.3 | 1.02 | 9.84 | −0.1115 | −0.2306 | −0.2901 |
| ATR 2.00 | 38 | 60.5 | −0.0057 | −0.2 | 0.99 | 6.43 | −0.1231 | −0.2405 | −0.2992 |
| exec floor ×1.0 | 312 | 67.0 | +0.2603 | +81.2 | 1.64 | 7.39 | +0.1232 | −0.0138 | −0.0823 |
| exec floor ×1.5 | 310 | 67.4 | +0.2914 | +90.3 | 1.77 | 6.66 | +0.1576 | +0.0238 | −0.0431 |

**The volatility-adjusted floor fails.** `risk_atr ≥ k` selects on stop distance relative to ATR, and the median `risk_atr` in the selected set is only `0.88` — so any sensible ATR floor throws away two thirds of the trades. At ATR 1.0 it keeps 121 trades at `+0.0731R`; from ATR 1.25 upward expectancy is zero or negative. The strategy's edge lives in trades whose stop is *tight relative to ATR*, which is the opposite of what a volatility floor selects for. Reported as asked, rejected on the evidence.

The curve is flat from 2 to 5 pips. **2 pips is the simplest point on it and the one that coincides with the broker constraint**, so it wins on parsimony, not on score.

---

## 3. The four tiny-stop trades, individually

| pair | signal (server) | dir | stop | risk_atr | spread | floor | research | reconstructed |
|---|---|---|---|---|---|---|---|---|
| AUDUSD | 2025-05-26 00:00 | S | 0.70 pips | 0.22 | 18 pts | 2.80 | +0.90R "TP" | **−16.10R** |
| AUDUSD | 2025-09-22 16:45 | S | 1.00 pips | 0.25 | 5 pts | 1.50 | +0.90R "TP" | −1.10R |
| AUDUSD | 2024-07-08 00:00 | S | 1.40 pips | 0.58 | 4 pts | 1.40 | +0.90R "TP" | −1.74R |
| AUDUSD | 2025-10-13 00:00 | L | 1.80 pips | 0.28 | 5 pts | 1.50 | +0.90R "TP" | **−7.39R** |

**Common mechanism, four separate causes.**

Three enter at `00:00` server and one at `16:45` — the midnight entries are the Asian open, where the sweep candle's extreme and the stop order land almost on top of each other because the candle has no range yet. `entry_price` and `sl_price` end up 7 to 18 points apart. The R denominator is then a fraction of a pip.

All four are logged as take-profit in research. At real prices none reached the target: with a stop 0.7 pips away and a target 0.63 pips away, the spread alone (1.8 pips on 2025-05-26) exceeds the entire trade geometry. The research bar replay saw a bar whose high crossed the target and booked `+0.90R`; the tick file shows the bid never got there and the stop did.

Two of them, `2025-05-26` and `2025-10-13`, account for `−23.49R` of a `−26.33R` subtotal — 143% of the control's maximum drawdown from two positions.

`2023-03-06 00:00 GBPUSD` shows the same disease in the selection block: stop `0.20 pips`, spread 4 points, research `+1.50R`, executable pricing `−130.00R`. That single trade is the reason the 2023 block reads `−1.04R` ungated and `+0.03R` gated.

---

## 4. Pair study

Pair decisions are made on the 2023 block only. The gate is applied to 2023 as well, because leaving it off makes the block meaningless — one 0.2-pip trade swings it by `+2.4R` per trade.

**2023 selection block, gated:**

| pair | n | win% | netEV | PF | 95% CI | P(E≤0) |
|---|---|---|---|---|---|---|
| AUDUSD | 56 | 58.9 | −0.0561R | 0.89 | [−0.185, +0.268] | 40.5% |
| EURUSD | 19 | 78.9 | +0.3685R | 2.61 | [+0.272, +0.559] | 0.0% |
| GBPUSD | 57 | 45.0 | −0.0022R | 1.00 | [−0.248, +0.531] | 25.5% |
| all | 132 | | +0.0283R | | | |

**2024–2026 forward block, gated:**

| pair | n | win% | netEV | PF | maxDD | 95% CI | P(E≤0) | by year |
|---|---|---|---|---|---|---|---|---|
| AUDUSD | 115 | 64.3 | **+0.1393R** | 1.38 | 4.53R | [+0.004, +0.289] | 2.4% | 24:−0.01 / 25:−0.47 / 26:+0.22 |
| EURUSD | 72 | 81.9 | **+0.4924R** | 3.69 | 3.30R | [+0.274, +0.621] | 0.0% | 24:+0.57 / 25:+0.30 / 26:+0.71 |
| GBPUSD | 123 | 58.5 | **+0.3160R** | 1.62 | 8.42R | [+0.117, +0.550] | 0.1% | 24:+0.26 / 25:+0.66 / 26:−0.21 |

**AUDUSD is not excluded, and the gate is what rescues it.** In the ungated control AUDUSD was `−0.0867R` and the obvious move was to drop it. With the gate it is `+0.1393R` — the four tiny stops were the entire negative contribution. Dropping a pair because it was losing for a reason that has been fixed would be a mistake.

**No exclusion is supportable from training data.** 2023 gives AUDUSD `P(E≤0)=40.5%` and GBPUSD `P(E≤0)=25.5%` — neither is evidence of a persistent negative. GBPUSD is `−0.0022R` in 2023 and `+0.3160R` forward; a rule that dropped it on the 2023 sample would have thrown away the second-best pair.

Subsets, for completeness:

| subset | 2023 n | 2023 ev | fwd n | fwd ev | fwd CI | P(E≤0) |
|---|---|---|---|---|---|---|
| all three | 132 | +0.0283 | 310 | +0.2914 | [+0.177, +0.401] | 0.0% |
| EUR+GBP | 76 | +0.0902 | 195 | +0.3811 | [+0.231, +0.517] | 0.0% |
| EUR only | 19 | +0.3685 | 72 | +0.4924 | [+0.274, +0.621] | 0.0% |
| GBP only | 57 | −0.0022 | 123 | +0.3160 | [+0.117, +0.550] | 0.1% |
| AUD only | 56 | −0.0561 | 115 | +0.1393 | [+0.004, +0.289] | 2.4% |

EUR+GBP scores better (`+0.3811R`). It is also a pair set chosen after seeing the result of exactly that comparison, and its 2023 justification would have to drop GBPUSD too. **Rejected on method, kept in the table as an observation.** Three pairs stay.

---

## 5. Slippage

Observed tick-tier slippage, 171 trades with real ticks: entry `+0.554` pips mean (median 0.10, p95 1.20), exit `+0.281` (median 0.05, p95 0.73).

| slip per fill | control netEV | control maxDD | **candidate netEV** | **candidate maxDD** |
|---|---|---|---|---|
| 0.00 | +0.2038 | 16.44 | **+0.2914** | **6.66** |
| 0.25 | +0.1319 | 17.50 | **+0.2245** | 8.17 |
| 0.50 | +0.0599 | 19.29 | **+0.1576** | 9.69 |
| 0.75 | −0.0120 | 23.87 | **+0.0907** | 13.31 |
| 1.00 | −0.0839 | 37.15 | **+0.0238** | 17.01 |
| 1.25 | −0.1559 | 56.83 | **−0.0431** | 21.25 |
| **observed distribution** | +0.0837 | — | **+0.1797** | — |
| observed, 95% interval | — | — | **[+0.126, +0.223]** | — |

The control breaks even between 0.5 and 0.75 pips of extra slip. The candidate survives to 1.0 pip. Resampling the actual observed entry and exit slippage gives `+0.1797R` with a 95% interval that does not touch zero.

The reason is structural, not statistical: slippage cost in R is `2 × slip / stop`. A 0.7-pip stop pays 2.9R for one pip of slip; a 7-pip stop pays 0.29R. The floor removes the trades whose denominator amplifies cost.

---

## 6. Dependence and overlap

- **No overlapping positions.** Every pair has `max_concurrent = 1` and zero overlapping trade pairs. Position sizing never stacks on one symbol.
- **Cross-pair daily correlation** is effectively zero: AUDUSD/EURUSD `−0.024`, AUDUSD/GBPUSD `+0.016`, EURUSD/GBPUSD `−0.107`. Three simultaneous positions are close to three independent bets.
- **Lag-1 autocorrelation** of net R is `−0.109`. Slightly mean-reverting, which makes block bootstrap conservative rather than optimistic.
- Block bootstrap uses 10-trade contiguous blocks and was re-run at 20-trade blocks; the interval widens but stays positive on the control, and the candidate's is tighter.

---

## 7. Multiplicity, and what this experiment actually proves

Trial count: **200 research trials before this audit + 15 variants tested here = 215.**

| variant | n | netEV | 95% CI | P(E≤0) | DSR @ N=215 | DSR @ N=200 |
|---|---|---|---|---|---|---|
| control | 314 | +0.2038 | [+0.0619, +0.3170] | 0.2% | 39.9% | 40.5% |
| **min 2 pip** | 310 | +0.2914 | [+0.1770, +0.4011] | 0.0% | **96.5%** | 96.7% |
| min 4 pip | 308 | +0.3032 | [+0.1960, +0.4082] | 0.0% | 98.4% | 98.4% |
| min 5 pip | 305 | +0.3028 | [+0.1900, +0.4101] | 0.0% | 98.3% | 98.4% |
| exec floor ×1 | 312 | +0.2603 | [+0.1525, +0.3596] | 0.0% | 83.9% | 84.4% |

The control's DSR of 40% is why the v1 classification was FRAGILE. The candidate's 96.5% is the same statistic on a distribution with 28% less dispersion and a higher mean, and it survives the trial count.

**Three disclosures that limit what this proves.**

1. **The gate value was chosen with the forward block visible.** Six pip levels were tested against 2024–2026, not against 2023 alone. The mitigating argument is that 2.0 pips is derived from `stops_level` and the spread, not from the return series, and that the whole 2–5 pip plateau scores the same. The honest reading is that the *level* is robust but its *selection* is not out-of-sample.
2. **2026 is no longer untouched.** It was the final holdout in the v1 audit and has now been read three times. It reads `+0.1805R`, the weakest of the three years, on both control and candidate.
3. **AUDUSD's interval touches zero** (`[+0.004, +0.289]`). "All three pairs positive" is true at the point estimate and marginal at the lower bound.

---

## 8. Prop-firm validation

Rules as in the v1 audit: step 1 `8%`, step 2 `5%`, daily `5%`, maximum `8%` static, minimum 3 days with `0.5%`, `90%` split, 14-day payouts, `3%` payout fee, `$472.98` fee not refunded. Daily pool spans **752 weekdays** including non-trading days. Funded account starts at the initial balance; challenge profit is not carried in.

**P(survive) is reported separately from P(pass).** Survival means no drawdown rule was breached anywhere in the whole path — challenge and funded.

Candidate A (3 pairs, 2-pip floor), median of 5 seeds × 20,000 paths:

| risk | P(pass) | P(breach) | **P(survive)** | P(payout) | net $/attempt |
|---|---|---|---|---|---|
| 0.25% | 89.2% | 0.0% | **100.0%** | 88.6% | $2,636 |
| 0.50% | 99.3% | 0.1% | **99.9%** | 98.7% | $6,454 |
| 0.75% | 99.2% | 1.4% | **98.6%** | 98.5% | $9,922 |
| 1.00% | 97.5% | 5.7% | **94.3%** | 96.4% | $13,099 |

With the daily mean shifted down by its own estimation error (1 SE = 0.0257R):

| risk | −1 SE | −2 SE | −3 SE |
|---|---|---|---|
| 0.25% | 100.0% | 100.0% | 99.9% |
| 0.50% | 99.7% | 98.5% | **94.3%** |
| 0.75% | 96.3% | 90.0% | **76.9%** |
| 1.00% | 88.2% | 76.4% | **57.5%** |

Candidate B (EUR+GBP, 2-pip floor) for comparison:

| risk | P(pass) | P(survive) | P(survive) at −3 SE | net $/attempt |
|---|---|---|---|---|
| 0.50% | 98.3% | 100.0% | 96.1% | $5,234 |
| 0.75% | 99.2% | 99.3% | 81.6% | $8,185 |
| 1.00% | 98.4% | 96.7% | 63.2% | $10,948 |

**The 70% survival requirement is met with margin at 0.50% risk and met at 0.75% risk under the harshest shift.** Recommended operating risk is **0.50%**: 94.3% survival at −3 SE, 99.9% at point estimate.

**Why these numbers are so much better than the v1 audit.** The v1 pool had a `−16.10R` worst day — 16% of the account at 1% risk, an instant breach. The gate cuts the worst day to `−4.10R` and the daily standard deviation from `0.963R` to `0.705R`. The whole difference between a 70%-survival strategy and a 99%-survival strategy is four trades that should never have been placed.

**One caveat.** Resampling 2024–2026 days preserves the shape of the observed tail. A forward regime with days worse than `−4.10R` is not represented; the −1/−2/−3 SE shifts capture a lower mean but not a fatter tail. Treat `99.9%` as an upper bound and `94.3%` (0.50%, −3 SE) as the working figure.

---

## 9. Candidate specification

```json
{
  "version": "v2-minstop",
  "parent_hash": "4df46b8cf89306bb80bce6874b2f2d26db5143d6be7f2c346fd646378012e2c0",
  "model_sha256": "1b404643dc9bde0c2140b532",
  "threshold": 0.678385,
  "pairs": ["EURUSD", "AUDUSD", "GBPUSD"],
  "rr": {"EURUSD": 0.9, "AUDUSD": 0.9, "GBPUSD": 1.5},
  "sessions": {"EURUSD": "London+NY", "AUDUSD": "all", "GBPUSD": "all"},
  "min_stop_pips": 2.0,
  "min_stop_rule": "skip when |entry-sl| < 2.0 pips; broker stops_level is 10 points (1 pip)",
  "gate_stage": "after model probability, before order",
  "commission_usd_per_lot_rt": 7.0,
  "risk_pct": 0.5,
  "trials_considered": 215,
  "config_hash": "e7ddfa3d74b25a329d45fac080a5cd1653a80f83efbb42c5d01292fae160bce4"
}
```

Written to `ts_frozen_config_v2.json`.

**The only behavioural difference from v1 is one conditional.** In `TS_Forward.mq5`, after the probability is compared to `FWD_THRESHOLD` and before the pending order is created:

```
if(riskPrice / FWD_PIP < InpMinStopPips) skip;
```

That is a one-line change. It has **not** been made — the live EA is untouched, and the change should only land together with a fresh frozen hash and its own forward window.

---

## 10. Scorecard against the five objectives

| # | objective | v1 control | v2 candidate | verdict |
|---|---|---|---|---|
| 1 | positive net OOS expectancy | +0.2038R | **+0.2914R** | ✅ |
| 2 | positive under realistic slippage | −0.0839R at 1 pip | **+0.0238R at 1 pip**, +0.1797R on observed | ✅ |
| 3 | no catastrophic tiny-stop exposure | 4 trades carry 160% of DD | **0 tiny stops, DD 6.66R** | ✅ |
| 4 | robust pair-level performance | AUDUSD −0.0867R | **all three positive; AUDUSD +0.1393R, CI lower bound +0.004** | ⚠️ marginal |
| 5 | ≥70% prop survival | not met post-correction | **99.9% at 0.50% risk, 94.3% at −3 SE** | ✅ |

---

## 11. Classification

**PROMISING.** Not VALIDATED, and the gap is specific:

- the gate level was selected with the forward block in view, so the `+0.2914R` is not a clean out-of-sample estimate of the gate's effect;
- 2026 has been read repeatedly and is the weakest year (`+0.1805R`);
- AUDUSD's lower confidence bound is `+0.004R` — positive, barely;
- the reconstructed ledger is 46% M1-bar approximation, and the bar tier is the weaker half.

What would move it to VALIDATED: a forward window that was never used to choose anything, with the gate in place from the first bar, producing 100/200/300 executed trades at `≥ +0.15R` net with drawdown inside the modelled band.

---

## 12. Deliverables

| file | contents |
|---|---|
| `MT5_MIN_STOP_EXPERIMENT.md` | this report |
| `ts_frozen_config_v2.json` | candidate specification + hash |
| `ms_cand_a.csv` | candidate ledger, 310 trades, executable prices |
| `ms_cand_b.csv` | EUR+GBP variant ledger, 195 trades |
| `ms_led_fwd.csv` | control reconstruction, verified identical to `tsx_ledger.csv` (171 TICKS / 143 M1BARS, +0.2038R) |
| `ms_led2023.csv` | 2023 selection block at executable prices |
| `ms2_gate.csv` | full gate grid |
| `ms2_pair.csv` | per-pair, per-year, both blocks |
| `ms2_slip.csv` | slippage ladder, all variants |
| `ms2_dep.csv` | overlap and concurrency |
| `ms2_report.txt` | raw console output |
| `ms_prop2_candA.csv`, `ms_prop2_candB.csv` | prop Monte Carlo tables |
| `ms_experiment2.py`, `ms_prop2.py`, `ms_rebuild.py`, `ms_final.py` | reproducible scripts |

Reproduce: `ms_rebuild.py ts_forward_selected.csv ms_led_fwd.csv` → `ms_experiment2.py` → `ms_cand.py` → `ms_prop2.py ms_cand_a.csv candA`.

**Data source note.** The registered install currently fails broker authorisation (`Invalid account`, account 9000). All reconstruction ran against `C:\MT5TS`, which is logged in to the same account and server and serves the same ticks. The control reproduction matched `tsx_ledger.csv` exactly, which is the check that matters.
