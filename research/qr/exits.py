"""Exit engine (numba). For every bar i (signal at its close) and side, a trade enters at the NEXT bar's open and is resolved
for every exit scheme in one forward walk:
  stops   ATR1 / ATR1.5 / ATR2 (x ATR14 at the signal bar) · CANDLE (signal bar's far end ± 0.1 ATR) · SWING (5-bar extreme ± 0.1 ATR)
  exits   fixed targets 0.5 0.75 1 1.25 1.5 2 2.5 3 R · TIME (no target; session end intraday / max-hold swing) ·
          TRAIL (chandelier: stop follows the best close – 2 ATR, never loosens) · PARTIAL (half at 1R, stop to entry, rest at 2R)
Integrity: stop is checked before target inside a candle (both touched -> loss); a gap through the stop or target fills at
the open; a trade never crosses a session end (intraday) or a contract roll (brk) – it is closed at the last bar's close
before it; risk must be 0.2-6 ATR (else no trade); costs = per-commodity round-trip fraction / risk, in R.
QR-002 audit (2-Dec-2026): TIME stop bug fixed (see _walk). Returns R (net) and exit index arrays shaped (n_schemes, n)."""
import numpy as np
from numba import njit

RRS = np.array([0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0])
STOPS = ["ATR1", "ATR1.5", "ATR2", "CANDLE", "SWING"]
EXITS = [f"{r:g}R" for r in RRS] + ["TIME", "TRAIL", "PARTIAL"]
NX = len(EXITS)


def scheme_names():
    return [f"{s}|{e}" for s in STOPS for e in EXITS]


@njit(cache=True)
def _walk(o, h, l, c, atr, lo5, hi5, last, costv, side, out_r, out_x):
    n = len(c); nrr = 8
    rrs = np.array([0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0])
    for i in range(n - 1):
        a = atr[i]
        if not (a > 0) or last[i] <= i:
            continue
        j0 = i + 1
        e = o[j0]
        L = last[i]
        for si in range(5):
            if si == 0:
                stop = e - side * 1.0 * a
            elif si == 1:
                stop = e - side * 1.5 * a
            elif si == 2:
                stop = e - side * 2.0 * a
            elif si == 3:
                stop = (l[i] - 0.1 * a) if side > 0 else (h[i] + 0.1 * a)
            else:
                stop = (lo5[i] - 0.1 * a) if side > 0 else (hi5[i] + 0.1 * a)
            risk = side * (e - stop)
            if not (risk >= 0.2 * a and risk <= 6.0 * a):
                continue
            cr = costv[i] * e / risk
            base = si * 11
            res = np.full(nrr, np.nan); resx = np.full(nrr, -1)
            done_t = 0
            # trail / partial state
            tstop = stop; best = e; tr_done = False; tr_r = 0.0; tr_x = -1
            p_half = False; p_stop = stop; p_done = False; p_r = 0.0; p_x = -1
            time_r = np.nan; time_x = -1
            for j in range(j0, L + 1):
                oj, hj, lj, cj = o[j], h[j], l[j], c[j]
                # ---------- fixed-target schemes (shared stop)
                if done_t < nrr:
                    hit_stop = (lj <= stop) if side > 0 else (hj >= stop)
                    if j > j0 and side * (oj - stop) <= 0:
                        for k in range(nrr):
                            if np.isnan(res[k]):
                                res[k] = side * (oj - e) / risk; resx[k] = j; done_t += 1
                    elif hit_stop:
                        for k in range(nrr):
                            if np.isnan(res[k]):
                                res[k] = -1.0; resx[k] = j; done_t += 1
                    else:
                        for k in range(nrr):
                            if np.isnan(res[k]):
                                T = e + side * rrs[k] * risk
                                if (hj >= T) if side > 0 else (lj <= T):
                                    px = T
                                    if j > j0 and side * (oj - T) >= 0:
                                        px = oj
                                    res[k] = side * (px - e) / risk; resx[k] = j; done_t += 1
                # ---------- TIME (stop only). QR-002 audit fix: this check used to sit inside the fixed-target block, so once all
                # eight targets were resolved (price had reached 3R) the TIME scheme no longer saw its stop.
                if np.isnan(time_r):
                    if j > j0 and side * (oj - stop) <= 0:
                        time_r = side * (oj - e) / risk; time_x = j
                    elif (lj <= stop) if side > 0 else (hj >= stop):
                        time_r = -1.0; time_x = j
                # ---------- trail
                if not tr_done:
                    if j > j0 and side * (oj - tstop) <= 0:
                        tr_r = side * (oj - e) / risk; tr_x = j; tr_done = True
                    elif ((lj <= tstop) if side > 0 else (hj >= tstop)):
                        tr_r = side * (tstop - e) / risk; tr_x = j; tr_done = True
                    else:
                        if side * (cj - best) > 0:
                            best = cj
                        ns = best - side * 2.0 * a
                        if side * (ns - tstop) > 0:
                            tstop = ns
                # ---------- partial: half at 1R then stop to entry, rest at 2R
                if not p_done:
                    T1 = e + side * risk; T2 = e + side * 2.0 * risk
                    if j > j0 and side * (oj - p_stop) <= 0:
                        rr = side * (oj - e) / risk
                        p_r = (0.5 + 0.5 * rr) if p_half else rr; p_x = j; p_done = True
                    elif ((lj <= p_stop) if side > 0 else (hj >= p_stop)):
                        rr = side * (p_stop - e) / risk
                        p_r = (0.5 + 0.5 * rr) if p_half else rr; p_x = j; p_done = True
                    else:
                        if not p_half and ((hj >= T1) if side > 0 else (lj <= T1)):
                            p_half = True; p_stop = e
                            if (lj <= e) if side > 0 else (hj >= e):          # same candle came back to entry: assume stopped
                                if not ((hj >= T2) if side > 0 else (lj <= T2)):
                                    p_r = 0.5; p_x = j; p_done = True
                        if not p_done and p_half and ((hj >= T2) if side > 0 else (lj <= T2)):
                            p_r = 0.5 + 1.0; p_x = j; p_done = True
                if done_t >= nrr and not np.isnan(time_r) and tr_done and p_done:
                    break
            # session end / max hold / roll: close everything still open at the last bar's close
            cl = side * (c[L] - e) / risk
            for k in range(nrr):
                if np.isnan(res[k]):
                    res[k] = cl; resx[k] = L
                out_r[base + k, i] = res[k] - cr; out_x[base + k, i] = resx[k]
            if np.isnan(time_r):
                time_r = cl; time_x = L
            out_r[base + 8, i] = time_r - cr; out_x[base + 8, i] = time_x
            if not tr_done:
                tr_r = cl; tr_x = L
            out_r[base + 9, i] = tr_r - cr; out_x[base + 9, i] = tr_x
            if not p_done:
                p_r = (0.5 + 0.5 * cl) if p_half else cl; p_x = L
            out_r[base + 10, i] = p_r - cr; out_x[base + 10, i] = p_x


