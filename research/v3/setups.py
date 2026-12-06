"""V3 – SETUP-FIRST intraday research (owner 6-Dec-2026: "setup first, scoring second, probability third").

Pipeline per instrument:
  signal bars  NSE 5-minute (from genuine 1-minute futures, 2008/2013 -> Feb-2023), MCX 15-minute (from Angel 3-minute, 2023-26)
  execution    NSE 1-minute, MCX 3-minute (finest genuine data available)
  context      previous-day / previous-week high-low, daily ATR, daily trend (yesterday close vs 20-day mean), session VWAP,
               opening range, time-of-day relative volume, ATR14 of the signal timeframe -- all from completed data only
Setups (signal at a completed signal bar; BUY shown, SELL mirrored):
  SWEEP   price trades below a liquidity level (prev-day low, prev-week low, 30-min opening-range low) and the same bar closes
          back above it; first or second sweep of that level today. Structural stop = sweep low.
  COMPBO  6-bar box no taller than 1.5 ATR with Bollinger width (20) in its lowest 20 % of the last 200 bars, then a close
          above the box. Structural stop = box low (immediate) / retest low (retest entry).
  ORTRAP  after the opening range (NSE 15 and 30 min; MCX 30 min from 09:00 and from 17:00, the European window), a bar trades
          below the range low and closes back inside it -> BUY (the failed break of the high -> SELL). Stop = lowest low since
          the break.
  VWAPPB  trend session (move from the open >= 0.5 daily ATR), close above a rising VWAP, first bar whose low comes back to
          VWAP / EMA20 (within 0.15 ATR) and closes up. Stop = pullback low.
Entries on the execution series, within 15 minutes of the signal bar's close (else no trade):
  IMM  next execution bar's open          CONF  after an execution close beyond the signal bar's high (BUY)
  RET  after price returns to the level (<= level + 0.1 ATR) and an execution bar closes back above it
  MICRO after an execution-bar bullish engulfing
  The stop is the structural extreme so far minus 0.05 ATR; trades with a stop closer than 0.15 ATR or wider than 1.5 ATR
  are rejected (no artificially wide stops), as is any entry with < 10 minutes left in the session.
Outcome on the execution bars to the session close: target k R in {0.25, 0.33, 0.5, 0.75, 1, 1.5, 2} before the stop (stop
first when one bar touches both), MFE / MAE, close-out R, minutes to target, and whether the target was reached AFTER the stop
(loss analysis). Costs: round-trip cost fraction x entry / R, in R.
  python -m research.v3.setups SYM [SYM ...]   -> /home/claude/rd/v3/tr_{SYM}.parquet"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D

RD = Path("/home/claude/rd/v3"); RD.mkdir(parents=True, exist_ok=True)
MCX = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
KS = [0.25, 0.33, 0.5, 0.75, 1.0, 1.5, 2.0]
WIN_MIN = 15
ANG3 = {"GOLD": "GOLD04DEC26FUT", "SILVER": "SILVER04DEC26FUT", "CRUDEOIL": "CRUDEOIL19NOV26FUT", "NATURALGAS": "NATURALGAS24NOV26FUT",
        "COPPER": "COPPER30NOV26FUT", "ZINC": "ZINC30NOV26FUT", "ALUMINIUM": "ALUMINIUM30NOV26FUT"}


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def load_exec(sym):
    if sym in MCX:
        d = pd.read_csv(f"research/data/angel/MCX/{ANG3[sym]}_THREE_MINUTE.csv", parse_dates=["time"])[["time", "open", "high", "low", "close", "volume"]]
        d = d.sort_values("time").drop_duplicates("time"); d = d[d.time.dt.hour >= 9]
        d = D._clean(d); d = D._gap_adjust(d, None, 0.02); step, start = 3, "09:00"
    else:
        s = D.intraday1m(sym); s = s.sort_values("time").drop_duplicates("time")
        t = s.time.dt.strftime("%H:%M"); s = s[(t >= "09:15") & (t < "15:30")]
        d = D._clean(s); d = D._gap_adjust(d, (20, 31), 0.004); step, start = 1, "09:15"
    d = d.reset_index(drop=True); d["day"] = d.time.dt.normalize()
    return d, step, start


def signal_bars(x, tf, start):
    off = pd.Timedelta(hours=int(start[:2]), minutes=int(start[3:]))
    k = x.day + off + ((x.time - x.day - off) // pd.Timedelta(minutes=tf)) * pd.Timedelta(minutes=tf)
    b = x.assign(k=k).groupby("k").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                        volume=("volume", "sum"), day=("day", "first")).reset_index().rename(columns={"k": "time"})
    b["end"] = b.time + pd.Timedelta(minutes=tf)
    return b


def context(b, tf):
    o, h, l, c, v = (b[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    n = len(c); day = b.day.to_numpy(); pc = np.r_[c[0], c[:-1]]
    atr = rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), 14)
    first = np.r_[True, day[1:] != day[:-1]]; sid = np.cumsum(first) - 1; pos = np.arange(n) - np.flatnonzero(first)[sid]
    dd = b.groupby("day").agg(dh=("high", "max"), dl=("low", "min"), do=("open", "first"), dc=("close", "last"))
    X = pd.DataFrame(index=dd.index)
    X["pdh"], X["pdl"], X["pdc"] = dd.dh.shift(1), dd.dl.shift(1), dd.dc.shift(1)
    X["pwh"], X["pwl"] = dd.dh.rolling(5).max().shift(1), dd.dl.rolling(5).min().shift(1)
    X["datr"] = (dd.dh - dd.dl).rolling(14).mean().shift(1)
    m20 = dd.dc.rolling(20).mean().shift(1)
    X["dtrend"] = np.where(m20.isna(), np.nan, (dd.dc.shift(1) > m20).astype(float))
    m = X.reindex(day)
    s = pd.Series
    tp = (h + l + c) / 3
    cv = s(v).groupby(sid).cumsum().to_numpy(); cpv = s(tp * v).groupby(sid).cumsum().to_numpy()
    vwap = np.where(cv > 0, cpv / np.where(cv > 0, cv, 1), c)
    slot = b.time.dt.strftime("%H:%M").to_numpy()
    avg = pd.DataFrame(dict(slot=slot, v=v)).groupby("slot").v.transform(lambda z: z.shift(1).rolling(20, min_periods=5).mean()).to_numpy()
    with np.errstate(all="ignore"):
        rvol = np.where(avg > 0, v / avg, np.nan)
    ema20 = s(c).ewm(span=20, adjust=False).mean().to_numpy()
    sd = s(c).rolling(20).std().to_numpy(); bbw = 4 * sd / s(c).rolling(20).mean().to_numpy()
    bbw_p20 = s(bbw).shift(1).rolling(200, min_periods=100).quantile(0.2).to_numpy()
    C = dict(o=o, h=h, l=l, c=c, v=v, atr=atr, pos=pos, sid=sid, first=first, vwap=vwap, rvol=rvol, ema20=ema20, bbw=bbw, bbw_p20=bbw_p20,
             pdh=m.pdh.to_numpy(), pdl=m.pdl.to_numpy(), pdc=m.pdc.to_numpy(), pwh=m.pwh.to_numpy(), pwl=m.pwl.to_numpy(),
             datr=m.datr.to_numpy(), dtrend=m.dtrend.to_numpy(), sopen=m["do"].to_numpy() if "do" in m else None, tf=tf)
    C["sopen"] = s(o).groupby(sid).transform("first").to_numpy()
    C["run_h"] = s(h).groupby(sid).cummax().to_numpy(); C["run_l"] = s(l).groupby(sid).cummin().to_numpy()
    C["prev_run_h"] = s(C["run_h"]).groupby(sid).shift(1).to_numpy(); C["prev_run_l"] = s(C["run_l"]).groupby(sid).shift(1).to_numpy()
    return C


def opening_range(b, C, minutes, anchor=None):
    """running opening range of `minutes` from the session start (or from clock time `anchor`, e.g. '17:00') -> orh, orl (NaN until complete)."""
    tf = C["tf"]; nb = max(1, minutes // tf)
    hm = b.time.dt.strftime("%H:%M").to_numpy()
    if anchor is None:
        inor = C["pos"] < nb
    else:
        a = pd.Timestamp("2000-01-01 " + anchor); e = (a + pd.Timedelta(minutes=minutes)).strftime("%H:%M")
        inor = (hm >= anchor) & (hm < e)
    s = pd.Series
    orh = s(np.where(inor, C["h"], np.nan)).groupby(C["sid"]).transform("max").to_numpy()
    orl = s(np.where(inor, C["l"], np.nan)).groupby(C["sid"]).transform("min").to_numpy()
    last_in = s(np.where(inor, np.arange(len(hm)), -1)).groupby(C["sid"]).transform("max").to_numpy()
    done = (np.arange(len(hm)) > last_in) & (last_in >= 0)
    return np.where(done, orh, np.nan), np.where(done, orl, np.nan)


def setups(b, C, sym):
    """-> list of dict events (signal bar index, side, setup, level, structural stop, descriptors)."""
    o, h, l, c, atr = C["o"], C["h"], C["l"], C["c"], C["atr"]
    n = len(c); ev = []
    rng = np.where(h - l > 0, h - l, np.nan)
    body = (c - o) / rng; lw = (np.minimum(o, c) - l) / rng; uw = (h - np.maximum(o, c)) / rng
    po, pc = np.r_[np.nan, o[:-1]], np.r_[np.nan, c[:-1]]
    ph, pl = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
    same = np.r_[False, C["sid"][1:] == C["sid"][:-1]]
    bull_eng = same & (c > o) & (pc < po) & (c >= po) & (o <= pc)
    bear_eng = same & (c < o) & (pc > po) & (c <= po) & (o >= pc)
    common = lambda i, side: dict(i=i, side=side, atr=atr[i], rvol=C["rvol"][i], body=body[i], lw=lw[i], uw=uw[i],
                                  engulf=float(bull_eng[i] if side > 0 else bear_eng[i]),
                                  mss=float((c[i] > ph[i]) if side > 0 else (c[i] < pl[i])) if same[i] else 0.0,
                                  vwap_side=float(np.sign(c[i] - C["vwap"][i]) * side), dtrend_al=float((C["dtrend"][i] == 1) == (side > 0)) if np.isfinite(C["dtrend"][i]) else np.nan,
                                  tod=C["pos"][i] * C["tf"], day_rng=(C["run_h"][i] - C["run_l"][i]) / C["datr"][i] if C["datr"][i] > 0 else np.nan,
                                  open_move=side * (c[i] - C["sopen"][i]) / C["datr"][i] if C["datr"][i] > 0 else np.nan,
                                  vwap_dev=side * (c[i] - C["vwap"][i]) / atr[i])
    # ---- SWEEP ----
    or30h, or30l = opening_range(b, C, 30)
    lv_buy = dict(PDL=C["pdl"], PWL=C["pwl"], ORL30=or30l)
    lv_sell = dict(PDH=C["pdh"], PWH=C["pwh"], ORH30=or30h)
    for side, LV in ((1, lv_buy), (-1, lv_sell)):
        for name, L in LV.items():
            if side > 0:
                hit = same & np.isfinite(L) & (l < L) & (c > L)
                depth = (L - l) / atr
            else:
                hit = same & np.isfinite(L) & (h > L) & (c < L)
                depth = (h - L) / atr
            hit &= (depth >= 0.03) & (depth <= 1.5)
            idx = np.flatnonzero(hit)
            if not len(idx):
                continue
            # count of sweeps of this level so far today (1 = first)
            cnt = pd.Series(hit.astype(int)).groupby(C["sid"]).cumsum().to_numpy()
            for i in idx:
                if cnt[i] > 2:
                    continue
                e = common(i, side); e.update(setup="SWEEP", variant=f"{name}#{cnt[i]}", level=L[i], stop_ref=l[i] if side > 0 else h[i], depth=depth[i],
                                             wick_body=(lw[i] if side > 0 else uw[i]) / max(abs(body[i]), 0.05))
                ev.append(e)
    # ---- COMPBO ----
    bh = pd.Series(h).rolling(6).max().shift(1).to_numpy(); bl = pd.Series(l).rolling(6).min().shift(1).to_numpy()
    sid6 = pd.Series(C["sid"]).shift(6).to_numpy() == C["sid"]
    comp = sid6 & ((bh - bl) <= 1.5 * np.r_[np.nan, atr[:-1]]) & (np.r_[np.nan, C["bbw"][:-1]] <= np.r_[np.nan, C["bbw_p20"][:-1]])
    vbox = pd.Series(C["v"]).rolling(6).mean().shift(1).to_numpy(); vprev = pd.Series(C["v"]).rolling(20).mean().shift(7).to_numpy()
    for side in (1, -1):
        brk = comp & ((c > bh) if side > 0 else (c < bl))
        for i in np.flatnonzero(brk):
            e = common(i, side)
            e.update(setup="COMPBO", variant="box6", level=bh[i] if side > 0 else bl[i], stop_ref=bl[i] if side > 0 else bh[i],
                     box=(bh[i] - bl[i]) / atr[i], body_dir=side * body[i], vol_decline=vbox[i] / vprev[i] if vprev[i] > 0 else np.nan)
            ev.append(e)
    # ---- ORTRAP ----
    ors = [("OR15", opening_range(b, C, 15)), ("OR30", (or30h, or30l))] if sym not in MCX else \
          [("OR30", (or30h, or30l)), ("EU30", opening_range(b, C, 30, "17:00"))]
    for name, (orh, orl) in ors:
        for side in (1, -1):
            if side > 0:                           # failed break of the low -> BUY
                br = same & np.isfinite(orl) & (l < orl) & (c > orl)
                ext = pd.Series(np.where(np.isfinite(orl), l, np.nan)).groupby(C["sid"]).cummin().to_numpy()
                lvl = orl
            else:
                br = same & np.isfinite(orh) & (h > orh) & (c < orh)
                ext = pd.Series(np.where(np.isfinite(orh), h, np.nan)).groupby(C["sid"]).cummax().to_numpy()
                lvl = orh
            cnt = pd.Series(br.astype(int)).groupby(C["sid"]).cumsum().to_numpy()
            gap = (C["sopen"] - C["pdc"]) / C["datr"]
            for i in np.flatnonzero(br):
                if cnt[i] > 2:
                    continue
                e = common(i, side)
                e.update(setup="ORTRAP", variant=f"{name}#{cnt[i]}", level=lvl[i], stop_ref=ext[i], or_w=(orh[i] - orl[i]) / atr[i],
                         or_mid=(orh[i] + orl[i]) / 2, gap=side * gap[i] if np.isfinite(gap[i]) else np.nan)
                ev.append(e)
    # ---- VWAPPB ----
    vw = C["vwap"]; vsl = vw - pd.Series(vw).groupby(C["sid"]).shift(6).to_numpy()
    for side in (1, -1):
        imp = side * (pd.Series(C["c"]).groupby(C["sid"]).cummax().to_numpy() if side > 0 else pd.Series(C["c"]).groupby(C["sid"]).cummin().to_numpy()) \
            - side * C["sopen"]
        trend = (imp >= 0.5 * C["datr"]) & (side * (c - vw) > 0) & (side * vsl > 0)
        ref = np.maximum(vw, C["ema20"]) if side > 0 else np.minimum(vw, C["ema20"])
        touch = (l <= ref + 0.15 * atr) & (l >= vw - 0.3 * atr) if side > 0 else (h >= ref - 0.15 * atr) & (h <= vw + 0.3 * atr)
        pb = same & trend & touch & ((c > o) if side > 0 else (c < o))
        cnt = pd.Series(pb.astype(int)).groupby(C["sid"]).cumsum().to_numpy()
        for i in np.flatnonzero(pb):
            if cnt[i] > 3:
                continue
            e = common(i, side); e.update(setup="VWAPPB", variant=f"pb#{cnt[i]}", level=vw[i], stop_ref=l[i] if side > 0 else h[i], imp=imp[i] / C["datr"][i])
            ev.append(e)
    return ev


def simulate(x, step, b, ev, costf):
    t = x.time.to_numpy(); o, h, l, c = (x[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    day = x.day.to_numpy(); n = len(t)
    last = pd.Series(np.arange(n)).groupby(day).transform("max").to_numpy()
    ends = b.end.to_numpy(); bh, bl = b.high.to_numpy(), b.low.to_numpy()
    win = max(1, WIN_MIN // step); left = max(1, 10 // step)
    out = []
    for e in ev:
        i = e["i"]; s = e["side"]; a = e["atr"]
        j0 = np.searchsorted(t, ends[i])
        if j0 >= n or day[j0] != b.day.iloc[i] or not np.isfinite(a) or a <= 0:
            continue
        z = last[j0]; jw = min(z, j0 + win - 1)
        L = e["level"]; buf = 0.05 * a
        ext = e["stop_ref"]
        modes = {}
        modes["IMM"] = j0
        sig_x = bh[i] if s > 0 else bl[i]
        k = next((j for j in range(j0, jw + 1) if s * (c[j] - sig_x) > 0), None)
        if k is not None:
            modes["CONF"] = k + 1
        touched = False
        for j in range(j0, jw + 1):
            if not touched and ((l[j] <= L + 0.1 * a) if s > 0 else (h[j] >= L - 0.1 * a)):
                touched = True
            if touched and s * (c[j] - L) > 0 and s * (c[j] - o[j]) > 0:
                modes["RET"] = j + 1; break
        for j in range(max(j0, 1), jw + 1):
            if day[j - 1] == day[j] and ((c[j] > o[j] and c[j - 1] < o[j - 1] and c[j] >= o[j - 1] and o[j] <= c[j - 1]) if s > 0 else
                                         (c[j] < o[j] and c[j - 1] > o[j - 1] and c[j] <= o[j - 1] and o[j] >= c[j - 1])):
                modes["MICRO"] = j + 1; break
        for mode, en in modes.items():
            if en > z - left or en >= n:
                continue
            E = o[en]
            lo_since = (l[j0:en].min() if en > j0 else E) if s > 0 else (h[j0:en].max() if en > j0 else E)
            st = (min(ext, lo_since) - buf) if s > 0 else (max(ext, lo_since) + buf)
            R = s * (E - st)
            if not (0.15 * a <= R <= 1.5 * a):
                continue
            fav = s * ((h if s > 0 else l)[en:z + 1] - E) / R
            adv = s * ((l if s > 0 else h)[en:z + 1] - E) / R
            sh = np.flatnonzero(adv <= -1.0); ts = sh[0] if len(sh) else 10 ** 9
            r = dict(e, mode=mode, entry=E, R=R, R_atr=R / a, cost_r=costf * E / R, entry_time=t[en], mins_left=(z - en) * step,
                     mfe=float(fav.max()), mae=float(adv.min()), close_r=float(s * (c[z] - E) / R), stopped=ts < 10 ** 9,
                     stop_min=(ts * step) if ts < 10 ** 9 else np.nan, delay_min=(en - j0) * step)
            for kk in KS:
                th = np.flatnonzero(fav >= kk); tk = th[0] if len(th) else 10 ** 9
                r[f"hit{kk}"] = float(tk < ts)
                r[f"after{kk}"] = float(ts < 10 ** 9 and tk > ts and (fav[ts + 1:].max() if ts + 1 < len(fav) else -9) >= kk)
            out.append(r)
    return out


def run_sym(sym):
    x, step, start = load_exec(sym)
    tf = 15 if sym in MCX else 5
    b = signal_bars(x, tf, start)
    C = context(b, tf)
    ev = setups(b, C, sym)
    tr = simulate(x, step, b, ev, D.cost(sym))
    T = pd.DataFrame(tr)
    if T.empty:
        print(sym, "no trades"); return T
    T["sym"] = sym; T["sig_time"] = b.time.to_numpy()[T.i.to_numpy()]; T["day"] = b.day.to_numpy()[T.i.to_numpy()]
    T.drop(columns=["i"]).to_parquet(RD / f"tr_{sym.replace('&', '_')}.parquet")
    print(sym, len(x), "bars", len(ev), "setups", len(T), "trades", T.sig_time.min(), T.sig_time.max(), flush=True)
    return T


if __name__ == "__main__":
    for s in sys.argv[1:]:
        run_sym(s)
