"""Indicators (causal: every value at bar i uses bars <= i only)."""
import numpy as np
import pandas as pd
from numba import njit


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def sma(x, n):
    return pd.Series(x).rolling(n, min_periods=n).mean().to_numpy()


def wilder(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def atr(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    return wilder(tr, n)


def rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    up, dn = wilder(np.clip(d, 0, None), n), wilder(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn > 0, dn, np.nan))


def macd(c, f=12, s=26, g=9):
    m = ema(c, f) - ema(c, s)
    sg = ema(m, g)
    return m, sg, m - sg


def adx(h, l, c, n=14):
    up, dn = np.diff(h, prepend=h[0]), -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(h, l, c, n)
    pdi = 100 * wilder(pdm, n) / np.where(a > 0, a, np.nan); mdi = 100 * wilder(mdm, n) / np.where(a > 0, a, np.nan)
    dx = 100 * np.abs(pdi - mdi) / np.where(pdi + mdi > 0, pdi + mdi, np.nan)
    return wilder(np.nan_to_num(dx), n), pdi, mdi


def boll(c, n=20, k=2.0):
    m = sma(c, n); sd = pd.Series(c).rolling(n, min_periods=n).std(ddof=0).to_numpy()
    return m, m + k * sd, m - k * sd, sd


def stoch(h, l, c, n=14, d=3):
    hh = pd.Series(h).rolling(n, min_periods=n).max().to_numpy(); ll = pd.Series(l).rolling(n, min_periods=n).min().to_numpy()
    k = 100 * (c - ll) / np.where(hh - ll > 0, hh - ll, np.nan)
    return k, sma(np.nan_to_num(k, nan=50), d)


def willr(h, l, c, n=14):
    hh = pd.Series(h).rolling(n, min_periods=n).max().to_numpy(); ll = pd.Series(l).rolling(n, min_periods=n).min().to_numpy()
    return -100 * (hh - c) / np.where(hh - ll > 0, hh - ll, np.nan)


def cci(h, l, c, n=20):
    tp = (h + l + c) / 3; m = sma(tp, n)
    md = pd.Series(tp).rolling(n, min_periods=n).apply(lambda x: np.mean(np.abs(x - x.mean())), raw=True).to_numpy()
    return (tp - m) / (0.015 * np.where(md > 0, md, np.nan))


def mfi(h, l, c, v, n=14):
    tp = (h + l + c) / 3; mf = tp * v
    d = np.diff(tp, prepend=tp[0])
    pos = pd.Series(np.where(d > 0, mf, 0.0)).rolling(n, min_periods=n).sum().to_numpy()
    neg = pd.Series(np.where(d < 0, mf, 0.0)).rolling(n, min_periods=n).sum().to_numpy()
    return 100 - 100 / (1 + pos / np.where(neg > 0, neg, np.nan))


def obv(c, v):
    return np.cumsum(np.sign(np.diff(c, prepend=c[0])) * v)


@njit(cache=True)
def _supertrend(h, l, c, a, m):
    n = len(c); d = np.ones(n); up = np.zeros(n); dn = np.zeros(n)
    for i in range(n):
        mid = (h[i] + l[i]) / 2
        bu, bd = mid + m * a[i], mid - m * a[i]
        if i == 0:
            up[i], dn[i] = bu, bd; continue
        up[i] = bu if (bu < up[i - 1] or c[i - 1] > up[i - 1]) else up[i - 1]
        dn[i] = bd if (bd > dn[i - 1] or c[i - 1] < dn[i - 1]) else dn[i - 1]
        if d[i - 1] < 0 and c[i] > up[i - 1]:
            d[i] = 1
        elif d[i - 1] > 0 and c[i] < dn[i - 1]:
            d[i] = -1
        else:
            d[i] = d[i - 1]
    return d


def supertrend(h, l, c, n=10, m=3.0):
    return _supertrend(h, l, c, atr(h, l, c, n), m)


def heikin(o, h, l, c):
    hc = (o + h + l + c) / 4
    ho = np.empty_like(c); ho[0] = (o[0] + c[0]) / 2
    for i in range(1, len(c)):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    return ho, hc


@njit(cache=True)
def pivots(h, l, k):
    """confirmed fractal pivots: value known at bar i+k. Returns arrays (at the CONFIRMATION bar) of the latest two confirmed
    swing highs/lows and their bar indices: sh1, sh1i, sh2, sh2i, sl1, sl1i, sl2, sl2i (1 = latest)."""
    n = len(h)
    sh1 = np.full(n, np.nan); sh2 = np.full(n, np.nan); sl1 = np.full(n, np.nan); sl2 = np.full(n, np.nan)
    sh1i = np.full(n, -1); sh2i = np.full(n, -1); sl1i = np.full(n, -1); sl2i = np.full(n, -1)
    a1, a2, ai1, ai2 = np.nan, np.nan, -1, -1
    b1, b2, bi1, bi2 = np.nan, np.nan, -1, -1
    for i in range(n):
        j = i - k
        if j >= k:
            isH = True; isL = True
            for t in range(j - k, j + k + 1):
                if h[t] > h[j]:
                    isH = False
                if l[t] < l[j]:
                    isL = False
            if isH:
                a2, ai2 = a1, ai1; a1, ai1 = h[j], j
            if isL:
                b2, bi2 = b1, bi1; b1, bi1 = l[j], j
        sh1[i], sh2[i], sh1i[i], sh2i[i] = a1, a2, ai1, ai2
        sl1[i], sl2[i], sl1i[i], sl2i[i] = b1, b2, bi1, bi2
    return sh1, sh1i, sh2, sh2i, sl1, sl1i, sl2, sl2i


def xup(a, b):
    a = np.asarray(a, float); b = np.asarray(b, float) if np.ndim(b) else np.full(len(a), float(b))
    pa, pb = np.r_[np.nan, a[:-1]], np.r_[np.nan, b[:-1]]
    return (a > b) & (pa <= pb)


def roll_max(x, n):
    return pd.Series(x).rolling(n, min_periods=n).max().to_numpy()


def roll_min(x, n):
    return pd.Series(x).rolling(n, min_periods=n).min().to_numpy()


def shift(x, k=1):
    x = np.asarray(x, float)
    return np.r_[np.full(k, np.nan), x[:-k]] if k > 0 else x
