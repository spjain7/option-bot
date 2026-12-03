"""QR-009 stage 2: non-overlapping trade simulation of screened entries with every exit type, on the cash-adjusted daily series.
Exit types:  T{h}      hold h sessions (exit at the close of session h)
             RSIREC    first close with RSI(rule's RSI period, else 2) back above 50 (SELL below 50), max 15 sessions
             MAREC     first close back above the rule's SMA (else SMA5), max 15 sessions
             FIX{t}/{s} fixed target t% / stop s% (intrabar, stop first if both), max 10 sessions
             ATR{t}/{s} target t x ATR14 / stop s x ATR14, max 10 sessions
Entry: next session's open. Costs 0.06% round trip. One trade at a time per stock and rule."""
import re
import numpy as np
import pandas as pd

from research.qr8 import sim as SIM
from research.qr9 import grid as G

EXITS = ["T1", "T2", "T3", "T5", "T7", "T10", "T15", "RSIREC", "MAREC", "FIX3/3", "FIX2/4", "FIX5/5", "FIX3/6",
         "ATR1/1", "ATR1/2", "ATR1.5/1.5", "ATR2/2"]


def rule_mask(d, s, ai, bi, ci, ti, cache=None):
    key = (id(d), s)
    if cache is not None and key in cache:
        A, B, Cm, t200, atr = cache[key]
    else:
        A, B, Cm, t200, atr = G.masks(d, s)
        if cache is not None:
            cache[key] = (A, B, Cm, t200, atr)
    m = (A[ai] > 0) & (B[bi] > 0) & (Cm[ci] > 0)
    if ti:
        m &= t200 > 0
    return m, atr


def simulate(d, s, sig, ex, ai=0, bi=0, atr=None):
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close")); n = len(c)
    idx = np.flatnonzero(sig[:-1]); K = len(idx)
    if K == 0:
        return None
    ent = (idx + 1).astype(np.int64); fill = o[ent]
    nan = np.full(K, np.nan); xm = np.zeros(n, bool); cap = 15
    stop = nan.copy(); tgt = nan.copy()
    if ex.startswith("T"):
        hh = int(ex[1:]); last = np.minimum(idx + hh, n - 1)
    else:
        if ex == "RSIREC":
            bl = G.b_labels()[bi]; m_ = re.match(r"RSI(\d+)<", bl); rn = int(m_.group(1)) if m_ else 2
            r = G.rsi(c, rn); xm = (r > 50) if s > 0 else (r < 50)
        elif ex == "MAREC":
            al = G.a_labels()[ai]; m_ = re.search(r"SMA(\d+)", al); p = int(m_.group(1)) if m_ else 5
            m = G.sma(c, p); xm = (c > m) if s > 0 else (c < m)
        elif ex.startswith("FIX"):
            t_, s_ = (float(x) / 100 for x in ex[3:].split("/")); cap = 10
            stop = fill * (1 - s * s_); tgt = fill * (1 + s * t_)
        elif ex.startswith("ATR"):
            t_, s_ = (float(x) for x in ex[3:].split("/")); cap = 10; a = atr[idx]
            stop = fill - s * s_ * a; tgt = fill + s * t_ * a
        last = np.minimum(ent + cap - 1, n - 1)
        xm = np.nan_to_num(np.asarray(xm, float)).astype(bool)
    res = SIM.run(o, h, l, c, ent, np.full(K, float(s)), np.zeros(K, np.int64), nan, stop.astype(float), tgt.astype(float),
                  last.astype(np.int64), nan, nan, nan, xm, 0)
    res = res[~np.isnan(res[:, 0])]
    if not len(res):
        return None
    e = res[:, 0].astype(int); x = res[:, 2].astype(int)
    seg_hi = np.array([h[a:b + 1].max() for a, b in zip(e, x)]); seg_lo = np.array([l[a:b + 1].min() for a, b in zip(e, x)])
    T = pd.DataFrame(dict(signal_day=d.date.to_numpy()[e - 1], entry_day=d.date.to_numpy()[e], exit_day=d.date.to_numpy()[x],
                          entry=res[:, 1], exit=res[:, 3], high=seg_hi, low=seg_lo, reason=res[:, 4].astype(int), days=x - e + 1))
    T["ret"] = s * (T.exit / T.entry - 1) - G.COST
    T["best"] = s * (np.where(s > 0, T.high, T.low) / T.entry - 1); T["worst"] = s * (np.where(s > 0, T.low, T.high) / T.entry - 1)
    T["period"] = np.select([T.entry_day < np.datetime64("2017-01-01"), T.entry_day < np.datetime64("2022-01-01")], ["DISC", "VAL"], "HOLD")
    return T


def pstats(T):
    out = {}
    for p in ("DISC", "VAL", "HOLD"):
        r = T.ret[T.period == p].to_numpy()
        out[f"{p}_n"] = len(r); out[f"{p}_win"] = float((r > 0).mean()) if len(r) else np.nan; out[f"{p}_exp"] = float(r.mean()) if len(r) else np.nan
        w, lo = r[r > 0], r[r <= 0]
        out[f"{p}_pf"] = float(w.sum() / -lo.sum()) if lo.sum() < 0 else (np.inf if len(w) else np.nan)
    return out
