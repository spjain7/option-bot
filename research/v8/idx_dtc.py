"""IDX-DTC-001 – does the live MCX GOLD/SILVER day-trend continuation rule (alerts/mcx_dtc.py) work on NIFTY / BANKNIFTY futures?
Owner 22-Dec-2026. Research only. Same rule, parameters NOT re-tuned: at the checkpoint 15-min close, 60-min trend agrees
(EMA20>EMA50 and close>EMA50 on completed hourly candles; mirror SELL), price beyond today's VWAP, price beyond today's open by
>= 0.3 x daily ATR(14); entry next 5m open, stop 0.5 x daily ATR, exit 15:20. Max 1 per checkpoint. NSE checkpoints 11:15 and
13:15 (MCX uses 13:00 / 17:00 in a 14.5-h session; tested both 11:15+13:15 and 12:15+14:15). Cost 0.025 % + 1 pt/side."""
import numpy as np
import pandas as pd
from research.v8 import nifty_intraday as N


def run(sym, cps):
    d = N.load(sym); Dd = N.daily(d); out = []
    for day, g in d.groupby("day"):
        if day not in Dd.index or len(g) < 40:
            continue
        a = Dd.at[day, "atr"]
        hist = d[(d.time < day) & (d.time >= day - pd.Timedelta(days=40))]
        h1 = pd.concat([hist, g]).set_index("time").close.resample("60min", offset="15min").last().dropna()
        t = g.time.dt.strftime("%H:%M").to_numpy(); O, H, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        vw = np.cumsum((H + L + C) / 3) / np.arange(1, len(C) + 1)
        for cp in cps:
            k = np.where(t == (pd.Timestamp(cp) - pd.Timedelta(minutes=5)).strftime("%H:%M"))[0]
            if not len(k) or k[0] + 1 >= len(O):
                continue
            k = k[0]; upto = g.time.iloc[k] + pd.Timedelta(minutes=5)
            hh = h1[h1.index + pd.Timedelta(minutes=60) <= upto]
            if len(hh) < 60:
                continue
            e20, e50 = hh.ewm(span=20).mean().iloc[-1], hh.ewm(span=50).mean().iloc[-1]; cl = hh.iloc[-1]
            tr = 1 if (e20 > e50 and cl > e50) else -1 if (e20 < e50 and cl < e50) else 0
            s = tr if tr and (C[k] - vw[k]) * tr > 0 and (C[k] - O[0]) * tr >= 0.3 * a else 0
            if not s:
                continue
            i = k + 1; stop = O[i] - s * 0.5 * a
            ex = np.where(t >= "15:20")[0]; last = ex[0] if len(ex) else len(C) - 1
            r = N.sim(O[:last + 1], H[:last + 1], L[:last + 1], C[:last + 1], i, s, stop, None)
            if r:
                out.append((day, cp, "BUY" if s > 0 else "SELL", r[1]))
    return pd.DataFrame(out, columns=["day", "cp", "side", "R"])


if __name__ == "__main__":
    for sym in ("NIFTY", "BANKNIFTY"):
        for cps in (("11:15", "13:15"), ("12:15", "14:15")):
            T = run(sym, cps); T["yr"] = T.day.dt.year
            y = T.groupby("yr").R.mean().round(2)
            print(f"{sym} {cps}: n={len(T)} avgR={T.R.mean():+.3f} win={(T.R > 0).mean():.0%} | 2023-26 n={len(T[T.yr >= 2023])} "
                  f"avgR={T[T.yr >= 2023].R.mean():+.3f} | years positive {(y > 0).sum()}/{len(y)}")
            print("   by year:", y.to_dict())
