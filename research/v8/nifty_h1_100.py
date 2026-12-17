"""NIFTY-H1-100 – hourly intraday calls aiming for a 100-point NIFTY move (owner 17-Dec-2026). Research only.

Target = 100 points at today's level (25,700) = 0.39 % of price, scaled by price through history (100 points in 2008 was ~2 %).
Stops tried: 50 / 70 / 100 point-equivalents (0.195 / 0.27 / 0.39 %) and the signal hour's own extreme (max 100-pt eq).
Hourly bars built from NIFTY futures 5m bars (09:15-10:15, ..., 14:15-15:15; 15:15-15:30 is the last bar).
Signal at an hourly close 10:15 ... 14:15, entry at the next 5m open, stop first on a 5m bar touching both, else exit at the
session's last 5m close. One trade per setup per day. Cost 0.025 % + 1 point slippage each side. Same periods as
NIFTY-INTRA-001: TRAIN 2008-18, VALID 2019-22, TEST 2023-26.
Setups (hourly close):
  HBO5 / HBO10    close beyond the high/low of the previous 5 / 10 hourly bars (incl. yesterday's)
  FHB             close beyond the first hour's high/low (signal from 10:15 hour onward... i.e. 11:15+)
  PDH             close beyond yesterday's high/low
  BIG             strong candle: range >= 1.5 x avg of last 20 hourly ranges, body >= 60 % of range -> its direction
  EMAX            EMA 9 crosses EMA 21 on hourly closes
  RSIPB           RSI14 (hourly) dips below 40 (BUY) / above 60 (SELL) and the hour closes back beyond its open (reversal)
Filters: all / with the daily trend (prev close vs 20-day mean).
  python -m research.v8.nifty_h1_100"""
import numpy as np
import pandas as pd

from research.v8 import nifty_intraday as N

TGT = 100 / 25700
STOPS = {"50": 50 / 25700, "70": 70 / 25700, "100": 100 / 25700, "bar": None}


def hourly(g):
    t = pd.DatetimeIndex(g.time); tm = np.asarray(t.hour * 60 + t.minute)
    hb = (tm - 555) // 60                                                 # 09:15 = bucket 0
    x = pd.DataFrame(dict(b=hb, o=g.open.to_numpy(), h=g.high.to_numpy(), l=g.low.to_numpy(), c=g.close.to_numpy()))
    H = x.groupby("b").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"))
    last5 = x.reset_index().groupby("b")["index"].max()                  # 5m index of each hour's last bar
    H["i5"] = last5.to_numpy()
    return H


