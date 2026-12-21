#!/usr/bin/env python3
"""Reconstruct executable P&L for an arbitrary selected-signal set.

Same pricing rules as tsx_ledger.py, same helpers imported from it so there is
one implementation and no drift:

    long    enter at ask through the level, exit at bid through the level
    short   enter at bid through the level, exit at ask through the level
    R       |entry_level - sl_level|, frozen
    spread  enters through the executable side only, never subtracted again

Tiers: TICKS where tick history exists (2025-02-11 onward), M1BARS before it.

Usage:
    python ms_rebuild.py <selection.csv> <output.csv>

The input needs: sym, entry_t (signal bar time), exit_t, dir, gross, is_stop.
Optionally entry_price/sl_price; otherwise the level is recovered from the
signal ledger ts_fwd_signals_<SYM>.csv.
"""
from __future__ import annotations

import sys

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

import tsx_ledger as TL

BAR = TL.BAR
TICK_START = TL.TICK_START
POINT = TL.POINT
PIP = TL.PIP
COMMISSION = TL.COMMISSION
CONTRACT = TL.CONTRACT
COMMON = TL.COMMON


def levels(sym: str, sig: pd.DataFrame) -> pd.DataFrame:
    """Merge frozen entry/stop levels.

    The forward signal ledger covers 2024 onward. For earlier blocks the levels
    come from the locked-config replay files, which carry entry_price and
    sl_price per row. Pre-joined columns are always kept."""
    if "entry_price" in sig.columns and "sl_price" in sig.columns:
        return sig
    raw = pd.read_csv(f"{COMMON}\\ts_fwd_signals_{sym}.csv")
    raw["t"] = pd.to_datetime(raw["signal_time"].astype(str), format="%Y.%m.%d %H:%M")
    keep = raw[["t", "entry_price", "sl_price"]].drop_duplicates("t")
    return sig.merge(keep, left_on="entry_t", right_on="t", how="left").drop(columns="t")


