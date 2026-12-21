"""GBPUSD-signal -> EURUSD-only SMT: both fade and catch-up readings lose
standalone (dynamic TP, every year 2021-2026). Needs bar dumps (TS_COMMON).
"""
#!/usr/bin/env python3
"""GBPUSD-signal -> EURUSD-only SMT test.

Event (GBP leads): GBP sweeps prior-10 high/low while EURUSD does NOT sweep
its own. Two trade readings on EURUSD only:
  B1 fade      : GBP swept highs -> SHORT EURUSD (smart-money raid, EUR lags)
  B2 catch-up  : GBP swept highs -> LONG EURUSD (EUR follows GBP's move)
Mirror at lows. Variants: raw event bar, confirmed (GBP closes back inside).
Exits: dynamic TP (Pine last-hour logic), SL = EUR signal-bar extreme + 5 pips,
RR 0.9, max hold 96 bars, costs incl. One EUR position at a time.
Also A2 for completeness: EUR sweeps/GBP doesn't -> LONG EUR (continuation).
"""
import os
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
PIP = 1e-4
tm = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"))
MED_SPREAD_EUR = float(tm[tm.sym == "EURUSD"].spread_entry.median() / 10.0)

def load(sym):
    d = pd.read_csv(os.path.join(COMMON, f"ts_bars_{sym}_M15_full.csv"))
    d["time"] = pd.to_datetime(d.time, format="%Y.%m.%d %H:%M")
    return d.set_index("time").sort_index()

def prep(d, pfx, cols):
    cols[f"{pfx}_o"], cols[f"{pfx}_h"], cols[f"{pfx}_l"], cols[f"{pfx}_c"] = d.open, d.high, d.low, d.close
    cols[f"ph_{pfx}"] = d.high.shift(1).rolling(10).max()
    cols[f"pl_{pfx}"] = d.low.shift(1).rolling(10).min()
    cols[f"lhH_{pfx}"] = d.high.shift(1).rolling(12).max()
    cols[f"lhL_{pfx}"] = d.low.shift(1).rolling(12).min()
    return cols

cols = {}
prep(load("EURUSD"), "EUR", cols); prep(load("GBPUSD"), "GBP", cols)
B = pd.DataFrame(cols).dropna()
print(f"aligned bars {len(B)} {B.index.min()} -> {B.index.max()}")

o = B.EUR_o.to_numpy(); h = B.EUR_h.to_numpy(); l = B.EUR_l.to_numpy(); c = B.EUR_c.to_numpy()
lhH = B.lhH_EUR.to_numpy(); lhL = B.lhL_EUR.to_numpy()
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
            a, b = min(lh, tp), max(lh, tp); tp_px = a if l[k] <= a else b
        else:
            hit_tp = h[k] >= tp or h[k] >= lh
            a, b = max(lh, tp), min(lh, tp); tp_px = a if h[k] >= a else b
        if hit_tp: exit_px, reason = tp_px, "TP"
        if hit_sl: exit_px, reason, j = sl, "SL", k
        if exit_px is not None: j = k; break
    if exit_px is None: exit_px = c[j]
    gross = ((entry - exit_px) if short else (exit_px - entry)) / risk
    cost = MED_SPREAD_EUR + 0.2 + (0.3 if reason == "SL" else 0.0) + 0.7
    return gross - cost / (risk / PIP), j

def run(name, sig_short, sig_long):
    sig_short = sig_short & ~sig_short.shift(1, fill_value=False)
    sig_long = sig_long & ~sig_long.shift(1, fill_value=False)
    s = np.where(sig_short.to_numpy(), -1, np.where(sig_long.to_numpy(), 1, 0))
    trades = []; i = 10
    while i < len(B) - 1:
        if s[i] == 0: i += 1; continue
        r = sim(i, s[i] < 0)
        if r is None: i += 1; continue
        trades.append((idx[i], r[0])); i = r[1] + 1
    t = pd.DataFrame(trades, columns=["t", "net_r"])
    if len(t) == 0: print(f"  {name}: no trades"); return t
    t["year"] = pd.to_datetime(t.t).dt.year
    print(f"  {name:42s} n={len(t):4d} win={100*(t.net_r>0).mean():5.1f}% mean={t.net_r.mean():+.4f}R total={t.net_r.sum():+8.2f}R")
    print("      by year: " + "  ".join(f"{y} {g.net_r.mean():+.2f}R" for y, g in t.groupby("year")))
    return t

# GBP-lead events (GBP sweeps, EUR does not)
gb_bear_raw = (B.GBP_h > B.ph_GBP) & (B.EUR_h <= B.ph_EUR)
gb_bull_raw = (B.GBP_l < B.pl_GBP) & (B.EUR_l >= B.pl_EUR)
gb_bear_c = gb_bear_raw & (B.GBP_c < B.ph_GBP)
gb_bull_c = gb_bull_raw & (B.GBP_c > B.pl_GBP)
# EUR-lead events (EUR sweeps, GBP does not) - continuation reading A2
eu_bear_raw = (B.EUR_h > B.ph_EUR) & (B.GBP_h <= B.ph_GBP)
eu_bull_raw = (B.EUR_l < B.pl_EUR) & (B.GBP_l >= B.pl_GBP)
eu_bear_c = eu_bear_raw & (B.EUR_c < B.ph_EUR)
eu_bull_c = eu_bull_raw & (B.EUR_c > B.pl_EUR)

print("\n=== GBP signal -> EURUSD only ===")
run("B1 fade confirmed (GBP sweeps hi -> SHORT EUR)", gb_bear_c, gb_bull_c)
run("B2 catch-up confirmed (GBP sweeps hi -> LONG EUR)", gb_bull_c, gb_bear_c)
run("B1 fade raw", gb_bear_raw, gb_bull_raw)
run("B2 catch-up raw", gb_bull_raw, gb_bear_raw)

print("\n=== EUR-lead continuation (for completeness) ===")
run("A2 continuation confirmed (EUR sweeps hi -> LONG EUR)", eu_bull_c, eu_bear_c)
run("A2 continuation raw", eu_bull_raw, eu_bear_raw)
