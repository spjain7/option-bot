"""QR-008 replicated strategies. Each function returns a dict of candidate trades for ONE side (+1 BUY / -1 SELL):
  sig   : bool array, True on the signal bar (decided at its CLOSE)
  ent   : optional int array of entry bars per signal (default: next bar, market at its open)
  etype, epx : optional order type (1 stop / 2 limit) and price per signal
  stop_px / stop_d : stop price per signal, or distance from the fill (absolute price units)
  tgt_px / tgt_d   : target price / distance (nan = none)
  last  : optional int array: forced exit bar per signal (default: daily -> cap; intraday -> end of the signal's day)
  be_trig, be_lock, trail : optional distances
  xmask : bool array (full length): exit at close when True;   xmin: min bars held before xmask counts
Rules follow the source code / write-up; where the source used data we do not have (COT, news, VIX), that input is dropped and
noted in NOTE.  Intraday 'MCX' session 09:00-23:30, 'NSE' 09:15-15:30."""
import numpy as np
import pandas as pd

from research.qr8 import ind as I

NaN = np.nan
REG = {}


def reg(sid, name, src, url, tf, rules, markets=("MCX", "NSE"), note="", only=None):
    def deco(f):
        REG[sid] = dict(id=sid, name=name, source=src, url=url, tf=tf, rules=rules, markets=markets, note=note, only=only, f=f)
        return f
    return deco


def tod(d):
    return d.time.dt.strftime("%H:%M").to_numpy()


def first_bar_of_day(d):
    day = d.day.to_numpy()
    return np.r_[True, day[1:] != day[:-1]]


# ───────────────────────────── DAILY / POSITIONAL ─────────────────────────────

@reg("D01", "Crude MA20 deviation mean-reversion", "JavierLuqueGarcia/Crude-oil-Backtest",
     "https://github.com/JavierLuqueGarcia/Crude-oil-Backtest", "1d",
     "BUY when close is more than 5% below its 20-day average; exit when close is back above the average. SELL mirror "
     "(5% above, exit below). No stop (as published).")
def d01(d, s, x):
    c = d.close.to_numpy(); m = I.sma(c, 20); dev = (c - m) / m * 100
    return dict(sig=(dev < -5) if s > 0 else (dev > 5), xmask=(dev > 0) if s > 0 else (dev < 0))


@reg("D02", "MACD trend following, 20-day channel exit", "Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research",
     "https://github.com/Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research", "1d",
     "BUY when MACD(12,26,9) crosses above its signal line; exit when the day's low breaks the lowest low of the prior 20 days. "
     "SELL mirror (cross below; exit above the prior 20-day high).")
def d02(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    m, sg, _ = I.macd(c)
    sig = I.cross_up(m, sg) if s > 0 else I.cross_dn(m, sg)
    xm = (l < I.shift(I.roll_min(l, 20))) if s > 0 else (h > I.shift(I.roll_max(h, 20)))
    return dict(sig=sig, xmask=xm)


@reg("D03", "Hurst + Z-score mean reversion", "Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research",
     "https://github.com/Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research", "1d",
     "Z = (close - SMA20) / SD20. If the rolling 252-day Hurst exponent < 0.5: BUY when Z < -2, SELL when Z > +2; exit when Z "
     "crosses back through 0.", note="Hurst estimated by variance scaling (lags 2-32), not the source's lag-100 R/S fit.")
def d03(d, s, x):
    c = d.close.to_numpy(); z = (c - I.sma(c, 20)) / I.std(c, 20); H = I.hurst(c)
    sig = (H < 0.5) & ((z < -2) if s > 0 else (z > 2))
    return dict(sig=sig, xmask=(z >= 0) if s > 0 else (z <= 0))


@reg("D04", "Bollinger breakout with 200-day trend filter", "Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research",
     "https://github.com/Techno-Quant10/Commodity-Futures-Strategy-Archetype-Research", "1d",
     "BUY when close > upper Bollinger band (20, 2 SD) and close > SMA200; exit when the low breaks the prior 10-day low. SELL mirror.")
def d04(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    m, sd, s200 = I.sma(c, 20), I.std(c, 20), I.sma(c, 200)
    sig = ((c > m + 2 * sd) & (c > s200)) if s > 0 else ((c < m - 2 * sd) & (c < s200))
    xm = (l < I.shift(I.roll_min(l, 10))) if s > 0 else (h > I.shift(I.roll_max(h, 10)))
    return dict(sig=sig, xmask=xm)


def _cusum_regime(c, w=20, delta=2.0):
    ref = pd.Series(c).rolling(w, min_periods=1).mean().to_numpy(); thr = delta * I.std(c, 10)
    up = np.zeros(len(c)); dn = np.zeros(len(c))
    for i in range(1, len(c)):
        dv = c[i] - ref[i]
        if dv > 0:
            up[i] = up[i - 1] + dv
        else:
            dn[i] = dn[i - 1] - dv
    reg_ = np.zeros(len(c))
    reg_[(up > thr) & (c > ref)] = 1; reg_[(dn > thr) & (c < ref)] = -1
    return reg_


@reg("D05", "Natural-gas CUSUM regime + EMA/MACD", "Meet-Tilala/Natural-Gas-Futures-Trading",
     "https://github.com/Meet-Tilala/Natural-Gas-Futures-Trading", "1d",
     "CUSUM regime (reference SMA20, threshold 2 x SD10). BUY when EMA12 is rising and the regime was Bullish today and yesterday; "
     "SELL when the MACD histogram is falling and the regime was Bearish today and yesterday. Exit: stop 3%, target 6%, or two "
     "Neutral days.", note="COT, storage and weather inputs not available; technical core only.")
def d05(d, s, x):
    c = d.close.to_numpy(); r = _cusum_regime(c); e12 = I.ema(c, 12); _, _, hist = I.macd(c)
    if s > 0:
        sig = (e12 > I.shift(e12)) & (r == 1) & (I.shift(r) == 1)
    else:
        sig = (hist < I.shift(hist)) & (r == -1) & (I.shift(r) == -1)
    o = d.open.to_numpy()
    return dict(sig=sig, stop_frac=0.03, tgt_frac=0.06, xmask=(r == 0) & (I.shift(r) == 0))


@reg("D06", "Momentum (10-day) + EMA10", "aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI",
     "https://github.com/aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI", "1d",
     "BUY while 10-day momentum > 0 and close > EMA10 (enter when it turns on, exit when it turns off). SELL mirror.")
def d06(d, s, x):
    c = d.close.to_numpy(); mom = c - I.shift(c, 10); e = I.ema(c, 10)
    on = ((mom > 0) & (c > e)) if s > 0 else ((mom < 0) & (c < e))
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D07", "Bollinger range trading", "aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI",
     "https://github.com/aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI", "1d",
     "BUY when close <= lower Bollinger band (20, 2); hold while it stays there. SELL when close >= upper band.",
     note="Source used full-sample band means (look-ahead); rolling bands used here.")
def d07(d, s, x):
    c = d.close.to_numpy(); m, sd = I.sma(c, 20), I.std(c, 20)
    on = (c <= m - 2 * sd) if s > 0 else (c >= m + 2 * sd)
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D08", "20-day close breakout + MA10", "aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI",
     "https://github.com/aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI", "1d",
     "BUY when close > highest close of the prior 20 days and close > MA10; position held only while the condition holds. SELL mirror.")
