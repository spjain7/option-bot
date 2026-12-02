"""Owner 2-Dec-2026: "alert the BUY call also, with a clear message that it is against the daily trend, or when OI supports it".
Live MCX 2h BUY rules blocked by the daily-uptrend filter (MOMO: stop 2 ATR, target 3 ATR; EMA 9/21: stop 3 ATR, target 6 ATR;
max 50 candles). Their counter-trend signals (daily trend NOT up), Jul-2022..Dec-2026, with and without OI support from the
previous session's bhav OI (LB = price up + OI up = long build-up; OI up = OI rose).   python -m research.qr3.countertrend_oi"""
import numpy as np
import pandas as pd
from research.qr import signals as SG, ind as I
from research.qr3.trend_change import sim


def run():
    rows = []; trades = []
    for sym in ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"):
        f = SG.context(sym, "2h")
        f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
        o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        a = f.atr.to_numpy(); brk = f.brk.to_numpy(bool); dtr = f.dtr.to_numpy()
        lab = f.oilab.astype(str).to_numpy(); doi = f.doi.to_numpy(float)
        rng = h - l; body = np.abs(c - o); pos = (c - l) / np.where(rng > 0, rng, np.nan)
        e9, e21 = I.ema(c, 9), I.ema(c, 21)
        sigs = {"MOMO": ((body >= 1.5 * a) & (c > o) & (pos >= 0.8), 2.0, 3.0),
                "EMA921": ((e9 > e21) & np.r_[False, e9[:-1] <= e21[:-1]], 3.0, 6.0)}
        per = np.where(f.time < "2025-01-01", "Jul22-2024", np.where(f.time < "2026-01-01", "2025", "2026"))
        for nm, (m, k, r) in sigs.items():
            for fl, fm in (("live: daily trend up", dtr == 1),
                           ("counter-trend: all", dtr != 1),
                           ("counter-trend + long build-up (prev day)", (dtr != 1) & (lab == "LB")),
                           ("counter-trend + OI up (prev day)", (dtr != 1) & (doi > 0)),
                           ("counter-trend + OI down (prev day)", (dtr != 1) & (doi < 0))):
                tr = sim(o, h, l, c, a, np.flatnonzero(m & fm), k, r, 50, brk)
                T = pd.DataFrame(tr, columns=["i", "R"])
                T["per"] = per[T.i.to_numpy()] if len(T) else []
                row = dict(sym=sym, signal=nm, filter=fl, n=len(T), win=(T.R > 0).mean() if len(T) else np.nan,
                           meanR=T.R.mean() if len(T) else np.nan, totalR=T.R.sum())
                for p_ in ("Jul22-2024", "2025", "2026"):
                    g = T[T.per == p_]; row[f"{p_}_n"] = len(g); row[f"{p_}_mean"] = g.R.mean() if len(g) else np.nan
                rows.append(row)
                trades.append(T.assign(sym=sym, signal=nm, filter=fl))
    R = pd.DataFrame(rows); R.to_csv("research/qr3/results/countertrend_oi.csv", index=False)
    A = pd.concat(trades)
    pooled = A.groupby(["filter"]).R.agg(n="size", win=lambda x: (x > 0).mean(), meanR="mean", totalR="sum")
    pooled_y = A.groupby(["filter", "per"]).R.agg(n="size", meanR="mean").unstack()
    print(R.round(3).to_string()); print(pooled.round(3)); print(pooled_y.round(3))
    pooled.to_csv("research/qr3/results/countertrend_oi_pooled.csv")


if __name__ == "__main__":
    run()
