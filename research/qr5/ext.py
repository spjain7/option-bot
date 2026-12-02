"""QR-005 — external strategies implemented in Python and tested on MCX GOLD / SILVER / ZINC (owner 2-Dec-2026).

Sources studied (2-Dec-2026) and what could be extracted:
  E1 ELVARIS "Gold XAUUSD 80 % win-rate" (stratmarket.elvariscapital.in): rules in prose, no code. 15m; EMA200 macro filter with
     a $4 offset; EMA50 slope; Bollinger SMA28 x 2.1 sd band extreme; RSI14 (Wilder) crossing 52 up (long) / 48 down (short);
     SL $13.75, TP $14.00 (~1:1); session 01-20 UTC, no entries 12:00 UTC hour; stop new entries after -2R in a day.
     Claimed: 45 trades, 80 % win.
     ASSUMPTIONS: $ amounts converted to % of price for gold (~$2,400): offset 0.17 %, SL 0.57 %, TP 0.58 %, then scaled to
     SILVER / ZINC by their typical daily range relative to GOLD; "band extreme" = the low (high) touched the lower (upper) band
     in the last 3 candles.
  E2 "Precision Trading Strategy – Golden Edge" (TradingView, iamjasonj): EMA3 / EMA33 crossover, HMA66 trend filter, RSI12
     > 55 / < 45, ATR14 volatility filter; 1-minute gold. Code not readable; SL / TP not stated.
     ASSUMPTIONS: long = EMA3 crosses above EMA33, close > HMA66 and HMA66 rising, RSI12 > 55, ATR14 > its 50-candle mean;
     short mirrored; exits 1:1 (1.5 ATR / 1.5 ATR) and 1:2.
  E3 "Advanced Gold Scalping Strategy with RSI Divergence" (TradingView, atakhadivi): RSI length 60 smoothed by SMA3, pivot
     divergence, long = bullish divergence with RSI < 40, short = bearish with RSI > 60; SL 11 pips, TP 33 pips; 1-minute.
     ASSUMPTIONS: pivots 5 / 5 (confirmed 5 candles later), previous pivot 5-60 candles back; pips -> % of gold price
     (0.046 % / 0.14 %), scaled per commodity; plus a 1:1 ATR variant.
  E4 "Gold POC Retest – Multi-Timeframe" (GitHub parthsarthisaxena): implementation proprietary; hypothesis published: after a
     confirmed swing leg, price breaking above the leg's value-area high and returning to its POC continues the leg; long only
     above the daily SMA200; session 07-20 UTC; claimed 523 trades, 59.7 % win, +0.35R.
     ASSUMPTIONS: pivots 5 / 5; leg >= 2 ATR; 30-bin volume profile of the leg (real MCX futures volume), value area 70 %;
     after a close above VAH within 60 candles, limit entry at POC; stop VAL - 0.25 ATR; targets 1R and 1.5R; short mirrored
     below the SMA200.
  NOT IMPLEMENTABLE: tradebydata.net/scalping (paid; rules not disclosed - only claims: 75.8 % win, PF 1.57, 4-minute holds).
  METHOD REFERENCE: github.com/scottfrancis90/scottx-trading-research (70+ gold / FX tests vs random entry; e.g. its Finding 35:
     13 gold scalps with 90 % win in 2026 all lost money after spread). Its rules (random-entry control, same-candle stop-first,
     real costs, two halves) are applied here.

Data: MCX continuous futures (research/qr), 3m / 5m from mid-2023 (15m / 30m derived), 1-minute only 30-Oct..2-Dec-2026 (live
archive). DEV = start .. 2025-06-30 (rules fixed from the sources, no tuning); UNSEEN = 2025-07-01 .. 2-Dec-2026.
Costs: statutory 0.0175 % + measured live spread (GOLD 33, SILVER 56, ZINC 6 ticks) per round trip. Intraday: every trade is
closed at the session end. Same-candle stop and target -> stop.   python -m research.qr5.ext"""
from pathlib import Path
import json
import numpy as np
import pandas as pd

from research.qr import data as Q, ind as I

OUT = Path(__file__).parent / "results"; OUT.mkdir(parents=True, exist_ok=True)
SYMS = ["GOLD", "SILVER", "ZINC"]
TFS = ["1m", "3m", "5m", "15m", "30m"]
SPREAD = {"GOLD": 33, "SILVER": 56, "ZINC": 6}
RS = {"GOLD": 100, "SILVER": 30, "ZINC": 5000}
UNSEEN = pd.Timestamp("2025-07-01")


