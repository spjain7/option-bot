"""V2 Phase 2-3 summary: data coverage + unconditional movement statistics per instrument and timeframe.
python -m research.v2.coverage -> results/coverage.csv, results/base_rates.csv"""
import glob
from pathlib import Path
import numpy as np
import pandas as pd
from research.v2 import events as EV
from research.qr8 import data as D
OUT = Path(__file__).parent / "results"
rows, br = [], []
for s in EV.MCX + EV.IDX + D.BOT_STOCKS:
    d = EV.base5(s)
    days = d.day.nunique(); bpd = d.groupby("day").size()
    exp_days = len(pd.bdate_range(d.day.min(), d.day.max()))
    jump = (d.open / d.close.shift(1) - 1).abs()
    rows.append(dict(sym=s, first=d.time.min().date(), last=d.time.max().date(), bars_5m=len(d), sessions=days,
                     weekdays=exp_days, missing_pct=round(100 * (1 - days / exp_days), 1),
                     short_sessions=int((bpd < 0.6 * bpd.median()).sum()), gaps_gt3pct=int((jump > 0.03).sum()),
                     zero_vol_pct=round(100 * (d.volume <= 0).mean(), 1), cost_rt_pct=100 * D.cost(s)))
    for tf in ("5m", "15m", "30m"):
        f = EV.RD / f"ev_{s.replace('&', '_')}_{tf}.parquet"
        if not f.exists():
            continue
        e = pd.read_parquet(f)
        for side, g in e.groupby("side"):
            r = dict(sym=s, tf=tf, side="BUY" if side > 0 else "SELL", n=len(g), cost_R=g.cost_r.median())
            for k in EV.KS:
                r[f"hit{k}"] = g[f"hit{k}"].mean()
            r["breakeven_1to1"] = (1 + g.cost_r.median()) / 2
            r["med_t1R_min"] = 5 * g["t1.0"].median()
            r["mfe_med"] = g.mfe.median(); r["mae_med"] = g.mae.median()
            for m in EV.FWD_MIN:
                r[f"r{m}m"] = g[f"r{m}m"].mean()
            r["close_r"] = g.close_r.mean()
            br.append(r)
C = pd.DataFrame(rows); B = pd.DataFrame(br)
C.to_csv(OUT / "coverage.csv", index=False); B.round(4).to_csv(OUT / "base_rates.csv", index=False)
print(C.to_string()); print(B.groupby("tf")[["cost_R", "hit0.5", "hit1.0", "breakeven_1to1"]].median().round(3))
print(B[B.tf == "15m"][["sym", "side", "cost_R", "hit1.0", "breakeven_1to1"]].round(3).to_string())
