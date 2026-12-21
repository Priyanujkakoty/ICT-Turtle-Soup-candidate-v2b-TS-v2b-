#!/usr/bin/env python3
"""ICT 2022 setups + ML filtration layer.

Generates every bias-aware raid -> MSS -> FVG setup on M15 bars
(2021-2026, EURUSD/GBPUSD/AUDUSD, no done-KZ tuning beyond one setup
per kill zone per day), enters at the next bar open after the MSS bar
(market entry: every setup gets a label, no retrace-fill selection),
stop beyond the raid extreme (+1 pip), target at the opposing Asia
extreme, flat round-trip cost 1.27 pips (research-pipeline figure).

Features known at the entry decision (MSS close / next open) only.
Daily bias is a FEATURE (aligned flag + strength), not a filter, so
the model can learn whether/how it matters.

Honest evaluation: train <= 2023, validation 2024 (threshold chosen
here), test >= 2025 (touched once). LightGBM classifier for P(net>0).

Usage:
    python experiments/ict2022_ml.py [--bars-dir PATH] [--out setups.csv]
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ict2022_model import server_to_et  # noqa: E402

PIP = 1e-4
COST_PIPS = 1.27          # flat round-trip research assumption
SL_BUFFER_PIPS = 1.0
SWING = 5
ET_EXPIRY_HOUR = 11


def load_bars(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["srv"] = pd.to_datetime(df.time, format="%Y.%m.%d %H:%M")
    df["et"] = server_to_et(df.srv)
    return df.sort_values("et").reset_index(drop=True)


def gen_setups(df: pd.DataFrame, sym: str) -> pd.DataFrame:
    et = df.et
    date = et.dt.date
    hour = et.dt.hour.values
    dow = et.dt.dayofweek.values
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    n = len(df)

    # ATR5 (shifted) and ratios
    pc = np.roll(c, 1); pc[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    atr = pd.Series(tr).rolling(5).mean().shift(1).values
    atr_med500 = pd.Series(atr).rolling(500, min_periods=50).median().shift(1).values

    # Asia range per ET date (20:00-24:00 ET prior evening -> next date)
    asia_src = hour >= 20
    from datetime import timedelta
    asia_date = [d + timedelta(days=1) if hh >= 20 else d for d, hh in zip(date, hour)]
    tmp = pd.DataFrame({"d": asia_date, "hi": h, "lo": l})
    asia = tmp[asia_src].groupby("d").agg(a_hi=("hi", "max"), a_lo=("lo", "min"))

    # Daily bias features per ET date: prior close vs EMA20, prior day range
    daily = pd.DataFrame({"d": date, "c": c, "hi": h, "lo": l}).groupby("d").agg(
        close=("c", "last"), hi=("hi", "max"), lo=("lo", "min"))
    ema20 = daily.close.ewm(span=20, adjust=False).mean()
    bias_dir, bias_str, prev_range = {}, {}, {}
    dates_sorted = list(daily.index)
    for idx, d in enumerate(dates_sorted):
        if idx == 0:
            bias_dir[d], bias_str[d], prev_range[d] = 0, 0.0, (np.nan, np.nan)
        else:
            prev = daily.iloc[idx - 1]
            bias_dir[d] = 1 if prev.close > ema20.iloc[idx - 1] else -1
            bias_str[d] = (prev.close - ema20.iloc[idx - 1]) / PIP
            prev_range[d] = (prev.lo, prev.hi)

    def kz_of(i):
        if 2 <= hour[i] < 5:
            return "London"
        if 7 <= hour[i] < 11:
            return "NY"
        return None

    rows = []
    done = set()
    raid = None
    for i in range(n):
        # --- MSS handling while raid active ---
        if raid is not None:
            if date.iloc[i] != raid["date"] or hour[i] >= ET_EXPIRY_HOUR or i - raid["bar"] > 80:
                raid = None
                continue  # re-evaluate this bar as potential new raid below via fallthrough guard
            d = raid["dir"]
            raid["extreme"] = min(raid["extreme"], l[i]) if d > 0 else max(raid["extreme"], h[i])
            rng = h[i] - l[i]
            disp = (((c[i] - l[i]) / rng >= 0.6) if d > 0 else ((h[i] - c[i]) / rng >= 0.6)) if rng > 0 else False
            mss = (c[i] > raid["ref"]) if d > 0 else (c[i] < raid["ref"])
            if mss and disp and i + 1 < n:
                fvg_zone, fvg_age = None, None
                for k in (i, i - 1):
                    if k < 2:
                        continue
                    if d > 0 and l[k] > h[k - 2]:
                        fvg_zone, fvg_age = (h[k - 2], l[k]), i - k; break
                    if d < 0 and h[k] < l[k - 2]:
                        fvg_zone, fvg_age = (h[k], l[k - 2]), i - k; break
                if fvg_zone is not None:
                    entry = o[i + 1]
                    sl = raid["extreme"] - d * SL_BUFFER_PIPS * PIP
                    tp = raid["tp"]
                    risk = abs(entry - sl)
                    if risk > 0:
                        # simulate exit from bar i+1 onward, SL first on ties
                        out_R, exit_reason = None, "TIMEOUT"
                        deadline = min(n, i + 1 + 192)  # ~2 days of M15
                        last_px = c[deadline - 1]
                        for j in range(i + 1, deadline):
                            if d > 0:
                                if l[j] <= sl:
                                    out_R, exit_reason = -1.0, "SL"; break
                                if h[j] >= tp:
                                    out_R, exit_reason = (tp - entry) / risk, "TP_LIQ"
                                    break
                            else:
                                if h[j] >= sl:
                                    out_R, exit_reason = -1.0, "SL"; break
                                if l[j] <= tp:
                                    out_R, exit_reason = (entry - tp) / risk, "TP_LIQ"; break
                        if out_R is None:
                            out_R = d * (last_px - entry) / risk
                        risk_pips = risk / PIP
                        a5 = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else np.nan
                        plo, phi = prev_range[raid["date"]]
                        rows.append({
                            "sym": sym, "entry_t": str(et.iloc[i + 1]),
                            "year": et.iloc[i + 1].year, "kz": raid["kz"],
                            "dir": 1 if d > 0 else 0, "hour_et": int(hour[i]),
                            "dow": int(dow[i]),
                            "raid_depth_pips": abs(raid["extreme"] - raid["asia_extreme"]) / PIP,
                            "bars_raid_mss": i - raid["bar"],
                            "asia_range_pips": abs(raid["tp"] - raid["asia_extreme"]) / PIP,
                            "risk_pips": risk_pips,
                            "target_R": abs(tp - entry) / risk,
                            "fvg_size_pips": (fvg_zone[1] - fvg_zone[0]) / PIP,
                            "fvg_age": fvg_age,
                            "disp_close_frac": ((c[i] - l[i]) / rng if d > 0 else (h[i] - c[i]) / rng) if rng > 0 else 0.5,
                            "mss_range_atr": rng / a5 if a5 else np.nan,
                            "atr_ratio_med500": atr[i] / atr_med500[i] if np.isfinite(atr_med500[i]) and atr_med500[i] > 0 else np.nan,
                            "mom20_dir": ((c[i] - c[i - 20]) / a5 * d) if a5 and i >= 20 else np.nan,
                            "mom100_dir": ((c[i] - c[i - 100]) / a5 * d) if a5 and i >= 100 else np.nan,
                            "bias_aligned": 1 if bias_dir.get(raid["date"], 0) == d else 0,
                            "bias_strength_pips_dir": bias_str.get(raid["date"], 0.0) * d,
                            "prem_disc_prevday": ((entry - plo) / (phi - plo)) if np.isfinite(plo) and phi > plo else np.nan,
                            "net_R": out_R - COST_PIPS / risk_pips,
                            "gross_R": out_R,
                            "exit_reason": exit_reason,
                        })
                raid = None
                continue
            if i - raid["bar"] > 80:
                raid = None
            continue

        # --- raid detection (kill zones only) ---
        kz = kz_of(i)
        if kz is None:
            continue
        dt_ = date.iloc[i]
        if (dt_, kz) in done:
            continue
        if dt_ not in asia.index:
            continue
        a_hi, a_lo = asia.loc[dt_, "a_hi"], asia.loc[dt_, "a_lo"]
        if l[i] < a_lo and c[i] > a_lo and i >= SWING:
            raid = {"dir": 1, "extreme": l[i], "ref": h[i - SWING:i].max(),
                    "asia_extreme": a_lo, "tp": a_hi, "date": dt_, "kz": kz, "bar": i}
        elif h[i] > a_hi and c[i] < a_hi and i >= SWING:
            raid = {"dir": -1, "extreme": h[i], "ref": l[i - SWING:i].min(),
                    "asia_extreme": a_hi, "tp": a_lo, "date": dt_, "kz": kz, "bar": i}
        if raid is not None:
            done.add((dt_, kz))  # one setup attempt per kill zone per day

    return pd.DataFrame(rows)


FEATS = ["dir", "kz_London", "hour_et", "dow", "raid_depth_pips", "bars_raid_mss",
         "asia_range_pips", "risk_pips", "target_R", "fvg_size_pips", "fvg_age",
         "disp_close_frac", "mss_range_atr", "atr_ratio_med500", "mom20_dir",
         "mom100_dir", "bias_aligned", "bias_strength_pips_dir",
         "prem_disc_prevday", "sym_GBPUSD", "sym_AUDUSD"]


def stats(sub, col="net_R"):
    if len(sub) == 0:
        return "n=0"
    return (f"n={len(sub)} win={100*(sub[col]>0).mean():.1f}% "
            f"EV={sub[col].mean():+.4f}R total={sub[col].sum():+.2f}R")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bars-dir", default=r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
    ap.add_argument("--out", default="")
    ap.add_argument("--target", choices=["clf", "reg"], default="clf",
                    help="clf=predict P(net_R>0); reg=predict net_R directly (EV filtration)")
    a = ap.parse_args()

    import lightgbm as lgb

    frames = []
    for sym in ("EURUSD", "GBPUSD", "AUDUSD"):
        df = load_bars(os.path.join(a.bars_dir, f"ts_bars_{sym}_M15_full.csv"))
        s = gen_setups(df, sym)
        print(f"{sym}: {len(df)} M15 bars {df.et.iloc[0]} -> {df.et.iloc[-1]} | setups={len(s)}")
        frames.append(s)
    data = pd.concat(frames, ignore_index=True)
    data["kz_London"] = (data.kz == "London").astype(int)
    data["sym_GBPUSD"] = (data.sym == "GBPUSD").astype(int)
    data["sym_AUDUSD"] = (data.sym == "AUDUSD").astype(int)
    data = data.dropna(subset=FEATS + ["net_R"]).reset_index(drop=True)
    print(f"\ntotal usable setups: {len(data)}")
    print("UNFILTERED by split:")
    for lab, sub in (("train <=2023", data[data.year <= 2023]),
                     ("val 2024", data[data.year == 2024]),
                     ("test >=2025", data[data.year >= 2025]),
                     ("all", data)):
        print(f"  {lab:14s} {stats(sub)}")

    tr = data[data.year <= 2023]; va = data[data.year == 2024]; te = data[data.year >= 2025]
    reg = a.target == "reg"
    params = dict(objective="regression" if reg else "binary", learning_rate=0.03, num_leaves=15,
                  min_data_in_leaf=40, feature_fraction=0.7, bagging_fraction=0.7,
                  bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)
    ytr = tr.net_R if reg else (tr.net_R > 0).astype(int)
    yva = va.net_R if reg else (va.net_R > 0).astype(int)
    model = lgb.train(params, lgb.Dataset(tr[FEATS], ytr),
                      num_boost_round=400,
                      valid_sets=[lgb.Dataset(va[FEATS], yva)],
                      callbacks=[lgb.early_stopping(50, verbose=False)])
    va = va.assign(p=model.predict(va[FEATS], num_iteration=model.best_iteration))
    te = te.assign(p=model.predict(te[FEATS], num_iteration=model.best_iteration))
    print(f"\nbest iteration: {model.best_iteration}")
    imp = sorted(zip(FEATS, model.feature_importance("split")), key=lambda x: -x[1])[:10]
    print("top features:", ", ".join(f"{k}({v})" for k, v in imp))

    # threshold chosen on VALIDATION only: max mean net_R subject to keeping >=25%
    best = None
    for q in np.linspace(0.5, 0.9, 17):
        thr = va.p.quantile(q)
        sub = va[va.p >= thr]
        if len(sub) >= 0.25 * len(va) and len(sub) >= 30:
            if best is None or sub.net_R.mean() > best[1]:
                best = (thr, sub.net_R.mean(), len(sub))
    sname = "predEV" if reg else "p"
    print(f"\nvalidation-chosen threshold: {sname}>={best[0]:.3f} (val {stats(va[va.p>=best[0]])} "
          f"vs unfiltered {stats(va)})")
    print(f"TEST untouched:  unfiltered {stats(te)}")
    print(f"                 filtered   {stats(te[te.p>=best[0]])}  (kept {100*(te.p>=best[0]).mean():.0f}%)")
    # fixed reference thresholds for context
    for thr in ((0.0, 0.1) if reg else (0.5, 0.6)):
        print(f"                 {sname}>={thr}      {stats(te[te.p>=thr])}")
    # trivial baseline: bias-aligned only
    print(f"                 bias-only  {stats(te[te.bias_aligned==1])}")
    if a.out:
        data.to_csv(a.out, index=False)
        print(f"\nwrote {a.out}")


if __name__ == "__main__":
    main()
