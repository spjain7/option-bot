"""NSE CASH POSITIONAL BUY – scored 50-day breakout (EXPERIMENTAL, live from 10-Nov-2026 on the owner's instruction
"we need all calls live first"). BUY ONLY. ALERTS ONLY.

Research: exp/cash-equity-engine, research/cashq (buy_events.py / buy_score.py / BUY_ENGINE.md), official NSE bhavcopies
2005-26, delisted stocks included, delivery costs 0.393 %. Score >= 70 after costs: 2020-26 461 trades, 34.5 % winners,
T1 reached 48.8 %, +0.35R per trade, PF 1.65; 2015-19 +0.28R; 2005-14 +0.44R. WEAK SPOTS: only ~1 trade in 3 wins (a few
large winners pay for many small losses) and 2024 −0.55R, 2025 −0.22R, 2026 −0.06R. No live record yet -> EXPERIMENTAL.

Rules (identical to the research code; parity checked in tests/test_cash_breakout.py):
  universe  60-session median turnover (to yesterday) >= ₹25 cr, close >= ₹50, >= 250 sessions of history
  signal    first close above the 50-session high in 5 sessions
  score     relative strength (126-day return percentile) >= .85 -> 35 / >= .70 -> 22 / >= .50 -> 10
            ADX(14) >= 30 -> 25 / >= 22 -> 15 / >= 16 -> 6 · ATR10/ATR50 yesterday <= .85 -> 20 / <= 1.0 -> 10
            close not in the top 15 % of the day's range -> 10 · share of stocks above EMA50 >= .55 -> 10 / >= .40 -> 5
  call      score >= MIN_SCORE (70), only when no earlier breakout trade of the stock is still running (busy_mask).
            Entry next session's open,
            stop 3 ATR below the entry, T1 +1R, T2 +2R (information), exit on a close below EMA50 (sell next open) or after
            250 sessions. Tracked daily: high / low since entry, T1 / T2 / stop / exit, P&L for 100 shares.
18-Nov-2026 (owner: "only one cash call while many stocks move 10/20 %", chose A + C): two more BUY setups, same entry /
stop / exit / tracking, one call per stock (priority BO50 > HI52VOL > MOMBURST), one position per stock per setup (busy mask):
  HI52VOL   new 252-day closing high with volume >= 1.5x the 20-day average, first in 20 sessions
            backtest 2005-26 4,051 trades, 36 % won, +0.24R; 2005-14 +0.26 · 2015-19 +0.04 · 2020-26 +0.29; 2025 +0.04, 2026 +0.06
  MOMBURST  day >= +4 %, volume > yesterday and >= 1.5x, close in the top 30 % of the range, < 8 % up in the 5 days before,
            above EMA50, 6-month RS top 15 %   backtest 2,054 trades, 32 % won, +0.25R; +0.21 / +0.08 / +0.32; 2026 +0.21
  (research/cashq/swing_movers_pos.py on exp/cash-equity-engine). CASHSTOCK_SETUPS (default "BO50,MOMBURST") switches them.
6-Dec-2026 (owner: "too many cash calls – strict, and close the setup that is losing"): 30 calls in 3 weeks (27 still open).
  HI52VOL switched OFF for new calls: 15 live calls, 1 closed at -1.09R, the 14 open ones -1.54R in total at the 4-Dec close
  (MOMBURST +2.45R, BO50 +0.37R over the same weeks). Open HI52VOL calls keep being tracked to their normal exit.
  At most MAX_NEW_PER_DAY new breakout calls per evening (BO50 by score first, then MOMBURST by 6-month strength) and none while
  MAX_OPEN breakout calls are open or pending.
"""
import os
import numpy as np
import pandas as pd

MIN_TURNOVER, MIN_PRICE, MIN_HIST = 25e7, 50.0, 250
MIN_SCORE, STOP_ATR, MAX_SESSIONS, QTY = 70, 3.0, 250, 100
MAX_NEW_PER_DAY, MAX_OPEN = 1, 12
DEFAULT_SETUPS = "BO50,MOMBURST"                           # 6-Dec-2026: HI52VOL off (losing live)
VERSION = "cash-bo-0.2 (CASHQ-BUY + HI52VOL + MOMBURST, experimental)"
WARN = "Alert only – no auto trade. Not investment advice."
LINE = "━━━━━━━━━━━━━━"


