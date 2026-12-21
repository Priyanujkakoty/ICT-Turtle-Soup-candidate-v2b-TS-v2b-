#!/usr/bin/env python3
"""Stage A - master dataset with REAL historical bid/ask spread per trade.

Rebuilds the full 2021-01-04 .. 2026-11-25 trade stream from the six EA exports,
attaches features known at entry, and prices every trade with the broker's own
M1 spread history (MqlRates.spread) instead of the 2025-26 proxy.

Cost model (round trip, expressed in price units):
    spread  = 0.5 * (spread_at_entry_bar + spread_at_exit_bar) * point
    slip    = 0.2 pip + (0.3 pip extra when the exit was a stop)
    comm    = 7.0 / 100000
No cost component uses information from after the exit bar.

Zero-spread M1 bars are treated as missing (the broker stores 0 when the value
was not recorded). Missing values fall back to a +-30 day rolling median of the
non-zero spreads for that symbol, then to the year median.
"""
from __future__ import annotations

import csv
import datetime as dt
import os

import numpy as np
import pandas as pd
import MetaTrader5 as mt5

COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
BARS = {
    "EURUSD": os.path.join(COMMON, "ts_bars_EURUSD_M15_full.csv"),
    "AUDUSD": os.path.join(COMMON, "ts_bars_AUDUSD_M15_full.csv"),
    "GBPUSD": os.path.join(COMMON, "ts_bars_GBPUSD_M15_full.csv"),
}
TRADES = [
    "ts_oos_EURUSD.csv", "ts_oos_AUDUSD.csv", "ts_oos_GBPUSD.csv",
    "ts_EURUSD_c5_sess.csv", "ts_AUDUSD_c5_all.csv", "ts_GBPUSD_c5r15_all.csv",
]

POINT = 0.00001
PIP = 0.0001
CONTRACT = 100_000.0
COMMISSION = 7.0
SLIP_PIPS = 0.2
SLIP_STOP_EXTRA_PIPS = 0.3
FMT = "%Y.%m.%d %H:%M"


def load_bars(sym):
    t, o, h, l, c = [], [], [], [], []
    with open(BARS[sym], newline="") as f:
        r = csv.reader(f)
        next(r)
        for row in r:
            t.append(dt.datetime.strptime(row[0], FMT))
            o.append(float(row[1]))
            h.append(float(row[2]))
            l.append(float(row[3]))
            c.append(float(row[4]))
    return t, np.array(o), np.array(h), np.array(l), np.array(c)


def load_spread(sym):
    """M1 spread history, server time, zero treated as missing."""
    if not mt5.initialize():
        raise RuntimeError(f"MT5 init failed: {mt5.last_error()}")
    mt5.symbol_select(sym, True)
    frames = []
    for yr in range(2020, 2027):
        r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M1,
                                 dt.datetime(yr, 1, 1), dt.datetime(yr + 1, 1, 1))
        if r is None or len(r) == 0:
            continue
        frames.append(pd.DataFrame({
            "t": pd.to_datetime(r["time"], unit="s"),
            "sp": r["spread"].astype(float),
        }))
    mt5.shutdown()
    df = pd.concat(frames, ignore_index=True).sort_values("t").reset_index(drop=True)
    df.loc[df["sp"] <= 0, "sp"] = np.nan
    # 30-day rolling median on the non-zero series, forward/back filled
    s = df.set_index("t")["sp"].resample("1D").median()
    s = s.fillna(s.rolling(61, center=True, min_periods=5).median())
    s = s.ffill().bfill()
    df["sp_filled"] = df["t"].dt.floor("D").map(s)
    year_med = df.groupby(df["t"].dt.year)["sp"].transform("median")
    df["sp_final"] = df["sp_filled"].fillna(year_med)
    df["sp_final"] = df["sp_final"].fillna(df["sp"].median())
    times = df["t"].to_numpy(dtype="datetime64[s]")
    vals = df["sp_final"].to_numpy(dtype=float)
    return (times, vals), df


def lookup_spread(sp, when):
    """Spread in points at the M1 bar containing `when` (server time)."""
    times, vals = sp
    k = np.searchsorted(times, np.datetime64(when.replace(tzinfo=None), "s"), side="right") - 1
    if k < 0:
        return float("nan")
    return float(vals[k])


def indicators(h, l, c):
    n = len(c)
    prev = np.concatenate(([c[0]], c[:-1]))
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    atr = np.full(n, np.nan)
    if n > 5:
        atr[4] = tr[:5].mean()
        for i in range(5, n):
            atr[i] = (atr[i - 1] * 4 + tr[i]) / 5
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy()
    return tr, atr, ema20