def reconstruct(sel: pd.DataFrame) -> pd.DataFrame:
    cache: dict = {}
    out = []
    for sym, g in sel.groupby("sym"):
        g = levels(sym, g.copy())
        miss = int(g["entry_price"].isna().sum())
        if miss:
            print(f"  {sym}: {miss} rows without a frozen level, dropped")
            g = g[g["entry_price"].notna()]
        for r in g.itertuples():
            key = pd.Timestamp(r.entry_t)
            direction = 1 if r.dir == 1 else -1
            entry_level = float(r.entry_price)
            sl_level = float(r.sl_price)
            risk = abs(entry_level - sl_level)
            if risk <= 0:
                continue
            exit_level = entry_level + direction * float(r.gross) * risk
            is_stop = bool(r.is_stop)
            tier = "TICKS" if key >= TICK_START else "M1BARS"

            entry_t = entry_px = exit_t = exit_px = np.nan
            slip_in = slip_out = np.nan
            src_in = src_out = tier

            if tier == "TICKS":
                w = TL.tick_window(sym, key.to_pydatetime(),
                                   (key + BAR).to_pydatetime())
                hit = TL.first_cross_entry(w, entry_level, direction)
                if hit is None:
                    tier, src_in = "M1BARS", "tick_gap"
                else:
                    entry_t, entry_px, _, _ = hit
                    slip_in = ((entry_px - entry_level) if direction == 1
                               else (entry_level - entry_px))
                if tier == "TICKS":
                    xt = pd.Timestamp(r.exit_t)
                    got = TL.first_cross_exit(
                        TL.tick_window(sym, xt.to_pydatetime(),
                                       (xt + BAR).to_pydatetime()),
                        exit_level, direction, is_stop)
                    if got is None:
                        tier, src_out = "M1BARS", "tick_gap"
                    else:
                        exit_t, exit_px, _ = got
                        slip_out = ((exit_px - exit_level) if direction == 1
                                    else (exit_level - exit_px))

            if tier == "M1BARS":
                w = TL.m1_spread(sym, key.to_pydatetime(),
                                 (key + BAR).to_pydatetime())
                if w.empty:
                    out.append(dict(sym=sym, entry_t=key, state="no_bars"))
                    continue
                cr = (w[w["high"] >= entry_level] if direction == 1
                      else w[w["low"] <= entry_level])
                bt = cr.iloc[0]["t"] if len(cr) else w.iloc[0]["t"]
                sp, src = TL.bar_spread_at(w, bt)
                if not np.isfinite(sp):
                    sp, src = TL.nearest_spread(sym, bt.to_pydatetime(), cache)
                if not np.isfinite(sp):
                    sp, src = float(TL.fallback_spread(sym, bt.year)), "annual_median"
                entry_t = bt
                entry_px = entry_level + sp * POINT if direction == 1 else entry_level
                slip_in = 0.0

                xt = pd.Timestamp(r.exit_t)
                w = TL.m1_spread(sym, xt.to_pydatetime(),
                                 (xt + BAR).to_pydatetime())
                if w.empty:
                    out.append(dict(sym=sym, entry_t=key, state="no_bars"))
                    continue
                if is_stop:
                    cr = (w[w["low"] <= exit_level] if direction == 1
                          else w[w["high"] >= exit_level])
                else:
                    cr = (w[w["high"] >= exit_level] if direction == 1
                          else w[w["low"] <= exit_level])
                bt = cr.iloc[0]["t"] if len(cr) else w.iloc[0]["t"]
                sp, src = TL.bar_spread_at(w, bt)
                if not np.isfinite(sp):
                    sp, src = TL.nearest_spread(sym, bt.to_pydatetime(), cache)
                if not np.isfinite(sp):
                    sp, src = float(TL.fallback_spread(sym, bt.year)), "annual_median"
                exit_t = bt
                exit_px = exit_level if direction == 1 else exit_level + sp * POINT
                slip_out = 0.0

            if not (np.isfinite(entry_px) and np.isfinite(exit_px)):
                out.append(dict(sym=sym, entry_t=key, state="unresolved"))
                continue

            comm_r = (COMMISSION / CONTRACT) / risk
            gross_r = (direction * (exit_px - entry_px)) / risk
            out.append(dict(
                sym=sym, tier=tier, dir=r.dir,
                signal_t=key, entry_t=entry_t, exit_t=exit_t,
                entry_level=entry_level, sl_level=sl_level,
                exit_level=exit_level, risk_price=risk,
                risk_pips=risk / PIP,
                entry_px=entry_px, exit_px=exit_px,
                slip_entry_pips=slip_in / PIP if np.isfinite(slip_in) else np.nan,
                slip_exit_pips=slip_out / PIP if np.isfinite(slip_out) else np.nan,
                price_src_entry=src_in, price_src_exit=src_out,
                exit_reason="SL" if is_stop else "TP",
                gross_r=gross_r, comm_r=comm_r, net_r=gross_r - comm_r,
                research_gross=float(r.gross),
                research_net=float(r.net) if hasattr(r, "net") else np.nan,
                p=float(getattr(r, "p", np.nan)),
                state="ok"))
        print(f"  {sym}: {len(g)} done")
    return pd.DataFrame(out)


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    sel = pd.read_csv(src, parse_dates=["entry_t", "exit_t"])
    print(f"{src}: {len(sel)} rows")
    # Account 9000 on the registered install currently fails authorisation
    # ("Invalid account"), so the portable copy - same broker, same server,
    # same tick depth - is tried first and explicitly.
    ok = False
    for path in (r"C:\MT5TS\terminal64.exe",
                 r"C:\Program Files\MetaTrader 5\terminal64.exe"):
        ok = mt5.initialize(path)
        if ok:
            a = mt5.account_info()
            print(f"attached to {path}  account {a.login if a else None}")
            break
    if not ok:
        ok = mt5.initialize()
        if ok:
            print("attached to registered install")
    if not ok:
        raise SystemExit(f"mt5 init failed: {mt5.last_error()}")
    out = reconstruct(sel)
    mt5.shutdown()
    out.to_csv(dst, index=False)
    ok = out[out.state == "ok"]
    print(f"\n{dst}: rows {len(out)}  ok {len(ok)}")
    print(ok.groupby("tier").size().to_string())
    print(f"netEV {ok.net_r.mean():+.4f}R  total {ok.net_r.sum():+.2f}R  "
          f"n {len(ok)}")


if __name__ == "__main__":
    main()
