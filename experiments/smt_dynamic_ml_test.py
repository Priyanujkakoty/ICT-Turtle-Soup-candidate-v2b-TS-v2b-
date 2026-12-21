"""SMT divergence, upgraded test: proper dynamic TP + ML filter (EURUSD vs GBPUSD).

Needs ts_bars_<SYM>_M15_full.csv dumps in MT5 Common Files (env TS_COMMON).
Finding (2026-12-21): dynamic TP still loses on both pairs all years; ML filter
(train <2025, test 2025-26) AUC 0.585, top-5% selection +0.04R pooled (GBP only,
EUR negative) - faint, not significant. Not deployable evidence.
"""
#!/usr/bin/env python3
"""SMT upgraded test: (1) proper dynamic TP exits, (2) ML filter on SMT events.

Dynamic TP follows ICT_TurtleSoup.mq5: tpTarget = entry +- RR*|entry-sl|;
exit also triggers at last-hour extreme (12-bar hi/lo before signal bar),
exit price = touched level(s) per Pine logic; SL overwrites same-bar TP.
SL = signal-bar extreme +- 5 pips (strategy convention).

ML: LightGBM (frozen-model params) on confirmed-SMT events, pooled pairs.
Features use only bars up to the signal bar. Train <2025, test >=2025.
Labels from simulated trades (dynamic exits, overlap allowed per event).
"""
import os, sys
import numpy as np, pandas as pd
import lightgbm as lgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
PIP = 1e-4
RR = {"EURUSD": 0.9, "GBPUSD": 1.5}
tm = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"))
MED_SPREAD = {s: float(tm[tm.sym == s].spread_entry.median() / 10.0) for s in RR}

def load(sym):
    d = pd.read_csv(os.path.join(COMMON, f"ts_bars_{sym}_M15_full.csv"))
    d["time"] = pd.to_datetime(d.time, format="%Y.%m.%d %H:%M")
    return d.set_index("time").sort_index()

