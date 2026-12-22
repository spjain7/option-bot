"""NIFTY / BANKNIFTY futures 12:15 DAY-TREND CONTINUATION – live, labelled EXPERIMENTAL (owner 22-Dec-2026: "yes add").
Research DTC-ALL-001 / IDX-OLD-001 (exp/intraday-v2, research/v8/dtc_all.py, idx_oldcheck.py), 22-Dec-2026.

Rule: at the 12:15 checkpoint (the 15-minute candle 12:00-12:15), if
  * the 60-minute trend agrees (EMA20 > EMA50 and close > EMA50 on completed hourly candles; mirror for SELL),
  * price is on that side of today's average price (mean of the 15-min typical prices since 09:15, as in the research), and
  * price is beyond today's 09:15 open by >= 0.3 x daily ATR(14, previous sessions),
follow the move: entry at the current price, stop 0.3 x daily ATR, exit at the 15:15 scan (research: 15:20). BUY and SELL.
Max one call per index per day. No target.
Evidence (5-min futures, costs 0.025 % + 1 point/side): picked on 2023-26 (NIFTY +0.20R/trade, every year positive; BANKNIFTY
+0.14R, 2025 -0.04R), then checked on 2010-22 never used for picking: NIFTY +0.21R (10/13 years positive), BANKNIFTY +0.18R
(12/13). Works in both directions; the same rule at 11:15 / 13:15 is also positive in 2010-22 (not a lucky checkpoint).
Live differences vs research: 15-min candles (research 5-min), entry at the scan's live price (~12:17), stop checked on the
live price each scan (research: 5-min highs/lows), exit at the 15:15 scan.
Info only – no orders.
"""
import numpy as np
import pandas as pd

from alerts import mcx_dtc as M

NAMES = ("NIFTY", "BANKNIFTY")
CHECKPOINT = 12 * 60 + 15
K_OPEN, M_STOP = 0.3, 0.3
SQUARE_OFF = 15 * 60 + 15
LIVE = True
WARN = M.WARN
VERSION = "idx-dtc-0.1 (DTC-ALL-001)"


def evaluate(c15, h1, dd, now):
    """-> dict(side, checkpoint, close, avg, day_open, atr_d, stop_dist, why) or dict(side=None, why=...)."""
    if c15 is None or not len(c15):
        return dict(side=None, why="no 15m candles")
    t = pd.to_datetime(c15["time"]); day = pd.Timestamp(now).normalize()
    today = c15[t.dt.normalize() == day]
    if today.empty:
        return dict(side=None, why="no candles today")
    last_t = pd.Timestamp(today["time"].iloc[-1]); end_m = last_t.hour * 60 + last_t.minute + 15
    if end_m == CHECKPOINT + 15 and len(today) >= 2:          # one candle late (data lag at the 12:17 scan): use up to 12:15
        today = today.iloc[:-1]; last_t = pd.Timestamp(today["time"].iloc[-1]); end_m -= 15
    if end_m != CHECKPOINT:
        return dict(side=None, why="not the 12:15 checkpoint")
    avg = float(((today["high"] + today["low"] + today["close"]) / 3).mean())
    day_open, close = float(today["open"].iloc[0]), float(today["close"].iloc[-1])
    a = M.daily_atr(dd)
    if not a:
        return dict(side=None, why="daily ATR unavailable")
    tr = M.trend60(h1, last_t + pd.Timedelta(minutes=15))
    for s in (1, -1):
        if tr == s and s * (close - avg) > 0 and s * (close - day_open) >= K_OPEN * a:
            return dict(side="BUY" if s > 0 else "SELL", checkpoint="12:15", close=close, avg=avg, day_open=day_open, atr_d=a,
                        stop_dist=M_STOP * a, trend=tr,
                        why=f"60m trend {'up' if s > 0 else 'down'}, price {'above' if s > 0 else 'below'} the day's average "
                            f"{avg:.1f} and {abs(close - day_open) / a:.2f} x daily ATR from the open")
    return dict(side=None, why=f"conditions not met (trend {tr}, close {close:.1f}, average {avg:.1f}, open {day_open:.1f}, "
                               f"needs {K_OPEN} ATR = {K_OPEN * a:.0f} pts)")


def store(state):
    return state.setdefault("idxdtc", dict(open=[], closed=[], seen=[]))


