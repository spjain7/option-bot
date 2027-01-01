"""SENSEX expiry-day watcher – owner 23-Dec-2026: "for tomorrow scan SENSEX every 5-10 minutes and tell me whether to take PE or
CE; use Angel, get option chain and futures data". Runs ONLY on the dates in WATCH_DAYS (Thu 24-Dec-2026, SENSEX weekly expiry).
INFO ONLY – no orders, no strategy record; a reading of the tape, not a backtested system.

Started in the background by scripts/market_loop.sh (same job, so it re-uses the bot's Angel session file – no second login).
Every 10 minutes 09:25-15:15 IST it reads, from Angel:
  * SENSEX futures (BFO, nearest expiry): today's 5-minute candles -> day open, VWAP, opening range (09:15-09:45), last price;
    60-minute trend (EMA 20/50 on hourly closes, last 20 days); daily ATR(14) and yesterday's high / low (once a day)
  * SENSEX option chain (BFO, today's expiry): ATM +/- 10 strikes CE and PE – OI, OI change, LTP
and sends one short Telegram message: CE side / PE side / WAIT, with the trigger and invalidation level, the strike to look at
and the option-chain walls (highest CE OI = resistance, highest PE OI = support).

Bias score (each +1 for CE / -1 for PE): futures vs day open (>= 0.15 ATR), vs VWAP, 60-min trend, outside the opening range,
OI change (put writing > call writing near ATM = support = CE). >= +3 -> CE side, <= -3 -> PE side, else WAIT.
From 12:15 the 12:15 day-trend rule (backtested on NIFTY/BANKNIFTY, not on SENSEX) is shown when it fires.
After 14:00 on expiry day: no new option BUYS suggested (time decay is fastest) – the message says so.
"""
import json
import os
import signal
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WATCH_DAYS = set(os.getenv("SENSEX_WATCH_DAYS", "2026-12-24").split(","))
# 24-Dec-2026 (owner): "make it along with our other strategy" -> runs every trading day inside the market loop
EVERY_DAY = os.getenv("SX_EVERY_DAY", "1") == "1"
# 23-Dec-2026 (owner): "other all u stop for one day only run sensex" -> on these IST dates the market loop skips every other
# scan (stocks, NIFTY/BANKNIFTY, MCX, open-call tracking) and the levels cards show SENSEX only.
ONLY_DAYS = set(os.getenv("SENSEX_ONLY_DAYS", "2026-12-24").split(","))


def only_today():
    return f"{now_ist():%Y-%m-%d}" in ONLY_DAYS
START, END, EVERY = (9, 25), (15, 15), int(os.getenv("SENSEX_WATCH_EVERY_MIN", "10"))
# 24-Dec-2026 (owner): "add NIFTY BANKNIFTY also in sensex script" -> one process per index, picked by SX_INDEX.
CFG = {"SENSEX": dict(fut_exch="BFO", spot=("BSE", "99919000"), step=100, basis0=200),
       "NIFTY": dict(fut_exch="NFO", spot=("NSE", "99926000"), step=50, basis0=60),
       "BANKNIFTY": dict(fut_exch="NFO", spot=("NSE", "99926009"), step=100, basis0=150),
       # 28-Dec-2026 (owner): "Silver option expiry today – run same way as NIFTY/SENSEX for silver also".
       # MCX options are on the futures (nearest SILVER future), so there is no spot: basis 0. MCX trades till 23:30.
       "SILVER": dict(fut_exch="MCX", spot=None, step=1000, basis0=0, fut_type="FUTCOM", opt_type="OPTFUT",
                      start=(9, 15), new_from=(9, 30), new_until=(20, 0), end=(23, 0))}
# 28-Dec-2026 (owner): "silver and all commodity regular from today onwards"
for _n, _st in (("GOLD", 500), ("CRUDEOIL", 50), ("NATURALGAS", 5), ("COPPER", 10), ("ZINC", 5)):
    CFG[_n] = dict(CFG["SILVER"], step=_st)
NAME = os.getenv("SX_INDEX", "SENSEX").upper()
if NAME not in CFG:                                                      # 28-Dec-2026: any F&O stock (expiry engine)
    CFG[NAME] = dict(fut_exch="NFO", spot=None, step=None, basis0=0, fut_type="FUTSTK", opt_type="OPTSTK")
C = CFG[NAME]
SPOT, STEP = C["spot"], C["step"]
if NAME in ("SENSEX", "NIFTY", "BANKNIFTY") and not os.getenv("SENSEX_WATCH_EVERY_MIN"):
    EVERY = 5                                       # 30-Dec: index calls were late – readings every 5 min, not 10
START, END = C.get("start", START), C.get("end", END)
OPEN_T = C.get("open", (9, 0) if C["fut_exch"] == "MCX" else (9, 15))      # session open (MCX 09:00)
WARN = "ℹ️ Info only – not a trade instruction. Expiry-day options can go to zero; size small, always use a stop."


def now_ist():
    return pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)


def contracts(master, day):
    """nearest SENSEX futures and the option chain of the nearest expiry (>= today) from the Angel scrip master."""
    m = master[(master["name"] == NAME) & (master["exch_seg"] == C["fut_exch"])]
    fut = m[(m.instrumenttype == C.get("fut_type", "FUTIDX")) & (m.expiry_dt >= day)].sort_values("expiry_dt")
    opt = m[(m.instrumenttype == C.get("opt_type", "OPTIDX")) & (m.expiry_dt >= day)].sort_values("expiry_dt")
    if fut.empty or opt.empty:
        return None, None
    e = opt.expiry_dt.iloc[0]
    if C["fut_exch"] == "MCX":                                           # MCX options are on the future that
        after = fut[fut.expiry_dt >= e]                                  # expires after them (NG Jan opt -> NG Jan fut)
        fut = after if len(after) else fut
    ch = opt[opt.expiry_dt == e].copy()
    ch["k"] = ch["strike"] / 100.0                # Angel strikes are in paise
    ch["typ"] = ch["symbol"].str[-2:]
    return fut.iloc[0], ch


def trend60(h1):
    if h1 is None or len(h1) < 50:
        return 0
    c = h1["close"].astype(float)
    e20, e50 = c.ewm(span=20, adjust=False).mean().iloc[-1], c.ewm(span=50, adjust=False).mean().iloc[-1]
    return 1 if (e20 > e50 and c.iloc[-1] > e50) else -1 if (e20 < e50 and c.iloc[-1] < e50) else 0


