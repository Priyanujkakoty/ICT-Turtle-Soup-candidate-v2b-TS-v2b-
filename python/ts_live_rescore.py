#!/usr/bin/env python3
"""Re-score the live EA's own logged features with the archived model.

The deployed EA writes every feature it scored into ts_v2_signals_<SYM>.csv
(fields 17-35). Feeding those same values through the archived ts_model.txt
reproduces the probability the EA recorded, or it does not.

Strategy parity (ts_parity.py) compares the *tester* against the archive. This
compares the *live* process against the archive. They are different builds with
different tick handling, so both checks are needed.

Usage:
    ts_live_rescore.py [rows.csv] [ts_model.txt]

rows.csv is the header of any ts_v2_signals_<SYM>.csv followed by the data rows
of all three symbols. Exit code 1 on any deviation above 1e-4.
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = os.path.join(HERE, "ts_model.txt")
DEFAULT_ROWS = os.path.join(HERE, "live_rows.csv")

FEATS = ["dir", "sweep", "atr_pct", "risk_atr", "risk_pct", "dist_hi", "dist_lo",
         "hour", "dow", "bars_since_sweep", "atr_ratio", "atr_pctile", "close_pos",
         "bar_range_atr", "ret20", "ret100", "ema_dist", "cost_r", "loss_streak", "roll20"]


def load_model(path):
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
    return 1.0 / (1.0 + math.exp(-z))


def main():
    rows_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ROWS
    model_path = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_MODEL

    trees, thr, shift, order = load_model(model_path)
    print(f"model      : {len(trees)} trees, threshold {thr:.9f}, shift {shift}")
    print(f"feature ord: {order}")
    if order.replace(",", " ").split() != FEATS:
        print("  NOTE: feature order string differs from the scorer's FEATS list")

    with open(rows_path, encoding="utf-8-sig") as f:
        header = f.readline().strip().split(",")
        rows = [ln.strip().split(",") for ln in f if ln.strip()]

    idx = {name: i for i, name in enumerate(header)}
    print(f"\nrows       : {len(rows)}")
    print(f"{'symbol':8} {'signal_time':17} {'dir':5} {'ea_prob':>12} {'py_prob':>12} {'abs_diff':>10}")

    worst = 0.0
    for r in rows:
        direction = r[idx["direction"]]
        sweep = r[idx["sweep_side"]]
        x = [
            1.0 if direction == "Long" else 0.0,
            1.0 if sweep == "Buyside" else 0.0,
            float(r[idx["atr_pct"]]),
            float(r[idx["risk_atr"]]),
            float(r[idx["risk_pct"]]),
            float(r[idx["dist_hi"]]),
            float(r[idx["dist_lo"]]),
            float(r[idx["hour"]]),
            float(r[idx["dow"]]),
            float(r[idx["bars_since_sweep"]]),
            float(r[idx["atr_ratio"]]),
            float(r[idx["atr_pctile"]]),
            float(r[idx["close_pos"]]),
            float(r[idx["bar_range_atr"]]),
            float(r[idx["ret20"]]),
            float(r[idx["ret100"]]),
            float(r[idx["ema_dist"]]),
            float(r[idx["cost_r"]]),
            float(r[idx["loss_streak"]]),
            float(r[idx["roll20"]]),
        ]
        ea = float(r[idx["prob"]])
        py = score(trees, shift, x)
        d = abs(py - ea)
        worst = max(worst, d)
        sym = r[idx["symbol"]]
        st = r[idx["signal_time"]]
        print(f"{sym:8} {st:17} {direction:5} {ea:12.9f} {py:12.9f} {d:10.3e}")

    print(f"\nmax |python_rescore - ea_prob| = {worst:.3e}")
    if worst < 1e-9:
        print("RESULT: exact match - the deployed EA's live scoring reproduces the archive")
    elif worst < 1e-4:
        print("RESULT: agree within 1e-4 (float formatting only)")
    else:
        print("RESULT: MISMATCH - live scoring disagrees with the archive")
        sys.exit(1)


if __name__ == "__main__":
    main()
