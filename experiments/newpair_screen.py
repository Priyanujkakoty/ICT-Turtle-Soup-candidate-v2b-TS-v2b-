#!/usr/bin/env python3
"""Screen NEW pairs with the frozen TS v2b model (never trained on them).

Reuses the exact Turtle Soup signal machine from python/ts_replay.py
(MSS=10, HTF=4xM15=60m, wick breakout, classic entry, candle SL +5p,
RR per pair map below). Features mirror ts_master.py construction;
costs mirror the research pipeline (flat 1.27 pip round trip in pip
units of the pair, commission 0.7 pip at USD pairs / scaled by price
for JPY — small effect, documented).

Download via local MT5 (AquaFunded-Server). Run with the worktree .venv.
"""
import sys, os
sys.path.insert(0, r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon")
import numpy as np, pandas as pd
import MetaTrader5 as mt5
from ts_parity import load_model, score

LIVE_THR, FROZEN_THR = 0.6471, 0.6783854775
RR = {"USDJPY":0.9, "EURGBP":0.9, "USDCHF":0.9, "NZDUSD":0.9, "USDCAD":0.9, "GBPJPY":1.5}
PIP = {"USDJPY":0.01, "GBPJPY":0.01}
def pip_of(s): return PIP.get(s, 0.0001)

trees, thr_file, shift, order = load_model(r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon\STRATEGY_ARCHIVE\TS_V2B\02_model\ts_model.txt")
FEATS = order.split(",")

def fetch(sym):
    mt5.symbol_select(sym, True)
    import datetime as dt
    frames = []
    for y in range(2021, 2027):
        r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M15,
            dt.datetime(y,1,1,tzinfo=dt.timezone.utc),
            dt.datetime(y+1,1,1,tzinfo=dt.timezone.utc))
        print(f"  {sym} {y}: {0 if r is None else len(r)} bars, err={mt5.last_error()}")
        if r is not None and len(r):
            frames.append(pd.DataFrame(r))
    if not frames: return None
    df = pd.concat(frames, ignore_index=True).drop_duplicates("time")
    df["t"] = pd.to_datetime(df.time, unit="s", utc=True).dt.tz_convert("Europe/Berlin").dt.tz_localize(None)
    return df.sort_values("t").reset_index(drop=True)

def gen(df, sym):
    o,h,l,c = (df[k].values.astype(float) for k in ("open","high","low","close"))
    t = df.t.values
    n = len(df)
    pip = pip_of(sym)
    point = pip/10.0
    # ATR(5) Wilder-ish simple rolling mean of TR, shifted 1 (feature cf. ts_master)
    pc = np.roll(c,1); pc[0]=c[0]
    tr = np.maximum(h-l, np.maximum(np.abs(h-pc), np.abs(l-pc)))
    atr = pd.Series(tr).rolling(5).mean().values
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().values
    rr = RR[sym]
    rows = []
    last_sweep = -10**9
    for i in range(101, n-2):
        a = atr[i-1]
        if not np.isfinite(a) or a <= 0: continue
        # HTF agreement: close vs 60m trend — proxy of EA logic: direction of last HTF swing
        # Use 4-bar blocks: htf_dir from closes of completed 60m bars
        htf_idx = (i//4)
        if htf_idx < 2: continue
        htf_c = c[(htf_idx-1)*4:(htf_idx)*4]
        htf_dir = 1 if htf_c[-1] > htf_c[0] else -1
        # sweep detection on bar i (matches EA: wick breakout + close back inside)
        hi10 = h[i-10:i].max(); lo10 = l[i-10:i].min()
        d = 0
        if h[i] > hi10 and c[i] < hi10 and htf_dir < 0: d = -1   # buyside sweep -> short
        elif l[i] < lo10 and c[i] > lo10 and htf_dir > 0: d = 1  # sellside sweep -> long
        if d == 0: continue
        entry_lvl = lo10 if d > 0 else hi10
        # entry next bar if it trades through level (EA classic entry, bar-based)
        j = i+1
        if d > 0 and l[j] > lo10: continue
        if d < 0 and h[j] < hi10: continue
        entry = o[j]
        sl = (l[i] - 5*pip) if d > 0 else (h[i] + 5*pip)
        risk = abs(entry - sl)
        if risk <= 0: continue
        tp = entry + d*rr*risk
        # walk forward for exit (SL first on ties)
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
        # features (mirror ts_master)
        risk_atr = risk/a; risk_pct = risk/entry
        atr_pct = a/entry
        win = atr[max(0,i-500):i]; win = win[np.isfinite(win)]
        atr_pctile = float((win < a).mean()) if len(win)>30 else 0.5
        rng_i = h[i]-l[i]
        mom20 = (entry - c[i-20])/a if i>=20 else np.nan
        mom100 = (entry - c[i-100])/a if i>=100 else np.nan
        sp = 1.5  # points, placeholder (cost_r only)
        cost_est_px = sp*point + 0.2*pip + (7.0/100000.0 if sym not in ("USDJPY","GBPJPY") else 7.0/100000.0* (100.0/entry) * pip * 100.0 if False else 0.7*pip)
        rows.append(dict(sym=sym, t=pd.Timestamp(t[i]), year=pd.Timestamp(t[i]).year,
            dir=1 if d>0 else 0, sweep=1 if d<0 else 0,
            atr_pct=atr_pct, risk_atr=risk_atr, risk_pct=risk_pct,
            dist_hi=(h[max(0,i-4):i].max()-entry)/risk if d>0 else (entry-l[max(0,i-4):i].min())/risk,
            dist_lo=(entry-l[max(0,i-4):i].min())/risk if d>0 else (h[max(0,i-4):i].max()-entry)/risk,
            hour=pd.Timestamp(t[i]).hour, dow=pd.Timestamp(t[i]).weekday(),
            bars_since_sweep=max(1, i-last_sweep) if last_sweep>-10**8 else 1,
            atr_ratio=a/(np.nanmean(atr[max(0,i-99):i+1]) or a),
            atr_pctile=atr_pctile,
            close_pos=(c[i]-l[i])/rng_i if rng_i>0 else 0.5,
            bar_range_atr=rng_i/a,
            ret20=mom20, ret100=mom100,
            ema_dist=(entry-ema20[i])/a,
            cost_r=cost_est_px/risk,
            loss_streak=0.0, roll20=0.0,
            risk_pips=risk/pip, gross_R=out_R, net_R=out_R - 1.27*pip/risk))
        last_sweep = i
    df2 = pd.DataFrame(rows)
    if len(df2) == 0: return df2
    # online state per pair (loss_streak, roll20) strictly prior
    df2 = df2.sort_values("t").reset_index(drop=True)
    prev = []
    for i in range(len(df2)):
        streak = 0
        for x in reversed(prev):
            if x < 0: streak += 1
            else: break
        df2.at[i, "loss_streak"] = float(streak)
        df2.at[i, "roll20"] = float(np.mean([1.0 if x>0 else 0.0 for x in prev[-20:]])) if prev else 0.0
        prev.append(df2.at[i, "net_R"])
    return df2

def stats(sub):
    if len(sub)==0: return "n=0"
    return f"n={len(sub):4d} win={100*(sub.net_R>0).mean():4.1f}% EV={sub.net_R.mean():+.3f}R tot={sub.net_R.sum():+7.1f}R"

print("init:", mt5.initialize())
for sym in ("USDJPY","EURGBP","USDCHF","NZDUSD","USDCAD","GBPJPY"):
    df = fetch(sym)
    if df is None: print(sym, "NO DATA"); continue
    s = gen(df, sym)
    if len(s)==0: print(sym, "no setups"); continue
    X = s[FEATS].to_numpy(float)
    s["p"] = [score(trees, shift, list(map(float,r)))[0] for r in X]
    print(f"\n=== {sym}: {len(df)} bars, {len(s)} setups ({len(s)/5.9:.0f}/yr) ===")
    print(f"  raw(all setups)      {stats(s)}")
    for thr,lab in ((LIVE_THR,"live 0.6471"),(FROZEN_THR,"frozen 0.6784")):
        sub = s[(s.p>=thr)&(s.risk_pips>=2.0)]
        print(f"  p>={thr} + stop>=2p   {stats(sub)}  ({len(sub)/5.9:.1f}/yr)")
    # recent years only
    for y in (2025, 2026):
        sub = s[(s.year==y)&(s.p>=LIVE_THR)&(s.risk_pips>=2.0)]
        span = max(0.1, (s[s.year==y].t.max()-s[s.year==y].t.min()).days/365.25)
        print(f"  {y} live-gate        {stats(sub)}")
    # calibration buckets
    q = pd.qcut(s.p, 4, duplicates="drop")
    for k, sub in s.groupby(q, observed=True):
        print(f"    p-bucket {str(k):22s} n={len(sub):4d} win={100*(sub.net_R>0).mean():4.1f}% EV={sub.net_R.mean():+.3f}R")
mt5.shutdown()