def d08(d, s, x):
    c = d.close.to_numpy(); m10 = I.sma(c, 10)
    on = ((c > I.shift(I.roll_max(c, 20))) & (c > m10)) if s > 0 else ((c < I.shift(I.roll_min(c, 20))) & (c < m10))
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D09", "MA deviation 5% + RSI(14) extreme", "aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI",
     "https://github.com/aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI", "1d",
     "BUY when close is > 5% below SMA20 and RSI14 < 30; hold while true. SELL when > 5% above and RSI14 > 70.")
def d09(d, s, x):
    c = d.close.to_numpy(); m = I.sma(c, 20); dev = (c - m) / m; r = I.rsi_sma(c, 14)
    on = ((dev < -0.05) & (r < 30)) if s > 0 else ((dev > 0.05) & (r > 70))
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D10", "Seasonal months + EMA10", "aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI",
     "https://github.com/aguru-venkata-saisantosh-patnaik/Commodity_Trader_AI", "1d",
     "BUY in Jan, Feb, Nov, Dec while close > EMA10; SELL in May-Aug while close < EMA10; hold while true.")
def d10(d, s, x):
    c = d.close.to_numpy(); e = I.ema(c, 10); mo = d.time.dt.month.to_numpy()
    on = (np.isin(mo, [1, 2, 11, 12]) & (c > e)) if s > 0 else (np.isin(mo, [5, 6, 7, 8]) & (c < e))
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D11", "KNN(15) daily direction model", "darshitxshah/ml-metal-futures-trading",
     "https://github.com/darshitxshah/ml-metal-futures-trading", "1d",
     "Features: 1d and 5d returns, close/MA5, close/MA20, 10-day volatility, 5-day volume change. KNN(15) predicts tomorrow up/down; "
     "BUY when the up-probability is above its own rolling 60th percentile (126 days); exit when it drops below. SELL when below the "
     "40th percentile. Model refitted every year on all earlier years (walk-forward).",
     note="Source used one 80/20 split; walk-forward yearly refit used here so every year is out-of-sample.")
def d11(d, s, x):
    from sklearn.neighbors import KNeighborsClassifier
    from sklearn.preprocessing import StandardScaler
    c = d.close.to_numpy(); v = d.volume.to_numpy(float)
    F = np.column_stack([pd.Series(c).pct_change(), pd.Series(c).pct_change(5), c / I.sma(c, 5), c / I.sma(c, 20),
                         pd.Series(c).pct_change().rolling(10).std(), pd.Series(v).replace(0, np.nan).pct_change(5).clip(-5, 5).fillna(0)])
    y = (np.r_[c[1:], np.nan] > c).astype(float); y[-1] = np.nan
    yr = d.time.dt.year.to_numpy(); p = np.full(len(c), np.nan); ok = ~np.isnan(F).any(1)
    for Y in np.unique(yr):
        tr = ok & (yr < Y) & ~np.isnan(y)
        te = ok & (yr == Y)
        if tr.sum() < 500 or not te.any():
            continue
        sc = StandardScaler().fit(F[tr]); m = KNeighborsClassifier(15).fit(sc.transform(F[tr]), y[tr])
        p[te] = m.predict_proba(sc.transform(F[te]))[:, 1]
    ps = pd.Series(p).shift(1)
    thr = ps.rolling(126, min_periods=30).quantile(0.6 if s > 0 else 0.4).to_numpy()
    on = (p > thr) if s > 0 else (p < thr)
    on = on & ~np.isnan(p)
    return dict(sig=on & ~(I.shift(on) > 0), xmask=~on)


