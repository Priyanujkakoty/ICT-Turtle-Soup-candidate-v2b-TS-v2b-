#!/usr/bin/env python3
"""LightGBM confidence filter on the locked Turtle Soup configuration.

Question: can a trade-level classifier lift net expectancy above zero?

The binding constraint from the OOS report is cost, not signal count.
All-in round-trip cost is ~1.27 pips; the median stop is ~10 pips; so every
trade pays ~0.127 R before it starts. A filter has to raise *gross* R per
surviving trade above that, not merely pick more winners.

Protocol:
  fit     in-sample 2022-05-30 .. 2026-11-25, purged 5-fold time CV
  apply   out-of-sample 2021-01-04 .. 2022-05-29, never seen by the model
  report  net EV / Sharpe / PF / DD at several probability thresholds

No feature uses data from at or after the entry bar.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
from collections import defaultdict

import numpy as np
import pandas as pd
import lightgbm as lgb

COMMON = os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
BARS = {
    "EURUSD": os.path.join(COMMON, "ts_bars_EURUSD_M15_full.csv"),
    "AUDUSD": os.path.join(COMMON, "ts_bars_AUDUSD_M15_full.csv"),
    "GBPUSD": os.path.join(COMMON, "ts_bars_GBPUSD_M15_full.csv"),
}
IS = {"EURUSD": "ts_EURUSD_c5_sess.csv", "AUDUSD": "ts_AUDUSD_c5_all.csv",
      "GBPUSD": "ts_GBPUSD_c5r15_all.csv"}
OOS = {"EURUSD": "ts_oos_EURUSD.csv", "AUDUSD": "ts_oos_AUDUSD.csv",
       "GBPUSD": "ts_oos_GBPUSD.csv"}

POINT = 0.00001
PIP = 0.0001
CONTRACT = 100_000.0
SPREAD_PTS = {"EURUSD": 3.72, "AUDUSD": 3.72, "GBPUSD": 4.88}
SLIP_PIPS = 0.2
COMMISSION = 7.0
RISK = 0.01


def cost_price(sym):
    return SPREAD_PTS[sym] * POINT + SLIP_PIPS * PIP + COMMISSION / CONTRACT


def load_bars(sym):
    t, o, h, l, c = [], [], [], [], []
    with open(BARS[sym], newline="") as f:
        r = csv.reader(f)
        next(r)
        for row in r:
            t.append(dt.datetime.strptime(row[0], "%Y.%m.%d %H:%M"))
            o.append(float(row[1])); h.append(float(row[2]))
            l.append(float(row[3])); c.append(float(row[4]))
    return t, np.array(o), np.array(h), np.array(l), np.array(c)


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


def build(sym, fname, bar_cache):
    t, o, h, l, c = bar_cache
    tr, atr, ema20 = indicators(h, l, c)
    idx = {x: i for i, x in enumerate(t)}
    cp = cost_price(sym)
    rows = []
    prev_results = []          # online, strictly prior trades
    for r in csv.DictReader(open(os.path.join(COMMON, fname), newline="")):
        if not r["exit_price"] or not r["r_multiple"]:
            continue
        et = dt.datetime.strptime(r["entry_time"], "%Y.%m.%d %H:%M")
        i = idx.get(et)
        if i is None or i < 200:
            continue
        entry = float(r["entry_price"]); sl = float(r["sl_price"])
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        j = i - 1                       # last fully closed bar before entry
        a = atr[j]
        if not np.isfinite(a) or a <= 0:
            continue
        win = slice(max(0, j - 499), j + 1)
        aw = atr[win]
        aw = aw[np.isfinite(aw)]
        pctile = float((aw < a).mean()) if len(aw) > 30 else 0.5
        rng = h[j] - l[j]
        gross = float(r["r_multiple"])
        cost = cp / risk
        rows.append({
            "sym": sym,
            "entry_t": et,
            "dir": 1 if r["direction"] == "Long" else 0,
            "sweep": 1 if r["sweep_side"] == "Buyside" else 0,
            "atr_pct": a / entry,
            "risk_atr": risk / a,
            "risk_pct": risk / entry,
            "dist_hi": (float(r["last_hour_high"]) - entry) / risk,
            "dist_lo": (entry - float(r["last_hour_low"])) / risk,
            "hour": et.hour,
            "dow": et.weekday(),
            "bars_since_sweep": (et - dt.datetime.strptime(r["sweep_time"], "%Y.%m.%d %H:%M")).total_seconds() / 900.0,
            "atr_ratio": a / (np.nanmean(atr[max(0, j - 99):j + 1]) or a),
            "atr_pctile": pctile,
            "close_pos": (c[j] - l[j]) / rng if rng > 0 else 0.5,
            "bar_range_atr": rng / a,
            "ret20": (entry - c[j - 20]) / a,
            "ret100": (entry - c[j - 100]) / a,
            "ema_dist": (entry - ema20[j]) / a,
            "cost_r": cost,
            "loss_streak": sum(1 for x in reversed(prev_results) if x < 0) if prev_results and prev_results[-1] < 0 else 0,
            "roll20": (sum(prev_results[-20:]) / len(prev_results[-20:])) if prev_results else 0.0,
            "gross": gross,
            "net": gross - cost,
        })
        prev_results.append(gross - cost)
    return pd.DataFrame(rows)


FEATURES = ["dir", "sweep", "atr_pct", "risk_atr", "risk_pct", "dist_hi", "dist_lo",
            "hour", "dow", "bars_since_sweep", "atr_ratio", "atr_pctile", "close_pos",
            "bar_range_atr", "ret20", "ret100", "ema_dist", "cost_r", "loss_streak", "roll20"]


def stats(v):
    v = np.asarray(v, dtype=float)
    n = len(v)
    if n < 2:
        return 0.0, 0.0, 0.0
    m = v.mean(); sd = v.std(ddof=1)
    return m, sd, (m / sd if sd else 0.0)


def equity_dd(net, risk=RISK):
    eq = 1.0; pk = 1.0; dd = 0.0
    for r in net:
        eq *= (1.0 + risk * r)
        pk = max(pk, eq)
        dd = max(dd, 1.0 - eq / pk)
    return eq, dd


def main():
    print("loading bars ...")
    cache = {s: load_bars(s) for s in BARS}
    print("building features ...")
    isd = pd.concat([build(s, f, cache[s]) for s, f in IS.items()], ignore_index=True)
    oosd = pd.concat([build(s, f, cache[s]) for s, f in OOS.items()], ignore_index=True)
    isd = isd.sort_values("entry_t").reset_index(drop=True)
    oosd = oosd.sort_values("entry_t").reset_index(drop=True)
    print(f"in-sample {len(isd)} trades   out-of-sample {len(oosd)} trades\n")

    X = isd[FEATURES].to_numpy()
    y = (isd["net"].to_numpy() > 0).astype(int)

    # purged 5-fold time-series CV -> out-of-fold probabilities
    folds = 5
    bounds = [int(len(isd) * i / folds) for i in range(folds + 1)]
    oof = np.zeros(len(isd))
    params = dict(objective="binary", learning_rate=0.03, num_leaves=15,
                  min_data_in_leaf=80, feature_fraction=0.7, bagging_fraction=0.7,
                  bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)
    for k in range(folds):
        a, b = bounds[k], bounds[k + 1]
        trn = np.r_[0:a, b:len(isd)]
        ds = lgb.Dataset(X[trn], label=y[trn])
        m = lgb.train(params, ds, num_boost_round=400)
        oof[b:] = m.predict(X[b:])
        if k < folds - 1:
            pass

    # refit on everything for the OOS application
    model = lgb.train(params, lgb.Dataset(X, label=y), num_boost_round=400)
    oos_p = model.predict(oosd[FEATURES].to_numpy())
    isd["p"] = oof
    oosd["p"] = oos_p

    print("--- threshold scan on IN-SAMPLE out-of-fold predictions ---")
    print(f"{'thr':>5}{'keep':>7}{'n':>6}{'win%':>7}{'grossEV':>9}{'netEV':>9}{'SR':>7}{'PF':>6}{'DD%':>7}")
    for thr in (0.0, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        s = isd[isd["p"] >= thr]
        if len(s) < 30:
            continue
        v = s["net"].to_numpy()
        m, sd, sr = stats(v)
        gp = v[v > 0].sum(); gl = -v[v < 0].sum()
        _, dd = equity_dd(v)
        print(f"{thr:>5.2f}{100*len(s)/len(isd):>6.0f}%{len(s):>6}{100*(v>0).mean():>7.1f}"
              f"{s['gross'].mean():>+9.4f}{m:>+9.4f}{sr*math.sqrt(len(v)/4.49):>+7.2f}"
              f"{gp/gl if gl else 0:>6.2f}{100*dd:>7.1f}")

    print("\n--- applied to OUT-OF-SAMPLE (2021-01-04 .. 2022-05-29) ---")
    print(f"{'thr':>5}{'keep':>7}{'n':>6}{'win%':>7}{'grossEV':>9}{'netEV':>9}{'SR':>7}{'PF':>6}{'DD%':>7}{'R/yr':>8}")
    for thr in (0.0, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        s = oosd[oosd["p"] >= thr]
        if len(s) < 30:
            continue
        v = s["net"].to_numpy()
        m, sd, sr = stats(v)
        gp = v[v > 0].sum(); gl = -v[v < 0].sum()
        _, dd = equity_dd(v)
        print(f"{thr:>5.2f}{100*len(s)/len(oosd):>6.0f}%{len(s):>6}{100*(v>0).mean():>7.1f}"
              f"{s['gross'].mean():>+9.4f}{m:>+9.4f}{sr*math.sqrt(len(v)/1.40):>+7.2f}"
              f"{gp/gl if gl else 0:>6.2f}{100*dd:>7.1f}{m*len(v)/1.40:>+8.1f}")

    print("\n--- bounds ---")
    for lbl, d in (("IN-SAMPLE", isd), ("OOS", oosd)):
        v = d["net"].to_numpy()
        best = v[v > 0]
        print(f"{lbl:<10} all trades netEV {v.mean():+.4f}R   "
              f"perfect filter netEV {best.mean():+.4f}R keeping {100*len(best)/len(v):.0f}%")

    print("\n--- feature importance (gain) ---")
    imp = sorted(zip(FEATURES, model.feature_importance("gain")), key=lambda x: -x[1])
    for f, g in imp[:12]:
        print(f"  {f:<18}{g:>10.0f}")

    isd.to_csv("ts_ml_is.csv", index=False)
    oosd.to_csv("ts_ml_oos.csv", index=False)


if __name__ == "__main__":
    main()
