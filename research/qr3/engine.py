"""QR-003 outcome engine (daily candles, numba). For every day t (decision at its close), side, entry style, stop, reward:risk and
holding period, the net R of the trade that day would open.

Entry styles (what the brief calls 'better entry'):
  NEXT     next session's open
  LIMIT25  limit order 0.25 x ATR better than today's close, valid 2 sessions (no fill -> no trade)
  LIMIT50  limit 0.5 x ATR better, valid 3 sessions
  CONFIRM  delayed confirmation: next session must close in the trade's direction; enter at that close
  REJECT   rejection entry: next session dips >= 0.3 x ATR against the trade and closes back in our direction; enter at its close
Stop = k x ATR20 (daily, at t) from the fill; target = RR x stop. Inside a candle the stop counts first; on a limit-fill day
only the stop is checked (the order of the day's moves is unknown). A gap through stop / target fills at the open. Exit at the
close of the last holding session (H sessions after entry), or earlier at the session before a roll / data break.
Costs: commodity cost fraction (statutory + measured spread) of the entry price, in R."""
import numpy as np
from numba import njit

ENTRIES = ["NEXT", "LIMIT25", "LIMIT50", "CONFIRM", "REJECT"]
STOPS = [1.0, 1.5, 2.0]
RRS = [1.0, 1.5, 2.0]
HOLDS = [1, 2, 3, 5, 7, 10, 15, 30]


def configs():
    return [(e, k, rr, h) for e in range(len(ENTRIES)) for k in STOPS for rr in RRS for h in HOLDS]


@njit(cache=True)
def _one(o, h, l, c, atr, nxtbrk, cost, t, side, e, k, rr, H, out):
    """returns (R, exit_index) or (nan, -1)."""
    n = len(c)
    a = atr[t]
    if not (a > 0) or t + 1 >= n:
        return np.nan, -1
    # ---- entry
    j = -1; px = np.nan; limit_day = False; start = 0
    if e == 0:
        j = t + 1; px = o[j]; start = j
    elif e == 1 or e == 2:
        off = 0.25 if e == 1 else 0.5
        days = 2 if e == 1 else 3
        lim = c[t] - side * off * a
        for q in range(t + 1, min(t + 1 + days, n)):
            if q >= nxtbrk[t]:
                break
            if side > 0 and l[q] <= lim:
                j = q; px = min(o[q], lim); limit_day = True; break
            if side < 0 and h[q] >= lim:
                j = q; px = max(o[q], lim); limit_day = True; break
        if j < 0:
            return np.nan, -1
        start = j
    elif e == 3:
        q = t + 1
        if side * (c[q] - c[t]) <= 0:
            return np.nan, -1
        j = q; px = c[q]; start = q + 1
    else:
        q = t + 1
        dip = (c[t] - l[q]) if side > 0 else (h[q] - c[t])
        if not (dip >= 0.3 * a and side * (c[q] - o[q]) > 0):
            return np.nan, -1
        j = q; px = c[q]; start = q + 1
    if j >= nxtbrk[t]:
        return np.nan, -1
    risk = k * a
    stop = px - side * risk; tgt = px + side * rr * risk
    last = min(j + H - 1 if e <= 2 else j + H, nxtbrk[t] - 1, n - 1)
    if last < start:
        return np.nan, -1
    cr = cost * px / risk
    for q in range(start, last + 1):
        if q > j:                                              # a gap through stop / target fills at the open
            if side * (o[q] - stop) <= 0:
                return side * (o[q] - px) / risk - cr, q
            if side * (o[q] - tgt) >= 0:
                return side * (o[q] - px) / risk - cr, q
        hs = (l[q] <= stop) if side > 0 else (h[q] >= stop)
        if hs:
            return -1.0 - cr, q
        if limit_day and q == j:
            continue
        ht = (h[q] >= tgt) if side > 0 else (l[q] <= tgt)
        if ht:
            return rr - cr, q
    return side * (c[last] - px) / risk - cr, last


@njit(cache=True)
def outcomes(o, h, l, c, atr, nxtbrk, cost, side, cfg):
    """cfg: (m, 4) float array of (entry, k, rr, H). -> R (m, n), X (m, n)."""
    n = len(c); m = cfg.shape[0]
    R = np.full((m, n), np.nan); X = np.full((m, n), -1, np.int64)
    for p in range(m):
        e = int(cfg[p, 0]); k = cfg[p, 1]; rr = cfg[p, 2]; H = int(cfg[p, 3])
        for t in range(n - 1):
            r, x = _one(o, h, l, c, atr, nxtbrk, cost, t, side, e, k, rr, H, None)
            R[p, t] = r; X[p, t] = x
    return R, X


@njit(cache=True)
def take(mask, R, X):
    """non-overlapping trades of one config: -> indices, R."""
    idx = []; rr = []; busy = -1
    for t in range(len(mask)):
        if not mask[t] or t <= busy:
            continue
        r = R[t]
        if np.isnan(r):
            continue
        idx.append(t); rr.append(r); busy = X[t]
    return np.array(idx, np.int64), np.array(rr)


def next_break(brk):
    n = len(brk); out = np.full(n, n, np.int64); nb = n
    for i in range(n - 1, -1, -1):
        out[i] = nb
        if brk[i]:
            nb = i
    return out


def atr20(h, l, c):
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    import pandas as pd
    return pd.Series(tr).ewm(alpha=1 / 20, adjust=False).mean().to_numpy()
