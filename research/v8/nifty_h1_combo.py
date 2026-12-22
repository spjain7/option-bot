"""NIFTY-H1-COMBO – owner 17-Dec-2026 "find setup by trying different combos which work for nifty". Same signals as
NIFTY-H1-OICANDLE; per call the 5m bar index at which +k / -k points is first touched (k = 50..200) so any target/stop pair is
resolved exactly. Search in search_combo().

NIFTY-H1-OICANDLE – owner 17-Dec-2026: "go with OI and chart setup or candlestick pattern". Same engine as NIFTY-H1-WIN plus
hourly candlestick setups and a daily OI filter (yesterday's NIFTY futures price change vs total OI change, all expiries,
NSE bhavcopy: long build-up / short build-up / short covering / long unwinding, said relative to the call's side).
Intraday OI exists only since 30-Oct-2026 (WebSocket recorder), too short to test.

NIFTY-H1-WIN – owner 17-Dec-2026: "try different strategies, give me winning calls only". Research only.

Win = NIFTY moves +100 points in the call's direction before -100 against (5m bars, -100 counted first on a tie), same day.
Raw contract prices (real points), Mar-2023 -> Dec-2026 (Angel 5m). PICK on Mar-2023..Jun-2025, CHECK on Jul-2025..Dec-2026
(not used for picking). A rule = one setup x up to two filters. Kept only if PICK n >= 30 and win >= 55 %; it "holds" only if
CHECK n >= 15, CHECK win >= 55 % and CHECK net points > 0 (cost 0.025 % + 2 points). Break-even win at 100/100 ~ 53 %.
Setups at each hourly close 10:15..14:15 (entry next 5m open): the five of nifty_h1_moves plus
  VWAPX      hourly close crosses the day's VWAP
  INSIDEB    hourly close beyond the previous hourly candle's range when that candle was inside the one before
  GAPGO      10:15 close in the gap's direction beyond the first hour's open (gap >= 0.3 %)
  MOM2       two hourly candles in a row closing in the same direction, each body >= 50 % of its range
Filters (each split at fixed points, no tuning): daily trend with/against, price vs VWAP, signal hour, day's move so far,
first-hour range size, previous day range, gap direction vs side, weekday, expiry week, relative volume of the hour.
  python -m research.v8.nifty_h1_win"""
import itertools

import numpy as np
import pandas as pd

from research.v8 import nifty_intraday as N
from research.v8.nifty_h1_100 import hourly

import os
SYM = os.environ.get("H1_SYM", "NIFTY"); SCALE = {"NIFTY": 1.0, "BANKNIFTY": 2.3}[SYM]   # BANKNIFTY moves ~2.3x NIFTY points
KS = (50, 60, 70, 80, 100, 150, 200)
PICK = ("2023-03-01", "2025-06-30"); CHECK = ("2025-07-01", "2026-12-31")


def first(F, A, k):
    a = np.argmax(A >= k) if (A >= k).any() else None
    f = np.argmax(F >= k) if (F >= k).any() else None
    if a is None and f is None:
        return 0
    if f is None or (a is not None and a <= f):
        return -1
    return 1


