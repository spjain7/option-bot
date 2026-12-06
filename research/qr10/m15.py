"""QR-010: 15-minute setups for MCX commodities and stock futures (owner, 6-Dec-2026: "15 minute setup ... profitable and 70%
accuracy"). Same staged method as QR-009 (which found a real all-stock daily edge), on 15-minute candles, intraday only.

Groups and periods (chosen on DISC, confirmed on VAL, HOLD looked at once):
  MCX    GOLD SILVER CRUDEOIL NATURALGAS COPPER ZINC ALUMINIUM  15m from 5m, 2023-2026   DISC <2025 | VAL 2025 | HOLD 2026
  STOCKS 20 bot stock futures, front-month 1-min 2013-Feb 2023     DISC 2013-18 | VAL 2019-20 | HOLD 2021-Feb 2023
         + RECENT: 218 NSE stocks 5-min Jul-Oct 2026 (never used before; second hold-out)
Entry (signal at a 15m close, fill at the next 15m open, same session only, not in the last 2 candles):
  A deviation: close below SMA_p by k x ATR14 (p 10, 20, 50; k 1, 1.5, 2, 2.5, 3) | none     (SELL: above)
  B RSI_n < th (n 2, 3, 5, 14; th 5, 10, 15, 20, 25, 30) | none                               (SELL: > 100 - th)
  C n consecutive down closes (2, 3, 4) | none
  T trend: none | 15m close > SMA200 | yesterday's daily close > daily SMA20                (SELL: mirrored)
Stage-1 exit: hold h candles (1, 2, 4, 8) or the session's last candle, whichever first.  Costs: MCX per-commodity round trip
(statutory + measured spread), stock futures 0.05%.  python -m research.qr10.m15"""
import time
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D

RD = Path("/home/claude/rd/qr10"); RD.mkdir(parents=True, exist_ok=True)
OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
MCX = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
STK = D.BOT_STOCKS
H = [1, 2, 4, 8]
MAS, KS = [10, 20, 50], [1, 1.5, 2, 2.5, 3]
RN, RT = [2, 3, 5, 14], [5, 10, 15, 20, 25, 30]
CONS = [2, 3, 4]
STK_COST = 0.0005


def period(sym, t):
    t = pd.to_datetime(t)
    if sym in MCX:
        return np.select([t < pd.Timestamp("2025-01-01"), t < pd.Timestamp("2026-01-01")], ["DISC", "VAL"], "HOLD")
    return np.select([t < pd.Timestamp("2019-01-01"), t < pd.Timestamp("2021-01-01")], ["DISC", "VAL"], "HOLD")


