#!/usr/bin/env python3
"""ICT 2022 model (mentorship model) — mechanical backtest, fixed textbook rules.

Sequence (per symbol, M5 bars, all times converted to America/New_York):
  1. Daily bias proxy: prior ET day's close vs EMA20 of ET-day closes
     (long-only days when close > EMA20, short-only when below).
  2. Kill zones (ET): London 02:00-05:00, New York 07:00-11:00.
  3. Liquidity raid: during a kill zone, price sweeps the Asia range
     (20:00-24:00 ET of the prior evening) extreme against the bias
     direction and closes back inside it.
  4. MSS: a later bar closes beyond the pre-raid swing (extreme of the
     5 bars before the raid bar) in the bias direction, closing in the
     displacement half of its range.
  5. Entry: limit at 50% (consequent encroachment) of the first FVG
     formed within 3 bars after the MSS bar. Expires 11:00 ET same day.
     One trade per kill zone per day. Minimum target 1R to opposing
     liquidity (Asia opposite extreme), else skip.
  6. Stop: beyond the raid extreme by 1 pip. Target: opposing Asia
     extreme (primary), fixed 2R tracked in parallel for comparison.
     Same-bar SL+TP -> SL first (pessimistic). Exits start the bar
     after the fill bar.

Costs: same model as the research pipeline (ts_master.py) -
  cost_px = 0.5*(entry_spread+exit_spread)*point + slip (0.2 pip, +0.3
  on stop exits) + $7/lot round-turn commission, spread from the dump.

No parameters are tuned. This is a first mechanical pass, not an
optimized variant: bias is a proxy for discretionary HTF bias, the
Asia range and MSS swing are the simplest textbook definitions.

Data: multi-symbol M5 dump (SrfDump_M5.csv format: symbol;time;open;
high;low;close;tick_volume;spread;real_volume, broker server times).
Server offset approximated as UTC+2 (Nov-Mar) / UTC+3 (Apr-Oct).

Usage:
    python experiments/ict2022_model.py [--data PATH] [--out trades.csv]
    python experiments/ict2022_model.py --no-bias      # ablation: ignore daily bias
"""
from __future__ import annotations

import argparse
import os
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

POINT = 1e-5
PIP = 1e-4
COMMISSION = 7.0
CONTRACT = 100000.0
SLIP_PIPS = 0.2
SLIP_STOP_EXTRA = 0.3
SL_BUFFER_PIPS = 1.0
MIN_RISK_PIPS = 1.5
MIN_TARGET_R = 1.0
ET = ZoneInfo("America/New_York")


def server_to_et(ts: pd.Series) -> pd.Series:
    """Broker server time -> UTC (approx EU DST) -> America/New_York."""
    off = np.where(ts.dt.month.isin([11, 12, 1, 2, 3]), 2, 3)
    utc = ts - pd.to_timedelta(off, unit="h")
    return utc.dt.tz_localize("UTC").dt.tz_convert(ET).dt.tz_localize(None)


def load_symbol(path: str, sym: str) -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", usecols=[0, 1, 2, 3, 4, 5, 7],
                     names=["symbol", "time", "open", "high", "low", "close", "spread"],
                     header=None, skiprows=1, dtype={"symbol": str})
    df = df[df.symbol == sym].copy()
    df["srv"] = pd.to_datetime(df.time, format="%Y.%m.%d %H:%M:%S")
    df["et"] = server_to_et(df.srv)
    df = df.sort_values("et").reset_index(drop=True)
    return df[["et", "open", "high", "low", "close", "spread"]]


def day_tables(df: pd.DataFrame):
    """Asia range per ET date + bias per ET date (prior-day close vs EMA20)."""
    d = df.et.dt.date
    asia_src = df.et.dt.hour >= 20
    asia_date = pd.Series(
        [x + timedelta(days=1) if h >= 20 else x
         for x, h in zip(d, df.et.dt.hour)], index=df.index)
    g = df[asia_src].groupby(asia_date[asia_src])
    asia_hi = g.high.max()
    asia_lo = g.low.min()

    daily_close = df.groupby(d).close.last().sort_index()
    ema = daily_close.ewm(span=20, adjust=False).mean()
    bias = {}
    dates = list(daily_close.index)
    for i, dt_ in enumerate(dates):
        if i == 0:
            bias[dt_] = 0
        else:
            bias[dt_] = 1 if daily_close.iloc[i - 1] > ema.iloc[i - 1] else -1
    return asia_hi, asia_lo, bias