def synthetic(ch, q, near):
    """underlying of the weekly options = K + CE - PE at the strike nearest `near` (expiry <= 1 day, rates negligible).
    The SENSEX futures traded (monthly) sit ~200 pts above spot, so option strikes must never be picked off the futures."""
    best = None
    for k in sorted(set(ch.k), key=lambda k: abs(k - near))[:3]:
        r = ch[ch.k == k]
        c, p = r[r.typ == "CE"], r[r.typ == "PE"]
        if c.empty or p.empty:
            continue
        cl, pl = (float((q.get(str(x.token)) or {}).get("ltp") or 0) for x in (c.iloc[0], p.iloc[0]))
        if cl > 0 and pl > 0:
            best = k + cl - pl
            break
    return best


def chain_view(ch, q, prev_oi, fut_px):
    """-> dict(atm, ce_wall, pe_wall, pcr, oi_bias, rows) from option quotes {token: quote}."""
    rows = []
    for r in ch.itertuples():
        x = q.get(str(r.token))
        if not x:
            continue
        oi = float(x.get("opnInterest") or 0)
        rows.append(dict(k=r.k, typ=r.typ, oi=oi, d_oi=oi - prev_oi.get(str(r.token), oi), ltp=float(x.get("ltp") or 0),
                         token=str(r.token), symbol=r.symbol))
    if not rows:
        return None
    t = pd.DataFrame(rows)
    ce, pe = t[t.typ == "CE"], t[t.typ == "PE"]
    atm = float(t.k.iloc[(t.k - fut_px).abs().argmin()])
    near = t[(t.k - atm).abs() <= 5 * STEP]                             # +/- 5 strikes
    d_ce, d_pe = near[near.typ == "CE"].d_oi.sum(), near[near.typ == "PE"].d_oi.sum()
    oi_bias = 1 if d_pe > 1.2 * max(d_ce, 1) and d_pe > 0 else -1 if d_ce > 1.2 * max(d_pe, 1) and d_ce > 0 else 0
    up, dn = ce[ce.k >= atm], pe[pe.k <= atm]                          # wall = biggest OI above (CE) / below (PE) price
    up, dn = (up if len(up) else ce), (dn if len(dn) else pe)
    return dict(atm=atm, ce_wall=float(up.loc[up.oi.idxmax(), "k"]) if len(up) else None,
                pe_wall=float(dn.loc[dn.oi.idxmax(), "k"]) if len(dn) else None,
                pcr=round(pe.oi.sum() / max(ce.oi.sum(), 1), 2), d_ce=d_ce, d_pe=d_pe, oi_bias=oi_bias, rows=t)


def option_pick(side, chain, b, now):
    """Buy idea for the CE/PE side: of ATM and the next 2 OTM strikes, the one whose premium gains most if futures reach the
    target. Estimate on expiry day = intrinsic value at the target + part of today's time value still left (rough, not a model).
    -> dict(sym, k, ltp, tgt_fut, stop_fut, prem_tgt, prem_stop, gain) or None."""
    if not chain or side not in ("CE", "PE"):
        return None
    s = 1 if side == "CE" else -1
    atr, px = b["atr"], b["px"]
    wall = chain["ce_wall"] if s > 0 else chain["pe_wall"]
    # 1-Jan-2027 owner: "regular stop loss hit – improve". The 0.2-ATR stop sat inside normal intraday noise: replaying
    # the watcher's price checks on 60 days of 5-min NIFTY/BANKNIFTY/SENSEX, 42 % of calls hit that stop (37 % won);
    # a 0.35-ATR stop with a 0.7-ATR target: 30 % stops, 46 % won, same or better total R. Indices only (tested there).
    wide = NAME in ("NIFTY", "BANKNIFTY", "SENSEX")
    move = (0.7 if wide else 0.4) * atr
    if wall and s * (wall - (px - b.get("basis", 0.0))) >= 0.15 * atr:  # wall is a strike = underlying terms
        move = min(move, s * (wall - (px - b.get("basis", 0.0))))                                # stop the target at the OI wall if it is closer
    tgt, stop = px + s * move, px - s * max((0.35 if wide else 0.2) * atr, STEP / 2)   # futures levels
    bs = b.get("basis", 0.0)                                             # futures - underlying
    t = chain["rows"]; t = t[(t.typ == side) & (t.ltp > 0)]
    best = None
    ks = sorted(set(k for k in t.k if s * (k - chain["atm"]) >= 0), key=lambda k: s * (k - chain["atm"]))[:3]   # ATM + 2 OTM
    for k in ks:
        r = t[t.k == k]
        if r.empty:
            continue
        r = r.iloc[0]; ltp = float(r.ltp)
        intr = max(0.0, s * (px - bs - k)); tv = max(0.0, ltp - intr)
        prem_t = max(0.0, s * (tgt - bs - k)) + tv * 0.5                # assume half the time value is gone by the target
        prem_s = max(0.0, s * (stop - bs - k)) + tv * 0.7
        g = prem_t / ltp - 1 if ltp else 0
        if best is None or g > best["gain"]:
            best = dict(sym=r.symbol, k=k, ltp=ltp, tgt_fut=tgt, stop_fut=stop, prem_tgt=prem_t, prem_stop=prem_s, gain=g)
    return best


def read_bias(c5, h1, atr, pdh, pdl, chain, now, vwap=None, day_open=None, orng=None):
    """-> dict(side, score, parts, levels). vwap / day_open / orng (high, low of 09:15-09:45) from Angel's quote when
    given (exchange VWAP = avgPrice) – then the 5-min bars are only needed for the last price and the call tracking."""
    o = float(day_open or c5.open.iloc[0]); px = float(c5.close.iloc[-1])
    if not vwap:
        v = c5.volume.astype(float).clip(lower=1)
        vwap = float((((c5.high + c5.low + c5.close) / 3) * v).sum() / v.sum())
    if orng:
        orh, orl = orng
    else:
        orr = c5[c5.time < c5.time.iloc[0] + pd.Timedelta(minutes=30)]
        orh, orl = float(orr.high.max()), float(orr.low.min())
    tr = trend60(h1)
    parts = {
        "vs open": 1 if px - o >= 0.15 * atr else -1 if o - px >= 0.15 * atr else 0,
        "vs VWAP": 1 if px > vwap else -1,
        "60m trend": tr,
        "opening range": (1 if px > orh else -1 if px < orl else 0) if now >= c5.time.iloc[0] + pd.Timedelta(minutes=30) else 0,
        "OI change": chain["oi_bias"] if chain else 0,
    }
    sc = sum(parts.values())
    side = "CE" if sc >= 3 else "PE" if sc <= -3 else "WAIT"
    dtc = None
    if now.hour * 60 + now.minute >= 12 * 60 + 15:
        c12 = c5[c5.time + pd.Timedelta(minutes=5) <= now.normalize() + pd.Timedelta(hours=12, minutes=15)]
        if len(c12):
            p12 = float(c12.close.iloc[-1])
            v12 = c12.volume.astype(float).clip(lower=1)
            w12 = float((((c12.high + c12.low + c12.close) / 3) * v12).sum() / v12.sum())
            for s in (1, -1):
                if tr == s and s * (p12 - w12) > 0 and s * (p12 - o) >= 0.3 * atr:
                    dtc = "CE" if s > 0 else "PE"
    return dict(side=side, score=sc, parts=parts, px=px, open=o, vwap=vwap, orh=orh, orl=orl, pdh=pdh, pdl=pdl, atr=atr, dtc=dtc)


