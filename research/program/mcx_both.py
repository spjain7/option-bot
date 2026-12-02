"""MCX-BOTH-001 (02-Dec-2026, owner: "find a way for GOLD SILVER CRUDE COPPER ZINC so we don't miss – all commodities, both sides").
All live MCX rules are BUY-only with a daily-uptrend filter, so falls and bounces inside a downtrend produce no call.
This tests BUY and SELL versions of the same rule families on every commodity:
  BO     close beyond the 20-candle high (BUY) / low (SELL)
  PULL   trend pullback: daily trend on the trade side, price came back to the candle EMA20 within 3 candles and the
         candle closes back beyond EMA9 in the trend direction with a candle body on that side ("sell the failed rally" /
         "buy the dip")
  EMAX   EMA9 crosses EMA21
  MOMO   candle range >= 1.5 ATR, close in the outer 25 %
  MACD0  MACD crosses its signal line on the trend side of zero (BUY above 0, SELL below 0)
Timeframes 1h / 2h / 4h (09:00-anchored session candles) and daily. Filters: any · ALIGN (daily trend = trade side)
· NOTAGAINST (daily trend not opposite). Daily trend = EMA20 vs EMA50 and close vs EMA50 on daily candles, known at
yesterday's close. Trade: next candle's open, stop 1.5 ATR(tf) (checked first), targets 1R / 2R / 3R, time exit
(1h 24 · 2h 24 · 4h 20 · 1d 15 candles), one trade at a time per rule / side / commodity, costs 0.04 % round trip.
Data: Angel continuous hourly MCX bars, Jul-2022 .. 21-Oct-2026 (research-data branch).
Periods P1 Jul-22..Dec-23 · P2 2024 · P3 2025..Oct-26.   python research/program/mcx_both.py"""
import sys
from multiprocessing import Pool
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = Path("/home/claude/rd/mcxang/research/data/angel/MCX")
OUT = ROOT / "research/program/results"
F = {"GOLD": "GOLD04DEC26FUT", "SILVER": "SILVER04DEC26FUT", "CRUDEOIL": "CRUDEOIL19NOV26FUT", "COPPER": "COPPER30OCT26FUT",
     "ZINC": "ZINC30OCT26FUT"}
COST = 0.0004
MAXH = {"1h": 24, "2h": 24, "4h": 20, "1d": 15}


def load(sym):
    d = pd.read_csv(SRC / f"{F[sym]}_ONE_HOUR.csv", parse_dates=["time"]).sort_values("time").drop_duplicates("time")
    d["day"] = d.time.dt.normalize()
    return d.reset_index(drop=True)


