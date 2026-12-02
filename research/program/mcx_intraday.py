"""MCX-INTRA-001 (02-Dec-2026, owner: "also find more intraday opportunity"). Intraday-only setups, BUY and SELL, on
GOLD SILVER CRUDEOIL COPPER ZINC, Angel continuous 1-hour MCX bars Jul-2022 .. 21-Oct-2026. Every trade is closed the same
session (exit at the close of the 22:00 candle ≈ 23:00 IST at the latest).
  ORB     close beyond the first hour's (09:00) high / low, entries 10:00-20:00
  PDHL    first close beyond yesterday's high / low, entries 10:00-21:00
  VWAPTR  checkpoints 13:00 / 17:00 / 19:00: 1h EMA20 vs EMA50 trend, close beyond the day's VWAP and >= 0.3 daily ATR beyond
          the day's open, all on the trade side (the live GOLD/SILVER day-trend rule, both sides, all commodities)
  USOPEN  the 18:00 or 19:00 candle (US open) with range >= 1.2 ATR(1h) and close in its outer 30 % -> continuation
  GAPGO   open gap >= 0.5 daily ATR and the first hour closes in the gap's direction -> continuation
  GAPFADE open gap >= 0.5 daily ATR and the first hour closes against the gap -> fade
Filters any / ALIGN (daily trend = side) / NOTAGAINST. Entry next candle's open; stop 1.2 ATR(1h); exits 1R / 2R / EOD.
Stop checked first; costs 0.04 % round trip; first signal per setup, side and day. Baseline: random candles 10:00-20:00
(same exits). Periods P1 Jul-22..Dec-23 · P2 2024 · P3 2025..Oct-26.   python research/program/mcx_intraday.py"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from research.program import mcx_both as MB  # noqa: E402

OUT = ROOT / "research/program/results"
COST = 0.0004
STOP = 1.2
SYMS = ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]


def prep(sym):
    d = MB.load(sym)
    d = d[(d.time.dt.hour >= 9) & (d.time.dt.hour <= 23)].reset_index(drop=True)
    c = d.close
    tr = pd.concat([d.high - d.low, (d.high - c.shift()).abs(), (d.low - c.shift()).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean().shift(1)            # known before the candle
    d["e20"], d["e50"] = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    tp = (d.high + d.low + d.close) / 3; v = d.volume.clip(lower=1)
    d["vwap"] = (tp * v).groupby(d.day).cumsum() / v.groupby(d.day).cumsum()
    D = MB.resample(d, 24).set_index("day")
    trD = pd.concat([D.high - D.low, (D.high - D.close.shift()).abs(), (D.low - D.close.shift()).abs()], axis=1).max(axis=1)
    D["datr"] = trD.ewm(alpha=1 / 14, adjust=False).mean()
    cD = D.close; e20, e50 = cD.ewm(span=20, adjust=False).mean(), cD.ewm(span=50, adjust=False).mean()
    D["trend"] = np.where((e20 > e50) & (cD > e50), 1, np.where((e20 < e50) & (cD < e50), -1, 0))
    P = D[["high", "low", "close", "datr", "trend"]].shift(1)                 # yesterday's values, known before today
    P.columns = ["pdh", "pdl", "pdc", "datr", "dtr"]
    d = d.join(P, on="day")
    return d


def sim(g, j, sd, stop_pts):
    """enter at the open of candle j of day-frame g; exits 1R / 2R / EOD (close of the 22:00 candle or the last one)."""
    o, h, l, c, hr = g._o, g._h, g._l, g._c, g._hr
    n = len(c); e = o[j]; R = stop_pts; stop = e - sd * R
    out = {}
    for tg in ("1R", "2R", "EOD"):
        T = None if tg == "EOD" else e + sd * (1 if tg == "1R" else 2) * R
        px = None
        for k in range(j, n):
            if k > j and sd * (o[k] - stop) <= 0:
                px = o[k]; break
            if (l[k] <= stop) if sd > 0 else (h[k] >= stop):
                px = stop; break
            if T is not None and ((h[k] >= T) if sd > 0 else (l[k] <= T)):
                px = T if k == j or sd * (o[k] - T) < 0 else o[k]; break
            if hr[k] >= 22:
                px = c[k]; break
        if px is None:
            px = c[n - 1]
        out[tg] = sd * (px - e) / R - COST * e / R
    return out


def day_signals(g, rng):
    o, h, l, c, a = g._o, g._h, g._l, g._c, g._a
    hr = g._hr; n = len(c)
    pdh, pdl, pdc, datr = g.pdh.iat[0], g.pdl.iat[0], g.pdc.iat[0], g.datr.iat[0]
    vw, e20, e50 = g.vwap.values, g.e20.values, g.e50.values
    sig = []                                                   # (setup, side, signal candle index)
    if not (np.isfinite(datr) and datr > 0 and hr[0] == 9 and n >= 6):
        return sig
    orh, orl = h[0], l[0]
    gap = (o[0] - pdc) / datr if np.isfinite(pdc) else 0.0
    done = set()

    def add(nm, sd, j):
        if (nm, sd) not in done and j + 1 < n:
            done.add((nm, sd)); sig.append((nm, sd, j))
    for j in range(1, n - 1):
        H = hr[j]
        for sd in (1, -1):
            if 10 <= H <= 20 and sd * (c[j] - (orh if sd > 0 else orl)) > 0:
                add("ORB", sd, j)
            if 10 <= H <= 21 and np.isfinite(pdh):
                lv = pdh if sd > 0 else pdl
                if sd * (c[j] - lv) > 0 and sd * (c[j - 1] - lv) <= 0:
                    add("PDHL", sd, j)
            if H in (12, 16, 18):                              # candle 12:00-13:00 etc. -> checkpoint at 13:00 / 17:00 / 19:00
                if sd * (e20[j] - e50[j]) > 0 and sd * (c[j] - vw[j]) > 0 and sd * (c[j] - o[0]) >= 0.3 * datr:
                    add("VWAPTR", sd, j)
            if H in (18, 19) and a[j] > 0:
                rg = h[j] - l[j]
                if rg >= 1.2 * a[j] and ((c[j] - l[j]) / rg >= 0.7 if sd > 0 else (h[j] - c[j]) / rg >= 0.7):
                    add("USOPEN", sd, j)
            if 10 <= H <= 20 and rng.random() < 0.08:
                add("RAND", sd, j)
    if abs(gap) >= 0.5:
        gs = 1 if gap > 0 else -1
        if gs * (c[0] - o[0]) > 0:
            add("GAPGO", gs, 0)
        elif gs * (c[0] - o[0]) < 0:
            add("GAPFADE", -gs, 0)
    return sig


def run(sym):
    d = prep(sym); rng = np.random.default_rng(11); rows = []
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        g._o, g._h, g._l, g._c, g._a = (g[x].values for x in ("open", "high", "low", "close", "atr"))
        g._hr = g.time.dt.hour.values
        dtr = g.dtr.iat[0] if len(g) else 0
        for nm, sd, j in day_signals(g, rng):
            a = g._a[j]
            if not a > 0:
                continue
            res = sim(g, j + 1, sd, STOP * a)
            for tg, v in res.items():
                rows.append((sym, day, nm, sd, int(dtr) if dtr == dtr else 0, g._hr[j], tg, v))
    return rows


def main():
    import warnings; warnings.filterwarnings("ignore")
    rows = sum((run(s) for s in SYMS), [])
    T = pd.DataFrame(rows, columns=["sym", "day", "setup", "side", "dtr", "hour", "tgt", "R"])
    T["per"] = np.where(T.day < "2024-01-01", "P1", np.where(T.day < "2025-01-01", "P2", "P3"))
    T.to_parquet(OUT / "mcx_intraday_trades.parquet")
    out = []
    for flt in ("any", "ALIGN", "NOTAGAINST"):
        m = T.R.notna() if flt == "any" else ((T.dtr == T.side) if flt == "ALIGN" else (T.dtr != -T.side))
        for (s, sd, tg), g in T[m].groupby(["setup", "side", "tgt"]):
            r = dict(setup=s, side="BUY" if sd > 0 else "SELL", flt=flt, tgt=tg, n=len(g), win=round(100 * (g.R > 0).mean()), R=round(g.R.mean(), 3))
            r.update({p: round(g[g.per == p].R.mean(), 3) for p in ("P1", "P2", "P3")})
            r.update({x: round(g[g.sym == x].R.mean(), 2) for x in SYMS})
            out.append(r)
    S = pd.DataFrame(out)
    B = S[S.setup == "RAND"].set_index(["side", "flt", "tgt"])
    S["base"] = [B.R.get((a, b, c_)) for a, b, c_ in zip(S.side, S.flt, S.tgt)]
    S["edge"] = (S.R - S.base).round(3)
    S["syms+"] = (S[SYMS] > 0).sum(axis=1)
    S["PASS"] = (S[["P1", "P2", "P3"]].min(axis=1) > 0) & (S.n >= 80) & (S["syms+"] >= 4) & (S.edge > 0.05) & (S.setup != "RAND")
    S.to_csv(OUT / "mcx_intraday_summary.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print("BASELINE\n", S[S.setup == "RAND"][["side", "flt", "tgt", "n", "win", "R", "P1", "P2", "P3"]].to_string(index=False))
    print("\nPASS\n", S[S.PASS].sort_values(["side", "R"], ascending=[True, False]).to_string(index=False))


if __name__ == "__main__":
    main()
