#!/usr/bin/env python3
"""False-negative audit + gate-policy test + calibration + habitat slices for TS v2b.

Answers, with numbers:
  A) research audit   - what happened to signals each gate rejected (ts_master.csv,
                        scored with the frozen model; IN-SAMPLE for the p gate)
  B) forward policies - archived v2b vs live threshold vs EV-gate variants on the
                        frozen forward ledger (ms_led_fwd.csv, out-of-sample window)
  C) calibration      - predicted probability vs realized win rate, pooled + per pair
                        (forward ledger)
  D) habitat slices   - would-trade subset by pair / hour / vol / momentum / spread
                        (research table, in-sample)
  E) live shadow      - same rejection autopsy on the LIVE shadow book; needs
                        --live-dir pointing at a folder holding
                        ts_v2_signals_<SYM>.csv + ts_v2_outcomes_<SYM>.csv
                        (downloaded from the VPS; never committed - see .gitignore)

Examples:
    python experiments/false_negative_audit.py
    python experiments/false_negative_audit.py --live-dir C:/path/to/live_shadow_files
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))
from ts_parity import load_model, score  # noqa: E402

FROZEN = 0.6783854774715383
LIVE = 0.6471
RR = {"EURUSD": 0.9, "GBPUSD": 1.5, "AUDUSD": 0.9}
POINT, PIP = 1e-5, 1e-4


def summ(name, sub, col="net"):
    if len(sub) == 0:
        print(f"  {name:44s} n=0")
        return
    print(f"  {name:44s} n={len(sub):5d} win={100 * (sub[col] > 0).mean():5.1f}% "
          f"mean={sub[col].mean():+.4f}R total={sub[col].sum():+8.2f}R")


def research_audit(df):
    print("=" * 100)
    print("A) RESEARCH AUDIT  ts_master.csv scored with frozen model (IN-SAMPLE for p)")
    for thr, lab in ((FROZEN, "frozen 0.678385"), (LIVE, "live 0.6471")):
        pp = df.p >= thr
        sp = df.risk_pips >= 2.0
        gp = df.risk_pips >= 2.0 * df.spread_pips
        print(f"\n-- gates at {lab} --")
        summ("ALL signals (no gates)", df)
        summ("PASS all (p + stop + spread) = would trade", df[pp & sp & gp])
        summ("FAIL p only (stop+spread pass)", df[~pp & sp & gp])
        summ("FAIL stop only (p+spread pass)", df[pp & ~sp & gp])
        summ("FAIL spread only (p+stop pass)", df[pp & sp & ~gp])
        summ("FAIL p+stop (spread pass)", df[~pp & ~sp & gp])
        summ("FAIL p+spread (stop pass)", df[~pp & sp & ~gp])
        summ("FAIL stop+spread (p pass)", df[pp & ~sp & ~gp])
        summ("FAIL all three", df[~pp & ~sp & ~gp])
        if lab.startswith("live"):
            summ("p in [0.60,0.6471) + stop/spread pass",
                 df[(df.p >= 0.60) & (df.p < LIVE) & sp & gp])
            summ("p in [0.55,0.60) + stop/spread pass",
                 df[(df.p >= 0.55) & (df.p < 0.60) & sp & gp])


def habitat_slices(df):
    print("\n" + "=" * 100)
    print("D) HABITAT SLICES  subset = pass frozen p + both gates (research, in-sample)")
    pp = df.p >= FROZEN
    sp = df.risk_pips >= 2.0
    gp = df.risk_pips >= 2.0 * df.spread_pips
    w = df[pp & sp & gp].copy()
    print(f"subset n={len(w)}")

    def slice_report(title, series):
        print(f"\n-- {title} --")
        w["_s"] = series
        for k, sub in w.groupby("_s", sort=False):
            summ(str(k), sub)

    slice_report("by pair", w.sym)
    slice_report("by entry hour (broker time in table)",
                 pd.cut(w.hour, [-1, 5, 11, 17, 23],
                        labels=["00-05", "06-11", "12-17", "18-23"]))
    slice_report("by ATR percentile tercile",
                 pd.cut(w.atr_pctile, [-0.01, 0.33, 0.67, 1.01],
                        labels=["calm tercile", "mid tercile", "wild tercile"]))
    mom = w.ret20 * np.where(w.dir == 1, 1.0, -1.0)
    slice_report("by 20-bar momentum vs trade dir (ret20 x dir)",
                 pd.cut(mom, [-99, -0.5, 0.5, 99],
                        labels=["against move (<-0.5)", "small", "along move (>0.5)"]))
    slice_report("by entry spread (points)",
                 pd.cut(w.spread_entry, [-1, 1.5, 3, 6, 999],
                        labels=["<=1.5pt", "1.5-3pt", "3-6pt", ">6pt"]))
    slice_report("by weekday",
                 pd.cut(w.dow, [-1, 1, 3, 6], labels=["Mon-Tue", "Wed-Thu", "Fri-Sun"]))


def forward_policies():
    print("\n" + "=" * 100)
    print("B) FORWARD LEDGER POLICY TEST  ms_led_fwd (314, pre-selected p>=0.6297) + merged spread")
    led = pd.read_csv(os.path.join(ROOT, "data", "ledger", "ms_led_fwd.csv"))
    led = led[led.state == "ok"].copy()
    led["signal_t"] = pd.to_datetime(led.signal_t)
    arm = pd.read_csv(os.path.join(ROOT, "data", "ledger", "ms_arm_v2b.csv"),
                      usecols=["sym", "signal_t", "spread_pips"])
    arm["signal_t"] = pd.to_datetime(arm.signal_t)
    f = led.merge(arm, on=["sym", "signal_t"], how="left")
    f["rr"] = f.sym.map(RR)
    # cost proxy: entry spread (+ exit-spread proxy = entry) + 0.2 pip slip + $7 comm = 0.7 pip
    cost_pips = f.spread_pips.fillna(f.spread_pips.median()) + 0.2 + 0.7
    f["costR"] = cost_pips / f.risk_pips
    f["ev"] = f.p * f.rr - (1 - f.p) * 1.0 - f.costR

    def gates(d):
        return (d.risk_pips >= 2.0) & ((d.risk_pips >= 2.0 * d.spread_pips).fillna(True))

    policies = [
        ("P0 ledger all (pre-selected)", f.p >= 0),
        ("P1 archived v2b: gates only", gates(f)),
        ("P2 live policy: p>=0.6471 + gates", (f.p >= LIVE) & gates(f)),
        ("P3 frozen extra cut: p>=0.678385 + gates", (f.p >= FROZEN) & gates(f)),
        ("P4 EV>0 only (no stop/spread gates)", f.ev > 0),
        ("P5 EV>0 + gates", (f.ev > 0) & gates(f)),
        ("P6 EV>0.10 only", f.ev > 0.10),
        ("P7 EV>0.10 + gates", (f.ev > 0.10) & gates(f)),
        ("P8 EV>0.20 only", f.ev > 0.20),
    ]
    for name, m in policies:
        summ(name, f[m], "net_r")

    print("\n" + "=" * 100)
    print("C) CALIBRATION  forward ledger: predicted p vs realized win%")
    f["win"] = (f.net_r > 0).astype(float)
    qs = pd.qcut(f.p, 4, duplicates="drop")
    for k, sub in f.groupby(qs, observed=True):
        print(f"  p bucket {str(k):28s} n={len(sub):4d} mean_p={sub.p.mean():.3f} "
              f"win={sub.win.mean():.3f} mean_netR={sub.net_r.mean():+.3f}")
    for s, sub in f.groupby("sym"):
        qs2 = pd.qcut(sub.p, 3, duplicates="drop")
        line = "  ".join(f"[{g.left:.2f}-{g.right:.2f}] n={len(x)} win={x.win.mean():.2f}"
                         for g, x in sub.groupby(qs2, observed=True))
        print(f"  {s}: {line}")


def live_shadow(live_dir):
    print("\n" + "=" * 100)
    print("E) LIVE SHADOW AUDIT  rejected-signal outcomes (simulated shadow R net of costs)")
    frames = []
    for s in ("EURUSD", "GBPUSD", "AUDUSD"):
        sig = pd.read_csv(os.path.join(live_dir, f"ts_v2_signals_{s}.csv"))
        out = pd.read_csv(os.path.join(live_dir, f"ts_v2_outcomes_{s}.csv"))
        print(f"{s}: signals={len(sig)} (unique ids={sig.signal_id.nunique()}) outcomes={len(out)}")
        # signal_ids repeat after EA restarts -> greedy unique match on symbol,
        # entry_price == entry_level, signal_time <= resolved_time.
        # Real fills are absent from outcomes (they are in the exec ledger).
        used = set()
        pairs = []
        sig = sig.reset_index(drop=True)
        out = out.reset_index(drop=True)
        for i, r in sig.iterrows():
            cand = out[(out.entry_level == r.entry_price)
                       & (out.resolved_time >= r.signal_time)]
            cand = cand[~cand.index.isin(used)]
            if len(cand):
                j = cand.index[0]
                used.add(j)
                pairs.append((i, j))
        m = sig.loc[[i for i, _ in pairs]].copy()
        m["net_r"] = out.loc[[j for _, j in pairs], "net_r"].values
        m["exit_reason_shadow"] = out.loc[[j for _, j in pairs], "exit_reason"].values
        print(f"  matched {len(m)} resolved of {len(sig)} signals")
        frames.append(m)

    j = pd.concat(frames, ignore_index=True)
    print(f"\nTOTAL resolved={len(j)}  accepted={int(j.accepted.sum())}")
    print(j.reject_reason.value_counts(dropna=False).to_string())
    summ("accepted=1", j[j.accepted == 1], "net_r")
    summ("accepted=0 (rejected)", j[j.accepted == 0], "net_r")
    summ("prob >= live thr 0.6471", j[j.prob >= LIVE], "net_r")
    summ("prob < 0.6471", j[j.prob < LIVE], "net_r")
    summ("prob >= frozen 0.678385", j[j.prob >= FROZEN], "net_r")
    summ("prob in [0.60, 0.6471) near-miss", j[(j.prob >= 0.60) & (j.prob < LIVE)], "net_r")
    summ("prob in [0.55, 0.60)", j[(j.prob >= 0.55) & (j.prob < 0.60)], "net_r")
    summ("prob < 0.55", j[j.prob < 0.55], "net_r")
    summ("v2 gate pass (v2_accept=1)", j[j.v2_accept == 1], "net_r")
    summ("v2 gate fail (v2=0)", j[j.v2_accept == 0], "net_r")
    summ("v1 pass", j[j.v1_accept == 1], "net_r")
    summ("v1 fail", j[j.v1_accept == 0], "net_r")
    summ("v2a pass", j[j.v2a_accept == 1], "net_r")
    summ("v2a fail", j[j.v2a_accept == 0], "net_r")
    print()
    for s, sub in j.groupby("symbol"):
        summ(f"{s} all", sub, "net_r")
        summ(f"{s} prob>=0.6471", sub[sub.prob >= LIVE], "net_r")
        summ(f"{s} prob in [0.60,0.6471)", sub[(sub.prob >= 0.60) & (sub.prob < LIVE)], "net_r")
    print()
    summ("stop_pips < 2 (any p)", j[j.stop_pips < 2.0], "net_r")
    summ("stop_pips >= 2", j[j.stop_pips >= 2.0], "net_r")
    summ("spread gate fail: stop < 2*spread", j[j.stop_pips < 2.0 * j.spread_pips], "net_r")
    summ("spread gate pass", j[j.stop_pips >= 2.0 * j.spread_pips], "net_r")
    print("\naccepted rows (matched):")
    sel = j[j.accepted == 1][["symbol", "signal_time", "direction", "prob",
                              "stop_pips", "spread_pips", "net_r", "exit_reason_shadow"]]
    print(sel.to_string(index=False) if len(sel) else "  (none matched - real fills live in the exec ledger)")
    print("\nhighest-prob rejected rows:")
    rej = j[j.accepted == 0].sort_values("prob", ascending=False).head(10)
    print(rej[["symbol", "signal_time", "direction", "prob", "stop_pips",
               "spread_pips", "reject_reason", "net_r",
               "exit_reason_shadow"]].to_string(index=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live-dir", default="",
                    help="folder with ts_v2_signals_<SYM>.csv + ts_v2_outcomes_<SYM>.csv")
    ap.add_argument("--skip-research", action="store_true",
                    help="skip scoring ts_master.csv (parts A and D); still runs B/C and E")
    a = ap.parse_args()

    if not a.skip_research:
        trees, _thr, shift, order = load_model(os.path.join(ROOT, "model", "ts_model.txt"))
        df = pd.read_csv(os.path.join(ROOT, "data", "ts_master.csv"),
                         parse_dates=["entry_t"])
        df["p"] = [score(trees, shift, list(map(float, r)))[0]
                   for r in df[order.split(",")].to_numpy()]
        # risk_px from construction: cost_r = cost_est_px/risk,
        # cost_est_px = spread_entry*POINT + 0.2 pip slip + $7/100000 commission
        cost_est = df.spread_entry * POINT + 0.2 * PIP + 7.0 / 100000.0
        df["risk_pips"] = (cost_est / df.cost_r) / PIP
        df["spread_pips"] = df.spread_entry / 10.0
        research_audit(df)
        habitat_slices(df)

    forward_policies()

    if a.live_dir:
        live_shadow(a.live_dir)
    else:
        print("\n(live shadow audit E skipped: pass --live-dir <folder> to run it)")


if __name__ == "__main__":
    main()