def main():
    print("loading bars ...")
    bars = {s: load_bars(s) for s in BARS}

    print("loading M1 spread history ...")
    spreads = {}
    for s in BARS:
        spreads[s] = load_spread(s)
        d = spreads[s][1]
        cov = d["sp"].notna().mean()
        print(f"  {s}: {len(d)} M1 bars, {100*cov:.1f}% non-zero spread, "
              f"median {d['sp'].median():.0f} pts")

    ind = {}
    idx = {}
    for s, (t, o, h, l, c) in bars.items():
        ind[s] = indicators(h, l, c)
        idx[s] = {x: i for i, x in enumerate(t)}

    rows = []
    for fname in TRADES:
        path = os.path.join(COMMON, fname)
        n_ok = n_skip = 0
        for r in csv.DictReader(open(path, newline="")):
            if not r["exit_price"] or not r["r_multiple"]:
                n_skip += 1
                continue
            sym = r["symbol"]
            t, o, h, l, c = bars[sym]
            tr, atr, ema20 = ind[sym]
            i = idx[sym].get(dt.datetime.strptime(r["entry_time"], FMT))
            if i is None or i < 200:
                n_skip += 1
                continue
            j = i - 1
            a = atr[j]
            if not np.isfinite(a) or a <= 0:
                n_skip += 1
                continue

            et = dt.datetime.strptime(r["entry_time"], FMT)
            xt = dt.datetime.strptime(r["exit_time"], FMT)
            entry = float(r["entry_price"])
            sl = float(r["sl_price"])
            risk = abs(entry - sl)
            if risk <= 0:
                n_skip += 1
                continue

            sp = spreads[sym][0]
            se = lookup_spread(sp, et)
            sx = lookup_spread(sp, xt)
            if not np.isfinite(se) or not np.isfinite(sx):
                n_skip += 1
                continue

            is_stop = r["exit_reason"] == "SL"
            cost_px = (0.5 * (se + sx) * POINT
                       + (SLIP_PIPS + (SLIP_STOP_EXTRA_PIPS if is_stop else 0.0)) * PIP
                       + COMMISSION / CONTRACT)
            # entry-time estimate only: no exit spread, no stop branch.
            # anything that touches `is_stop` or `sx` here is a label leak.
            cost_est_px = se * POINT + SLIP_PIPS * PIP + COMMISSION / CONTRACT

            win = slice(max(0, j - 499), j + 1)
            aw = atr[win]
            aw = aw[np.isfinite(aw)]
            pctile = float((aw < a).mean()) if len(aw) > 30 else 0.5
            rng = h[j] - l[j]
            gross = float(r["r_multiple"])

            rows.append({
                "sym": sym,
                "entry_t": et,
                "exit_t": xt,
                "dir": 1 if r["direction"] == "Long" else 0,
                "sweep": 1 if r["sweep_side"] == "Buyside" else 0,
                "atr_pct": a / entry,
                "risk_atr": risk / a,
                "risk_pct": risk / entry,
                "dist_hi": (float(r["last_hour_high"]) - entry) / risk,
                "dist_lo": (entry - float(r["last_hour_low"])) / risk,
                "hour": et.hour,
                "dow": et.weekday(),
                "bars_since_sweep": (et - dt.datetime.strptime(r["sweep_time"], FMT)).total_seconds() / 900.0,
                "atr_ratio": a / (np.nanmean(atr[max(0, j - 99):j + 1]) or a),
                "atr_pctile": pctile,
                "close_pos": (c[j] - l[j]) / rng if rng > 0 else 0.5,
                "bar_range_atr": rng / a,
                "ret20": (entry - c[j - 20]) / a,
                "ret100": (entry - c[j - 100]) / a,
                "ema_dist": (entry - ema20[j]) / a,
                "spread_entry": se,
                "spread_exit": sx,
                "cost_px": cost_px,
                "cost_r": cost_est_px / risk,
                "gross": gross,
                "net": gross - cost_px / risk,
                "is_stop": 1 if is_stop else 0,
                "gross_pips": float(r["pips"]),
            })
            n_ok += 1
        print(f"  {fname}: {n_ok} trades, {n_skip} skipped")

    df = pd.DataFrame(rows).sort_values(["entry_t", "sym"]).reset_index(drop=True)

    # online state, strictly prior trades, chronological, per pair.
    # The previous version accumulated `prev` across all three symbols and
    # counted every negative result instead of the trailing run, which turned
    # loss_streak into a monotone time proxy (max 6608, mean 1659) rather than
    # a streak. The EA implements the pair-local trailing streak, so the two
    # must agree or the frozen model is being fed a different feature.
    for col in ("loss_streak", "roll20"):
        df[col] = 0.0
    for _, g in df.groupby("sym", sort=False):
        prev: list[float] = []
        for i in g.index:
            if prev:
                streak = 0
                for x in reversed(prev):
                    if x < 0.0:
                        streak += 1
                    else:
                        break
                df.at[i, "loss_streak"] = float(streak)
                df.at[i, "roll20"] = float(np.mean(prev[-20:]))
            prev.append(float(df.at[i, "net"]))

    df["year"] = df["entry_t"].dt.year
    df.to_csv("ts_master.csv", index=False)
    print(f"\ntotal {len(df)} trades  {df['entry_t'].min()} .. {df['entry_t'].max()}")
    print(df.groupby("year").agg(n=("net", "size"), grossEV=("gross", "mean"),
                                 costR=("cost_r", "mean"), netEV=("net", "mean"),
                                 spread=("spread_entry", "mean")).round(4).to_string())


if __name__ == "__main__":
    main()