def cost(sym):
    return D.cost(sym) if sym in MCX else STK_COST


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def rsi(c, n):
    d = np.diff(c, prepend=c[0]); up = rma(np.clip(d, 0, None), n); dn = rma(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def bars15(sym, recent=False):
    if recent:
        p = Path(f"/home/claude/wtS/research/data/m5/eq_{sym}.csv")
        d = pd.read_csv(p, parse_dates=["time"])
        d = d[(d.time.dt.strftime("%H:%M") >= "09:15") & (d.time.dt.strftime("%H:%M") < "15:30")]
        d["day"] = d.time.dt.normalize()
        m = d
    else:
        m = D.m5(sym)
    day = m.time.dt.normalize(); start = "09:00" if sym in MCX else "09:15"
    off = pd.Timedelta(hours=int(start[:2]), minutes=int(start[3:]))
    k = day + off + ((m.time - day - off) // pd.Timedelta("15min")) * pd.Timedelta("15min")
    b = m.groupby(k.rename("time")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last")).reset_index()
    b["day"] = b.time.dt.normalize()
    return b


def daily_trend(b):
    dc = b.groupby("day").close.last()
    up = (dc > dc.rolling(20).mean()).shift(1)
    return b.day.map(up).to_numpy()


def features(b):
    o, h, l, c = (b[k].to_numpy(float) for k in ("open", "high", "low", "close")); n = len(c)
    pc = np.r_[c[0], c[:-1]]
    atr = rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), 14)
    S = {p: pd.Series(c).rolling(p).mean().to_numpy() for p in MAS + [200]}
    R = {k: rsi(c, k) for k in RN}
    day = b.day.to_numpy()
    first = np.r_[True, day[1:] != day[:-1]]; last = np.r_[day[1:] != day[:-1], True]
    pos_from_end = np.zeros(n, int); cnt = 0
    for i in range(n - 1, -1, -1):
        cnt = 0 if last[i] else cnt + 1; pos_from_end[i] = cnt
    dlast = np.zeros(n, int); j = n - 1
    for i in range(n - 1, -1, -1):
        if last[i]:
            j = i
        dlast[i] = j
    return dict(o=o, h=h, l=l, c=c, atr=atr, S=S, R=R, first=first, pos_end=pos_from_end, dlast=dlast, dtrend=daily_trend(b), n=n)


def masks(F, s):
    c, atr, S, R, n = F["c"], F["atr"], F["S"], F["R"], F["n"]
    A = [np.ones(n, bool)] + [((S[p] - c) / atr >= k) if s > 0 else ((c - S[p]) / atr >= k) for p in MAS for k in KS]
    B = [np.ones(n, bool)] + [(R[k] < t) if s > 0 else (R[k] > 100 - t) for k in RN for t in RT]
    pc = np.r_[np.nan, c[:-1]]; dn = (c < pc) if s > 0 else (c > pc)
    run = np.zeros(n)
    for i in range(1, n):
        run[i] = run[i - 1] + 1 if dn[i] and not F["first"][i] else 0
    Cm = [np.ones(n, bool)] + [run >= k for k in CONS]
    dt = F["dtrend"]
    T = [np.ones(n, bool), (c > S[200]) if s > 0 else (c < S[200]), (dt == True) if s > 0 else (dt == False)]
    ok = F["pos_end"] >= 2                                    # no entries in the last 2 candles of the session
    f = lambda L: np.nan_to_num(np.array(L, dtype=float)).astype(np.float32)
    return f(A), f(B), f(Cm), f(T) * ok.astype(np.float32)


def fwd(F, s, cst):
    o, c, n, dl = F["o"], F["c"], F["n"], F["dlast"]
    out = np.full((len(H), n), np.nan, np.float32)
    e = np.arange(n) + 1
    okE = (e < n) & (np.r_[dl[1:], -1] == dl) if n else e < n       # entry candle in the same session
    for k, h in enumerate(H):
        x = np.minimum(np.arange(n) + h, dl)
        good = okE & (x >= e)
        ee = np.clip(e, 0, n - 1)
        out[k, good] = s * (c[x[good]] / o[ee[good]] - 1) - cst
    return out


def a_lab():
    return ["none"] + [f"close {k:g} ATR below SMA{p}" for p in MAS for k in KS]


def b_lab():
    return ["none"] + [f"RSI{k}<{t}" for k in RN for t in RT]


def c_lab():
    return ["none"] + [f"{k} down closes" for k in CONS]


T_LAB = ["none", "15m close > SMA200", "daily uptrend (yesterday close > daily SMA20)"]


def run():
    t0 = time.time()
    nA, nB, nC = len(a_lab()), len(b_lab()), len(c_lab())
    acc = {}
    jobs = [("MCX", s, False) for s in MCX] + [("STOCKS", s, False) for s in STK]
    recent = sorted(p.stem[3:] for p in Path("/home/claude/wtS/research/data/m5").glob("eq_*.csv"))
    jobs += [("RECENT", s, True) for s in recent]
    for grp, sym, rec in jobs:
        try:
            b = bars15(sym, rec)
        except Exception as e:
            print("skip", sym, e); continue
        if len(b) < (200 if rec else 600):
            continue
        F = features(b)
        per = np.full(len(b), "HOLD") if rec else period(sym, b.time)
        for s in (1, -1):
            A, B, Cm, T = masks(F, s); R = fwd(F, s, cost(sym) if not rec else STK_COST)
            for pn in ("DISC", "VAL", "HOLD"):
                pm = (per == pn).astype(np.float32)
                if not pm.any():
                    continue
                key = (grp, s, pn)
                st = acc.setdefault(key, np.zeros((3, len(H), 3, nC, nA, nB), np.float64))
                for ti in range(3):
                    for ci in range(nC):
                        w = pm * T[ti] * Cm[ci]; X = A * w
                        for hi in range(len(H)):
                            r = R[hi]; ok = ~np.isnan(r); r0 = np.where(ok, r, 0).astype(np.float32); Xo = X * ok
                            st[0, hi, ti, ci] += Xo @ B.T
                            st[1, hi, ti, ci] += (Xo * (r0 > 0)) @ B.T
                            st[2, hi, ti, ci] += (Xo * r0) @ B.T
        print(grp, sym, round(time.time() - t0), flush=True)
    np.savez_compressed(RD / "m15_pooled.npz", **{f"{g}|{s}|{p}": v for (g, s, p), v in acc.items()})
    print("done", round(time.time() - t0))


def rank(min_disc=400, min_val=150):
    Z = np.load(RD / "m15_pooled.npz"); A, B, Cl = a_lab(), b_lab(), c_lab(); rows = []
    for grp in ("MCX", "STOCKS"):
        for s in (1, -1):
            D_, V_, H_ = (Z[f"{grp}|{s}|{p}"] for p in ("DISC", "VAL", "HOLD"))
            R_ = Z.get(f"RECENT|{s}|HOLD") if grp == "STOCKS" and f"RECENT|{s}|HOLD" in Z.files else None
            with np.errstate(all="ignore"):
                ok = (D_[0] >= min_disc) & (V_[0] >= min_val) & (D_[2] > 0) & (V_[2] > 0)
            for idx in zip(*np.nonzero(ok)):
                hi, ti, ci, ai, bi = idx
                r = dict(group=grp, side="BUY" if s > 0 else "SELL", h=H[hi], trend=T_LAB[ti], dev=A[ai], closes=Cl[ci], rsi=B[bi],
                         hi=hi, ti=ti, ci=ci, ai=ai, bi=bi)
                for nm, M in (("DISC", D_), ("VAL", V_), ("HOLD", H_)) + ((("RECENT", R_),) if R_ is not None else ()):
                    n = M[0][idx]; r[f"{nm}_n"] = n; r[f"{nm}_win"] = M[1][idx] / n if n else np.nan; r[f"{nm}_exp"] = M[2][idx] / n if n else np.nan
                rows.append(r)
    X = pd.DataFrame(rows); X["pre"] = np.minimum(X.DISC_win, X.VAL_win)
    X.to_parquet(RD / "m15_ranked.parquet")
    return X


if __name__ == "__main__":
    run()
