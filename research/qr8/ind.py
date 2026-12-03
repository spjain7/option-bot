"""indicators (causal)"""
import numpy as np
import pandas as pd
from numba import njit


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def sma(x, n):
    return pd.Series(x).rolling(n).mean().to_numpy()


def std(x, n):
    return pd.Series(x).rolling(n).std().to_numpy()


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def rsi(c, n):
    d = np.diff(c, prepend=c[0]); up = rma(np.clip(d, 0, None), n); dn = rma(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def rsi_sma(c, n):           # CommodityTraderAI uses simple rolling means
    d = np.diff(c, prepend=np.nan); g = pd.Series(np.where(d > 0, d, 0)).rolling(n).mean(); lo = pd.Series(np.where(d < 0, -d, 0)).rolling(n).mean()
    return (100 - 100 / (1 + g / lo)).to_numpy()


def tr(h, l, c):
    pc = np.r_[c[0], c[:-1]]
    return np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))


def atr(h, l, c, n=14):
    return rma(tr(h, l, c), n)


def macd(c, f=12, s=26, g=9):
    m = ema(c, f) - ema(c, s); sg = ema(m, g)
    return m, sg, m - sg


def adx(h, l, c, n=14):
    up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = rma(tr(h, l, c), n); a = np.where(a == 0, 1e-12, a)
    pdi = 100 * rma(pdm, n) / a; ndi = 100 * rma(ndm, n) / a
    dx = 100 * np.abs(pdi - ndi) / np.where(pdi + ndi == 0, 1e-12, pdi + ndi)
    return rma(dx, n)


@njit(cache=True)
def _st(h, l, c, a, m):
    n = len(c); up = np.empty(n); dn = np.empty(n); d = np.ones(n); line = np.empty(n)
    for i in range(n):
        hl = (h[i] + l[i]) / 2; bu = hl + m * a[i]; bl = hl - m * a[i]
        if i == 0:
            up[i] = bu; dn[i] = bl; line[i] = bl; continue
        up[i] = bu if (bu < up[i - 1] or c[i - 1] > up[i - 1]) else up[i - 1]
        dn[i] = bl if (bl > dn[i - 1] or c[i - 1] < dn[i - 1]) else dn[i - 1]
        if d[i - 1] == 1:
            d[i] = -1 if c[i] < dn[i] else 1
        else:
            d[i] = 1 if c[i] > up[i] else -1
        line[i] = dn[i] if d[i] == 1 else up[i]
    return d, line


def supertrend(h, l, c, n=10, m=3.0):
    return _st(h, l, c, atr(h, l, c, n), m)


@njit(cache=True)
def _rngfilt(x, r):
    n = len(x); f = np.empty(n); f[0] = x[0]
    for i in range(1, n):
        if x[i] > f[i - 1]:
            f[i] = f[i - 1] if x[i] - r[i] < f[i - 1] else x[i] - r[i]
        else:
            f[i] = f[i - 1] if x[i] + r[i] > f[i - 1] else x[i] + r[i]
    return f


def range_filter_flips(c, per=100, mult=3.0):
    """Agent Indicator (Range Filter): +1 long flip / -1 short flip bars."""
    av = ema(np.abs(np.diff(c, prepend=c[0])), per); sm = ema(av, per * 2 - 1) * mult
    f = _rngfilt(c, sm)
    upw = np.zeros(len(c)); dnw = np.zeros(len(c))
    for i in range(1, len(c)):
        upw[i] = upw[i - 1] + 1 if f[i] > f[i - 1] else (0 if f[i] < f[i - 1] else upw[i - 1])
        dnw[i] = dnw[i - 1] + 1 if f[i] < f[i - 1] else (0 if f[i] > f[i - 1] else dnw[i - 1])
    lc = (c > f) & (upw > 0); sc = (c < f) & (dnw > 0)
    ci = np.zeros(len(c)); flip = np.zeros(len(c))
    for i in range(1, len(c)):
        ci[i] = 1 if lc[i] else (-1 if sc[i] else ci[i - 1])
        if lc[i] and ci[i - 1] == -1:
            flip[i] = 1
        elif sc[i] and ci[i - 1] == 1:
            flip[i] = -1
    return flip


def hurst(c, win=252, lags=(2, 4, 8, 16, 32)):
    """rolling variance-scaling Hurst estimate of log prices (std of lagged differences ~ lag^H)."""
    x = np.log(c); n = len(x); H = np.full(n, np.nan); L = np.log(lags)
    diffs = [pd.Series(x).diff(k) for k in lags]
    sds = np.column_stack([d.rolling(win).std().to_numpy() for d in diffs])
    ok = ~np.isnan(sds).any(1)
    Y = np.log(sds[ok]); Lm = L - L.mean()
    H[ok] = ((Y - Y.mean(1, keepdims=True)) * Lm).sum(1) / (Lm ** 2).sum()
    return H


def shift(x, k=1):
    x = np.asarray(x, float)
    return np.r_[np.full(k, np.nan), x[:-k]] if k > 0 else x


def roll_max(x, n):
    return pd.Series(x).rolling(n).max().to_numpy()


def roll_min(x, n):
    return pd.Series(x).rolling(n).min().to_numpy()


def cross_up(a, b):
    a = np.asarray(a, float); b = np.broadcast_to(np.asarray(b, float), a.shape)
    return (a > b) & (shift(a) <= shift(b))


def cross_dn(a, b):
    a = np.asarray(a, float); b = np.broadcast_to(np.asarray(b, float), a.shape)
    return (a < b) & (shift(a) >= shift(b))
