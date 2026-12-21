"""ML filter on GBP-lead SMT -> EUR fade events. Train <2025, test 2025-26:
AUC 0.573 but top-5% selection still negative after costs (-0.07R). No edge.
Needs bar dumps (TS_COMMON).
"""
#!/usr/bin/env python3
"""ML filter on B1 events: GBP-lead SMT divergence -> fade EURUSD only.
Train <2025, test >=2025. Labels: dynamic-TP simulated trades (overlap allowed)."""
import os
import numpy as np, pandas as pd
import lightgbm as lgb
from sklearn.metrics import roc_auc_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
PIP = 1e-4
tm = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"))
MED = float(tm[tm.sym == "EURUSD"].spread_entry.median() / 10.0)

def load(sym):
    d = pd.read_csv(os.path.join(COMMON, f"ts_bars_{sym}_M15_full.csv"))
    d["time"] = pd.to_datetime(d.time, format="%Y.%m.%d %H:%M")
    return d.set_index("time").sort_index()

def prep(d, pfx, cols):
    tr = pd.concat([d.high - d.low, (d.high - d.close.shift()).abs(),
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
prep(load("EURUSD"), "EUR", cols); prep(load("GBPUSD"), "GBP", cols)
B = pd.DataFrame(cols).dropna()
B["apct_EUR"] = B.atr_EUR.rolling(500, min_periods=60).apply(lambda w: (w < w[-1]).mean(), raw=True)
B = B.dropna()
print(f"bars {len(B)} {B.index.min()} -> {B.index.max()}")

o = B.EUR_o.to_numpy(); h = B.EUR_h.to_numpy(); l = B.EUR_l.to_numpy(); c = B.EUR_c.to_numpy()
lhH = B.lhH_EUR.to_numpy(); lhL = B.lhL_EUR.to_numpy()
atr = B.atr_EUR.to_numpy(); atrG = B.atr_GBP.to_numpy()
phE = B.ph_EUR.to_numpy(); plE = B.pl_EUR.to_numpy()
phG = B.ph_GBP.to_numpy(); plG = B.pl_GBP.to_numpy()
hG = B.GBP_h.to_numpy(); lG = B.GBP_l.to_numpy(); cG = B.GBP_c.to_numpy()
ema = B.ema_EUR.to_numpy(); apct = B.apct_EUR.to_numpy()
atr100 = B.atr100_EUR.to_numpy()
idx = B.index

def sim(i, short):
    entry = o[i + 1]
    if short:
        sl = h[i] + 5 * PIP; risk = sl - entry; tp = entry - 0.9 * risk; lh = lhL[i]
    else:
        sl = l[i] - 5 * PIP; risk = entry - sl; tp = entry + 0.9 * risk; lh = lhH[i]
    if risk <= 0: return None
    exit_px, reason, j = None, "TIME", min(i + 97, len(B) - 1)
    for k in range(i + 1, j + 1):
        hit_sl = h[k] >= sl if short else l[k] <= sl
        if short:
            hit_tp = l[k] <= tp or l[k] <= lh
            a, b = min(lh, tp), max(lh, tp); tpx = a if l[k] <= a else b
        else:
            hit_tp = h[k] >= tp or h[k] >= lh
            a, b = max(lh, tp), min(lh, tp); tpx = a if h[k] >= a else b
        if hit_tp: exit_px, reason = tpx, "TP"
        if hit_sl: exit_px, reason, j = sl, "SL", k
        if exit_px is not None: j = k; break
    if exit_px is None: exit_px = c[j]
    gross = ((entry - exit_px) if short else (exit_px - entry)) / risk
    cost = MED + 0.2 + (0.3 if reason == "SL" else 0.0) + 0.7
    return gross - cost / (risk / PIP)

bear = (B.GBP_h > B.ph_GBP) & (B.EUR_h <= B.ph_EUR) & (B.GBP_c < B.ph_GBP)
bull = (B.GBP_l < B.pl_GBP) & (B.EUR_l >= B.pl_EUR) & (B.GBP_c > B.pl_GBP)
bear = bear & ~bear.shift(1, fill_value=False)
bull = bull & ~bull.shift(1, fill_value=False)
sig = np.where(bear.to_numpy(), -1, np.where(bull.to_numpy(), 1, 0))

rows = []
for i in np.nonzero(sig)[0]:
    i = int(i)
    short = sig[i] < 0; dsign = -1.0 if short else 1.0
    net = sim(i, short)
    if net is None: continue
    entry = o[i + 1]
    sl = h[i] + 5 * PIP if short else l[i] - 5 * PIP
    risk = abs(sl - entry); rng = max(h[i] - l[i], 1e-12)
    if short:  # GBP swept highs
        g_depth = (hG[i] - phG[i]) / atrG[i]; eur_short = (phE[i] - h[i]) / atr[i]
        wick = (hG[i] - max(B.GBP_o.to_numpy()[i], cG[i])) / max(hG[i] - lG[i], 1e-12)
        room = (entry - plE[i]) / risk
    else:
        g_depth = (plG[i] - lG[i]) / atrG[i]; eur_short = (l[i] - plE[i]) / atr[i]
        wick = (min(B.GBP_o.to_numpy()[i], cG[i]) - lG[i]) / max(hG[i] - lG[i], 1e-12)
        room = (phE[i] - entry) / risk
    rows.append({
        "t": idx[i], "year": idx[i].year, "dir": int(sig[i]),
        "gbp_depth_atr": g_depth, "eur_shortfall_atr": eur_short, "gbp_wick": wick,
        "close_pos": (c[i] - l[i]) / rng, "range_atr": rng / atr[i],
        "atr_pct": atr[i] / c[i], "atr_ratio": atr[i] / atr100[i], "atr_pctile": apct[i],
        "risk_atr": risk / atr[i], "risk_pct": risk / entry,
        "hour": idx[i].hour, "dow": idx[i].weekday(),
        "mom20": dsign * (c[i] - c[i - 20]) / atr[i],
        "mom100": dsign * (c[i] - c[i - 100]) / atr[i],
        "ema_dist": dsign * (c[i] - ema[i]) / atr[i],
        "gbp_mom20": dsign * (cG[i] - cG[i - 20]) / atrG[i],
        "room_r": room, "cost_r": MED / (risk / PIP),
        "net_r": net, "win": 1 if net > 0 else 0,
    })
E = pd.DataFrame(rows)
print(f"B1 events labelled {len(E)} win={100*E.win.mean():.1f}% mean={E.net_r.mean():+.4f}R")
FEATS = [x for x in E.columns if x not in ("t", "year", "net_r", "win")]
tr0 = E[E.year < 2025]
mdl = lgb.LGBMClassifier(n_estimators=400, objective="binary", learning_rate=0.03,
                         num_leaves=15, min_data_in_leaf=80, feature_fraction=0.7,
                         bagging_fraction=0.7, bagging_freq=1, lambda_l2=5.0,
                         verbose=-1, seed=7).fit(tr0[FEATS].to_numpy(), tr0.win.to_numpy())
E["p"] = mdl.predict_proba(E[FEATS].to_numpy())[:, 1]
tr, te = E[E.year < 2025], E[E.year >= 2025]
print(f"test AUC {roc_auc_score(te.win, te.p):.3f}")
thr = float(tr.p.quantile(0.95))
sel = te[te.p >= thr]
print(f"threshold (train top5%) = {thr:.3f}")
print(f"TEST all B1 events: n={len(te)} win={100*te.win.mean():.1f}% mean={te.net_r.mean():+.4f}R total={te.net_r.sum():+.2f}R")
print(f"TEST ML-selected:   n={len(sel)} win={100*(sel.net_r>0).mean():.1f}% mean={sel.net_r.mean():+.4f}R total={sel.net_r.sum():+.2f}R")
print("test quintiles by p:")
te2 = te.assign(q=pd.qcut(te.p, 5, duplicates="drop"))
for k, g in te2.groupby("q", observed=True):
    print(f"  {str(k):24s} n={len(g):5d} win={100*g.win.mean():5.1f}% mean={g.net_r.mean():+.4f}R")
imp = sorted(zip(FEATS, mdl.feature_importances_), key=lambda x: -x[1])
print("top features:", ", ".join(f"{k}={v}" for k, v in imp[:6]))