def run(start="2023-03-01"):
    from research.qr8 import data as D
    D._gap_adjust = lambda d, *a, **k: d
    from research.v2 import untouched as U
    d = U.load(SYM)[["time", "open", "high", "low", "close", "volume"]]
    d = d[(d.close > 0)].reset_index(drop=True); d["day"] = d.time.dt.normalize()
    Dd = N.daily(d); rows = []; prevH = None
    import glob as _g
    fo = pd.concat([pd.read_parquet(f) for f in sorted(_g.glob("research/data/nse_fut/20*.parquet"))])
    fo = fo[(fo.symbol == SYM) & (fo.kind == "IDX")].copy(); fo["date"] = pd.to_datetime(fo.date)
    front = fo.sort_values(["date", "expiry"]).groupby("date").first().close
    oi = fo.groupby("date").oi.sum(); dpx = front.pct_change(); doi = oi.pct_change()
    OIK = {}
    for dt_, a, b in zip(oi.index, dpx, doi):
        OIK[dt_] = ("long build-up" if a > 0 and b > 0 else "short build-up" if a < 0 and b > 0 else
                    "short covering" if a > 0 and b <= 0 else "long unwinding" if a < 0 else "none")
    oidays = sorted(OIK)
    vol_by_hour = {}
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        if day not in Dd.index or len(g) < 40 or g.time.iloc[0].strftime("%H:%M") != "09:15":
            prevH = None; continue
        Dr = Dd.loc[day]; H = hourly(g)
        t = pd.DatetimeIndex(g.time); hb5 = (np.asarray(t.hour * 60 + t.minute) - 555) // 60
        Hv = pd.Series(g.volume.to_numpy()).groupby(hb5).sum().to_numpy()
        O, Hh, L, C, V = (g[c].to_numpy(float) for c in ("open", "high", "low", "close", "volume"))
        tp = (Hh + L + C) / 3; vw = np.cumsum(tp * np.maximum(V, 1)) / np.cumsum(np.maximum(V, 1))
        A_ = pd.concat([prevH, H]) if prevH is not None else H; k0 = len(A_) - len(H)
        c, h, l, o = A_.c.to_numpy(), A_.h.to_numpy(), A_.l.to_numpy(), A_.o.to_numpy()
        rg = h - l; avg = pd.Series(rg).rolling(20, min_periods=5).mean().shift().to_numpy()
        fh, fl = H.h.iloc[0], H.l.iloc[0]; gap = O[0] / Dr.pc - 1; done = set()
        exp_wk = (day + pd.offsets.Week(weekday=3)).month != day.month or True   # placeholder, set below
        last_thu = (day + pd.offsets.LastWeekOfMonth(weekday=1 if day >= pd.Timestamp("2025-09-01") else 3))
        exp_wk = 0 <= (last_thu.normalize() - day).days <= 6
        for j in range(k0, len(A_)):
            hb = j - k0
            if hb > 4 or day < pd.Timestamp(start):
                continue
            i = int(H.i5.iloc[hb]) + 1
            if i >= len(O):
                continue
            ve = int(H.i5.iloc[hb]); sig = []
            for nm, n in (("10-hour breakout", 10), ("5-hour breakout", 5)):
                if j >= n:
                    if c[j] > h[j - n:j].max(): sig.append((nm, 1))
                    elif c[j] < l[j - n:j].min(): sig.append((nm, -1))
            if hb >= 1:
                if c[j] > fh: sig.append(("First-hour breakout", 1))
                elif c[j] < fl: sig.append(("First-hour breakout", -1))
            if c[j] > Dr.ph: sig.append(("Yesterday high/low break", 1))
            elif c[j] < Dr.pl: sig.append(("Yesterday high/low break", -1))
            if np.isfinite(avg[j]) and rg[j] >= 1.5 * avg[j] and abs(c[j] - o[j]) >= 0.6 * rg[j]:
                sig.append(("Strong hourly candle", int(np.sign(c[j] - o[j]))))
            if hb >= 1:
                pv = vw[int(H.i5.iloc[hb - 1])]
                if c[j - 1] <= pv < vw[ve] <= c[j] or (c[j - 1] <= pv and c[j] > vw[ve]): sig.append(("VWAP cross", 1))
                elif c[j - 1] >= pv and c[j] < vw[ve]: sig.append(("VWAP cross", -1))
            if j >= 2 and h[j - 1] < h[j - 2] and l[j - 1] > l[j - 2]:
                if c[j] > h[j - 1]: sig.append(("Inside-hour breakout", 1))
                elif c[j] < l[j - 1]: sig.append(("Inside-hour breakout", -1))
            if hb == 0 and abs(gap) >= 0.003 and (c[j] - O[0]) * np.sign(gap) > 0:
                sig.append(("Gap-and-go", int(np.sign(gap))))
            if j >= 2 and np.isfinite(avg[j]):
                bd, rr = c[j] - o[j], max(rg[j], 1e-9); up_w = h[j] - max(c[j], o[j]); lo_w = min(c[j], o[j]) - l[j]
                pb = c[j - 1] - o[j - 1]
                if pb < 0 < bd and c[j] >= o[j - 1] and o[j] <= c[j - 1]: sig.append(("Bullish engulfing", 1))
                if pb > 0 > bd and c[j] <= o[j - 1] and o[j] >= c[j - 1]: sig.append(("Bearish engulfing", -1))
                if lo_w >= 2 * abs(bd) and up_w <= 0.3 * rr and rr >= 0.8 * avg[j]:
                    sig.append(("Hammer", 1))
                    if l[j] <= L[:ve + 1].min() + 1e-9: sig.append(("Hammer at day low", 1))
                if up_w >= 2 * abs(bd) and lo_w <= 0.3 * rr and rr >= 0.8 * avg[j]:
                    sig.append(("Shooting star", -1))
                    if h[j] >= Hh[:ve + 1].max() - 1e-9: sig.append(("Shooting star at day high", -1))
                b2 = c[j - 2] - o[j - 2]
                if b2 < 0 and abs(b2) >= 0.5 * rg[j - 2] and abs(pb) <= 0.3 * rg[j - 1] and bd > 0 and c[j] > (o[j - 2] + c[j - 2]) / 2:
                    sig.append(("Morning star", 1))
                if b2 > 0 and abs(b2) >= 0.5 * rg[j - 2] and abs(pb) <= 0.3 * rg[j - 1] and bd < 0 and c[j] < (o[j - 2] + c[j - 2]) / 2:
                    sig.append(("Evening star", -1))
                if abs(bd) >= 0.85 * rr and rr >= 1.2 * avg[j]: sig.append(("Marubozu", int(np.sign(bd))))
                if abs(pb) <= 0.1 * rg[j - 1]:
                    if c[j] > h[j - 1]: sig.append(("Doji breakout", 1))
                    elif c[j] < l[j - 1]: sig.append(("Doji breakout", -1))
            if j >= 1:
                b1, b2 = c[j] - o[j], c[j - 1] - o[j - 1]
                if np.sign(b1) == np.sign(b2) != 0 and abs(b1) >= 0.5 * rg[j] and abs(b2) >= 0.5 * rg[j - 1]:
                    sig.append(("Two strong hours", int(np.sign(b1))))
            for nm, s in sig:
                if (nm, s) in done:
                    continue
                done.add((nm, s)); e = O[i]
                F = np.maximum.accumulate((Hh[i:] - e) if s > 0 else (e - L[i:]))
                Ad = np.maximum.accumulate((e - L[i:]) if s > 0 else (Hh[i:] - e))
                key = (hb,); vh = vol_by_hour.setdefault(hb, [])
                rvol = Hv[hb] / np.mean(vh[-20:]) if len(vh) >= 5 else np.nan
                rows.append(dict(date=day, time=g.time.iloc[i].strftime("%H:%M"), setup=nm, side="BUY" if s > 0 else "SELL",
                                 entry=e, win=first(F, Ad, 100),
                                 **{f"tF{k}": (int(np.argmax(F >= k * SCALE)) if (F >= k * SCALE).any() else 9999) for k in KS},
                                 **{f"tA{k}": (int(np.argmax(Ad >= k * SCALE)) if (Ad >= k * SCALE).any() else 9999) for k in KS},
                                 hb=hb, max_up=F[-1], max_dn=Ad[-1], close_pts=(C[-1] - e) * s,
                                 f_trend="with" if np.nan_to_num(Dr.trend) == s else "against",
                                 f_vwap="right side" if (C[ve] - vw[ve]) * s > 0 else "wrong side",
                                 f_hour=f"signal {10 + hb}:15",
                                 f_daymove=("moved with" if (C[ve] - O[0]) * s > 0.3 * Dr.atr else
                                            "moved against" if (C[ve] - O[0]) * s < -0.3 * Dr.atr else "flat so far"),
                                 f_fh=("wide first hour" if fh - fl > 0.5 * Dr.atr else "narrow first hour"),
                                 f_pdr=("big yesterday" if Dr.ph - Dr.pl > Dr.atr else "small yesterday"),
                                 f_gap=("gap with" if gap * s > 0.002 else "gap against" if gap * s < -0.002 else "no gap"),
                                 f_oi=_oi(OIK, oidays, day, s),
                                 f_wd=day.strftime("%a"), f_exp="expiry week" if exp_wk else "not expiry week",
                                 f_rvol=("high volume hour" if rvol >= 1.3 else "normal volume") if np.isfinite(rvol) else "no volume info"))
        for hb_, v in enumerate(Hv):
            vol_by_hour.setdefault(hb_, []).append(v)
        prevH = H
    T = pd.DataFrame(rows); T.to_csv(N.OUT / f"{SYM.lower()}_h1_combo_calls.csv.gz", index=False)
    return T