eur, gbp = load("EURUSD"), load("GBPUSD")
def prep(d, pfx, cols):
    tr = pd.concat([d.high - d.low,
                    (d.high - d.close.shift()).abs(),
                    (d.low - d.close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(5).mean()
    cols[f"{pfx}_o"], cols[f"{pfx}_h"], cols[f"{pfx}_l"], cols[f"{pfx}_c"] = d.open, d.high, d.low, d.close
    cols[f"ph_{pfx}"] = d.high.shift(1).rolling(10).max()
    cols[f"pl_{pfx}"] = d.low.shift(1).rolling(10).min()
    cols[f"atr_{pfx}"] = atr
    cols[f"atr100_{pfx}"] = atr.rolling(100).mean()
    cols[f"lhH_{pfx}"] = d.high.shift(1).rolling(12).max()
    cols[f"lhL_{pfx}"] = d.low.shift(1).rolling(12).min()
    cols[f"ema_{pfx}"] = d.close.ewm(span=20, adjust=False).mean()
    return cols
cols = {}
prep(eur, "EUR", cols); prep(gbp, "GBP", cols)
B = pd.DataFrame(cols).dropna()
B["atrpct_EUR"] = B.atr_EUR / B.EUR_c
print(f"aligned bars {len(B)} {B.index.min()} -> {B.index.max()}")

def atr_pctile(s, x):
    return pd.Series(x).rolling(500, min_periods=60).apply(lambda w: (w < w[-1]).mean(), raw=True).to_numpy()

def events_for(sym, xn, yn):
    bear = (B[f"{xn}_h"] > B[f"ph_{xn}"]) & (B[f"{yn}_h"] <= B[f"ph_{yn}"]) & (B[f"{xn}_c"] < B[f"ph_{xn}"])
    bull = (B[f"{xn}_l"] < B[f"pl_{xn}"]) & (B[f"{yn}_l"] >= B[f"pl_{yn}"]) & (B[f"{xn}_c"] > B[f"pl_{xn}"])
    bear = bear & ~bear.shift(1, fill_value=False)
    bull = bull & ~bull.shift(1, fill_value=False)
    return bear, bull

def sim_one(i, xn, short, mode):
    o = B[f"{xn}_o"].to_numpy(); h = B[f"{xn}_h"].to_numpy(); l = B[f"{xn}_l"].to_numpy(); c = B[f"{xn}_c"].to_numpy()
    lhH = B[f"lhH_{xn}"].to_numpy(); lhL = B[f"lhL_{xn}"].to_numpy()
    entry = o[i + 1]
    if short:
        sl = h[i] + 5 * PIP; risk = sl - entry; tp = entry - RR_CUR * risk; lh = lhL[i]
    else:
        sl = l[i] - 5 * PIP; risk = entry - sl; tp = entry + RR_CUR * risk; lh = lhH[i]
    if risk <= 0: return None
    exit_px, reason, j = None, "TIME", min(i + 1 + 96, len(B) - 1)
    for k in range(i + 1, j + 1):
        hit_sl = h[k] >= sl if short else l[k] <= sl
        if mode == "fixed":
            hit_tp = l[k] <= tp if short else h[k] >= tp
            tp_px = tp
        else:  # dynamic
            if short:
                hit_tp = l[k] <= tp or l[k] <= lh
                a, b = min(lh, tp), max(lh, tp)
                tp_px = a if l[k] <= a else b
            else:
                hit_tp = h[k] >= tp or h[k] >= lh
                a, b = max(lh, tp), min(lh, tp)
                tp_px = a if h[k] >= a else b
        if hit_tp:
            exit_px, reason = tp_px, "TP"
        if hit_sl:  # SL overwrites same-bar TP (Pine/EA behaviour)
            exit_px, reason, j = sl, "SL", k
        if exit_px is not None:
            j = k; break
    if exit_px is None:
        exit_px = c[j]
    gross = ((entry - exit_px) if short else (exit_px - entry)) / risk
    cost = MED_SPREAD_CUR + 0.2 + (0.3 if reason == "SL" else 0.0) + 0.7
    return gross - cost / (risk / PIP), j

print("\n=== PART 1: standalone SMT-confirmed with DYNAMIC TP (one position at a time) ===")
for sym, xn, yn in (("EURUSD", "EUR", "GBP"), ("GBPUSD", "GBP", "EUR")):
    globals()["RR_CUR"] = RR[sym]; globals()["MED_SPREAD_CUR"] = MED_SPREAD[sym]
    bear, bull = events_for(sym, xn, yn)
    sig = np.where(bear.to_numpy(), -1, np.where(bull.to_numpy(), 1, 0))
    pos = B.index.to_numpy()
    for mode in ("dynamic",):
        trades = []; i = 10
        while i < len(B) - 1:
            if sig[i] == 0: i += 1; continue
            r = sim_one(i, xn, sig[i] < 0, mode)
            if r is None: i += 1; continue
            net, j = r
            trades.append((pos[i], net)); i = j + 1
        t = pd.DataFrame(trades, columns=["t", "net_r"]); t["year"] = pd.to_datetime(t.t).dt.year
        print(f"  {sym} SMT-{mode}: n={len(t)} win={100*(t.net_r>0).mean():.1f}% "
              f"mean={t.net_r.mean():+.4f}R total={t.net_r.sum():+.2f}R")
        print("      by year: " + "  ".join(f"{y} {g.net_r.mean():+.2f}R(n={len(g)})" for y, g in t.groupby("year")))

print("\n=== PART 2: ML filter on SMT-confirmed events (train <2025, test >=2025) ===")
# rolling atr percentile per pair (on aligned frame)
B["apct_EUR"] = atr_pctile(B.atr_EUR, B.atr_EUR.to_numpy())
B["apct_GBP"] = atr_pctile(B.atr_GBP, B.atr_GBP.to_numpy())
rows = []
for sym, xn, yn in (("EURUSD", "EUR", "GBP"), ("GBPUSD", "GBP", "EUR")):
    globals()["RR_CUR"] = RR[sym]; globals()["MED_SPREAD_CUR"] = MED_SPREAD[sym]
    bear, bull = events_for(sym, xn, yn)
    sig = np.where(bear.to_numpy(), -1, np.where(bull.to_numpy(), 1, 0))
    o = B[f"{xn}_o"].to_numpy(); h = B[f"{xn}_h"].to_numpy(); l = B[f"{xn}_l"].to_numpy(); c = B[f"{xn}_c"].to_numpy()
    atr = B[f"atr_{xn}"].to_numpy(); atrY = B[f"atr_{yn}"].to_numpy()
    ph = B[f"ph_{xn}"].to_numpy(); pl = B[f"pl_{xn}"].to_numpy()
    phY = B[f"ph_{yn}"].to_numpy(); plY = B[f"pl_{yn}"].to_numpy()
    hY = B[f"{yn}_h"].to_numpy(); lY = B[f"{yn}_l"].to_numpy()
    ema = B[f"ema_{xn}"].to_numpy(); apct = B[f"apct_{xn}"].to_numpy()
    idx = B.index
    for i in np.nonzero(sig)[0]:
        r = sim_one(int(i), xn, sig[i] < 0, "dynamic")
        if r is None: continue
        net = r[0]; short = sig[i] < 0; dsign = -1.0 if short else 1.0
        entry = o[i + 1]
        sl = h[i] + 5 * PIP if short else l[i] - 5 * PIP
        risk = abs(sl - entry)
        rng = max(h[i] - l[i], 1e-12)
        if short:
            depth = (h[i] - ph[i]) / atr[i]; shortfall = (phY[i] - hY[i]) / atrY[i]
            wick = (h[i] - max(o[i], c[i])) / rng; room = (entry - pl[i]) / risk
        else:
            depth = (pl[i] - l[i]) / atr[i]; shortfall = (lY[i] - plY[i]) / atrY[i]
            wick = (min(o[i], c[i]) - l[i]) / rng; room = (ph[i] - entry) / risk
        rows.append({
            "sym": sym, "t": idx[i], "year": idx[i].year, "dir": int(sig[i]),
            "is_gbp": 1.0 if sym == "GBPUSD" else 0.0,
            "depth_atr": depth, "shortfall_atr": shortfall, "wick_ratio": wick,
            "close_pos": (c[i] - l[i]) / rng, "range_atr": rng / atr[i],
            "atr_pct": atr[i] / c[i], "atr_ratio": atr[i] / B[f"atr100_{xn}"].to_numpy()[i],
            "atr_pctile": apct[i],
            "risk_atr": risk / atr[i], "risk_pct": risk / entry,
            "hour": idx[i].hour, "dow": idx[i].weekday(),
            "mom20": dsign * (c[i] - c[i - 20]) / atr[i],
            "mom100": dsign * (c[i] - c[i - 100]) / atr[i],
            "ema_dist": dsign * (c[i] - ema[i]) / atr[i],
            "room_r": room, "cost_r": MED_SPREAD[sym] / (risk / PIP),
            "other_mom20": dsign * (B[f"{yn}_c"].to_numpy()[i] - B[f"{yn}_c"].to_numpy()[i - 20]) / atrY[i],
            "net_r": net, "win": 1 if net > 0 else 0,
        })
E = pd.DataFrame(rows)
print(f"events labelled: {len(E)}  (win {100*E.win.mean():.1f}%, mean net {E.net_r.mean():+.4f}R)")
FEATS = [c for c in E.columns if c not in ("sym", "t", "year", "net_r", "win")]
tr0 = E[E.year < 2025]
params = dict(objective="binary", learning_rate=0.03, num_leaves=15, min_data_in_leaf=80,
              feature_fraction=0.7, bagging_fraction=0.7, bagging_freq=1, lambda_l2=5.0,
              verbose=-1, seed=7)
mdl = lgb.LGBMClassifier(n_estimators=400, **params).fit(tr0[FEATS].to_numpy(), tr0.win.to_numpy())
E["p"] = mdl.predict_proba(E[FEATS].to_numpy())[:, 1]
tr, te = E[E.year < 2025], E[E.year >= 2025]
from sklearn.metrics import roc_auc_score
print(f"test AUC: {roc_auc_score(te.win, mdl.predict_proba(te[FEATS].to_numpy())[:,1]):.3f}  (train n={len(tr)}, test n={len(te)})")
thr = float(tr.assign(p=mdl.predict_proba(tr[FEATS].to_numpy())[:,1]).p.quantile(0.95))
print(f"policy threshold = train top-5% p = {thr:.3f}")
sel = te[te.p >= thr]
print(f"TEST all SMT events:  n={len(te)} win={100*te.win.mean():.1f}% mean={te.net_r.mean():+.4f}R total={te.net_r.sum():+.2f}R")
print(f"TEST ML-selected:     n={len(sel)} win={100*(sel.net_r>0).mean():.1f}% mean={sel.net_r.mean():+.4f}R total={sel.net_r.sum():+.2f}R")
for s, g in sel.groupby("sym"):
    print(f"  {s}: n={len(g)} win={100*(g.net_r>0).mean():.1f}% mean={g.net_r.mean():+.4f}R")
print(f"TEST rejected by ML:  n={len(te)-len(sel)} mean={te[te.p<thr].net_r.mean():+.4f}R")
imp = sorted(zip(FEATS, mdl.feature_importances_), key=lambda x: -x[1])
print("top features:", ", ".join(f"{k}={v}" for k, v in imp[:8]))
print("\ntest deciles by ML probability:")
te2 = te.assign(q=pd.qcut(te.p, 5, duplicates="drop"))
for k, g in te2.groupby("q", observed=True):
    print(f"  {str(k):24s} n={len(g):5d} mean_p={g.p.mean():.3f} win={100*g.win.mean():5.1f}% mean_net={g.net_r.mean():+.4f}R")
