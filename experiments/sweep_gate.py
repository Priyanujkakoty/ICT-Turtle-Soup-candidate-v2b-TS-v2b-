#!/usr/bin/env python3
"""Gate sweep for ICT Turtle Soup candidate v2b — no MT5 needed.

Two modes:

  default (forward ledger)
      Sweeps threshold x min-stop x spread-multiplier over the frozen
      forward-test ledger (data/ledger/ms_led_fwd.csv, 314 signals with
      model probability p, stop distance and executable net R). Entry
      spread is merged from data/ledger/ms_arm_v2b.csv where available
      (304/314 rows); rows without a spread are reported, not hidden.

  --cadence
      Scores data/ts_master.csv (13,158 research signals, 2021-2026) with
      the frozen model and reports threshold-only acceptance counts and
      inter-trade gaps by year. IN-SAMPLE: the model was trained on this
      table, so probabilities are optimistic. Use for cadence (how often
      a threshold fires), never for edge claims.

Examples:
    python experiments/sweep_gate.py
    python experiments/sweep_gate.py --thresholds 0.60,0.6471,0.6783854775,0.72
    python experiments/sweep_gate.py --cadence
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

FROZEN_THR = 0.6783854774715383
LIVE_THR = 0.6471


def forward_sweep(thresholds, min_stops, spread_mults):
    led = pd.read_csv(os.path.join(ROOT, "data", "ledger", "ms_led_fwd.csv"))
    led = led[led.state == "ok"].copy()
    led["signal_t"] = pd.to_datetime(led.signal_t)
    arm = pd.read_csv(os.path.join(ROOT, "data", "ledger", "ms_arm_v2b.csv"),
                      usecols=["sym", "signal_t", "spread_pips"])
    arm["signal_t"] = pd.to_datetime(arm.signal_t)
    df = led.merge(arm, on=["sym", "signal_t"], how="left")
    have_spread = df.spread_pips.notna().mean()
    print(f"forward ledger: {len(df)} signals, spread known for "
          f"{have_spread:.1%} (spread gate applies only where known; "
          f"unknown rows pass the spread term)")
    print(f"ledger pre-selection: p >= {df.p.min():.4f} at build time. "
          f"thr=0 rows reproduce the archived arms exactly; thr>0 rows\n"
          f"are additional cuts on top of that pre-selection.\n")

    rows = []
    for thr in thresholds:
        for ms in min_stops:
            for sm in spread_mults:
                sel = (df.p >= thr) & (df.risk_pips >= ms)
                if sm > 0:
                    sel &= (df.risk_pips >= sm * df.spread_pips).fillna(True)
                sub = df[sel]
                tag = ""
                if thr == 0.0 and ms == 2.0 and sm == 2.0:
                    tag = " <- archived v2b arm (304 rows)"
                if thr == FROZEN_THR and ms == 2.0 and sm == 2.0:
                    tag = " <- frozen thr extra cut"
                if thr == LIVE_THR and ms == 2.0 and sm == 2.0:
                    tag = " <- live VPS thr extra cut"
                rows.append((thr, ms, sm, len(sub),
                             sub.net_r.mean() if len(sub) else np.nan,
                             sub.net_r.sum() if len(sub) else 0.0, tag))
    print(f"{'thr':>10} {'minstop':>8} {'xspread':>8} {'n':>5} "
          f"{'EV':>8} {'totalR':>9}")
    for thr, ms, sm, n, ev, tot, tag in rows:
        print(f"{thr:>10.6f} {ms:>8.1f} {sm:>8.1f} {n:>5d} "
              f"{ev:>+8.4f} {tot:>+9.2f}{tag}")
    return df


def cadence(thresholds):
    from ts_parity import load_model, score  # noqa: PLC0415

    trees, thr_file, shift, order = load_model(
        os.path.join(ROOT, "model", "ts_model.txt"))
    feats = order.split(",")
    df = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"),
                     parse_dates=["entry_t"])
    df["p"] = [score(trees, shift, list(map(float, r)))[0]
               for r in df[feats].to_numpy()]
    print(f"scored {len(df)} rows, model threshold in file = {thr_file:.10f}")
    print("IN-SAMPLE caveat: model trained on this table. Cadence only.\n")
    for thr in thresholds:
        print(f"--- threshold {thr:.6f} ---")
        for year, sub in df.groupby(df.entry_t.dt.year):
            acc = sub[sub.p >= thr].sort_values("entry_t")
            span_d = max((sub.entry_t.max() - sub.entry_t.min()).days, 1)
            gaps = (np.diff(acc.entry_t.to_numpy())
                    / np.timedelta64(1, "D")) if len(acc) > 1 else np.array([])
            g = (f"gap p50 {np.median(gaps):.1f}d p90 "
                 f"{np.percentile(gaps, 90):.1f}d max {gaps.max():.1f}d"
                 if len(gaps) else "no gaps")
            print(f"  {year}: {len(acc):4d} accepted / {len(sub):4d} "
                  f"signals = {len(acc) / (span_d / 7):.2f}/wk  {g}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--thresholds", default=f"0,{LIVE_THR},{FROZEN_THR}",
                    help="comma list (default: 0=archive arms, live, frozen)")
    ap.add_argument("--min-stops", default="0,2.0,3.0")
    ap.add_argument("--spread-mults", default="0,2.0")
    ap.add_argument("--cadence", action="store_true",
                    help="score ts_master.csv; threshold-only cadence (in-sample)")
    a = ap.parse_args()
    thrs = [float(x) for x in a.thresholds.split(",") if x.strip()]
    if a.cadence:
        cadence(thrs)
    else:
        forward_sweep(thrs,
                      [float(x) for x in a.min_stops.split(",")],
                      [float(x) for x in a.spread_mults.split(",")])


if __name__ == "__main__":
    main()
