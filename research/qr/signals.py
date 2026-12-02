"""Signal library: ~70 families with parameter grids, BUY and SELL masks per bar (signal at the bar's close, entry next open).
Every input is causal (bar <= i); daily / weekly / OI values are the PREVIOUS completed session's.
Not testable with our data (reported, not faked): gold vs USD, gold vs bond yields, MCX vs international prices (no
USD / yield / COMEX series); EIA crude inventory is tested only as a time proxy (Wednesday 10:30 New York candle, DST-aware)."""
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from research.qr import data as D
from research.qr import ind as I

IST = ZoneInfo("Asia/Kolkata")
INTRA = {"3m", "5m", "10m", "15m", "30m", "1hI"}
MINS = {"3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1hI": 60, "1h": 60, "2h": 120, "4h": 240, "1d": 1440}


def _local_open(days, tz, hh, mm):
    """IST timestamp of a local market open (DST-aware) for each day."""
    z = ZoneInfo(tz); out = []
    for d in days:
        t = pd.Timestamp(year=d.year, month=d.month, day=d.day, hour=hh, minute=mm, tz=z).tz_convert(IST).tz_localize(None)
        out.append(t)
    return pd.Series(out, index=days)


_DAILY = {}


def daily_close(sym):
    if sym not in _DAILY:
        f = D.series(sym, "1d")
        _DAILY[sym] = f.set_index("day").close
    return _DAILY[sym]


