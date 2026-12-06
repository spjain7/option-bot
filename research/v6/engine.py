"""ARM Sniper V6 – EARLY REVERSAL research engine (owner 6-Dec-2026). V5 is kept as the failed benchmark.

Data (MCX front-month futures, Lead excluded): 3-minute Angel series (roll gaps > 2 % ratio-adjusted) for 3m and for 15m
(15m = five 3m bars, anchored at 09:00); 5-minute research series (research/qr8 data.m5, roll-adjusted) for 5m.
Every bar's signal uses only completed bars. Pivots: a swing high/low with 3 bars on each side, AVAILABLE only 3 bars after
it formed (confirmation delay). Session = calendar day 09:00 -> close; nothing is carried overnight.

Engines (BUY shown; SELL mirrored; no EMA, ADX or higher-timeframe trend condition):
  R1 SWEEP   low trades below the last confirmed swing low or the previous-day low, closes back above it, lower wick >= 50 %
             of the range. Stop ref = bar low.
  R2 CHOCH   last two confirmed swing highs falling (down-structure) and last confirmed swing low above the one before
             (higher low), close breaks above the last swing high. Stop ref = last swing low.
  R3 RSIDIV  new low below the last confirmed swing low with RSI14 >= 3 points above RSI at that swing low, close in the upper
             half of the bar (CLV > 0) and relative volume >= 1. Stop ref = bar low.
  R4 VWAPX   previous bar closed below session VWAP - 2 sd (volume-weighted), this bar touches the band, closes up with a
             lower wick >= 40 % of range. Stop ref = lower of the two lows.
  R5 DOUBLE  last two confirmed swing lows within 0.3 ATR and >= 5 bars apart (double bottom); close crosses above the
             neckline (highest high between them). Stop ref = lower of the two lows.
  R6 FAILBD  within the last 3 bars a close below the prior 20-bar low (breakdown); now a close back above that level.
             Stop ref = lowest low since the breakdown.
  R7 COMPEX  Bollinger width (20) in its lowest 20 % of the previous 200 bars, then a bar with range >= 1.2 ATR, body >= 60 % of
             range, closing up. Stop ref = bar low.
Trade: entry = next bar's open (actual executable price); stop = stop ref - buffer x ATR14 (buffer 0.05 / 0.10 / 0.20); risk
R = entry - stop. Rejected: R < 0.25 ATR, R > 2.5 ATR, round-trip cost > 0.30 R, < 3 bars left in the session.
Path on the same-timeframe bars to the session's last bar: stop checked first on every bar (also the entry bar), a gap
through the stop fills at the open (loss beyond -1R).
Exits: FIX k (1 / 1.5 / 2 / 3 / 4 R), TRAIL (breakeven after +1R, then exit if price gives back 1R from its best close-out),
PART (half at +1R, stop to breakeven, rest at +3R), all closed at the session's last bar otherwise.
Excursions: MFE / MAE (R) over the next 3 / 5 / 10 / 20 / 40 bars inside the session; minutes to 1R; whether the trade was
stopped and then reached +2R later in the session ("right idea, stop too tight").
Costs: research round-trip cost fraction per commodity (statutory + measured spread), x entry / R, in R.
  python -m research.v6.engine SYM [SYM...]  -> /home/claude/rd/v6/sig_{SYM}.parquet"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D
from research.v3 import setups as S3

RD = Path("/home/claude/rd/v6"); RD.mkdir(parents=True, exist_ok=True)
SYMS = ["SILVER", "GOLD", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
RRS = [1.0, 1.5, 2.0, 3.0, 4.0]
BUFS = [0.05, 0.10, 0.20]
HOR = [3, 5, 10, 20, 40]
K = 3                                        # pivot half-width


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def bars(sym, tf):
    if tf == 5:
        d = D.m5(sym)[["time", "open", "high", "low", "close", "volume"]].copy()
    else:
        x, step, start = S3.load_exec(sym)
        d = x[["time", "open", "high", "low", "close", "volume"]].copy()
        if tf == 15:
            x["k"] = x.day + pd.Timedelta(hours=9) + ((x.time - x.day - pd.Timedelta(hours=9)) // pd.Timedelta(minutes=15)) * pd.Timedelta(minutes=15)
            d = x.groupby("k").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                   volume=("volume", "sum")).reset_index().rename(columns={"k": "time"})
    d = d.sort_values("time").drop_duplicates("time")
    d = d[d.time >= "2023-07-01"].reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def pivots(h, l, n):
    """confirmed pivots: arrays (value of last / previous confirmed swing high & low, their bar indexes) as known at each bar."""
    ph = np.full(n, np.nan); ph2 = np.full(n, np.nan); pl = np.full(n, np.nan); pl2 = np.full(n, np.nan)
    phi = np.full(n, -1); pli = np.full(n, -1); pli2 = np.full(n, -1)
    lh = (np.nan, -1); lh2 = (np.nan, -1); ll = (np.nan, -1); ll2 = (np.nan, -1)
    for i in range(n):
        j = i - K                                  # pivot candidate confirmed at bar i
        if j - K >= 0:
            if h[j] == h[j - K:i + 1].max():
                lh2, lh = lh, (h[j], j)
            if l[j] == l[j - K:i + 1].min():
                ll2, ll = ll, (l[j], j)
        ph[i], phi[i], ph2[i] = lh[0], lh[1], lh2[0]
        pl[i], pli[i], pl2[i], pli2[i] = ll[0], ll[1], ll2[0], ll2[1]
    return ph, ph2, phi, pl, pl2, pli, pli2


def features(d):
    o, h, l, c, v = (d[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    n = len(c); day = d.day.to_numpy()
    pc = np.r_[c[0], c[:-1]]
    atr = rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), 14)
    dl = np.diff(c, prepend=c[0]); up = rma(np.clip(dl, 0, None), 14); dn = rma(np.clip(-dl, 0, None), 14)
    rsi = 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))
    first = np.r_[True, day[1:] != day[:-1]]; sid = np.cumsum(first) - 1
    tp = (h + l + c) / 3; s = pd.Series
    cv = s(v).groupby(sid).cumsum().to_numpy(); cpv = s(tp * v).groupby(sid).cumsum().to_numpy(); cp2 = s(tp * tp * v).groupby(sid).cumsum().to_numpy()
    vw = np.where(cv > 0, cpv / np.maximum(cv, 1e-9), c); sd = np.sqrt(np.maximum(np.where(cv > 0, cp2 / np.maximum(cv, 1e-9), 0) - vw ** 2, 0))
    rvol = v / s(v).rolling(20).mean().to_numpy()
    bbw = 4 * s(c).rolling(20).std().to_numpy() / s(c).rolling(20).mean().to_numpy()
    bbp = s(bbw).shift(1).rolling(200, min_periods=100).quantile(0.2).to_numpy()
    dd = d.groupby("day").agg(dh=("high", "max"), dlo=("low", "min"))
    pdh = dd.dh.shift(1).reindex(day).to_numpy(); pdl = dd.dlo.shift(1).reindex(day).to_numpy()
    ph, ph2, phi, pl, pl2, pli, pli2 = pivots(h, l, n)
    lo20 = s(l).rolling(20).min().shift(1).to_numpy(); hi20 = s(h).rolling(20).max().shift(1).to_numpy()
    return dict(o=o, h=h, l=l, c=c, v=v, atr=atr, rsi=rsi, vw=vw, sd=sd, rvol=rvol, bbw=bbw, bbp=bbp, pdh=pdh, pdl=pdl, ph=ph, ph2=ph2,
                phi=phi, pl=pl, pl2=pl2, pli=pli, pli2=pli2, lo20=lo20, hi20=hi20, sid=sid, first=first, n=n)


def signals(F):
    """-> list of (bar index, side, engine, stop_ref)."""
    o, h, l, c, atr, n = F["o"], F["h"], F["l"], F["c"], F["atr"], F["n"]
    rng = np.where(h - l > 0, h - l, np.nan); lw = (np.minimum(o, c) - l) / rng; uw = (h - np.maximum(o, c)) / rng; clv = (2 * c - h - l) / rng
    same = np.r_[False, F["sid"][1:] == F["sid"][:-1]]
    out = []
    rsi_at = lambda idx: F["rsi"][idx] if idx >= 0 else np.nan
    seen = set()
    for i in range(1, n):
        if not same[i] or not np.isfinite(atr[i]):
            continue
        for side in (1, -1):
            if side > 0:
                lv = [x for x in (F["pl"][i], F["pdl"][i]) if np.isfinite(x)]
                for L in lv:                                                # R1
                    if l[i] < L < c[i] and lw[i] >= 0.5 and ("R1", side, F["sid"][i], round(L, 6)) not in seen:
                        seen.add(("R1", side, F["sid"][i], round(L, 6))); out.append((i, side, "R1", l[i])); break
                if F["ph"][i] < F["ph2"][i] and F["pl"][i] > F["pl2"][i] and c[i] > F["ph"][i] >= c[i - 1]:      # R2
                    out.append((i, side, "R2", F["pl"][i]))
                if np.isfinite(F["pl"][i]) and l[i] < F["pl"][i] and F["rsi"][i] >= rsi_at(F["pli"][i]) + 3 and clv[i] > 0 and F["rvol"][i] >= 1:
                    out.append((i, side, "R3", l[i]))                    # R3
                if c[i - 1] < F["vw"][i - 1] - 2 * F["sd"][i - 1] and l[i] <= F["vw"][i] - 2 * F["sd"][i] and c[i] > o[i] and lw[i] >= 0.4:
                    out.append((i, side, "R4", min(l[i], l[i - 1])))     # R4
                a, b = F["pli"][i], F["pli2"][i]
                if b >= 0 and abs(F["pl"][i] - F["pl2"][i]) <= 0.3 * atr[i] and a - b >= 5:
                    neck = h[b:a + 1].max()
                    if c[i] > neck >= c[i - 1] and ("R5", side, a) not in seen:
                        seen.add(("R5", side, a)); out.append((i, side, "R5", min(F["pl"][i], F["pl2"][i])))
                for j in range(max(1, i - 3), i):                      # R6
                    if same[j] and c[j] < F["lo20"][j] and c[i] > F["lo20"][j] and c[i - 1] <= F["lo20"][j]:
                        out.append((i, side, "R6", l[j:i + 1].min())); break
                if F["bbw"][i - 1] <= F["bbp"][i - 1] and (h[i] - l[i]) >= 1.2 * atr[i] and (c[i] - o[i]) >= 0.6 * (h[i] - l[i]):
                    out.append((i, side, "R7", l[i]))                    # R7
            else:
                lv = [x for x in (F["ph"][i], F["pdh"][i]) if np.isfinite(x)]
                for L in lv:
                    if h[i] > L > c[i] and uw[i] >= 0.5 and ("R1", side, F["sid"][i], round(L, 6)) not in seen:
                        seen.add(("R1", side, F["sid"][i], round(L, 6))); out.append((i, side, "R1", h[i])); break
                # R2 SELL: rising swing lows (up-structure), last swing high below the previous one (lower high), close breaks the last swing low
                if F["pl"][i] > F["pl2"][i] and F["ph"][i] < F["ph2"][i] and c[i] < F["pl"][i] <= c[i - 1]:
                    out.append((i, side, "R2", F["ph"][i]))
                if np.isfinite(F["ph"][i]) and h[i] > F["ph"][i] and F["rsi"][i] <= (F["rsi"][F["phi"][i]] if F["phi"][i] >= 0 else np.nan) - 3 and clv[i] < 0 and F["rvol"][i] >= 1:
                    out.append((i, side, "R3", h[i]))
                if c[i - 1] > F["vw"][i - 1] + 2 * F["sd"][i - 1] and h[i] >= F["vw"][i] + 2 * F["sd"][i] and c[i] < o[i] and uw[i] >= 0.4:
                    out.append((i, side, "R4", max(h[i], h[i - 1])))
                hi_i = F["phi"][i]
                # double top: last two confirmed swing highs within 0.3 ATR, >= 5 bars apart, close below the neckline
                # (indexes of the previous swing high are tracked through the lows' companion: rebuild from ph2 by search)
                if np.isfinite(F["ph2"][i]) and abs(F["ph"][i] - F["ph2"][i]) <= 0.3 * atr[i] and hi_i >= 0:
                    k0 = max(0, hi_i - 200)
                    cand = np.flatnonzero(h[k0:hi_i - 4] == F["ph2"][i])
                    if len(cand):
                        b = k0 + cand[-1]
                        if hi_i - b >= 5:
                            neck = l[b:hi_i + 1].min()
                            if c[i] < neck <= c[i - 1] and ("R5", side, hi_i) not in seen:
                                seen.add(("R5", side, hi_i)); out.append((i, side, "R5", max(F["ph"][i], F["ph2"][i])))
                for j in range(max(1, i - 3), i):
                    if same[j] and c[j] > F["hi20"][j] and c[i] < F["hi20"][j] and c[i - 1] >= F["hi20"][j]:
                        out.append((i, side, "R6", h[j:i + 1].max())); break
                if F["bbw"][i - 1] <= F["bbp"][i - 1] and (h[i] - l[i]) >= 1.2 * atr[i] and (o[i] - c[i]) >= 0.6 * (h[i] - l[i]):
                    out.append((i, side, "R7", h[i]))
    return out


def outcome(F, d, i, side, ref, buf, costf):
    o, h, l, c, atr = F["o"], F["h"], F["l"], F["c"], F["atr"]
    n = F["n"]; e = i + 1
    if e >= n or F["sid"][e] != F["sid"][i]:
        return None
    z = e
    while z + 1 < n and F["sid"][z + 1] == F["sid"][e]:
        z += 1
    if z - e < 2:
        return None
    a = atr[i]; E = o[e]; st = ref - side * buf * a; R = side * (E - st)
    if not (0.25 * a <= R <= 2.5 * a):
        return None
    cost = costf * E / R
    if cost > 0.30:
        return None
    hh, ll, oo, cc = h[e:z + 1], l[e:z + 1], o[e:z + 1], c[e:z + 1]
    fav = side * ((hh if side > 0 else ll) - E) / R; adv = side * ((ll if side > 0 else hh) - E) / R
    opn = side * (oo - E) / R; cls = side * (cc - E) / R
    m = len(fav)
    # stop first; gap through the stop -> fill at the open
    sh = np.flatnonzero(adv <= -1.0); ts = sh[0] if len(sh) else 10 ** 9
    stop_px = (min(-1.0, opn[ts]) if ts < 10 ** 9 and ts > 0 else -1.0) if ts < 10 ** 9 else np.nan
    r = dict(i=i, side=side, R_atr=R / a, cost_r=cost, buf=buf, stopped=ts < 10 ** 9, stop_bar=ts if ts < 10 ** 9 else np.nan, bars_left=m)
    for k in RRS:
        th = np.flatnonzero(fav >= k); tk = th[0] if len(th) else 10 ** 9
        win = tk < ts
        if win:
            g = max(k, opn[tk]) if tk > 0 else k
        elif ts < 10 ** 9:
            g = stop_px
        else:
            g = float(np.clip(cls[-1], -1, k))
        r[f"hit{k}"] = float(win); r[f"G{k}"] = g; r[f"t{k}"] = tk if win else np.nan
    # trailing: breakeven after +1R, then exit when the bar's adverse extreme gives back 1R from the best favourable extreme so far
    best = 0.0; stop_lvl = -1.0; g = None; xt = m - 1
    for j in range(m):
        if adv[j] <= stop_lvl:
            g = min(stop_lvl, opn[j]) if j > 0 and opn[j] < stop_lvl else stop_lvl; xt = j; break
        best = max(best, fav[j])
        if best >= 1.0:
            stop_lvl = max(stop_lvl, 0.0, best - 1.0)
    r["G_trail"] = g if g is not None else float(cls[-1]); r["x_trail"] = xt
    # partial: half at +1R (stop -> breakeven), other half at +3R
    g1 = None; half = False; lvl = -1.0; xp = m - 1
    for j in range(m):
        if adv[j] <= lvl:
            px = min(lvl, opn[j]) if j > 0 and opn[j] < lvl else lvl
            g1 = (0.5 * 1.0 + 0.5 * px) if half else px; xp = j; break
        if not half and fav[j] >= 1.0:
            half = True; lvl = 0.0
        if half and fav[j] >= 3.0:
            g1 = 0.5 * 1.0 + 0.5 * 3.0; xp = j; break
    r["G_part"] = g1 if g1 is not None else ((0.5 + 0.5 * cls[-1]) if half else float(np.clip(cls[-1], -1, 9))); r["x_part"] = xp
    for hz in HOR:
        w = min(hz, m)
        r[f"mfe{hz}"] = float(fav[:w].max()); r[f"mae{hz}"] = float(adv[:w].min())
    r["mfe_day"] = float(fav.max()); r["close_r"] = float(cls[-1])
    r["late2R"] = float(ts < 10 ** 9 and ts + 1 < m and fav[ts + 1:].max() >= 2.0)
    r["entry"] = E; r["R_pts"] = R
    return r


def run(sym):
    rows = []
    for tf in (3, 5, 15):
        try:
            d = bars(sym, tf)
        except Exception as ex:
            print(sym, tf, "no data", ex); continue
        F = features(d); sig = signals(F); costf = D.cost(sym)
        tt = d.time.to_numpy()
        for (i, side, eng, ref) in sig:
            for b in BUFS:
                r = outcome(F, d, i, side, ref, b, costf)
                if r is None:
                    continue
                r.update(sym=sym, tf=tf, engine=eng, time=tt[i]); rows.append(r)
        print(sym, tf, len(d), "bars", d.time.min(), d.time.max(), len(sig), "signals", flush=True)
    T = pd.DataFrame(rows)
    T.to_parquet(RD / f"sig_{sym}.parquet")
    return T


if __name__ == "__main__":
    for s in sys.argv[1:]:
        run(s)
