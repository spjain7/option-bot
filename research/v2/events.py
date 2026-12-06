"""V2 Phase 3-4 – market-movement event table (no strategy assumed).

For EVERY eligible bar (signal at a completed bar's close, entry at the next bar's open, same session only) and both
directions it records what happened next and what was known before entry.

Execution grid = 5-minute bars (finest series common to all instruments). Signal timeframes 5m / 15m / 30m are built from
it; a 15m/30m signal fires at its bar close and is executed on the 5m grid.
  R      = 1 x ATR14 of the signal timeframe (risk unit; target/stop in R)
  hit k  = price reaches entry +/- k R before entry -/+ 1R (stop first when one 5m bar touches both), k in 0.25..2
  close  = exit at the session's last 5m bar if neither (intraday only, nothing carried overnight)
  MFE / MAE (in R) to session end, return after 5..120 min and to session close (R)
Features (all from bars <= signal bar): time of day, gap, prev-day / prev-week H/L location, opening-range location,
VWAP deviation and slope, time-of-day relative volume, sweeps of prev-day H/L, compression, momentum, candle shape,
daily trend, distance to the day's high/low.

  python -m research.v2.events SYMBOL [tf]   -> /home/claude/rd/v2/ev_{SYM}_{tf}.parquet"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D

RD = Path("/home/claude/rd/v2"); RD.mkdir(parents=True, exist_ok=True)
MCX = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
IDX = ["NIFTY", "BANKNIFTY"]
KS = [0.25, 0.5, 0.75, 1.0, 1.5, 2.0]
FWD_MIN = [5, 10, 15, 30, 60, 120]
TF_MIN = {"5m": 5, "15m": 15, "30m": 30}


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def base5(sym):
    d = D.m5(sym).copy()
    d = d[["time", "open", "high", "low", "close", "volume"]].sort_values("time").reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    if sym not in MCX:                                   # NSE regular session only
        t = d.time.dt.strftime("%H:%M"); d = d[(t >= "09:15") & (t < "15:30")].reset_index(drop=True)
    return d


def to_tf(d5, tf):
    m = TF_MIN[tf]
    if m == 5:
        b = d5.copy(); b["last5"] = np.arange(len(d5)); return b
    start = d5.groupby("day").time.transform("min")
    k = start + ((d5.time - start) // pd.Timedelta(minutes=m)) * pd.Timedelta(minutes=m)
    g = d5.assign(k=k, i5=np.arange(len(d5))).groupby("k")
    b = g.agg(time=("time", "first"), open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
              volume=("volume", "sum"), day=("day", "first"), last5=("i5", "max")).reset_index(drop=True)
    return b


def features(b, tf):
    o, h, l, c, v = (b[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    n = len(c); day = b.day.to_numpy()
    pc = np.r_[c[0], c[:-1]]
    atr = rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), 14)
    first = np.r_[True, day[1:] != day[:-1]]
    sid = np.cumsum(first) - 1                              # session number
    pos = np.arange(n) - np.flatnonzero(first)[sid]         # bar number inside the session
    # daily aggregates
    dd = b.groupby("day").agg(dh=("high", "max"), dl=("low", "min"), do=("open", "first"), dc=("close", "last"))
    dd["pdh"], dd["pdl"], dd["pdc"] = dd.dh.shift(1), dd.dl.shift(1), dd.dc.shift(1)
    dd["trend"] = (dd.dc > dd.dc.rolling(20).mean()).astype(float).shift(1)
    dd["pwh"] = dd.dh.rolling(5).max().shift(1); dd["pwl"] = dd.dl.rolling(5).min().shift(1)
    dd["datr"] = (dd.dh - dd.dl).rolling(14).mean().shift(1)
    m = dd.reindex(day)
    pdh, pdl, pdc, pwh, pwl, datr = (m[x].to_numpy() for x in ("pdh", "pdl", "pdc", "pwh", "pwl", "datr"))
    do = m["do"].to_numpy()
    # running session stats up to and including bar i
    s = pd.Series
    run_h = s(h).groupby(sid).cummax().to_numpy(); run_l = s(l).groupby(sid).cummin().to_numpy()
    tp = (h + l + c) / 3
    cv = s(v).groupby(sid).cumsum().to_numpy(); cpv = s(tp * v).groupby(sid).cumsum().to_numpy()
    vwap = np.where(cv > 0, cpv / np.where(cv > 0, cv, 1), np.nan)
    vw_lag = s(vwap).groupby(sid).shift(3).to_numpy()
    # opening range = first 30 minutes
    nor = max(1, 30 // TF_MIN[tf])
    orh = s(np.where(pos < nor, h, np.nan)).groupby(sid).transform("max").to_numpy()
    orl = s(np.where(pos < nor, l, np.nan)).groupby(sid).transform("min").to_numpy()
    or_ready = pos >= nor - 1
    orh = np.where(or_ready, orh, np.nan); orl = np.where(or_ready, orl, np.nan)
    # time-of-day relative volume (same slot, previous 20 sessions)
    slot = b.time.dt.strftime("%H:%M").to_numpy()
    sv = pd.DataFrame(dict(slot=slot, v=v)); avg = sv.groupby("slot").v.transform(lambda x: x.shift(1).rolling(20, min_periods=5).mean())
    rvol = v / avg.to_numpy()
    # compression: range of last 6 bars vs ATR ; NR7 on the signal bar
    rng6 = s(h).rolling(6).max().to_numpy() - s(l).rolling(6).min().to_numpy()
    rg = h - l; nr7 = rg <= s(rg).rolling(7).min().to_numpy()
    sma20 = s(c).rolling(20).mean().to_numpy()
    F = dict(
        tod=pos, gap=(do - pdc) / datr,
        x_pdh=(c - pdh) / atr, x_pdl=(c - pdl) / atr, x_pwh=(c - pwh) / atr, x_pwl=(c - pwl) / atr,
        sweep_pdl=((run_l < pdl) & (c > pdl)).astype(float), sweep_pdh=((run_h > pdh) & (c < pdh)).astype(float),
        x_orh=(c - orh) / atr, x_orl=(c - orl) / atr,
        vwap_dev=(c - vwap) / atr, vwap_slope=(vwap - vw_lag) / atr,
        rvol=rvol, comp6=rng6 / atr, nr7=nr7.astype(float),
        mom3=(c - s(c).shift(3).to_numpy()) / atr, mom1=(c - pc) / atr,
        body=(c - o) / np.where(rg > 0, rg, np.nan), upw=(h - np.maximum(o, c)) / np.where(rg > 0, rg, np.nan),
        dnw=(np.minimum(o, c) - l) / np.where(rg > 0, rg, np.nan),
        dtrend=m["trend"].to_numpy(), x_sma20=(c - sma20) / atr,
        from_dh=(run_h - c) / atr, from_dl=(c - run_l) / atr, day_rng=(run_h - run_l) / datr,
    )
    return F, atr, sid


def outcomes(d5, b, atr, side):
    """per signal bar of b: entry = open of the next 5m bar after the signal bar's last 5m bar, same session."""
    o5, h5, l5, c5 = (d5[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    day5 = d5.day.to_numpy(); n5 = len(o5)
    last_of_day = np.r_[day5[1:] != day5[:-1], True]
    end_idx = np.zeros(n5, int); j = n5 - 1
    for i in range(n5 - 1, -1, -1):
        if last_of_day[i]:
            j = i
        end_idx[i] = j
    ent = b["last5"].to_numpy() + 1
    nb = len(b)
    ok = ent < n5
    ent_c = np.clip(ent, 0, n5 - 1)
    ok &= day5[ent_c] == b.day.to_numpy()                   # same session
    ok &= np.isfinite(atr) & (atr > 0)
    ok &= end_idx[ent_c] - ent_c >= 2                        # at least 3 bars left to trade
    E = o5[ent_c]; R = atr
    out = {f"hit{k}": np.full(nb, np.nan) for k in KS}
    out.update({f"t{k}": np.full(nb, np.nan) for k in KS})
    stop_t = np.full(nb, np.nan)
    mfe = np.full(nb, np.nan); mae = np.full(nb, np.nan); cls = np.full(nb, np.nan)
    fwd = {m: np.full(nb, np.nan) for m in FWD_MIN}
    for i in np.flatnonzero(ok):
        a, z = ent_c[i], end_idx[ent_c[i]]
        e, r = E[i], R[i]
        fav = side * ((h5 if side > 0 else l5)[a:z + 1] - e) / r
        adv = side * ((l5 if side > 0 else h5)[a:z + 1] - e) / r
        # stop (1R) first touch; gap through stop at a later bar's open counts too
        st_hit = np.flatnonzero(adv <= -1.0)
        ts = st_hit[0] if len(st_hit) else 10 ** 9
        stop_t[i] = ts if ts < 10 ** 9 else np.nan
        for k in KS:
            th = np.flatnonzero(fav >= k)
            tk = th[0] if len(th) else 10 ** 9
            # stop first when both happen on the same bar (conservative)
            out[f"hit{k}"][i] = float(tk < ts)
            out[f"t{k}"][i] = tk if tk < ts else np.nan
        mfe[i] = fav.max(); mae[i] = adv.min(); cls[i] = side * (c5[z] - e) / r
        for m_ in FWD_MIN:
            q = a + m_ // 5 - 1
            fwd[m_][i] = side * (c5[min(q, z)] - e) / r
    out.update(mfe=mfe, mae=mae, close_r=cls, stop_t=stop_t, entry=E, R=R, valid=ok.astype(float))
    out.update({f"r{m}m": fwd[m] for m in FWD_MIN})
    return out


def build(sym, tf="15m"):
    d5 = base5(sym)
    b = to_tf(d5, tf)
    F, atr, sid = features(b, tf)
    cols = dict(time=b.time.to_numpy(), day=b.day.to_numpy(), close=b.close.to_numpy(), atr=atr)
    cols.update(F)
    base = pd.DataFrame(cols)
    parts = []
    for side in (1, -1):
        O = outcomes(d5, b, atr, side)
        x = base.copy(); x["side"] = side
        for k_, v_ in O.items():
            x[k_] = v_
        parts.append(x[x.valid == 1])
    ev = pd.concat(parts, ignore_index=True)
    ev["sym"] = sym; ev["tf"] = tf
    ev["cost_r"] = D.cost(sym) * ev.entry / ev.R            # round-trip cost in R units
    ev.to_parquet(RD / f"ev_{sym.replace('&', '_')}_{tf}.parquet")
    return ev


if __name__ == "__main__":
    s = sys.argv[1]; tf = sys.argv[2] if len(sys.argv) > 2 else "15m"
    e = build(s, tf)
    print(s, tf, len(e), e.time.min(), e.time.max())