def _oi(OIK, days, day, s):
    import bisect
    k = bisect.bisect_left(days, day) - 1                               # previous session (known before the open)
    if k < 0:
        return "no OI"
    v = OIK[days[k]]
    bull = {"long build-up": "OI: long build-up", "short covering": "OI: short covering",
            "short build-up": "OI: short build-up", "long unwinding": "OI: long unwinding"}.get(v, "no OI")
    return bull


def net(x):
    """net points per call if traded 100 target / 100 stop / else close."""
    p = np.where(x.win == 1, 100, np.where(x.win == -1, -100, x.close_pts.clip(-100, 100)))
    return p - (N.COST * x.entry + 2 * N.SLIP)


def search(T):
    T = T.copy(); T["net"] = net(T)
    P = T[(T.date >= PICK[0]) & (T.date <= PICK[1])]; Q = T[(T.date >= CHECK[0]) & (T.date <= CHECK[1])]
    F = [c for c in T.columns if c.startswith("f_")]
    combos = [()] + [(f,) for f in F] + list(itertools.combinations(F, 2))
    out = []
    for (s, sd), gp in P.groupby(["setup", "side"]):
        gq = Q[(Q.setup == s) & (Q.side == sd)]
        for cb in combos:
            for vals, a in (gp.groupby(list(cb)) if cb else [((), gp)]):
                vals = vals if isinstance(vals, tuple) else (vals,)
                m = np.ones(len(gq), bool)
                for f, v in zip(cb, vals):
                    m &= (gq[f] == v).to_numpy()
                b = gq[m]
                out.append(dict(setup=s, side=sd, filters=" + ".join(f"{v}" for v in vals) or "none",
                                pick_n=len(a), pick_win=(a.win == 1).mean(), pick_loss=(a.win == -1).mean(), pick_net=a.net.mean(),
                                chk_n=len(b), chk_win=(b.win == 1).mean() if len(b) else np.nan,
                                chk_loss=(b.win == -1).mean() if len(b) else np.nan, chk_net=b.net.mean() if len(b) else np.nan))
    S = pd.DataFrame(out).drop_duplicates(["setup", "side", "filters"])
    S["picked"] = (S.pick_n >= 30) & (S.pick_win >= 0.55)
    S["holds"] = S.picked & (S.chk_n >= 15) & (S.chk_win >= 0.55) & (S.chk_net > 0)
    S.round(3).to_csv(N.OUT / "nifty_h1_combo_rules.csv", index=False)
    return S



