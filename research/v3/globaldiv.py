"""V3 – STRATEGY E: global market divergence / confirmation for MCX (hourly global data, Jul-2024 -> Dec-2026).

Pairs: GOLD ~ COMEX gold x USDINR, SILVER ~ COMEX silver x USDINR, CRUDEOIL ~ WTI x USDINR, COPPER ~ COMEX copper x USDINR.
(NATURALGAS: no Henry Hub data available -> not tested. Only hourly global bars exist, so 1-minute lead-lag cannot be tested.)
At each completed global hour [T, T+60) (UTC full hours = IST hh:30), with the bar known at T+60:
  fair-value return = global log return + USDINR log return over the hour; MCX return over the same hour from 3-minute bars;
  divergence = MCX return - fair-value return, in units of its own past standard deviation (previous 100 hours, no look-ahead).
  CATCHUP: |divergence| >= z -> trade MCX toward fair value (BUY if MCX lagged).  CONFIRM: global hour return >= z sd and MCX
  moved the same way by less than half -> trade with the global move.  z in {1, 1.5, 2, 2.5}.
Entry: MCX 3-minute bar opening at T+63 (3 minutes for the global print to arrive). Stop 1 x ATR14 of MCX 15-minute bars,
target k R (0.25 ... 2), stop first, exit at the session close. One trade per pair per hour. Costs as the MCX research.
Periods: TRAIN Jul-2024 -> Jun-2025 | VAL Jul-2025 -> Feb-2026 | TEST Mar -> Nov-2026.   python -m research.v3.globaldiv"""
from pathlib import Path

import numpy as np
import pandas as pd

from research.v3 import setups as S
from research.qr8 import data as D

IM = Path("/home/claude/rd/im"); OUT = Path(__file__).resolve().parents[1] / "v2" / "results"
PAIRS = {"GOLD": "COMEX_GOLD", "SILVER": "COMEX_SILVER", "CRUDEOIL": "WTI", "COPPER": "COMEX_COPPER"}


def g60(name):
    d = pd.read_parquet(IM / f"{name}_60m.parquet")
    t = pd.to_datetime(d.time, utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    d = d.assign(time=t).sort_values("time").drop_duplicates("time")
    d = d[d.time.dt.minute == 30]                         # complete UTC hours only (the last partial row is dropped below)
    # bars are stamped with their START: the close is only known one hour later -> index by the bar's END (no look-ahead)
    return d.assign(time=d.time + pd.Timedelta(hours=1)).set_index("time").close.iloc[:-1]


def run():
    fx = g60("USDINR"); rows = []
    for sym, gname in PAIRS.items():
        x, step, start = S.load_exec(sym)
        b15 = S.signal_bars(x, 15, start); C = S.context(b15, 15)
        atr15 = pd.Series(C["atr"], index=b15.end)       # known at the 15-min bar's end
        gl = g60(gname)
        t = x.time.to_numpy(); o, h, l, c = (x[k].to_numpy(float) for k in ("open", "high", "low", "close")); day = x.day.to_numpy()
        last = pd.Series(np.arange(len(t))).groupby(day).transform("max").to_numpy()
        px = pd.Series(c, index=x.time)
        H = pd.DataFrame(dict(g=gl)).join(fx.rename("fx"), how="left")
        H["gr"] = np.log(H.g).diff(); H["fxr"] = np.log(H.fx).diff()
        H = H[(H.index.to_series().diff() == pd.Timedelta(hours=1))]
        mstart = px.reindex(H.index - pd.Timedelta(hours=1), method="ffill", tolerance=pd.Timedelta(minutes=3)).to_numpy()
        mend = px.reindex(H.index, method="ffill", tolerance=pd.Timedelta(minutes=3)).to_numpy()
        H["mr"] = np.log(mend / mstart)
        H["fv"] = H.gr + H.fxr.fillna(0)
        H["div"] = H.mr - H.fv
        H["zdiv"] = H["div"] / H["div"].rolling(100, min_periods=50).std().shift(1)
        H["zg"] = H.fv / H.fv.rolling(100, min_periods=50).std().shift(1)
        H = H.dropna(subset=["zdiv", "zg", "mr"])
        for T0, r in H.iterrows():
            en = np.searchsorted(t, np.datetime64(T0 + pd.Timedelta(minutes=3)))
            if en >= len(t) or pd.Timestamp(t[en]) - T0 > pd.Timedelta(minutes=6):
                continue
            z = last[en]
            if z - en < 4:
                continue
            a = atr15.asof(T0)
            if not np.isfinite(a) or a <= 0:
                continue
            for setup, side, zz in (("CATCHUP", -np.sign(r.zdiv), abs(r.zdiv)), ("CONFIRM", np.sign(r.zg), abs(r.zg) if abs(r.mr) < 0.5 * abs(r.fv) and np.sign(r.mr) != -np.sign(r.fv) * 0 else 0)):
                if zz < 1 or side == 0:
                    continue
                E = o[en]; R = a
                fav = side * ((h if side > 0 else l)[en:z + 1] - E) / R; adv = side * ((l if side > 0 else h)[en:z + 1] - E) / R
                sh = np.flatnonzero(adv <= -1); ts = sh[0] if len(sh) else 10 ** 9
                rr = dict(sym=sym, time=T0, setup=setup, side=int(side), z=zz, cost_r=D.cost(sym) * E / R, close_r=float(side * (c[z] - E) / R), stopped=ts < 10 ** 9)
                for k in S.KS:
                    th = np.flatnonzero(fav >= k); tk = th[0] if len(th) else 10 ** 9; rr[f"hit{k}"] = float(tk < ts)
                rows.append(rr)
        print(sym, len(H), "hours", flush=True)
    T = pd.DataFrame(rows)
    T["per"] = np.select([T.time < "2025-07-01", T.time < "2026-03-01"], ["TRAIN", "VAL"], "TEST")
    out = []
    for (sym, setup), d in T.groupby(["sym", "setup"]):
        for zt in (1, 1.5, 2, 2.5):
            for k in S.KS:
                for p in ("TRAIN", "VAL", "TEST"):
                    x_ = d[(d.z >= zt) & (d.per == p)]
                    if not len(x_):
                        continue
                    hit = x_[f"hit{k}"] == 1
                    R = np.where(hit, k, np.where(x_.stopped, -1, x_.close_r.clip(-1, k))) - x_.cost_r
                    out.append(dict(sym=sym, setup=setup, z=zt, k=k, period=p, n=len(x_), hit=hit.mean(), net=R.mean(), gross=(R + x_.cost_r).mean(),
                                    be=(1 + x_.cost_r.median()) / (1 + k)))
    O = pd.DataFrame(out); O.to_csv(OUT / "v3_globaldiv.csv", index=False)
    return O


if __name__ == "__main__":
    O = run()
    P = O.pivot_table(index=["sym", "setup", "z", "k"], columns="period", values=["n", "hit", "be", "net"]).round(3)
    print("cells", len(P), "TRAIN net>0", int((P[("net", "TRAIN")] > 0).sum()), "TRAIN&VAL net>0", int(((P[("net", "TRAIN")] > 0) & (P[("net", "VAL")] > 0)).sum()),
          "all three", int(((P[("net", "TRAIN")] > 0) & (P[("net", "VAL")] > 0) & (P[("net", "TEST")] > 0)).sum()))
    print(P[(P[("net", "TRAIN")] > 0) & (P[("net", "VAL")] > 0)].to_string())
    print(O[O.k.isin([0.33, 0.5])].groupby(["setup", "k", "period"])[["hit", "be", "net", "gross"]].median().round(3).to_string())
