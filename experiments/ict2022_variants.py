#!/usr/bin/env python3
"""ICT 2022 variation search with an honest screening protocol.

Stage 1 (screen, 2021-2024 ONLY): base recipe + one-axis-at-a-time
alternatives for entry (midpoint / near edge / far edge / market),
stop (raid extreme / FVG far edge / MSS candle extreme), target
(opposing Asia liquidity / fixed 1.5R / 2R / 3R), MSS swing (5 / 10
bars), day-bias filter (any / aligned / opposed), kill-zone filter
(any / London / NY), Silver-Bullet hour filter (MSS at 02:00 or
10:00 ET), minimum target distance (0R / 1R), minimum FVG size.

Stage 2 (greedy combine, still <=2024): start from base, repeatedly
swap one axis to its best Stage-1 alternative if screen EV improves.

Stage 3 (confirm, run once): finalists + base on 2025-2026 test years.

Costs: flat 1.27 pips round trip (M15 dumps carry no spread column).
Limit fills searched from the bar after MSS until 11:00 ET same day;
exits checked from the bar after the fill, same-bar SL before TP,
timeout after 192 bars at the close.

Usage:
    python experiments/ict2022_variants.py
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import timedelta

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ict2022_model import server_to_et  # noqa: E402

PIP = 1e-4
COST_PIPS = 1.27
RAID_BUFFER = 1.0     # pips beyond raid extreme
TIGHT_BUFFER = 0.3    # pips beyond FVG / candle stops
EXPIRY_HOUR = 11
HORIZON = 192


def load_bars(path):
    df = pd.read_csv(path)
    df["srv"] = pd.to_datetime(df.time, format="%Y.%m.%d %H:%M")
    df["et"] = server_to_et(df.srv)
    return df.sort_values("et").reset_index(drop=True)


class Sym:
    def __init__(self, df):
        self.et = df.et
        self.date = df.et.dt.date
        self.hour = df.et.dt.hour.values
        self.o = df.open.values; self.h = df.high.values
        self.l = df.low.values; self.c = df.close.values
        self.n = len(df)
        # Asia range per ET date
        asia_date = [d + timedelta(days=1) if hh >= 20 else d
                     for d, hh in zip(self.date, self.hour)]
        tmp = pd.DataFrame({"d": asia_date, "hi": self.h, "lo": self.l, "src": self.hour >= 20})
        g = tmp[tmp.src].groupby("d")
        self.asia_hi = g.hi.max().to_dict(); self.asia_lo = g.lo.min().to_dict()
        # daily bias: prior ET-day close vs EMA20 of ET-day closes
        daily = pd.DataFrame({"d": self.date, "c": self.c}).groupby("d").c.last()
        ema = daily.ewm(span=20, adjust=False).mean()
        self.bias = {}
        ds = list(daily.index)
        for i, d in enumerate(ds):
            self.bias[d] = 0 if i == 0 else (1 if daily.iloc[i - 1] > ema.iloc[i - 1] else -1)


def gen_events(S: Sym, swing: int):
    events, done, raid = [], set(), None
    for i in range(S.n):
        if raid is not None:
            if S.date.iloc[i] != raid["date"] or S.hour[i] >= EXPIRY_HOUR or i - raid["bar"] > 80:
                raid = None
                continue
            d = raid["dir"]
            raid["extreme"] = min(raid["extreme"], S.l[i]) if d > 0 else max(raid["extreme"], S.h[i])
            rng = S.h[i] - S.l[i]
            disp = (((S.c[i] - S.l[i]) / rng >= 0.6) if d > 0 else ((S.h[i] - S.c[i]) / rng >= 0.6)) if rng > 0 else False
            mss = (S.c[i] > raid["ref"]) if d > 0 else (S.c[i] < raid["ref"])
            if mss and disp and i + 1 < S.n:
                zone = None
                for k in (i, i - 1):
                    if k < 2:
                        continue
                    if d > 0 and S.l[k] > S.h[k - 2]:
                        zone = (S.h[k - 2], S.l[k]); break
                    if d < 0 and S.h[k] < S.l[k - 2]:
                        zone = (S.h[k], S.l[k - 2]); break
                if zone is not None:
                    events.append({
                        "mss_idx": i, "dir": d, "kz": raid["kz"], "date": raid["date"],
                        "year": S.et.iloc[i].year, "hour_et": int(S.hour[i]),
                        "raid_extreme": raid["extreme"], "tp_liq": raid["tp"],
                        "fvg_lo": zone[0], "fvg_hi": zone[1],
                        "mss_candle_extreme": S.l[i] if d > 0 else S.h[i],
                        "bias_dir": S.bias.get(raid["date"], 0),
                    })
                raid = None
                continue
            continue
        kz = "London" if 2 <= S.hour[i] < 5 else "NY" if 7 <= S.hour[i] < 11 else None
        if kz is None:
            continue
        dt_ = S.date.iloc[i]
        if (dt_, kz) in done or dt_ not in S.asia_hi or i < swing:
            continue
        a_hi, a_lo = S.asia_hi[dt_], S.asia_lo[dt_]
        if S.l[i] < a_lo and S.c[i] > a_lo:
            raid = {"dir": 1, "extreme": S.l[i], "ref": S.h[i - swing:i].max(),
                    "tp": a_hi, "date": dt_, "kz": kz, "bar": i}
            done.add((dt_, kz))
        elif S.h[i] > a_hi and S.c[i] < a_hi:
            raid = {"dir": -1, "extreme": S.h[i], "ref": S.l[i - swing:i].min(),
                    "tp": a_lo, "date": dt_, "kz": kz, "bar": i}
            done.add((dt_, kz))
    return events


def simulate(S: Sym, ev, entry_mode, stop_mode, target_mode):
    """Return net_R or None (unfilled / invalid)."""
    d, i = ev["dir"], ev["mss_idx"]
    if entry_mode == "market":
        entry_bar = i + 1
        if entry_bar >= S.n:
            return None
        entry = S.o[entry_bar]
    else:
        if entry_mode == "ce":
            entry = 0.5 * (ev["fvg_lo"] + ev["fvg_hi"])
        elif entry_mode == "edge":
            entry = ev["fvg_hi"] if d > 0 else ev["fvg_lo"]
        else:  # deep: far edge
            entry = ev["fvg_lo"] if d > 0 else ev["fvg_hi"]
        entry_bar = None
        for j in range(i + 1, min(S.n, i + 200)):
            if S.date.iloc[j] != ev["date"] or S.hour[j] >= EXPIRY_HOUR:
                break
            if (d > 0 and S.l[j] <= entry) or (d < 0 and S.h[j] >= entry):
                entry_bar = j
                if d > 0 and S.o[j] < entry:
                    entry = S.o[j]
                if d < 0 and S.o[j] > entry:
                    entry = S.o[j]
                break
        if entry_bar is None:
            return None
    if stop_mode == "raid":
        sl = ev["raid_extreme"] - d * RAID_BUFFER * PIP
    elif stop_mode == "fvg":
        sl = (ev["fvg_lo"] if d > 0 else ev["fvg_hi"]) - d * TIGHT_BUFFER * PIP
    else:  # mss candle extreme
        sl = ev["mss_candle_extreme"] - d * TIGHT_BUFFER * PIP
    # stop must sit on the correct side of entry (no abs() masking)
    if d > 0 and sl >= entry:
        return None
    if d < 0 and sl <= entry:
        return None
    risk = abs(entry - sl)
    if risk <= 0 or risk / PIP < 2.0:
        return None  # degenerate micro-stops: spread noise fills these instantly
    if target_mode == "liq":
        tp = ev["tp_liq"]
        if d > 0 and tp <= entry or d < 0 and tp >= entry:
            return None
    else:
        tp = entry + d * float(target_mode) * risk
    gross = None
    for j in range(entry_bar + 1, min(S.n, entry_bar + 1 + HORIZON)):
        if d > 0:
            if S.l[j] <= sl:
                gross = -1.0; break
            if S.h[j] >= tp:
                gross = (tp - entry) / risk; break
        else:
            if S.h[j] >= sl:
                gross = -1.0; break
            if S.l[j] <= tp:
                gross = (entry - tp) / risk; break
    if gross is None:
        last = S.c[min(S.n, entry_bar + 1 + HORIZON) - 1]
        gross = d * (last - entry) / risk
    return gross - COST_PIPS / (risk / PIP), abs(tp - entry) / risk


def evaluate(variant, data):
    """data: list of (Sym, events). Returns (netR array for screen years, test years)."""
    scr, tst = [], []
    for S, events, sym in data:
        swing_events = [e for e in events if e["swing"] == variant["swing"]]
        for ev in swing_events:
            if variant["bias"] == "aligned" and ev["bias_dir"] != ev["dir"]:
                continue
            if variant["bias"] == "opposed" and ev["bias_dir"] != -ev["dir"]:
                continue
            if variant["kz"] != "any" and ev["kz"] != variant["kz"]:
                continue
            if variant["sb"] and ev["hour_et"] not in (2, 10):
                continue
            if (ev["fvg_hi"] - ev["fvg_lo"]) / PIP < variant["min_fvg"]:
                continue
            out = simulate(S, ev, variant["entry"], variant["stop"], variant["target"])
            if out is None:
                continue
            r, tgt_r = out
            if variant["min_tgt"] and tgt_r < variant["min_tgt"]:
                continue
            (tst if ev["year"] >= 2025 else scr).append(r)
    return np.array(scr), np.array(tst)


def fmt(a):
    if len(a) == 0:
        return "n=0"
    return f"n={len(a):4d} win={100*(a>0).mean():4.1f}% EV={a.mean():+.4f}R tot={a.sum():+8.1f}R"


BASE = {"entry": "ce", "stop": "raid", "target": "liq", "swing": 5,
        "bias": "any", "kz": "any", "sb": False, "min_fvg": 0.0, "min_tgt": 0}

ALTS = {
    "entry": ["edge", "deep", "market"],
    "stop": ["fvg", "mss"],
    "target": ["1.5", "2.0", "3.0"],
    "swing": [10],
    "bias": ["aligned", "opposed"],
    "kz": ["London", "NY"],
    "sb": [True],
    "min_fvg": [2.0],
    "min_tgt": [1],
}


def label(v):
    diffs = [f"{k}={v[k]}" for k in BASE if v[k] != BASE[k]]
    return "BASE " + "/".join(f"{k}={v[k]}" for k in BASE) if not diffs else " + ".join(diffs)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bars-dir", default=r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
    a = ap.parse_args()

    data = []
    for sym in ("EURUSD", "GBPUSD", "AUDUSD"):
        S = Sym(load_bars(os.path.join(a.bars_dir, f"ts_bars_{sym}_M15_full.csv")))
        evs = []
        for sw in (5, 10):
            for e in gen_events(S, sw):
                e["swing"] = sw
                evs.append(e)
        print(f"{sym}: events(swing5+10)={len(evs)}")
        data.append((S, evs, sym))

    trials = 0
    # Stage 1: one axis at a time (screen <=2024 only)
    stage1 = {}
    base_scr, _ = evaluate(BASE, data); trials += 1
    print(f"\nSTAGE 1 screen (2021-2024): BASE {fmt(base_scr)}")
    stage1[()] = (dict(BASE), base_scr)
    for axis, vals in ALTS.items():
        for v in vals:
            var = dict(BASE); var[axis] = v
            scr, _ = evaluate(var, data); trials += 1
            stage1[(axis, v)] = (var, scr)
            print(f"  {label(var):28s} {fmt(scr)}")

    # Stage 2: greedy combine from base on screen EV
    cur = dict(BASE); cur_scr = base_scr
    for _ in range(5):
        improved = False
        for axis, vals in ALTS.items():
            for v in vals:
                if cur[axis] == v:
                    continue
                var = dict(cur); var[axis] = v
                scr, _ = evaluate(var, data); trials += 1
                if len(scr) >= 100 and scr.mean() > cur_scr.mean():
                    cur, cur_scr = var, scr
                    improved = True
                    print(f"  greedy +{axis}={v}: {fmt(scr)}")
        if not improved:
            break
    print(f"\ngreedy result: {label(cur)} screen {fmt(cur_scr)}")

    # Stage 3: confirm finalists on untouched test years (once)
    print("\nSTAGE 3 confirm on 2025-2026 (untouched during search):")
    _, base_tst = evaluate(BASE, data)
    print(f"  BASE            test {fmt(base_tst)}")
    _, cur_tst = evaluate(cur, data)
    print(f"  GREEDY FINALIST test {fmt(cur_tst)}")
    ranked = sorted(((v, s) for v, s in stage1.values() if len(s) >= 100),
                    key=lambda x: -x[1].mean())
    for var, scr in ranked[:3]:
        if var == BASE or var == cur:
            continue
        _, tst = evaluate(var, data)
        print(f"  top-screen {label(var):28s} screen {fmt(scr)} -> test {fmt(tst)}")
    print(f"\ntrials evaluated on screen: {trials} (multiple-testing caution applies)")


if __name__ == "__main__":
    main()