TGT = (60, 80, 100, 150); STP = (50, 70, 100)
FOLDS = [("2023", "2023-03-01", "2023-12-31"), ("2024", "2024-01-01", "2024-12-31"), ("2025", "2025-01-01", "2025-12-31"),
         ("2026", "2026-01-01", "2026-12-31")]


def pnl(x, tg, st):
    """net points per call with target tg / stop st (stop first on a tie), else close (clipped)."""
    tf, ta = x[f"tF{tg}"].to_numpy(), x[f"tA{st}"].to_numpy()
    T_, S_ = tg * SCALE, st * SCALE                                   # target / stop in this index's points
    g = np.where((ta <= tf) & (ta < 9999), -S_, np.where(tf < 9999, T_, np.clip(x.close_pts.to_numpy(), -S_, T_)))
    return g - (N.COST * x.entry.to_numpy() + 2 * N.SLIP)


def add_confluence(T):
    """'2 setups agree' rows: the same day, signal hour and side fired by 2+ different setups (one row per day/hour/side)."""
    k = T.groupby(["date", "hb", "side"]).setup.transform("nunique")
    C = T[k >= 2].drop_duplicates(["date", "hb", "side"]).copy(); C["setup"] = "2+ setups agree"
    return pd.concat([T, C], ignore_index=True)


