# TS_V2B — frozen archive

Preservation snapshot of candidate **v2b**, the leading historical strategy
candidate. Every file here is a byte-identical copy of the artifact that produced
the reported results. Nothing was recompiled, retrained, re-optimised or edited.

| | |
|---|---|
| Sealed config hash | `1beac27e233c0a57373022692395a243c4e0d9b5d2d5531722a1a840a39c0da0` |
| Parent / v1 control hash | `4df46b8c…` |
| v2a arm hash (not this archive) | `e7ddfa3d…` |
| Model sha256 | `1b404643dc9bde0c2140b5324fd180365e994ed39d4e835c14d65af060ea2a4f` |
| EA source sha256 | `c3ca6c9453c1a230e6717e27da7727223cd0461c6aa83a8a925d31601f7dad66` |
| Archive created | 2026-12-07 |

**On the hash.** The request named `e7ddfa3d` as the v2b hash. It is not: that
value belongs to **v2a**, the arm with the 2.0-pip floor and no spread term, which
the pre-deployment audit rejected at check 3. The deployed and archived arm is
**v2b**, sealed at `1beac27e…`. Both are recorded above so the distinction cannot
be lost later.

---

## 1. Strategy description

A machine-filtered sweep-reversal system on three FX majors, M15. The core
signal is a liquidity sweep of a recent swing high or low (the ICT turtle-soup
pattern), taken in the direction the higher timeframe supports. A gradient-boosted
classifier then scores the setup from 20 market-structure and cost features, and
the trade is taken only above a fixed probability threshold. Candidate v2 adds a
post-model execution filter that refuses setups whose stop would be too tight to
survive spread — the change that separates it from v1 and v2a.

The model is unchanged from v1. No retraining happened between v1 and v2b; the
only difference is the skip rule applied after the probability is computed.

## 2. Entry rules

1. **Sweep.** On the closed M15 bar, price takes out the highest high or lowest
   low of the prior `InpMssOffset` (10) bars, then closes back inside.
2. **Higher-timeframe agreement.** The sweep direction must agree with the
   `InpHigherTfMinutes` (60) trend filter.
3. **Feature vector.** 20 features are computed on the signal bar — direction,
   sweep flag, ATR percentage and ratio, risk in ATR and percent terms, distance
   to session high/low, hour, day of week, bars since sweep, ATR percentile,
   close position in range, bar range in ATR, 20- and 100-bar returns, EMA
   distance, cost in R, loss streak, rolling-20 win rate.
4. **Model gate.** GBM probability ≥ **0.678385**. Below threshold: logged as a
   rejected signal, no trade.
5. **v2b execution gate (the change).** Skip when
   `stop_pips < 2.0` **or** `stop_pips < 2.0 × entry spread`.
   The stop is never widened and the entry is never re-priced — a rejected
   signal is simply not taken.
6. **Session.** EURUSD trades London + New York. AUDUSD and GBPUSD are admitted
   around the clock; the spread gate is what protects them at rollover.

## 3. Stop-loss and take-profit

| item | value |
|---|---|
| stop anchor | signal candle extreme (`InpSlFromCandle=true`) |
| stop buffer | `InpSlPips = 5.0` pips beyond that extreme |
| risk unit | `risk_price = \|entry − stop\|` — the actual executable distance |
| take profit | `entry ± risk_price × RR` |
| RR EURUSD | 0.9 |
| RR AUDUSD | 0.9 |
| RR GBPUSD | 1.5 |
| broker minimum stop | 1.0 pip (10 points), dominated by the 2.0-pip floor |
| position size | `(0.50 % × equity) / (stop_pips × 10)` |

## 4. The minimum 2-pip stop rule

Two conditions, both must pass:

```
stop_pips >= 2.0
stop_pips >= 2.0 * entry_spread_pips
```

The second term is what makes the rule work. A 2-pip floor alone still admitted
21 signals whose stop was thinner than the spread, worst case a GBPUSD rollover
bar with a 3.0-pip stop against a 13.8-pip spread — 4.6× the stop. Those are dead
trades. With the spread term, `spread / stop ≤ 0.5` holds by construction, and the
audit measured a maximum realised ratio of 0.475 among kept trades.

