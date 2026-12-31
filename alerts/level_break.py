"""Level-break alerts – LOG-ONLY (owner 29-Dec-2026: "yes, build level-break alerts (log-only first)").
Idea from a BANKNIFTY breakdown alert the owner saw: price breaks a key level on two checks in a row, the option flow of the
last 15 minutes agrees (for a breakdown: call writers adding at the level, put writers buying back), then a next-month
near-the-money option with a stop on a close back across the level, target 2x the risk, then a trailing stop.

NOTHING IS SENT TO TELEGRAM. Every break, entry and exit is recorded on branch levelbreak-state (state.json) so it can be
compared with the live calls for a week before anyone decides to switch it on. Untested on history (no minute OI history).

Every minute 09:16-15:20 IST, per index (NIFTY, BANKNIFTY, SENSEX): one quote request for the futures + ~±8 strikes of the
nearest-expiry chain (OI and prices). Levels (spot terms, from the option-implied spot K + CE - PE):
  today's open, first-30-min high/low (fixed at 09:45), previous day's high/low, round numbers, the two biggest OI strikes.
Break = beyond the level by >= BUF (0.03 %) on 2 checks in a row (the 2nd check is the 1-minute close).
Flow = OI change of the last 15 min at strikes within one step of the level: breakdown needs call OI added > put OI added.
Trade (paper): next-month ATM option; risk = distance from entry to the level + BUF (in index points); stop = back across
the level; at 2R the stop moves to +1R and then trails 1R behind the best price; out by 15:20. Max 4 per index a day,
one open at a time per index, 15 min pause after an exit, each level used once per direction per day.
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
os.environ.setdefault("SX_INDEX", "LEVELBREAK")        # re-use the watcher's state saving (branch levelbreak-state)
from alerts import sensex_watch as W                   # noqa: E402

MCX = os.getenv("LB_SET", "").upper() == "MCX"     # 31-Dec owner: "add MCX level-break (log-only)" – SILVER/GOLD/CRUDEOIL
W.STATE_BRANCH = "levelbreak-mcx-state" if MCX else "levelbreak-state"
IDX = {"NIFTY": dict(exch="NFO", step=50, rnd=100, basis0=60, spot=("NSE", "99926000")),
       "BANKNIFTY": dict(exch="NFO", step=100, rnd=500, basis0=150, spot=("NSE", "99926009")),
       "SENSEX": dict(exch="BFO", step=100, rnd=500, basis0=200, spot=("BSE", "99919000"))}
START, NEW_UNTIL, END = (9, 16), (14, 45), (15, 20)
ORNG_END = 9 * 60 + 45                                  # first-30-min range for indices
if MCX:
    # MCX: options are on the future, so the future IS the price (no spot). Opening range = first hour.
    # Only trades WITH the trend (yesterday's close vs its 20-day average) – the one filter that helped in the
    # Aug-2024..Dec-2026 hourly COMEX test of the yesterday-high/low break (positive in 2026, flat/negative 2024-25).
    IDX = {"SILVER": dict(exch="MCX", step=1000, rnd=1000, basis0=0),
           "GOLD": dict(exch="MCX", step=500, rnd=500, basis0=0),
           "CRUDEOIL": dict(exch="MCX", step=50, rnd=50, basis0=0)}
    START, NEW_UNTIL, END = (9, 1), (22, 30), (23, 20)
    ORNG_END = 10 * 60
BUF, FLOW_MIN, MAX_DAY, PAUSE_MIN = 0.0003, 15, 4, 15


def now_ist():
    return W.now_ist()


def _late(*_):
    raise TimeoutError("minute took too long")


def setup(master, day):
    """per index: futures token, nearest-expiry chain, next-month option chain."""
    out = {}
    for n, c in IDX.items():
        m = master[(master["name"] == n) & (master["exch_seg"] == c["exch"])]
        fut = m[(m.instrumenttype == ("FUTCOM" if MCX else "FUTIDX")) & (m.expiry_dt >= day)].sort_values("expiry_dt")
        opt = m[(m.instrumenttype == ("OPTFUT" if MCX else "OPTIDX")) & (m.expiry_dt >= day)].sort_values("expiry_dt").copy()
        if fut.empty or opt.empty:
            continue
        opt["k"] = opt.strike.astype(float) / 100.0
        opt["typ"] = opt.symbol.str[-2:]
        e1 = opt.expiry_dt.iloc[0]
        ex = sorted(pd.Timestamp(d) for d in opt.expiry_dt.unique())
        monthly = [d for d in ex if d == max(x for x in ex if (x.year, x.month) == (d.year, d.month))]
        e2 = next((d for d in monthly if (d - day).days >= 14), ex[-1])     # 30-Dec fix: was skipping to Feb
        out[n] = dict(fut=fut.iloc[0], near=opt[opt.expiry_dt == e1], next=opt[opt.expiry_dt == e2], e1=e1, e2=pd.Timestamp(e2))
    return out


def synth(ch, q, near):
    for k in sorted(set(ch.k), key=lambda k: abs(k - near))[:3]:
        r = ch[ch.k == k]
        c, p = r[r.typ == "CE"], r[r.typ == "PE"]
        if len(c) and len(p):
            cl = float((q.get(str(c.token.iloc[0])) or {}).get("ltp") or 0)
            pl = float((q.get(str(p.token.iloc[0])) or {}).get("ltp") or 0)
            if cl > 0 and pl > 0:
                return k + cl - pl
    return None


def levels(s, c, now):
    """{name: price} of today's key levels (spot terms)."""
    L = {}
    if s.get("open"):
        L["today's open"] = s["open"]
    if s.get("orng"):
        L["first-hour high" if MCX else "first-30-min high"], L["first-hour low" if MCX else "first-30-min low"] = s["orng"]
    if s.get("pdh"):
        L["yesterday's high"], L["yesterday's low"] = s["pdh"], s["pdl"]
    u = s.get("und")
    if u:
        r = c["rnd"]
        for k in (np.floor(u / r) * r, np.ceil(u / r) * r):
            L[f"round {k:,.0f}"] = float(k)
    for i, k in enumerate(s.get("walls", [])):
        L[f"OI wall {k:,.0f}"] = float(k)
    return L