def fp(x):
    """price text: 1 decimal under 1,000 (NATURALGAS 260.4, ZINC 285.6), 2 under 10; whole numbers above."""
    a = abs(x)
    return f"{x:,.0f}" if a >= 1000 else f"{x:,.1f}" if a >= 10 else f"{x:,.2f}"


def fk(k):
    """strike text: 260, 262.5, 25,500"""
    return f"{k:,g}" if abs(k) < 1000 else f"{k:,.0f}"


def commentary(b, chain, sp, n):
    """2-3 plain sentences: where price is vs the open / VWAP / first-30-min range, what the trend says, what to wait for."""
    p = sp(b["px"]); o, v = sp(b["open"]), sp(b["vwap"]); hi, lo = sp(b["orh"]), sp(b["orl"])
    pr = b["parts"]; up, dn = max(hi, v), min(lo, v)
    a = f"{NAME.title() if C['fut_exch'] == 'MCX' else NAME} is {n(abs(p - o))} {'above' if p >= o else 'below'} today's open and {'above' if p > v else 'below'} its average price ({n(v)})"
    if p > hi:
        a += ", trading above the first-30-min high"
    elif p < lo:
        a += ", trading below the first-30-min low"
    else:
        a += f", still inside the first-30-min range ({n(lo)}–{n(hi)})"
    t = {1: "The 1-hour trend is up", -1: "The 1-hour trend is down", 0: "The 1-hour trend is flat"}[pr.get("60m trend", 0)]
    if b["side"] == "CE":
        nxt = f"Buyers have the edge – bullish while it holds above {n(v)}."
    elif b["side"] == "PE":
        nxt = f"Sellers have the edge – bearish while it stays below {n(v)}."
    else:
        mixed = "signals are mixed" if any(x > 0 for x in pr.values()) and any(x < 0 for x in pr.values()) else "no clear push either way"
        if p >= up:
            nxt = f"Price is above the CE trigger ({n(up)}) but {mixed} – no call until the checks line up."
        elif p <= dn:
            nxt = f"Price is below the PE trigger ({n(dn)}) but {mixed} – no call until the checks line up."
        else:
            nxt = f"{mixed[0].upper() + mixed[1:]} – wait for a move above {n(up)} (CE) or below {n(dn)} (PE)."
    return f"{a}. {t}. {nxt}"


def message(b, chain, fut_sym, now, last_side, expiry_day=True, first=False, trade=None, why=None, top=None, op=None):
    """Clean, phone-sized card. Option levels are in SPOT (strikes follow spot); futures levels in brackets / own line.
    trade=None: plain view (snapshot). trade=True: a NEW CALL that passed every quality check. trade=False: the side is
    only building (reasons in `why`) – no trade lines. `top`: open-call status lines shown first."""
    bs = b.get("basis", 0.0)
    sp = lambda f: f - bs                                                  # futures level -> spot level
    n = fp
    side, sc = b["side"], b["score"]
    if trade == "hold":
        head = {"CE": "🟢 Market reads CE", "PE": "🔴 Market reads PE", "WAIT": "⏸ Market reads WAIT"}[side] + " · holding the open call"
    elif trade is False and side in ("CE", "PE"):
        head = f"👀 {side} side building – NOT a trade yet"
    elif trade:
        head = {"CE": "🟢 NEW CALL · BUY CE", "PE": "🔴 NEW CALL · BUY PE"}[side]
    else:
        head = {"CE": "🟢 CE side", "PE": "🔴 PE side", "WAIT": "⏸ WAIT – no clear side"}[side]
    chg = f" (was {last_side})" if last_side and last_side != side else ""
    # 30-Dec owner: "too messy, clear message first" – headline, open call, one plain sentence, then the numbers
    L = [f"📊 {NAME} {now:%H:%M}" + (" · expiry today" if expiry_day else "") + f" · score {sc:+d}/5{chg}", head]
    if why:
        L.append("Missing: " + " · ".join(why))
    if top:
        L += [""] + top
    L += ["", "💬 " + commentary(b, chain, sp, n), ""]
    stop_f = b["px"] - max(0.2 * b["atr"], STEP / 2) if side == "CE" else b["px"] + max(0.2 * b["atr"], STEP / 2)
    show = side in ("CE", "PE") and trade not in (False, "hold")
    op = op or (option_pick(side, chain, b, now) if show else None)
    if show and op:
        tag = " 🔥🔥 can double" if op["gain"] >= 1 else " 🔥 40%+" if op["gain"] >= 0.4 else ""
        L += [f"▶ Option: {fk(op['k'])} {side} @ ₹{n(op['ltp'])} → ₹{n(op['prem_tgt'])} ({op['gain']:+.0%}){tag}",
              f"   target spot {n(sp(op['tgt_fut']))} · exit if spot {'<' if side == 'CE' else '>'} {n(sp(op['stop_fut']))} (≈₹{n(op['prem_stop'])})"]
    if show:
        s = 1 if side == "CE" else -1
        L.append(f"▶ Futures: {'BUY' if s > 0 else 'SELL'} {n(b['px'])} · SL {n(stop_f)} · TGT {n(b['px'] + s * 0.4 * b['atr'])}")
    elif trade != "hold":
        up, dn = max(b["orh"], b["vwap"]), min(b["orl"], b["vwap"])
        if C["fut_exch"] == "MCX":
            L += [f"🟢 CE above {n(up)}", f"🔴 PE below {n(dn)}"]
        else:
            L += [f"🟢 CE above spot {n(sp(up))} (fut {n(up)})", f"🔴 PE below spot {n(sp(dn))} (fut {n(dn)})"]
    L += ["", (f"Price {n(b['px'])}" if C["fut_exch"] == "MCX" else f"Spot {n(sp(b['px']))} · Fut {n(b['px'])}")
          + f" · Open {n(sp(b['open']))} · VWAP {n(sp(b['vwap']))}",
          f"First 30 min: {n(sp(b['orl']))}–{n(sp(b['orh']))}"]
    if chain:
        L.append(f"Walls: {fk(chain['ce_wall'])} resistance · {fk(chain['pe_wall'])} support · PCR {chain['pcr']}")
    mark = {1: "✅", -1: "❌", 0: "➖"}
    names = {"vs open": "open", "vs VWAP": "VWAP", "60m trend": "1h trend", "opening range": "range", "OI change": "OI"}
    chk = " ".join(f"{names[k]} {mark[v]}" for k, v in b["parts"].items())
    L.append(f"Checks: {chk}" + (" · OI from next update" if first else ""))
    if b.get("dtc") and NAME in ("NIFTY", "BANKNIFTY"):
        L.append(f"⭐ 12:15 day-trend rule: {b['dtc']} (tested on NIFTY/BANKNIFTY only)")
    if expiry_day and now.hour * 60 + now.minute >= NEW_UNTIL[0] * 60 + NEW_UNTIL[1]:
        L.append(f"⏰ After {NEW_UNTIL[0]:02d}:{NEW_UNTIL[1]:02d} on expiry: no NEW option buys")
    L.append("ℹ️ Info only · always use the stop")
    L = [x for i, x in enumerate(L) if x or (i and L[i - 1])]              # no double blank lines
    return "\n".join(L)