def cost_px(sym, px):
    return 0.000175 * px + SPREAD[sym] * Q.TICK[sym]


def frame(sym, tf):
    if tf == "1m":
        w = Q._ws_minutes(sym)
        w = w[(w.time.dt.hour >= 9) & (w.volume >= 0)].copy()
        f = w[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
        f["brk"] = False
    else:
        f = Q.series(sym, tf)[["time", "open", "high", "low", "close", "volume", "brk"]].copy()
    f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
    f.attrs["tf"] = tf
    f["day"] = f.time.dt.normalize()
    f["atr"] = I.atr(*(f[x].to_numpy(float) for x in ("high", "low", "close")), 14)
    f["per"] = np.where(f.time < UNSEEN, "DEV", "UNSEEN")
    d = Q.series(sym, "1d").set_index("day")
    sma200 = d.close.rolling(200, min_periods=120).mean().shift(1); pc = d.close.shift(1)
    f["d_up"] = f.day.map(pc > sma200).fillna(False).to_numpy(bool)
    f["d_dn"] = f.day.map(pc < sma200).fillna(False).to_numpy(bool)
    return f


# volatility scale of each commodity vs GOLD (median daily range %, 2023-26) for translating the gold $ / pip rules
def vol_scale():
    r = {}
    for s in SYMS:
        d = Q.series(s, "1d"); d = d[d.time >= "2023-06-01"]
        r[s] = float(((d.high - d.low) / d.close).median())
    return {s: r[s] / r["GOLD"] for s in SYMS}


# ── strategies: each returns (long_mask, short_mask, stop_dist_long, stop_dist_short) price distances per candle ─────
def _wma(y, k):
    wts = np.arange(1, k + 1, dtype=float); wts /= wts.sum()
    out = np.full(len(y), np.nan); y = np.asarray(y, float)
    ok = ~np.isnan(y); start = np.argmax(ok) if ok.any() else len(y)
    v = np.convolve(y[start:], wts[::-1], mode="valid")
    out[start + k - 1:] = v
    return out


def hma(x, n):
    return _wma(2 * _wma(x, n // 2) - _wma(x, n), int(np.sqrt(n)))


def e1_elvaris(f, sc):
    c, h, l = (f[x].to_numpy(float) for x in ("close", "high", "low"))
    e200, e50 = I.ema(c, 200), I.ema(c, 50)
    mid = pd.Series(c).rolling(28).mean().to_numpy(); sd = pd.Series(c).rolling(28).std(ddof=0).to_numpy()
    up, lo = mid + 2.1 * sd, mid - 2.1 * sd
    r = I.rsi(c, 14)
    touch_lo = pd.Series(l <= lo).rolling(3, min_periods=1).max().to_numpy().astype(bool)
    touch_up = pd.Series(h >= up).rolling(3, min_periods=1).max().to_numpy().astype(bool)
    off = 0.0017 * sc * c
    L = (c > e200 + off) & (e50 > I.shift(e50)) & touch_lo & (r > 52) & (I.shift(r) <= 52)
    S = (c < e200 - off) & (e50 < I.shift(e50)) & touch_up & (r < 48) & (I.shift(r) >= 48)
    hr = f.time.dt.hour.to_numpy() * 60 + f.time.dt.minute.to_numpy()
    no1200 = ~((hr >= 17 * 60 + 30) & (hr < 18 * 60 + 30))          # 12:00 UTC hour in IST
    return L & no1200, S & no1200


def e2_golden(f, sc):
    c = f.close.to_numpy(float); a = f.atr.to_numpy()
    e3, e33 = I.ema(c, 3), I.ema(c, 33); hm = hma(c, 66); r = I.rsi(c, 12)
    vol_ok = a > pd.Series(a).rolling(50).mean().to_numpy()
    L = I.xup(e3, e33) & (c > hm) & (hm > I.shift(hm)) & (r > 55) & vol_ok
    S = I.xup(e33, e3) & (c < hm) & (hm < I.shift(hm)) & (r < 45) & vol_ok
    return L, S


def e3_rsidiv(f, sc, k=5):
    c, h, l = (f[x].to_numpy(float) for x in ("close", "high", "low"))
    r = pd.Series(I.rsi(c, 60)).rolling(3).mean().to_numpy()
    n = len(c); L = np.zeros(n, bool); S = np.zeros(n, bool)
    lows, highs = [], []                           # confirmed pivots (index)
    for t in range(2 * k, n):
        p = t - k                                   # candidate pivot confirmed at t
        if l[p] == l[p - k:p + k + 1].min():
            if lows and 5 <= p - lows[-1] <= 60 and l[p] < l[lows[-1]] and r[p] > r[lows[-1]] and r[t] < 40:
                L[t] = True
            lows.append(p)
        if h[p] == h[p - k:p + k + 1].max():
            if highs and 5 <= p - highs[-1] <= 60 and h[p] > h[highs[-1]] and r[p] < r[highs[-1]] and r[t] > 60:
                S[t] = True
            highs.append(p)
    return L, S


def e4_poc(f, sc, k=5, bins=30):
    """returns signals as explicit trades: list of (signal_index, side, entry_limit, stop)"""
    o, c, h, l, v, a = (f[x].to_numpy(float) for x in ("open", "close", "high", "low", "volume", "atr"))
    n = len(c); piv = []                            # (index, 'H'/'L') confirmed
    out = []; tm = f.time.dt.hour.to_numpy() * 60 + f.time.dt.minute.to_numpy()
    day = f.day.to_numpy()
    for t in range(2 * k, n):
        p = t - k
        isH = h[p] == h[p - k:p + k + 1].max(); isL = l[p] == l[p - k:p + k + 1].min()
        newleg = None
        if isH:
            if piv and piv[-1][1] == "L":
                newleg = (piv[-1][0], p, 1)
            piv.append((p, "H"))
        elif isL:
            if piv and piv[-1][1] == "H":
                newleg = (piv[-1][0], p, -1)
            piv.append((p, "L"))
        if not newleg:
            continue
        a0, b0, sd = newleg
        if abs(c[b0] - c[a0]) < 2 * a[t] or b0 - a0 < 3:
            continue
        if not ((sd > 0 and f.d_up.iat[t]) or (sd < 0 and f.d_dn.iat[t])):
            continue
        tp = (h[a0:b0 + 1] + l[a0:b0 + 1] + c[a0:b0 + 1]) / 3; vv = np.maximum(v[a0:b0 + 1], 1)
        lo_, hi_ = l[a0:b0 + 1].min(), h[a0:b0 + 1].max()
        edges = np.linspace(lo_, hi_, bins + 1); bi = np.clip(np.digitize(tp, edges) - 1, 0, bins - 1)
        hist = np.bincount(bi, vv, bins); poc_b = int(hist.argmax())
        lo_b = hi_b = poc_b; acc = hist[poc_b]
        while acc < 0.7 * hist.sum():
            up_ = hist[hi_b + 1] if hi_b + 1 < bins else -1; dn_ = hist[lo_b - 1] if lo_b - 1 >= 0 else -1
            if up_ >= dn_:
                hi_b += 1; acc += up_
            else:
                lo_b -= 1; acc += dn_
        poc = (edges[poc_b] + edges[poc_b + 1]) / 2; vah, val = edges[hi_b + 1], edges[lo_b]
        brk_level, opp = (vah, val) if sd > 0 else (val, vah)
        broke = False
        for q in range(t + 1, min(t + 61, n)):
            if day[q] != day[t]:
                break
            if not broke and sd * (c[q] - brk_level) > 0:
                broke = True; continue
            if broke and ((l[q] <= poc) if sd > 0 else (h[q] >= poc)) and 12 * 60 + 30 <= tm[q] <= 23 * 60:
                out.append((q, sd, poc, opp - sd * 0.25 * a[t]))
                break
    return out


# ── simulator ──────────────────────────────────────────────────────────────────────────────────────────────────────
def simulate(f, sym, entries, guard_R=None):
    """entries: list of dict(i, side, mode 'next_open' | 'limit', px (limit price), stop_dist, tgt_dist).
    One trade at a time; session-end exit; stop first inside a candle; optional daily loss guard (R)."""
    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    day = f.day.to_numpy(); n = len(c); busy = -1; trades = []; day_loss = {}
    for e in sorted(entries, key=lambda x: x["i"]):
        i = e["i"]
        if i <= busy or i + 1 >= n:
            continue
        if guard_R is not None and day_loss.get(day[i], 0) <= -guard_R:
            continue
        sd = e["side"]
        if e["mode"] == "next_open":
            j0 = i + 1
            if day[j0] != day[i]:
                continue
            px = o[j0]; first_check_target = True
        else:                                       # limit filled on candle i itself at px (or better open)
            j0 = i; px = min(o[i], e["px"]) if sd > 0 else max(o[i], e["px"]); first_check_target = False
        stop = px - sd * e["stop_dist"]; tgt = px + sd * e["tgt_dist"]; risk = e["stop_dist"]
        if not risk > 0:
            continue
        res = None
        for j in range(j0, n):
            if day[j] != day[j0]:
                j -= 1; res = (c[j], j, "session close"); break
            if j > j0 and sd * (o[j] - stop) <= 0:
                res = (o[j], j, "stop (gap)"); break
            if (l[j] <= stop) if sd > 0 else (h[j] >= stop):
                res = (stop, j, "stop"); break
            if j == j0 and not first_check_target:
                continue
            if (h[j] >= tgt) if sd > 0 else (l[j] <= tgt):
                res = (o[j] if (j > j0 and sd * (o[j] - tgt) >= 0) else tgt, j, "target"); break
        if res is None:
            res = (c[n - 1], n - 1, "data end")
        ex, j, why = res
        gross = sd * (ex - px); net = gross - cost_px(sym, px)
        R = net / risk
        trades.append(dict(time=f.time.iat[i], per=f.per.iat[i], side="BUY" if sd > 0 else "SELL", entry=px, stop=stop, target=tgt,
                           exit=ex, why=why, R=R, pnl_rs=net * RS[sym]))
        busy = j
        day_loss[day[i]] = day_loss.get(day[i], 0) + min(R, 0) + max(R, 0)
    return pd.DataFrame(trades)


def stats(T):
    if not len(T):
        return dict(n=0)
    R = T.R.to_numpy(); eq = np.cumsum(T.pnl_rs.to_numpy())
    neg = T.pnl_rs[T.pnl_rs <= 0].sum()
    return dict(n=len(T), win=float((R > 0).mean()), meanR=float(R.mean()), net_rs=float(T.pnl_rs.sum()),
                pf=float(T.pnl_rs[T.pnl_rs > 0].sum() / -neg) if neg < 0 else np.inf,
                maxdd_rs=float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq])))