def flow(s, lvl, step, now):
    """(call OI added, put OI added) over the last FLOW_MIN minutes at strikes within one step of the level."""
    hist = s.get("oi_hist", [])
    old = [h for t, h in hist if now - t >= pd.Timedelta(minutes=FLOW_MIN)]
    if not old or not hist:
        return None
    a, b = old[-1], hist[-1][1]
    dc = dp = 0.0
    for (k, typ), oi in b.items():
        if abs(k - lvl) <= step and (k, typ) in a:
            d = oi - a[(k, typ)]
            if typ == "CE":
                dc += d
            else:
                dp += d
    return dc, dp


def check_break(s, L, c, now, st_ix):
    """-> (side, level name, level) for a fresh break: price was on the other side within the 5 minutes before, and is now
    beyond the level by >= BUF on 2 checks in a row (the 2nd one is the latest 1-minute close). Else None."""
    t = [p for _, p in s.get("ticks", [])]
    if len(t) < 4:
        return None
    u, prev, before = t[-1], t[-2], t[-7:-2]
    buf = BUF * u
    for nm, lv in L.items():
        if (prev < lv - buf and u < lv - buf and max(before) > lv
                and f"dn|{nm}|{lv:.0f}" not in st_ix["used"]):
            return "PE", nm, lv
        if (prev > lv + buf and u > lv + buf and min(before) < lv
                and f"up|{nm}|{lv:.0f}" not in st_ix["used"]):
            return "CE", nm, lv
    return None


