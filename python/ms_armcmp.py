import numpy as np, pandas as pd
pd.set_option("display.width",250)
C=r"C:\Users\Administrator\AppData\Roaming\MetaQuotes\Terminal\Common\Files"
def stats(r):
    r=np.asarray(r,float); w=r[r>0]; l=r[r<=0]
    eq=np.cumsum(r); dd=float((np.maximum.accumulate(eq)-eq).max())
    st=mx=0
    for x in r:
        st=st+1 if x<=0 else 0; mx=max(mx,st)
    return dict(n=len(r),ev=r.mean(),tot=r.sum(),pf=(w.sum()/-l.sum()) if -l.sum()>0 else np.inf,
                dd=dd,cons=mx,win=100*len(w)/len(r),sd=r.std(ddof=1))
parts=[pd.read_csv(rf"{C}\ts_fwd_signals_{s}.csv") for s in ("EURUSD","AUDUSD","GBPUSD")]
sig=pd.concat(parts,ignore_index=True)
sig["signal_t"]=pd.to_datetime(sig["signal_time"].astype(str),format="%Y.%m.%d %H:%M")
sig["spread_pips"]=sig.spread_pts/10.0
led=pd.read_csv("ms_led_fwd.csv"); led=led[led.state=="ok"].copy()
led["signal_t"]=pd.to_datetime(led["signal_t"]); led["entry_t"]=pd.to_datetime(led["entry_t"])
m=led.merge(sig[["symbol","signal_t","spread_pips"]].rename(columns={"symbol":"sym"}),
            on=["sym","signal_t"],how="left")
m["stop_pips"]=m.risk_price/1e-4
m=m.sort_values("entry_t").reset_index(drop=True)
arms={"v1 no gate":np.ones(len(m),bool),
      "v2a stop>=2":(m.stop_pips>=2).to_numpy(),
      "v2b stop>=2 & >=2x spread":((m.stop_pips>=2)&(m.stop_pips>=2*m.spread_pips)).to_numpy()}
print(f"{'arm':>30}{'n':>6}{'win%':>7}{'netEV':>9}{'totalR':>9}{'PF':>7}{'maxDD':>7}{'cons':>6}{'SD':>7}")
rows={}
for k,mask in arms.items():
    g=m[mask]; s=stats(g.net_r.to_numpy()); rows[k]=g
    print(f"{k:>30}{s['n']:>6}{s['win']:>7.2f}{s['ev']:>+9.4f}{s['tot']:>+9.1f}{s['pf']:>7.2f}{s['dd']:>7.2f}{s['cons']:>6}{s['sd']:>7.4f}")
print()
for k,g in rows.items():
    g.to_csv("ms_arm_"+k.split()[0]+".csv",index=False)
print("by pair, v2b:")
g=rows["v2b stop>=2 & >=2x spread"]
for s,x in g.groupby("sym"):
    q=stats(x.net_r.to_numpy()); print(f"  {s}: n {q['n']:3d} ev {q['ev']:+.4f} PF {q['pf']:.2f} DD {q['dd']:.2f}")
print("by year, v2b:")
for y,x in g.groupby(g.entry_t.dt.year):
    q=stats(x.net_r.to_numpy()); print(f"  {y}: n {q['n']:3d} ev {q['ev']:+.4f} total {q['tot']:+7.2f} win {q['win']:.1f}")
print()
print("slippage ladder (2 fills, adverse), netEV:")
print(f"{'arm':>30}"+"".join(f"{p:>9.2f}" for p in (0,.25,.5,.75,1.,1.25)))
for k,g in rows.items():
    rp=g.risk_price.to_numpy(float); base=g.net_r.to_numpy(float)
    out="".join(f"{stats(base-(2*p*1e-4)/rp)['ev']:>+9.4f}" for p in (0,.25,.5,.75,1.,1.25))
    print(f"{k:>30}"+out)
print()
print("maxDD ladder:")
print(f"{'arm':>30}"+"".join(f"{p:>9.2f}" for p in (0,.25,.5,.75,1.,1.25)))
for k,g in rows.items():
    rp=g.risk_price.to_numpy(float); base=g.net_r.to_numpy(float)
    out="".join(f"{stats(base-(2*p*1e-4)/rp)['dd']:>9.2f}" for p in (0,.25,.5,.75,1.,1.25))
    print(f"{k:>30}"+out)