def _w(x, n):
    return x.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def _atr(h, l, c, n):
    pc = c.shift(1)
    return _w(np.maximum(h - l, np.maximum((h - pc).abs(), (l - pc).abs())), n)


def _adx(h, l, c, n=14):
    up, dn = h.diff(), -l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0); mdm = dn.where((dn > up) & (dn > 0), 0.0)
    a = _atr(h, l, c, n)
    pdi, mdi = 100 * _w(pdm, n) / a, 100 * _w(mdm, n) / a
    return _w(100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan), n)


def wide(A):
    idx = pd.DatetimeIndex(sorted({t for d in A.values() for t in d["time"]}))
    W = {f: pd.DataFrame({k: pd.Series(d[f].values.astype(float), index=pd.DatetimeIndex(d["time"])) for k, d in A.items()}).reindex(idx)
         for f in ("open", "high", "low", "close", "volume")}
    W["symbol"] = pd.Series({k: str(d["symbol"].iloc[-1]) for k, d in A.items()})
    return W


def features(W):
    o, h, l, c, v = (W[x] for x in ("open", "high", "low", "close", "volume"))
    F = dict(W)
    to60 = (c * v).rolling(60, min_periods=40).median().shift(1)
    F["elig"] = (to60 >= MIN_TURNOVER) & (c >= MIN_PRICE) & (c.notna().cumsum() >= MIN_HIST) & c.notna()
    F["turnover_cr"] = to60 / 1e7
    F["atr"] = _atr(h, l, c, 14)
    F["adx"] = _adx(h, l, c, 14)
    F["ema50"] = c.ewm(span=50, adjust=False, min_periods=50).mean()
    hi50 = c > h.shift(1).rolling(50).max()
    F["signal"] = hi50 & ~hi50.shift(1).rolling(5, min_periods=1).max().fillna(0).astype(bool) & F["elig"]
    F["rs126"] = (c / c.shift(126) - 1).where(F["elig"]).rank(axis=1, pct=True)
    F["tight"] = (_atr(h, l, c, 10) / _atr(h, l, c, 50)).shift(1)
    F["clv"] = (c - l) / (h - l).replace(0, np.nan)
    F["breadth50"] = ((c > F["ema50"]) & F["elig"]).sum(axis=1) / F["elig"].sum(axis=1).replace(0, np.nan)
    # 18-Nov-2026 (owner chose A + C): two more BUY setups with the same entry / stop / exit (research/cashq/swing_movers_pos.py)
    vx = v / v.rolling(20).mean().shift(1)
    F["volx"] = vx
    hi252 = (c >= c.rolling(252, min_periods=240).max()) & (vx >= 1.5)
    F["sig_HI52VOL"] = hi252 & ~hi252.shift(1).rolling(20, min_periods=1).max().fillna(0).astype(bool) & F["elig"]
    pc = c.shift(1)
    F["day_ret"] = c / pc - 1
    F["sig_MOMBURST"] = ((F["day_ret"] >= 0.04) & (v > v.shift(1)) & (vx >= 1.5) & (F["clv"] >= 0.7) & (pc / c.shift(6) - 1 < 0.08)
                         & (c > F["ema50"]) & (F["rs126"] >= 0.85) & F["elig"])
    return F


