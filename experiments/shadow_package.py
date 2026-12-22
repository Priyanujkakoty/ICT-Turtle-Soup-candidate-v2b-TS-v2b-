#!/usr/bin/env python3
"""Corrected pooled test: apply the v2b stop/spread GATES (same rule as live).

Earlier pooled test gated on probability only. Live also requires:
  stop >= 2.0 pips AND stop >= 2.0 x spread.
New-pair spread_pips column = median entry spread per pair (bar spread
was not retained per-row in prod build; use symbol median, documented).
Incumbents: real per-row spread from ts_master.
"""
import sys, os
sys.path.insert(0, r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon")
import numpy as np, pandas as pd, lightgbm as lgb

FEATS = ["dir","sweep","atr_pct","risk_atr","risk_pct","dist_hi","dist_lo","hour","dow",
         "bars_since_sweep","atr_ratio","atr_pctile","close_pos","bar_range_atr",
         "ret20","ret100","ema_dist","cost_r","loss_streak","roll20"]
PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=15, min_data_in_leaf=80,
              feature_fraction=0.7, bagging_fraction=0.7, bagging_freq=1, lambda_l2=5.0,
              verbose=-1, seed=7)
d = pd.read_csv(r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_prod.csv", parse_dates=["entry_t"], low_memory=False)
# incumbents lack risk_pips in ts_master: recover risk_px = cost_est_px/cost_r (same identity as audit)
COST_EST_INC = d.spread_entry*1e-5 + 0.2*1e-4 + 7.0/100000.0
d["risk_pips"] = np.where(d.risk_pips.notna() & (d.risk_pips > 0), d.risk_pips,
                         (COST_EST_INC/d.cost_r)/1e-4)
# median spread per new pair (fallback for rows where spread_pips was 1.5 placeholder)
med = d.groupby("sym").spread_pips.median()
d["spread_pips"] = d.apply(lambda r: r.spread_pips if r.spread_pips > 0 else med[r.sym], axis=1)
d["gates"] = (d.risk_pips >= 2.0) & (d.risk_pips >= 2.0 * d.spread_pips)
print("gate pass rate:", float(d.gates.mean()))

tr = d[d.year <= 2024]; va = d[d.year == 2025].copy(); te = d[d.year == 2026].copy()
m = lgb.train(PARAMS, lgb.Dataset(tr[FEATS], (tr.net>0).astype(int)),
              num_boost_round=400,
              valid_sets=[lgb.Dataset(va[FEATS], (va.net>0).astype(int))],
              callbacks=[lgb.early_stopping(50, verbose=False)])
va["p"] = m.predict(va[FEATS], num_iteration=m.best_iteration)
te["p"] = m.predict(te[FEATS], num_iteration=m.best_iteration)

def stats(sub):
    if len(sub)==0: return "n=0"
    x=sub.net.values
    return f"n={len(x):4d} win={100*(x>0).mean():.1f}% EV={x.mean():+.3f}R Sharpe/tr={x.mean()/x.std(ddof=1):.2f}"

best=None
for q in np.linspace(0.5,0.92,22):
    thr=va.p.quantile(q); sub=va[(va.p>=thr)&va.gates]
    if len(sub)>=80 and (best is None or sub.net.mean()>best[1]): best=(float(thr),float(sub.net.mean()),len(sub))
THR=best[0]
print(f"gate-corrected bar: {THR:.6f} (val gated n={best[2]} EV={best[1]:+.3f}R)")
print("\nTEST 2026:")
print("  p-only (old way) :", stats(te[te.p>=THR]))
print("  p+gates (live)   :", stats(te[(te.p>=THR)&te.gates]))
print("\nper-pair gated:")
for s, sub in te.groupby("sym"):
    print(f"  {s:8s} {stats(sub[(sub.p>=THR)&sub.gates])}")
span=(te.entry_t.max()-te.entry_t.min()).days/365.25
k=te[(te.p>=THR)&te.gates]
print(f"\nfrequency: {len(k)/span/52:.2f}/week across 9 pairs; incumbents-only subset:")
k3=k[k.sym.isin(("EURUSD","GBPUSD","AUDUSD"))]
print(f"  {len(k3)/span/52:.2f}/week on the 3 live pairs (pooled model)")

# shadow package: presets for 6 new pairs (log-only, InpMode=0)
OUT = r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_candidate\shadow_presets"
os.makedirs(OUT, exist_ok=True)
RR = {"USDJPY":0.9,"EURGBP":0.9,"USDCHF":0.9,"NZDUSD":0.9,"USDCAD":0.9,"GBPJPY":1.5}
for sym, rr in RR.items():
    txt = f"""InpMssOffset=10
InpHigherTfMinutes=60
InpSlPips=5.0
InpSlFromCandle=true
InpMinStopPips=2.0
InpMinStopSpreadMult=2.0
InpRR={rr}
InpUseSession=false
InpSessionTz=1
InpSessionStart=00:00
InpSessionEnd=23:59
InpMode=0
InpModelFile=ts_model_pooled.txt
InpThresholdOverride=0.0
InpSignalFile=ts_v2_signals_{sym}.csv
InpExecFile=ts_v2_exec_{sym}.csv
InpOutcomeFile=ts_v2_outcomes_{sym}.csv
InpStateFile=ts_v2_state.csv
InpRiskPct=0.5
InpMagic=20261207
InpAllowReal=false
InpObserveFrom=2026.12.08
InpVerbose=false
InpAGStateFile=aquaguard_v1_state_{sym}.csv
InpAGDailyDDPct=5.0
InpAGMaxDDPct=10.0
InpAGMaxAggRiskPct=1.5
InpAGPhase=1
InpAGMaxSpreadPips=3.0
InpAGMaxSlipPips=1.0
InpAGNoStopRiskPct=1.0
"""
    open(os.path.join(OUT, f"TS_AquaGuard_v1_{sym}_shadow_pooled.set"), "w", newline="\n").write(txt)
print(f"\nshadow presets written to {OUT} (InpMode=0 log-only, AllowReal=false)")