def resample(d, hours):
    if hours == 24:
        k = d.day
    else:
        k = d.day + pd.Timedelta("9h") + ((d.time - d.day - pd.Timedelta("9h")) // pd.Timedelta(f"{hours}h")) * pd.Timedelta(f"{hours}h")
    b = d.groupby(k.rename("key")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                       volume=("volume", "sum"), day=("day", "first")).reset_index()
    b.columns = ["time", "open", "high", "low", "close", "volume", "day"]
    return b


def feats(b):
    c, h, l, o = b.close, b.high, b.low, b.open
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    b["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    for n in (9, 20, 21):
        b[f"e{n}"] = c.ewm(span=n, adjust=False).mean()
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    b["macd"], b["sig"] = m, m.ewm(span=9, adjust=False).mean()
    return b


def daily_trend(d):
    D = resample(d, 24)
    c = D.close; e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    t = np.where((e20 > e50) & (c > e50), 1, np.where((e20 < e50) & (c < e50), -1, 0))
    return pd.Series(t, index=D.day).shift(1)          # known at yesterday's close


def signals(b, dtr):
    o, h, l, c, a = (b[x].values for x in ("open", "high", "low", "close", "atr"))
    e9, e20, e21, mc, sg = (b[x].values for x in ("e9", "e20", "e21", "macd", "sig"))
    n = len(c); S = {}
    hh = pd.Series(h).shift(1).rolling(20).max().values; ll = pd.Series(l).shift(1).rolling(20).min().values
    touch_up = pd.Series(h >= e20).rolling(3).max().values.astype(bool)      # rally reached EMA20 (for SELL)
    touch_dn = pd.Series(l <= e20).rolling(3).max().values.astype(bool)
    rg = np.maximum(h - l, 1e-9)
    for sd in (1, -1):
        S[("BO", sd)] = (c > hh) & (np.r_[True, c[:-1] <= hh[:-1]]) if sd > 0 else (c < ll) & (np.r_[True, c[:-1] >= ll[:-1]])
        if sd > 0:
            S[("PULL", sd)] = (dtr > 0) & touch_dn & (c > e9) & (np.r_[0, c[:-1]] <= np.r_[0, e9[:-1]]) & (c > o)
            S[("EMAX", sd)] = (e9 > e21) & (np.r_[0, e9[:-1]] <= np.r_[0, e21[:-1]])
            S[("MOMO", sd)] = (rg >= 1.5 * np.r_[np.nan, a[:-1]]) & ((c - l) / rg >= 0.75)
            S[("MACD0", sd)] = (mc > sg) & (np.r_[0, mc[:-1]] <= np.r_[0, sg[:-1]]) & (mc > 0)
        else:
            S[("PULL", sd)] = (dtr < 0) & touch_up & (c < e9) & (np.r_[0, c[:-1]] >= np.r_[0, e9[:-1]]) & (c < o)
            S[("EMAX", sd)] = (e9 < e21) & (np.r_[0, e9[:-1]] >= np.r_[0, e21[:-1]])
            S[("MOMO", sd)] = (rg >= 1.5 * np.r_[np.nan, a[:-1]]) & ((h - c) / rg >= 0.75)
            S[("MACD0", sd)] = (mc < sg) & (np.r_[0, mc[:-1]] >= np.r_[0, sg[:-1]]) & (mc < 0)
    rng = np.random.default_rng(len(c))
    for sd in (1, -1):
        S[("RAND", sd)] = rng.random(n) < 0.05                          # baseline: random candles (drift + costs)
    return {k: np.nan_to_num(v).astype(bool) for k, v in S.items()}


def sim(b, i, sd, maxh):
    o, h, l, c, a = b._o, b._h, b._l, b._c, b._a
    n = len(c)
    if i + 1 >= n or not a[i] > 0:
        return None
    e = o[i + 1]; R = 1.5 * a[i]; stop = e - sd * R
    out = {}; last = i + 1
    for tg in (1, 2, 3):
        T = e + sd * tg * R; px = None; j = i + 1
        while j < n:
            if j > i + 1 and sd * (o[j] - stop) <= 0:
                px = o[j]; break
            if (l[j] <= stop) if sd > 0 else (h[j] >= stop):
                px = stop; break
            if (h[j] >= T) if sd > 0 else (l[j] <= T):
                px = max(o[j], T) if (sd > 0 and j > i + 1) else (min(o[j], T) if j > i + 1 else T); break
            if j - (i + 1) >= maxh:
                px = c[j]; break
            j += 1
        if px is None:
            px, j = c[n - 1], n - 1
        out[f"{tg}R"] = sd * (px - e) / R - COST * e / R
        last = max(last, j)
    return out, last


def one(sym):
    d = load(sym); dtr_day = daily_trend(d)
    Dd = resample(d, 24).set_index("day"); pdh, pdl = Dd.high.shift(1), Dd.low.shift(1)
    try:
        ol = pd.read_parquet(f"/home/claude/rd/oilab_{sym}.parquet"); ol["next"] = pd.to_datetime(ol["next"]).dt.normalize()
        oil = ol.set_index("next").lab
    except Exception:
        oil = pd.Series(dtype=object)
    rows = []
    for tf, hrs in (("1h", 1), ("2h", 2), ("4h", 4), ("1d", 24)):
        b = feats(resample(d, hrs) if hrs > 1 else d[["time", "open", "high", "low", "close", "volume", "day"]].copy())
        dtr = b.day.map(dtr_day).fillna(0).values
        bpdh, bpdl = b.day.map(pdh).values, b.day.map(pdl).values
        blab = b.day.map(oil).values
        b._o, b._h, b._l, b._c, b._a = (b[x].values for x in ("open", "high", "low", "close", "atr"))
        S = signals(b, dtr)
        for (nm, sd), m in S.items():
            for flt in ("any", "ALIGN", "NOTAGAINST"):
                ok = m & (dtr == sd if flt == "ALIGN" else (dtr != -sd if flt == "NOTAGAINST" else True))
                busy = -1
                for i in np.flatnonzero(ok):
                    if i < 60 or i <= busy:
                        continue
                    r = sim(b, i, sd, MAXH[tf])
                    if r is None:
                        continue
                    res, last = r; busy = last
                    for tg, v in res.items():
                        beyond = (b._c[i] > bpdh[i]) if sd > 0 else (b._c[i] < bpdl[i])
                        rows.append((sym, tf, nm, sd, flt, b.time.iat[i], tg, v, int(dtr[i]), bool(beyond), blab[i]))
    return rows


def main():
    import warnings; warnings.filterwarnings("ignore")
    with Pool(2) as p:
        rows = sum(p.map(one, list(F)), [])
    T = pd.DataFrame(rows, columns=["sym", "tf", "rule", "side", "flt", "t", "tgt", "R", "dtr", "beyond_pd", "oilab"])
    T["per"] = np.where(T.t < "2024-01-01", "P1", np.where(T.t < "2025-01-01", "P2", "P3"))
    T.to_parquet(OUT / "mcx_both_trades.parquet")
    g = T.groupby(["tf", "rule", "side", "flt", "tgt"])
    S = g.R.agg(n="size", win=lambda x: round(100 * (x > 0).mean()), R="mean").round(3)
    for p in ("P1", "P2", "P3"):
        S[p] = T[T.per == p].groupby(["tf", "rule", "side", "flt", "tgt"]).R.mean().round(3)
    for s in F:
        S[s] = T[T.sym == s].groupby(["tf", "rule", "side", "flt", "tgt"]).R.mean().round(2)
    S["syms+"] = (S[list(F)] > 0).sum(axis=1)
    S["PASS"] = (S[["P1", "P2", "P3"]].min(axis=1) > 0) & (S.R >= 0.08) & (S.n >= 60) & (S["syms+"] >= 4)
    S = S.reset_index(); S.to_csv(OUT / "mcx_both_summary.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print(S[S.PASS].sort_values(["side", "R"], ascending=[True, False]).to_string(index=False))


if __name__ == "__main__":
    main()