def run():
    import angel
    day = now_ist().normalize()
    from alerts import holidays as HOL
    if (HOL.mcx_closed(day) if MCX else HOL.nse_closed(day)):
        print("[levelbreak] exchange closed today – exit"); return
    master = angel.load_master()
    ix = setup(master, day)
    print("[levelbreak] log-only · " + " · ".join(f"{n}: fut {v['fut'].symbol}, near {v['e1']:%d-%b}, next {v['e2']:%d-%b}" for n, v in ix.items()))
    A = angel.Angel()
    st = W.load_state(day)
    st.setdefault("events", [])
    S = {n: dict(ticks=[], oi_hist=[]) for n in ix}
    for n, v in ix.items():                                              # yesterday's high/low (one request, cached)
        try:
            dd = A.candles(IDX[n]["exch"], str(v["fut"].token), "ONE_DAY", day - pd.Timedelta(days=40), day - pd.Timedelta(minutes=1))
            if dd is not None and len(dd):
                S[n]["pdh_f"], S[n]["pdl_f"] = float(dd.high.iloc[-1]), float(dd.low.iloc[-1])
                if len(dd) >= 21:
                    S[n]["trend"] = 1 if float(dd.close.iloc[-1]) > float(dd.close.iloc[-21:-1].mean()) else -1
        except Exception as e:
            print(f"[levelbreak] {n} daily history skipped: {type(e).__name__}")
        st.setdefault(n, dict(n=0, open=None, used=[], pause=None, done=[]))
        if st[n].get("orng"):                           # the market loop restarts at each job change (14:50, 19:50)
            S[n]["orng"] = tuple(st[n]["orng"])         # – keep the opening range found earlier today
    while True:
        now = now_ist()
        hm = now.hour * 60 + now.minute
        if hm > END[0] * 60 + END[1]:
            break
        if hm >= START[0] * 60 + START[1]:
            signal.signal(signal.SIGALRM, _late); signal.alarm(50)
            try:
                minute(A, ix, S, st, now, hm)
            except Exception as e:
                print(f"[levelbreak] {now:%H:%M} skipped: {type(e).__name__}: {str(e)[:120]}")
            finally:
                signal.alarm(0)
        time.sleep(max(5, 60 - (now_ist() - now).total_seconds()))
    st["summary"] = {n: dict(n=st[n]["n"], done=[(d["t"], d["side"], d["level"], round(d.get("R", 0), 2)) for d in st[n]["done"]]) for n in ix}
    W.save_state(st)
    print("[levelbreak] day done – " + json.dumps(st["summary"]))


