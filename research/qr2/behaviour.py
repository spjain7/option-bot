"""QR-002 Phases 3, 5, 7, 9 — market-behaviour setups, MFE/MAE, SELL-side research, qualification.
NOT a brute-force grid: each setup has ONE pre-registered definition (a few have a named second variant), written before any
result was seen. Exits: a small pre-registered set (ATR1 / ATR1.5 stop x 1R / 1.5R / 2R / TIME / TRAIL; 0.5R only as a
diagnostic) — the exit is chosen on TRAIN+VAL by mean R, TEST (2026) is reported, FWD (4-Nov..2-Dec) shown separately.
All history up to 2-Dec-2026 is research-exposed (owner's brief); TEST is untouched by choices in this module.
python -m research.qr2.behaviour run | mfe | sell_bench | qualify"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

from research.qr import data as D, exits as X, ind as I, screen as SC, signals as SG

OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
RES = Path("/home/claude/rd/qr2"); RES.mkdir(parents=True, exist_ok=True)
SYMS = ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]
INTRA_TF, SWING_TF = "15m", ("1h", "4h")
SCHEMES = [f"{s}|{e}" for s in ("ATR1", "ATR1.5") for e in ("1R", "1.5R", "2R", "TIME", "TRAIL")]
DIAG = ["ATR1|0.5R", "ATR1.5|0.5R"]
LEVELS = np.array([0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0])


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _first_per_day(m, day):
    m = pd.Series(m).fillna(False).astype(bool)
    return (m & (m.groupby(pd.Series(day).values).cumsum() == 1)).to_numpy()


def _sofar(x, day, how):
    s = pd.Series(x)
    g = s.groupby(pd.Series(day).values)
    return (g.cummax() if how == "max" else g.cummin()).to_numpy()


def _prev_value_area(f):
    """previous session's POC / VAH / VAL (70 % of volume) from this timeframe's bars, price bins of 0.05 x daily ATR."""
    tp = ((f.high + f.low + f.close) / 3).to_numpy(); v = np.maximum(f.volume.to_numpy(float), 1.0)
    out = {}
    for d, g in f.groupby("day").indices.items():
        a = f.datr.to_numpy()[g[0]]
        if not (a > 0):
            continue
        b = np.floor(tp[g] / (0.05 * a)).astype(np.int64)
        s = pd.Series(v[g]).groupby(b).sum().sort_index()
        poc = s.idxmax(); tot = s.sum(); inc = {poc}; acc = s[poc]
        lo = hi = poc; keys = s.index.to_numpy()
        while acc < 0.7 * tot:
            up = s.get(hi + 1, 0.0) if hi + 1 <= keys.max() else -1; dn = s.get(lo - 1, 0.0) if lo - 1 >= keys.min() else -1
            if up < 0 and dn < 0:
                break
            if up >= dn:
                hi += 1; acc += max(up, 0)
            else:
                lo -= 1; acc += max(dn, 0)
        out[d] = ((poc + 0.5) * 0.05 * a, (hi + 1) * 0.05 * a, lo * 0.05 * a)
    days = sorted(out)
    prev = {days[k]: out[days[k - 1]] for k in range(1, len(days))}
    arr = np.array([prev.get(d, (np.nan, np.nan, np.nan)) for d in f.day])
    return arr[:, 0], arr[:, 1], arr[:, 2]


def _events(f):
    """US releases in IST via the session's New York calendar: NFP = first Friday 08:30 ET, EIA crude = Wednesday 10:30 ET.
    (Holiday shifts are not modelled – a calendar proxy, stated as such.)"""
    days = pd.DatetimeIndex(sorted(f.day.unique()))
    nfp = SG._local_open(days, "America/New_York", 8, 30)
    is_nfp = pd.Series([d.weekday() == 4 and d.day <= 7 for d in days], index=days)
    is_eia = pd.Series([d.weekday() == 2 for d in days], index=days)
    eia = SG._local_open(days, "America/New_York", 10, 30)
    t = f.time
    ev_nfp = (t == pd.to_datetime(f.day.map(nfp))) & f.day.map(is_nfp).astype(bool)
    ev_eia = (t == pd.to_datetime(f.day.map(eia))) & f.day.map(is_eia).astype(bool)
    return ev_nfp.to_numpy(), ev_eia.to_numpy()


# ── setups (pre-registered) ─────────────────────────────────────────────────────────────────────────────────────────
def setups(f):
    """-> list of (name, phase-group, buy_mask, sell_mask)."""
    tf = f.tf.iat[0]; intra = tf in SG.INTRA
    o, h, l, c, v = (f[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    a = f.atr.to_numpy(); day = f.day.to_numpy(); n = len(c)
    rng = h - l; pos = (c - l) / np.where(rng > 0, rng, np.nan)
    e9, e20, e50 = f.e9.to_numpy(), f.e20.to_numpy(), f.e50.to_numpy()
    sh = I.shift
    out = []

    def add(nm, grp, b, s):
        out.append((nm, grp, np.nan_to_num(np.asarray(b, float)).astype(bool), np.nan_to_num(np.asarray(s, float)).astype(bool)))
    hh20, ll20 = sh(I.roll_max(h, 20)), sh(I.roll_min(l, 20))
    # 2 liquidity sweep: wick through the 20-bar extreme, close back inside, close in the far half of the bar
    add("LIQ_SWEEP", "behaviour", (l < ll20) & (c > ll20) & (pos >= 0.5), (h > hh20) & (c < hh20) & (pos <= 0.5))
    # 3 stop-hunt reversal: a bar in the last 3 swept the 20-bar low by >= 0.2 ATR; now close above that bar's high
    hunt_b = (l < ll20 - 0.2 * a); hunt_s = (h > hh20 + 0.2 * a)
    sb = np.zeros(n, bool); ss = np.zeros(n, bool)
    for k in (1, 2, 3):
        sb |= np.nan_to_num(sh(hunt_b.astype(float), k)).astype(bool) & (c > sh(h, k)) & (c > sh(c))
        ss |= np.nan_to_num(sh(hunt_s.astype(float), k)).astype(bool) & (c < sh(l, k)) & (c < sh(c))
    add("STOP_HUNT", "behaviour", sb & ~np.nan_to_num(sh(sb.astype(float))).astype(bool), ss & ~np.nan_to_num(sh(ss.astype(float))).astype(bool))
    # 4 first pullback after a 20-bar breakout (within 10 bars): first touch of EMA9 that closes back in trend direction
    bo_b = c > hh20; bo_s = c < ll20
    fb = np.zeros(n, bool); fs = np.zeros(n, bool)
    lastb = lasts = -999; usedb = useds = True
    for i in range(n):
        if bo_b[i]:
            lastb = i; usedb = False
        if bo_s[i]:
            lasts = i; useds = False
        if not usedb and 0 < i - lastb <= 10 and l[i] <= e9[i] and c[i] > e9[i] and c[i] > o[i]:
            fb[i] = True; usedb = True
        if not useds and 0 < i - lasts <= 10 and h[i] >= e9[i] and c[i] < e9[i] and c[i] < o[i]:
            fs[i] = True; useds = True
    add("FIRST_PULLBACK", "behaviour", fb, fs)
    # 5 second-entry (H2 / L2) in a trend (EMA20 > EMA50): second bar of a pullback that trades above the prior bar's high
    h2 = np.zeros(n, bool); l2 = np.zeros(n, bool); cb = cs = 0; inpb = inps = False
    for i in range(1, n):
        if h[i] < h[i - 1]:
            inpb = True
        if inpb and h[i] > h[i - 1]:
            cb += 1
            if cb == 2 and e20[i] > e50[i] and c[i] > o[i]:
                h2[i] = True
        if i >= 20 and h[i] >= np.max(h[i - 20:i]):
            inpb = False; cb = 0
        if l[i] > l[i - 1]:
            inps = True
        if inps and l[i] < l[i - 1]:
            cs += 1
            if cs == 2 and e20[i] < e50[i] and c[i] < o[i]:
                l2[i] = True
        if i >= 20 and l[i] <= np.min(l[i - 20:i]):
            inps = False; cs = 0
    add("SECOND_ENTRY", "behaviour", h2, l2)
    # 11 volatility regime transition: quiet (ATR in its lowest 20 % of 200 bars) then an expansion bar >= 1.5 ATR
    apct = pd.Series(a).rolling(200, min_periods=100).rank(pct=True).to_numpy()
    exp_ = (rng >= 1.5 * sh(a)) & (sh(apct) <= 0.2)
    add("VOL_TRANSITION", "behaviour", exp_ & (pos >= 0.7), exp_ & (pos <= 0.3))
    # 12 breakout failure: close beyond the 20-bar extreme, then within 3 bars a close back inside -> fade
    lvl_b = np.where(bo_b, hh20, np.nan); lvl_s = np.where(bo_s, ll20, np.nan)
    fail_s = np.zeros(n, bool); fail_b = np.zeros(n, bool)
    for k in (1, 2, 3):
        fail_s |= (c < sh(lvl_b, k)) & ~bo_b
        fail_b |= (c > sh(lvl_s, k)) & ~bo_s
    add("BO_FAIL", "behaviour", fail_b & ~np.nan_to_num(sh(fail_b.astype(float))).astype(bool), fail_s & ~np.nan_to_num(sh(fail_s.astype(float))).astype(bool))
    # 13 trend maturity: EMA20 pullback in a YOUNG trend (EMA20/50 aligned for <= 40 bars) vs a MATURE one (> 120 bars)
    up = e20 > e50; dn = e20 < e50
    age_u = pd.Series(up).groupby((~up).cumsum()).cumsum().to_numpy(); age_d = pd.Series(dn).groupby((~dn).cumsum()).cumsum().to_numpy()
    pbb = up & (l <= e20) & (c > e20) & (c > o); pbs = dn & (h >= e20) & (c < e20) & (c < o)
    add("TREND_YOUNG", "behaviour", pbb & (age_u <= 40), pbs & (age_d <= 40))
    add("TREND_MATURE", "behaviour", pbb & (age_u > 120), pbs & (age_d > 120))
    # ── SELL-side designs (phase 7) – each has a BUY mirror only where it is natural; SELL is the research target
    piv = I.pivots(h, l, 3); sh1, _, sh2, _, sl1, _, sl2, _ = piv
    dtr = f.dtr.to_numpy()
    bear_cont = (dtr == -1) & (sh1 < sh2) & (c < sl1) & ~(sh(c) < sh(sl1))
    bull_cont = (dtr == 1) & (sl1 > sl2) & (c > sh1) & ~(sh(c) > sh(sh1))
    add("P7_BEAR_CONT", "sell", bull_cont, bear_cont)
    above = pd.Series(c > e50).rolling(50).sum().to_numpy()
    engulf_dn = (c < o) & (sh(c) > sh(o)) & (c < sh(o)) & (o > sh(c))
    engulf_up = (c > o) & (sh(c) < sh(o)) & (c > sh(o)) & (o < sh(c))
    below = pd.Series(c < e50).rolling(50).sum().to_numpy()
    add("P7_BULL_CORRECTION", "sell", (dtr == -1) & (below >= 45) & (c > e50) & engulf_up, (dtr == 1) & (above >= 45) & (c < e50) & engulf_dn)
    ret20 = c - sh(c, 20)
    hh15, ll15 = sh(I.roll_max(h, 15)), sh(I.roll_min(l, 15))
    dnv = pd.Series(np.where(c < o, v, 0.0)).rolling(15).sum().to_numpy(); upv = pd.Series(np.where(c > o, v, 0.0)).rolling(15).sum().to_numpy()
    dist = (sh(ret20, 15) >= 4 * a) & ((hh15 - ll15) <= 3 * a) & (dnv > 1.3 * upv) & (c < ll15)
    accu = (sh(ret20, 15) <= -4 * a) & ((hh15 - ll15) <= 3 * a) & (upv > 1.3 * dnv) & (c > hh15)
    add("P7_DISTRIBUTION", "sell", accu, dist)
    r14 = f.rsi.to_numpy()
    over_up = np.nan_to_num(sh(((c > e20 + 2.5 * a) & (r14 > 75)).astype(float))).astype(bool)
    over_dn = np.nan_to_num(sh(((c < e20 - 2.5 * a) & (r14 < 25)).astype(float))).astype(bool)
    add("P7_OVEREXTENDED", "sell", over_dn & (c > sh(h)), over_up & (c < sh(l)))
    key_dn = (h > sh(h)) & (c < sh(l)); key_up = (l < sh(l)) & (c > sh(h))
    add("P7_HV_REVERSAL", "sell", (apct >= 0.8) & key_up, (apct >= 0.8) & key_dn)
    if not intra:
        return out
    # ── intraday-only setups (15-minute candles)
    k = f.k.to_numpy(); dop = f.dopen.to_numpy(); datr = f.datr.to_numpy(); tm = f.tmin.to_numpy()
    pdh, pdl, pdc = f.pdh.to_numpy(), f.pdl.to_numpy(), f.pdc.to_numpy()
    vw = f.vwap.to_numpy()
    dh, dl = _sofar(h, day, "max"), _sofar(l, day, "min")
    # 1 failed auction at the previous day's extreme: broke it in the last 4 bars, now closes back inside with a bar in our favour
    brk_l = pd.Series(l < pdl - 0.05 * datr).rolling(4, min_periods=1).max().shift(1).fillna(0).to_numpy().astype(bool)
    brk_h = pd.Series(h > pdh + 0.05 * datr).rolling(4, min_periods=1).max().shift(1).fillna(0).to_numpy().astype(bool)
    add("FAILED_AUCTION", "behaviour", _first_per_day(brk_l & (c > pdl) & (c > o), day), _first_per_day(brk_h & (c < pdh) & (c < o), day))
    # 6 opening drive: first two 15m bars the same way, >= 0.3 daily ATR from the open, close in the top / bottom quarter
    k1 = k == 1
    drive_b = k1 & (c > o) & (sh(c) > sh(o)) & (c - dop >= 0.3 * datr) & ((c - dl) >= 0.75 * (dh - dl))
    drive_s = k1 & (c < o) & (sh(c) < sh(o)) & (dop - c >= 0.3 * datr) & ((dh - c) >= 0.75 * (dh - dl))
    add("OPEN_DRIVE", "behaviour", drive_b, drive_s)
    # 7 opening rejection: first 30 minutes poke >= 0.1 daily ATR beyond the previous day's extreme and close back inside
    add("OPEN_REJECT", "behaviour", k1 & (dl <= pdl - 0.1 * datr) & (c > pdl) & (c > dop), k1 & (dh >= pdh + 0.1 * datr) & (c < pdh) & (c < dop))
    # 8 trend day at 13:00: >= 0.5 daily ATR from the open, beyond VWAP, close in the outer quarter of a >= 0.7 ATR day range
    at13 = tm + 15 == 13 * 60
    tday_b = at13 & (c - dop >= 0.5 * datr) & (c > vw) & ((c - dl) >= 0.75 * (dh - dl)) & ((dh - dl) >= 0.7 * datr)
    tday_s = at13 & (dop - c >= 0.5 * datr) & (c < vw) & ((dh - c) >= 0.75 * (dh - dl)) & ((dh - dl) >= 0.7 * datr)
    add("TREND_DAY", "behaviour", tday_b, tday_s)
    # 9 range day 13:00-20:00: day range <= 0.6 daily ATR and >= 3 VWAP crosses so far; fade the day's extreme
    cross = (np.sign(c - vw) != np.sign(sh(c) - sh(vw))) & (k > 0)
    ncross = pd.Series(cross.astype(int)).groupby(pd.Series(day).values).cumsum().to_numpy()
    rday = (tm + 15 >= 13 * 60) & (tm + 15 <= 20 * 60) & ((dh - dl) <= 0.6 * datr) & (ncross >= 3)
    add("RANGE_DAY", "behaviour", _first_per_day(rday & (c <= dl + 0.2 * (dh - dl)) & (c > o), day),
        _first_per_day(rday & (c >= dh - 0.2 * (dh - dl)) & (c < o), day))
    # 10 previous-day value area: ACCEPT = opened inside value, two closes beyond VAH (VAL); REJECT = poke beyond and close back
    poc, vah, val = _prev_value_area(f)
    inside_open = (dop > val) & (dop < vah)
    acc_b = inside_open & (c > vah) & (sh(c) > sh(vah)); acc_s = inside_open & (c < val) & (sh(c) < sh(val))
    add("VP_ACCEPT", "behaviour", _first_per_day(acc_b, day), _first_per_day(acc_s, day))
    add("VP_REJECT", "behaviour", _first_per_day(inside_open & (l < val) & (c > val) & (c > o), day),
        _first_per_day(inside_open & (h > vah) & (c < vah) & (c < o), day))
    # 14 gap acceptance / rejection at 09:30 (gap >= 0.3 daily ATR)
    gp = f.gap.to_numpy()
    add("GAP_ACCEPT", "behaviour", k1 & (gp >= 0.3) & (c > dop) & (dl > pdc), k1 & (gp <= -0.3) & (c < dop) & (dh < pdc))
    add("GAP_REJECT", "behaviour", k1 & (gp <= -0.3) & (c > dop + 0.1 * datr) & (c > (dop + pdc) / 2 - 0.5 * (pdc - dop)),
        k1 & (gp >= 0.3) & (c < dop - 0.1 * datr) & (c < (dop + pdc) / 2 + 0.5 * (dop - pdc)))
    # 15 news reaction (NFP / EIA proxies): first 15m reaction >= 1.5 x 15m ATR; second bar continues -> follow, reverses -> fade
    ev_nfp, ev_eia = _events(f)
    for nm, ev in (("NEWS_NFP", ev_nfp), ("NEWS_EIA", ev_eia)):
        e1 = np.nan_to_num(sh(ev.astype(float))).astype(bool)          # this bar is the one after the event bar
        mv = sh(c) - sh(o)
        big = 1.5 * sh(a, 2)                                             # reaction >= 1.5 x the 15m ATR (frequency-calibrated)
        cont_b = e1 & (mv >= big) & (c > o); cont_s = e1 & (mv <= -big) & (c < o)
        rev_b = e1 & (mv <= -big) & (c > sh(o) - 0.5 * (sh(o) - sh(c))) & (c > o)
        rev_s = e1 & (mv >= big) & (c < sh(o) + 0.5 * (sh(c) - sh(o))) & (c < o)
        add(nm + "_CONT", "behaviour", cont_b, cont_s)
        add(nm + "_REV", "behaviour", rev_b, rev_s)
    return out


# ── MFE / MAE (phase 5) ─────────────────────────────────────────────────────────────────────────────────────────────
@njit(cache=True)
def _mfe(o, h, l, c, atr, last, idx, side, kst, levels, H):
    """for each signal bar: entry next open, stop k x ATR. Returns per trade: risk, mfe (R, before stop), mae (R, before stop or
    end), bars to each level (-1 = not before stop / end), stop bar offset (-1), R at close of each horizon 1..H ignoring the stop,
    final R at the last bar ignoring the stop."""
    m = len(idx); nl = len(levels)
    out_m = np.full((m, 4), np.nan); hit = np.full((m, nl), -1); hor = np.full((m, H), np.nan)
    for t in range(m):
        i = idx[t]; L = last[i]
        if L <= i or i + 1 >= len(c):
            continue
        e = o[i + 1]; risk = kst * atr[i]
        if not (risk > 0):
            continue
        stop = e - side * risk
        mfe = 0.0; mae = 0.0; sb = -1
        for j in range(i + 1, L + 1):
            fav = side * ((h[j] if side > 0 else l[j]) - e) / risk
            adv = side * ((l[j] if side > 0 else h[j]) - e) / risk
            if sb < 0:
                if (l[j] <= stop) if side > 0 else (h[j] >= stop):
                    sb = j - i
                    mae = min(mae, -1.0)
                else:
                    mfe = max(mfe, fav); mae = min(mae, adv)
                    for q in range(nl):
                        if hit[t, q] < 0 and fav >= levels[q]:
                            hit[t, q] = j - i
            hh = j - i
            if hh <= H:
                hor[t, hh - 1] = side * (c[j] - e) / risk
        out_m[t, 0] = risk; out_m[t, 1] = mfe; out_m[t, 2] = mae; out_m[t, 3] = side * (c[L] - e) / risk
    return out_m, hit, hor


# ── evaluation ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _trades(mask, R, Xx, split, s):
    idx, rr = X.trades(mask, R[s], Xx[s])
    return idx, rr, split[idx] if len(idx) else np.array([])


def run():
    rows, mfe_rows, trade_rows = [], [], []
    for sym in SYMS:
        for tf in (INTRA_TF,) + SWING_TF:
            f = SG.context(sym, tf)
            f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)      # audit: FWD join artefacts out
            intra = tf in SG.INTRA
            maxh = SC.MAXH.get(tf, 0)
            oc = X.outcomes(f, sym, intra, maxh)
            split = f.split.to_numpy()
            last = X.last_index(f.day.to_numpy(), f.brk.to_numpy(bool), intra, maxh)
            H = 24 if not intra else 40
            reg = _regime(f)
            for nm, grp, bm, smk in setups(f):
                for sd, m in ((1, bm), (-1, smk)):
                    if m.sum() < 15:
                        continue
                    R, Xx = oc[sd]
                    best = None
                    for sch in SCHEMES + DIAG:
                        s = SC.SCH.index(sch)
                        idx, rr, sp = _trades(m, R, Xx, split, s)
                        r = dict(sym=sym, tf=tf, setup=nm, group=grp, side="BUY" if sd > 0 else "SELL", scheme=sch, diag=sch in DIAG,
                                 signals=int(m.sum()))
                        for spn, sel in (("TRAIN", sp == "TRAIN"), ("VAL", sp == "VAL"), ("TRVAL", np.isin(sp, ["TRAIN", "VAL"])),
                                         ("TEST", sp == "TEST"), ("FWD", sp == "FWD")):
                            z = rr[sel] if len(idx) else np.array([])
                            r[f"{spn}_n"] = len(z); r[f"{spn}_win"] = float((z > 0).mean()) if len(z) else np.nan
                            r[f"{spn}_mean"] = float(z.mean()) if len(z) else np.nan
                            r[f"{spn}_pf"] = float(z[z > 0].sum() / -z[z <= 0].sum()) if len(z) and (z <= 0).any() and z[z <= 0].sum() < 0 else np.nan
                        rows.append(r)
                        if sch in SCHEMES and r["TRVAL_n"] >= 30 and (best is None or r["TRVAL_mean"] > best[1]):
                            best = (sch, r["TRVAL_mean"])
                    # trades of the TRAIN+VAL-chosen scheme (for regime / SELL benchmark / ML) and the 0.5R diagnostic
                    for sch in ([best[0]] if best else []) + ["ATR1|1R"]:
                        s = SC.SCH.index(sch)
                        idx, rr, sp = _trades(m, R, Xx, split, s)
                        trade_rows.append(pd.DataFrame(dict(sym=sym, tf=tf, setup=nm, side=sd, scheme=sch, chosen=bool(best and sch == best[0]),
                                                            i=idx, time=f.time.to_numpy()[idx], split=sp, R=rr, regime=reg[idx])))
                    # MFE / MAE with an ATR1 stop on every signal (non-overlapping signals of ATR1|TIME)
                    s = SC.SCH.index("ATR1|TIME")
                    idx, _, sp = _trades(m, R, Xx, split, s)
                    if len(idx) < 15:
                        continue
                    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
                    om, hit, hor = _mfe(o, h, l, c, f.atr.to_numpy(float), last, idx.astype(np.int64), float(sd), 1.0, LEVELS, H)
                    for spn in ("TRVAL", "TEST"):
                        sel = np.isin(sp, ["TRAIN", "VAL"]) if spn == "TRVAL" else sp == "TEST"
                        if sel.sum() < 10:
                            continue
                        mr = dict(sym=sym, tf=tf, setup=nm, side="BUY" if sd > 0 else "SELL", split=spn, n=int(sel.sum()),
                                  mfe_median=float(np.nanmedian(om[sel, 1])), mae_median=float(np.nanmedian(om[sel, 2])))
                        for q, lv in enumerate(LEVELS):
                            hq = hit[sel, q]
                            mr[f"p_{lv:g}R"] = float((hq >= 0).mean()); mr[f"bars_{lv:g}R"] = float(np.median(hq[hq >= 0])) if (hq >= 0).any() else np.nan
                        deep = om[sel, 2] <= -0.5
                        mr["p_recover_1R_after_-0.5R"] = float((hit[sel][deep, 3] >= 0).mean()) if deep.any() else np.nan
                        mr["winners_mae_median"] = float(np.nanmedian(om[sel][hit[sel, 3] >= 0, 2])) if (hit[sel, 3] >= 0).any() else np.nan
                        hm = np.nanmean(hor[sel], 0)
                        mr["best_hold_bars"] = int(np.nanargmax(hm) + 1) if np.isfinite(hm).any() else -1
                        mr["best_hold_meanR"] = float(np.nanmax(hm)) if np.isfinite(hm).any() else np.nan
                        mfe_rows.append(mr)
            print(f"[behaviour] {sym} {tf} done", flush=True)
    A = pd.DataFrame(rows); A.to_csv(OUT / "behaviour_all.csv", index=False)
    M = pd.DataFrame(mfe_rows); M.to_csv(OUT / "mfe_mae.csv", index=False)
    T = pd.concat(trade_rows, ignore_index=True); T.to_parquet(RES / "behaviour_trades.parquet")
    print(len(A), "setup x scheme rows,", len(M), "MFE rows")


def _regime(f):
    ad = f.adx.to_numpy(); dtr = f.dtr.to_numpy(); a = f.atr.to_numpy()
    ar = a / pd.Series(a).rolling(100, min_periods=50).median().to_numpy()
    trend = np.select([(dtr == 1) & (ad >= 25), (dtr == -1) & (ad >= 25), ad < 20], ["bull", "bear", "range"], "weak")
    vol = np.where(ar > 1.2, "hv", np.where(ar < 0.8, "lv", "nv"))
    return np.char.add(np.char.add(trend.astype(str), "_"), vol.astype(str))


# ── chosen-on-TRAIN+VAL leaderboard, regime-matched random benchmark, qualification + cost stress ─────────────────
def leaderboard():
    A = pd.read_csv(OUT / "behaviour_all.csv")
    A = A[~A.diag & (A.TRVAL_n >= 30)]
    ch = A.sort_values("TRVAL_mean", ascending=False).groupby(["sym", "tf", "setup", "side"]).head(1).copy()
    ch.to_csv(OUT / "behaviour_chosen.csv", index=False)
    return ch


def regime_bench(B=300):
    """matched random benchmark: random entries on bars with the SAME regime label mix, same side / scheme / split / count."""
    T = pd.read_parquet(RES / "behaviour_trades.parquet")
    T = T[T.chosen]
    rows = []
    rng = np.random.default_rng(17)
    for (sym, tf), g in T.groupby(["sym", "tf"]):
        f = SG.context(sym, tf)
        f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
        oc = X.outcomes(f, sym, tf in SG.INTRA, SC.MAXH.get(tf, 0))
        reg = _regime(f); split = f.split.to_numpy()
        for (setup, side, sch), t in g.groupby(["setup", "side", "scheme"]):
            t = t[t.split == "TEST"]
            if len(t) < 10:
                continue
            R = oc[side][0][SC.SCH.index(sch)]
            ok = ~np.isnan(R) & (split == "TEST")
            pools = {k: np.flatnonzero(ok & (reg == k)) for k in t.regime.unique()}
            bm = []
            for _ in range(B):
                xs = []
                for k, cnt in t.regime.value_counts().items():
                    p = pools.get(k, [])
                    if len(p):
                        xs.extend(R[rng.choice(p, size=cnt, replace=True)])
                bm.append(np.mean(xs) if xs else np.nan)
            bm = np.array(bm)
            rows.append(dict(sym=sym, tf=tf, setup=setup, side="BUY" if side > 0 else "SELL", scheme=sch, TEST_n=len(t), TEST_mean=t.R.mean(),
                             bench_mean=np.nanmean(bm), bench_p=float((bm >= t.R.mean()).mean())))
    Bm = pd.DataFrame(rows); Bm.to_csv(OUT / "behaviour_regime_bench.csv", index=False)
    print(Bm.sort_values("bench_p").head(20).round(3).to_string())
    return Bm


def sell_regimes():
    """why SELL fails: SELL trades of every chosen setup split by regime (TRAIN+VAL+TEST)."""
    T = pd.read_parquet(RES / "behaviour_trades.parquet")
    T = T[T.chosen]
    T["trend"] = T.regime.str.split("_").str[0]
    g = T.groupby(["side", "trend"]).R.agg(["size", "mean", lambda x: (x > 0).mean()]).rename(columns={"<lambda_0>": "win"})
    g.to_csv(OUT / "sell_vs_buy_by_regime.csv")
    s = T[T.side == -1].groupby(["setup", "trend"]).R.agg(["size", "mean"]).unstack()
    s.to_csv(OUT / "sell_setups_by_regime.csv")
    print(g.round(3).to_string())
    return g


if __name__ == "__main__":
    for p in sys.argv[1:] or ["run", "leaderboard", "regime_bench", "sell_regimes"]:
        globals()[p]()
