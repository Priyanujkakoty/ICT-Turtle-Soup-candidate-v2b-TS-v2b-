import numpy as np, pandas as pd
from scipy.stats import norm
from statistics import NormalDist
pd.set_option("display.width",250)
import os
C=os.environ.get("TS_COMMON", r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files")
def boot(r,block=10,it=20000,seed=7):
    r=np.asarray(r,float); n=len(r)
    if n<block+2: return np.nan,np.nan,np.nan
    rng=np.random.default_rng(seed); nb=int(np.ceil(n/block)); hi=n-block; m=np.empty(it)
    for i in range(it):
        idx=rng.integers(0,hi+1,nb); m[i]=np.concatenate([r[j:j+block] for j in idx])[:n].mean()
    lo,up=np.percentile(m,[2.5,97.5]); return float(lo),float(up),float((m<=0).mean())
def dsr(r,trials):
    r=np.asarray(r,float); n=len(r); mu,sd=r.mean(),r.std(ddof=1)
    if sd==0 or n<3: return 0.0
    sr=mu/sd; sk=float(pd.Series(r).skew()); ku=float(pd.Series(r).kurt())+3.0
    g=0.5772156649
    e=NormalDist().inv_cdf(1-1.0/trials); e2=NormalDist().inv_cdf(1-1.0/(trials*np.e))
    sr0=((1-g)*e+g*e2)/np.sqrt(n-1)
    num=(sr-sr0)*np.sqrt(n-1); den=np.sqrt(max(1e-12,1-sk*sr+(ku-1)/4*sr*sr))
    return float(norm.cdf(num/den))

v1=pd.read_csv("ms_led_fwd.csv"); v1=v1[v1.state=="ok"].copy()
v1["entry_t"]=pd.to_datetime(v1.entry_t); v1["signal_t"]=pd.to_datetime(v1.signal_t)
v1=v1.sort_values("entry_t").reset_index(drop=True)
sig=pd.concat([pd.read_csv(rf"{C}\ts_fwd_signals_{s}.csv") for s in ("EURUSD","AUDUSD","GBPUSD")],ignore_index=True)
sig["signal_t"]=pd.to_datetime(sig.signal_time.astype(str),format="%Y.%m.%d %H:%M")
sig["spread_pips"]=sig.spread_pts/10.0
f=v1.merge(sig[["symbol","signal_t","spread_pips"]].rename(columns={"symbol":"sym"}),on=["sym","signal_t"],how="left")
f["stop_pips"]=f.risk_price/1e-4
arm=f[(f.stop_pips>=2)&(f.stop_pips>=2*f.spread_pips)].copy()
print("v2b forward: n",len(arm),"ev %+.4f"%arm.net_r.mean(),"total %+.2f"%arm.net_r.sum())
lo,up,pn=boot(arm.net_r.to_numpy())
print(f"  block bootstrap 95% CI [{lo:+.4f},{up:+.4f}]  P(E<=0) {pn:.4f}")
print(f"  DSR @ N=216 {100*dsr(arm.net_r.to_numpy(),216):.1f}%   @ N=200 {100*dsr(arm.net_r.to_numpy(),200):.1f}%")

s23=pd.read_csv("ms_led2023.csv"); s23=s23[s23.state=="ok"].copy()
ref=pd.read_csv("ms_sel2023_lev.csv",parse_dates=["entry_t"]); ref["signal_t"]=pd.to_datetime(ref.entry_t)
s23["signal_t"]=pd.to_datetime(s23.signal_t)
s23=s23.merge(ref[["sym","signal_t","spread_entry"]],on=["sym","signal_t"],how="left")
s23["stop_pips"]=s23.risk_price/1e-4; s23["spread_pips"]=s23.spread_entry/10.0
g23=s23[(s23.stop_pips>=2)&(s23.stop_pips>=2*s23.spread_pips)]
print("\n2023 under v2b: n",len(g23),"ev %+.4f"%g23.net_r.mean(),"total %+.2f"%g23.net_r.sum())
for s,x in g23.groupby("sym"): print(f"  {s}: n {len(x):3d} ev {x.net_r.mean():+.4f}")

ent=pd.read_csv("tsx_ledger.csv"); ent=ent[ent.state=="ok"]
ce=ent.slip_entry_pips.dropna().to_numpy(); cx=ent.slip_exit_pips.dropna().to_numpy()
print(f"\nobserved slip pips: entry n={len(ce)} mean {ce.mean():.3f} p95 {np.percentile(ce,95):.2f} | exit n={len(cx)} mean {cx.mean():.3f} p95 {np.percentile(cx,95):.2f}")
rng=np.random.default_rng(11); rp=arm.risk_price.to_numpy(float); base=arm.net_r.to_numpy(float); it=3000; out=np.empty(it)
for i in range(it):
    s2=rng.choice(ce,len(rp),replace=True)+rng.choice(cx,len(rp),replace=True)
    out[i]=(base-(s2*1e-4)/rp).mean()
print(f"observed-slip resample: ev {out.mean():+.4f} 95% [{np.percentile(out,2.5):+.4f},{np.percentile(out,97.5):+.4f}] P<=0 {(out<=0).mean():.4f}")

print("\nlag-1 autocorr net_r:",round(float(pd.Series(arm.net_r.to_numpy()).autocorr(1)),4))
piv=arm.pivot_table(index=arm.entry_t.dt.normalize(),columns="sym",values="net_r",aggfunc="sum")
print(piv.corr().round(3).to_string())
arm.to_csv("ms_arm_v2b.csv",index=False)
print("\nwrote ms_arm_v2b.csv",len(arm))
