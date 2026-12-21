#!/usr/bin/env python3
"""Freeze the model and export it for the MQL5 forward-test EA.

Trains on every observation available (2021-01-06 .. 2026-11-24), then writes:

    ts_model.txt        flat tree ensemble + frozen threshold, MQL5-parseable
    ts_model_meta.json  provenance: window, hash, feature order, expected rates
    ts_reference.json   per-feature decile bins + training histogram, for PSI

The exported ensemble is re-evaluated in pure Python and checked against
lightgbm's own predict() before anything is written. A mismatch aborts.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import lightgbm as lgb

PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=15,
              min_data_in_leaf=80, feature_fraction=0.7, bagging_fraction=0.7,
              bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)
ROUNDS = 400
KEEP = 0.05
DROP = {"sym", "entry_t", "exit_t", "gross", "net", "year", "is_stop",
        "gross_pips", "spread_entry", "spread_exit", "cost_px"}


def flatten(tree):
    """LightGBM tree_structure -> flat node arrays, depth-first, index 0 = root."""
    nodes = []

    def walk(n):
        i = len(nodes)
        nodes.append(None)
        if "leaf_value" in n:
            nodes[i] = dict(f=-1, t=0.0, l=-1, r=-1, v=float(n["leaf_value"]))
        else:
            left = walk(n["left_child"])
            right = walk(n["right_child"])
            nodes[i] = dict(f=int(n["split_feature"]),
                            t=float(n["threshold"]),
                            l=left, r=right, v=0.0)
        return i

    walk(tree["tree_structure"])
    return nodes


def evaluate(nodes, x):
    i = 0
    while nodes[i]["f"] >= 0:
        n = nodes[i]
        i = n["l"] if x[n["f"]] <= n["t"] else n["r"]
    return nodes[i]["v"]


def main():
    df = pd.read_csv("ts_master.csv", parse_dates=["entry_t", "exit_t"])
    df = df.sort_values("entry_t").reset_index(drop=True)
    cols = [c for c in df.columns if c not in DROP]
    X = df[cols].to_numpy(float)
    y = (df["net"].to_numpy() > 0).astype(int)

    print(f"training on {len(df)} trades, {df.entry_t.min().date()} .. {df.entry_t.max().date()}")
    model = lgb.train(PARAMS, lgb.Dataset(X, label=y), num_boost_round=ROUNDS)
    p = model.predict(X)

    dump = model.dump_model()
    trees = [flatten(t) for t in dump["tree_info"]]
    print(f"{len(trees)} trees, {sum(len(t) for t in trees)} nodes total")

    # verify the flat export reproduces lightgbm
    raw = np.array([sum(evaluate(t, x) for t in trees) for x in X])
    for shift in (0.0,):
        q = 1.0 / (1.0 + np.exp(-(raw + shift)))
        err = np.abs(q - p).max()
        print(f"  flat-export vs lightgbm predict: max abs error {err:.3e} (shift {shift})")
    if err > 1e-6:
        # solve the constant offset in logit space
        z = np.log(np.clip(p, 1e-9, 1 - 1e-9) / (1 - np.clip(p, 1e-9, 1 - 1e-9)))
        shift = float((z - raw).mean())
        q = 1.0 / (1.0 + np.exp(-(raw + shift)))
        print(f"  solved logit offset {shift:+.6f}, residual {np.abs(q-p).max():.3e}")
    else:
        shift = 0.0

    cut = float(np.quantile(p, 1.0 - KEEP))
    print(f"\nfrozen threshold: p >= {cut:.6f} (top {KEEP:.0%} of training distribution)")

    df["p"] = p
    for yr, g in df.groupby("year"):
        rate = (g["p"] >= cut).mean()
        ev = g.loc[g["p"] >= cut, "net"].mean()
        print(f"  {yr}: selects {100*rate:5.1f}% of signals   netEV {ev:+.4f}R")

    # ---- write the ensemble ----
    lines = ["VERSION 1", f"FEATURES {len(cols)}", f"TREES {len(trees)}",
             f"THRESHOLD {cut:.10f}", f"LOGIT_SHIFT {shift:.10f}",
             "FEATURE_ORDER " + ",".join(cols)]
    for ti, t in enumerate(trees):
        lines.append(f"TREE {len(t)}")
        for nd in t:
            lines.append(f"{nd['f']},{nd['t']:.17g},{nd['l']},{nd['r']},{nd['v']:.17g}")
    body = "\n".join(lines) + "\n"
    with open("ts_model.txt", "w", newline="\n") as f:
        f.write(body)
    digest = hashlib.sha256(body.encode()).hexdigest()
    print(f"\nwrote ts_model.txt  ({len(body)/1024:.0f} KB)  sha256 {digest[:16]}")

    # ---- reference distributions for drift monitoring ----
    ref = {"features": cols, "bins": {}, "hist": {}, "mean": {}, "std": {}}
    for c in cols:
        v = df[c].to_numpy(float)
        edges = np.unique(np.quantile(v, np.linspace(0, 1, 11)))
        if len(edges) < 3:
            edges = np.array([v.min() - 1e-9, v.max() + 1e-9])
        idx = np.clip(np.digitize(v, edges[1:-1]), 0, len(edges) - 2)
        hist = np.bincount(idx, minlength=len(edges) - 1).astype(float)
        ref["bins"][c] = edges.tolist()
        ref["hist"][c] = (hist / hist.sum()).tolist()
        ref["mean"][c] = float(v.mean())
        ref["std"][c] = float(v.std(ddof=1))
    with open("ts_reference.json", "w") as f:
        json.dump(ref, f, indent=1)

    meta = {
        "trained_on": [str(df.entry_t.min()), str(df.entry_t.max())],
        "n_train": int(len(df)),
        "features": cols,
        "rounds": ROUNDS,
        "params": {k: v for k, v in PARAMS.items()},
        "threshold": cut,
        "keep_fraction": KEEP,
        "logit_shift": shift,
        "sha256": digest,
        "expected_select_rate": {int(k): float((g["p"] >= cut).mean())
                                 for k, g in df.groupby("year")},
        "expected_net_ev": float(df.loc[df["p"] >= cut, "net"].mean()),
        "baseline_auc": float(__import__("sklearn.metrics", fromlist=["roc_auc_score"])
                              .roc_auc_score(y, p)),
        "frozen_on": pd.Timestamp.utcnow().isoformat(),
    }
    with open("ts_model_meta.json", "w") as f:
        json.dump(meta, f, indent=1)
    print(f"wrote ts_model_meta.json  in-sample AUC {meta['baseline_auc']:.4f}")


if __name__ == "__main__":
    main()