def busy_mask(F, sig_key="signal"):
    """Research parity: the backtest holds ONE position per stock – a breakout signal that comes while an earlier breakout
    trade of the same stock is still running (any score) was never a trade there (2026: 241 signals with score >= 70 vs 64
    tested trades). Replays every signal of the loaded window with the research exits (stop 3 ATR, close below EMA50 ->
    next open, 250 sessions) and returns a frame that is True where a signal must be ignored."""
    sig = F[sig_key].fillna(False).astype(bool)
    out = pd.DataFrame(False, index=sig.index, columns=sig.columns)
    n = len(sig.index)
    for k in sig.columns[sig.values.any(axis=0)]:
        s = sig[k].values
        o, h, l, c, e, a = (F[f][k].values for f in ("open", "high", "low", "close", "ema50", "atr"))
        b = np.zeros(n, bool)
        t = 0
        while t < n - 1:
            if not s[t] or not a[t] > 0:
                t += 1; continue
            en = t + 1
            if not (h[en] > l[en]):                       # locked / no trade next session: no entry
                t += 1; continue
            st_ = o[en] - STOP_ATR * a[t]
            j = en
            while j < n:
                if np.isnan(o[j]):
                    j += 1; continue
                if (j > en and o[j] <= st_) or l[j] <= st_ or j - en + 1 >= MAX_SESSIONS:
                    break
                if c[j] < e[j]:
                    if j + 1 < n and not np.isnan(o[j + 1]):
                        j += 1; break
                j += 1
            j = min(j, n - 1)
            b[en:j + 1] = True                            # signals from the entry day to the exit day are ignored
            t = j + 1
        out[k] = b
    return out


def score_parts(rs, adx, tight, clv, breadth):
    p = dict(rs=35 if rs >= 0.85 else 22 if rs >= 0.70 else 10 if rs >= 0.50 else 0,
             trend=25 if adx >= 30 else 15 if adx >= 22 else 6 if adx >= 16 else 0,
             base=20 if tight <= 0.85 else 10 if tight <= 1.0 else 0,
             entry=10 if clv <= 0.85 else 0,
             breadth=10 if breadth >= 0.55 else 5 if breadth >= 0.40 else 0)
    return p, sum(p.values())


SETUPS = ("BO50", "HI52VOL", "MOMBURST")                 # call priority when one stock fires more than one on the same day
SIG_KEY = {"BO50": "signal", "HI52VOL": "sig_HI52VOL", "MOMBURST": "sig_MOMBURST"}


def candidates(F, day=None, setup="BO50"):
    """All signals of `setup` on `day` (default: the last session) with their score, best first."""
    idx = F["close"].index
    i = len(idx) - 1 if day is None else idx.get_loc(pd.Timestamp(day))
    sk = SIG_KEY[setup]; bk = "busy" if setup == "BO50" else f"busy_{setup}"
    if bk not in F:
        F[bk] = busy_mask(F, sk)
    row = F[sk].iloc[i].fillna(False).astype(bool) & ~F[bk].iloc[i]
    out = []
    for k in row.index[row.values]:
        g = lambda f: float(F[f][k].iloc[i])
        vals = dict(rs=g("rs126"), adx=g("adx"), tight=g("tight"), clv=g("clv"), breadth=float(F["breadth50"].iloc[i]))
        if any(not np.isfinite(x) for x in vals.values()) or not g("atr") > 0:
            continue
        parts, sc = score_parts(**vals)
        out.append(dict(key=k, setup=setup, symbol=F["symbol"][k], day=str(idx[i].date()), close=round(g("close"), 2), atr=round(g("atr"), 2),
                        ema50=round(g("ema50"), 2), score=int(sc), parts=parts, rs126=round(vals["rs"], 3), adx=round(vals["adx"], 1),
                        tight=round(vals["tight"], 2), clv=round(vals["clv"], 2), breadth50=round(vals["breadth"], 2),
                        turnover_cr=round(g("turnover_cr"), 1),
                        **({} if setup == "BO50" else dict(volx=round(g("volx"), 2), day_ret=round(g("day_ret"), 4)))))
    return sorted(out, key=lambda r: -r["score"])


def _f(x):
    return f"{x:,.2f}"


