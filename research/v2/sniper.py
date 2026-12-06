"""V2 SNIPER – the owner's 100-point intraday confirmation score (6-Dec-2026), backtested as given, then dissected.

Every completed 5/15/30-minute bar is scored for BUY and for SELL with objective, non-repainting rules (all inputs known at
the bar's close; daily levels from previous sessions only):
  HTF  15  higher-timeframe trend agrees: yesterday's daily close vs its 20-day average (BUY above / SELL below)
  LVL  20  at an important level: within 0.5 ATR of previous-day / previous-week / opening-range low (BUY) or high (SELL)
  SWP  20  liquidity sweep (traded through previous-day low and closed back above; SELL mirror) OR valid breakout
           (close beyond previous-day high / opening-range high by 0-1 ATR in the trade's direction)
  VOL  15  relative volume (same time of day, 20 sessions) >= 1.5x
  CDL  10  candle confirmation: body >= 50 % of range in the trade's direction, or rejection wick >= 50 % (BUY lower wick)
  VOLA 10  favourable volatility: today's range so far <= 1.0 x 14-day average daily range and 6-bar range >= 1 ATR
  TGT   5  room to target: >= 1.5 ATR to the next opposing level (previous-day high for BUY, low for SELL), or beyond it
  SES   5  favourable session: not the first 15 minutes and not the last 60 minutes of the session
Mandatory rejection regardless of score: round-trip cost > 0.30 R (liquidity / spread), session with < 90 % of its bars
(data), fewer than 3 bars left in the session.
Trade (same engine as all V2 work): entry next 5-minute open, stop 1 x ATR14(signal tf), target k R (0.75 / 1 / 1.5),
stop first when one bar touches both, else exit at the session close; first qualifying signal per instrument, side and
session; net of costs. Periods as discover.py (MCX TRAIN <= Jun-25 | VAL -> Mar-26 | TEST -> Dec-26; IDX/STK <= 2018 | 2019-20
| 2021-Feb-23) plus IDX Mar-2023 -> Dec-2026 on Angel 5-minute futures (used once before for the V2 family test).
  python -m research.v2.sniper"""
import glob
from pathlib import Path

import numpy as np
import pandas as pd

from research.v2 import events as EV, discover as DS

OUT = Path(__file__).parent / "results"
RD = EV.RD
W0 = dict(HTF=15, LVL=20, SWP=20, VOL=15, CDL=10, VOLA=10, TGT=5, SES=5)
KT = [0.75, 1.0, 1.5]
THR = [70, 75, 80, 85, 90, 95, 100]
MIN_SES = 15
CLOSE_SES = 60


def factors(E, side, tf):
    s = side; m = EV.TF_MIN[tf]
    near = lambda x: (np.abs(x) <= 0.5)
    f = {}
    dt = E["dtrend"].to_numpy()
    f["HTF"] = (dt == 1) if s > 0 else (dt == 0)
    if s > 0:
        f["LVL"] = near(E.x_pdl) | near(E.x_pwl) | near(E.x_orl)
        brk = ((E.x_pdh > 0) & (E.x_pdh <= 1)) | ((E.x_orh > 0) & (E.x_orh <= 1))
        f["SWP"] = (E.sweep_pdl == 1) | brk
        f["CDL"] = (E.body >= 0.5) | (E.dnw >= 0.5)
        f["TGT"] = (E.x_pdh <= -1.5) | (E.x_pdh > 0)
    else:
        f["LVL"] = near(E.x_pdh) | near(E.x_pwh) | near(E.x_orh)
        brk = ((E.x_pdl < 0) & (E.x_pdl >= -1)) | ((E.x_orl < 0) & (E.x_orl >= -1))
        f["SWP"] = (E.sweep_pdh == 1) | brk
        f["CDL"] = (E.body <= -0.5) | (E.upw >= 0.5)
        f["TGT"] = (E.x_pdl >= 1.5) | (E.x_pdl < 0)
    f["VOL"] = E.rvol >= 1.5
    f["VOLA"] = (E.day_rng <= 1.0) & (E.comp6 >= 1.0)
    mins = E.tod * m
    f["SES"] = (mins >= MIN_SES) & (E.bars_left_min > CLOSE_SES)
    return pd.DataFrame({k: np.asarray(v, bool) for k, v in f.items()}, index=E.index)