## 5. Pair configuration

| pair | RR | session | stop buffer | size at 0.50 % risk (median) |
|---|---|---|---|---|
| EURUSD | 0.9 | London + NY | 5.0 pips | 0.65 lots |
| AUDUSD | 0.9 | all day | 5.0 pips | 0.68 lots |
| GBPUSD | 1.5 | all day | 5.0 pips | 0.64 lots |

All three: M15, 5-digit pricing, 1 pip = 10 points, contract 100 000, commission
`$7 / lot` round turn.

## 6. Historical results

304 trades at executable prices, costs included.

| metric | value |
|---|---|
| **win rate** | **68.09 %** (207 W / 97 L) |
| **net expectancy** | **+0.3188 R** per trade |
| **profit factor** | **1.88** |
| **maximum drawdown** | **5.77 R** |
| **historical trade count** | **304** |
| total net R | +96.9 |
| average win / average loss | +0.999 R / −1.133 R |
| payoff ratio | 0.882 |
| worst trade / best trade | −1.625 R / +3.015 R |

Per pair:

| pair | n | win % | net EV | PF | max DD |
|---|---|---|---|---|---|
| AUDUSD | 113 | 67.26 | +0.1322 | 1.35 | 4.53 |
| EURUSD | 71 | 83.10 | +0.5152 | 4.03 | 3.30 |
| GBPUSD | 120 | 60.00 | +0.3784 | 1.82 | 4.60 |

By year: 2024 n=104 +0.2797 R · 2025 n=108 +0.4277 R · 2026 n=92 +0.2352 R ·
2023 (prior regime) n=131 +0.0521 R.

Statistical strength: block-bootstrap 95 % CI on net EV `[+0.2126, +0.4230]`,
deflated Sharpe **99.0 %** at 216 trials, observed-slippage resample +0.2582 R.
The edge survives 1.00 R of extra slippage per trade and does not survive 1.25 R.

Prop-firm Monte Carlo at 0.50 % risk: 100.0 % survival, 99.8 % pass probability,
97.7 % survival under a −3 standard-error degradation.

## 7. Validation status

**Historical results positive. Forward validation pending.**

v2b is *not* approved for funded deployment. It is running prospectively in
log-only mode from `2026.12.08` on three M15 charts, with the live v1 control
untouched beside it. Deployment requires a forward block of 100–150 trades with a
bootstrap confidence interval on forward data that excludes zero, followed by an
explicit approval step.

## 8. Contents

```
01_ea/            EA source + compiled binary, start-up harness, v1 control copy
02_model/         GBM model, training metadata, feature contract
03_config/        frozen config, sealed preset + template files, hashes
04_ledger/        v2b 304-trade ledger, v2a and v1 arm ledgers, 2023 blocks
05_reports/       deployment audit, min-stop experiment, execution audit, forward test
06_risk/          prop-firm Monte Carlo output, slippage ladder
07_audit/         the six-check audit, integrity verifier, report + watch tools
08_build/         the code that produced the ledgers
09_pair_reports/  DERIVED pair-level performance (recomputed, not original)
MANIFEST.json     every file, its hash, and its verification status
MANIFEST.md       the same in readable form
```

## 9. Preservation rules observed

- Source file hashed, copied, archive copy hashed. Equal hashes required before
  the manifest was written.
- No recompile, no retrain, no re-optimisation, no renaming, no reformatting.
- `TS_Forward.mq5` (v1 live control) archived read-only at sha256
  `918d0dc88c92489eeec5e47e5717a80a88de51d422b1e6f030ec8335dfe1986f`.
- v2a and v1 ledgers preserved alongside v2b so the arms stay comparable.
- Files in `09_pair_reports/` are marked **derived** in the manifest — they are
  recomputed from the archived ledger, reproducible, and are not originals.
- The archive sits outside every active deployment path; nothing in `C:\MT5TS`
  reads from it.

Rebuild: `python archive_ts_v2b.py`
Verify: `python archive_ts_v2b.py --verify`
