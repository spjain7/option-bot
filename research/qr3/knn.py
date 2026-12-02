"""QR-003 historical analogues: for every day, the 25 most similar past 20-day price shapes (z-normalised closes; Euclidean
pre-filter to 60, then Dynamic Time Warping with a 3-day band) taken only from days whose outcome was already known (>= 35
sessions earlier: every holding period and entry delay resolved). The analogues' outcomes vote: trade when at least theta of them won and their mean R is positive.
theta and the trade settings are chosen on DISC+VAL; TEST / FWD reported.   python -m research.qr3.knn"""
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

from research.qr3 import data as D, discover as DS, engine as E

RES = Path("/home/claude/rd/qr3")
W, PRE, K, GAP = 20, 60, 25, 35


@njit(cache=True)
def dtw(a, b, band):
    n = len(a); INF = 1e18
    M = np.full((n + 1, n + 1), INF); M[0, 0] = 0.0
    for i in range(1, n + 1):
        for j in range(max(1, i - band), min(n, i + band) + 1):
            c = (a[i - 1] - b[j - 1]) ** 2
            M[i, j] = c + min(M[i - 1, j], M[i, j - 1], M[i - 1, j - 1])
    return M[n, n]


@njit(cache=True)
def neighbours(Z, ok, start):
    n, w = Z.shape
    out = np.full((n, K), -1, np.int64)
    for t in range(start, n):
        if not ok[t]:
            continue
        lim = t - GAP
        if lim < 300:
            continue
        d = np.full(lim, 1e18)
        for s in range(W, lim):
            if ok[s]:
                acc = 0.0
                for q in range(w):
                    acc += (Z[t, q] - Z[s, q]) ** 2
                d[s] = acc
        pre = np.argsort(d)[:PRE]
        dd = np.empty(PRE)
        for q in range(PRE):
            dd[q] = dtw(Z[t], Z[pre[q]], 3) if d[pre[q]] < 1e17 else 1e18
        o = np.argsort(dd)[:K]
        for q in range(K):
            out[t, q] = pre[o[q]]
    return out


def run():
    rows = []
    for sym in D.SYMS:
        d, F, a, oc = DS.prepare(sym)
        c = d.close.to_numpy(float)
        Z = np.full((len(c), W), np.nan)
        for t in range(W - 1, len(c)):
            x = c[t - W + 1:t + 1]; Z[t] = (x - x.mean()) / (x.std() + 1e-12)
        ok = ~np.isnan(Z).any(1)
        nb = neighbours(np.nan_to_num(Z), ok, 0)
        split = d.split.to_numpy()
        for sd in (1, -1):
            R, X = oc[sd]
            for p in range(len(DS.CFG)):
                win = (R[p] > 0).astype(float); win[np.isnan(R[p])] = np.nan
                vals = np.where(nb >= 0, win[np.clip(nb, 0, None)], np.nan)
                rr_ = np.where(nb >= 0, R[p][np.clip(nb, 0, None)], np.nan)
                pw = np.nanmean(vals, 1); pm = np.nanmean(rr_, 1)
                for th in (0.6, 0.65, 0.7, 0.75, 0.8):
                    mask = (pw >= th) & (pm > 0)
                    ev = DS.evaluate(mask, R[p], X[p], split, d.time)
                    if DS.passes(ev):
                        idx, r_ = ev.pop("trades")
                        e, k, rrv, h = DS.cfg_name(p)
                        rows.append(dict(method="KNN-DTW", sym=sym, side="BUY" if sd > 0 else "SELL",
                                         rule=f"at least {th:.0%} of the 25 closest past 20-day price shapes (DTW) won this exact trade, and their average R > 0",
                                         cfg=p, entry=e, stop_atr=k, rr=rrv, hold_days=h, trade_idx=idx.tolist(), **ev))
        print(f"[knn] {sym}: {sum(r['sym'] == sym for r in rows)} rules passed DISC+VAL", flush=True)
    K_ = pd.DataFrame(rows); K_.to_parquet(RES / "found_knn.parquet")
    return K_


if __name__ == "__main__":
    run()