def minute(A, ix, S, st, now, hm):
    changed = False
    for n, v in ix.items():
        c, s, si = IDX[n], S[n], st[n]
        near = v["near"]
        if s.get("und"):
            near = near[(near.k - s["und"]).abs() <= 8 * c["step"]]
        else:
            near = near.iloc[0:0]
        toks = [str(v["fut"].token)] + [str(t) for t in near.token]
        if si.get("open_t"):
            toks.append(si["open_t"])
        q = {}
        for i in range(0, len(toks), 50):
            q.update(A.quotes({c["exch"]: toks[i:i + 50]}) or {})
        fq = q.get(str(v["fut"].token)) or {}
        fpx = float(fq.get("ltp") or 0)
        if not fpx:
            continue
        if not s.get("und"):                                             # first minute: chain around the futures
            sub = v["near"][(v["near"].k - (fpx - c["basis0"])).abs() <= 8 * c["step"]]
            q.update(A.quotes({c["exch"]: [str(t) for t in sub.token]}) or {})
            near = sub
        und = fpx if MCX else (synth(near, q, s.get("und") or fpx - c["basis0"]) or (fpx - c["basis0"]))
        if not MCX and (pd.Timestamp(v["e1"]).normalize() - now.normalize()).days > 2:     # monthly-only chain: K+CE-PE is the forward
            sl = float(((A.quotes({c["spot"][0]: [c["spot"][1]]}) or {}).get(c["spot"][1]) or {}).get("ltp") or 0)
            und = sl or und
        basis = fpx - und
        s["prev_und"], s["und"] = s.get("und"), und
        s["ticks"].append((now, und)); del s["ticks"][:-400]
        if not s.get("open") and fq.get("open"):
            s["open"] = float(fq["open"]) - basis
        if "orng" not in s and hm >= ORNG_END:
            t30 = [p for t, p in s["ticks"] if t.hour * 60 + t.minute < ORNG_END]
            if len(t30) >= 10:
                s["orng"] = (max(t30), min(t30))
                st[n]["orng"] = list(s["orng"]); changed = True
        if s.get("pdh_f") and not s.get("pdh"):
            s["pdh"], s["pdl"] = s["pdh_f"] - basis, s["pdl_f"] - basis
        oi = {(float(r.k), r.typ): float((q.get(str(r.token)) or {}).get("opnInterest") or 0) for r in near.itertuples()}
        s["oi_hist"].append((now, oi)); del s["oi_hist"][:-40]
        ce = sorted(((x, k) for (k, t), x in oi.items() if t == "CE"), reverse=True)[:1]
        pe = sorted(((x, k) for (k, t), x in oi.items() if t == "PE"), reverse=True)[:1]
        s["walls"] = [k for _, k in ce + pe]
        L = levels(s, c, now)
        o = si.get("open")
        if o:                                                            # follow the paper trade on the index
            sg = 1 if o["side"] == "CE" else -1
            best = max(o["best"], und) if sg > 0 else min(o["best"], und)
            o["best"] = best
            lp = float((q.get(o["token"]) or {}).get("ltp") or 0)
            r_now = sg * (und - o["entry"]) / o["risk"]
            res = None
            if not o["t1"] and r_now >= 2:
                o["t1"], o["stop"] = True, o["entry"] + sg * o["risk"]
                st["events"].append(dict(t=f"{now:%H:%M}", ix=n, ev="T1 2R – stop to +1R", und=round(und, 1), opt=lp))
            if o["t1"]:
                o["stop"] = (max if sg > 0 else min)(o["stop"], best - sg * o["risk"])
            if sg * (und - o["stop"]) <= 0:
                res = "STOP" if not o["t1"] else "TRAIL"
            elif hm >= END[0] * 60 + END[1] - 1:
                res = "TIME"
            if res:
                done = dict(o, exit_und=round(und, 1), exit_opt=lp, R=round(r_now, 2), result=res, exit_t=f"{now:%H:%M}",
                            opt_chg=round(lp / o["prem"] - 1, 3) if lp and o["prem"] else None)
                si["done"].append(done); si["open"], si["open_t"] = None, None
                si["pause"] = str(now + pd.Timedelta(minutes=PAUSE_MIN))
                st["events"].append(dict(t=f"{now:%H:%M}", ix=n, ev=f"EXIT {res}", und=round(und, 1), R=round(r_now, 2), opt=lp))
                changed = True
        elif (START[0] * 60 + START[1] + 4 <= hm < NEW_UNTIL[0] * 60 + NEW_UNTIL[1] and si["n"] < MAX_DAY
              and not (si.get("pause") and now < pd.Timestamp(si["pause"]))):
            br = check_break(s, L, c, now, si)
            if br and MCX and s.get("trend") and (1 if br[0] == "CE" else -1) != s["trend"]:
                si["used"].append(f"{'dn' if br[0] == 'PE' else 'up'}|{br[1]}|{br[2]:.0f}")
                st["events"].append(dict(t=f"{now:%H:%M}", ix=n, ev=f"skip {br[0]} break of {br[1]} {br[2]:,.0f} – against the trend",
                                         und=round(und, 1)))
                br, changed = None, True
            if br:
                side, nm, lv = br
                fl = flow(s, lv, c["step"], now)
                ok = fl is not None and ((fl[0] > fl[1]) if side == "PE" else (fl[1] > fl[0]))
                ev = dict(t=f"{now:%H:%M}", ix=n, ev=f"BREAK {'DOWN BELOW' if side == 'PE' else 'UP ABOVE'} {nm} {lv:,.0f}",
                          und=round(und, 1), flow=fl, flow_ok=ok)
                si["used"].append(f"{'dn' if side == 'PE' else 'up'}|{nm}|{lv:.0f}")
                if ok:
                    sg = 1 if side == "CE" else -1
                    nx = v["next"]
                    atm = float(nx.k.iloc[(nx.k - und).abs().argmin()]) if len(nx) else None
                    row = nx[(nx.k == atm) & (nx.typ == side)]
                    if len(row):
                        tok = str(row.token.iloc[0])
                        lp = float(((A.quotes({c["exch"]: [tok]}) or {}).get(tok) or {}).get("ltp") or 0)
                        risk = abs(und - lv) + BUF * und                    # entry to the stop beyond the level
                        if MCX:                                              # MCX noise is bigger: stop at least 0.25 %
                            risk = max(risk, 0.0025 * und)                   # (silver ~375 pts, gold ~340, crude ~19)
                        si["open"] = dict(side=side, level=f"{nm} {lv:,.0f}", lv=lv, entry=und, risk=risk, stop=und - sg * risk,
                                          best=und, t1=False, k=atm, token=tok, prem=lp, t=f"{now:%H:%M}", exp=f"{v['e2']:%d-%b}")
                        si["open_t"] = tok; si["n"] += 1
                        ev.update(ev2=f"PAPER BUY {n} {v['e2']:%d-%b} {atm:,.0f} {side} @ {lp:g}", risk_pts=round(risk, 1))
                st["events"].append(ev); changed = True
    if changed:
        W.save_state(st)


if __name__ == "__main__":
    run()
