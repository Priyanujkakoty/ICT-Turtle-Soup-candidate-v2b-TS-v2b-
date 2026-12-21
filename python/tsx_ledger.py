#!/usr/bin/env python3
"""Reconstruct historical execution for the 314 accepted top-5% signals.

Strategy decisions are frozen: entry level, stop level, exit level and exit
reason come from the research ledger and are not recomputed here. This script
only re-prices those decisions against real quotes.

Two fidelity tiers, never mixed silently:

  TICKS  2025-02-11 .. 2026-11-24  first real tick that crosses the frozen
                                   level, executable side (ask for a long
                                   entry, bid for a long exit)
  M1BARS 2024-01-01 .. 2025-02-11  level from the bar, spread from the
                                   crossing M1 bar, zero spreads replaced from
                                   the neighbouring hour and flagged

Output: tsx_ledger.csv, one row per accepted signal.
"""
from __future__ import annotations

import datetime as dt
import os

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

COMMON = (r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal"
          r"\Common\Files")
PAIRS = ("EURUSD", "AUDUSD", "GBPUSD")
POINT = 1e-5
PIP = 1e-4
COMMISSION = 7.0          # USD per lot round trip, frozen
CONTRACT = 100_000.0
BAR = dt.timedelta(minutes=15)
TICK_START = pd.Timestamp("2025-02-11 17:14:10")


def load_signals(sym: str) -> pd.DataFrame:
    d = pd.read_csv(f"{COMMON}\\ts_fwd_signals_{sym}.csv")
    d["signal_t"] = pd.to_datetime(d["signal_time"].astype(str),
                                   format="%Y.%m.%d %H:%M")
    return d.set_index("signal_t")


# The MT5 Python bridge converts the datetimes it is handed from local time to
# UTC, but the stored epochs are server wall clock. Passing a server timestamp
# therefore fetches a window offset by the machine's UTC offset. Measured here
# at -5.50 h, constant across winter and summer (machine clock is UTC+5:30, the
# terminal's server clock is EET/EEST, so the gap never moves with DST).
# Returned timestamps are already server clock and are used as-is.
LOCAL_OFFSET = dt.datetime.now() - dt.datetime.utcnow()


def api_time(t) -> dt.datetime:
    return (pd.Timestamp(t) + LOCAL_OFFSET).to_pydatetime()


def tick_window(sym: str, start: dt.datetime, end: dt.datetime) -> pd.DataFrame:
    r = mt5.copy_ticks_range(sym, api_time(start), api_time(end),
                             mt5.COPY_TICKS_INFO)
    if r is None or len(r) == 0:
        return pd.DataFrame(columns=["t", "bid", "ask"])
    d = pd.DataFrame(r)
    d["t"] = pd.to_datetime(d["time"], unit="s")
    # defensive: keep only the requested server window
    d = d[(d["t"] >= pd.Timestamp(start)) & (d["t"] < pd.Timestamp(end))]
    return d[["t", "bid", "ask"]].sort_values("t").reset_index(drop=True)


def first_cross_entry(d: pd.DataFrame, level: float, direction: int):
    """First tick that lifts the ask through a buy stop, or drops the bid
    through a sell stop. Returns the executable fill, or None."""
    if direction == 1:
        m = d[d["ask"] >= level]
        if m.empty:
            return None
        row = m.iloc[0]
        return row["t"], row["ask"], row["bid"], row["ask"] - row["bid"]
    m = d[d["bid"] <= level]
    if m.empty:
        return None
    row = m.iloc[0]
    return row["t"], row["bid"], row["bid"], row["ask"] - row["bid"]


def first_cross_exit(d: pd.DataFrame, level: float, direction: int, is_stop: bool):
    """First tick that reaches the frozen exit level on the executable side."""
    if direction == 1:
        m = d[d["bid"] <= level] if is_stop else d[d["bid"] >= level]
        if m.empty:
            return None
        row = m.iloc[0]
        return row["t"], row["bid"], row["ask"] - row["bid"]
    m = d[d["ask"] >= level] if is_stop else d[d["ask"] <= level]
    if m.empty:
        return None
    row = m.iloc[0]
    return row["t"], row["ask"], row["ask"] - row["bid"]


