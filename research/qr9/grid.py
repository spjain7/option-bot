"""QR-009 stage 1: staged screen of the mean-reversion families that produced the QR-008 survivors, on all 146 F&O stocks.
Data: NSE cash bhavcopy 2005-2026 (corporate-action adjusted with PREVCLOSE), futures-level costs (0.06% round trip).
Periods: DISC 2006-2016 (search) | VAL 2017-2021 (confirm) | HOLD 2022-01-01..2026-11 (reported once, never used to choose).
Entry = A (deviation family) x B (RSI filter) x C (consecutive closes) x T (200-day trend filter), each with 'none'.
  A: close vs SMA_p by x%  (p 5,10,15,20,30,50,100; x 2,3,4,5,6,7,8,10)   |  ATR-adjusted: (SMA_p - close)/ATR14 >= k (k 1,1.5,2,2.5,3)
     + Connors / web families: Triple RSI, Connors RSI < 5..25, cumulative RSI2 (2/3 day) , IBS < .1/.2/.3, Double-N lows (5,7,10),
       RSI14 pullback in uptrend (SMA50 > SMA200), N-day low (3,5,10), Bollinger 2SD/2.5SD, Z20 < -2 + Hurst < .5
  B: RSI_n < th  (n 2,3,5,7,9,14; th 5..35)      C: n consecutive down closes (2,3,4,5)      T: close > SMA200
SELL = exact mirror.  Stage-1 exit: fixed holding of h sessions (entry next open, exit at the close of session h; h 1,2,3,5,7,10,15).
Every signal day counts (overlapping) - screening only; stage 2 (exits.py) simulates non-overlapping trades with all exit types.
Statistics are summed with matrix products (no per-rule loops).  python -m research.qr9.grid"""
import itertools, json, time
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr9 import common as C

