"""Stock-option expiry momentum scanner (owner 28-Dec-2026: "even a 5-10 point move gives the option double – I mean
STOCK options"). INFO ONLY – no orders. EXPERIMENTAL / UNTESTED: there is no history of expiry-day option ticks to test on.

Runs only on a monthly stock-expiry day (the nearest FUTSTK in Angel's scrip master expires today), 09:30-15:10 IST
(prices from 09:15; before 10:00 a burst must be >= 0.6 %).
Every minute: ONE Angel quote request per 50 stocks for the futures that expire today (~5 requests for ~218 stocks).
A burst = the stock moved >= 0.4 % in the last 3 minutes, broke its previous 15-minute high/low, and is >= 0.5 % from
today's open in the same direction. Then one more request for that stock's options expiring today: the cheapest
OUT-OF-THE-MONEY option in the burst direction priced 0.3-1.0 % of the stock price (e.g. ₹3-10 on a ₹1,000 stock),
target 2x, stop -40 %, out after 15 min. Limits: 3 open at a time, 1 per stock, 10 alerts a day, 20 min pause per stock.
State on branch stkmomo-state, so open alerts survive the job switch at 14:50.
"""
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SX_INDEX", "STKMOMO")          # re-use the watcher's state saving (branch stkmomo-state)
from alerts import sensex_watch as W                   # noqa: E402

W.STATE_BRANCH = "stkmomo-state"
START, END, NEW_UNTIL = (9, 30), (15, 15), (15, 10)       # owner 28-Dec: from the open (prices collected from 09:15)
EARLY_UNTIL, MOVE3_EARLY = (10, 0), 0.006                  # 09:30-10:00: opening whipsaw -> needs a bigger burst (0.6 %)
MOVE3, FROM_OPEN, BAND = 0.004, 0.005, (0.003, 0.010)
MAX_OPEN, MAX_DAY, PAUSE_MIN, HOLD_MIN = 3, 10, 20, 15


def now_ist():
    return W.now_ist()


def burst(ticks, px, op, now):
    """-> +1 / -1 / 0 from this stock's 1-minute prices [(time, price)]."""
    old3 = [p for t, p in ticks if now - t >= pd.Timedelta(minutes=3)]
    prev15 = [p for t, p in ticks if pd.Timedelta(minutes=1) <= now - t <= pd.Timedelta(minutes=16)]
    if not old3 or len(prev15) < 10 or not op:
        return 0
    mv = px / old3[-1] - 1
    need = MOVE3_EARLY if now.hour * 60 + now.minute < EARLY_UNTIL[0] * 60 + EARLY_UNTIL[1] else MOVE3
    if mv >= need and px > max(prev15) and px / op - 1 >= FROM_OPEN:
        return 1
    if -mv >= need and px < min(prev15) and 1 - px / op >= FROM_OPEN:
        return -1
    return 0


def pick(opts, px, side):
    """opts: [(strike, token, ltp)] of one type -> cheapest OTM in the premium band nearest its middle, or None."""
    s = 1 if side == "CE" else -1
    lo, hi, mid = BAND[0] * px, BAND[1] * px, (BAND[0] + BAND[1]) / 2 * px
    ok = [(abs(lp - mid), k, tok, lp) for k, tok, lp in opts if (k - px) * s > 0 and lo <= lp <= hi]
    return min(ok)[1:] if ok else None