def inr(x):
    """Indian digit grouping: 191760 -> 1,91,760."""
    neg = x < 0; n = f"{abs(round(x)):d}"
    if len(n) > 3:
        head, tail = n[:-3], n[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        n = ",".join(parts + [tail])
    return ("−₹" if neg else "₹") + n


TITLE = {"BO50": "scored 50-day breakout", "HI52VOL": "52-week high on volume", "MOMBURST": "momentum burst (strong stock)"}
# research/cashq/swing_movers_pos.py: same entry / stop / exit as below, NSE bhavcopies 2005-26, delivery costs 0.393 %
RECORD = {
    "BO50": dict(n="461", period="2020-26 (score ≥ 70)", win="34%", avg="+0.35R", extra="T1 reached 49% · PF 1.65", recent="2024-26 negative"),
    "HI52VOL": dict(n="4,051", period="2005-26", win="36%", avg="+0.24R (+2.3%)", extra="2005-14 +0.26R · 2015-19 +0.04R · 2020-26 +0.29R",
                    recent="2024 −0.12R · 2025 +0.04R · 2026 +0.06R"),
    "MOMBURST": dict(n="2,054", period="2005-26", win="32%", avg="+0.25R (+2.9%)", extra="2005-14 +0.21R · 2015-19 +0.08R · 2020-26 +0.32R",
                     recent="2024 −0.26R · 2025 −0.06R · 2026 +0.21R")}


def _pct(a, b):
    return f"{100 * (a / b - 1):+.1f}%"


def call_msgs(c):
    """two messages per call (3-Dec-2026 owner): 1) levels only, 2) positional / experimental label, why and backtest record."""
    setup = c.get("setup", "BO50")
    risk = STOP_ATR * c["atr"]
    ref = c["close"]
    sl, t1, t2 = ref - risk, ref + risk, ref + 2 * risk
    p = c["parts"]
    day = f"{pd.Timestamp(c['day']):%d-%b}"
    if setup == "BO50":
        why = [f"• First close above its 50-day high in 5 sessions ({day})",
               f"• Score {c['score']}/100 (a rank, not a probability)",
               f"• Stronger than {100 * c['rs126']:.0f}% of liquid stocks over 6 months",
               f"• Trend ADX {c['adx']:.0f} · tight base before the move (ATR10/50 {c['tight']:.2f})",
               f"• Closed at {100 * c['clv']:.0f}% of the day's range · {100 * c['breadth50']:.0f}% of stocks above their 50-day EMA"]
    elif setup == "HI52VOL":
        why = [f"• New 52-week closing high on {day} (first in 20 sessions)",
               f"• Volume {c['volx']:.1f}× its 20-day average · day {100 * c['day_ret']:+.1f}%",
               f"• Stronger than {100 * c['rs126']:.0f}% of liquid stocks over 6 months · ADX {c['adx']:.0f}"]
    else:
        why = [f"• Up {100 * c['day_ret']:.1f}% on {day}, closed near the high ({100 * c['clv']:.0f}% of the range)",
               f"• Volume {c['volx']:.1f}× its 20-day average and above yesterday's",
               f"• Top {100 - 100 * c['rs126']:.0f}% for 6-month strength · above the 50-day EMA · ADX {c['adx']:.0f}"]
    R = RECORD[setup]
    levels = "\n".join([                                       # 3-Dec-2026 owner: first message = levels only
        f"🟢 BUY {c['symbol']}  ·  NSE cash",
        LINE,
        f"▶️ Entry   tomorrow's open  (ref. {_f(ref)})",
        f"🛑 SL      {_f(sl)}   ({_pct(sl, ref)})",
        f"🎯 T1      {_f(t1)}   ({_pct(t1, ref)})",
        f"🎯 T2      {_f(t2)}   ({_pct(t2, ref)})",
        "🚪 Exit    SL, or next open after a close below the 50-day EMA",
        f"📦 Qty     {QTY} shares ≈ {inr(QTY * ref)}  ·  risk {inr(QTY * risk)}"])
    why_msg = "\n".join([                                      # second message = positional / experimental label + why + record
        f"📌 {c['symbol']} BUY – positional (delivery, CNC)",
        f"🧪 EXPERIMENTAL – {TITLE[setup]}",
        LINE,
        "Why",
        *why,
        "",
        f"📊 Backtest ({R['period']}, after costs)",
        f"• {R['n']} trades · {R['win']} winners · average {R['avg']} per trade",
        f"• {R['extra']}",
        f"• Recent: {R['recent']}",
        "• About 1 trade in 3 wins – a few big winners pay for many small losses. BACKTEST ONLY, no live record yet.",
        "",
        "SL is 3 ATR below the actual fill; exact SL / targets are sent after the open (max hold 250 sessions).",
        WARN])
    return [levels, why_msg]


def _row(F, key, day):
    """(open, high, low, close, ema50) of `key` on `day` from the adjusted panel, or None."""
    if key not in F["close"].columns or pd.Timestamp(day) not in F["close"].index:
        return None
    i = F["close"].index.get_loc(pd.Timestamp(day))
    v = [float(F[f][key].iloc[i]) for f in ("open", "high", "low", "close", "ema50")]
    return None if not np.isfinite(v[0]) else v


def step(st, F, msgs):
    """One evening run: entries of pending calls, tracking of open calls, new calls. st: dict(pending, open, closed, seen)."""
    for k in ("pending", "open", "closed", "seen"):
        st.setdefault(k, [])
    idx = F["close"].index
    last = idx[-1]
    # 1. entries (first session after the signal day)
    keep = []
    for p in st["pending"]:
        after = idx[idx > pd.Timestamp(p["day"])]
        r = _row(F, p["key"], after[0]) if len(after) else None
        if not len(after):
            keep.append(p); continue
        if r is None:
            msgs.append(f"⛔ CANCELLED – {p['symbol']} BUY (cash positional, EXPERIMENTAL)\nNo trade on {after[0]:%d-%b}, so no entry.\n{WARN}")
            continue
        o = r[0]
        risk = STOP_ATR * p["atr"]
        rec = dict(p, entry=round(o, 2), entry_day=str(after[0].date()), stop=round(o - risk, 2), risk=round(risk, 2),
                   t1=round(o + risk, 2), t2=round(o + 2 * risk, 2), hi=round(o, 2), lo=round(o, 2), last=round(o, 2), sessions=0,
                   checked=str(pd.Timestamp(p["day"]).date()), t1_hit=False, t2_hit=False, exit_next_open=False, version=VERSION)
        st["open"].append(rec)
        msgs.append("\n".join([f"⚡ ENTRY – {p['symbol']} BUY  ·  cash positional (EXPERIMENTAL)", LINE,
                                f"✅ Filled   {_f(o)} at the open on {after[0]:%d-%b}",
                                f"🛑 SL       {_f(rec['stop'])}   ({_pct(rec['stop'], o)})",
                                f"🎯 T1       {_f(rec['t1'])}   ({_pct(rec['t1'], o)})",
                                f"🎯 T2       {_f(rec['t2'])}   ({_pct(rec['t2'], o)})",
                                "🚪 Exit     SL, or next open after a daily close below the 50-day EMA",
                                f"📦 Risk     {inr(QTY * risk)} per {QTY} shares", "", WARN]))
    st["pending"] = keep
    # 2. tracking
    still = []
    for r in st["open"]:
        days = idx[idx > pd.Timestamp(r["checked"])]
        done = None
        for d in days:
            b = _row(F, r["key"], d)
            if b is None:
                continue
            o, h, l, c, e50 = b
            r["checked"] = str(d.date())
            if r.get("exit_next_open") and str(d.date()) > r["entry_day"]:
                done = (o, d, "close below the 50-day EMA – sold at the next open"); break
            r["sessions"] += 1
            r["hi"], r["lo"], r["last"] = round(max(r["hi"], h), 2), round(min(r["lo"], l), 2), round(c, 2)
            if str(d.date()) > r["entry_day"] and o <= r["stop"]:
                done = (o, d, "stop-loss (gap down at the open)"); break
            if l <= r["stop"]:
                done = (r["stop"], d, "stop-loss"); break
            for tk, lab in (("t1", "T1 (1R)"), ("t2", "T2 (2R)")):
                if not r[f"{tk}_hit"] and h >= r[tk]:
                    r[f"{tk}_hit"] = True
                    msgs.append("\n".join([f"🎯 {lab} HIT – {r['symbol']} BUY  ·  cash positional (EXPERIMENTAL)",
                                            f"High {_f(h)} on {d:%d-%b} (target {_f(r[tk])}, entry {_f(r['entry'])}, {_pct(h, r['entry'])})",
                                            f"Open P&L at the close: {inr((c - r['entry']) * QTY)} per {QTY} shares",
                                            "Still holding – exit is the SL or a daily close below the 50-day EMA.", WARN]))
            if r["sessions"] >= MAX_SESSIONS:
                done = (c, d, "time exit (250 sessions)"); break
            if np.isfinite(e50) and c < e50:
                r["exit_next_open"] = True
                # 1-Jan-2027 owner: "what is the meaning of this alert" – it is the EXIT of our earlier BUY, not a new short
                msgs.append("\n".join([f"🔔 EXIT YOUR BUY – {r['symbol']} · sell at tomorrow's open",
                                        f"(cash positional, EXPERIMENTAL – closes the BUY sent on {pd.Timestamp(r['entry_day']):%d-%b} at {_f(r['entry'])})",
                                        "",
                                        f"Why: it closed at {_f(c)} on {d:%d-%b}, below its 50-day average ({_f(e50)}) – the up-trend has weakened, "
                                        "and this strategy's rule is to get out at the next open.",
                                        f"Result so far: {_pct(c, r['entry'])} · {inr((c - r['entry']) * QTY)} per {QTY} shares "
                                        f"({'profit – book it' if c > r['entry'] else 'loss – exit to limit it'})",
                                        "Only for those who bought on that call. This is NOT a short-sell call.",
                                        WARN]))
        if done:
            px, d, why = done
            pnl = (px - r["entry"]) * QTY
            R = (px - r["entry"]) / r["risk"]
            r.update(exit=round(px, 2), exit_day=str(d.date()), exit_reason=why, R=round(R, 3), pnl_100=round(pnl))
            st["closed"] = (st["closed"] + [r])[-400:]
            msgs.append("\n".join([f"{'✅' if pnl > 0 else '❌'} EXIT – {r['symbol']} BUY  ·  cash positional (EXPERIMENTAL)", LINE,
                                    f"Exit     {_f(px)} on {d:%d-%b} ({why})",
                                    f"Entry    {_f(r['entry'])} on {pd.Timestamp(r['entry_day']):%d-%b} · {r['sessions']} sessions",
                                    f"Result   {_pct(px, r['entry'])} · {R:+.2f}R · {inr(pnl)} per {QTY} shares before costs",
                                    f"Range    high {_f(r['hi'])} ({_pct(r['hi'], r['entry'])}) · low {_f(r['lo'])} ({_pct(r['lo'], r['entry'])})",
                                    "", WARN]))
        else:
            still.append(r)
    st["open"] = still
    # 3. new calls on the last session
    held = {r["key"] for r in st["open"]} | {p["key"] for p in st["pending"]}
    cands = candidates(F)
    st["last_candidates"] = [dict(symbol=c["symbol"], score=c["score"], close=c["close"], day=c["day"]) for c in cands]
    on = [x.strip() for x in os.getenv("CASHSTOCK_SETUPS", DEFAULT_SETUPS).split(",") if x.strip() in SETUPS]
    n_open = len(st["open"]) + len(st["pending"]); n_new = 0
    for setup in [x for x in SETUPS if x in on]:              # 18-Nov: BO50 first, then 52-week high, then momentum burst
        cs = cands if setup == "BO50" else candidates(F, setup=setup)
        if setup != "BO50":
            st.setdefault("last_candidates_by_setup", {})[setup] = [dict(symbol=c["symbol"], close=c["close"], day=c["day"]) for c in cs]
            cs = sorted(cs, key=lambda z: -float(z.get("rs126") or 0))
        else:
            cs = sorted(cs, key=lambda z: -float(z.get("score") or 0))
        for c in cs:
            if n_new >= MAX_NEW_PER_DAY or n_open >= MAX_OPEN:
                st.setdefault("skipped_limit", []).append(dict(symbol=c["symbol"], setup=setup, day=c["day"]))
                st["skipped_limit"] = st["skipped_limit"][-200:]
                break
            sid = f"{c['key']}|{c['day']}" if setup == "BO50" else f"{c['key']}|{c['day']}|{setup}"
            if (setup == "BO50" and c["score"] < MIN_SCORE) or sid in st["seen"] or c["key"] in held:
                continue
            st["seen"] = (st["seen"] + [sid])[-2000:]
            st["pending"].append(c); held.add(c["key"]); n_new += 1; n_open += 1
            msgs.extend(call_msgs(c))
    st["asof"] = str(last.date())
    return st