def m1_spread(sym: str, lo: dt.datetime, hi: dt.datetime) -> pd.DataFrame:
    r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M1, api_time(lo), api_time(hi))
    if r is None or len(r) == 0:
        return pd.DataFrame(columns=["t", "high", "low", "spread"])
    d = pd.DataFrame(r)
    d["t"] = pd.to_datetime(d["time"], unit="s")
    d = d[(d["t"] >= pd.Timestamp(lo)) & (d["t"] < pd.Timestamp(hi))]
    return d[["t", "high", "low", "spread"]].sort_values("t").reset_index(drop=True)


def nearest_spread(sym: str, when: dt.datetime, cache: dict) -> tuple[float, str]:
    """Nearest non-zero spread within two hours. Never silently fills a hole."""
    key = (sym, when.replace(minute=0, second=0))
    if key in cache:
        return cache[key]
    grads = m1_spread(sym, when - dt.timedelta(hours=2),
                      when + dt.timedelta(hours=2))
    if grads.empty:
        cache[key] = (np.nan, "missing")
        return cache[key]
    nz = grads[grads["spread"] > 0]
    if nz.empty:
        cache[key] = (np.nan, "missing")
        return cache[key]
    nz = nz.assign(d=(nz["t"] - pd.Timestamp(when)).abs())
    val = float(nz.sort_values("d").iloc[0]["spread"])
    cache[key] = (val, "nearest")
    return cache[key]


def bar_spread_at(d: pd.DataFrame, when: pd.Timestamp) -> tuple[float, str]:
    row = d[d["t"] == when]
    if row.empty:
        return np.nan, "missing"
    v = float(row.iloc[0]["spread"])
    return (v, "measured") if v > 0 else (np.nan, "zero")


_YEAR_MED: dict = {}


def fallback_spread(sym: str, year: int | None = None) -> float:
    """Last-resort spread when a minute has no usable neighbour. Flagged."""
    key = (sym, year)
    if key in _YEAR_MED:
        return _YEAR_MED[key]
    if year is None:
        raise ValueError("year required on first call")
    r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M1,
                             api_time(dt.datetime(year, 1, 1)),
                             api_time(dt.datetime(year + 1, 1, 1)))
    if r is None or len(r) == 0:
        _YEAR_MED[key] = np.nan
        return np.nan
    s = pd.Series(r["spread"]).astype(float)
    v = float(s[s > 0].median())
    _YEAR_MED[key] = v
    return v