RD = Path("/home/claude/rd/qr9"); OUT = Path(__file__).parent / "results"
COST = 0.0006
H = [1, 2, 3, 5, 7, 10, 15]
PER = {"DISC": ("2006-01-01", "2016-12-31"), "VAL": ("2017-01-01", "2021-12-31"), "HOLD": ("2022-01-01", "2026-12-31")}
MAS = [5, 10, 15, 20, 30, 50, 100]; DEVS = [2, 3, 4, 5, 6, 7, 8, 10]; ATRK = [1, 1.5, 2, 2.5, 3]
RSIN = [2, 3, 5, 7, 9, 14]; RSIT = [5, 10, 15, 20, 25, 30, 35]; CONS = [2, 3, 4, 5]


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def rsi(c, n):
    d = np.diff(c, prepend=c[0]); up = rma(np.clip(d, 0, None), n); dn = rma(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def sma(x, n):
    return pd.Series(x).rolling(n).mean().to_numpy()


def adjusted(P, sym):
    x = P[P.symbol == sym].sort_values(["date", "series"]).drop_duplicates("date", keep="first")
    x = x[x.close > 0].reset_index(drop=True)
    f = (x.prevclose / x.close.shift()).fillna(1.0).to_numpy(); f = np.where((f > 0) & np.isfinite(f), f, 1.0)
    adj = np.r_[np.cumprod(f[::-1])[::-1][1:], 1.0]
    for k in ("open", "high", "low", "close"):
        x[k] = x[k].where(x[k] > 0, x.close) * adj
    x["value"] = x["value"].astype(float)
    return x


def a_labels():
    L = ["none"]
    L += [f"close<SMA{p}-{x}%" for p in MAS for x in DEVS]
    L += [f"SMA{p}-close>={k}ATR" for p in MAS for k in ATRK]
    L += ["TripleRSI"] + [f"ConnorsRSI<{t}" for t in (5, 10, 15, 20, 25)] + [f"CumRSI2(2d)<{t}" for t in (10, 20, 35, 50)]
    L += [f"CumRSI2(3d)<{t}" for t in (15, 30, 45)] + [f"IBS<{t}" for t in (0.1, 0.2, 0.3)] + [f"{n}-day closing low" for n in (5, 7, 10)]
    L += [f"RSI14<{t} & SMA50>SMA200" for t in (30, 35, 40, 45)] + [f"{n}-day low (low)" for n in (3, 5, 10)]
    L += ["close<=BB(20,2)", "close<=BB(20,2.5)", "Z20<-2 & Hurst<0.5"]
    return L


def b_labels():
    return ["none"] + [f"RSI{n}<{t}" for n in RSIN for t in RSIT]


def c_labels():
    return ["none"] + [f"{k} down closes" for k in CONS]


def hurst(c, win=252, lags=(2, 4, 8, 16, 32)):
    x = np.log(c); H_ = np.full(len(x), np.nan); Lg = np.log(lags)
    sds = np.column_stack([pd.Series(x).diff(k).rolling(win).std().to_numpy() for k in lags]); ok = ~np.isnan(sds).any(1)
    Y = np.log(np.where(sds[ok] > 0, sds[ok], np.nan)); Lm = Lg - Lg.mean()
    H_[ok] = ((Y - np.nanmean(Y, 1, keepdims=True)) * Lm).sum(1) / (Lm ** 2).sum()
    return H_


def connors_rsi(c):
    r3 = rsi(c, 3)
    st = np.zeros(len(c))
    for i in range(1, len(c)):
        st[i] = (st[i - 1] + 1 if st[i - 1] > 0 else 1) if c[i] > c[i - 1] else ((st[i - 1] - 1 if st[i - 1] < 0 else -1) if c[i] < c[i - 1] else 0)
    rs = rsi(st, 2)
    roc = pd.Series(c).pct_change()
    pr = roc.rolling(101).apply(lambda w: (w[:-1] < w[-1]).mean() * 100, raw=True).to_numpy()
    return (r3 + rs + pr) / 3


def masks(d, s):
    """returns A (nA x T), B (nB x T), C (nC x T) boolean matrices and T200 for side s (+1 BUY / -1 SELL)."""
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close")); T = len(c)
    pc = np.r_[np.nan, c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))); tr[0] = h[0] - l[0]; atr = rma(tr, 14)
    A = [np.ones(T, bool)]
    S = {p: sma(c, p) for p in set(MAS) | {200, 50}}
    for p in MAS:
        for x in DEVS:
            A.append((c < S[p] * (1 - x / 100)) if s > 0 else (c > S[p] * (1 + x / 100)))
    for p in MAS:
        for k in ATRK:
            A.append(((S[p] - c) / atr >= k) if s > 0 else ((c - S[p]) / atr >= k))
    r5 = rsi(c, 5); sh = lambda x, k=1: np.r_[np.full(k, np.nan), x[:-k]]
    if s > 0:
        A.append((r5 < 30) & (r5 < sh(r5)) & (sh(r5) < sh(r5, 2)) & (sh(r5, 2) < sh(r5, 3)) & (sh(r5, 3) < 60))
    else:
        A.append((r5 > 70) & (r5 > sh(r5)) & (sh(r5) > sh(r5, 2)) & (sh(r5, 2) > sh(r5, 3)) & (sh(r5, 3) > 40))
    crsi = connors_rsi(c)
    for t in (5, 10, 15, 20, 25):
        A.append((crsi < t) if s > 0 else (crsi > 100 - t))
    r2 = rsi(c, 2); c2 = r2 + sh(r2); c3 = c2 + sh(r2, 2)
    for t in (10, 20, 35, 50):
        A.append((c2 < t) if s > 0 else (c2 > 200 - t))
    for t in (15, 30, 45):
        A.append((c3 < t) if s > 0 else (c3 > 300 - t))
    ibs = (c - l) / np.where(h > l, h - l, np.nan)
    for t in (0.1, 0.2, 0.3):
        A.append((ibs < t) if s > 0 else (ibs > 1 - t))
    for n in (5, 7, 10):
        A.append((c <= pd.Series(c).rolling(n).min().to_numpy()) if s > 0 else (c >= pd.Series(c).rolling(n).max().to_numpy()))
    r14 = rsi(c, 14)
    for t in (30, 35, 40, 45):
        A.append(((r14 < t) & (S[50] > S[200])) if s > 0 else ((r14 > 100 - t) & (S[50] < S[200])))
    for n in (3, 5, 10):
        A.append((l <= pd.Series(l).rolling(n).min().to_numpy()) if s > 0 else (h >= pd.Series(h).rolling(n).max().to_numpy()))
    m20, sd20 = S[20], pd.Series(c).rolling(20).std().to_numpy()
    for k in (2, 2.5):
        A.append((c <= m20 - k * sd20) if s > 0 else (c >= m20 + k * sd20))
    z = (c - m20) / sd20; Hh = hurst(c)
    A.append((Hh < 0.5) & ((z < -2) if s > 0 else (z > 2)))
    B = [np.ones(T, bool)]
    R = {n: rsi(c, n) for n in RSIN}
    for n in RSIN:
        for t in RSIT:
            B.append((R[n] < t) if s > 0 else (R[n] > 100 - t))
    dn = (c < pc) if s > 0 else (c > pc)
    run = np.zeros(T)
    for i in range(1, T):
        run[i] = run[i - 1] + 1 if dn[i] else 0
    Cm = [np.ones(T, bool)] + [run >= k for k in CONS]
    t200 = (c > S[200]) if s > 0 else (c < S[200])
    f = lambda L: np.nan_to_num(np.array(L, dtype=float)).astype(np.float32)
    return f(A), f(B), f(Cm), np.nan_to_num(t200.astype(float)).astype(np.float32), atr


