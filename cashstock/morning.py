"""3-Dec-2026 owner: "if a cash call is already in the pipeline, check the price in the morning and send the active price".

Runs inside the market loop (alerts/run.py, which has the Angel session). Once per trading day, at the first scan at or after
09:16 IST, it reads the cash-stock calls that wait for today's open (pending list of cashstock/state.json on the cash-state branch,
read only) and sends one ACTIVE message per call with the live open price, the SL / targets measured from that open (same 3-ATR
rule as the backtest) and the current price. Information only: the evening cash job (NSE closing data) stays the official
entry record and may differ by a few paise from the live open. Never writes the cash state, never places orders."""
import json
import subprocess

import pandas as pd

from cashstock import breakout as B

START = "09:16"
LINE = "━━━━━━━━━━━━━━"


def pending_calls(path=None):
    """pending cash calls from the cash-state branch (or a local file for tests)."""
    try:
        if path:
            st = json.loads(open(path).read())
        else:
            subprocess.run(["git", "fetch", "-q", "--depth", "1", "origin", "cash-state"], check=True, timeout=60)
            raw = subprocess.run(["git", "show", "FETCH_HEAD:cashstock/state.json"], check=True, timeout=30,
                                 capture_output=True, text=True).stdout
            st = json.loads(raw)
        out = []
        for p in (st.get("breakout") or {}).get("pending", []):
            out.append(dict(kind="breakout", **p))
        return out
    except Exception as e:
        print(f"[cash-morning] cash state not readable: {type(e).__name__}: {e}")
        return []


def token(master, sym):
    m = master[(master["exch_seg"] == "NSE") & (master["symbol"] == f"{sym}-EQ")]
    return str(m["token"].iloc[0]) if len(m) else None


def msg(p, q):
    o = float(q.get("open") or 0); ltp = float(q.get("ltp") or 0)
    risk = B.STOP_ATR * float(p["atr"])
    sl, t1, t2 = o - risk, o + risk, o + 2 * risk
    pct = lambda a: f"{100 * (a / o - 1):+.1f}%"
    return "\n".join([
        f"✅ ACTIVE – {p['symbol']} BUY  ·  NSE cash",
        LINE,
        f"▶️ Opened  {B._f(o)}   (yesterday's ref. close {B._f(p['close'])}, gap {100 * (o / p['close'] - 1):+.1f}%)",
        f"🛑 SL      {B._f(sl)}   ({pct(sl)})",
        f"🎯 T1      {B._f(t1)}   ({pct(t1)})",
        f"🎯 T2      {B._f(t2)}   ({pct(t2)})",
        f"📍 Now     {B._f(ltp)}   ({pct(ltp)})",
        f"📦 Risk    {B.inr(B.QTY * risk)} per {B.QTY} shares",
        "Live open from the broker feed; tonight's ENTRY message (NSE closing data) is the official record.",
        B.WARN])


def run(state, api, master, now, path=None):
    """returns messages (possibly empty). Dedup per call key in state['cash_morning']."""
    now = pd.Timestamp(now)
    if now.weekday() >= 5 or now.strftime("%H:%M") < START or now.strftime("%H:%M") > "15:30":
        return []
    cm = state.setdefault("cash_morning", {"day": "", "sent": []})
    today = str(now.date())
    if cm.get("day") == today and cm.get("checked"):
        return []
    if cm.get("day") != today:
        cm.update(day=today, sent=[], checked=False, tries=0)
    calls = [p for p in pending_calls(path) if str(p.get("day")) < today]
    if not calls:
        cm["checked"] = True
        return []
    toks = {p["symbol"]: token(master, p["symbol"]) for p in calls}
    q = api.quotes({"NSE": [t for t in toks.values() if t]}) if any(toks.values()) else {}
    out, missing = [], []
    for p in calls:
        k = f"{p['symbol']}|{p['day']}"
        if k in cm["sent"]:
            continue
        qq = q.get(toks.get(p["symbol"]) or "", {})
        if not float(qq.get("open") or 0) > 0:
            missing.append(p["symbol"]); continue
        out.append(msg(p, qq)); cm["sent"].append(k)
    cm["tries"] = cm.get("tries", 0) + 1
    if not missing or cm["tries"] >= 4:                     # retry on the next scans when Angel refused the quote
        cm["checked"] = True
        if missing:
            print(f"[cash-morning] no live open for {missing} after {cm['tries']} tries – evening ENTRY message only")
    return out
