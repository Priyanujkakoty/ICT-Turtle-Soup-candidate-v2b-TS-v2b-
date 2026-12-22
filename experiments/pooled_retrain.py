#!/usr/bin/env python3
"""Pooled retrain incl. NEW pairs. Train <=2024 · validate 2025 · test 2026.

Data:
  incumbents: ts_master.csv (real spreads, exact research pricing) 2021-2026
  new pairs : M15 bars via ts_replay signal gen + flat 1.27pip cost, 2022-2026
              (2022 partial: broker depth starts mid-year; features approx.
               the research builder — flagged caveat, same machine as screen)

Models compared on the 2026 test split (untouched):
  A) frozen incumbent model (baseline reference)
  B) pooled retrain (9 pairs)
Thresholds chosen on 2025 validation ONLY. Local only; VPS untouched.
"""
import sys, os
sys.path.insert(0, r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon")
import numpy as np, pandas as pd, lightgbm as lgb
from ts_parity import load_model, score

NB = r"C:\Users\Administrator\AppData\Local\Temp\opencode\newpairs_bars"
FEATS = ["dir","sweep","atr_pct","risk_atr","risk_pct","dist_hi","dist_lo","hour","dow",
         "bars_since_sweep","atr_ratio","atr_pctile","close_pos","bar_range_atr",
         "ret20","ret100","ema_dist","cost_r","loss_streak","roll20"]
RR = {"USDJPY":0.9,"EURGBP":0.9,"USDCHF":0.9,"NZDUSD":0.9,"USDCAD":0.9,"GBPJPY":1.5}
def pip_of(s): return 0.01 if s in ("USDJPY","GBPJPY") else 0.0001

trees, _, shift, _ = load_model(r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon\STRATEGY_ARCHIVE\TS_V2B\02_model\ts_model.txt")

def gen_new(sym):
    df = pd.read_csv(os.path.join(NB, f"{sym}.csv"), parse_dates=["t"])
    o,h,l,c = (df[k].values.astype(float) for k in ("open","high","low","close"))
    t = df.t.values; n = len(df); pip = pip_of(sym); rr = RR[sym]
    pc = np.roll(c,1); pc[0]=c[0]
    tr = np.maximum(h-l, np.maximum(np.abs(h-pc), np.abs(l-pc)))
    atr = pd.Series(tr).rolling(5).mean().values
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().values
    rows = []; last_sweep = -10**9
    for i in range(101, n-2):
        a = atr[i-1]
        if not np.isfinite(a) or a <= 0: continue
        htf_idx = i//4
        if htf_idx < 2: continue
        seg = c[(htf_idx-1)*4:htf_idx*4]
        htf_dir = 1 if seg[-1] > seg[0] else -1
        hi10 = h[i-10:i].max(); lo10 = l[i-10:i].min()
        d = 0
        if h[i] > hi10 and c[i] < hi10 and htf_dir < 0: d = -1
        elif l[i] < lo10 and c[i] > lo10 and htf_dir > 0: d = 1
        if d == 0: continue
        j = i+1
        if d > 0 and l[j] > lo10: continue
        if d < 0 and h[j] < hi10: continue
        entry = o[j]
        sl = (l[i] - 5*pip) if d > 0 else (h[i] + 5*pip)
        risk = abs(entry - sl)
        if risk <= 0: continue
        tp = entry + d*rr*risk
        out_R, reason = None, "TIME"
        last_px = c[min(n, j+200)-1]
        for k in range(j, min(n, j+200)):
            if d > 0:
                if l[k] <= sl: out_R, reason = -1.0, "SL"; break
                if h[k] >= tp: out_R, reason = rr, "TP"; break
            else:
                if h[k] >= sl: out_R, reason = -1.0, "SL"; break
                if l[k] <= tp: out_R, reason = rr, "TP"; break
        if out_R is None: out_R = d*(last_px-entry)/risk
        win = atr[max(0,i-500):i]; win = win[np.isfinite(win)]
        rng_i = h[i]-l[i]
        lh_hi = h[max(0,i-4):i].max(); lh_lo = l[max(0,i-4):i].min()
        ts = pd.Timestamp(t[i])
        rows.append(dict(sym=sym, entry_t=ts, year=ts.year,
            dir=1 if d>0 else 0, sweep=1 if d<0 else 0,
            atr_pct=a/entry, risk_atr=risk/a, risk_pct=risk/entry,
            dist_hi=(lh_hi-entry)/risk if d>0 else (entry-lh_lo)/risk,
            dist_lo=(entry-lh_lo)/risk if d>0 else (lh_hi-entry)/risk,
            hour=ts.hour, dow=ts.weekday(),
            bars_since_sweep=max(1, i-last_sweep) if last_sweep > -10**8 else 1,
            atr_ratio=a/(np.nanmean(atr[max(0,i-99):i+1]) or a),
            atr_pctile=float((win < a).mean()) if len(win) > 30 else 0.5,
            close_pos=(c[i]-l[i])/rng_i if rng_i > 0 else 0.5,
            bar_range_atr=rng_i/a,
            ret20=(entry-c[i-20])/a if i>=20 else np.nan,
            ret100=(entry-c[i-100])/a if i>=100 else np.nan,
            ema_dist=(entry-ema20[i])/a,
            cost_r=(1.5*(pip/10) + 0.2*pip + 0.7*pip)/risk,
            loss_streak=0.0, roll20=0.0,
            risk_pips=risk/pip,
            spread_pips=risk/pip*0.0 + 1.5,
            net=out_R - 1.27*pip/risk, gross=out_R))
        last_sweep = i
    d = pd.DataFrame(rows)
    if len(d):
        d = d.sort_values("entry_t").reset_index(drop=True)
        prev = []
        for i in range(len(d)):
            st = 0
            for x in reversed(prev):
                if x < 0: st += 1
                else: break
            d.at[i,"loss_streak"] = float(st)
            d.at[i,"roll20"] = float(np.mean([1.0 if x>0 else 0.0 for x in prev[-20:]])) if prev else 0.0
            prev.append(d.at[i,"net"])
    return d

def stats(sub):
    if len(sub)==0: return "n=0"
    return f"n={len(sub):4d} win={100*(sub.net>0).mean():4.1f}% EV={sub.net.mean():+.3f}R tot={sub.net.sum():+8.1f}R"

print("building new-pair datasets...")
new_parts = []
for sym in RR:
    d = gen_new(sym)
    print(f"  {sym}: {len(d)} setups")
    new_parts.append(d)
newd = pd.concat(new_parts, ignore_index=True)

inc = pd.read_csv(r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon\ts_master.csv", parse_dates=["entry_t"])
inc = inc.rename(columns={"entry_t":"entry_t"})
inc["net"] = inc["net"]
inc["risk_pips"] = np.nan  # not needed for gate here (spread gate skipped in pooled screen; p-threshold only)
inc["spread_pips"] = inc.spread_entry/10.0
inc["year"] = inc.entry_t.dt.year
inc["p_frozen"] = [score(trees, shift, list(map(float,r)))[0] for r in inc[FEATS].to_numpy(float)]
newd["p_frozen"] = [score(trees, shift, list(map(float,r)))[0] for r in newd[FEATS].to_numpy(float)]

alld = pd.concat([inc, newd], ignore_index=True)
alld = alld.dropna(subset=FEATS+["net"]).reset_index(drop=True)
print(f"\npooled rows: {len(alld)} (incumbents {len(inc)}, new {len(newd)})")

tr = alld[alld.year <= 2024]; va = alld[alld.year == 2025].copy(); te = alld[alld.year == 2026].copy()
print(f"train={len(tr)} val={len(va)} test={len(te)}")

params = dict(objective="binary", learning_rate=0.03, num_leaves=15,
              min_data_in_leaf=80, feature_fraction=0.7, bagging_fraction=0.7,
              bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)
m = lgb.train(params, lgb.Dataset(tr[FEATS], (tr.net>0).astype(int)),
              num_boost_round=400,
              valid_sets=[lgb.Dataset(va[FEATS], (va.net>0).astype(int))],
              callbacks=[lgb.early_stopping(50, verbose=False)])
va["p_new"] = m.predict(va[FEATS], num_iteration=m.best_iteration)
te["p_new"] = m.predict(te[FEATS], num_iteration=m.best_iteration)
print(f"best iter: {m.best_iteration}")

def pick_thr(vdf, col):
    best = None
    for q in np.linspace(0.5, 0.9, 17):
        thr = vdf[col].quantile(q); sub = vdf[vdf[col] >= thr]
        if len(sub) >= 100 and (best is None or sub.net.mean() > best[1]):
            best = (thr, sub.net.mean())
    return best[0] if best else 0.65

print("\n--- VALIDATION (2025): threshold choice ---")
for col in ("p_frozen", "p_new"):
    thr = pick_thr(va, col)
    print(f"  {col:9s} thr={thr:.3f}  val-filtered {stats(va[va[col]>=thr])}")

print("\n--- TEST (2026, untouched) ---")
print(f"  raw all                    {stats(te)}")
for col in ("p_frozen", "p_new"):
    thr = pick_thr(va, col)
    print(f"  {col:9s} thr={thr:.3f}      {stats(te[te[col]>=thr])}")
print("\n  per-pair TEST with pooled model (val-chosen thr):")
thr_new = pick_thr(va, "p_new")
for s, sub in te.groupby("sym"):
    print(f"    {s:8s} raw {stats(sub):38s} filtered {stats(sub[sub.p_new>=thr_new])}")
print("\n  per-pair TEST with frozen model (its val thr):")
thr_fr = pick_thr(va, "p_frozen")
for s, sub in te.groupby("sym"):
    print(f"    {s:8s} raw {stats(sub):38s} filtered {stats(sub[sub.p_frozen>=thr_fr])}")
imp = sorted(zip(FEATS, m.feature_importance("split")), key=lambda x:-x[1])[:8]
print("\npooled model top features:", ", ".join(f"{k}({v})" for k,v in imp))

alld.to_csv(r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_dataset.csv", index=False)
print("\nwrote pooled_dataset.csv (audit trail)")