_RC = {}


def random_control(f, sym, side, stop_fn, tgt_fn, n=1500, seed=1, key=None):
    """random entries (next open, same stop / target rule), each evaluated on its own -> hit rate and mean R per period."""
    k_ = (sym, f.attrs.get("tf"), side, key)
    if key is not None and k_ in _RC:
        return _RC[k_]
    rng = np.random.default_rng(seed)
    ok = np.flatnonzero((f.atr.to_numpy() > 0) & (np.r_[f.day.to_numpy()[1:] == f.day.to_numpy()[:-1], False]))
    pick = np.sort(rng.choice(ok, size=min(n, len(ok)), replace=False))
    rows = []
    for i in pick:                                   # independent single trades (one-at-a-time rule not applied)
        T = simulate(f, sym, [dict(i=int(i), side=side, mode="next_open", px=None, stop_dist=stop_fn(int(i)), tgt_dist=tgt_fn(int(i)))])
        if len(T):
            rows.append((T.per.iat[0], T.R.iat[0]))
    out = pd.DataFrame(rows, columns=["per", "R"])
    if key is not None:
        _RC[k_] = out
    return out


def run():
    VS = vol_scale()
    results, monthly, all_trades = [], [], []
    for sym in SYMS:
        sc = VS[sym]
        for tf in TFS:
            try:
                f = frame(sym, tf)
            except Exception as e_:
                print("skip", sym, tf, e_); continue
            a = f.atr.to_numpy(); c = f.close.to_numpy()
            specs = []
            L1, S1 = e1_elvaris(f, sc)
            specs += [("E1 Elvaris trend + band + RSI52/48", "source exits ~1:1 (SL 0.57 %, TP 0.58 % gold-scaled)", L1, S1,
                       lambda i: 0.0057 * sc * c[i], lambda i: 0.0058 * sc * c[i], 2.0),
                      ("E1 Elvaris trend + band + RSI52/48", "1:1 ATR (1.5 / 1.5)", L1, S1, lambda i: 1.5 * a[i], lambda i: 1.5 * a[i], 2.0)]
            L2, S2 = e2_golden(f, sc)
            specs += [("E2 Golden Edge EMA3/33 + HMA66 + RSI12 + ATR", "1:1 ATR (1.5 / 1.5)", L2, S2, lambda i: 1.5 * a[i], lambda i: 1.5 * a[i], None),
                      ("E2 Golden Edge EMA3/33 + HMA66 + RSI12 + ATR", "1:2 ATR (1.5 / 3)", L2, S2, lambda i: 1.5 * a[i], lambda i: 3.0 * a[i], None)]
            L3, S3 = e3_rsidiv(f, sc)
            specs += [("E3 RSI(60) divergence scalp", "source exits 1:3 (SL 0.046 %, TP 0.14 % gold-scaled)", L3, S3,
                       lambda i: 0.00046 * sc * c[i], lambda i: 0.0014 * sc * c[i], None),
                      ("E3 RSI(60) divergence scalp", "1:1 ATR (1.5 / 1.5)", L3, S3, lambda i: 1.5 * a[i], lambda i: 1.5 * a[i], None)]
            for name, exit_, L, S, sfn, tfn, guard in specs:
                for side, m in ((1, L), (-1, S)):
                    E = [dict(i=int(i), side=side, mode="next_open", px=None, stop_dist=sfn(int(i)), tgt_dist=tfn(int(i))) for i in np.flatnonzero(m)]
                    T = simulate(f, sym, E, guard_R=guard)
                    rc = random_control(f, sym, side, sfn, tfn, n=600, key=exit_)
                    add(results, monthly, all_trades, sym, tf, name, exit_, side, T, rc)
            pocs = e4_poc(f, sc)
            for tgt in (1.0, 1.5):
                for side in (1, -1):
                    E = [dict(i=q, side=sd, mode="limit", px=poc, stop_dist=sd * (poc - st), tgt_dist=tgt * sd * (poc - st))
                         for q, sd, poc, st in pocs if sd == side and sd * (poc - st) > 0]
                    T = simulate(f, sym, E)
                    rc = random_control(f, sym, side, lambda i: 1.0 * a[i], lambda i: tgt * a[i], n=600, key=f"atr1|{tgt}")
                    add(results, monthly, all_trades, sym, tf, "E4 POC retest after value-area break", f"stop VAL-0.25 ATR, target {tgt:g}R",
                        side, T, rc)
            print(f"[qr5] {sym} {tf} done", flush=True)
    Rz = pd.DataFrame(results); Rz.to_csv(OUT / "external_results.csv", index=False)
    pd.DataFrame(monthly).to_csv(OUT / "external_monthly.csv", index=False)
    pd.concat(all_trades).to_csv(OUT / "external_trades.csv.gz", index=False)
    return Rz