def run_symbol(df: pd.DataFrame, sym: str, use_bias: bool = True,
               entry_mode: str = "ce", swing: int = 5):
    asia_hi, asia_lo, bias = day_tables(df)
    et = df.et
    date = et.dt.date
    hour = et.dt.hour.values
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    spread = df.spread.values.astype(float)
    n = len(df)

    def kz_of(i):
        if 2 <= hour[i] < 5:
            return "London"
        if 7 <= hour[i] < 11:
            return "NY"
        return None

    trades, skips = [], {"target<1R": 0, "risk<1.5p": 0, "no_mss": 0, "no_fvg": 0}
    done_kz = set()          # (date, kz) with a completed/filled trade
    pos = None               # open position dict
    raid = None              # armed raid dict awaiting MSS

    def close_pos(i, reason):
        nonlocal pos
        d = pos["dir"]
        risk = pos["risk_px"]
        entry = pos["entry"]
        if reason == "SL":
            px = pos["sl"]
        elif reason == "TP_LIQ":
            px = pos["tp_liq"]
        else:
            px = pos["entry"] + d * 2.0 * risk
        gross_R = d * (px - entry) / risk
        half = 0.5 * (pos["entry_spread"] + spread[i]) * POINT
        slip = (SLIP_PIPS + (SLIP_STOP_EXTRA if pos["exit_reason"] == "SL" else 0.0)) * PIP
        cost_px = half + slip + COMMISSION / CONTRACT
        if pos["gross_R_2R"] is not None:
            pos["net_R_2R"] = pos["gross_R_2R"] - cost_px / risk
        trades.append({
            "sym": sym, "date": str(pos["date"]), "kz": pos["kz"], "dir": d,
            "entry_t": str(pos["entry_t"]), "exit_t": str(et.iloc[i]),
            "entry": entry, "sl": pos["sl"], "tp_liq": pos["tp_liq"],
            "risk_pips": risk / PIP, "gross_R": gross_R,
            "net_R": gross_R - cost_px / risk,
            "gross_R_2R": pos["gross_R_2R"], "net_R_2R": pos["net_R_2R"],
            "exit_reason": pos["exit_reason"],
            "bias_mode": "bias" if use_bias else "nobias",
        })
        pos = None

    for i in range(n):
        # ---- exits ----
        if pos is not None and i > pos["entry_bar"]:
            d = pos["dir"]
            sl_hit = (l[i] <= pos["sl"]) if d > 0 else (h[i] >= pos["sl"])
            tp_hit = (h[i] >= pos["tp_liq"]) if d > 0 else (l[i] <= pos["tp_liq"])
            r2_hit = (h[i] >= pos["entry"] + 2 * pos["risk_px"]) if d > 0 else \
                     (l[i] <= pos["entry"] - 2 * pos["risk_px"])
            if pos["gross_R_2R"] is None:
                if sl_hit:
                    pos["gross_R_2R"] = -1.0
                elif r2_hit:
                    pos["gross_R_2R"] = 2.0
            if sl_hit:
                pos["exit_reason"] = "SL"
                close_pos(i, "SL")
            elif tp_hit:
                pos["exit_reason"] = "TP_LIQ"
                close_pos(i, "TP_LIQ")
            continue

        # ---- entry fill (limit) ----
        if pos is None and raid is not None and raid.get("armed"):
            if date.iloc[i] != raid["date"] or hour[i] >= 11:
                raid = None
            else:
                d = raid["dir"]
                touched = (l[i] <= raid["entry"]) if d > 0 else (h[i] >= raid["entry"])
                if touched:
                    if d > 0:
                        entry = min(o[i], raid["entry"]) if o[i] < raid["entry"] else raid["entry"]
                    else:
                        entry = max(o[i], raid["entry"]) if o[i] > raid["entry"] else raid["entry"]
                    risk = abs(entry - raid["sl"])
                    pos = {
                        "dir": d, "entry": entry, "sl": raid["sl"],
                        "tp_liq": raid["tp"], "risk_px": risk,
                        "entry_bar": i, "entry_t": et.iloc[i],
                        "entry_spread": spread[i], "date": raid["date"],
                        "kz": raid["kz"], "exit_reason": None,
                        "gross_R_2R": None, "net_R_2R": None,
                    }
                    done_kz.add((raid["date"], raid["kz"]))
                    raid = None
                    continue

        # ---- MSS + FVG while a raid is active (same ET date, before 11:00) ----
        if raid is not None and not raid["armed"]:
            if date.iloc[i] != raid["date"] or hour[i] >= 11:
                skips["no_mss"] += 1
                raid = None
                continue
            d = raid["dir"]
            if d > 0:
                raid["extreme"] = min(raid["extreme"], l[i])
            else:
                raid["extreme"] = max(raid["extreme"], h[i])
            rng = h[i] - l[i]
            if rng > 0:
                disp = ((c[i] - l[i]) / rng >= 0.6) if d > 0 else ((h[i] - c[i]) / rng >= 0.6)
            else:
                disp = False
            mss = (c[i] > raid["ref"]) if d > 0 else (c[i] < raid["ref"])
            if mss and disp:
                if entry_mode == "market":
                    if i + 1 >= n:
                        raid = None
                        continue
                    entry = o[i + 1]  # next bar open after MSS close
                else:
                    # FVG known at MSS bar close: gap pattern ending at i or i-1
                    # (no lookahead - candle 3 must already have closed).
                    fvg = None
                    for k in (i, i - 1):
                        if k < 2:
                            continue
                        if d > 0 and l[k] > h[k - 2]:
                            fvg = (h[k - 2], l[k]); break
                        if d < 0 and h[k] < l[k - 2]:
                            fvg = (h[k], l[k - 2]); break
                    if fvg is None:
                        skips["no_fvg"] += 1
                        raid = None
                        continue
                    if entry_mode == "ce":
                        entry = 0.5 * (fvg[0] + fvg[1])
                    else:  # edge: nearest gap edge (first touch)
                        entry = fvg[1] if d > 0 else fvg[0]
                sl = raid["extreme"] - d * SL_BUFFER_PIPS * PIP
                risk = abs(entry - sl)
                target_R = abs(raid["tp"] - entry) / risk if risk > 0 else 0.0
                if risk / PIP < MIN_RISK_PIPS:
                    skips["risk<1.5p"] += 1
                    raid = None
                    continue
                if target_R < MIN_TARGET_R:
                    skips["target<1R"] += 1
                    raid = None
                    continue
                raid.update({"armed": True, "entry": entry, "sl": sl})
            elif i - raid["raid_bar"] > 60:  # raid stale after ~5h of M5 bars
                skips["no_mss"] += 1
                raid = None
            continue

        kz = kz_of(i)
        if kz is None or pos is not None:
            continue
        dt_ = date.iloc[i]
        if (dt_, kz) in done_kz:
            continue
        b = bias.get(dt_, 0) if use_bias else 0
        a_lo = asia_lo.get(dt_, np.nan)
        a_hi = asia_hi.get(dt_, np.nan)
        if np.isnan(a_lo) or np.isnan(a_hi):
            continue

        # ---- raid detection ----
        new_raid = None
        if (b >= 0 if use_bias else True) and l[i] < a_lo and c[i] > a_lo:
            ref = h[max(0, i - swing):i].max() if i > 0 else np.nan
            new_raid = {"dir": 1, "extreme": l[i], "ref": ref, "date": dt_, "kz": kz, "tp": a_hi}
        elif (b <= 0 if use_bias else True) and h[i] > a_hi and c[i] < a_hi:
            ref = l[max(0, i - swing):i].min() if i > 0 else np.nan
            new_raid = {"dir": -1, "extreme": h[i], "ref": ref, "date": dt_, "kz": kz, "tp": a_lo}
        if new_raid is not None and np.isfinite(new_raid["ref"]):
            raid = {**new_raid, "armed": False, "raid_bar": i}

    if pos is not None:  # force-close leftover at last bar (counted, flagged)
        pos["exit_reason"] = "END"
        close_pos(n - 1, "END")
    return pd.DataFrame(trades), skips


