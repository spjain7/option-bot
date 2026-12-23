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
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WATCH_DAYS = set(os.getenv("SENSEX_WATCH_DAYS", "2026-12-24").split(","))
# 23-Dec-2026 (owner): "other all u stop for one day only run sensex" -> on these IST dates the market loop skips every other
# scan (stocks, NIFTY/BANKNIFTY, MCX, open-call tracking) and the levels cards show SENSEX only.
ONLY_DAYS = set(os.getenv("SENSEX_ONLY_DAYS", "2026-12-24").split(","))


def only_today():
    return f"{now_ist():%Y-%m-%d}" in ONLY_DAYS
START, END, EVERY = (9, 25), (15, 15), int(os.getenv("SENSEX_WATCH_EVERY_MIN", "10"))
SPOT = ("BSE", "99919000")                     # S&P BSE SENSEX index token on Angel
WARN = "ℹ️ Info only – not a trade instruction. Expiry-day options can go to zero; size small, always use a stop."


def now_ist():
    return pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)


def contracts(master, day):
    """nearest SENSEX futures and the option chain of the nearest expiry (>= today) from the Angel scrip master."""
    m = master[(master["name"] == "SENSEX") & (master["exch_seg"] == "BFO")]
    fut = m[(m.instrumenttype == "FUTIDX") & (m.expiry_dt >= day)].sort_values("expiry_dt")
    opt = m[(m.instrumenttype == "OPTIDX") & (m.expiry_dt >= day)].sort_values("expiry_dt")
    if fut.empty or opt.empty:
        return None, None
    e = opt.expiry_dt.iloc[0]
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
    near = t[(t.k - atm).abs() <= 500]                                  # +/- 5 strikes of 100 points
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
    move = 0.4 * atr
    if wall and s * (wall - (px - b.get("basis", 0.0))) >= 0.15 * atr:  # wall is a strike = underlying terms
        move = min(move, s * (wall - (px - b.get("basis", 0.0))))                                # stop the target at the OI wall if it is closer
    tgt, stop = px + s * move, px - s * max(0.2 * atr, 50)              # futures levels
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


def read_bias(c5, h1, atr, pdh, pdl, chain, now):
    """-> dict(side, score, parts, levels)."""
    o = float(c5.open.iloc[0]); px = float(c5.close.iloc[-1])
    v = c5.volume.astype(float).clip(lower=1)
    vwap = float((((c5.high + c5.low + c5.close) / 3) * v).sum() / v.sum())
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


def message(b, chain, fut_sym, now, last_side):
    hm = now.strftime("%H:%M")
    late = now.hour * 60 + now.minute >= 14 * 60
    head = {"CE": "🟢 CE side", "PE": "🔴 PE side", "WAIT": "⏸ WAIT – no clear side"}[b["side"]]
    if last_side and last_side != b["side"]:
        head += f"  (changed from {last_side})"
    L = [f"📊 SENSEX {hm} · {head}",
         f"Spot≈{b['px'] - b.get('basis', 0):,.0f} (fut − {b.get('basis', 0):,.0f}) · Fut {b['px']:,.0f} · open {b['open']:,.0f} · VWAP {b['vwap']:,.0f} · ORH/ORL {b['orh']:,.0f}/{b['orl']:,.0f}"]
    if chain:
        L.append(f"Chain: CE wall {chain['ce_wall']:,.0f} (resistance) · PE wall {chain['pe_wall']:,.0f} (support) · PCR {chain['pcr']}"
                 f" · new OI near ATM: PE {chain['d_pe']:+,.0f} / CE {chain['d_ce']:+,.0f}")
    sig = " ".join(f"{k} {'+' if v > 0 else '−' if v < 0 else '0'}" for k, v in b["parts"].items())
    L.append(f"Score {b['score']:+d} ({sig})")
    stop_pts = max(0.25 * b["atr"], 60)
    if b["side"] == "CE":
        L.append(f"Plan: CE {chain['atm']:,.0f} while fut holds above {max(b['vwap'], b['px'] - stop_pts):,.0f}; "
                 f"next resistance {chain['ce_wall']:,.0f}" if chain else "Plan: CE side")
    elif b["side"] == "PE":
        L.append(f"Plan: PE {chain['atm']:,.0f} while fut stays below {min(b['vwap'], b['px'] + stop_pts):,.0f}; "
                 f"next support {chain['pe_wall']:,.0f}" if chain else "Plan: PE side")
    else:
        L.append(f"Plan: wait – CE above {max(b['orh'], b['vwap']):,.0f}, PE below {min(b['orl'], b['vwap']):,.0f}")
    stop_f = b["px"] - max(0.2 * b["atr"], 50) if b["side"] == "CE" else b["px"] + max(0.2 * b["atr"], 50)
    if b["side"] in ("CE", "PE"):
        bs, s = ("BUY", 1) if b["side"] == "CE" else ("SELL", -1)
        tgt_f = b["px"] + s * 0.4 * b["atr"]
        L.append(f"Futures: {bs} ~{b['px']:,.0f} · stop {stop_f:,.0f} · target {tgt_f:,.0f}")
    op = option_pick(b["side"], chain, b, now)
    if op:
        tag = "🔥🔥 CAN DOUBLE" if op["gain"] >= 1 else "🔥 40-50%+ potential" if op["gain"] >= 0.4 else "normal potential"
        L.append(f"Option: BUY {op['k']:,.0f} {b['side']} @ ~₹{op['ltp']:,.0f} → ₹{op['prem_tgt']:,.0f} if fut reaches "
                 f"{op['tgt_fut']:,.0f} ({op['gain']:+.0%}, {tag}) · exit if fut {'<' if b['side'] == 'CE' else '>'} "
                 f"{op['stop_fut']:,.0f} (≈₹{op['prem_stop']:,.0f})")
        b["_op"] = op
    if b.get("dtc"):
        L.append(f"⭐ 12:15 day-trend rule says {b['dtc']} (backtested on NIFTY/BANKNIFTY, not on SENSEX)")
    if late:
        L.append("⏰ After 14:00 on expiry: avoid NEW option buys (fast time decay) – manage existing ones only.")
    L.append(f"{fut_sym} · {WARN}")
    return "\n".join(L)


