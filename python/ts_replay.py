#!/usr/bin/env python3
"""Replay the Pine v5 ICT Turtle Soup state machine on an MT5 bar dump.

This is an independent second implementation of the Pine source, used to
prove the MQL5 port trade-for-trade. It streams the bar dump with a deque
of maxlen = max(htf_bars, mss+1, atr_len+1), so memory stays O(1) no matter
how many years the dump covers.

Usage:
    python ts_replay.py <bars.csv> <trades.csv> [--start "2022.05.30 00:00"]
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import deque

N_HTF = 4          # 60 min / 15 min
N_MSS = 10
ATR_LEN = 5
BREAKOUT = "wick"
ENTRY = "classic"
TPSL = "dynamic"
RISK_MULT = 3.5
RR = 0.9
TP_PCT = 0.3
SL_PCT = 0.4
MAX_TP_LAST_HOUR = False


def diff_pct(v1: float, v2: float) -> float:
    return (abs(v1 - v2) / v2) * 100.0


class Ts:
    __slots__ = ("state", "start", "last_hour_time", "last_hour_high",
                 "last_hour_low", "sweep_side", "sweep_start", "sweep_end",
                 "sweep_price", "dir", "entry_time", "entry_price",
                 "entry_atr", "sl", "tp", "has_exit", "accounted",
                 "exit_time", "exit_price", "exit_reason")

    def __init__(self, start, last_hour_time, hi, lo):
        self.state = "waiting"
        self.start = start
        self.last_hour_time = last_hour_time
        self.last_hour_high = hi
        self.last_hour_low = lo
        self.sweep_side = "none"
        self.sweep_start = ""
        self.sweep_end = ""
        self.sweep_price = 0.0
        self.dir = "none"
        self.entry_time = ""
        self.entry_price = 0.0
        self.entry_atr = 0.0
        self.sl = 0.0
        self.tp = 0.0
        self.has_exit = False
        self.accounted = False
        self.exit_time = ""
        self.exit_price = 0.0
        self.exit_reason = ""


def replay(path: str, start_time: str, breakout: str = "wick",
           entry: str = "classic", tpsl: str = "dynamic", risk_mult: float = 3.5,
           rr: float = 0.9, tp_pct: float = 0.3, sl_pct: float = 0.4,
           max_tp_last_hour: bool = False):
    maxlen = max(N_HTF, N_MSS + 1, ATR_LEN + 1)
    bars = deque(maxlen=maxlen)
    atr = None
    tr_seed = []
    prev_close = None
    ts = None
    high_breaks = 0
    low_breaks = 0
    wins = 0
    losses = 0
    total_pct = 0.0
    trades = []

    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        assert header[:5] == ["time", "open", "high", "low", "close"], header

        for row in r:
            t, o, h, l, c = row[0], float(row[1]), float(row[2]), float(row[3]), float(row[4])

            tr = h - l
            if prev_close is not None:
                tr = max(tr, abs(h - prev_close), abs(l - prev_close))
            if atr is None:
                tr_seed.append(tr)
                if len(tr_seed) == ATR_LEN:
                    atr = sum(tr_seed) / ATR_LEN
            else:
                atr = (atr * (ATR_LEN - 1) + tr) / ATR_LEN
            prev_close = c
            bars.append((t, o, h, l, c))

            if t < start_time:
                continue
            if len(bars) < maxlen or atr is None:
                continue

            hi12 = max(b[2] for b in list(bars)[-N_HTF:])
            lo12 = min(b[3] for b in list(bars)[-N_HTF:])
            hi_mss = max(b[2] for b in list(bars)[-N_MSS:])
            lo_mss = min(b[3] for b in list(bars)[-N_MSS:])
            prev = list(bars)[-N_MSS - 1:-1]
            hi_mss_prev = max(b[2] for b in prev)
            lo_mss_prev = min(b[3] for b in prev)
            last_hour_time = list(bars)[-N_HTF - 1][0] if len(bars) > N_HTF else ""

            # 1. create
            create_new = True
            if ts is not None and not ts.has_exit:
                create_new = False
            if create_new:
                ts = Ts(t, last_hour_time, hi12, lo12)

            # 2. sweep and execution
            if ts is not None:
                if ts.state == "waiting" and t > ts.start:
                    brk_low = c if breakout == "close" else l
                    brk_high = c if breakout == "close" else h
                    if brk_low < ts.last_hour_low:
                        ts.sweep_side = "sellside"
                        ts.sweep_start = ts.last_hour_time
                        ts.sweep_end = t
                        ts.sweep_price = ts.last_hour_low
                        if entry == "classic" or high_breaks > low_breaks:
                            ts.dir = "long"
                        else:
                            ts.dir = "short"
                        ts.state = "waiting_exec"
                    elif brk_high > ts.last_hour_high:
                        ts.sweep_side = "buyside"
                        ts.sweep_start = ts.last_hour_time
                        ts.sweep_end = t
                        ts.sweep_price = ts.last_hour_high
                        if entry == "classic" or high_breaks <= low_breaks:
                            ts.dir = "short"
                        else:
                            ts.dir = "long"
                        ts.state = "waiting_exec"

                if ts.state == "waiting_exec" and t > ts.sweep_end:
                    if ts.dir == "short":
                        trig = c if breakout == "close" else l
                        if trig < lo_mss_prev:
                            px = c if breakout == "close" else lo_mss_prev
                            ts.entry_time = t
                            ts.entry_price = px
                            ts.entry_atr = atr
                            ts.state = "entry"
                            if tpsl == "fixed":
                                ts.sl = px * (1.0 + sl_pct / 100.0)
                                ts.tp = px * (1.0 - tp_pct / 100.0)
                            else:
                                ts.sl = hi_mss + atr * risk_mult
                                ts.tp = px - abs(px - ts.sl) * rr
                    elif ts.dir == "long":
                        trig = c if breakout == "close" else h
                        if trig > hi_mss_prev:
                            px = c if breakout == "close" else hi_mss_prev
                            ts.entry_time = t
                            ts.entry_price = px
                            ts.entry_atr = atr
                            ts.state = "entry"
                            if tpsl == "fixed":
                                ts.sl = px * (1.0 - sl_pct / 100.0)
                                ts.tp = px * (1.0 + tp_pct / 100.0)
                            else:
                                ts.sl = lo_mss - atr * risk_mult
                                ts.tp = px + abs(px - ts.sl) * rr

            # 3. exit, TP ifs then SL ifs, SL overwrites on a both-touched bar
            if ts is not None and ts.state == "entry":
                e = ts.entry_price

                def reg(reason, px, when):
                    nonlocal high_breaks, low_breaks
                    ts.exit_reason = reason
                    ts.exit_price = px
                    ts.exit_time = when
                    ts.has_exit = True
                    ts.state = "done"
                    if reason == "TP":
                        if ts.dir == "long":
                            high_breaks += 1
                        else:
                            low_breaks += 1
                    else:
                        if ts.dir == "long":
                            high_breaks -= 1
                        else:
                            low_breaks -= 1

                if tpsl == "fixed":
                    if ts.dir == "long" and ((h / e) - 1.0) * 100.0 >= tp_pct:
                        reg("TP", e * (1.0 + tp_pct / 100.0), t)
                    if ts.dir == "short" and ((l / e) - 1.0) * 100.0 <= -tp_pct:
                        reg("TP", e * (1.0 - tp_pct / 100.0), t)
                    if ts.dir == "long" and ((l / e) - 1.0) * 100.0 <= -sl_pct:
                        reg("SL", e * (1.0 - sl_pct / 100.0), t)
                    if ts.dir == "short" and ((h / e) - 1.0) * 100.0 >= sl_pct:
                        reg("SL", e * (1.0 + sl_pct / 100.0), t)
                else:
                    if ts.dir == "long" and ((max_tp_last_hour and h >= ts.last_hour_high) or h >= ts.tp):
                        a = max(ts.last_hour_high, ts.tp)
                        b = min(ts.last_hour_high, ts.tp)
                        reg("TP", a if h >= a else b, t)
                    if ts.dir == "short" and ((max_tp_last_hour and l <= ts.last_hour_low) or l <= ts.tp):
                        a = min(ts.last_hour_low, ts.tp)
                        b = max(ts.last_hour_low, ts.tp)
                        reg("TP", a if l <= a else b, t)
                    if ts.dir == "long" and l <= ts.sl:
                        reg("SL", ts.sl, t)
                    if ts.dir == "short" and h >= ts.sl:
                        reg("SL", ts.sl, t)

            # 4. account once, Pine dashboard formula
            if ts is not None and ts.has_exit and not ts.accounted:
                ts.accounted = True
                success = ((ts.dir == "long" and ts.exit_price > ts.entry_price) or
                           (ts.dir == "short" and ts.exit_price < ts.entry_price))
                pct = abs(diff_pct(ts.entry_price, ts.exit_price))
                if success:
                    wins += 1
                    total_pct += pct
                else:
                    losses += 1
                    total_pct -= pct
                trades.append(ts)

    open_trade = None
    if ts is not None and ts.state == "entry" and not ts.has_exit:
        open_trade = ts

    return trades, open_trade, wins, losses, total_pct


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("bars")
    ap.add_argument("trades", nargs="?", default=None)
    ap.add_argument("--start", default="2022.05.30 00:00")
    ap.add_argument("--breakout", default="wick", choices=["wick", "close"])
    ap.add_argument("--entry", default="classic", choices=["classic", "adaptive"])
    ap.add_argument("--tpsl", default="dynamic", choices=["dynamic", "fixed"])
    ap.add_argument("--risk", type=float, default=3.5)
    ap.add_argument("--rr", type=float, default=0.9)
    ap.add_argument("--tp", type=float, default=0.3)
    ap.add_argument("--sl", type=float, default=0.4)
    ap.add_argument("--max-tp-last-hour", action="store_true")
    args = ap.parse_args()

    trades, open_trade, wins, losses, total_pct = replay(
        args.bars, args.start, breakout=args.breakout, entry=args.entry,
        tpsl=args.tpsl, risk_mult=args.risk, rr=args.rr, tp_pct=args.tp,
        sl_pct=args.sl, max_tp_last_hour=args.max_tp_last_hour)
    total = wins + losses
    print(f"entries={total + (1 if open_trade else 0)} wins={wins} losses={losses + (1 if open_trade else 0)} "
          f"winrate={100.0 * wins / (total + (1 if open_trade else 0)):.2f}% "
          f"avg={total_pct / (total + (1 if open_trade else 0)):.4f}% total={total_pct:.4f}%")

    if args.trades:
        rows = []
        for ts in trades:
            sign = 1.0 if ts.dir == "long" else -1.0
            risk = abs(ts.entry_price - ts.sl)
            r = (ts.exit_price - ts.entry_price) * sign / risk if risk else 0.0
            rows.append([ts.entry_time, ts.dir, f"{ts.entry_price:.5f}", f"{ts.sl:.5f}",
                         f"{ts.tp:.5f}", ts.exit_time, f"{ts.exit_price:.5f}",
                         ts.exit_reason, f"{r:.4f}"])
        if open_trade is not None:
            rows.append([open_trade.entry_time, open_trade.dir, f"{open_trade.entry_price:.5f}",
                         f"{open_trade.sl:.5f}", f"{open_trade.tp:.5f}", "", "", "OPEN", ""])
        with open(args.trades, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["entry_time", "direction", "entry_price", "sl", "tp",
                        "exit_time", "exit_price", "reason", "r"])
            w.writerows(rows)
        print(f"wrote {len(rows)} rows to {args.trades}")


if __name__ == "__main__":
    main()
