"""NSE CASH SWING – "deep dip in an uptrend" BUY (QR-009 general rules). Owner 6-Dec-2026: "okay do live" + "we are getting too
many cash calls – strict". ALERTS ONLY, no orders.

Research: branch exp/stock-call-audit, research/qr9 (grid.py / exits.py / build.py). Rules were chosen on 2006-2021 only and looked
at once on 2022-26 (146 F&O stocks, NSE cash prices adjusted for splits / bonuses, 0.06 % costs):
  B1  close < 15-day SMA by 8 %+, 4 down closes in a row, RSI(3) < 15, close > 200-day SMA
      exit: close of the first session with RSI(3) > 50 (checked from the entry session), max 15 sessions, NO stop
      2006-16 73 % · 2017-21 72 % · 2022-26 74 % won (153 trades, +1.96 % avg, worst -17 %) · random entries 55 %
  B2  close < 20-day SMA by 10 %+, 3 down closes, RSI(7) < 30, close > 200-day SMA
      exit: target entry + 1 x ATR14, stop entry - 2 x ATR14 (stop checked first, gap through -> open), else close of session 10
      2006-16 72 % · 2017-21 75 % · 2022-26 79 % won (136 trades, +2.55 % avg, worst -9.9 %) · random entries 64 %
  LIVE: B1, B2 (largest edge over random entries). PAPER (logged and tracked here, never sent): B3-B6, S1, S2.
Strict limits (owner: fewer cash calls): at most MAX_NEW new LIVE calls per evening (deepest dip first) and MAX_OPEN live dip
positions; one position per stock across all dip rules; F&O stocks only (dip_universe.json = the research universe, 146);
no call when any session of the last 25 moved > 20 % (unadjusted corporate action / data error guard), < 250 sessions or a
price below Rs 50. Entry = next session's open from the NSE end-of-day file; all levels are re-based on that fill."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

QTY = 100
MAX_NEW, MAX_OPEN = 2, 6
WARN = "Alert only – no auto trade. Not investment advice."
LINE = "━━━━━━━━━━━━━━"
VERSION = "cash-dip-1.0 (QR-009 B1/B2 live, B3-B6/S1/S2 paper)"
UNIVERSE = set(json.loads((Path(__file__).parent / "dip_universe.json").read_text()))
# id: side, sma period, deviation, down closes, rsi period, rsi threshold, needs close > SMA200, exit, live, record
RULES = {
    "B1": (1, 15, 0.08, 4, 3, 15, True, "RSIREC", True, "2022-26: 153 trades, 74 % won, +1.96 % avg (random 55 %)"),
    "B2": (1, 20, 0.10, 3, 7, 30, True, "ATR", True, "2022-26: 136 trades, 79 % won, +2.55 % avg (random 64 %)"),
    "B3": (1, 50, 0.06, 3, 5, 15, True, "ATR", False, "2022-26: 260 trades, 71 % won (random 64 %)"),
    "B4": (1, 10, 0.08, 3, 7, 35, True, "ATR", False, "2022-26: 189 trades, 71 % won (random 64 %)"),
    "B5": (1, 10, 0.08, 2, 2, 5, True, "ATR", False, "2022-26: 211 trades, 70 % won (random 64 %)"),
    "B6": (1, 5, 0.06, 2, 3, 10, True, "ATR", False, "2022-26: 188 trades, 74 % won (random 64 %)"),
    "S1": (-1, 5, 0.08, 2, 14, 20, False, "ATR", False, "2022-26: 100 trades, 69 % won (random 60 %)"),
    "S2": (-1, 5, 0.10, 2, 5, 10, False, "ATR", False, "2022-26: 68 trades, 72 % won (random 60 %)"),
}
MAXS = {"RSIREC": 15, "ATR": 10}


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def rsi(c, n):
    d = np.diff(c, prepend=c[0]); up = rma(np.clip(d, 0, None), n); dn = rma(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def series(o, h, l, c):
    """indicators for one stock (numpy arrays, oldest first) exactly as research/qr9/grid.py."""
    pc = np.r_[np.nan, c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))); tr[0] = h[0] - l[0]
    out = dict(atr=rma(tr, 14), sma={p: pd.Series(c).rolling(p).mean().to_numpy() for p in (5, 10, 15, 20, 50, 200)},
               rsi={n: rsi(c, n) for n in (2, 3, 5, 7, 14)})
    for s in (1, -1):
        dn = (c < pc) if s > 0 else (c > pc)
        run = np.zeros(len(c))
        for i in range(1, len(c)):
            run[i] = run[i - 1] + 1 if dn[i] else 0
        out[f"run{s}"] = run
    return out


def signal(X, c, i, rid):
    s, p, x, nd, rn, rt, t200, *_ = RULES[rid]
    sma = X["sma"][p][i]; r = X["rsi"][rn][i]
    if not (np.isfinite(sma) and np.isfinite(r)):
        return False
    dev = (c[i] < sma * (1 - x)) if s > 0 else (c[i] > sma * (1 + x))
    rs = (r < rt) if s > 0 else (r > 100 - rt)
    tr = (c[i] > X["sma"][200][i]) if t200 else True
    return bool(dev and X[f"run{s}"][i] >= nd and rs and tr and (np.isfinite(X["sma"][200][i]) or not t200))


def simulate(o, h, l, c, X, i, rid):
    """research exit for a signal on bar i (entry at o[i+1]). -> (exit index, exit price, reason) or None if still open."""
    s, *_rest = RULES[rid]; ex = RULES[rid][7]; n = len(c); e = i + 1
    if e >= n:
        return None
    px = o[e]; last = e + MAXS[ex] - 1
    a = X["atr"][i]
    sl = px - s * 2 * a if ex == "ATR" else np.nan; tp = px + s * 1 * a if ex == "ATR" else np.nan
    r3 = X["rsi"][3]
    for j in range(e, min(last, n - 1) + 1):
        if ex == "ATR":
            if (l[j] <= sl) if s > 0 else (h[j] >= sl):
                return j, (min(sl, o[j]) if j > e else sl) if s > 0 else (max(sl, o[j]) if j > e else sl), "stop-loss"
            if (h[j] >= tp) if s > 0 else (l[j] <= tp):
                return j, (max(tp, o[j]) if j > e else tp) if s > 0 else (min(tp, o[j]) if j > e else tp), "target"
        else:
            if r3[j] > 50:
                return j, c[j], "RSI(3) back above 50 – bounce exit"
    if last <= n - 1:
        return last, c[last], f"time exit ({MAXS[ex]} sessions)"
    return None


def clean(c, i):
    w = c[max(0, i - 25):i + 1]
    return len(c) >= 250 and c[i] >= 50 and np.all(np.abs(np.diff(w) / w[:-1]) <= 0.20)


def _f(x):
    return f"₹{x:,.2f}"


def _pct(a, b):
    return f"{100 * (a / b - 1):+.1f}%"


def call_msgs(c):
    rid = c["rule"]; s = RULES[rid][0]; ref = c["close"]; a = c["atr"]
    if RULES[rid][7] == "ATR":
        sl, t1 = ref - s * 2 * a, ref + s * a
        lv = [f"🛑 SL      {_f(sl)}   ({_pct(sl, ref)})", f"🎯 T1      {_f(t1)}   ({_pct(t1, ref)})",
              "🚪 Exit    SL / target, else at the close of the 10th session"]
    else:
        lv = ["🛑 SL      none in the tested rule – exit on the bounce (see why)",
              "🎯 Exit    first close with RSI(3) above 50, max 15 sessions"]
    levels = "\n".join([f"🟢 BUY {c['symbol']}  ·  NSE cash", LINE, f"▶️ Entry   tomorrow's open  (ref. {_f(ref)})", *lv,
                        f"📦 Qty     {QTY} shares ≈ ₹{QTY * ref:,.0f}"])
    why = "\n".join([f"📌 {c['symbol']} BUY – swing (delivery, CNC) · dip-buy {rid}", LINE, "Why",
                     f"• Fell {100 * c['dev']:.1f}% below its {RULES[rid][1]}-day average after {int(c['down'])} down closes",
                     f"• RSI({RULES[rid][4]}) {c['rsi']:.0f} – deeply oversold, but still above its 200-day average (uptrend)",
                     "", "📊 Backtest (rules chosen on 2006-21, checked once on 2022-26, after costs)", f"• {RULES[rid][9]}",
                     "• Losses cluster in market crashes (2008, 2020). Median hold 3-4 sessions."
                     + (" B1 has no stop: a crash can mean a deep loss (worst 2022-26 trade -17 %)." if rid == "B1" else ""),
                     "Exact levels are re-based on the actual open and sent tomorrow evening.", WARN])
    return [levels, why]


def step(st, W, msgs, universe=None):
    """one evening: entries of yesterday's calls, exits of open ones, new calls on the last session. W = cashstock/breakout.wide()."""
    for k in ("pending", "open", "closed", "seen", "paper_open", "paper_closed"):
        st.setdefault(k, [])
    uni = UNIVERSE if universe is None else set(universe)
    idx = W["close"].index; last = idx[-1]
    sym = W["symbol"]; keys = [k for k in W["close"].columns if sym.get(k) in uni]
    cache = {}

    def arr(k):
        if k not in cache:
            ok = W["close"][k].notna().to_numpy()
            cache[k] = (tuple(W[f][k].to_numpy(float)[ok] for f in ("open", "high", "low", "close")), W["close"].index[ok])
        return cache[k]

    # 1. entries and exits (live and paper), all from end-of-day data
    still_p = []
    for p in st["pending"]:
        (o, h, l, c), t = arr(p["key"])
        e = np.searchsorted(t, pd.Timestamp(p["day"]), side="right")
        if e >= len(t):
            still_p.append(p); continue
        rid = p["rule"]; s = RULES[rid][0]; px = o[e]
        X = series(o, h, l, c); i = e - 1
        rec = dict(p, entry=round(px, 2), entry_day=str(t[e].date()), version=VERSION)
        if RULES[rid][7] == "ATR":
            rec.update(stop=round(px - s * 2 * X["atr"][i], 2), target=round(px + s * X["atr"][i], 2))
        st["open"].append(rec)
        L_ = [f"⚡ ENTRY – {p['symbol']} BUY  ·  cash swing, dip-buy {rid}", LINE, f"✅ Filled   {_f(px)} at the open on {t[e]:%d-%b}"]
        if "stop" in rec:
            L_ += [f"🛑 SL       {_f(rec['stop'])}   ({_pct(rec['stop'], px)})", f"🎯 T1       {_f(rec['target'])}   ({_pct(rec['target'], px)})",
                   "🚪 Exit     SL / target, else at the close of the 10th session"]
        else:
            L_ += ["🚪 Exit     first close with RSI(3) above 50 (we send it that evening – sell next open), max 15 sessions"]
        msgs.append("\n".join(L_ + ["", WARN]))
    st["pending"] = still_p
    for book, live in (("open", True), ("paper_open", False)):
        keep = []
        for r in st[book]:
            (o, h, l, c), t = arr(r["key"])
            i = int(t.get_loc(pd.Timestamp(r["day"]))) if pd.Timestamp(r["day"]) in t else None
            if i is None:
                keep.append(r); continue
            X = series(o, h, l, c); res = simulate(o, h, l, c, X, i, r["rule"])
            if res is None:
                j = len(c) - 1; r["last"] = round(c[j], 2); keep.append(r); continue
            j, px, why = res
            s = RULES[r["rule"]][0]; ent = o[i + 1]; ret = s * (px / ent - 1)
            r.update(entry=round(ent, 2), exit=round(px, 2), exit_day=str(t[j].date()), exit_reason=why, ret=round(ret, 4), sessions=int(j - i))
            st["closed" if live else "paper_closed"] = (st["closed" if live else "paper_closed"] + [r])[-500:]
            if live:
                msgs.append("\n".join([f"{'✅' if ret > 0 else '❌'} EXIT – {r['symbol']} BUY  ·  cash swing, dip-buy {r['rule']}", LINE,
                                       f"Exit     {_f(px)} on {t[j]:%d-%b} ({why})" + (" – sell at tomorrow's open" if "RSI" in why else ""),
                                       f"Entry    {_f(ent)} · {int(j - i)} sessions",
                                       f"Result   {100 * ret:+.2f}% · ₹{(px - ent) * s * QTY:,.0f} per {QTY} shares before costs", "", WARN]))
        st[book] = keep
    # 2. new signals on the last session
    held = {r["key"] for b in ("pending", "open", "paper_open") for r in st[b]}
    found = []
    for k in keys:
        (o, h, l, c), t = arr(k)
        if not len(t) or t[-1] != last:
            continue
        i = len(c) - 1
        if not clean(c, i):
            continue
        X = series(o, h, l, c)
        for rid in RULES:
            if signal(X, c, i, rid):
                s, p, x, nd, rn = RULES[rid][:5]
                found.append(dict(key=k, symbol=str(sym[k]), rule=rid, day=str(last.date()), close=round(c[i], 2), atr=round(X["atr"][i], 2),
                                  dev=abs(c[i] / X["sma"][p][i] - 1), down=X[f"run{s}"][i], rsi=round(X["rsi"][rn][i], 1)))
                break                                            # one rule per stock (first in B1..S2 order)
    open_live = len(st["open"]) + len(st["pending"])
    new = 0
    for f in sorted(found, key=lambda z: (not RULES[z["rule"]][8], -z["dev"])):
        sid = f"{f['key']}|{f['day']}"
        if sid in st["seen"] or f["key"] in held:
            continue
        st["seen"] = (st["seen"] + [sid])[-3000:]; held.add(f["key"])
        if RULES[f["rule"]][8] and new < MAX_NEW and open_live < MAX_OPEN:
            st["pending"].append(f); msgs.extend(call_msgs(f)); new += 1; open_live += 1
        else:
            f["paper_reason"] = "paper rule" if not RULES[f["rule"]][8] else "limit reached (max new / open)"
            st["paper_open"].append(f)
    st["last_found"] = [dict(symbol=f["symbol"], rule=f["rule"]) for f in found]; st["asof"] = str(last.date())
    return st
