"""NIFTY-INTRA-001 – NIFTY futures intraday candidate search (owner 17-Dec-2026: "for Nifty future intraday find best
candidate, we are not receiving any calls in index future"). Research only: no alerts, no orders.

Data: NIFTY front-month futures 5-minute bars, 2008-01 -> 2023-02 (research.qr8 data) + Angel 2023-03 -> 2026-12.
Periods fixed BEFORE looking: TRAIN 2008-2018, VALID 2019-2022, TEST 2023-2026 (untouched by the earlier V2 work for
these exact rules). One trade per setup per day. Signal at a 5m bar close, entry at the next 5m open, stop first when one
bar touches stop and target, otherwise exit at the session's last 5m close (nothing overnight).
Cost: 0.025 % round trip (repo default) + 1 index point slippage each side.
Setups (classic, few parameters):
  ORB15/ORB30  close beyond the first 15/30-min range (before 13:00); stop = other side of the range (max 0.8 daily ATR)
  PDB          close beyond yesterday's high/low; stop = 0.4 daily ATR
  IDB          PDB only on the day after an inside day
  NR7B         PDB only on the day after the narrowest range of 7
  PWB          close beyond last week's high/low; stop = 0.4 daily ATR
  GAPF         gap >= 0.5 %: at 09:45 close still beyond yesterday's close -> fade; stop = day extreme so far; target yclose
  VWAPP        after 10:30, with the daily trend (close vs 20-day mean): pull back to VWAP and 5m close back on the trend side
               -> stop = pullback bar's extreme (min 0.1 daily ATR)
  LATE         14:00 close: day move from open >= 0.5 daily ATR and close in the top/bottom 25 % of the day -> ride to close,
               stop = 0.3 daily ATR
Variants: side BUY / SELL, trend filter none / with daily trend, target 1R / 1.5R / 2R / close.
  python -m research.v8.nifty_intraday -> research/v8/results/nifty_intra_{trades.csv.gz,summary.csv}"""
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent / "results"
COST, SLIP = 0.00025, 1.0
PER = [("TRAIN", "2008-01-01", "2018-12-31"), ("VALID", "2019-01-01", "2022-12-31"), ("TEST", "2023-01-01", "2026-12-31")]
TGTS = [1.0, 1.5, 2.0, None]


def load(sym="NIFTY"):
    from research.qr8 import data as D
    from research.v2 import untouched as U
    a = D.m5(sym)[["time", "open", "high", "low", "close"]]
    b = U.load(sym)[["time", "open", "high", "low", "close"]]
    d = pd.concat([a[a.time < "2023-03-01"], b[b.time >= "2023-03-01"]]).sort_values("time").drop_duplicates("time")
    d = d[(d.close > 0) & (d.high >= d.low)].reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def daily(d):
    g = d.groupby("day")
    D = pd.DataFrame(dict(o=g.open.first(), h=g.high.max(), l=g.low.min(), c=g.close.last(), n=g.size()))
    D = D[D.n >= 20]
    pc = D.c.shift()
    tr = np.maximum(D.h - D.l, np.maximum((D.h - pc).abs(), (D.l - pc).abs()))
    D["atr"] = tr.rolling(14).mean().shift()                              # known before the day starts
    D["ph"], D["pl"], D["pc"] = D.h.shift(), D.l.shift(), pc
    D["trend"] = np.sign(pc - D.c.rolling(20).mean().shift())
    D["inside"] = ((D.h < D.h.shift()) & (D.l > D.l.shift())).shift().fillna(False).astype(bool)
    rng = D.h - D.l
    D["nr7"] = (rng <= rng.rolling(7).min()).shift().fillna(False).astype(bool)
    wk = D.index.to_period("W")
    W = D.groupby(wk).agg(h=("h", "max"), l=("l", "min"))
    W[["pwh", "pwl"]] = W[["h", "l"]].shift()
    D["pwh"], D["pwl"] = W.pwh.reindex(wk).to_numpy(), W.pwl.reindex(wk).to_numpy()
    return D.dropna(subset=["atr", "ph", "pl", "pc"])


def sim(O, H, L, C, i, side, stop, tgt_r):
    """entry at bar i open; -> (gross R, net R) or None."""
    e = O[i]; risk = (e - stop) * side
    if not np.isfinite(risk) or risk <= 0:
        return None
    tp = e + side * tgt_r * risk if tgt_r else None
    x = C[-1]
    for j in range(i, len(O)):
        if (L[j] <= stop) if side > 0 else (H[j] >= stop):
            x = stop; break
        if tp is not None and ((H[j] >= tp) if side > 0 else (L[j] <= tp)):
            x = tp; break
    g = (x - e) * side / risk
    return g, g - (COST * e + 2 * SLIP) / risk