def fwd(d, s):
    o, c = d.open.to_numpy(float), d.close.to_numpy(float); T = len(c)
    out = np.full((len(H), T), np.nan, np.float32)
    for k, h in enumerate(H):
        e = np.arange(T) + 1; x = np.arange(T) + h
        ok = x < T
        out[k, ok] = s * (c[x[ok]] / o[e[ok]] - 1) - COST
    return out


def run():
    P = pd.read_parquet(RD / "cash146.parquet")
    syms = sorted(P.symbol.unique())
    nA, nB, nC = len(a_labels()), len(b_labels()), len(c_labels())
    pooled = {(s, p): np.zeros((3, len(H), 2, nA, nC, nB), np.float64) for s in (1, -1) for p in PER}   # metric, h, trend, A, C, B
    cand = []
    t0 = time.time()
    for q, sym in enumerate(syms):
        d = adjusted(P, sym)
        if len(d) < 600:
            continue
        dates = d.date.to_numpy()
        for s in (1, -1):
            A, B, Cm, t200, _ = masks(d, s); F = fwd(d, s)
            per_stats = {}
            for pn, (a, b) in PER.items():
                pm = ((dates >= np.datetime64(a)) & (dates <= np.datetime64(b))).astype(np.float32)
                st = np.zeros((3, len(H), 2, nA, nC, nB), np.float32)
                for ti, tm in enumerate((np.ones_like(t200), t200)):
                    for ci in range(nC):
                        w = pm * tm * Cm[ci]
                        X = A * w                                     # nA x T
                        for hi in range(len(H)):
                            r = F[hi]; ok = ~np.isnan(r); r0 = np.where(ok, r, 0).astype(np.float32)
                            Xo = X * ok
                            st[0, hi, ti, :, ci, :] = Xo @ B.T
                            st[1, hi, ti, :, ci, :] = (Xo * (r0 > 0)) @ B.T
                            st[2, hi, ti, :, ci, :] = (Xo * r0) @ B.T
                pooled[(s, pn)] += st
                per_stats[pn] = st
            # stock-specific candidates: >= 8 signal days in DISC and >= 5 in VAL, win >= 70% and mean > 0 in BOTH
            D_, V_ = per_stats["DISC"], per_stats["VAL"]
            okm = (D_[0] >= 8) & (V_[0] >= 5) & (D_[1] >= 0.7 * D_[0]) & (V_[1] >= 0.7 * V_[0]) & (D_[2] > 0) & (V_[2] > 0)
            for idx in zip(*np.nonzero(okm)):
                hi, ti, ai, ci, bi = idx
                Hh = per_stats["HOLD"]
                cand.append((sym, s, hi, ti, ai, ci, bi, D_[0][idx], D_[1][idx] / D_[0][idx], D_[2][idx] / D_[0][idx],
                             V_[0][idx], V_[1][idx] / V_[0][idx], V_[2][idx] / V_[0][idx],
                             Hh[0][idx], (Hh[1][idx] / Hh[0][idx]) if Hh[0][idx] else np.nan, (Hh[2][idx] / Hh[0][idx]) if Hh[0][idx] else np.nan))
        if q % 10 == 0:
            print(q, sym, len(cand), round(time.time() - t0), flush=True)
    np.savez_compressed(RD / "pooled.npz", **{f"{s}_{p}": v for (s, p), v in pooled.items()})
    cols = ["sym", "side", "hi", "ti", "ai", "ci", "bi", "D_n", "D_win", "D_exp", "V_n", "V_win", "V_exp", "H_n", "H_win", "H_exp"]
    Cd = pd.DataFrame(cand, columns=cols); Cd.to_parquet(RD / "stock_candidates.parquet")
    print("done", len(Cd), round(time.time() - t0))


if __name__ == "__main__":
    run()