MIN_SCORE, MAX_CALLS, MAX_LOSSES = 4, 3, 2
try:
    import config as _cfg
    HOURLY_ONLY = NAME in set(getattr(_cfg, "WATCH_HOURLY_ONLY", ()))   # owner 28-Dec: hourly card only, no calls
except Exception:
    HOURLY_ONLY = False
NEW_FROM, NEW_UNTIL = C.get("new_from", (9, 45)), C.get("new_until", (14, 0))


def quality(b, chain, und, now, st):
    """Every check must pass before a NEW CALL (owner 23-Dec: 'quality calls, not random calls'). -> list of what is missing."""
    side = b["side"]
    if side not in ("CE", "PE"):
        return ["no side"]
    s = 1 if side == "CE" else -1
    hm = now.hour * 60 + now.minute
    why = []
    if HOURLY_ONLY:
        why.append("hourly updates only – calls switched off for this one")
    if abs(b["score"]) < MIN_SCORE:
        why.append(f"score {b['score']:+d} (needs {'+' if s > 0 else '−'}{MIN_SCORE})")
    if st.get("prev_side") != side:
        why.append("confirmation on the next update")
    if b["parts"].get("vs open") != s:                                   # 24-Dec: BANKNIFTY PE was called ABOVE its open
        why.append(f"price not {'above' if s > 0 else 'below'} today's open")
    if b["parts"].get("OI change") == -s:
        why.append("option writers against it")
    if b["parts"].get("60m trend") == -s:
        why.append("1h trend against it")
    wall = chain and (chain["ce_wall"] if s > 0 else chain["pe_wall"])
    if wall and 0 <= s * (wall - und) < (0.35 if NAME in ("NIFTY", "BANKNIFTY", "SENSEX") else 0.3) * b["atr"]:   # room >= the stop
        why.append(f"{wall:,.0f} wall only {abs(wall - und):,.0f} pts away")
    if hm < NEW_FROM[0] * 60 + NEW_FROM[1]:
        why.append(f"no calls before {NEW_FROM[0]:02d}:{NEW_FROM[1]:02d}")
    if hm >= NEW_UNTIL[0] * 60 + NEW_UNTIL[1]:
        why.append(f"no new calls after {NEW_UNTIL[0]:02d}:{NEW_UNTIL[1]:02d}")
    if st.get("active"):
        why.append("a call is already open")
    if st.get("n", 0) >= MAX_CALLS:
        why.append(f"{MAX_CALLS} calls done today")
    if st.get("losses", 0) >= MAX_LOSSES:
        why.append(f"{MAX_LOSSES} stops hit – done for today")
    return why


def track(st, c5, und, basis, q, now, b):
    """Follow the open call with the spot range of the 5-min bars since the last check (futures bars − basis).
    -> status lines; closes the call on target / stop / 15:15 / a strong opposite signal."""
    c = st.get("active")
    if not c:
        return []
    s = 1 if c["side"] == "CE" else -1
    new = c5[c5.time >= pd.Timestamp(c["checked"])]
    hi = float(new.high.max()) - basis if len(new) else und
    lo = float(new.low.min()) - basis if len(new) else und
    best, worst = (hi, lo) if s > 0 else (lo, hi)
    prem = float((q.get(c["token"]) or {}).get("ltp") or 0)
    pnl = f" → now ₹{fp(prem)} ({prem / c['prem'] - 1:+.0%})" if prem and c["prem"] else ""
    res = None
    if s * (worst - c["stop"]) <= 0:                                       # stop checked first (conservative)
        res = "➖ EXIT AT COST (stop was moved to entry)" if c.get("be") else "❌ STOP HIT"
    elif s * (best - c["tgt"]) >= 0:
        res = "✅ TARGET HIT – book it"
    elif now.hour * 60 + now.minute >= END[0] * 60 + END[1]:
        res = f"⏹ TIME EXIT ({END[0]:02d}:{END[1]:02d})"
    elif b["side"] not in (c["side"], "WAIT") and abs(b["score"]) >= MIN_SCORE:
        res = "⚠️ EXIT – market turned the other way"
    head = f"📍 OPEN {fk(c['k'])} {c['side']} @ ₹{fp(c['prem'])} ({c['time']}){pnl}"
    L = [head, f"   now {fp(und)} · target {fp(c['tgt'])} · stop {fp(c['stop'])}"]
    if res:
        L.insert(0, f"{res} – {fk(c['k'])} {c['side']}")
        st.setdefault("done", []).append(dict(c, result=res, exit_prem=prem, exit_time=f"{now:%H:%M}"))
        if res.startswith("❌"):
            st["losses"] = st.get("losses", 0) + 1
        st["active"] = None
    elif not c.get("be") and s * (best - c["entry"]) >= 0.5 * s * (c["tgt"] - c["entry"]):
        c["be"], c["stop"] = True, c["entry"]
        L.append(f"   🔒 half-way there – stop moved to cost {fp(c['entry'])}; consider booking half")
        c["checked"] = str(now)
    else:
        c["checked"] = str(now)
    return L


