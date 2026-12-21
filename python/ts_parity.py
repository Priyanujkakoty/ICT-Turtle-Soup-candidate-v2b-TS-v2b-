#!/usr/bin/env python3
"""Parity check: does the EA reproduce the Python feature vector and score?

Reads ts_fwd_signals.csv (EA output) and ts_master.csv (Python output), then:
  1. re-scores the EA's own logged features with the exported tree ensemble
     and compares to the probability the EA logged  -> isolates the evaluator
  2. matches signals to research trades by symbol+time and compares each
     feature -> isolates the feature builder
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

FEATS = ["dir", "sweep", "atr_pct", "risk_atr", "risk_pct", "dist_hi", "dist_lo",
         "hour", "dow", "bars_since_sweep", "atr_ratio", "atr_pctile", "close_pos",
         "bar_range_atr", "ret20", "ret100", "ema_dist", "cost_r", "loss_streak", "roll20"]


def load_model(path="ts_model.txt"):
    trees, thr, shift, order = [], 0.5, 0.0, ""
    with open(path) as f:
        lines = f.read().splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln.startswith("THRESHOLD "):
            thr = float(ln.split()[1])
        elif ln.startswith("LOGIT_SHIFT "):
            shift = float(ln.split()[1])
        elif ln.startswith("FEATURE_ORDER "):
            order = ln.split(" ", 1)[1]
        elif ln.startswith("TREE "):
            n = int(ln.split()[1])
            nodes = []
            for k in range(n):
                p = lines[i + 1 + k].split(",")
                nodes.append((int(p[0]), float(p[1]), int(p[2]), int(p[3]), float(p[4])))
            trees.append(nodes)
            i += n
        i += 1
    return trees, thr, shift, order


def score(trees, shift, x):
    s = 0.0
    for nodes in trees:
        j = 0
        while nodes[j][0] >= 0:
            f, t, l, r, _ = nodes[j]
            j = l if x[f] <= t else r
        s += nodes[j][4]
    z = max(-40.0, min(40.0, s + shift))
    return 1.0 / (1.0 + np.exp(-z)), s


def main():
    trees, thr, shift, order = load_model()
    print(f"model: {len(trees)} trees, threshold {thr:.6f}, order '{order[:40]}...'")

    sym = sys.argv[1] if len(sys.argv) > 1 else "GBPUSD"
    path = (r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal"
            rf"\Common\Files\ts_fwd_signals_{sym}.csv")
    ea = pd.read_csv(path)
    ea = ea[ea["symbol"] == sym]
    print(f"EA signals: {len(ea)}")

    ea["_t"] = pd.to_datetime(ea["signal_time"], format="%Y.%m.%d %H:%M")
    ea["dirf"] = (ea["direction"] == "Long").astype(float)
    ea["sweepf"] = (ea["sweep_side"] == "Buyside").astype(float)

    # ---------- 1. re-score the EA's own features ----------
    print("\n=== 1. re-scoring the EA's logged features with the exported trees ===")
    diffs = []
    for r in ea.itertuples():
        x = [r.dirf, r.sweepf, r.atr_pct, r.risk_atr, r.risk_pct, r.dist_hi, r.dist_lo,
             r.hour, r.dow, r.bars_since_sweep, r.atr_ratio, r.atr_pctile, r.close_pos,
             r.bar_range_atr, r.ret20, r.ret100, r.ema_dist, r.cost_r,
             r.loss_streak, r.roll20]
        p, raw = score(trees, shift, x)
        diffs.append(abs(p - r.prob))
    diffs = np.array(diffs)
    print(f"  max |python_rescore - ea_prob| = {diffs.max():.3e}")
    print(f"  median                          = {np.median(diffs):.3e}")
    if diffs.max() > 1e-4:
        print("  -> EVALUATOR MISMATCH: the MQL5 tree walk disagrees with the export")
    else:
        print("  -> evaluator agrees; the discrepancy is upstream in the features")

    # ---------- 2. feature parity against the research table ----------
    print("\n=== 2. feature parity against ts_master.csv ===")
    m = pd.read_csv("ts_master.csv", parse_dates=["entry_t"])
    m["key"] = m["sym"] + "|" + m["entry_t"].dt.strftime("%Y.%m.%d %H:%M")
    ea["key"] = ea["symbol"] + "|" + ea["_t"].dt.strftime("%Y.%m.%d %H:%M")
    j = ea.merge(m[["key"] + FEATS + ["gross", "net"]],
                 on="key", how="inner", suffixes=("_ea", "_py"))
    print(f"  matched {len(j)} of {len(ea)} EA signals to research trades")
    for c in ("dir_ea", "sweep_ea"):
        if c in j.columns:
            j = j.drop(columns=[c])

    if len(j) == 0:
        print("  no matches, dumping a few keys from each side")
        print("  EA :", ea["key"].head(3).tolist())
        print("  PY :", m["key"].head(3).tolist())
        return

    print(f"  {'feature':<18}{'mean abs err':>14}{'max abs err':>14}{'corr':>8}")
    worst = []
    for f in FEATS:
        ca, cb = f + "_ea", f + "_py"
        if ca not in j.columns:
            print(f"  {f:<18}{'(ea side only)':>36}")
            continue
        a, b = j[ca].to_numpy(float), j[cb].to_numpy(float)
        err = np.abs(a - b)
        c = np.corrcoef(a, b)[0, 1] if a.std() > 0 and b.std() > 0 else 1.0
        print(f"  {f:<18}{err.mean():>14.6f}{err.max():>14.6f}{c:>8.3f}")
        worst.append((err.mean(), f))
    worst.sort(reverse=True)
    print(f"\n  worst three: {[w[1] for w in worst[:3]]}")

    print(f"\n  EA prob: mean {ea['prob'].mean():.4f}  "
          f"q50 {ea['prob'].median():.4f}  q99 {ea['prob'].quantile(.99):.4f}")
    print(f"  PY prob on the same trades: ", end="")
    xp = m.set_index("key").loc[j["key"], FEATS].to_numpy(float)
    pp = np.array([score(trees, shift, x)[0] for x in xp])
    print(f"mean {pp.mean():.4f}  q50 {np.median(pp):.4f}  q99 {np.quantile(pp, .99):.4f}")
    print(f"  EA accepted {int(ea['accepted'].sum())} of {len(ea)}  "
          f"({100*ea['accepted'].mean():.1f}%)")


if __name__ == "__main__":
    main()