@reg("D12", "Gold/Silver ratio laggard (GSR-Alpha)", "parthsarthisaxena/GSR-Alpha", "https://github.com/parthsarthisaxena/GSR-Alpha",
     "1d", "Z = 60-day z-score of GOLD/SILVER price ratio; trade only when the 60-day return correlation >= 0.5. Z > +1.5: BUY SILVER "
     "(laggard) / SELL GOLD (leader). Z < -1.5: BUY GOLD / SELL SILVER. Exit when |Z| <= 0.3, stop 8%, or 20 sessions.",
     markets=("MCX",), only=("GOLD", "SILVER"), note="VIX filter dropped. SELL legs are our mirror (source traded long laggard only).")
def d12(d, s, x):
    from research.qr8 import data as D
    g = D.daily("GOLD").set_index("day").close; sv = D.daily("SILVER").set_index("day").close
    r = (g / sv).dropna(); z = (r - r.rolling(60).mean()) / r.rolling(60).std()
    corr = g.pct_change().rolling(60).corr(sv.pct_change())
    Z = z.reindex(d.day).to_numpy(); Cr = corr.reindex(d.day).to_numpy(); ok = Cr >= 0.5
    sym = x["sym"]
    if (sym == "SILVER") == (s > 0):
        sig = ok & (Z > 1.5)          # silver lagging -> buy silver ; gold leading -> sell gold
    else:
        sig = ok & (Z < -1.5)
    return dict(sig=sig, stop_frac=0.08, xmask=np.abs(Z) <= 0.3, hold=20)


@reg("D13", "'Best MACD' (86% claim): histogram cross below zero + EMA200", "losingloonies/Best-MACD-Trading-Validation",
     "https://github.com/losingloonies/Best-MACD-Trading-Validation", "1d",
     "BUY when the MACD histogram turns from negative to positive while MACD and signal are both below zero and close > EMA200. "
     "Stop 2% / target 3%. SELL mirror.")
def d13(d, s, x):
    c = d.close.to_numpy(); m, sg, hi = I.macd(c); e200 = I.ema(c, 200)
    if s > 0:
        sig = (I.shift(hi) < 0) & (hi > 0) & (m < 0) & (sg < 0) & (c > e200)
    else:
        sig = (I.shift(hi) > 0) & (hi < 0) & (m > 0) & (sg > 0) & (c < e200)
    return dict(sig=sig, stop_frac=0.02, tgt_frac=0.03, hold=250)


@reg("D14", "RSI2 reversion (2 down closes, SMA200)", "vishalagar/india-trading-bot", "https://github.com/vishalagar/india-trading-bot",
     "1d", "BUY when close > SMA200, RSI(2) < 10 and two consecutive down closes; exit when close > SMA5 or after 7 sessions; "
     "stop 2.5 x ATR14. SELL mirror.", note="VIX / FII regime gates dropped.")
