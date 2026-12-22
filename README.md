# ICT Turtle Soup — candidate v2b (TS v2b)

Machine-filtered liquidity-sweep reversal on EURUSD, GBPUSD, AUDUSD (M15),
live on a funded account since 2026-12-17. This repo is the complete,
byte-identical strategy package: signal EA, frozen LightGBM model, live
deployment EA + AquaGuard risk library, research ledgers, experiment tools,
and VPS ops scripts.

Research code. Trading involves risk of loss; nothing here is financial advice.

## Strategy in one page

1. **Sweep (ICT Turtle Soup).** On a closed M15 bar, price sweeps the highest
   high / lowest low of the prior 10 bars and closes back inside
   (`ICT_TurtleSoup.mq5`, an exact MQL5 port of the Pine v5 "ICT Turtle
   Soup | Flux Charts" indicator). The sweep must agree with the 60-minute
   trend filter.
2. **Model gate.** A frozen LightGBM classifier (400 trees, 20 features)
   scores the setup at the signal bar. Frozen threshold inside
   `model/ts_model.txt`: `p >= 0.6783854775`. Features: direction, sweep
   side, ATR %, risk/ATR, risk %, distance to swing high/low, hour, day of
   week, bars since sweep, ATR ratio/percentile, close position, bar range
   in ATR, 20/100-bar returns, EMA distance, cost in R, loss streak,
   rolling-20 win rate. See `model/ts_model_meta.json`.
3. **v2b execution gate (the v2b change).** Skip when
   `stop < 2.0 pips` **or** `stop < 2.0 × entry spread`. The stop is never
   widened and the entry never re-priced — a rejected signal is not taken.
   This separates v2b from v1 (no floor) and v2a (pips floor only).
4. **Entry / stop / target.** Entry at market on the next bar. SL = signal
   candle extreme ∓ 5 pips buffer (`InpSlPips=5`). RR by pair: EURUSD 0.9,
   GBPUSD 1.5, AUDUSD 0.9. EURUSD trades a session window; GBPUSD/AUDUSD
   around the clock (the spread gate protects them at rollover).

Live note: the VPS deployment overrides the model threshold to **0.6471**
via EA input `InpThresholdOverride` (model file untouched, hash-pinned).
`mt5/presets/*_live.set` reproduce the exact live inputs; `*_shadow.set`
are log-only equivalents for safe experimentation.

## Repo map

| path | contents |
|---|---|
| `mt5/ICT_TurtleSoup.mq5` | signal source (Pine port, bar-close simulation) |
| `mt5/TS_Shadow_v2.mq5` | shadow logger: v1 / v2a / v2b decisions per signal, no orders |
| `mt5/TS_Shadow_v2c.mq5` | v2c variant logger |
| `mt5/TS_AquaGuard_v1.mq5` | **live EA** (build 5): signal + model + v2b gate + AquaGuard authorization |
| `mt5/AquaGuard.mqh` | risk library: per-trade 0.5% budget sized on the fill price, aggregate cap, daily/trailing drawdown halts, persistent state |
| `mt5/bin/TS_AquaGuard_v1.ex5` | precompiled live binary (matches source hash below) |
| `mt5/presets/` | `.set` files per pair: `*_shadow` (log-only) and `*_live` (exact VPS inputs) |
| `model/` | frozen `ts_model.txt` (400-tree flat ensemble), meta + feature reference |
| `config/ts_frozen_config_v2.json` | sealed v2b configuration (hash `1beac27e…`) |
| `data/ts_master.csv` | 13,158 research signals 2021-01-06 → 2026-11-24 with real-spread costs |
| `data/ledger/` | frozen forward ledgers (`ms_led_fwd`, `ms_arm_v1/v2a/v2b`, 2023 selection) |
| `data/risk/`, `data/pair_reports/` | prop-firm survival sims, per-pair performance |
| `python/` | research pipeline (dataset builder, training/export, parity, replay, rebuild) |
| `experiments/sweep_gate.py` | gate/threshold sweep + cadence — no MT5 needed |
| `experiments/false_negative_audit.py` | rejection autopsy (research + live shadow), EV-gate policy test, calibration, habitat slices |
| `experiments/ict2022_model.py` | ICT 2022 mentorship model (bias → raid → MSS → FVG entry) mechanical backtest |
| `experiments/ict2022_ml.py` | ML filtration over ICT 2022 setups (train ≤2023, validation 2024, test ≥2025) |
| `experiments/ict2022_variants.py` | ICT 2022 variation search: 45 predefined variants screened on 2021–2024, finalists confirmed once on 2025–2026 |
| `experiments/newpair_screen.py` | Frozen-model extrapolation screen on six unseen pairs (negative result) |
| `experiments/pooled_retrain.py` | Pooled 9-pair retrain: train ≤2024, threshold on 2025, test 2026 untouched |
| `scripts/compile.ps1` | local Windows MetaEditor compile (never VPS/Wine) |
| `scripts/run_tester.ps1` | headless MT5 tester runner |
| `ops/` | VPS monitoring scripts (verify / health / fill-capture / backup). Account id comes from env `TS_ACCOUNT` |
| `docs/` | frozen archive README, manifest, audit reports |

## Hashes (live build 5, 2026-12-18)

| artifact | sha256 |
|---|---|
| `mt5/TS_AquaGuard_v1.mq5` | `0745d5f5a1250cb8bfa359817c65f270edad2dd1b6920908803a3ec52f9d37e1` (64,921 B) |
| `mt5/bin/TS_AquaGuard_v1.ex5` | `1d0b639476cc410b5773f7bcd77e169cbf3d13e7013e082d004950532dd3a54b` (87,796 B) |
| `mt5/AquaGuard.mqh` | `28bea8a5f7f8414979867f020ace532ab41c9798c74f6ab9cd5fe7e640787b07` |
| `model/ts_model.txt` | `1b404643dc9bde0c2140b5324fd180365e994ed39d4e835c14d65af060ea2a4f` |

## Experiment quickly

No MT5 required for gate/threshold work:

```powershell
pip install -r requirements.txt
python experiments\sweep_gate.py            # forward-ledger gate sweep
python experiments\sweep_gate.py --cadence  # scored ts_master cadence (in-sample!)
python experiments\false_negative_audit.py  # rejection autopsy + EV-gate bake-off
                                            # + calibration + habitat slices
python experiments\false_negative_audit.py --live-dir C:\path\to\live_shadow_files
```

The audit's headline checks (2026-12-21 run): the live shadow book's
rejected pool lost money (near-miss band included), so the entry bar is
protecting rather than starving; an EV-style gate (confidence × reward −
cost) did *not* beat the current probability + stop/spread gates on the
forward ledger; the model is roughly calibrated pooled but GBPUSD is weak
at low confidence. Re-run `--live-dir` as the shadow book grows.

ICT 2022 model test (`experiments/ict2022_model.py`, M5 2025-01→2026-10,
EURUSD/GBPUSD/AUDUSD, real spreads, textbook rules, no tuning): the
mechanical raid → MSS → FVG sequence has no edge in this window. Canonical
midpoint entry: 250 trades, 25.2% wins, −0.35R/trade. Edge entry, market
entry on the shift, wider swing, and no-bias ablation all land between
−0.25R and −0.44R. Market entry (no retrace) is least bad — limit fills at
the gap carry adverse selection — but still negative on every pair. The
discretionary model relies on HTF bias judgement, setup selectivity, and
trade management that a fixed rule set does not reproduce; as a standalone
systematic arm it does not clear the bar next to TS v2b.

ML filtration (`experiments/ict2022_ml.py`, M15 setups 2021–2026, 1,739
setups, market entry for every event): unfiltered setups lose in every
split (test 2025–26: −0.093R/trade). A win/lose classifier chosen on 2024
validation lifts test win rate 48% → 69% but leaves EV unchanged (−0.093R)
— it learns to pick small wins. A profit-regression filter does better:
test EV −0.093R → −0.007R keeping 33% of setups, but the validation-chosen
subset is still negative in 2024 (−0.095R), so no split shows a positive
edge. Filtration removes most of the bleeding; it does not create an edge
in this setup family as defined.

Variation search (`experiments/ict2022_variants.py`): 45 predefined
variants (entry midpoint/edge/deep/market × stop raid/FVG/MSS-candle ×
target liquidity/1.5R/2R/3R × swing 5/10 × bias any/aligned/opposed ×
kill zone any/London/NY × Silver-Bullet hours × minimum FVG/target),
screened on 2021–2024 only. Every single-axis change lost on the screen
years except the Silver-Bullet-hours filter at +0.016R (n=128, noise
level); a greedy combination reached only −0.009R on screen. On the
untouched 2025–2026 test the base recipe was +0.058R and the greedy
finalist +0.339R (n=76) — positive but inconsistent with their screen
results, i.e. recent-regime luck, not a robust variant. The search also
caught a simulation mirage: one "+156R" trade from a near-zero stop
distance (entry retraced exactly to the raid extreme); a 2-pip minimum
risk rule (mirroring TS v2b's gate) removes it. Conclusion: within this
mechanical definition space no robust ICT 2022 variation was found; the
discretionary model's edge, if any, lives in selections the fixed rules
do not capture.

**New-pairs study (Dec 2026).** The frozen incumbent model does not
transfer: on six unseen pairs (USDJPY, EURGBP, USDCHF, NZDUSD, USDCAD,
GBPJPY; ~2,200 setups each, 2022–2026) its gated trades lost
−0.27R to −0.43R per trade with flat confidence calibration
(`experiments/newpair_screen.py`). A pooled retrain including all nine
pairs (26,954 setups; incumbents with real-spread pricing, new pairs
with flat 1.27-pip costs) was tested honestly — train ≤2024, threshold
chosen on 2025, 2026 untouched: the pooled model kept 277 of 5,174 test
setups at 76.2% wins, **+0.312R/trade**, positive on **all nine pairs**
(+0.18R to +0.65R), where the frozen model lost on every new pair. The
validation year was near-breakeven (+0.011R), so the edge is real but
modest and unstable across regimes. State-feature leakage was audited
and ruled out (0 mismatches). This is a research candidate only: the
live model/EA/config remain frozen until a full parity + shadow
promotion cycle. Caveat: new-pair features approximate the research
builder (same sweep machine, flat costs) — production would rebuild
with the exact pipeline.

**Production-exact rebuild + candidate (Dec 2026, local only).**
Rebuilt with the exact research pipeline incl. real per-bar spreads
(`experiments/prod_rebuild_pooled.py`), retrained
(`experiments/prod_train_pool.py`, 162 trees, bar 0.591581 chosen on
2025 validation), exported in the production flat format with a
logit-offset solve — parity vs LightGBM max error **0.000e+00** on the
sample (gate &lt;1e-6). Gate-corrected 2026 test (probability bar + both
v2b stop/spread gates, `experiments/shadow_package.py`): 232 kept
trades, 77.6% wins, **+0.349R EV**, Sharpe/trade 0.39, positive on all
nine pairs, ~4.6 trades/week across nine pairs (1.55/week on the three
incumbents alone — frequency gain comes from the new pairs, not from
loosening). Yen-pair audit: money sizing already uses broker tick
value (correct for JPY); only the $7/lot research commission constant
needs a per-pair note. **Shadow package prepared** (log-only presets
for the six new pairs, `InpMode=0`, `InpAllowReal=false`, model
`ts_model_pooled.txt`) — not deployed. Live VPS, EA and frozen model
untouched throughout.

The sweep's `thr=0` row reproduces the archived v2b arm exactly
(304 trades, EV +0.3188R) — use it as the parity check before trusting
any variant. Cadence mode scores the training table itself, so it answers
"how often does this threshold fire", never "does it have edge".

MT5-side experiments:

```powershell
# 1) compile locally (Windows MetaEditor; exit code 1 is normal, read the log line)
.\scripts\compile.ps1 -Source .\mt5\TS_AquaGuard_v1.mq5
# 2) copy .mq5/.ex5 + AquaGuard.mqh + model\ts_model.txt into your MT5
#    (model goes to Terminal\Common\Files), load a presets\*_shadow.set
# 3) backtest headless:
.\scripts\run_tester.ps1 -Expert TS_AquaGuard_v1 -Symbol GBPUSD -From 2025.01.01 -To 2026.12.01 -Inputs @{InpMode=0}
```

Defaults are safe: `InpMode=FWD_LOG_ONLY` (0) sends no orders, and
`InpAllowReal=false` blocks real-order mode on a live account even if
mode is flipped. The `*_live.set` presets are the only ones that trade.

Python research pipeline (`python/`): `ts_master.py` rebuilds the master
table from MT5 bar dumps (set env `TS_COMMON` to your Common\Files folder);
`ts_ml_filter.py` is the original training protocol — its `loss_streak`
feature predates a fix landed in `ts_master.py`, so prefer `ts_master.py`
+ `ts_export_model.py` (the pair that froze the shipped model);
`ts_replay.py` replays the Pine state machine on a bar dump;
`ts_parity.py` proves the EA reproduces the Python features/probabilities;
`ts_live_rescore.py` re-scores live EA feature rows against the model.

## Live deployment summary

- EA: `TS_AquaGuard_v1` build 5 on M15 charts (EURUSD/GBPUSD/AUDUSD),
  `InpMode=1`, `InpAllowReal=true`, `InpRiskPct=0.5`, threshold override 0.6471.
- AquaGuard: sizes on the executable fill price + 1-pip slip allowance
  (actual risk ≤ budget on every fill, logged as `AG: risk …`), refuses
  closed markets, aggregate risk cap 1.5%, daily DD halt 5%, trailing
  halt 10% from high-water mark, state persisted per symbol.
- Net R in the exec ledger is broker-money based (deal profit/commission/
  swap vs balance delta); gross R stays price-based for archive parity.
- Ops: `ops/ts_verify.sh` (hash/execution-path/risk/evidence verifier),
  `ops/ts_health.sh` (5-min heartbeat), fill capture + post-fill verifier
  produce broker-acknowledgement evidence per fill.

## Caveats

- Threshold 0.6471 was chosen from the scored research table — in-sample.
  Treat any threshold sweep as hypothesis generation, not validation.
- Research costs: $7/lot round-turn commission, 0.2-pip entry slip
  assumption (0.3 extra on stop exits), real M1 spread history.
- `ts_master.csv` probabilities from the shipped model are in-sample;
  the honest edge evidence is the forward ledger in `data/ledger/`
  and the live exec ledger on the VPS.