def run():
    import angel
    from crude.run import telegram
    day = now_ist().normalize()
    master = angel.load_master()
    m = master[(master.exch_seg == "NFO")]
    fut = m[(m.instrumenttype == "FUTSTK") & (m.expiry_dt.dt.normalize() == day)]
    if fut.empty:
        print("[stkmomo] not a stock-expiry day – exit"); return
    opt = m[(m.instrumenttype == "OPTSTK") & (m.expiry_dt.dt.normalize() == day)].copy()
    opt["k"] = opt.strike.astype(float) / 100.0
    opt["typ"] = opt.symbol.str[-2:]
    fut = fut.drop_duplicates("name")
    names = dict(zip(fut.token.astype(str), fut.name))
    print(f"[stkmomo] stock expiry {day:%d-%b}: {len(names)} stocks, {len(opt)} options")
    A = angel.Angel()
    st = W.load_state(day)
    st.setdefault("open", []); st.setdefault("done", []); st.setdefault("pause", {}); st.setdefault("n", 0)
    ticks, opens = {}, {}
    toks = list(names)
    while True:
        now = now_ist()
        hm = now.hour * 60 + now.minute
        if hm > END[0] * 60 + END[1]:
            break
        if hm >= 9 * 60 + 15:                                            # collect from the 09:15 open
            q = {}
            for i in range(0, len(toks), 50):
                try:
                    q.update(A.quotes({"NFO": toks[i:i + 50]}) or {})
                except Exception as e:
                    print(f"[stkmomo] {now:%H:%M} quote batch skipped: {type(e).__name__}")
            for tok, x in q.items():
                px = float(x.get("ltp") or 0)
                if px:
                    ticks.setdefault(tok, []).append((now, px)); del ticks[tok][:-30]
                    opens[tok] = float(x.get("open") or 0) or opens.get(tok)
            changed = False
            for o in list(st["open"]):                                       # follow open alerts
                try:
                    lp = float(((A.quotes({"NFO": [o["token"]]}) or {}).get(o["token"]) or {}).get("ltp") or 0)
                except Exception:
                    lp = 0
                res = None
                if lp and lp >= o["tgt"]:
                    res = "✅ TARGET"
                elif lp and lp <= o["stop"]:
                    res = "❌ STOP"
                elif now >= pd.Timestamp(o["until"]) or hm >= END[0] * 60 + END[1]:
                    res = "⏹ TIME EXIT"
                if res:
                    chg = f" ({lp / o['prem'] - 1:+.0%})" if lp else ""
                    telegram(f"⚡ {o['name']} {now:%H:%M} · {res} – {o['k']:g} {o['side']} ₹{o['prem']:g} → ₹{lp:g}{chg}")
                    st["open"].remove(o); st["done"].append(dict(o, exit=lp, result=res, exit_t=f"{now:%H:%M}"))
                    st["pause"][o["name"]] = str(now + pd.Timedelta(minutes=PAUSE_MIN)); changed = True
            if (START[0] * 60 + START[1] <= hm < NEW_UNTIL[0] * 60 + NEW_UNTIL[1]
                    and len(st["open"]) < MAX_OPEN and st["n"] < MAX_DAY):
                cands = []
                for tok, tk in ticks.items():
                    nm = names[tok]
                    if any(o["name"] == nm for o in st["open"]) or (st["pause"].get(nm) and now < pd.Timestamp(st["pause"][nm])):
                        continue
                    sgn = burst(tk, tk[-1][1], opens.get(tok), now)
                    if sgn:
                        cands.append((abs(tk[-1][1] / opens[tok] - 1), tok, sgn))
                for _, tok, sgn in sorted(cands, reverse=True)[:MAX_OPEN - len(st["open"])]:
                    nm, px = names[tok], ticks[tok][-1][1]
                    side = "CE" if sgn > 0 else "PE"
                    oo = opt[(opt.name == nm) & (opt.typ == side) & ((opt.k - px).abs() <= 0.06 * px)]
                    try:
                        oq = A.quotes({"NFO": [str(t) for t in oo.token]}) or {}
                    except Exception:
                        continue
                    p = pick([(r.k, str(r.token), float((oq.get(str(r.token)) or {}).get("ltp") or 0)) for r in oo.itertuples()], px, side)
                    if not p:
                        continue
                    k, otok, lp = p
                    o = dict(name=nm, side=side, k=k, token=otok, prem=lp, tgt=round(lp * 2, 2), stop=round(lp * 0.6, 2),
                             until=str(now + pd.Timedelta(minutes=HOLD_MIN)), t=f"{now:%H:%M}", spot=px)
                    st["open"].append(o); st["n"] += 1; changed = True
                    mv = px / ticks[tok][0][1] - 1 if ticks[tok] else 0
                    telegram(f"⚡ {nm} STOCK MOMENTUM {now:%H:%M} · {'🟢' if sgn > 0 else '🔴'} BUY {k:g} {side} @ ₹{lp:g}\n"
                             f"{nm} {px:,.2f} ({px / opens[tok] - 1:+.1%} today) – {'up' if sgn > 0 else 'down'} burst, broke the 15-min "
                             f"{'high' if sgn > 0 else 'low'}\n🎯 ₹{lp * 2:g} (2x) · ⛔ ₹{lp * 0.6:.2f} · ⏱ out by "
                             f"{now + pd.Timedelta(minutes=HOLD_MIN):%H:%M}\n🧪 Experimental · expiry options can go to zero – tiny size")
            if changed:
                W.save_state(st)
        time.sleep(max(5, 60 - (now_ist() - now).total_seconds()))
    if st["done"] and not st.get("summary_sent"):
        won = sum(1 for d in st["done"] if d["result"].startswith("✅"))
        lines = [f"📋 Stock momentum {day:%d-%b}: {len(st['done'])} alerts, {won} hit 2x"]
        lines += [f"• {d['t']} {d['name']} {d['k']:g} {d['side']} ₹{d['prem']:g}→₹{d.get('exit') or 0:g} {d['result']}" for d in st["done"]]
        telegram("\n".join(lines)); st["summary_sent"] = True; W.save_state(st)


if __name__ == "__main__":
    run()
