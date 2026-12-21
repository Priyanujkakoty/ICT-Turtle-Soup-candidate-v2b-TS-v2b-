"""SMT (Smart Money Technique) divergence test - EURUSD vs GBPUSD, M15, 2021-2026.

Needs ts_bars_<SYM>_M15_full.csv bar dumps (time,open,high,low,close) in the
MT5 Common Files folder (env TS_COMMON overrides). Dumps are not in this repo.
"""
#!/usr/bin/env python3
"""SMT divergence test on EURUSD/GBPUSD M15 (2021-2026 bar dumps).

Signal (pre-registered, no tuning):
  prior10 high/low = extremes of the 10 bars strictly before the signal bar.
  Bearish SMT for pair X vs Y: X.high > prior10_X.high AND Y.high <= prior10_Y.high
  Bullish SMT:                 X.low  < prior10_X.low  AND Y.low  >= prior10_Y.low
Variants:
  raw        - the SMT bar itself is the signal.
  confirmed  - SMT bar PLUS close back inside (X closes below prior10 high /
               above prior10 low), like a Turtle Soup sweep-close.
Trade: enter next bar open, SL = signal-bar extreme + 5 pips buffer (strategy
convention), TP at pair RR (EUR 0.9 / GBP 1.5), max hold 96 bars (1 day).
Same-bar TP+SL touch counts as SL (pessimistic). One position at a time/pair.
Costs: median entry spread per pair from ts_master + 0.2 pip slip (+0.3 on
stops) + $7/lot RT commission (0.7 pip). Bars dumps carry no spread column.

Also: integration slice - ts_master EUR/GBP signals flagged with same-bar SMT
divergence for their direction; net R sliced by flag (all + model-pass subset).
"""
import sys, os
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
sys.path.insert(0, os.path.join(ROOT, "python"))
PIP = 1e-4
RR = {"EURUSD": 0.9, "GBPUSD": 1.5}

def load_bars(sym):
    d = pd.read_csv(os.path.join(COMMON, f"ts_bars_{sym}_M15_full.csv"))
    d["time"] = pd.to_datetime(d.time, format="%Y.%m.%d %H:%M")
    return d.set_index("time").sort_index()

eur, gbp = load_bars("EURUSD"), load_bars("GBPUSD")
cols = {}
for name, d in (("EUR", eur), ("GBP", gbp)):
    cols[f"{name}_o"] = d.open; cols[f"{name}_h"] = d.high
    cols[f"{name}_l"] = d.low; cols[f"{name}_c"] = d.close
    cols[f"ph_{name}"] = d.high.shift(1).rolling(10).max()
    cols[f"pl_{name}"] = d.low.shift(1).rolling(10).min()
B = pd.DataFrame(cols).dropna()
print(f"aligned bars: {len(B)}  {B.index.min()} -> {B.index.max()}")

# median spread per pair from research table
tm = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"))
med_spread_pips = {s: tm[tm.sym == s].spread_entry.median() / 10.0 for s in RR}
print("median entry spread pips:", {k: round(v, 2) for k, v in med_spread_pips.items()})

def smt_flags(xn, yn):
    bear = (B[f"{xn}_h"] > B[f"ph_{xn}"]) & (B[f"{yn}_h"] <= B[f"ph_{yn}"])
    bull = (B[f"{xn}_l"] < B[f"pl_{xn}"]) & (B[f"{yn}_l"] >= B[f"pl_{yn}"])
    bear_c = bear & (B[f"{xn}_c"] < B[f"ph_{xn}"])
    bull_c = bull & (B[f"{xn}_c"] > B[f"pl_{xn}"])
    return bear, bull, bear_c, bull_c