def main() -> None:
    sel = pd.read_csv("ts_forward_selected.csv",
                      parse_dates=["entry_t", "exit_t"])
    sel = sel.sort_values(["sym", "entry_t"]).reset_index(drop=True)
    print(f"accepted signals: {len(sel)}")

    if not mt5.initialize():
        raise SystemExit(f"mt5 init failed: {mt5.last_error()}")

    cache: dict = {}
    rows = []
    for sym, g in sel.groupby("sym"):
        sig = load_signals(sym)
        for r in g.itertuples():
            key = pd.Timestamp(r.entry_t)
            if key not in sig.index:
                print(f"  MISSING SIGNAL ROW {sym} {key}")
                continue
            s = sig.loc[key]
            direction = 1 if r.dir == 1 else -1
            entry_level = float(s["entry_price"])
            sl_level = float(s["sl_price"])
            risk = abs(entry_level - sl_level)
            if risk <= 0:
                continue
            exit_level = entry_level + direction * float(r.gross) * risk
            is_stop = bool(r.is_stop)
            tier = "TICKS" if key >= TICK_START else "M1BARS"

            entry_t = entry_px = exit_t = exit_px = np.nan
            spread_in = spread_out = np.nan
            src_in = src_out = tier
            slip_in = slip_out = np.nan

            if tier == "TICKS":
                win_in = tick_window(sym, key.to_pydatetime(),
                                     (key + BAR).to_pydatetime())
                hit = first_cross_entry(win_in, entry_level, direction)
                if hit is None:
                    tier, src_in = "M1BARS", "tick_gap"
                else:
                    entry_t, entry_px, _, spread_in = hit
                    slip_in = ((entry_px - entry_level) if direction == 1
                               else (entry_level - entry_px))
                if tier == "TICKS":
                    xt = pd.Timestamp(r.exit_t)
                    win_out = tick_window(sym, xt.to_pydatetime(),
                                          (xt + BAR).to_pydatetime())
                    got = first_cross_exit(win_out, exit_level, direction,
                                           is_stop)
                    if got is None:
                        tier, src_out = "M1BARS", "tick_gap"
                    else:
                        exit_t, exit_px, spread_out = got
                        slip_out = ((exit_px - exit_level) if direction == 1
                                    else (exit_level - exit_px))

            if tier == "M1BARS":
                # Entry: locate the M1 bar inside the signal bar that crosses
                # the frozen level, then read that bar's spread.
                win = m1_spread(sym, key.to_pydatetime(),
                                (key + BAR).to_pydatetime())
                if win.empty:
                    rows.append(dict(sym=sym, entry_t=key, state="no_bars"))
                    continue
                crossed = (win[win["high"] >= entry_level] if direction == 1
                           else win[win["low"] <= entry_level])
                bt = crossed.iloc[0]["t"] if len(crossed) else win.iloc[0]["t"]
                sp, src = bar_spread_at(win, bt)
                if not np.isfinite(sp):
                    sp, src = nearest_spread(sym, bt.to_pydatetime(), cache)
                if not np.isfinite(sp):
                    sp, src = float(fallback_spread(sym, bt.year)), "annual_median"
                spread_in, src_in = sp * POINT, src
                entry_t = bt
                entry_px = (entry_level + sp * POINT if direction == 1
                            else entry_level)
                slip_in = 0.0

                xt = pd.Timestamp(r.exit_t)
                win = m1_spread(sym, xt.to_pydatetime(),
                                (xt + BAR).to_pydatetime())
                if win.empty:
                    rows.append(dict(sym=sym, entry_t=key, state="no_bars"))
                    continue
                if is_stop:
                    crossed = (win[win["low"] <= exit_level] if direction == 1
                               else win[win["high"] >= exit_level])
                else:
                    crossed = (win[win["high"] >= exit_level] if direction == 1
                               else win[win["low"] <= exit_level])
                bt = crossed.iloc[0]["t"] if len(crossed) else win.iloc[0]["t"]
                sp, src = bar_spread_at(win, bt)
                if not np.isfinite(sp):
                    sp, src = nearest_spread(sym, bt.to_pydatetime(), cache)
                if not np.isfinite(sp):
                    sp, src = float(fallback_spread(sym, bt.year)), "annual_median"
                spread_out, src_out = sp * POINT, src
                exit_t = bt
                exit_px = exit_level if direction == 1 else exit_level + sp * POINT
                slip_out = 0.0

            if not (np.isfinite(entry_px) and np.isfinite(exit_px)):
                rows.append(dict(sym=sym, entry_t=key, state="unresolved"))
                continue

            comm_r = (COMMISSION / CONTRACT) / risk
            gross_r = (direction * (exit_px - entry_px)) / risk
            rows.append(dict(
                sym=sym, tier=tier, direction="Long" if direction == 1 else "Short",
                signal_t=key, entry_t=entry_t, exit_t=exit_t,
                entry_level=entry_level, sl_level=sl_level,
                exit_level=exit_level, risk_price=risk, risk_pips=risk / PIP,
                entry_px=entry_px, exit_px=exit_px,
                spread_entry_pts=spread_in / POINT if np.isfinite(spread_in) else np.nan,
                spread_exit_pts=spread_out / POINT if np.isfinite(spread_out) else np.nan,
                slip_entry_pips=slip_in / PIP if np.isfinite(slip_in) else np.nan,
                slip_exit_pips=slip_out / PIP if np.isfinite(slip_out) else np.nan,
                price_src_entry=src_in, price_src_exit=src_out,
                exit_reason="SL" if is_stop else "TP",
                gross_r=gross_r, comm_r=comm_r, net_r=gross_r - comm_r,
                research_gross=float(r.gross), research_net=float(r.net),
                hold_min=(exit_t - entry_t).total_seconds() / 60.0,
                state="ok"))
        print(f"  {sym}: {len(g)} done")

    mt5.shutdown()
    out = pd.DataFrame(rows)
    out.to_csv("tsx_ledger.csv", index=False)
    ok = out[out["state"] == "ok"]
    print(f"\nwrote tsx_ledger.csv  rows={len(out)}  ok={len(ok)}")
    print(ok.groupby("tier").size().to_string())
    print(ok.groupby(["sym", "tier"]).size().to_string())
    print("\nnet_r by tier:")
    print(ok.groupby("tier")["net_r"].agg(["count", "mean", "std"]).round(4).to_string())


if __name__ == "__main__":
    main()