# ---- expiry momentum mode (owner 28-Dec-2026: "even a 5-10 point move gives option double – MOMENTUM") ----------------
# On the index's/stock's own expiry day, 13:30-15:10: one quote request a minute (futures + chain). A burst = the last
# 3 minutes moved >= 0.08 x daily ATR AND price broke the previous 15 minutes' high/low. Then: the cheapest out-of-the-
# money option in the burst's direction priced about 0.02-0.10 x ATR (NIFTY ~₹4-20), target 2x, stop -40 %, out after
# 15 min. One at a time, max 4 a day, 10 min pause after each. UNTESTED (no history of expiry-day option ticks).
MOMO_FROM, MOMO_UNTIL, MOMO_MAX = (13, 30), (15, 10), 4


def _late(*_):
    raise TimeoutError("took too long")


def momo_tick(A, fut, ch, mem, st, now, atr, basis):
    ticks = mem.setdefault("ticks", [])
    sub = ch[(ch.k - (mem.get("px", 0) - (basis or 0))).abs() <= 12 * STEP] if mem.get("px") else ch.iloc[0:0]
    q = A.quotes({C["fut_exch"]: [str(fut.token)] + [str(t) for t in sub.token]}) or {}
    fq = q.pop(str(fut.token), None) or {}
    px = float(fq.get("ltp") or 0)
    if not px:
        return
    mem["px"] = px
    ticks.append((now, px)); del ticks[:-30]
    und = px - (basis or 0)
    m = st.setdefault("momo", {"n": 0, "open": None, "pause": None, "done": []})
    o = m.get("open")
    if o:                                                              # follow the open momentum trade
        lp = float((q.get(o["token"]) or {}).get("ltp") or 0)
        res = None
        if lp and lp >= o["tgt"]:
            res = f"✅ MOMENTUM TARGET – {o['k']:,.0f} {o['side']} ₹{o['prem']:,.1f} → ₹{lp:,.1f} ({lp / o['prem'] - 1:+.0%})"
        elif lp and lp <= o["stop"]:
            res = f"❌ MOMENTUM STOP – {o['k']:,.0f} {o['side']} ₹{o['prem']:,.1f} → ₹{lp:,.1f} ({lp / o['prem'] - 1:+.0%})"
        elif now >= pd.Timestamp(o["until"]) or now.hour * 60 + now.minute >= MOMO_UNTIL[0] * 60 + MOMO_UNTIL[1]:
            res = f"⏹ MOMENTUM TIME EXIT – {o['k']:,.0f} {o['side']} ₹{o['prem']:,.1f} → ₹{lp:,.1f}" + (f" ({lp / o['prem'] - 1:+.0%})" if lp else "")
        if res:
            from crude.run import telegram
            telegram(f"⚡ {NAME} {now:%H:%M} · {res}")
            m["done"].append(dict(o, exit=lp, result=res.split(" –")[0], exit_t=f"{now:%H:%M}"))
            m["open"], m["pause"] = None, str(now + pd.Timedelta(minutes=10))
            save_state(st)
        return
    hm = now.hour * 60 + now.minute
    if HOURLY_ONLY or not (MOMO_FROM[0] * 60 + MOMO_FROM[1] <= hm < MOMO_UNTIL[0] * 60 + MOMO_UNTIL[1]) or m["n"] >= MOMO_MAX:
        return
    if m.get("pause") and now < pd.Timestamp(m["pause"]):
        return
    old3 = [p for t, p in ticks if now - t >= pd.Timedelta(minutes=3)]
    prev15 = [p for t, p in ticks if pd.Timedelta(minutes=1) <= now - t <= pd.Timedelta(minutes=16)]
    if not old3 or len(prev15) < 10:
        return
    mv = px - old3[-1]
    side = "CE" if mv >= 0.08 * atr and px > max(prev15) else "PE" if -mv >= 0.08 * atr and px < min(prev15) else None
    if not side:
        return
    s = 1 if side == "CE" else -1
    lo_p, hi_p, mid = 0.02 * atr, 0.10 * atr, 0.05 * atr
    opts = []
    for r in sub[(sub.typ == side) & ((sub.k - und) * s > 0)].itertuples():     # out of the money only
        lp = float((q.get(str(r.token)) or {}).get("ltp") or 0)
        if lo_p <= lp <= hi_p:
            opts.append((abs(lp - mid), r.k, str(r.token), lp))
    if not opts:
        return
    _, k, tok, lp = min(opts)
    m["open"] = dict(side=side, k=k, token=tok, prem=lp, tgt=round(lp * 2, 1), stop=round(lp * 0.6, 1),
                     until=str(now + pd.Timedelta(minutes=15)), t=f"{now:%H:%M}", und=und)
    m["n"] += 1
    from crude.run import telegram
    telegram(f"⚡ {NAME} MOMENTUM {now:%H:%M} · {'🟢 BUY' if s > 0 else '🔴 BUY'} {k:,.0f} {side} @ ₹{lp:,.1f}\n"
             f"{'Up' if s > 0 else 'Down'} burst: {abs(mv):,.0f} pts in 3 min, broke the 15-min {'high' if s > 0 else 'low'} · now {und:,.0f}\n"
             f"🎯 target ₹{lp * 2:,.1f} (2x) · ⛔ stop ₹{lp * 0.6:,.1f} · ⏱ out by {now + pd.Timedelta(minutes=15):%H:%M}\n"
             f"🧪 Experimental (untested) · expiry options can go to zero – tiny size only")
    save_state(st)


def summary(st):
    mo = (st.get("momo") or {}).get("done", [])
    tail = ("\n⚡ Momentum: " + " · ".join(f"{x['t']} {x['k']:,.0f} {x['side']} ₹{x['prem']:,.1f}→₹{x.get('exit') or 0:,.1f}"
                                         for x in mo)) if mo else ""
    return _summary(st) + tail


def _summary(st):
    d = st.get("done", [])
    if not d:
        return f"📋 {NAME} day summary: no call passed the quality checks today – no trade is also a result."
    L = [f"📋 {NAME} day summary: {len(d)} call(s)"]
    for c in d:
        ch = f" ({c['exit_prem'] / c['prem'] - 1:+.0%})" if c.get("exit_prem") and c["prem"] else ""
        L.append(f"• {c['time']} {fk(c['k'])} {c['side']} @ ₹{fp(c['prem'])} → {c['result'].split(' –')[0]}{ch}")
    return "\n".join(L)