def last_index(day, brk, intraday, maxh):
    """last bar a trade entered after bar i may be held to: session end (intraday) or i+1+maxh, never across a roll."""
    n = len(day)
    last = np.empty(n, np.int64)
    # index of the last bar of each session day
    dcode = np.unique(day, return_inverse=True)[1]
    end_of_day = np.zeros(n, np.int64)
    k = n - 1
    for i in range(n - 1, -1, -1):
        if i == n - 1 or dcode[i + 1] != dcode[i]:
            k = i
        end_of_day[i] = k
    # next roll break position (first bar after an expiry) -> must exit before it
    nxt_brk = np.full(n, n, np.int64); nb = n
    for i in range(n - 1, -1, -1):
        nxt_brk[i] = nb
        if brk[i]:
            nb = i
    for i in range(n):
        if intraday:
            L = end_of_day[i + 1] if i + 1 < n and dcode[i + 1] == dcode[i] else -1
        else:
            L = min(i + 1 + maxh, n - 1)
        if L >= 0:
            L = min(L, nxt_brk[i] - 1) if nxt_brk[i] > i + 1 else -1
        last[i] = L
    return last


def outcomes(f, sym, intraday, maxh, sides=(1, -1)):
    """f: bars with open/high/low/close/atr/brk/day. -> {side: (R, X)} each shaped (len(STOPS)*NX, n)."""
    from research.qr.data import cost_frac
    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    atr = f["atr"].to_numpy(float)
    lo5 = f["low"].rolling(5, min_periods=1).min().to_numpy(float)
    hi5 = f["high"].rolling(5, min_periods=1).max().to_numpy(float)
    last = last_index(f["day"].to_numpy(), f["brk"].to_numpy(bool), intraday, maxh)
    cost = cost_frac(sym, c).astype(float)
    res = {}
    for sd in sides:
        R = np.full((len(STOPS) * NX, len(c)), np.nan); X = np.full((len(STOPS) * NX, len(c)), -1, np.int64)
        _walk(o, h, l, c, atr, lo5, hi5, last, cost, float(sd), R, X)
        res[sd] = (R, X)
    return res


@njit(cache=True)
def evaluate(mask, R, X, split, nsplit):
    """one trade at a time: signal bars in order, skip while a trade is open. -> per split: n, wins, sumR, sumWin, sumLoss,
    maxDD (R), max consecutive losses; plus the list is not returned (stats only)."""
    out = np.zeros((nsplit, 7))
    busy = -1
    peak = np.zeros(nsplit); eq = np.zeros(nsplit); cl = np.zeros(nsplit)
    for i in range(len(mask)):
        if not mask[i] or i <= busy:
            continue
        r = R[i]
        if np.isnan(r):
            continue
        s = split[i]
        out[s, 0] += 1
        if r > 0:
            out[s, 1] += 1; out[s, 3] += r; cl[s] = 0
        else:
            out[s, 4] += r; cl[s] += 1
            if cl[s] > out[s, 6]:
                out[s, 6] = cl[s]
        out[s, 2] += r
        eq[s] += r
        if eq[s] > peak[s]:
            peak[s] = eq[s]
        if peak[s] - eq[s] > out[s, 5]:
            out[s, 5] = peak[s] - eq[s]
        busy = X[i]
    return out


@njit(cache=True)
def trades(mask, R, X):
    """indices and R of the non-overlapping trades (for detailed reporting)."""
    idx = []; rr = []
    busy = -1
    for i in range(len(mask)):
        if not mask[i] or i <= busy:
            continue
        r = R[i]
        if np.isnan(r):
            continue
        idx.append(i); rr.append(r); busy = X[i]
    return np.array(idx), np.array(rr)