def load(g, tf, side, files=None):
    fs = files or [f for f in glob.glob(str(RD / f"ev_*_{tf}.parquet")) if DS.group(Path(f).stem[3:-len(tf) - 1].replace("M_M", "M&M")) == g]
    cols = ["sym", "time", "day", "side", "tod", "close_r", "stop_t", "cost_r", "dtrend", "x_pdl", "x_pwl", "x_orl", "x_pdh", "x_pwh",
            "x_orh", "sweep_pdl", "sweep_pdh", "body", "dnw", "upw", "rvol", "day_rng", "comp6"] + [f"hit{k}" for k in KT]
    E = pd.concat([pd.read_parquet(f, columns=cols, filters=[("side", "==", side)]) for f in fs], ignore_index=True)
    for c in cols[4:]:
        E[c] = E[c].astype("float32")
    E = E.sort_values(["sym", "time"]).reset_index(drop=True)
    E["per"] = DS.period(g, E.time) if files is None else "TEST2"
    last = E.groupby(["sym", "day"]).tod.transform("max")
    E["bars_left_min"] = (last - E.tod + 1) * EV.TF_MIN[tf]
    for k in KT:
        hit = E[f"hit{k}"] == 1; stopped = E.stop_t.notna() & ~hit
        E[f"R{k}"] = np.where(hit, k, np.where(stopped, -1.0, E.close_r.clip(-1, k))) - E.cost_r
    E["cost_ok"] = E.cost_r <= 0.30
    F = factors(E, side, tf)
    E["score"] = sum(F[k].astype(int) * w for k, w in W0.items())
    for k in W0:
        E["f_" + k] = F[k]
    return E


def first_per_day(E, mask):
    i = np.flatnonzero(mask.to_numpy() & E.cost_ok.to_numpy())
    if not len(i):
        return i
    gid = (E.sym.to_numpy()[i] + "|" + E.day.astype(str).to_numpy()[i])
    keep = np.r_[True, gid[1:] != gid[:-1]]
    return i[keep]


def summ(T, k):
    r = T[f"R{k}"].to_numpy(); w = T[f"hit{k}"].to_numpy()
    if not len(r):
        return dict(n=0)
    eq = np.cumsum(r); dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max())
    wins, loss = r[r > 0], r[r <= 0]
    months = max(1.0, (T.time.max() - T.time.min()).days / 30.4)
    st = 0; cur = 0
    for x in r <= 0:
        cur = cur + 1 if x else 0; st = max(st, cur)
    return dict(n=len(r), per_month=len(r) / months, hit=float(w.mean()), profitable=float((r > 0).mean()), exp=float(r.mean()),
                exp_2x=float((r - T.cost_r.to_numpy()).mean()), pf=float(wins.sum() / -loss.sum()) if loss.sum() < 0 else np.inf,
                max_dd=dd, worst_streak=st, avg_win=float(wins.mean()) if len(wins) else np.nan, avg_loss=float(loss.mean()) if len(loss) else np.nan)


def run(groups=("MCX", "IDX", "STK"), tfs=("5m", "15m", "30m"), tag="all"):
    rows, bands, sig_rows = [], [], []
    for g in groups:
        for tf in tfs:
            for side in (1, -1):
                E = load(g, tf, side)
                S = "BUY" if side > 0 else "SELL"
                # random baseline: first bar of the session after 15 min (any score)
                base = first_per_day(E, (E.tod * EV.TF_MIN[tf] >= MIN_SES) & (E.bars_left_min > CLOSE_SES))
                for per in ("TRAIN", "VAL", "TEST"):
                    for k in KT:
                        b = E.iloc[base]; b = b[b.per == per]
                        rows.append(dict(group=g, tf=tf, side=S, period=per, k=k, threshold="random", **summ(b, k)))
                for t in THR:
                    idx = first_per_day(E, E.score >= t)
                    T = E.iloc[idx]
                    for per in ("TRAIN", "VAL", "TEST"):
                        for k in KT:
                            rows.append(dict(group=g, tf=tf, side=S, period=per, k=k, threshold=t, **summ(T[T.per == per], k)))
                    if t == 70:
                        keep = ["sym", "time", "per", "score", "cost_r", "hit0.75", "hit1.0", "hit1.5", "R0.75", "R1.0", "R1.5"] + ["f_" + x for x in W0]
                        x = T[keep].copy(); x["group"], x["tf"], x["side"] = g, tf, S; sig_rows.append(x)
                # score bands on every eligible bar (not first-per-day): calibration of score -> probability
                el = E[E.cost_ok & (E.tod * EV.TF_MIN[tf] >= MIN_SES)]
                for per, d in el.groupby("per"):
                    for sc, dd in d.groupby("score"):
                        bands.append(dict(group=g, tf=tf, side=S, period=per, score=int(sc), n=len(dd), hit1=float(dd["hit1.0"].mean()),
                                          exp1=float(dd["R1.0"].mean()), hit075=float(dd["hit0.75"].mean())))
                print(g, tf, S, len(E), flush=True)
    R = pd.DataFrame(rows); R.to_csv(OUT / f"sniper_thresholds_{tag}.csv", index=False)
    pd.DataFrame(bands).to_csv(OUT / f"sniper_bands_{tag}.csv", index=False)
    pd.concat(sig_rows).to_parquet(RD / f"sniper_signals_{tag}.parquet")
    return R


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    run(tuple(a[0].split(",")), tuple(a[1].split(",")), a[2]) if a else run()