def search_combo(T, seed=None):
    T = T.copy()
    if seed is not None:                                                 # luck baseline: random direction per call
        rng = np.random.default_rng(seed); flip = rng.random(len(T)) < 0.5
        for k in KS:
            a, b = T[f"tF{k}"].copy(), T[f"tA{k}"].copy(); T.loc[flip, f"tF{k}"] = b[flip]; T.loc[flip, f"tA{k}"] = a[flip]
        T.loc[flip, "close_pts"] = -T.loc[flip, "close_pts"]
    T = add_confluence(T)
    T["fold"] = ""
    for f, a, b in FOLDS:
        T.loc[(T.date >= a) & (T.date <= b), "fold"] = f
    F = [c for c in T.columns if c.startswith("f_")]
    combos = [()] + [(f,) for f in F] + list(itertools.combinations(F, 2))
    ex = [(tg, st) for tg in TGT for st in STP]
    out = []
    for (s, sd), g in T.groupby(["setup", "side"]):
        P = {e: pnl(g, *e) for e in ex}
        for cb in combos:
            for vals, idx in (g.groupby(list(cb)).indices.items() if cb else [((), np.arange(len(g)))]):
                if len(idx) < 60:
                    continue
                fo = g.fold.to_numpy()[idx]
                for e in ex:
                    v = P[e][idx]; per = [v[fo == f] for f, _, _ in FOLDS]
                    if min(len(x) for x in per) < 10:
                        continue
                    m = [x.mean() for x in per]
                    out.append(dict(setup=s, side=sd, filters=" + ".join(map(str, vals if isinstance(vals, tuple) else (vals,))) or "none",
                                    target=e[0], stop=e[1], n=len(idx), win=(v > 0).mean(), avg=v.mean(), worst_year=min(m),
                                    **{f"y{f}": round(x, 1) for (f, _, _), x in zip(FOLDS, m)}, **{f"n{f}": len(x) for (f, _, _), x in zip(FOLDS, per)}))
    S = pd.DataFrame(out)
    S["every_year"] = S.worst_year > 0
    return S


if __name__ == "__main__":
    import sys
    T = pd.read_csv(N.OUT / f"{SYM.lower()}_h1_combo_calls.csv.gz", parse_dates=["date"]) if "--reuse" in sys.argv else run()
    S = search_combo(T); S.round(3).to_csv(N.OUT / f"{SYM.lower()}_h1_combo_rules.csv.gz", index=False)
    print(len(T), "calls;", len(S), "rules x exits tested;", int(S.every_year.sum()), "positive in every year")
    base = []
    for sd in range(3):
        B = search_combo(T, seed=sd); base.append((len(B), int(B.every_year.sum()), B.worst_year.max()))
    print("luck baseline (random direction):", base)
    c = ["setup", "side", "filters", "target", "stop", "n", "win", "avg", "y2023", "y2024", "y2025", "y2026", "worst_year"]
    print(S[S.every_year].sort_values("worst_year", ascending=False)[c].head(30).round(2).to_string(index=False))