def run(sym="NIFTY"):
    d = N.load(sym); Dd = N.daily(d); rows = []
    prevH = None
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        if day not in Dd.index or len(g) < 40 or g.time.iloc[0].strftime("%H:%M") != "09:15":
            prevH = None; continue
        Dr = Dd.loc[day]; H = hourly(g)
        O, Hh, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        A = pd.concat([prevH, H]) if prevH is not None else H
        k0 = len(A) - len(H)
        c, h, l, o = A.c.to_numpy(), A.h.to_numpy(), A.l.to_numpy(), A.o.to_numpy()
        e9, e21 = pd.Series(c).ewm(span=9).mean().to_numpy(), pd.Series(c).ewm(span=21).mean().to_numpy()
        dl = np.diff(c, prepend=c[0]); up = pd.Series(np.maximum(dl, 0)).ewm(alpha=1 / 14).mean()
        dn = pd.Series(np.maximum(-dl, 0)).ewm(alpha=1 / 14).mean(); rsi = (100 - 100 / (1 + up / (dn + 1e-9))).to_numpy()
        rng = h - l; avg = pd.Series(rng).rolling(20, min_periods=5).mean().shift().to_numpy()
        fh, fl = H.h.iloc[0], H.l.iloc[0]
        done = set()
        for j in range(k0, len(A)):
            hb = j - k0
            if hb < 0 or hb > 4:                                          # signal hours closing 10:15 .. 14:15
                continue
            i = int(H.i5.iloc[hb]) + 1
            if i >= len(O):
                continue
            sig = []
            for nm, n in (("HBO5", 5), ("HBO10", 10)):
                if j >= n:
                    if c[j] > h[j - n:j].max():
                        sig.append((nm, 1))
                    elif c[j] < l[j - n:j].min():
                        sig.append((nm, -1))
            if hb >= 1:
                if c[j] > fh: sig.append(("FHB", 1))
                elif c[j] < fl: sig.append(("FHB", -1))
            if c[j] > Dr.ph: sig.append(("PDH", 1))
            elif c[j] < Dr.pl: sig.append(("PDH", -1))
            if np.isfinite(avg[j]) and rng[j] >= 1.5 * avg[j] and abs(c[j] - o[j]) >= 0.6 * rng[j]:
                sig.append(("BIG", int(np.sign(c[j] - o[j]))))
            if j >= 21:
                if e9[j] > e21[j] and e9[j - 1] <= e21[j - 1]: sig.append(("EMAX", 1))
                if e9[j] < e21[j] and e9[j - 1] >= e21[j - 1]: sig.append(("EMAX", -1))
            if j >= 15:
                if rsi[j - 1] < 40 and c[j] > o[j] and c[j] > c[j - 1]: sig.append(("RSIPB", 1))
                if rsi[j - 1] > 60 and c[j] < o[j] and c[j] < c[j - 1]: sig.append(("RSIPB", -1))
            for nm, side in sig:
                if (nm, side) in done:
                    continue
                done.add((nm, side)); e = O[i]
                for sk, sp in STOPS.items():
                    if sp is None:
                        ext = l[j] if side > 0 else h[j]
                        dist = min(abs(e - ext), STOPS["100"] * e)
                    else:
                        dist = sp * e
                    if dist <= 0:
                        continue
                    stop = e - side * dist
                    r = N.sim(O, Hh, L, C, i, side, stop, TGT * e / dist)
                    if r:
                        pts = r[0] * dist / e * 25700                        # move in today's NIFTY points
                        rows.append((day, nm, side, int(np.nan_to_num(Dr.trend)), sk, hb, r[0], r[1],
                                     r[0] >= TGT * e / dist - 1e-9, pts - (N.COST * 25700 + 2 * N.SLIP)))
        prevH = H
    T = pd.DataFrame(rows, columns=["day", "setup", "side", "trend", "stop", "hour", "gR", "nR", "hit100", "net_pts"])
    N.OUT.mkdir(parents=True, exist_ok=True); T.to_csv(N.OUT / "nifty_h1_100_trades.csv.gz", index=False)
    return T


def summary(T):
    T = T.copy(); T["per"] = ""
    for p, a, b in N.PER:
        T.loc[(T.day >= a) & (T.day <= b), "per"] = p
    out = []
    for flt in ("all", "with_trend"):
        X = T if flt == "all" else T[T.side == T.trend]
        for (s, sd, st), g in X.groupby(["setup", "side", "stop"]):
            row = dict(setup=s, side="BUY" if sd > 0 else "SELL", filt=flt, stop=st)
            for p, _, _ in N.PER:
                x = g[g.per == p]
                row[f"{p}_n"] = len(x)
                row[f"{p}_hit100"] = round(x.hit100.mean(), 2) if len(x) else np.nan
                row[f"{p}_pts"] = round(x.net_pts.mean(), 1) if len(x) else np.nan
            x = g[g.per == "TEST"].net_pts.to_numpy(); rng = np.random.default_rng(7)
            row["TEST_p5"] = round(np.percentile([rng.choice(x, len(x)).mean() for _ in range(2000)], 5), 1) if len(x) >= 10 else np.nan
            row["TEST_per_yr"] = round(len(x) / 3.9, 1)
            out.append(row)
    S = pd.DataFrame(out)
    S["pass"] = (S.TRAIN_pts > 3) & (S.VALID_pts > 3) & (S.TEST_pts > 3) & (S.TEST_p5 > 0) & \
                (S.TRAIN_n >= 100) & (S.VALID_n >= 40) & (S.TEST_n >= 40)
    S.to_csv(N.OUT / "nifty_h1_100_summary.csv", index=False)
    return S


if __name__ == "__main__":
    T = run(); S = summary(T)
    print(len(T), "trades,", len(S), "variants,", int(S["pass"].sum()), "pass")
    cols = ["setup", "side", "filt", "stop", "TRAIN_n", "TRAIN_hit100", "TRAIN_pts", "VALID_hit100", "VALID_pts",
            "TEST_n", "TEST_hit100", "TEST_pts", "TEST_p5", "TEST_per_yr", "pass"]
    print(S.sort_values(["pass", "TEST_pts"], ascending=False)[cols].head(25).to_string(index=False))