STATE_BRANCH = f"{NAME.lower()}-state"


def load_state(day):
    """the day's calls survive the switch between GitHub jobs (~14:30): kept on branch sensex-state (this watcher only)."""
    import subprocess as sp
    try:
        if sp.run(["git", "fetch", "-q", "--depth", "1", "origin", STATE_BRANCH], capture_output=True, timeout=60).returncode == 0:
            st = json.loads(sp.run(["git", "show", "FETCH_HEAD:state.json"], capture_output=True, text=True, timeout=30).stdout)
            if st.get("day") == f"{day:%Y-%m-%d}":
                return st
    except Exception as e:
        print(f"[sensex] state not loaded: {type(e).__name__}")
    return {"day": f"{day:%Y-%m-%d}", "n": 0, "losses": 0, "active": None, "done": []}


def save_state(st):
    import subprocess as sp
    st["owner"], st["saved"] = os.getenv("GITHUB_RUN_ID", "local"), str(now_ist())
    try:
        f = Path(os.getenv("RUNNER_TEMP") or "/tmp") / "sensex_state.json"
        f.write_text(json.dumps(st, default=str))
        env = dict(os.environ, GIT_AUTHOR_NAME="option-bot", GIT_AUTHOR_EMAIL="bot@users.noreply.github.com",
                   GIT_COMMITTER_NAME="option-bot", GIT_COMMITTER_EMAIL="bot@users.noreply.github.com")
        run = lambda *a, **k: sp.run(list(a), capture_output=True, text=True, timeout=60, env=env, **k).stdout.strip()
        blob = run("git", "hash-object", "-w", str(f))
        tree = run("git", "mktree", input=f"100644 blob {blob}\tstate.json\n")
        com = run("git", "commit-tree", tree, "-m", f"sensex state {st.get('day')}")
        if com:
            sp.run(["git", "push", "-q", "-f", "origin", f"{com}:refs/heads/{STATE_BRANCH}"], capture_output=True, timeout=60)
    except Exception as e:
        print(f"[sensex] state not saved: {type(e).__name__}")


def newer_owner(day):
    """30-Dec owner: "add watcher takeover". A newer GitHub run (bigger run id) running this same watcher saves its id as
    the state's owner at start; the older watcher sees that and stops, so a restart never sends every card twice.
    Only a NEWER run wins (24-Dec: exiting on ANY other owner made SENSEX stop after an old job's last save)."""
    import subprocess as sp
    mine = os.getenv("GITHUB_RUN_ID", "")
    if not mine.isdigit():
        return None
    try:
        if sp.run(["git", "fetch", "-q", "--depth", "1", "origin", STATE_BRANCH], capture_output=True, timeout=60).returncode:
            return None
        st = json.loads(sp.run(["git", "show", "FETCH_HEAD:state.json"], capture_output=True, text=True, timeout=30).stdout)
        o = str(st.get("owner", ""))
        return o if st.get("day") == f"{day:%Y-%m-%d}" and o.isdigit() and int(o) > int(mine) else None
    except Exception:
        return None