def loop(once=False):
    """once=True (owner 23-Dec: 'get live actual data from GitHub'): one reading now – after the close it uses the day's
    full session and Angel's closing quotes/OI – sent at once, on any day."""
    day = now_ist().normalize()
    if once:
        while day.weekday() >= 5 or now_ist() < day + pd.Timedelta(hours=9, minutes=20):
            day -= pd.Timedelta(days=1)
            if day.weekday() < 5:
                break
    if not once and f"{day:%Y-%m-%d}" not in WATCH_DAYS:
        print(f"[sensex] {day:%Y-%m-%d} not a watch day ({sorted(WATCH_DAYS)}) – exit"); return
    import angel
    from crude.run import telegram
    A = angel.Angel()
    master = angel.load_master()
    fut, ch = contracts(master, day)
    if fut is None:
        print("[sensex] SENSEX contracts not found in the scrip master – exit"); telegram("⚠️ SENSEX watcher: contracts not found – no updates today."); return
    print(f"[sensex] futures {fut.symbol} · options expiry {ch.expiry_dt.iloc[0]:%d-%b} ({len(ch)} contracts)")
    dd = A.candles("BFO", str(fut.token), "ONE_DAY", day - pd.Timedelta(days=45), day - pd.Timedelta(minutes=1))
    h1_hist = A.candles("BFO", str(fut.token), "ONE_HOUR", day - pd.Timedelta(days=30), day - pd.Timedelta(minutes=1))
    if dd is None or len(dd) < 15:
        telegram("⚠️ SENSEX watcher: no daily futures history from Angel – no updates today."); return
    pc = dd.close.shift()
    atr = float(np.maximum(dd.high - dd.low, np.maximum((dd.high - pc).abs(), (dd.low - pc).abs())).tail(14).mean())
    pdh, pdl = float(dd.high.iloc[-1]), float(dd.low.iloc[-1])
    prev_oi, last_side, sent, basis = {}, None, 0, None
    spot_q = A.quotes({"BSE": [SPOT[1]]}).get(SPOT[1]) or {}                # real SENSEX index from Angel
    spot_live = float(spot_q.get("ltp") or 0) or None
    while True:
        now = now_ist()
        if once:
            now = min(now, day + pd.Timedelta(hours=15, minutes=30))
        hm = now.hour * 60 + now.minute
        if hm > END[0] * 60 + END[1] and not once:
            break
        if hm >= START[0] * 60 + START[1] or once:
            try:
                c5 = A.candles("BFO", str(fut.token), "FIVE_MINUTE", day + pd.Timedelta(hours=9, minutes=15), now)
                c5 = c5[c5.time + pd.Timedelta(minutes=5) <= now] if c5 is not None else None
                if c5 is None or len(c5) < 2:
                    print(f"[sensex] {now:%H:%M} no 5-min futures candles yet")
                else:
                    h1t = A.candles("BFO", str(fut.token), "ONE_HOUR", day + pd.Timedelta(hours=9, minutes=15), now)
                    h1 = pd.concat([h1_hist, h1t]) if h1t is not None and h1_hist is not None else h1_hist
                    px = float(c5.close.iloc[-1])
                    ref = px - basis if basis is not None else px - 200          # futures (monthly) ~200 above spot
                    sub = ch[(ch.k - ref).abs() <= 1200]                    # ATM +/- 12 strikes
                    q = A.quotes({"BFO": [str(t) for t in sub.token]})
                    und = synthetic(sub, q, ref) if q else None
                    if once and spot_live:
                        und = spot_live                                       # snapshot: Angel's own index price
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
                    b = read_bias(c5, h1, atr, pdh, pdl, chain, now)
                    b["basis"] = px - und
                    txt = message(b, chain, fut.symbol, now, last_side)
                    if once:
                        txt = (f"🧪 SENSEX SNAPSHOT – Angel data of {day:%d-%b} close (live feed)\n" + txt
                               + (f"\nAngel SENSEX index {spot_live:,.2f}" if spot_live else ""))
                        print(txt)
                    ok = telegram(txt); sent += 1
                    print(f"[sensex] {now:%H:%M} {b['side']} score {b['score']:+d} sent={ok}")
                    last_side = b["side"]
            except Exception as e:                                            # never stop the watcher on one bad reading
                print(f"[sensex] {now:%H:%M} skipped: {type(e).__name__}: {str(e)[:150]}")
        if once:
            break
        nxt = (now.floor(f"{EVERY}min") + pd.Timedelta(minutes=EVERY, seconds=40))
        time.sleep(max(20, (nxt - now_ist()).total_seconds()))
    print(f"[sensex] done – {sent} updates sent")


if __name__ == "__main__":
    loop(once="--once" in sys.argv)
