"""MCX-INTRA-002 (02-Dec-2026): the live MCX day-trend rule (alerts/mcx_dtc: checkpoints 13:00 / 17:00, 60m EMA20/50 trend,
price beyond the day's VWAP and >= 0.3 daily ATR beyond the open, not against the daily trend, BUY only after yesterday's OI
rose, stop 0.5 daily ATR, square-off 23:00) replayed on 1-hour candles for GOLD SILVER CRUDEOIL COPPER ZINC, Jul-2022..Oct-2026.
Question: should the rule (live for GOLD / SILVER only) also run on CRUDEOIL / COPPER / ZINC?  Costs 0.04 % round trip.
python research/program/mcx_dtc_all.py"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from research.program import mcx_both as MB  # noqa: E402
COST = 0.0004
rows = []
for sym in ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"):
    d = MB.load(sym); d = d[(d.time.dt.hour >= 9) & (d.time.dt.hour <= 23)].reset_index(drop=True)
    c = d.close; d["e20"], d["e50"] = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    D = MB.resample(d, 24).set_index("day")
    tr = np.maximum(D.high - D.low, np.maximum((D.high - D.close.shift()).abs(), (D.low - D.close.shift()).abs()))
    D["atr"] = tr.rolling(14).mean().shift(1)
    cD = D.close; e20, e50 = cD.ewm(span=20, adjust=False).mean(), cD.ewm(span=50, adjust=False).mean()
    D["dtr"] = pd.Series(np.where((e20 > e50) & (cD > e50), 1, np.where((e20 < e50) & (cD < e50), -1, 0)), index=D.index).shift(1)
    try:
        ol = pd.read_parquet(f"/home/claude/rd/oilab_{sym}.parquet"); ol["next"] = pd.to_datetime(ol["next"]).dt.normalize()
        doi = ol.set_index("next").doi
    except Exception:
        doi = pd.Series(dtype=float)
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        if len(g) < 8 or g.time.dt.hour.iat[0] != 9 or day not in D.index:
            continue
        a, dtr = D.at[day, "atr"], D.at[day, "dtr"]
        if not (a == a and a > 0):
            continue
        oi_prev = doi.get(day, np.nan)
        for cp in (13, 17):
            upto = g[g.time.dt.hour < cp]                       # candles completed by the checkpoint
            rest = g[g.time.dt.hour >= cp].reset_index(drop=True)
            if len(upto) < 3 or rest.empty:
                continue
            tp = (upto.high + upto.low + upto.close) / 3; v = upto.volume.clip(lower=1)
            vwap = float((tp * v).sum() / v.sum()); close = float(upto.close.iat[-1]); op = float(g.open.iat[0])
            e20_, e50_ = float(upto.e20.iat[-1]), float(upto.e50.iat[-1])
            t60 = 1 if (e20_ > e50_ and close > e50_) else (-1 if (e20_ < e50_ and close < e50_) else 0)
            for s in (1, -1):
                if not (t60 == s and s * (close - vwap) > 0 and s * (close - op) >= 0.3 * a):
                    continue
                if dtr == -s:
                    continue
                oi_block = s > 0 and oi_prev == oi_prev and oi_prev < 0
                e = float(rest.open.iat[0]); R = 0.5 * a; stop = e - s * R; px = None
                for k in range(len(rest)):
                    o_, h_, l_, c_ = rest.open.iat[k], rest.high.iat[k], rest.low.iat[k], rest.close.iat[k]
                    if k > 0 and s * (o_ - stop) <= 0:
                        px = o_; break
                    if (l_ <= stop) if s > 0 else (h_ >= stop):
                        px = stop; break
                    if rest.time.dt.hour.iat[k] >= 22:
                        px = c_; break
                if px is None:
                    px = float(rest.close.iat[-1])
                rows.append((sym, day, cp, "BUY" if s > 0 else "SELL", oi_block, s * (px - e) / R - COST * e / R))
                break
T = pd.DataFrame(rows, columns=["sym", "day", "cp", "side", "oi_block", "R"])
T["per"] = np.where(T.day < "2024-01-01", "P1", np.where(T.day < "2025-01-01", "P2", "P3"))
T = T[~T.oi_block]                                               # as live: BUY only after an OI rise (or OI unknown)
st = lambda g: pd.Series(dict(n=len(g), win=round(100 * (g.R > 0).mean()), R=round(g.R.mean(), 3), tot=round(g.R.sum(), 1),  # noqa: E731
                              **{p: round(g[g.per == p].R.mean(), 2) for p in ("P1", "P2", "P3")}))
pd.set_option("display.width", 200)
print(T.groupby(["sym", "side"]).apply(st).to_string())
print(T.groupby("sym").apply(st).to_string())
T.to_csv(ROOT / "research/program/results/mcx_dtc_all.csv", index=False)
