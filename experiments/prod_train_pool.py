#!/usr/bin/env python3
"""Train pooled candidate on production-exact data; export thin model; parity-check.

Splits: train <=2024 · validate 2025 (bar chosen) · test 2026 untouched.
Export format = same flat tree text as ts_export_model.py (THRESHOLD / LOGIT_SHIFT /
FEATURE_ORDER / TREE blocks). Parity: re-score exported file in pure Python vs
LightGBM predictions; max deviation must be < 1e-6 else abort.
"""
import sys, os, json, hashlib
sys.path.insert(0, r"C:\Users\Administrator\.local\share\opencode\worktree\4ff351\witty-moon")
import numpy as np, pandas as pd, lightgbm as lgb
from ts_parity import load_model, score

FEATS = ["dir","sweep","atr_pct","risk_atr","risk_pct","dist_hi","dist_lo","hour","dow",
         "bars_since_sweep","atr_ratio","atr_pctile","close_pos","bar_range_atr",
         "ret20","ret100","ema_dist","cost_r","loss_streak","roll20"]
PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=15, min_data_in_leaf=80,
              feature_fraction=0.7, bagging_fraction=0.7, bagging_freq=1, lambda_l2=5.0,
              verbose=-1, seed=7)
OUTDIR = r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_candidate"
os.makedirs(OUTDIR, exist_ok=True)

d = pd.read_csv(r"C:\Users\Administrator\AppData\Local\Temp\opencode\pooled_prod.csv", parse_dates=["entry_t"])
tr = d[d.year <= 2024]; va = d[d.year == 2025].copy(); te = d[d.year == 2026].copy()
print(f"train={len(tr)} val={len(va)} test={len(te)}")

m = lgb.train(PARAMS, lgb.Dataset(tr[FEATS], (tr.net>0).astype(int)),
              num_boost_round=400,
              valid_sets=[lgb.Dataset(va[FEATS], (va.net>0).astype(int))],
              callbacks=[lgb.early_stopping(50, verbose=False)])
print("best iteration:", m.best_iteration)
va["p"] = m.predict(va[FEATS], num_iteration=m.best_iteration)
te["p"] = m.predict(te[FEATS], num_iteration=m.best_iteration)

best = None
for q in np.linspace(0.5, 0.9, 17):
    thr = va.p.quantile(q); sub = va[va.p >= thr]
    if len(sub) >= 100 and (best is None or sub.net.mean() > best[1]):
        best = (float(thr), float(sub.net.mean()), len(sub))
THR = best[0]
print(f"validation-chosen bar: {THR:.6f} (val kept n={best[2]}, EV={best[1]:+.3f}R)")

def stats(sub):
    if len(sub)==0: return "n=0"
    x = sub.net.values
    return (f"n={len(x)} win={100*(x>0).mean():.1f}% EV={x.mean():+.3f}R "
            f"Sharpe/trade={x.mean()/x.std(ddof=1):.2f} total={x.sum():+.1f}R")
print("\n--- TEST 2026 (untouched) ---")
print("  kept:", stats(te[te.p >= THR]), f"({100*(te.p>=THR).mean():.1f}% of setups)")
for s, sub in te[te.p >= THR].groupby("sym"):
    print(f"    {s:8s} {stats(sub)}")

# ---- export thin model (EXACT ts_export_model.py format) ----
booster = m.booster if hasattr(m, "booster") else m
dump = booster.dump_model(num_iteration=m.best_iteration)
def flatten(tree):
    nodes = []
    def walk(n):
        i = len(nodes); nodes.append(None)
        if "leaf_value" in n:
            nodes[i] = dict(f=-1, t=0.0, l=-1, r=-1, v=float(n["leaf_value"]))
        else:
            left = walk(n["left_child"]); right = walk(n["right_child"])
            nodes[i] = dict(f=int(n["split_feature"]), t=float(n["threshold"]),
                            l=left, r=right, v=0.0)
        return i
    walk(tree["tree_structure"])
    return nodes
trees_txt = [flatten(t) for t in dump["tree_info"]]

def evaluate(nodes, x):
    i = 0
    while nodes[i]["f"] >= 0:
        n = nodes[i]
        i = n["l"] if x[n["f"]] <= n["t"] else n["r"]
    return nodes[i]["v"]

# solve logit offset exactly like production exporter
raw_all = np.array([sum(evaluate(t, x) for t in trees_txt) for x in tr[FEATS].to_numpy(float)[:4000]])
p_all = m.predict(tr[FEATS].iloc[:4000], num_iteration=m.best_iteration)
z = np.log(np.clip(p_all,1e-9,1-1e-9)/(1-np.clip(p_all,1e-9,1-1e-9)))
SHIFT = float((z - raw_all).mean())
q = 1.0/(1.0+np.exp(-(raw_all+SHIFT)))
err0 = float(np.abs(q-p_all).max())
print(f"logit offset solved: {SHIFT:+.6f}, residual max err {err0:.3e}")

lines = ["VERSION 1", f"FEATURES {len(FEATS)}", f"TREES {len(trees_txt)}",
         f"THRESHOLD {THR:.10f}", f"LOGIT_SHIFT {SHIFT:.10f}",
         "FEATURE_ORDER " + ",".join(FEATS)]
for t in trees_txt:
    lines.append(f"TREE {len(t)}")
    for nd in t:
        lines.append(f"{nd['f']},{nd['t']:.17g},{nd['l']},{nd['r']},{nd['v']:.17g}")
model_path = os.path.join(OUTDIR, "ts_model_pooled.txt")
open(model_path, "w", newline="\n").write("\n".join(lines) + "\n")
h = hashlib.sha256(open(model_path, "rb").read()).hexdigest()
print(f"exported {model_path} sha256={h} trees={len(trees_txt)}")

# ---- parity: pure-Python re-score vs LightGBM ----
tt, thr_f, shift_f, order_f = load_model(model_path)
sample = pd.concat([va, te]).sample(600, random_state=3)
ref = m.predict(sample[FEATS], num_iteration=m.best_iteration)
mine = np.array([score(tt, shift_f, list(map(float, r)))[0] for r in sample[FEATS].to_numpy(float)])
dev = float(np.max(np.abs(ref - mine)))
print(f"PARITY max|python-exported - lightgbm| = {dev:.3e}  (gate < 1e-6)")
assert dev < 1e-6, "PARITY FAILED - do not ship"
print("PARITY PASS")

meta = {"trained_on": [str(tr.entry_t.min()), str(tr.entry_t.max())],
        "n_train": int(len(tr)), "val_year": 2025, "test_year": 2026,
        "pairs": sorted(d.sym.unique().tolist()),
        "threshold_val_chosen": THR, "best_iteration": m.best_iteration,
        "params": PARAMS, "features": FEATS,
        "model_sha256": h,
        "note": "Candidate only. Incumbents real-spread pricing; new pairs real-spread "
                "from broker M15 download, builder mirrors ts_master. NOT deployed."}
open(os.path.join(OUTDIR, "ts_model_pooled_meta.json"), "w").write(json.dumps(meta, indent=1))
print("meta written. VPS untouched.")
