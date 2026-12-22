#!/usr/bin/env python3
"""Production-exact pooled rebuild: all 9 pairs, research pipeline features.

Incumbents: ts_master.csv (real M1 spreads) — reused.
New pairs: M15 bars (broker download) + REAL spread per bar from the same
download (spread column converted points->pips), processed with a builder
mirroring ts_master.py line-for-line (cost model, features, online state).

Output: pooled_prod.csv (audit trail). Train/val/test same splits as before.
"""
import sys, os
sys.path.insert(0, r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon")
import numpy as np, pandas as pd
import MetaTrader5 as mt5
import datetime as dt

NB = r"C:\Users\Administrator\AppData\Local\Temp\opencode\newpairs_bars"
POINT_D = 1e-5
RR = {"USDJPY":0.9,"EURGBP":0.9,"USDCHF":0.9,"NZDUSD":0.9,"USDCAD":0.9,"GBPJPY":1.5}
def pip_of(s): return 0.01 if s in ("USDJPY","GBPJPY") else 0.0001
SLIP_PIPS, SLIP_STOP_EXTRA, COMMISSION, CONTRACT = 0.2, 0.3, 7.0, 100000.0

def gen(sym):
    df = pd.read_csv(os.path.join(NB, f"{sym}.csv"), parse_dates=["t"])
    # real spread: re-fetch spread column aligned by time (download stored without it)
    mt5.symbol_select(sym, True)
    frames = []
    for y in range(2022, 2027):
        r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M15,
            dt.datetime(y,1,1,tzinfo=dt.timezone.utc), dt.datetime(y+1,1,1,tzinfo=dt.timezone.utc))
        if r is not None and len(r): frames.append(pd.DataFrame(r))
    sp = pd.concat(frames, ignore_index=True).drop_duplicates("time")
    sp["t"] = pd.to_datetime(sp.time, unit="s", utc=True).dt.tz_convert("Europe/Berlin").dt.tz_localize(None)
    m = df.merge(sp[["t","spread"]], on="t", how="left")
    assert m.spread.notna().mean() > 0.99, f"{sym} spread coverage {m.spread.notna().mean():.3f}"
    o,h,l,c = (m[k].values.astype(float) for k in ("open","high","low","close"))
    spread_pts = m.spread.values.astype(float)
    t = m.t.values; n = len(m); pip = pip_of(sym)
    point = pip/10.0
    pc = np.roll(c,1); pc[0]=c[0]
    tr = np.maximum(h-l, np.maximum(np.abs(h-pc), np.abs(l-pc)))
    atr = pd.Series(tr).rolling(5).mean().values
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().values
    rr = RR[sym]
    rows = []; last_sweep_idx = None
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
        is_stop = reason == "SL"
        # research cost model (ts_master): half entry+exit spread, slip, commission
        se = spread_pts[j]; sx = spread_pts[k] if out_R is not None else spread_pts[j]
        if not np.isfinite(sx): sx = se
        cost_px = 0.5*(se+sx)*point + (SLIP_PIPS + (SLIP_STOP_EXTRA if is_stop else 0.0))*pip + COMMISSION/CONTRACT
        cost_est_px = se*point + SLIP_PIPS*pip + COMMISSION/CONTRACT
        win = atr[max(0,i-500):i]; win = win[np.isfinite(win)]
        rng_i = h[i]-l[i]
        ss = pd.Timestamp(t[i])
        rows.append(dict(sym=sym, entry_t=pd.Timestamp(t[j]), year=pd.Timestamp(t[j]).year,
            dir=1 if d>0 else 0, sweep=1 if d<0 else 0,
            atr_pct=a/entry, risk_atr=risk/a, risk_pct=risk/entry,
            dist_hi=(h[max(0,i-4):i].max()-entry)/risk if d>0 else (entry-l[max(0,i-4):i].min())/risk,
            dist_lo=(entry-l[max(0,i-4):i].min())/risk if d>0 else (h[max(0,i-4):i].max()-entry)/risk,
            hour=ss.hour, dow=ss.weekday(),
            bars_since_sweep=(i-last_sweep_idx) if last_sweep_idx is not None else 1,
            atr_ratio=a/(np.nanmean(atr[max(0,i-99):i+1]) or a),
            atr_pctile=float((win < a).mean()) if len(win) > 30 else 0.5,
            close_pos=(c[i]-l[i])/rng_i if rng_i > 0 else 0.5,
            bar_range_atr=rng_i/a,
            ret20=(entry-c[i-20])/a if i>=20 else np.nan,
            ret100=(entry-c[i-100])/a if i>=100 else np.nan,
            ema_dist=(entry-ema20[i])/a,
            cost_r=cost_est_px/risk,
            loss_streak=0.0, roll20=0.0,
            risk_pips=risk/pip, spread_pips=se/10.0,
            net=out_R - cost_px/risk, gross=out_R))
        last_sweep_idx = i
    d2 = pd.DataFrame(rows)
    if len(d2):
        d2 = d2.sort_values("entry_t").reset_index(drop=True)
        prev = []
        for i in range(len(d2)):
            st = 0
            for x in reversed(prev):
                if x < 0: st += 1
                else: break
            d2.at[i,"loss_streak"] = float(st)
            d2.at[i,"roll20"] = float(np.mean([1.0 if x>0 else 0.0 for x in prev[-20:]])) if prev else 0.0
            prev.append(d2.at[i,"net"])
    return d2

print("init:", mt5.initialize())
parts = []
for sym in RR:
    d = gen(sym)
    print(f"  {sym}: {len(d)} setups (prod-exact, real spreads)")
    parts.append(d)
mt5.shutdown()
newd = pd.concat(parts, ignore_index=True)

inc = pd.read_csv(r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon\ts_master.csv", parse_dates=["entry_t"])
inc["year"] = inc.entry_t.dt.year
inc["risk_pips"] = np.nan
inc["spread_pips"] = inc.spread_entry/10.0
inc = inc.rename(columns={"net":"net"})

alld = pd.concat([inc, newd], ignore_index=True)
FEATS = ["dir","sweep","atr_pct","risk_atr","risk_pct","dist_hi","dist_lo","hour","dow",
         "bars_since_sweep","atr_ratio","atr_pctile","close_pos","bar_range_atr",
         "ret20","ret100","ema_dist","cost_r","loss_streak","roll20"]
alld = alld.dropna(subset=FEATS+["net"]).reset_index(drop=True)
out = r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_prod.csv"
alld.to_csv(out, index=False)
print(f"\nwrote {out}: {len(alld)} rows")
print(alld.groupby("sym").size().to_string())