def simulate(sym, xn, yn, variant):
    bear, bull, bear_c, bull_c = smt_flags(xn, yn)
    sig_short = bear_c if variant == "confirmed" else bear
    sig_long = bull_c if variant == "confirmed" else bull
    # first bar of each run only
    sig_short = sig_short & ~sig_short.shift(1, fill_value=False)
    sig_long = sig_long & ~sig_long.shift(1, fill_value=False)
    o = B[f"{xn}_o"].to_numpy(); h = B[f"{xn}_h"].to_numpy(); l = B[f"{xn}_l"].to_numpy(); c = B[f"{xn}_c"].to_numpy()
    idx = B.index
    is_short = sig_short.to_numpy(); is_long = sig_long.to_numpy()
    rr = RR[sym]; spd = med_spread_pips[sym]
    trades = []
    i = 10
    n = len(B)
    while i < n - 1:
        if not (is_short[i] or is_long[i]):
            i += 1; continue
        short = bool(is_short[i])
        entry = o[i + 1]
        if short:
            sl = h[i] + 5 * PIP; tp = entry - rr * (sl - entry); risk = sl - entry
        else:
            sl = l[i] - 5 * PIP; tp = entry + rr * (entry - sl); risk = entry - sl
        if risk <= 0:
            i += 1; continue
        exit_px, reason, j = None, "TIME", min(i + 1 + 96, n - 1)
        for k in range(i + 1, j + 1):
            if short:
                hit_sl = h[k] >= sl; hit_tp = l[k] <= tp
            else:
                hit_sl = l[k] <= sl; hit_tp = h[k] >= tp
            if hit_sl:  # both touched same bar -> SL (pessimistic)
                exit_px, reason, j = sl, "SL", k; break
            if hit_tp:
                exit_px, reason, j = tp, "TP", k; break
        if exit_px is None:
            exit_px, j = c[j], j
        gross_r = ((entry - exit_px) if short else (exit_px - entry)) / risk
        cost_pips = spd + 0.2 + (0.3 if reason == "SL" else 0.0) + 0.7
        trades.append({"t": idx[i], "year": idx[i].year, "dir": -1 if short else 1,
                       "net_r": gross_r - cost_pips / (risk / PIP), "reason": reason})
        i = j + 1  # one position at a time
    return pd.DataFrame(trades)

def report(name, t):
    if len(t) == 0:
        print(f"  {name}: no trades"); return
    print(f"  {name:34s} n={len(t):4d} win={100*(t.net_r>0).mean():5.1f}% "
          f"mean={t.net_r.mean():+.4f}R total={t.net_r.sum():+8.2f}R")
    yrs = "  ".join(f"{y}: n={len(g)} {g.net_r.mean():+.2f}R" for y, g in t.groupby("year"))
    print(f"      by year meanR: {yrs}")

print("\n=== STANDALONE SMT ===")
for sym, xn, yn in (("EURUSD", "EUR", "GBP"), ("GBPUSD", "GBP", "EUR")):
    for variant in ("raw", "confirmed"):
        t = simulate(sym, xn, yn, variant)
        report(f"{sym} SMT-{variant}", t)

print("\n=== INTEGRATION: ts_master signals flagged with same-bar SMT ===")
from ts_parity import load_model, score
trees, _thr, shift, order = load_model(os.path.join(ROOT, "model", "ts_model.txt"))
tm = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"), parse_dates=["entry_t"])
tm["p"] = [score(trees, shift, list(map(float, r)))[0]
           for r in tm[order.split(",")].to_numpy()]
eg = tm[tm.sym.isin(["EURUSD", "GBPUSD"]) & (tm.year >= 2021)].copy()
# signal bar = bar before entry bar (entry at next bar open convention)
eg["sig_t"] = eg.entry_t - pd.Timedelta(minutes=15)
flags = {}
for sym, xn, yn in (("EURUSD", "EUR", "GBP"), ("GBPUSD", "GBP", "EUR")):
    bear, bull, bear_c, bull_c = smt_flags(xn, yn)
    flags[sym] = (bear, bull, bear_c, bull_c)
def flag_for(row, kind):
    bear, bull, bear_c, bull_c = flags[row.sym]
    f = (bear_c if kind == "confirmed" else bear) if row.dir == 0 else (bull_c if kind == "confirmed" else bull)
    try:
        return bool(f.loc[row.sig_t])
    except KeyError:
        return np.nan
for kind in ("raw", "confirmed"):
    eg[f"smt_{kind}"] = [flag_for(r, kind) for r in eg.itertuples()]
for thr, lab in ((None, "ALL signals"), (0.6783854774715383, "model-pass p>=frozen")):
    sub = eg if thr is None else eg[eg.p >= thr]
    print(f"\n-- {lab} (n={len(sub)}) --")
    for kind in ("raw", "confirmed"):
        for val, nm in ((True, "SMT divergence"), (False, "no SMT")):
            s2 = sub[sub[f"smt_{kind}"] == val]
            if len(s2):
                print(f"  {kind:10s} {nm:16s} n={len(s2):5d} win={100*(s2.net>0).mean():5.1f}% "
                      f"mean={s2.net.mean():+.4f}R total={s2.net.sum():+8.2f}R")
    for s, s2 in sub.groupby("sym"):
        a = s2[s2.smt_confirmed == True]; b = s2[s2.smt_confirmed == False]
        if len(a) and len(b):
            print(f"  {s} confirmed: SMT n={len(a)} mean={a.net.mean():+.3f}R | no-SMT n={len(b)} mean={b.net.mean():+.3f}R")
