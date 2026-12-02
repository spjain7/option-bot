"""Owner 2-Dec-2026: "silver up 15000 points, no BUY call". Live 2h BUY rules (MOMO: momentum candle, stop 2 ATR, target 3 ATR;
EMAX 9/21 cross, stop 3 ATR, target 6 ATR; max 50 candles) require the daily trend up (EMA20 > EMA50 and close > EMA50 on the
previous session). Test, on GOLD / SILVER 2h candles Jul-2022..Dec-2026, a pre-registered TREND-CHANGE exception for BUY signals
when the daily trend is NOT up: (C) previous session closed above its daily EMA20 and above the session before's high, or
(D) price has risen >= 2 daily ATR from the lowest low of the last 10 sessions. Costs 0.04 % round trip.
python -m research.qr3.trend_change"""
import numpy as np
import pandas as pd
from research.qr import data as Q, signals as SG, ind as I


def sim(o, h, l, c, a, idx, k, r, maxh, brk):
    out = []; busy = -1; n = len(c)
    for i in idx:
        if i <= busy or i + 1 >= n:
            continue
        e = o[i + 1]; stop = e - k * a[i]; tgt = e + r * a[i]; risk = e - stop; res = None
        for j in range(i + 1, min(i + 1 + maxh, n)):
            if brk[j] and j > i + 1:
                res = ((c[j - 1] - e) / risk, j - 1); break
            if l[j] <= stop:
                res = (-1.0, j); break
            if h[j] >= tgt:
                res = ((tgt - e) / risk, j); break
        if res is None:
            j = min(i + maxh, n - 1); res = ((c[j] - e) / risk, j)
        out.append((i, res[0] - 0.0004 * e / risk)); busy = res[1]
    return out


def run():
    rows = []
    for sym in ("GOLD", "SILVER"):
        f = SG.context(sym, "2h")
        f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
        o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        a = f.atr.to_numpy(); brk = f.brk.to_numpy(bool)
        dd = Q.series(sym, "1d").set_index("day")
        e20 = dd.close.ewm(span=20, adjust=False).mean()
        prev = pd.DataFrame({"pc": dd.close, "de20": e20, "ph2": dd.high.shift(1), "ll10": dd.low.rolling(10).min()}).shift(1)
        j = f.join(prev, on="day")
        dtr = f.dtr.to_numpy()
        C = ((j.pc > j.de20) & (j.pc > j.ph2)).to_numpy()
        Dm = ((c - j.ll10.to_numpy()) >= 2 * f.datr.to_numpy())
        rng = h - l; body = np.abs(c - o); pos = (c - l) / np.where(rng > 0, rng, np.nan)
        e9, e21 = I.ema(c, 9), I.ema(c, 21)
        sigs = {"MOMO (stop 2 ATR, target 3 ATR)": ((body >= 1.5 * a) & (c > o) & (pos >= 0.8), 2.0, 3.0),
                "EMA 9/21 cross (stop 3 ATR, target 6 ATR)": ((e9 > e21) & (np.r_[False, e9[:-1] <= e21[:-1]]), 3.0, 6.0)}
        per = np.where(f.time < "2025-01-01", "Jul22-2024", np.where(f.time < "2026-01-01", "2025", "2026"))
        for nm, (m, k, r) in sigs.items():
            for fl, fm in (("A live: daily trend up", dtr == 1), ("B no daily filter", np.ones(len(c), bool)),
                           ("C exception: trend not up, prev close > EMA20 and > prior high", (dtr != 1) & C),
                           ("D exception: trend not up, >= 2 daily ATR above 10-day low", (dtr != 1) & Dm),
                           ("A + C", (dtr == 1) | ((dtr != 1) & C)), ("A + D", (dtr == 1) | ((dtr != 1) & Dm))):
                tr = sim(o, h, l, c, a, np.flatnonzero(m & fm), k, r, 50, brk)
                T = pd.DataFrame(tr, columns=["i", "R"]); T["per"] = per[T.i] if len(T) else []
                row = dict(sym=sym, signal=nm, filter=fl, n=len(T), win=(T.R > 0).mean() if len(T) else np.nan, meanR=T.R.mean() if len(T) else np.nan,
                           totalR=T.R.sum() if len(T) else 0)
                for p_ in ("Jul22-2024", "2025", "2026"):
                    g = T[T.per == p_]
                    row[f"{p_}_n"] = len(g); row[f"{p_}_mean"] = g.R.mean() if len(g) else np.nan
                rows.append(row)
    R = pd.DataFrame(rows)
    R.to_csv("research/qr3/results/trend_change_exception.csv", index=False)
    print(R.round(3).to_string())


if __name__ == "__main__":
    run()