def add(results, monthly, all_trades, sym, tf, name, exit_, side, T, rc):
    row = dict(sym=sym, tf=tf, strategy=name, exits=exit_, side="BUY" if side > 0 else "SELL")
    for p in ("DEV", "UNSEEN"):
        s = stats(T[T.per == p]) if len(T) else dict(n=0)
        for k, v in s.items():
            row[f"{p}_{k}"] = v
        z = rc[rc.per == p] if len(rc) else rc
        row[f"{p}_random_win"] = float((z.R > 0).mean()) if len(z) else np.nan
        row[f"{p}_random_meanR"] = float(z.R.mean()) if len(z) else np.nan
    results.append(row)
    if len(T):
        T = T.assign(sym=sym, tf=tf, strategy=name, exits=exit_)
        all_trades.append(T)
        U = T[T.per == "UNSEEN"]
        for mth, g in U.groupby(pd.to_datetime(U.time).dt.to_period("M")):
            monthly.append(dict(sym=sym, tf=tf, strategy=name, exits=exit_, side=row["side"], month=str(mth), n=len(g),
                                win=float((g.R > 0).mean()), net_rs=float(g.pnl_rs.sum()), meanR=float(g.R.mean())))


if __name__ == "__main__":
    R = run()
    cols = ["sym", "tf", "strategy", "exits", "side", "DEV_n", "DEV_win", "DEV_random_win", "DEV_meanR", "UNSEEN_n", "UNSEEN_win",
            "UNSEEN_random_win", "UNSEEN_meanR", "UNSEEN_pf", "UNSEEN_net_rs", "UNSEEN_maxdd_rs"]
    print(R[cols].round(3).to_string())