def run(state, msgs, name, c, c15, h1, dd, q, now):
    from alerts import funnel as FN
    st = store(state)
    sig = evaluate(c15, h1, dd, now)
    if not sig.get("side"):
        return sig
    key = f"{name}|{pd.Timestamp(now).date()}|12:15"
    if key in st["seen"]:
        return dict(sig, note="already recorded")
    st["seen"] = (st["seen"] + [key])[-400:]
    FN.note(state, "IDX_DTC (experimental)", "signal", key=key, now=now)
    ltp = float((q or {}).get("ltp") or 0)
    if not ltp:
        FN.note(state, "IDX_DTC (experimental)", "rejected", "no live price", key=key, now=now)
        return dict(sig, note="no live price")
    hm = now.hour * 60 + now.minute
    if hm >= CHECKPOINT + 45:                                  # too late to follow (data arrived long after 12:15)
        FN.note(state, "IDX_DTC (experimental)", "rejected", "too late after 12:15", key=key, now=now)
        return dict(sig, note="too late")
    s = 1 if sig["side"] == "BUY" else -1
    st["open"].append(dict(name=name, token=str(c["token"]), side=sig["side"], entry=ltp, stop=ltp - s * sig["stop_dist"],
                           risk=sig["stop_dist"], opened=str(now), day=str(pd.Timestamp(now).date()), key=key, why=sig["why"],
                           version=VERSION, checkpoint="12:15", signal_close=sig["close"], avg=sig["avg"],
                           day_open=sig["day_open"], atr_d=sig["atr_d"], slip_vs_signal=round(s * (ltp - sig["close"]), 2),
                           entry_delay_min=hm - CHECKPOINT, mfe=0.0, mae=0.0))
    rec = st["open"][-1]
    if not LIVE:
        print(f"[idx-dtc] {name} {sig['side']} logged only (shadow): entry {ltp} · {sig['why']}")
        return dict(sig, note="shadow recorded")
    from alerts import report as RP, tradeplan as TP
    t = c.get("tick") or 0.05
    rec["live"] = True
    msgs.append("\n".join([
        f"{'🟢 BUY' if s > 0 else '🔴 SELL'}  {name} FUT  ·  INTRADAY · 🧪 EXPERIMENTAL – 12:15 day-trend",
        "━━━━━━━━━━━━━━",
        f"Entry   : {TP.fmt(ltp, t)}  (now; skip if price has moved more than {TP.fmt(0.1 * sig['atr_d'], t)} further)",
        f"SL      : {TP.fmt(rec['stop'], t)}  ({sig['stop_dist']:,.0f} pts = 0.3 × daily ATR)",
        "Target  : none – exit at 15:15 (exit alert follows)",
        f"Lot     : {c.get('lot') or '-'}  ·  {(format(pd.Timestamp(c['expiry']), '%b') + ' expiry') if c.get('expiry') else 'expiry n/a'}  ·  NFO"]))
    msgs.append("\n".join([
        f"📌 WHY – {name} {sig['side']} (12:15 day-trend)", "━━━━━━━━━━━━━━",
        f"• Chart   : 12:15 – 15-min close {TP.fmt(sig['close'], t)}",
        f"• Setup   : {sig['why']}",
        f"• Levels  : day's average {TP.fmt(sig['avg'], t)} · open {TP.fmt(sig['day_open'], t)} · daily ATR {TP.fmt(sig['atr_d'], t)}",
        "• Exit    : SL on the live price or at 15:15 · one call per index per day",
        "• Record  : BACKTEST ONLY – NIFTY +0.20R / BANKNIFTY +0.14R per trade 2023-26, +0.21R / +0.18R in 2010-22 "
        "(about half the calls win; winners larger than losers). No live record yet → EXPERIMENTAL, small size.",
        WARN]))
    RP.add(state, key="IDTC|" + key, mark_key=str(c["token"]), seg="NFO", cat="FUTURES (EXPERIMENTAL)", name=name,
           symbol=c.get("symbol", name), type="Intraday 12:15 day-trend (EXPERIMENTAL)", side=sig["side"], entry=ltp,
           sl=rec["stop"], target=None, tick=t, lot=c.get("lot"), mult=RP.mult_for(name, "NFO", c.get("lot")), time=str(now),
           experimental=True)
    FN.note(state, "IDX_DTC (experimental)", "sent", key=key, now=now)
    print(f"[idx-dtc] {name} {sig['side']} SENT (experimental): entry {ltp} stop {rec['stop']:.1f} · {sig['why']}")
    return dict(sig, note="sent")


def track(state, name, q, now, msgs=None):
    """Every scan: stop on the live price; exit at the first scan at / after 15:15 (or on a later day)."""
    st = store(state)
    ltp = float((q or {}).get("ltp") or 0)
    keep = []
    for r in st["open"]:
        if r["name"] != name:
            keep.append(r); continue
        s = 1 if r["side"] == "BUY" else -1
        if ltp:
            r["mfe"] = round(max(r.get("mfe", 0.0), s * (ltp - r["entry"]) / r["risk"]), 3)
            r["mae"] = round(min(r.get("mae", 0.0), s * (ltp - r["entry"]) / r["risk"]), 3)
        hm = now.hour * 60 + now.minute
        why = px = None
        if ltp and s * (ltp - r["stop"]) <= 0:
            why, px = "stop", r["stop"]
        elif str(pd.Timestamp(now).date()) != r["day"] or hm >= SQUARE_OFF:
            why, px = "exit 15:15", ltp or None
        if why and px:
            r.update(exit=px, exit_reason=why, closed=str(now), result_R=round(s * (px - r["entry"]) / r["risk"], 3))
            st["closed"] = (st["closed"] + [r])[-300:]
            if r.get("live"):
                for L in state.get("ledger", []):
                    if L.get("key") == "IDTC|" + r["key"] and L.get("status") == "OPEN":
                        L.update(status="CLOSED", exit=round(float(px), 2), note=why, closed=str(now))
                if msgs is not None:
                    g = r["result_R"]; pts = s * (px - r["entry"])
                    msgs.append(f"{'✅' if g > 0 else '❌' if g < 0 else '➖'} EXIT – {name} FUT {r['side']} (12:15 day-trend, "
                                f"EXPERIMENTAL) at {px:,.1f}: {why} · entry {r['entry']:,.1f} · {pts:+,.0f} pts ({g:+.2f}R). {WARN}")
        else:
            keep.append(r)
    st["open"] = keep
