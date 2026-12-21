#!/usr/bin/env python3
"""Prop-firm Monte Carlo on corrected returns, with survival reported separately.

Rules: AquaFunded Two Step Standard, as published 2026-12-05.
    step 1 target 8%, step 2 target 5%
    daily loss limit 5% of the higher of balance/equity at 00:00 UTC
    maximum loss 8% static on the initial balance
    minimum 3 trading days per step, each at least 0.5% profit
    90% split, payouts every 14 days, 3% processing fee
    no consistency rule

Two numbers are reported and they are not the same thing:
    P(pass)      challenge objectives met
    P(survive)   no drawdown rule breached anywhere in the whole path,
                 challenge and funded. This is the 70% requirement.

Usage: python ms_prop2.py <ledger.csv> <label>
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

START = 100_000.0
FEE = 472.98
SPLIT = 0.90
PAYOUT_FEE = 0.03
DAILY_LIMIT = 0.05
MAX_LOSS = 0.08
T1, T2 = 0.08, 0.05
MIN_DAYS, MIN_DAY = 3, 0.005
PAYOUT_DAYS = 14
HORIZON = 130           # ~6 months of business days
PATHS = 20_000
SEEDS = (3, 17, 29, 41, 53)


def day_pool(net_r: np.ndarray, dates: pd.Series) -> np.ndarray:
    """Daily P&L in R over every weekday in the sample, not only days that
    traded. Date normalisation matters: the entry timestamps carry a time
    component, and reindexing a business-day range against them aligns almost
    nothing - which silently zeroes the pool."""
    t = pd.DatetimeIndex(pd.to_datetime(pd.Series(dates).to_numpy())).normalize()
    s = pd.Series(net_r, index=t).groupby(level=0).sum()
    idx = pd.date_range(s.index.min(), s.index.max(), freq="B")
    return s.reindex(idx, fill_value=0.0).to_numpy(float)


def phase(pool: np.ndarray, risk: float, target: float, rng, max_days: int = 400):
    bal = START
    good = 0
    for day in range(max_days):
        pnl = pool[rng.integers(0, len(pool))] * risk
        floor = bal * (1.0 - DAILY_LIMIT)
        new = bal * (1.0 + pnl)
        if new < floor or new < START * (1.0 - MAX_LOSS):
            return False, day + 1, new, False
        good += 1 if pnl >= MIN_DAY else 0
        bal = new
        if bal >= START * (1.0 + target) and good >= MIN_DAYS:
            return True, day + 1, bal, True
    return False, max_days, bal, True


def funded(pool: np.ndarray, risk: float, rng):
    bal = START
    cash = 0.0
    nxt = PAYOUT_DAYS
    for day in range(1, HORIZON + 1):
        pnl = pool[rng.integers(0, len(pool))] * risk
        floor = bal * (1.0 - DAILY_LIMIT)
        new = bal * (1.0 + pnl)
        if new < floor or new < START * (1.0 - MAX_LOSS):
            return day, cash, False
        bal = new
        if day == nxt:
            if bal > START:
                cash += (bal - START) * SPLIT * (1.0 - PAYOUT_FEE)
                bal = START
            nxt += PAYOUT_DAYS
    return HORIZON, cash, True


def run(pool: np.ndarray, risk: float, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    passed = funded_ok = breached = payouts = 0
    cash = 0.0
    for _ in range(PATHS):
        ok1, _, _, clean1 = phase(pool, risk, T1, rng)
        if not ok1:
            breached += 0 if clean1 else 1
            continue
        ok2, _, _, clean2 = phase(pool, risk, T2, rng)
        if not ok2:
            breached += 0 if clean2 else 1
            continue
        passed += 1
        _, c, clean3 = funded(pool, risk, rng)
        breached += 0 if clean3 else 1
        funded_ok += 1 if clean3 else 0
        if c > 0:
            payouts += 1
            cash += c
    n = PATHS
    return dict(risk=risk, p_pass=passed / n, p_breach=breached / n,
                p_survive=1.0 - breached / n,
                p_payout=payouts / n,
                p_survive_given_pass=(funded_ok / passed) if passed else 0.0,
                attempts_per_payout=(n / payouts) if payouts else np.inf,
                cash=cash / n, net_cash=cash / n - FEE)


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else "ms_led_fwd.csv"
    label = sys.argv[2] if len(sys.argv) > 2 else path
    d = pd.read_csv(path)
    d = d[d.state == "ok"] if "state" in d.columns else d
    d = d.sort_values("entry_t")
    pool = day_pool(d.net_r.to_numpy(float), d.entry_t)
    se = pool.std(ddof=1) / np.sqrt(len(pool))
    print(f"{label}: {len(d)} trades, {len(pool)} weekdays, "
          f"daily mean {pool.mean():+.4f}R sd {pool.std():.4f}R "
          f"(1 SE {se:.4f}R)")
    print(f"worst day {pool.min():+.2f}R  best {pool.max():+.2f}R")
    print(f"fee ${FEE:.2f}  split {SPLIT:.0%}  payout fee {PAYOUT_FEE:.0%}  "
          f"daily {DAILY_LIMIT:.0%}  max loss {MAX_LOSS:.0%}\n")

    rows = []
    hdr = (f"{'risk':>6}{'P(pass)':>9}{'P(breach)':>11}{'P(survive)':>12}"
           f"{'P(payout)':>11}{'att/pay':>9}{'net$/try':>11}")
    print(hdr)
    for risk in (0.0025, 0.005, 0.0075, 0.01):
        rs = [run(pool, risk, s) for s in SEEDS]
        agg = {k: float(np.median([r[k] for r in rs]))
               for k in ("p_pass", "p_breach", "p_survive", "p_payout",
                         "attempts_per_payout", "net_cash")}
        agg["risk"] = risk
        agg["p_survive_lo"] = float(min(r["p_survive"] for r in rs))
        rows.append(agg)
        print(f"{risk * 100:>5.2f}%{100 * agg['p_pass']:>8.1f}%"
              f"{100 * agg['p_breach']:>10.1f}%{100 * agg['p_survive']:>11.1f}%"
              f"{100 * agg['p_payout']:>10.1f}%{agg['attempts_per_payout']:>9.1f}"
              f"{agg['net_cash']:>11,.0f}")

    print(f"\nsame table with the daily mean shifted down by estimation error:")
    print(f"{'risk':>6}{'-1 SE':>10}{'-2 SE':>10}{'-3 SE':>10}")
    for risk in (0.0025, 0.005, 0.0075, 0.01):
        cells = []
        for k in (1, 2, 3):
            rs = [run(pool - k * se, risk, s) for s in SEEDS]
            ps = float(np.median([r["p_survive"] for r in rs]))
            cells.append(f"{100 * ps:>9.1f}%")
        print(f"{risk * 100:>5.2f}%{''.join(cells)}")

    pd.DataFrame(rows).to_csv(f"ms_prop2_{label.replace(' ', '_')}.csv", index=False)


if __name__ == "__main__":
    main()