def loop(once=False):
    """once=True (owner 23-Dec: 'get live actual data from GitHub'): one reading now – after the close it uses the day's
    full session and Angel's closing quotes/OI – sent at once, on any day."""
    day = now_ist().normalize()
    if once:
        while day.weekday() >= 5 or now_ist() < day + pd.Timedelta(hours=9, minutes=20):
            day -= pd.Timedelta(days=1)
            if day.weekday() < 5:
                break
    if not once and f"{day:%Y-%m-%d}" not in WATCH_DAYS and not (EVERY_DAY and day.weekday() < 5):
        print(f"[sensex] {day:%Y-%m-%d} not a watch day ({sorted(WATCH_DAYS)}) – exit"); return
    import angel
    from crude.run import telegram
    A = angel.Angel()
    master = angel.load_master()
    fut, ch = contracts(master, day)
    if fut is None:
        print("[sensex] SENSEX contracts not found in the scrip master – exit"); telegram(f"⚠️ {NAME} watcher: contracts not found – no updates today."); return
    global STEP
    if not STEP:                                                         # stock: strike step from its own chain
        ks = np.array(sorted(set(ch.k)))
        STEP = float(pd.Series(np.diff(ks)).mode().iloc[0]) if len(ks) > 2 else 1.0
        print(f"[sensex] {NAME}: strike step {STEP:g}")
    print(f"[sensex] futures {fut.symbol} · options expiry {ch.expiry_dt.iloc[0]:%d-%b} ({len(ch)} contracts)")
    def hist(iv, days):                                                   # 24-Dec: Angel refused the first request -> retry
        for i in range(4):
            x = A.candles(C["fut_exch"], str(fut.token), iv, day - pd.Timedelta(days=days), day - pd.Timedelta(minutes=1))
            if x is not None and len(x):
                return x
            print(f"[sensex] {iv} history refused (try {i + 1}) – retry in 20 s"); time.sleep(20)
        return None
    dd, h1_hist = hist("ONE_DAY", 45), hist("ONE_HOUR", 30)
    if dd is None or len(dd) < 15:                                      # fall back: daily bars rebuilt from the hourly ones
        if h1_hist is not None and len(h1_hist):
            g = h1_hist.assign(d=pd.to_datetime(h1_hist.time).dt.normalize())
            dd = g.groupby("d").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last")).reset_index()
            print(f"[sensex] daily history rebuilt from hourly bars ({len(dd)} days)")
    if dd is not None and len(dd) >= 5:
        pc = dd.close.shift()
        atr = float(np.maximum(dd.high - dd.low, np.maximum((dd.high - pc).abs(), (dd.low - pc).abs())).tail(14).mean())
        pdh, pdl = float(dd.high.iloc[-1]), float(dd.low.iloc[-1])
    else:                                                                # last resort: typical SENSEX day range ~0.9 %
        atr, pdh, pdl = 750.0, 0.0, 0.0
        print("[sensex] no daily/hourly history – ATR set to 750 pts")
    prev_oi, last_side, sent, basis, mem = {}, None, 0, None, {}
    st = load_state(day) if not once else {}
    if not once:
        save_state(st)                                  # claim the watcher: an older run still going stops at its next reading
    rid = os.getenv("GITHUB_RUN_ID", "local")
    # 24-Dec: no owner check any more – it made the SENSEX watcher exit after the old (cancelled) job's last save.
    # One watcher job at a time is ensured by the workflow, which cancels every other watcher run before it starts.
    spot_q = (A.quotes({SPOT[0]: [SPOT[1]]}) or {}).get(SPOT[1]) or {} if SPOT else {}   # real index price from Angel
    spot_live = float(spot_q.get("ltp") or 0) or None
    while True:
        now = now_ist()
        if once:
            now = min(now, day + pd.Timedelta(hours=15, minutes=30))
        hm = now.hour * 60 + now.minute
        if (hm > END[0] * 60 + END[1] or (hm == END[0] * 60 + END[1] and mem.get("final"))) and not once:
            break
        if not once and hm >= START[0] * 60 + START[1] and now - mem.get("tk", now - pd.Timedelta(hours=1)) >= pd.Timedelta(minutes=4):
            mem["tk"] = now
            nw = newer_owner(day)
            if nw:
                print(f"[sensex] {NAME}: newer watcher run {nw} took over – stopping"); return
        stop_at = os.getenv("SX_STOP_AT")                                   # e.g. "1445": stand-in job hands over
        if stop_at and now.hour * 100 + now.minute >= int(stop_at):
            print(f"[sensex] {NAME}: stop at {stop_at} – handing over"); return
        if hm == END[0] * 60 + END[1]:
            mem["final"] = True
        if hm >= START[0] * 60 + START[1] or once:
            import signal                                                  # 24-Dec: a reading may never hang the watcher
            def _late(*_):
                raise TimeoutError("reading took > 4 min")
            signal.signal(signal.SIGALRM, _late); signal.alarm(240)
            try:
                # 24-Dec: Angel refused ~45 % of candle requests (rate limit) and every refusal cost a whole reading.
                # Now ONE quote request (futures + option chain) carries price, day open/high/low and the exchange VWAP;
                # the 5-min candles are optional – when refused, the bar is built from the quote.
                ref0 = (mem["px"] - (basis if basis is not None else C["basis0"])) if mem.get("px") else None
                toks = [str(fut.token)] + ([str(t) for t in ch[(ch.k - ref0).abs() <= 12 * STEP].token] if ref0 else [])
                q = A.quotes({C["fut_exch"]: toks}) or {}
                fq = q.pop(str(fut.token), None) or {}
                fl = float(fq.get("ltp") or 0)
                if not once and not mem.get("open_ok"):                        # trading holiday: last trade is not today
                    lt = pd.to_datetime(fq.get("exchTradeTime") or fq.get("exchFeedTime"), errors="coerce", dayfirst=True)
                    if pd.notna(lt) and lt.normalize() < day:
                        print(f"[sensex] last trade {lt} – market closed today (holiday) – exit"); return
                    mem["open_ok"] = pd.notna(lt)
                # 29-Dec: candles only every 3rd reading (or until the first success) – the quote carries the rest;
                # cuts the watchers' candle requests by two thirds (Angel's false "access rate" refusals)
                every = int(os.getenv("SX_CANDLE_EVERY", "3"))
                want = mem.get("bars") is None or mem.setdefault("nread", 0) % every == 0
                mem["nread"] = mem.get("nread", 0) + 1
                c5 = A.candles(C["fut_exch"], str(fut.token), "FIVE_MINUTE", day + pd.Timedelta(hours=OPEN_T[0], minutes=OPEN_T[1]), now) if want else None
                c5 = c5[c5.time + pd.Timedelta(minutes=5) <= now] if c5 is not None and len(c5) else None
                if c5 is not None and len(c5) >= 2:
                    mem["bars"] = c5
                elif fl:                                                     # candles refused: bar from the quote
                    bars = mem.get("bars")
                    t0 = now.floor("5min") - pd.Timedelta(minutes=5)
                    if bars is None or not len(bars):
                        bars = pd.DataFrame([dict(time=day + pd.Timedelta(hours=OPEN_T[0], minutes=OPEN_T[1]), open=float(fq.get("open") or fl),
                                                  high=float(fq.get("high") or fl), low=float(fq.get("low") or fl), close=fl, volume=0)])
                    last = float(bars.close.iloc[-1])
                    hi = float(fq.get("high") or fl) if float(fq.get("high") or 0) > float(bars.high.max()) else max(last, fl)
                    lo = float(fq.get("low") or fl) if 0 < float(fq.get("low") or 0) < float(bars.low.min()) else min(last, fl)
                    bars = pd.concat([bars, pd.DataFrame([dict(time=t0, open=last, high=hi, low=lo, close=fl, volume=0)])], ignore_index=True)
                    mem["bars"] = c5 = bars
                    print(f"[sensex] {now:%H:%M} 5-min candles refused – bar built from the quote")
                if c5 is None or not fl and len(c5) < 2:
                    print(f"[sensex] {now:%H:%M} no futures price yet")
                else:
                    if mem.get("h1_at") != now.floor("60min"):                 # hourly bars: one request per hour
                        h1t = A.candles(C["fut_exch"], str(fut.token), "ONE_HOUR", day + pd.Timedelta(hours=OPEN_T[0], minutes=OPEN_T[1]), now)
                        if h1t is not None and len(h1t):
                            mem["h1t"], mem["h1_at"] = h1t, now.floor("60min")
                    h1t = mem.get("h1t")
                    h1 = pd.concat([h1_hist, h1t]) if h1t is not None and h1_hist is not None else h1_hist
                    px = fl or float(c5.close.iloc[-1])
                    if fl:
                        c5 = c5.copy(); c5.loc[c5.index[-1], "close"] = fl
                    mem["px"] = px
                    hm_ = now.hour * 60 + now.minute
                    or_end = day + pd.Timedelta(hours=OPEN_T[0], minutes=OPEN_T[1] + 30)
                    if "orng" not in mem and now >= or_end:                    # opening range: first 30 min
                        b30 = c5[c5.time < or_end]
                        if len(b30) >= 5 and (b30.volume > 0).any():
                            mem["orng"] = (float(b30.high.max()), float(b30.low.min()))
                        elif fq.get("high"):
                            mem["orng"] = (float(fq["high"]), float(fq["low"]))   # approx: day range at first reading
                    ref = px - basis if basis is not None else px - C["basis0"]  # futures sit above spot
                    sub = ch[(ch.k - ref).abs() <= 12 * STEP]               # ATM +/- 12 strikes
                    if not ref0 or not set(map(str, sub.token)) <= set(q):     # first reading / chain moved: fetch it
                        q = A.quotes({C["fut_exch"]: [str(t) for t in sub.token]}) or {}
                    und = synthetic(sub, q, ref) if q and C["fut_exch"] != "MCX" else (px if C["fut_exch"] == "MCX" else None)
                    if once and spot_live:
                        und = spot_live                                       # snapshot: Angel's own index price
                    elif SPOT and C["fut_exch"] != "MCX" and (ch.expiry_dt.iloc[0].normalize() - day).days > 2:
                        # 30-Dec: BANKNIFTY has monthly options only, so K+CE-PE of a contract weeks away is the FORWARD
                        # (~350 pts above spot) – cards, strikes and levels were off. Then use Angel's own index price.
                        sl = float(((A.quotes({SPOT[0]: [SPOT[1]]}) or {}).get(SPOT[1]) or {}).get("ltp") or 0)
                        if sl:
                            und = sl
                    if und:
                        basis = px - und
                    und = und or ref
                    chain = chain_view(sub, q, prev_oi, und) if q else None
                    if q and not prev_oi:                                     # first reading: OI change vs yesterday's close OI
                        chain = chain_view(sub, {k: dict(v, opnInterest=v.get("opnInterest")) for k, v in q.items()},
                                           {k: float(v.get("opnInterest") or 0) - float(v.get("netChangeOpnInterest") or 0)
                                            for k, v in q.items()}, und)
                    if q:
                        prev_oi.update({k: float(v.get("opnInterest") or 0) for k, v in q.items()})
                    b = read_bias(c5, h1, atr, pdh, pdl, chain, now, vwap=float(fq.get("avgPrice") or 0) or None,
                                  day_open=float(fq.get("open") or 0) or None, orng=mem.get("orng"))
                    b["basis"] = px - und
                    exp_day = ch.expiry_dt.iloc[0].normalize() == day
                    trade, top = None, None
                    if once:
                        txt = message(b, chain, fut.symbol, now, last_side, expiry_day=False, first=not sent)
                    else:
                        top = track(st, c5, und, px - und, q or {}, now, b)
                        why = quality(b, chain, und, now, st)
                        op = option_pick(b["side"], chain, b, now) if not why else None
                        if not why and op:
                            st["active"] = dict(side=b["side"], k=op["k"], token=str(sub[(sub.k == op["k"]) & (sub.typ == b["side"])].token.iloc[0]),
                                                prem=op["ltp"], entry=und, tgt=op["tgt_fut"] - (px - und),
                                                stop=op["stop_fut"] - (px - und), time=f"{now:%H:%M}", checked=str(now))
                            st["n"] = st.get("n", 0) + 1
                        elif not why:
                            why = ["no option price"]
                        trade = None if b["side"] == "WAIT" else not why
                        if st.get("active") and why:
                            trade, why = "hold", None                         # a call is open: show its status only
                        txt = message(b, chain, fut.symbol, now, last_side, expiry_day=exp_day, first=not sent,
                                      trade=trade, why=why if (why and b["side"] != "WAIT") else None, top=top, op=op)
                        st["prev_side"] = b["side"]
                        save_state(st)
                    if once:
                        txt = f"🧪 {NAME} SNAPSHOT · Angel data, {day:%d-%b} close\n" + txt
                        print(txt)
                    quiet = not once and not exp_day and os.getenv("SX_QUIET", "1") == "1"
                    event = (not once) and (top or trade is True or b["side"] != last_side or now.minute < 10)
                    if HOURLY_ONLY and not once:                               # one card an hour (first reading of it)
                        hr = f"{now:%Y-%m-%d %H}"
                        ok = telegram("🕐 HOURLY · " + txt) if mem.get("hour_sent") != hr else "hourly-only"
                        mem["hour_sent"] = hr
                    else:
                        ok = telegram(txt) if (not quiet or event or not sent) else "quiet"
                    sent += 1
                    print(f"[sensex] {now:%H:%M} {b['side']} score {b['score']:+d} sent={ok}")
                    last_side = b["side"]
            except Exception as e:                                            # never stop the watcher on one bad reading
                print(f"[sensex] {now:%H:%M} skipped: {type(e).__name__}: {str(e)[:150]}")
            finally:
                signal.alarm(0)
        if once:
            break
        off = int(os.getenv("SX_OFFSET_S", "40"))                         # indices staggered: no Telegram burst
        nxt = (now.floor(f"{EVERY}min") + pd.Timedelta(minutes=EVERY, seconds=off))
        close_t = day + pd.Timedelta(hours=END[0], minutes=END[1], seconds=5)
        if now < close_t < nxt:
            nxt = close_t                                                    # final reading at 15:15: time exit priced
        exp_today = (not once) and ch is not None and ch.expiry_dt.iloc[0].normalize() == day
        while exp_today and now_ist() < nxt - pd.Timedelta(seconds=55) and not HOURLY_ONLY:
            t_ = now_ist()                                                  # expiry momentum: a look every minute
            if MOMO_FROM[0] * 60 + MOMO_FROM[1] - 20 <= t_.hour * 60 + t_.minute < MOMO_UNTIL[0] * 60 + MOMO_UNTIL[1] + 5:
                try:
                    signal.signal(signal.SIGALRM, _late); signal.alarm(50)
                    momo_tick(A, fut, ch, mem, st, t_, atr, basis)
                except Exception as e:
                    print(f"[sensex] {t_:%H:%M} momentum skipped: {type(e).__name__}: {str(e)[:120]}")
                finally:
                    signal.alarm(0)
                time.sleep(max(5, 60 - (now_ist() - t_).total_seconds()))
            else:
                break
        time.sleep(max(20, (nxt - now_ist()).total_seconds()))
    if not once and not st.get("summary_sent") and now_ist().hour * 60 + now_ist().minute >= END[0] * 60 + END[1]:
        c = st.get("active")
        if c:                                                                # still open at the close of the watch
            telegram(f"⏹ TIME EXIT ({END[0]:02d}:{END[1]:02d}) – {NAME} {c['k']:,.0f} {c['side']} – square off now")
            st.setdefault("done", []).append(dict(c, result="⏹ TIME EXIT", exit_prem=None)); st["active"] = None
        print("telegram:", telegram(summary(st))); st["summary_sent"] = True; save_state(st)
    print(f"[sensex] done – {sent} updates sent")


if __name__ == "__main__":
    loop(once="--once" in sys.argv)