def d14(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    r2 = I.rsi(c, 2); s200, s5 = I.sma(c, 200), I.sma(c, 5); a = I.atr(h, l, c)
    if s > 0:
        sig = (c > s200) & (r2 < 10) & (c < I.shift(c)) & (I.shift(c) < I.shift(c, 2)); xm = c > s5
    else:
        sig = (c < s200) & (r2 > 90) & (c > I.shift(c)) & (I.shift(c) > I.shift(c, 2)); xm = c < s5
    return dict(sig=sig, stop_d=2.5 * a, xmask=xm, hold=7)


@reg("D15", "EMA20/50 trend + ADX + Supertrend trail", "vishalagar/india-trading-bot", "https://github.com/vishalagar/india-trading-bot",
     "1d", "BUY when EMA20 crossed above EMA50 within the last 3 sessions, ADX14 >= 22 and close > EMA20; stop 2 x ATR14; exit on the "
     "opposite EMA cross or a Supertrend(10,3) flip. SELL mirror.")
def d15(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    e20, e50 = I.ema(c, 20), I.ema(c, 50); ax = I.adx(h, l, c); a = I.atr(h, l, c); stdir, _ = I.supertrend(h, l, c, 10, 3.0)
    cu = I.cross_up(e20, e50) if s > 0 else I.cross_dn(e20, e50)
    recent = pd.Series(cu).rolling(3).max().to_numpy() > 0
    sig = recent & (ax >= 22) & ((c > e20) if s > 0 else (c < e20))
    sig = sig & ~(I.shift(sig) > 0)
    xm = (I.cross_dn(e20, e50) | (stdir < 0)) if s > 0 else (I.cross_up(e20, e50) | (stdir > 0))
    return dict(sig=sig, stop_d=2 * a, xmask=xm)


@reg("D16", "Connors RSI(2) < 10 above SMA200, exit > SMA5", "QuantifiedStrategies / Connors", "https://www.quantifiedstrategies.com/rsi-2-strategy/",
     "1d", "BUY when RSI(2) < 10 and close > SMA200; exit when close > SMA5 (20-session cap). SELL mirror (RSI2 > 90 below SMA200).")
def d16(d, s, x):
    c = d.close.to_numpy(); r2 = I.rsi(c, 2); s200, s5 = I.sma(c, 200), I.sma(c, 5)
    return dict(sig=((r2 < 10) & (c > s200)) if s > 0 else ((r2 > 90) & (c < s200)), xmask=(c > s5) if s > 0 else (c < s5), hold=20)


@reg("D17", "Triple RSI (91% claim)", "QuantifiedStrategies", "https://quantifiedstrategies.substack.com/p/a-simple-trading-strategy-with-a",
     "1d", "BUY when RSI(5) < 30, RSI(5) fell 3 days in a row, RSI(5) 3 days ago < 60 and close > SMA200; exit when RSI(5) > 50. SELL mirror.")
def d17(d, s, x):
    c = d.close.to_numpy(); r = I.rsi(c, 5); s200 = I.sma(c, 200); sh = I.shift
    if s > 0:
        sig = (r < 30) & (r < sh(r)) & (sh(r) < sh(r, 2)) & (sh(r, 2) < sh(r, 3)) & (sh(r, 3) < 60) & (c > s200); xm = r > 50
    else:
        sig = (r > 70) & (r > sh(r)) & (sh(r) > sh(r, 2)) & (sh(r, 2) > sh(r, 3)) & (sh(r, 3) > 40) & (c < s200); xm = r < 50
    return dict(sig=sig, xmask=xm, hold=20)


@reg("D18", "IBS < 0.2 (internal bar strength)", "loomiai IBS study", "https://www.loomiai.io/learn/ibs-internal-bar-strength-strategy/",
     "1d", "BUY when (close - low)/(high - low) < 0.2; exit when close > previous high or IBS > 0.8. SELL mirror.")
def d18(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    ibs = (c - l) / np.where(h > l, h - l, np.nan)
    if s > 0:
        return dict(sig=ibs < 0.2, xmask=(c > I.shift(h)) | (ibs > 0.8), hold=20)
    return dict(sig=ibs > 0.8, xmask=(c < I.shift(l)) | (ibs < 0.2), hold=20)


@reg("D19", "Double 7s", "Connors & Alvarez (Short Term Trading Strategies That Work)", "https://www.quantifiedstrategies.com/double-7s-strategy/",
     "1d", "BUY when close is the lowest of 7 days and close > SMA200; exit when close is the highest of 7 days. SELL mirror.")
def d19(d, s, x):
    c = d.close.to_numpy(); s200 = I.sma(c, 200); lo, hi = I.roll_min(c, 7), I.roll_max(c, 7)
    return dict(sig=((c <= lo) & (c > s200)) if s > 0 else ((c >= hi) & (c < s200)), xmask=(c >= hi) if s > 0 else (c <= lo), hold=20)


# ───────────────────────────── INTRADAY ─────────────────────────────

def _orb_levels(d, start, end):
    """per-day opening range from bars with start <= HH:MM < end; arrays aligned to bars (NaN before the range is complete)."""
    t = tod(d); inr = (t >= start) & (t < end)
    g = pd.DataFrame(dict(day=d.day, h=np.where(inr, d.high, np.nan), l=np.where(inr, d.low, np.nan),
                          v=np.where(inr, d.volume, np.nan), n=inr.astype(int)))
    agg = g.groupby("day").agg(h=("h", "max"), l=("l", "min"), v=("v", "mean"), n=("n", "sum"))
    H = d.day.map(agg.h).to_numpy(); L = d.day.map(agg.l).to_numpy(); V = d.day.map(agg.v).to_numpy(); N = d.day.map(agg.n).to_numpy()
    after = t >= end
    return np.where(after, H, np.nan), np.where(after, L, np.nan), V, N


def _first_per_day(sig, d):
    s = pd.Series(sig.astype(bool)); first = s & (s.groupby(d.day.to_numpy()).cumsum() == 1)
    return first.to_numpy()


def _prev_daily(d, x, col="close"):
    """yesterday's daily value aligned to intraday bars."""
    dd = x["daily"].set_index("day")[col]
    return d.day.map(dd.shift(1)).to_numpy()


@reg("I01", "Easy Trendline breakout (86% claim)", "Steinwealth/EasyTrendline", "https://github.com/Steinwealth/EasyTrendline", "30m",
     "Trendlines from swing pivots (lookback 6, ATR slope). BUY stop order 0.1 x daily ATR(5) above the falling trendline when price "
     "breaks it, if EMA50 > EMA200 and SMA14(RSI14) > 48. Stop 1.5 x daily ATR; breakeven +0.3 ATR after +0.7 ATR; 2 x ATR trailing "
     "stop; RSI < 40 and close < EMA20 for 3 bars (after +0.5 ATR) exits; close below the rising trendline (after +0.8 ATR) exits. "
     "SELL mirror (source disabled shorts).", note="Positions may be held overnight (as source).")
def i01(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close")); n = len(c); L = 6
    a = I.atr(h, l, c, L) / L
    ph = np.full(n, np.nan); pl = np.full(n, np.nan)
    hh = pd.Series(h).rolling(2 * L + 1, center=True).max().to_numpy(); ll = pd.Series(l).rolling(2 * L + 1, center=True).min().to_numpy()
    for i in range(2 * L, n):
        j = i - L                                   # pivot at j confirmed at i
        if h[j] == hh[j]:
            ph[i] = h[j]
        if l[j] == ll[j]:
            pl[i] = l[j]
    upper = np.zeros(n); lower = np.zeros(n); sph = 0.0; spl = 0.0; upos = np.zeros(n); dnos = np.zeros(n)
    for i in range(n):
        if not np.isnan(ph[i]):
            sph = a[i]
        if not np.isnan(pl[i]):
            spl = a[i]
        upper[i] = ph[i] if not np.isnan(ph[i]) else (upper[i - 1] - sph if i else 0)
        lower[i] = pl[i] if not np.isnan(pl[i]) else (lower[i - 1] + spl if i else 0)
        upos[i] = 0 if not np.isnan(ph[i]) else (1 if c[i] > upper[i] - sph * L else (upos[i - 1] if i else 0))
        dnos[i] = 0 if not np.isnan(pl[i]) else (1 if c[i] < lower[i] + spl * L else (dnos[i - 1] if i else 0))
    upl = upper - np.r_[0, np.diff(upper)] * 0  # placeholder (kept explicit below)
    # live lines as in Pine: upper - slope_ph*length ; recompute slopes per bar
    sph_a = np.zeros(n); spl_a = np.zeros(n); cur1 = cur2 = 0.0
    for i in range(n):
        if not np.isnan(ph[i]):
            cur1 = a[i]
        if not np.isnan(pl[i]):
            cur2 = a[i]
        sph_a[i] = cur1; spl_a[i] = cur2
    upL = upper - sph_a * L; loL = lower + spl_a * L
    e50, e200, e20 = I.ema(c, 50), I.ema(c, 200), I.ema(c, 20); r = I.rsi(c, 14); rs = I.sma(r, 14)
    daily = x["daily"]; dh, dl, dc = daily.high.to_numpy(), daily.low.to_numpy(), daily.close.to_numpy()
    atrD = pd.Series(I.atr(dh, dl, dc, 5), index=daily.day).shift(1)
    aD = d.day.map(atrD).to_numpy()
    if s > 0:
        sig = (upos > I.shift(upos)) & (e50 > e200) & (rs > 48) & (aD > 0); epx = upL + 0.1 * aD
    else:
        sig = (dnos > I.shift(dnos)) & (e50 < e200) & (rs < 47) & (aD > 0); epx = loL - 0.1 * aD
    return dict(sig=sig, etype=1, epx_full=epx, custom="easytrend", aD=aD, rsi=r, e20=e20, upL=upL, loL=loL)


def _sigma_first_hour(d, start, end):
    t = tod(d); inr = (t >= start) & (t < end)
    lr = np.log(d.close).diff().to_numpy(copy=True); lr[first_bar_of_day(d)] = np.nan
    g = pd.DataFrame(dict(day=d.day, r2=np.where(inr, lr ** 2, np.nan), px=np.where(inr, d.close, np.nan)))
    agg = g.groupby("day").agg(r2=("r2", "sum"), px=("px", "mean"))
    sig_px = agg.px * (np.exp(np.sqrt(agg.r2)) - 1)
    rel = sig_px / agg.px
    hi = rel > rel.shift(1).expanding(20).median()            # upper half of the PRIOR sample (no look-ahead)
    return d.day.map(sig_px).to_numpy(), d.day.map(hi).fillna(False).to_numpy().astype(bool)


@reg("I02", "Opening-range (first hour) breakout, high-volatility days", "LinusWeigand/ttf-natural-gas-intraday-breakout-strategy",
     "https://github.com/LinusWeigand/ttf-natural-gas-intraday-breakout-strategy", "5m",
     "Range = first trading hour. Only days whose first-hour volatility (sigma) is above the median of earlier days. BUY on the first "
     "close above the range high (SELL: below the low), at the next bar's open. Stop 1.25 sigma; exit if price re-enters the range by "
     "0.1 sigma within 30 minutes; otherwise hold to the session end. No target.")
def i02(d, s, x):
    st, en = ("09:00", "10:00") if x["market"] == "MCX" else ("09:15", "10:15")
    H, L, _, _ = _orb_levels(d, st, en); sg, hi = _sigma_first_hour(d, st, en)
    c = d.close.to_numpy(); pc = I.shift(c)
    cross = ((c > H) & (pc <= H)) if s > 0 else ((c < L) & (pc >= L))
    sig = _first_per_day(cross & hi, d)
    # structure failure: within 30 min of entry, close back inside the range by 0.1 sigma
    fail = (c < H - 0.1 * sg) if s > 0 else (c > L + 0.1 * sg)
    return dict(sig=sig, stop_d=1.25 * sg, xmask=fail, xwindow=6)


def _dst(day):
    """US daylight time (2nd Sun Mar - 1st Sun Nov)."""
    y = day.year
    m = pd.Timestamp(y, 3, 8); st = m + pd.Timedelta(days=(6 - m.weekday()) % 7)
    nv = pd.Timestamp(y, 11, 1); en = nv + pd.Timedelta(days=(6 - nv.weekday()) % 7)
    return st <= day < en


@reg("I03", "US-open 30-min range breakout 1:2.5 (MCX-Terminal)", "Kartik-061/MCX-Terminal", "https://github.com/Kartik-061/MCX-Terminal",
     "5m", "MCX: range = first 30 min after the NYMEX open (18:00-18:30 IST summer / 19:00-19:30 winter). Only BUY if yesterday's close "
     "> daily EMA20 (SELL if below). Stop-entry at range high + buffer (crude 0.30%, gas 0.15%, others 0.20%) until 19:45 / 20:45. "
     "Stop = min(range width, 0.6% of price; gas 0.8%); target 2.5 x stop; exit 23:15 / 23:35. NSE adaptation: range 09:15-09:45, "
     "entries to 11:00, buffer 0.10%, exit 15:15.")
def i03(d, s, x):
    t = tod(d); n = len(d); sym = x["sym"]
    dd = x["daily"]; trend = pd.Series(dd.close.to_numpy() > I.ema(dd.close.to_numpy(), 20), index=dd.day).shift(1)
    tr_ = d.day.map(trend).to_numpy()
    if x["market"] == "MCX":
        days = pd.Series(d.day.unique()); summer = {dy: _dst(dy) for dy in days}
        sm = d.day.map(summer).to_numpy().astype(bool)
        rs = np.where(sm, "18:00", "19:00"); re_ = np.where(sm, "18:30", "19:30"); cut = np.where(sm, "19:45", "20:45"); ex = np.where(sm, "23:15", "23:35")
        buf = {"CRUDEOIL": 0.003, "NATURALGAS": 0.0015}.get(sym, 0.002); mx = 0.008 if sym == "NATURALGAS" else 0.006
    else:
        rs = np.full(n, "09:15"); re_ = np.full(n, "09:45"); cut = np.full(n, "11:00"); ex = np.full(n, "15:15"); buf = 0.001; mx = 0.006
    inr = (t >= rs) & (t < re_)
    g = pd.DataFrame(dict(day=d.day, h=np.where(inr, d.high, np.nan), l=np.where(inr, d.low, np.nan)))
    agg = g.groupby("day").agg(h=("h", "max"), l=("l", "min"))
    H = d.day.map(agg.h).to_numpy(); L = d.day.map(agg.l).to_numpy(); W = H - L
    win = (t >= re_) & (t < cut)
    ok = win & (W > 0) & ((tr_ == True) if s > 0 else (tr_ == False))
    trig = H * (1 + buf) if s > 0 else L * (1 - buf)
    hit = (d.high.to_numpy() >= trig) if s > 0 else (d.low.to_numpy() <= trig)
    ent_bar = _first_per_day(ok & hit, d)
    # signal = previous bar (so the runner's ent = sig+1 lands on the triggering bar), stop order at trig on that bar
    sig = np.r_[ent_bar[1:], False]
    D_ = np.minimum(W, trig * mx)
    exitm = t >= ex
    return dict(sig=sig, etype=1, epx_full=np.r_[trig[1:], np.nan], stop_d_full=np.r_[D_[1:], np.nan],
                tgt_d_full=np.r_[2.5 * D_[1:], np.nan], xmask=exitm)


@reg("I04", "ORB-15 (15-min range, volume, 2R, breakeven)", "vishalagar/india-trading-bot", "https://github.com/vishalagar/india-trading-bot",
     "5m", "Opening range = first 3 five-minute candles. Range must be 0.15%-0.60% of yesterday's close. BUY when a candle closes above "
     "the range high with volume >= 1.5 x the range's average volume (SELL: below the low). Stop = other side of the range; target = "
     "entry + 2 x range; stop to breakeven at +1 x range; no entries after 13:00 (MCX 12:45); exit 15:12 (MCX 23:15).",
     note="Volume filter skipped where the data has no volume (SENSEX spot).")
def i04(d, s, x):
    mk = x["market"]; t = tod(d)
    st, en, cut, ex = ("09:00", "09:15", "12:45", "23:15") if mk == "MCX" else ("09:15", "09:30", "13:00", "15:12")
    H, L, V, N = _orb_levels(d, st, en)
    pc = _prev_daily(d, x); W = H - L; wr = W / pc
    c = d.close.to_numpy(); v = d.volume.to_numpy(float)
    volok = (v >= 1.5 * V) | ~(V > 0)
    base = (N >= 3) & (wr >= 0.0015) & (wr <= 0.006) & (t < cut) & volok
    br = (c > H) if s > 0 else (c < L)
    sig = _first_per_day(base & br, d)
    stop_px = L if s > 0 else H
    return dict(sig=sig, stop_px=stop_px, tgt_d=2 * W, be_trig=W, be_lock=0.0, xmask=t >= ex)


@reg("I05", "Range Filter flip ('Agent Indicator', crude 5m)", "engineerput9/trading-strategies", "https://github.com/engineerput9/trading-strategies",
     "5m", "Range Filter (period 100, multiplier 3) on 5m closes; first flip of the day: BUY on an up-flip, SELL on a down-flip. Stop = "
     "10-bar swing low/high, at least 1 x ATR14 away; target 1.5 x risk; exit at session end.",
     note="Baseline 'Agent Indicator' rules; the repo's later dynamic stop/RVOL layer (tuned Jun-2025..Oct-2026) not included.")
def i05(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close"))
    f = I.range_filter_flips(c); a = I.atr(h, l, c)
    sig = _first_per_day(f == s, d)
    if s > 0:
        sw = I.shift(I.roll_min(l, 10)); dist = np.maximum(c - sw, a)
    else:
        sw = I.shift(I.roll_max(h, 10)); dist = np.maximum(sw - c, a)
    return dict(sig=sig, stop_d=dist, tgt_d=1.5 * dist)


def _zscore_day(d, win=12):
    c = d.close; g = c.groupby(d.day.to_numpy())
    anchor = g.expanding().mean().reset_index(level=0, drop=True).sort_index().to_numpy()
    dev = c.to_numpy() - anchor
    sd = pd.Series(dev).groupby(d.day.to_numpy()).transform(lambda q: q.rolling(win, min_periods=win).std()).to_numpy()
    return dev / np.where(sd == 0, np.nan, sd)


@reg("I06", "Intraday z-score momentum (Bank Nifty v8)", "AdityaMedidala/bank-nifty", "https://github.com/AdityaMedidala/bank-nifty", "5m",
     "z = (close - running session mean) / SD of that deviation over 12 bars. BUY when z >= 2.5 and close > EMA200 (5m) between 09:30 and "
     "14:30 (MCX 09:15-21:00); exit when z falls to 0 (or <= -6); session end. SELL mirror.")
def i06(d, s, x):
    z = _zscore_day(d); c = d.close.to_numpy(); e = I.ema(c, 200); t = tod(d)
    win = ((t >= "09:30") & (t <= "14:30")) if x["market"] == "NSE" else ((t >= "09:15") & (t <= "21:00"))
    sig = win & (((z >= 2.5) & (c > e)) if s > 0 else ((z <= -2.5) & (c < e)))
    return dict(sig=sig, xmask=(z <= 0) if s > 0 else (z >= 0))


@reg("I07", "Intraday z-score mean reversion (Bank Nifty v7)", "AdityaMedidala/bank-nifty", "https://github.com/AdityaMedidala/bank-nifty", "5m",
     "Same z-score; the source's earlier fade version: BUY when z <= -2.5 (stretched below the session mean), SELL when z >= +2.5; exit "
     "when z returns to 0; session end. Source reported Sharpe -4 for this version.")
def i07(d, s, x):
    z = _zscore_day(d); t = tod(d)
    win = ((t >= "09:30") & (t <= "14:30")) if x["market"] == "NSE" else ((t >= "09:15") & (t <= "21:00"))
    sig = win & ((z <= -2.5) if s > 0 else (z >= 2.5))
    return dict(sig=sig, xmask=(z >= 0) if s > 0 else (z <= 0))


def _swings(h, l, conf=2):
    n = len(h); sh = np.zeros(n, bool); sl = np.zeros(n, bool)
    for j in range(conf, n - conf):
        sh[j] = all(h[j] >= h[j - k] for k in range(1, conf + 1)) and all(h[j] >= h[j + k] for k in range(1, conf + 1))
        sl[j] = all(l[j] <= l[j - k] for k in range(1, conf + 1)) and all(l[j] <= l[j + k] for k in range(1, conf + 1))
    return sh, sl


@reg("I08", "CISD + HTF bias + liquidity target (SMC / ICT)", "TanvirCCC/algo-trading", "https://github.com/TanvirCCC/algo-trading", "5m",
     "Daily bias: bullish when the last 10 days had more upside than downside structure breaks and price is in the lower half "
     "(discount) of the 20-day range (bearish mirror). 5m CISD: higher swing low and a close above the latest swing high (bearish "
     "mirror). Stop beyond the CISD candle +0.1 ATR; target = nearest of previous-day high/low or session high/low that is >= 2R away; "
     "skip if none. Session end exit.",
     note="Core CISD + bias + target only; the source's IFVG/BKR confluence scoring, Asia purge and ML filter not replicated.")
def i08(d, s, x):
    h, l, c, o = (d[k].to_numpy() for k in ("high", "low", "close", "open")); n = len(c); a = I.atr(h, l, c)
    sh, sl = _swings(h, l, 2)
    dd = x["daily"]; dh, dl, dc = dd.high.to_numpy(), dd.low.to_numpy(), dd.close.to_numpy()
    bb = (dc > I.shift(I.roll_max(dh, 5))).astype(float); bs = (dc < I.shift(I.roll_min(dl, 5))).astype(float)
    nb = pd.Series(bb).rolling(10).sum().to_numpy(); ns = pd.Series(bs).rolling(10).sum().to_numpy()
    eq = (I.roll_max(dh, 20) + I.roll_min(dl, 20)) / 2
    bias = np.where((nb > ns) & (dc < eq), 1, np.where((ns > nb) & (dc > eq), -1, 0))
    B = d.day.map(pd.Series(bias, index=dd.day).shift(1)).to_numpy()
    pdh = d.day.map(dd.set_index("day").high.shift(1)).to_numpy(); pdl = d.day.map(dd.set_index("day").low.shift(1)).to_numpy()
    sess_hi = d.high.groupby(d.day.to_numpy()).cummax().to_numpy(); sess_lo = d.low.groupby(d.day.to_numpy()).cummin().to_numpy()
    sig = np.zeros(n, bool); stop = np.full(n, np.nan); tgt = np.full(n, np.nan)
    shi = np.flatnonzero(sh); sli = np.flatnonzero(sl)
    t = tod(d); start = "09:15" if x["market"] == "MCX" else "09:30"
    for i in range(45, n - 1):
        if B[i] != s or t[i] < start:
            continue
        hs = shi[(shi >= i - 40) & (shi <= i - 3)]; ls = sli[(sli >= i - 40) & (sli <= i - 3)]
        if s > 0:
            if len(ls) < 2 or len(hs) < 1 or not (l[ls[-1]] > l[ls[-2]]) or not (c[i] > h[hs[-1]] and c[i - 1] <= h[hs[-1]]):
                continue
            st = l[i] - 0.1 * a[i]; R = c[i] - st
            cands = [q for q in (pdh[i], sess_hi[i]) if q - c[i] >= 2 * R]
            if R > 0 and cands:
                sig[i] = True; stop[i] = st; tgt[i] = min(cands)
        else:
            if len(hs) < 2 or len(ls) < 1 or not (h[hs[-1]] < h[hs[-2]]) or not (c[i] < l[ls[-1]] and c[i - 1] >= l[ls[-1]]):
                continue
            st = h[i] + 0.1 * a[i]; R = st - c[i]
            cands = [q for q in (pdl[i], sess_lo[i]) if c[i] - q >= 2 * R]
            if R > 0 and cands:
                sig[i] = True; stop[i] = st; tgt[i] = max(cands)
    return dict(sig=sig, stop_px=stop, tgt_px=tgt)


@reg("I09", "Fair Value Gap retest + H1 EMA50/200 bias, 1.5R", "foeed/FvgGold-EA", "https://github.com/foeed/FvgGold-EA", "15m",
     "Bullish FVG on 15m: low of candle i > high of candle i-2 by >= 0.15 x ATR14, with the 1-hour EMA50 > EMA200. Buy limit at the gap "
     "top when price returns into the gap 2-20 bars later; stop = gap bottom - 0.1 ATR; target 1.5R; session end. SELL mirror.",
     note="Quality score, order-block confluence and London/NY killzones not replicated (Indian session used).")
def i09(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close")); n = len(c); a = I.atr(h, l, c)
    hr = x["h1"]; e50, e200 = I.ema(hr.close.to_numpy(), 50), I.ema(hr.close.to_numpy(), 200)
    bias = pd.Series(np.sign(e50 - e200), index=hr.time + pd.Timedelta(hours=1))         # known at the hour's close
    B = bias.reindex(d.time + pd.Timedelta(minutes=15), method="ffill").to_numpy()
    day = d.day.to_numpy()
    ent = []; epx = []; stp = []; sigi = []
    for i in range(2, n):
        if s > 0:
            top, bot = l[i], h[i - 2]
        else:
            top, bot = h[i], l[i - 2]
        gap = (top - bot) if s > 0 else (bot - top)
        if not (gap >= 0.15 * a[i]) or B[i] != s:
            continue
        for j in range(i + 2, min(n, i + 21)):
            if day[j] != day[i]:
                break
            if (s > 0 and l[j] <= top) or (s < 0 and h[j] >= top):
                sigi.append(j - 1); ent.append(j); epx.append(top)
                stp.append(bot - 0.1 * a[i] if s > 0 else bot + 0.1 * a[i]); break
    sig = np.zeros(n, bool); sig[sigi] = True
    E = np.full(n, np.nan); S = np.full(n, np.nan); E[sigi] = epx; S[sigi] = stp
    R = np.abs(E - S)
    return dict(sig=sig, etype=2, epx_full=E, stop_px=S, tgt_px=E + s * 1.5 * R)


@reg("I10", "Intraday trend algo (HTF EMA + Supertrend + Donchian + ADX)", "anirudhatalmale6-alt/nifty-banknifty-intraday-trend-algo",
     "https://github.com/anirudhatalmale6-alt/nifty-banknifty-intraday-trend-algo", "15m",
     "15m bars. BUY when on 1-hour bars EMA20 > EMA50 and EMA50 rising (3 bars), Supertrend(10, 2.5) is up, close > highest high of "
     "the previous 20 bars, ADX14 >= 20, ATR/price >= 0.05%. Entries 09:30-14:45 (MCX 09:15-22:45). Stop 1.5 ATR; breakeven at +1 ATR; "
     "exit on Supertrend flip or EMA9 < EMA21; square-off 15:15 (MCX 23:15). SELL mirror.")
def i10(d, s, x):
    h, l, c = (d[k].to_numpy() for k in ("high", "low", "close")); a = I.atr(h, l, c); t = tod(d)
    hr = x["h1"]; hc = hr.close.to_numpy(); f20, s50 = I.ema(hc, 20), I.ema(hc, 50)
    up = (f20 > s50) & (s50 > I.shift(s50, 3)); dn = (f20 < s50) & (s50 < I.shift(s50, 3))
    U = pd.Series(up, index=hr.time + pd.Timedelta(hours=1)).reindex(d.time + pd.Timedelta(minutes=15), method="ffill").to_numpy()
    Dn = pd.Series(dn, index=hr.time + pd.Timedelta(hours=1)).reindex(d.time + pd.Timedelta(minutes=15), method="ffill").to_numpy()
    sd_, _ = I.supertrend(h, l, c, 10, 2.5); ax = I.adx(h, l, c); e9, e21 = I.ema(c, 9), I.ema(c, 21)
    mk = x["market"]; win = ((t >= "09:30") & (t <= "14:45")) if mk == "NSE" else ((t >= "09:15") & (t <= "22:45"))
    ex = "15:15" if mk == "NSE" else "23:15"
    if s > 0:
        sig = win & (U == True) & (sd_ > 0) & (c > I.shift(I.roll_max(h, 20))) & (ax >= 20) & (a / c >= 0.0005)
        xm = (sd_ < 0) | (e9 < e21) | (t >= ex)
    else:
        sig = win & (Dn == True) & (sd_ < 0) & (c < I.shift(I.roll_min(l, 20))) & (ax >= 20) & (a / c >= 0.0005)
        xm = (sd_ > 0) | (e9 > e21) | (t >= ex)
    return dict(sig=sig, stop_d=1.5 * a, be_trig=a, be_lock=0.0, xmask=xm)