def report(trades: pd.DataFrame, label: str):
    print(f"\n===== {label} =====")
    if len(trades) == 0:
        print("  no trades"); return
    for col, name in (("net_R", "primary (TP at opposing liquidity)"),
                      ("net_R_2R", "same entries, fixed 2R target")):
        sub = trades[trades[col].notna()]
        w = sub[col] > 0
        pf = sub.loc[w, col].sum() / max(1e-9, -sub.loc[~w, col].sum())
        print(f"  {name}: n={len(sub)} win={100*w.mean():.1f}% EV={sub[col].mean():+.4f}R "
              f"total={sub[col].sum():+.2f}R PF={pf:.2f} avg_risk={sub.risk_pips.mean():.1f}p")
    for s, sub in trades.groupby("sym"):
        print(f"  {s}: n={len(sub)} win={100*(sub.net_R>0).mean():.1f}% "
              f"EV={sub.net_R.mean():+.4f}R total={sub.net_R.sum():+.2f}R")
    for k, sub in trades.groupby("kz"):
        print(f"  KZ {k}: n={len(sub)} win={100*(sub.net_R>0).mean():.1f}% EV={sub.net_R.mean():+.4f}R")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    default_data = os.environ.get(
        "ICT_M5_DUMP",
        r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files\SrfDump_M5.csv")
    ap.add_argument("--data", default=default_data)
    ap.add_argument("--out", default="")
    ap.add_argument("--symbols", default="EURUSD,GBPUSD,AUDUSD")
    ap.add_argument("--no-bias", action="store_true", help="ablation: ignore daily bias")
    ap.add_argument("--entry", choices=["ce", "edge", "market"], default="ce",
                    help="ce=gap midpoint limit (canonical), edge=near edge limit, "
                         "market=next bar open after MSS")
    ap.add_argument("--swing", type=int, default=5,
                    help="pre-raid swing window in bars for the MSS reference (default 5)")
    a = ap.parse_args()

    all_trades = []
    for sym in a.symbols.split(","):
        df = load_symbol(a.data, sym)
        print(f"{sym}: {len(df)} M5 bars {df.et.iloc[0]} -> {df.et.iloc[-1]}")
        t, skips = run_symbol(df, sym, use_bias=not a.no_bias,
                              entry_mode=a.entry, swing=a.swing)
        print(f"  trades={len(t)} skips={skips}")
        all_trades.append(t)
    trades = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    report(trades, f"ICT 2022 model entry={a.entry} swing={a.swing}"
           + (" (NO BIAS ablation)" if a.no_bias else " (bias-filtered)"))
    if a.out and len(trades):
        trades.to_csv(a.out, index=False)
        print(f"\nwrote {a.out}")


if __name__ == "__main__":
    main()