def context(sym, tf):
    src = "1h" if tf == "1hI" else tf
    f = D.series(sym, src).copy()
    o, h, l, c, v = (f[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    f["atr"] = I.atr(h, l, c, 14)
    for n in (5, 9, 13, 20, 21, 34, 50, 100, 200):
        f[f"e{n}"] = I.ema(c, n)
    f["rsi"] = I.rsi(c, 14)
    f["adx"], f["pdi"], f["mdi"] = I.adx(h, l, c, 14)
    f["volx"] = v / np.where(I.shift(I.sma(v, 20)) > 0, I.shift(I.sma(v, 20)), np.nan)
    # daily context (previous completed session)
    dd = D.series(sym, "1d").set_index("day")
    dh, dl, dc, do_ = dd.high, dd.low, dd.close, dd.open
    datr = pd.Series(I.atr(dh.to_numpy(), dl.to_numpy(), dc.to_numpy(), 14), index=dd.index)
    e20, e50 = pd.Series(I.ema(dc.to_numpy(), 20), index=dd.index), pd.Series(I.ema(dc.to_numpy(), 50), index=dd.index)
    dtr = pd.Series(np.where((e20 > e50) & (dc > e50), 1, np.where((e20 < e50) & (dc < e50), -1, 0)), index=dd.index)
    prev = pd.DataFrame({"pdh": dh, "pdl": dl, "pdc": dc, "pdo": do_, "datr": datr, "dtr": dtr}).shift(1)
    wk = dd.index.to_period("W")
    wh, wl = dh.groupby(wk).max(), dl.groupby(wk).min()
    prev["pwh"] = pd.Series(wk, index=dd.index).map(wh.shift(1)).values
    prev["pwl"] = pd.Series(wk, index=dd.index).map(wl.shift(1)).values
    if tf == "1d":
        for k_ in prev.columns:
            f[k_] = f["day"].map(prev[k_]).to_numpy()
    else:
        f = f.join(prev, on="day")
    # OI label of the previous session (bhavcopy, total OI); forward days after the bhav data -> unknown
    try:
        ol = pd.read_parquet(f"/home/claude/rd/oilab_{sym}.parquet"); ol["day"] = pd.to_datetime(ol["next"]).dt.normalize()
        ol = ol.drop_duplicates("day").set_index("day")
        f["oilab"] = f["day"].map(ol.lab).to_numpy(); f["doi"] = f["day"].map(ol.doi).to_numpy(float)
    except Exception:
        f["oilab"] = None; f["doi"] = np.nan
    # session
    f["first"] = f["day"] != f["day"].shift()
    f["k"] = f.groupby("day").cumcount()
    f["dopen"] = f.groupby("day")["open"].transform("first")
    tp = (h + l + c) / 3; vv = np.where(v > 0, v, 1.0)
    g = f["day"]
    cpv = pd.Series(tp * vv).groupby(g.values).cumsum().to_numpy(); cv = pd.Series(vv).groupby(g.values).cumsum().to_numpy()
    f["vwap"] = cpv / cv
    var = pd.Series(vv * (tp - f["vwap"].to_numpy()) ** 2).groupby(g.values).cumsum().to_numpy() / cv
    f["vsd"] = np.sqrt(var)
    f["gap"] = (f["dopen"] - f["pdc"]) / f["datr"]
    f["tmin"] = f["time"].dt.hour * 60 + f["time"].dt.minute
    f["dow"] = f["time"].dt.dayofweek
    days = pd.DatetimeIndex(sorted(f["day"].unique()))
    f["us_open"] = f["day"].map(_local_open(days, "America/New_York", 9, 30)).to_numpy()
    f["ldn_open"] = f["day"].map(_local_open(days, "Europe/London", 8, 0)).to_numpy()
    f["eia"] = f["day"].map(_local_open(days, "America/New_York", 10, 30)).to_numpy()
    f["tf"] = tf
    return f.reset_index(drop=True)


def _orb_levels(f, minutes):
    """opening range of the first `minutes` of each session (complete only after that time)."""
    t0 = f.groupby("day")["time"].transform("first")
    inside = f["time"] < t0 + pd.Timedelta(minutes=minutes)
    hh = f["high"].where(inside).groupby(f["day"]).transform("max"); ll = f["low"].where(inside).groupby(f["day"]).transform("min")
    done = f["time"] >= t0 + pd.Timedelta(minutes=minutes)
    return hh.where(done).to_numpy(), ll.where(done).to_numpy()


def _window_range(f, start_col, minutes):
    """high / low of the bars in [start, start+minutes) of the day, available after the window."""
    st = pd.to_datetime(f[start_col])
    inside = (f["time"] >= st) & (f["time"] < st + pd.Timedelta(minutes=minutes))
    hh = f["high"].where(inside).groupby(f["day"]).transform("max"); ll = f["low"].where(inside).groupby(f["day"]).transform("min")
    done = f["time"] >= st + pd.Timedelta(minutes=minutes)
    return hh.where(done).to_numpy(), ll.where(done).to_numpy()


def _first_each_day(mask, day):
    m = pd.Series(mask).fillna(False).astype(bool)
    return (m & (m.groupby(pd.Series(day).values).cumsum() == 1)).to_numpy()


def build(f, sym):
    """-> list of (name, family, group, buy_mask, sell_mask)."""
    tf = f["tf"].iat[0]; intra = tf in INTRA; mins = MINS[tf]
    o, h, l, c, v = (f[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    a = f["atr"].to_numpy(); day = f["day"].to_numpy()
    rng = h - l; body = np.abs(c - o); pos = (c - l) / np.where(rng > 0, rng, np.nan)
    out = []

    def add(name, fam, grp, b, s):
        out.append((name, fam, grp, np.nan_to_num(np.asarray(b, float)).astype(bool), np.nan_to_num(np.asarray(s, float)).astype(bool)))
    # ---------------- A. trend following
    for x, y in ((5, 13), (9, 21), (20, 50), (50, 200)):
        ex, ey = f[f"e{x}"].to_numpy(), f[f"e{y}"].to_numpy()
        add(f"EMAX_{x}_{y}", "EMA crossover", "trend", I.xup(ex, ey), I.xup(ey, ex))
    for n in (9, 13, 20, 50):
        en = f[f"e{n}"].to_numpy(); et = f["e200" if n == 50 else "e50"].to_numpy()
        add(f"EMAPB_{n}", "EMA pullback", "trend", (en > et) & (l <= en) & (c > en) & (c > o), (en < et) & (h >= en) & (c < en) & (c < o))
    for n in (7, 10, 14):
        for m in (1.5, 2.0, 3.0, 4.0):
            st = I.supertrend(h, l, c, n, m); sp = I.shift(st)
            add(f"ST_{n}_{m:g}", "Supertrend", "trend", (st > 0) & (sp < 0), (st < 0) & (sp > 0))
    adx_, pdi, mdi = f["adx"].to_numpy(), f["pdi"].to_numpy(), f["mdi"].to_numpy()
    ph, pl = I.shift(h), I.shift(l)
    for t in (20, 25, 30, 35):
        add(f"ADXC_{t}", "ADX continuation", "trend", (adx_ >= t) & (pdi > mdi) & (c > ph) & ~(I.shift(c) > I.shift(ph)),
            (adx_ >= t) & (mdi > pdi) & (c < pl) & ~(I.shift(c) < I.shift(pl)))
    for (fa, sl_, g_) in ((12, 26, 9), (5, 35, 5)):
        m_, sg, hi_ = I.macd(c, fa, sl_, g_)
        add(f"MACDX_{fa}_{sl_}", "MACD crossover", "trend", I.xup(m_, sg), I.xup(sg, m_))
    m_, sg, hist = I.macd(c)
    for k in (2, 3, 4, 5):
        dn = pd.Series(np.diff(hist, prepend=hist[0]) < 0).rolling(k).sum().shift(1).to_numpy() == k
        up = pd.Series(np.diff(hist, prepend=hist[0]) > 0).rolling(k).sum().shift(1).to_numpy() == k
        add(f"MACDH_{k}", "MACD histogram", "trend", dn & (hist > I.shift(hist)) & (hist < 0), up & (hist < I.shift(hist)) & (hist > 0))
    tk = (I.roll_max(h, 9) + I.roll_min(l, 9)) / 2; kj = (I.roll_max(h, 26) + I.roll_min(l, 26)) / 2
    sa = I.shift((tk + kj) / 2, 26); sb = I.shift((I.roll_max(h, 52) + I.roll_min(l, 52)) / 2, 26)
    top, bot = np.fmax(sa, sb), np.fmin(sa, sb)
    add("ICHI", "Ichimoku", "trend", I.xup(c, top) & (tk > kj), I.xup(-c, -bot) & (tk < kj))
    ho, hc = I.heikin(o, h, l, c)
    hb = hc > ho
    for k in (2, 3, 4, 5):
        rb = pd.Series(hb).rolling(k).sum().to_numpy() == k; rs = pd.Series(~hb).rolling(k).sum().to_numpy() == k
        add(f"HA_{k}", "Heikin Ashi", "trend", rb & I.shift(~hb, k).astype(bool), rs & I.shift(hb, k).astype(bool))
    for N in (10, 20, 30, 55):
        hh, ll = I.shift(I.roll_max(h, N)), I.shift(I.roll_min(l, N))
        add(f"DON_{N}", "Donchian", "trend", (c > hh) & ~(I.shift(c) > I.shift(hh)), (c < ll) & ~(I.shift(c) < I.shift(ll)))
    # multi-timeframe alignment: this tf EMA20/50 + 'higher' trend (span x4) + daily trend all agree – first bar of agreement
    e20, e50 = f["e20"].to_numpy(), f["e50"].to_numpy()
    hi20, hi50 = I.ema(c, 80), I.ema(c, 200); dtr = f["dtr"].to_numpy()
    al_b = (e20 > e50) & (hi20 > hi50) & (dtr == 1); al_s = (e20 < e50) & (hi20 < hi50) & (dtr == -1)
    add("MTF", "Multi-timeframe alignment", "trend", al_b & ~I.shift(al_b).astype(bool), al_s & ~I.shift(al_s).astype(bool))
    # ---------------- B. reversal
    for n in (5, 7, 9, 14, 21):
        r = I.rsi(c, n)
        for lo, hi in ((20, 80), (25, 75), (30, 70), (35, 65), (40, 60)):
            add(f"RSI_{n}_{lo}", "RSI reversal", "reversal", I.xup(r, lo), I.xup(-r, -hi))
    piv = I.pivots(h, l, 3)
    sh1, sh1i, sh2, sh2i, sl1, sl1i, sl2, sl2i = piv
    r14 = f["rsi"].to_numpy()
    s1i, s2i = sl1i.astype(int), sl2i.astype(int); h1i, h2i = sh1i.astype(int), sh2i.astype(int)
    def at(arr, idx):
        return np.where(idx >= 0, arr[np.clip(idx, 0, None)], np.nan)
    newL = sl1i != I.shift(sl1i); newH = sh1i != I.shift(sh1i)
    rl1, rl2, rh1, rh2 = at(r14, s1i), at(r14, s2i), at(r14, h1i), at(r14, h2i)
    add("RSIDIV_reg", "RSI divergence", "reversal", newL & (sl1 < sl2) & (rl1 > rl2) & (rl1 < 40), newH & (sh1 > sh2) & (rh1 < rh2) & (rh1 > 60))
    add("RSIDIV_hid", "RSI divergence", "reversal", newL & (sl1 > sl2) & (rl1 < rl2) & (e20 > e50), newH & (sh1 < sh2) & (rh1 > rh2) & (e20 < e50))
    ml1, ml2, mh1, mh2 = at(hist, s1i), at(hist, s2i), at(hist, h1i), at(hist, h2i)
    add("MACDDIV_reg", "MACD divergence", "reversal", newL & (sl1 < sl2) & (ml1 > ml2) & (ml1 < 0), newH & (sh1 > sh2) & (mh1 < mh2) & (mh1 > 0))
    add("MACDDIV_hid", "MACD divergence", "reversal", newL & (sl1 > sl2) & (ml1 < ml2) & (e20 > e50), newH & (sh1 < sh2) & (mh1 > mh2) & (e20 < e50))
    for k in (1.5, 2.0, 2.5, 3.0):
        mid, up_, dn_, _ = I.boll(c, 20, k)
        add(f"BB_{k:g}", "Bollinger reversal", "reversal", (I.shift(c) < I.shift(dn_)) & (c > dn_), (I.shift(c) > I.shift(up_)) & (c < up_))
    if intra:
        vw, vs = f["vwap"].to_numpy(), f["vsd"].to_numpy()
        for k in (1, 2, 3):
            lo_, hi_ = vw - k * vs, vw + k * vs
            add(f"VWAPMR_{k}", "VWAP mean reversion", "reversal", (I.shift(c) < I.shift(lo_)) & (c > lo_) & ~f["first"].to_numpy(),
                (I.shift(c) > I.shift(hi_)) & (c < hi_) & ~f["first"].to_numpy())
    sk, sd_ = I.stoch(h, l, c)
    for lo, hi in ((10, 90), (20, 80), (30, 70)):
        add(f"STO_{lo}", "Stochastic", "reversal", I.xup(sk, sd_) & (I.shift(sk) < lo), I.xup(sd_, sk) & (I.shift(sk) > hi))
    wr = I.willr(h, l, c)
    for lo, hi in ((-90, -10), (-80, -20)):
        add(f"WR_{-lo}", "Williams %R", "reversal", I.xup(wr, lo), I.xup(-wr, -hi))
    cc = I.cci(h, l, c)
    for t in (100, 150, 200):
        add(f"CCI_{t}", "CCI", "reversal", I.xup(cc, -t), I.xup(-cc, -t))
    pmid, prng, pa = I.shift((h + l) / 2), I.shift(rng), I.shift(a)
    for k in (1.5, 2.0, 2.5, 3.0):
        bigdn = (prng >= k * pa) & (I.shift(c) < I.shift(o)); bigup = (prng >= k * pa) & (I.shift(c) > I.shift(o))
        add(f"ATREX_{k:g}", "ATR exhaustion", "reversal", bigdn & (c > pmid), bigup & (c < pmid))
    volx = f["volx"].to_numpy()
    for k in (1.5, 2.0, 3.0, 4.0):
        add(f"VCLX_{k:g}", "Volume climax", "reversal", (volx >= k) & (c < e20) & (pos >= 0.6), (volx >= k) & (c > e20) & (pos <= 0.4))
    # ---------------- C. breakout
    if intra:
        for m in (5, 15, 30, 45, 60):
            if m < mins or m % mins:
                continue
            oh, olw = _orb_levels(f, m)
            add(f"ORB_{m}", "Opening range breakout", "breakout",
                _first_each_day((c > oh) & (f["tmin"].to_numpy() <= 20 * 60), day), _first_each_day((c < olw) & (f["tmin"].to_numpy() <= 20 * 60), day))
    pdh, pdl = f["pdh"].to_numpy(), f["pdl"].to_numpy()
    bpdh = (c > pdh) & ~(I.shift(c) > I.shift(pdh)); bpdl = (c < pdl) & ~(I.shift(c) < I.shift(pdl))
    add("PDHL", "Previous-day high/low", "breakout", bpdh, bpdl)
    br_u = pd.Series(bpdh).rolling(12, min_periods=1).max().shift(1).fillna(0).to_numpy().astype(bool)
    br_d = pd.Series(bpdl).rolling(12, min_periods=1).max().shift(1).fillna(0).to_numpy().astype(bool)
    add("PDHL_retest", "Previous-day high/low", "breakout", br_u & (l <= pdh + 0.2 * a) & (c > pdh) & (c > o),
        br_d & (h >= pdl - 0.2 * a) & (c < pdl) & (c < o))
    pwh, pwl = f["pwh"].to_numpy(), f["pwl"].to_numpy()
    add("PWHL", "Previous-week high/low", "breakout", (c > pwh) & ~(I.shift(c) > I.shift(pwh)), (c < pwl) & ~(I.shift(c) < I.shift(pwl)))
    ins = (h <= ph) & (l >= pl)
    for k in (1, 2):
        cond = pd.Series(ins).rolling(k).sum().shift(1).to_numpy() == k
        mh, mlw = I.shift(h, k + 1), I.shift(l, k + 1)
        add(f"INSIDE_{k}", "Inside bar", "breakout", cond & (c > mh), cond & (c < mlw))
    for k in (4, 7):
        nr = rng <= I.roll_min(rng, k); nrp = I.shift(nr).astype(bool)
        add(f"NR{k}", "NR4/NR7", "breakout", nrp & (c > ph), nrp & (c < pl))
    mid, up_, dn_, sdv = I.boll(c, 20, 2.0)
    bw = (up_ - dn_) / mid
    for q in (10, 20):
        thr = pd.Series(bw).rolling(100, min_periods=50).quantile(q / 100).to_numpy()
        sq = pd.Series(bw <= thr).rolling(5).max().shift(1).fillna(0).to_numpy().astype(bool)
        add(f"BBSQ_{q}", "Bollinger squeeze", "breakout", sq & (c > up_), sq & (c < dn_))
    kc_u, kc_d = I.ema(c, 20) + 1.5 * a, I.ema(c, 20) - 1.5 * a
    on = (up_ < kc_u) & (dn_ > kc_d); rel = I.shift(on).astype(bool) & ~on
    add("TTM", "TTM squeeze", "breakout", rel & (c > mid), rel & (c < mid))
    if tf != "1d":
        P = (f["pdh"] + f["pdl"] + f["pdc"]).to_numpy() / 3; BC = (f["pdh"] + f["pdl"]).to_numpy() / 2; TC = 2 * P - BC
        top_, bot_ = np.fmax(TC, BC), np.fmin(TC, BC); w = (top_ - bot_) / P
        wq = pd.Series(w, index=f["day"]).groupby(level=0).first()
        narrow = f["day"].map(wq <= wq.rolling(60, min_periods=20).quantile(0.25).shift(1)).fillna(False).to_numpy().astype(bool)
        cb, cs = _first_each_day(c > top_, day), _first_each_day(c < bot_, day)
        add("CPR_any", "CPR breakout", "breakout", cb, cs)
        add("CPR_narrow", "CPR breakout", "breakout", cb & narrow, cs & narrow)
    for k in (1.5, 2.0, 3.0, 4.0):
        hh, ll = I.shift(I.roll_max(h, 10)), I.shift(I.roll_min(l, 10))
        add(f"VOLBO_{k:g}", "Volume breakout", "breakout", (volx >= k) & (c > hh), (volx >= k) & (c < ll))
    for N in (5, 10, 20, 30):
        hh, ll = I.shift(I.roll_max(h, N)), I.shift(I.roll_min(l, N))
        tight = (hh - ll) <= (1.0 + N / 10) * I.shift(a)
        add(f"CONS_{N}", "Consolidation breakout", "breakout", tight & (c > hh), tight & (c < ll))
    # ---------------- D. price action
    lw, uw = np.minimum(o, c) - l, h - np.maximum(o, c)
    lo20, hi20 = I.roll_min(l, 20), I.roll_max(h, 20)
    add("PIN", "Hammer / shooting star", "price action", (lw >= 2 * body) & (uw <= 0.3 * rng) & (l <= lo20 + 0.5 * a),
        (uw >= 2 * body) & (lw <= 0.3 * rng) & (h >= hi20 - 0.5 * a))
    po, pc = I.shift(o), I.shift(c)
    add("ENGULF", "Engulfing", "price action", (pc < po) & (c > o) & (o <= pc) & (c >= po), (pc > po) & (c < o) & (o >= pc) & (c <= po))
    o2, c2 = I.shift(o, 2), I.shift(c, 2); b2 = np.abs(c2 - o2); b1 = np.abs(pc - po)
    add("STAR", "Morning / evening star", "price action", (c2 < o2) & (b2 >= 0.6 * I.shift(a, 2)) & (b1 <= 0.35 * b2) & (c > o) & (c > (o2 + c2) / 2),
        (c2 > o2) & (b2 >= 0.6 * I.shift(a, 2)) & (b1 <= 0.35 * b2) & (c < o) & (c < (o2 + c2) / 2))
    tol = 0.5 * a
    # double bottom / top: last two swing lows equal, close above the high between them (neckline)
    nk_b = np.array([h[int(i2):int(i1) + 1].max() if (i1 > i2 >= 0) else np.nan for i1, i2 in zip(s1i, s2i)])
    nk_t = np.array([l[int(i2):int(i1) + 1].min() if (i1 > i2 >= 0) else np.nan for i1, i2 in zip(h1i, h2i)])
    db = (np.abs(sl1 - sl2) <= tol) & (c > nk_b) & ~(I.shift(c) > I.shift(nk_b))
    dt_ = (np.abs(sh1 - sh2) <= tol) & (c < nk_t) & ~(I.shift(c) < I.shift(nk_t))
    add("DOUBLE", "Double top / bottom", "price action", db, dt_)
    # triple: three equal pivots needs a third – approximate with the pivot before sl2 via rolling memory
    sl3 = pd.Series(np.where(newL, I.shift(sl2), np.nan)).ffill().to_numpy(); sh3 = pd.Series(np.where(newH, I.shift(sh2), np.nan)).ffill().to_numpy()
    add("TRIPLE", "Triple top / bottom", "price action", db & (np.abs(sl3 - sl1) <= tol), dt_ & (np.abs(sh3 - sh1) <= tol))
    # head & shoulders (inverse for BUY): middle pivot lowest by >= 0.5 ATR, shoulders within 1 ATR
    add("HS", "Head and shoulders", "price action", (sl2 < np.fmin(sl1, sl3) - 0.5 * a) & (np.abs(sl1 - sl3) <= a) & (c > nk_b) & ~(I.shift(c) > I.shift(nk_b)),
        (sh2 > np.fmax(sh1, sh3) + 0.5 * a) & (np.abs(sh1 - sh3) <= a) & (c < nk_t) & ~(I.shift(c) < I.shift(nk_t)))
    add("SWEEP", "Liquidity sweep", "price action", (l < sl1 - 0.1 * a) & (c > sl1), (h > sh1 + 0.1 * a) & (c < sh1))
    ll20, hh20 = I.shift(I.roll_min(l, 20)), I.shift(I.roll_max(h, 20))
    add("FALSEBO", "False breakout", "price action", (I.shift(c) < I.shift(ll20)) & (c > ll20), (I.shift(c) > I.shift(hh20)) & (c < hh20))
    bull_struct, bear_struct = (sl1 > sl2) & (sh1 > sh2), (sl1 < sl2) & (sh1 < sh2)
    add("BOS", "Break of structure", "price action", bull_struct & (c > sh1) & ~(I.shift(c) > I.shift(sh1)), bear_struct & (c < sl1) & ~(I.shift(c) < I.shift(sl1)))
    add("CHOCH", "Change of character", "price action", bear_struct & (c > sh1) & ~(I.shift(c) > I.shift(sh1)), bull_struct & (c < sl1) & ~(I.shift(c) < I.shift(sl1)))
    h3, l3 = I.shift(h, 2), I.shift(l, 2)
    fvg_b = pd.Series(np.where(l > h3, h3, np.nan)).ffill(limit=10).to_numpy(); fvg_s = pd.Series(np.where(h < l3, l3, np.nan)).ffill(limit=10).to_numpy()
    add("FVG", "Fair value gap", "price action", (l <= fvg_b) & (c > fvg_b) & (c > o) & ~(l > h3), (h >= fvg_s) & (c < fvg_s) & (c < o) & ~(h < l3))
    swing_up = (sh1i > sl1i) & ((sh1 - sl1) >= 3 * a); swing_dn = (sl1i > sh1i) & ((sh1 - sl1) >= 3 * a)
    for fr in (0.382, 0.5, 0.618, 0.786):
        lb = sh1 - fr * (sh1 - sl1); ls = sl1 + fr * (sh1 - sl1)
        add(f"FIB_{int(fr * 1000)}", "Fibonacci retracement", "price action", swing_up & (np.abs(l - lb) <= 0.25 * a) & (c > o) & (c > lb),
            swing_dn & (np.abs(h - ls) <= 0.25 * a) & (c < o) & (c < ls))
    # S/R rejection: level touched by >= 2 of the last 4 confirmed pivots (within 0.3 ATR)
    def touches(lv, s_a, s_b, s_c):
        return ((np.abs(s_a - lv) <= 0.3 * a).astype(int) + (np.abs(s_b - lv) <= 0.3 * a).astype(int) + (np.abs(s_c - lv) <= 0.3 * a).astype(int))
    add("SRREJ", "S/R rejection", "price action", (touches(sl1, sl2, sl3, sl1) >= 3) & (l <= sl1 + 0.2 * a) & (c > sl1) & (lw >= body),
        (touches(sh1, sh2, sh3, sh1) >= 3) & (h >= sh1 - 0.2 * a) & (c < sh1) & (uw >= body))
    gap = f["gap"].to_numpy(); first = f["first"].to_numpy().astype(bool); pdc = f["pdc"].to_numpy()
    if intra:
        for x in (0.3, 0.5, 1.0):
            add(f"GAPFILL_{x:g}", "Gap filling", "price action", first & (gap <= -x) & (c > o), first & (gap >= x) & (c < o))
    # ---------------- E. volume and OI (previous session's OI build-up; signal on the session's first bar)
    lab, doi = f["oilab"].to_numpy(), f["doi"].to_numpy(float)
    trig = first if tf != "1d" else np.ones(len(c), bool)
    for x in (0.0, 0.005, 0.01, 0.02, 0.03, 0.05):
        big = np.abs(np.nan_to_num(doi)) >= x
        add(f"OI_LB_{x * 100:g}", "Long build-up", "volume/OI", trig & (lab == "LB") & big, np.zeros(len(c), bool))
        add(f"OI_SB_{x * 100:g}", "Short build-up", "volume/OI", np.zeros(len(c), bool), trig & (lab == "SB") & big)
        add(f"OI_SC_{x * 100:g}", "Short covering", "volume/OI", trig & (lab == "SC") & big, np.zeros(len(c), bool))
        add(f"OI_LU_{x * 100:g}", "Long unwinding", "volume/OI", np.zeros(len(c), bool), trig & (lab == "LU") & big)
    try:
        ol = pd.read_parquet(f"/home/claude/rd/oilab_{sym}.parquet"); ol["day"] = pd.to_datetime(ol["next"]).dt.normalize()
        ol = ol.drop_duplicates("day").set_index("day").sort_index()
        oi_lvl = (1 + ol.doi.fillna(0)).cumprod()
        dcl = daily_close(sym)
        for N in (3, 5):
            pchg = dcl.pct_change(N).shift(1); ochg = oi_lvl.pct_change(N)
            dv = pd.DataFrame({"p": pchg, "o": ochg.reindex(pchg.index)})
            bear = (dv.p > 0) & (dv.o < 0); bull = (dv.p < 0) & (dv.o < 0)
            add(f"PODIV_{N}", "Price-OI divergence", "volume/OI", trig & f["day"].map(bull).fillna(False).to_numpy().astype(bool),
                trig & f["day"].map(bear).fillna(False).to_numpy().astype(bool))
    except Exception:
        pass
    ob = I.obv(c, v)
    for N in (10, 20, 50):
        add(f"OBV_{N}", "OBV breakout", "volume/OI", (ob > I.shift(I.roll_max(ob, N))) & (c > e20), (ob < I.shift(I.roll_min(ob, N))) & (c < e20))
    mf = I.mfi(h, l, c, v)
    for lo, hi in ((20, 80), (30, 70)):
        add(f"MFI_{lo}", "Money Flow Index", "volume/OI", I.xup(mf, lo), I.xup(-mf, -hi))
    if intra:
        # previous session's volume profile from its bars: POC and 70 % value area (bar volume spread over its range)
        poc, vah, val = _prev_profile(f)
        add("VP_VA", "Volume profile", "volume/OI", (l <= val) & (c > val) & (c > o), (h >= vah) & (c < vah) & (c < o))
        add("VP_POC", "Volume profile", "volume/OI", (I.shift(c) < I.shift(poc)) & (c > poc), (I.shift(c) > I.shift(poc)) & (c < poc))
    vw = f["vwap"].to_numpy()
    if intra:
        add("AVWAP_day", "Anchored VWAP", "volume/OI", I.xup(c, vw), I.xup(-c, -vw))
    wkey = f["time"].dt.to_period("W").astype(str).to_numpy()
    tp = (h + l + c) / 3; vv = np.where(v > 0, v, 1.0)
    wv = pd.Series(tp * vv).groupby(wkey).cumsum().to_numpy() / pd.Series(vv).groupby(wkey).cumsum().to_numpy()
    add("AVWAP_week", "Anchored VWAP", "volume/OI", I.xup(c, wv), I.xup(-c, -wv))
    anc = np.where(sl1i > sh1i, sl1i, sh1i).astype(int)                       # latest swing point
    sw = _anchored_vwap(tp, vv, anc)
    add("AVWAP_swing", "Anchored VWAP", "volume/OI", I.xup(c, sw), I.xup(-c, -sw))
    # ---------------- F. commodity-specific and statistical
    pair = {"GOLD": ("SILVER", -1), "SILVER": ("GOLD", 1), "COPPER": ("ZINC", -1), "ZINC": ("COPPER", 1)}
    if sym in pair:
        other, sgn = pair[sym]
        num, den = (daily_close("GOLD"), daily_close("SILVER")) if sym in ("GOLD", "SILVER") else (daily_close("COPPER"), daily_close("ZINC"))
        ratio = (num / den).dropna()
        for N in (20, 60):
            z = ((ratio - ratio.rolling(N).mean()) / ratio.rolling(N).std()).shift(1)
            zf = f["day"].map(z).to_numpy(float)
            for k in (1.5, 2.0):
                # ratio high (sgn=+1: SILVER cheap vs gold -> BUY silver; sgn=-1: GOLD expensive -> SELL gold)
                hi_, lo_ = (zf >= k), (zf <= -k)
                b, s = (hi_, lo_) if sgn > 0 else (lo_, hi_)
                fam = "Gold-silver ratio" if sym in ("GOLD", "SILVER") else "Copper-zinc relative strength"
                add(f"RATIO_{N}_{k:g}", fam, "commodity", trig & b, trig & s)
    if sym == "CRUDEOIL" and tf != "1d":
        eia = pd.to_datetime(f["eia"]); wed = f["dow"].to_numpy() == 2
        eh, el = _window_range(f.assign(eia=eia), "eia", 60)
        add("EIA", "Crude inventory reaction (time proxy)", "commodity", _first_each_day(wed & (c > eh), day), _first_each_day(wed & (c < el), day))
    if intra:
        for m in (30, 60):
            if m % mins:
                continue
            uh, ul = _window_range(f, "us_open", m)
            add(f"USOPEN_{m}", "US session breakout", "commodity", _first_each_day(c > uh, day), _first_each_day(c < ul, day))
        if 60 % mins == 0:
            lh, ll_ = _window_range(f, "ldn_open", 60)
            add("LDNOPEN", "London session breakout", "commodity", _first_each_day(c > lh, day), _first_each_day(c < ll_, day))
        datr = f["datr"].to_numpy(); dop = f["dopen"].to_numpy(); tmin = f["tmin"].to_numpy()
        for H in (13, 15, 17, 19, 21):
            at_h = (tmin + mins == H * 60)
            add(f"TOD_{H}", "Time-of-day reversal", "commodity", at_h & ((c - dop) <= -0.5 * datr), at_h & ((c - dop) >= 0.5 * datr))
    for N in (20, 50):
        m_ = I.sma(c, N); s_ = pd.Series(c).rolling(N).std().to_numpy(); z = (c - m_) / s_
        for k in (1.5, 2.0, 2.5, 3.0):
            add(f"Z_{N}_{k:g}", "Z-score mean reversion", "statistical", I.xup(z, -k), I.xup(-z, -k))
    lr_mid, lr_sd = _linreg(c, 50)
    add("LINREG", "Regression channel", "statistical", (I.shift(c) < I.shift(lr_mid - 2 * lr_sd)) & (c > lr_mid - 2 * lr_sd),
        (I.shift(c) > I.shift(lr_mid + 2 * lr_sd)) & (c < lr_mid + 2 * lr_sd))
    rets = {s: daily_close(s) for s in D.SYMS}
    for N in (5, 20):
        R_ = pd.DataFrame({s: r.pct_change(N) for s, r in rets.items()}).shift(1)
        rk = R_.rank(axis=1, ascending=False)[sym]
        add(f"RELMOM_{N}", "Relative momentum ranking", "statistical", trig & f["day"].map(rk == 1).fillna(False).to_numpy().astype(bool),
            trig & f["day"].map(rk == 5).fillna(False).to_numpy().astype(bool))
    dcl = daily_close(sym); dd_ = D.series(sym, "1d").set_index("day")
    dr = (dd_.close - dd_.low) / (dd_.high - dd_.low).replace(0, np.nan); datr_s = pd.Series(I.atr(dd_.high.to_numpy(), dd_.low.to_numpy(), dd_.close.to_numpy()), index=dd_.index)
    strong_up = ((dr >= 0.8) & ((dd_.high - dd_.low) >= datr_s)).shift(1); strong_dn = ((dr <= 0.2) & ((dd_.high - dd_.low) >= datr_s)).shift(1)
    add("PDCONT", "Previous-day continuation", "statistical", trig & f["day"].map(strong_up).fillna(False).to_numpy().astype(bool),
        trig & f["day"].map(strong_dn).fillna(False).to_numpy().astype(bool))
    if intra:
        for x in (0.3, 0.5, 1.0):
            add(f"GAPGO_{x:g}", "Gap and go", "statistical", first & (gap >= x) & (c > o), first & (gap <= -x) & (c < o))
            add(f"GAPFAIL_{x:g}", "Failed gap", "statistical", first & (gap <= -x) & (c > o) & (c > pdc - 0 * a), first & (gap >= x) & (c < o))
    return out


def _linreg(c, n):
    x = np.arange(n); xm = x.mean(); den = ((x - xm) ** 2).sum()
    mid = np.full(len(c), np.nan); sd = np.full(len(c), np.nan)
    from numpy.lib.stride_tricks import sliding_window_view
    if len(c) >= n:
        W = sliding_window_view(c, n)
        ym = W.mean(1); b = ((W - ym[:, None]) * (x - xm)).sum(1) / den
        fit_end = ym + b * (n - 1 - xm)
        resid = W - (ym[:, None] + b[:, None] * (x - xm))
        mid[n - 1:] = fit_end; sd[n - 1:] = resid.std(1)
    return mid, sd


def _anchored_vwap(tp, v, anc):
    out = np.full(len(tp), np.nan)
    cpv = np.cumsum(tp * v); cv = np.cumsum(v)
    for i in range(len(tp)):
        a = anc[i]
        if a >= 0:
            pv = cpv[i] - (cpv[a - 1] if a > 0 else 0); vv = cv[i] - (cv[a - 1] if a > 0 else 0)
            out[i] = pv / vv if vv > 0 else np.nan
    return out


def _prev_profile(f):
    """previous session's POC / VAH / VAL from its bars (each bar's volume spread evenly over its range, 40 bins)."""
    res = {}
    for d, g in f.groupby("day"):
        lo, hi = g.low.min(), g.high.max()
        vols = np.nan_to_num(g.volume.to_numpy(float)).clip(min=0)
        if not hi > lo or vols.sum() <= 0:
            continue
        edges = np.linspace(lo, hi, 41); vol = np.zeros(40)
        for l_, h_, v_ in zip(g.low.to_numpy(), g.high.to_numpy(), vols):
            i0 = min(max(int((l_ - lo) / (hi - lo) * 40), 0), 39); i1 = min(max(int((h_ - lo) / (hi - lo) * 40), 0), 39)
            vol[i0:i1 + 1] += v_ / (i1 - i0 + 1)
        p = int(np.argmax(vol)); tot = vol.sum(); a_, b_ = p, p; acc = vol[p]
        while acc < 0.7 * tot and (a_ > 0 or b_ < 39):
            up = vol[b_ + 1] if b_ < 39 else -1.0; dn = vol[a_ - 1] if a_ > 0 else -1.0
            if b_ < 39 and (up >= dn or a_ == 0):
                b_ += 1; acc += up
            else:
                a_ -= 1; acc += dn
        mid = (edges[:-1] + edges[1:]) / 2
        res[d] = (mid[p], mid[b_], mid[a_])
    s = pd.DataFrame(res, index=["poc", "vah", "val"]).T.sort_index().shift(1)
    return (f["day"].map(s.poc).to_numpy(float), f["day"].map(s.vah).to_numpy(float), f["day"].map(s.val).to_numpy(float))