def signals(day, t, O, H, L, C, Dr):
    """-> list of (setup, side, entry bar index, stop price, extra) for this day."""
    out = []; n = len(C); a = Dr.atr; hm = np.asarray(t.strftime("%H:%M"))
    tm = np.asarray(t.hour * 60 + t.minute); mins = tm - tm[0]
    cut = np.where(hm < "13:00")[0]
    # opening range
    for nm, m in (("ORB15", 15), ("ORB30", 30)):
        k = int(np.searchsorted(mins, m))
        if k < 2 or k >= n - 1:
            continue
        oh, ol = H[:k].max(), L[:k].min()
        if oh - ol > 0.8 * a or oh - ol <= 0:
            continue
        for j in range(k, n - 1):
            if hm[j] >= "13:00":
                break
            if C[j] > oh:
                out.append((nm, 1, j + 1, ol)); break
            if C[j] < ol:
                out.append((nm, -1, j + 1, oh)); break
    # level breaks
    lv = [("PDB", Dr.ph, Dr.pl, True), ("IDB", Dr.ph, Dr.pl, Dr.inside), ("NR7B", Dr.ph, Dr.pl, Dr.nr7),
          ("PWB", Dr.pwh, Dr.pwl, np.isfinite(Dr.pwh))]
    for nm, hi, lo, ok in lv:
        if not ok or O[0] > hi or O[0] < lo:                              # gap beyond the level = not a break
            continue
        for side, lev in ((1, hi), (-1, lo)):
            for j in cut[:-1]:
                if (C[j] - lev) * side > 0:
                    out.append((nm, side, j + 1, C[j] - side * 0.4 * a)); break
    # gap fade
    gap = O[0] / Dr.pc - 1
    j = int(np.searchsorted(mins, 30))
    if abs(gap) >= 0.005 and j < n - 1 and (C[j] - Dr.pc) * np.sign(gap) > 0:
        side = -int(np.sign(gap)); ext = H[:j + 1].max() if side < 0 else L[:j + 1].min()
        out.append(("GAPF", side, j + 1, ext, abs(C[j] - Dr.pc)))
    # VWAP pullback with the daily trend
    tp_ = (H + L + C) / 3; vw = np.cumsum(tp_) / np.arange(1, n + 1)
    if np.isfinite(Dr.trend) and Dr.trend != 0:
        s = int(Dr.trend)
        for j in range(1, n - 1):
            if hm[j] < "10:30" or hm[j] >= "14:30":
                continue
            touched = (L[j] <= vw[j]) if s > 0 else (H[j] >= vw[j])
            if touched and (C[j] - vw[j]) * s > 0 and (C[j - 1] - vw[j - 1]) * s > 0:
                ext = L[j] if s > 0 else H[j]
                st = min(ext, C[j] - 0.1 * a) if s > 0 else max(ext, C[j] + 0.1 * a)
                out.append(("VWAPP", s, j + 1, st)); break
    # late-day momentum
    j = np.where(hm == "14:00")[0]
    if len(j) and j[0] < n - 1:
        j = j[0]; mv = C[j] - O[0]; hi, lo = H[:j + 1].max(), L[:j + 1].min(); loc = (C[j] - lo) / (hi - lo + 1e-9)
        if mv >= 0.5 * a and loc >= 0.75:
            out.append(("LATE", 1, j + 1, C[j] - 0.3 * a))
        if mv <= -0.5 * a and loc <= 0.25:
            out.append(("LATE", -1, j + 1, C[j] + 0.3 * a))
    return out


def run(sym="NIFTY"):
    d = load(sym); Dd = daily(d); rows = []
    for day, g in d.groupby("day"):
        if day not in Dd.index or len(g) < 20:
            continue
        Dr = Dd.loc[day]
        O, H, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        for sg in signals(day, pd.DatetimeIndex(g.time), O, H, L, C, Dr):
            nm, side, i, stop = sg[:4]
            for tg in TGTS:
                if nm == "GAPF":
                    risk = (O[i] - stop) * side
                    tg_ = (sg[4] / risk) if (tg is None and risk > 0) else tg        # GAPF "close" variant = gap-fill target
                else:
                    tg_ = tg
                r = sim(O, H, L, C, i, side, stop, tg_)
                if r:
                    rows.append((day, nm, side, int(np.nan_to_num(Dr.trend)), tg if tg else 0.0, r[0], r[1], (O[i] - stop) * side / O[i]))
    T = pd.DataFrame(rows, columns=["day", "setup", "side", "trend", "tgt", "gR", "nR", "risk_pct"])
    OUT.mkdir(parents=True, exist_ok=True); T.to_csv(OUT / "nifty_intra_trades.csv.gz", index=False)
    return T


def summary(T):
    T = T.copy(); T["per"] = ""
    for p, a, b in PER:
        T.loc[(T.day >= a) & (T.day <= b), "per"] = p
    out = []
    for flt in ("all", "with_trend"):
        X = T if flt == "all" else T[T.side == T.trend]
        for (s, sd, tg), g in X.groupby(["setup", "side", "tgt"]):
            row = dict(setup=s, side="BUY" if sd > 0 else "SELL", filt=flt, tgt=tg or "close")
            for p, _, _ in PER:
                x = g[g.per == p].nR
                row[f"{p}_n"], row[f"{p}_R"] = len(x), round(x.mean(), 3) if len(x) else np.nan
                row[f"{p}_win"] = round((x > 0).mean(), 2) if len(x) else np.nan
            x = g[g.per == "TEST"].nR.to_numpy()
            rng = np.random.default_rng(7)
            row["TEST_p5"] = round(np.percentile([rng.choice(x, len(x)).mean() for _ in range(2000)], 5), 3) if len(x) >= 10 else np.nan
            row["TEST_per_yr"] = round(len(x) / 4, 1)
            out.append(row)
    S = pd.DataFrame(out)
    S["pass"] = (S.TRAIN_R > 0.03) & (S.VALID_R > 0.03) & (S.TEST_R > 0.03) & (S.TEST_p5 > 0) & \
                (S.TRAIN_n >= 50) & (S.VALID_n >= 30) & (S.TEST_n >= 30)
    S.to_csv(OUT / "nifty_intra_summary.csv", index=False)
    return S


if __name__ == "__main__":
    T = run(); S = summary(T)
    print(len(T), "trades,", len(S), "variants,", int(S["pass"].sum()), "pass")
    cols = ["setup", "side", "filt", "tgt", "TRAIN_n", "TRAIN_R", "VALID_n", "VALID_R", "TEST_n", "TEST_R", "TEST_win", "TEST_p5", "pass"]
    print(S.sort_values("TEST_R", ascending=False)[cols].head(25).to_string(index=False))
