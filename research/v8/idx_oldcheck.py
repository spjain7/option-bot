"""IDX-OLD-001 – independent check on 2010..Feb-2023 (not used by any 2023-26 search) of the two NIFTY/BANKNIFTY leads:
 A) hourly shooting star SELL while the daily trend is up (BANKNIFTY lead from NIFTY-H1-COMBO run on BANKNIFTY):
    hourly candle (10:15..14:15 close) with upper wick >= 2x body, lower wick <= 30 % of range, range >= 0.8x avg of last 20
    hourly ranges; yesterday's close above its 20-day mean. Target / stop 0.39 % of price (= 100 NIFTY / 230 BANKNIFTY points
    today), else exit at the close.
 B) 12:15 day-trend (NIFTY lead from DTC-ALL-001): 12:15 close >= 0.3 daily ATR from the open, 60-min trend agrees, VWAP side
    agrees; stop 0.3 ATR, exit 15:20; both sides.
Data: research.qr8 5m futures (back-adjusted, % moves fine). Cost 0.025 % + 1 point/side (scaled)."""
import numpy as np
import pandas as pd
from research.v8 import nifty_intraday as N


def shooting_star(sym, end="2023-03-01"):
    from research.qr8 import data as D
    d = D.m5(sym)[["time", "open", "high", "low", "close"]]; d = d[d.time < end].copy(); d["day"] = d.time.dt.normalize()
    Dd = N.daily(d); out = []; prev = None
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        if day not in Dd.index or len(g) < 40:
            prev = None; continue
        t = pd.DatetimeIndex(g.time); tm = np.asarray(t.hour * 60 + t.minute); b = (tm - tm[0]) // 60
        x = pd.DataFrame(dict(b=b, o=g.open, h=g.high, l=g.low, c=g.close, i=np.arange(len(g))))
        H = x.groupby("b").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), i5=("i", "max"))
        A_ = pd.concat([prev, H]) if prev is not None else H; k0 = len(A_) - len(H)
        rg = (A_.h - A_.l).to_numpy(); avg = pd.Series(rg).rolling(20, min_periods=5).mean().shift().to_numpy()
        O, Hh, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        if Dd.at[day, "trend"] > 0:
            for j in range(k0, len(A_)):
                hb = j - k0
                if hb < 0 or hb > 4:
                    continue
                o, h, l, c = A_.o.iloc[j], A_.h.iloc[j], A_.l.iloc[j], A_.c.iloc[j]; r = max(h - l, 1e-9); bd = abs(c - o)
                if np.isfinite(avg[j]) and (h - max(c, o)) >= 2 * bd and (min(c, o) - l) <= 0.3 * r and r >= 0.8 * avg[j]:
                    i = int(H.i5.iloc[hb]) + 1
                    if i < len(O):
                        e = O[i]; k = 0.0039 * e
                        res = N.sim(O, Hh, L, C, i, -1, e + k, 1.0)
                        if res:
                            out.append((day, res[1]))
                        break
        prev = H
    return pd.DataFrame(out, columns=["day", "R"])


if __name__ == "__main__":
    for sym in ("BANKNIFTY", "NIFTY"):
        T = shooting_star(sym); y = T.groupby(T.day.dt.year).R.mean().round(2)
        print(f"A) {sym} shooting star SELL, trend up, 2010-Feb23: n={len(T)} avgR={T.R.mean():+.3f} win={(T.R > 0).mean():.0%} "
              f"years+ {(y > 0).sum()}/{len(y)}  {y.to_dict()}")
