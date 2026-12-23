"""Telegram BUY/SELL alert engine – RSI extreme + candlestick reversal, 15-min / 1-hour / positional (3-hour).
MCX futures + NIFTY / BANKNIFTY futures. ALERTS ONLY: no orders, no auto-trading, no order code in this package.

  scan(api, master, now, state) -> (state, messages, report)
"""
import os
import pandas as pd
from crude import data as CD, indicators as I
from alerts import signals as S, breakout as BO, patterns as PT, report as RP, optfilter as OF, tradeplan as TP
from alerts import candle_setups as CS
PATTERN_TFS = ()               # OFF: chart-pattern calls failed once the exit-simulator bug was fixed (INST-PAT-001)

RSI_REVERSAL_CALLS = False   # off since 22-Oct-2026: the RSI-reversal rule lost money in every test (alerts/STATS.md,
                             # research/search). Volume-breakout alerts replace it. Set True to bring the old calls back.

MCX = ["CRUDEOIL", "NATURALGAS", "GOLD", "SILVER", "COPPER", "ZINC", "ALUMINIUM"]
NFO = ["NIFTY", "BANKNIFTY"]
ROLL_DAYS = {"MCX": 4, "NFO": 2}
TFS = (("15m", "FIFTEEN_MINUTE", 15, 25), ("1h", "ONE_HOUR", 60, 400), ("3h", None, 180, None))
WARN = "Alert only – no auto trade. Rule not proven profitable; not investment advice."


# ─────────────── sessions / candles ───────────────
def s_open(ex, t):
    return CD.hm(t, "09:00" if ex == "MCX" else "09:15")


def s_close(ex, t):
    return CD.session_close(t) if ex == "MCX" else CD.hm(t, "15:30")


def is_open(ex, now):
    return now.weekday() < 5 and s_open(ex, now) <= now <= s_close(ex, now)


def closed(df, ex, minutes, now, grace=60):
    if df is None or df.empty:
        return df
    end = df["time"].map(lambda t: min(t + pd.Timedelta(minutes=minutes), s_close(ex, t)))
    return df[end + pd.Timedelta(seconds=grace) <= now].reset_index(drop=True)


def positional_candles(h1c, ex, now):
    """MCX: fixed 3-hour blocks 09-12-15-18-21-close (crude/data.three_hour). NSE: 09:15-12:15 and 12:15-15:30."""
    if h1c is None or h1c.empty:
        return h1c
    if ex == "MCX":
        return CD.three_hour(h1c, now)
    d = h1c.copy()
    d["day"] = d["time"].dt.normalize()
    d["k"] = (d["time"] >= d["day"] + pd.Timedelta(hours=12, minutes=15)).astype(int)
    g = d.groupby(["day", "k"])
    out = g.agg(time=("time", "first"), open=("open", "first"), high=("high", "max"), low=("low", "min"),
                close=("close", "last"), volume=("volume", "sum"), n=("close", "size")).reset_index()
    out["end"] = out["day"] + pd.to_timedelta(["12:15:00" if k == 0 else "15:30:00" for k in out["k"]])
    out = out[(out["end"] + pd.Timedelta(seconds=60) <= now) & (out["n"] >= 2)]
    return out[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


# ─────────────── contracts & roll continuity ───────────────
def contracts(master, name, ex, now):
    m = master[(master["name"] == name) & (master["exch_seg"] == ex) & master["instrumenttype"].isin(["FUTCOM", "FUTIDX"])
               & (master["expiry_dt"] >= now.normalize())].sort_values("expiry_dt")
    if m.empty:
        return None
    rows = list(m.itertuples())
    k = next((i for i, r in enumerate(rows) if CD.trading_days_between(now.normalize(), r.expiry_dt) > ROLL_DAYS[ex]), None)
    if k is None:
        return None
    use = rows[k]
    tk = getattr(use, "tick", None)
    return dict(symbol=use.symbol, token=str(use.token), expiry=str(use.expiry_dt.date()), is_front=(k == 0), lot=int(use.lotsize),
                tick=float(tk) if tk is not None and tk == tk and tk > 0 else None,
                next_token=str(rows[k + 1].token) if k + 1 < len(rows) else None,
                prev_token=str(rows[0].token) if k > 0 else None)


def stitch_prev(nxt, front):
    """29-Oct fix: after rolling to next month's contract, its own history is short (COPPER 84 / ZINC 34 / ALUMINIUM 39 daily
    candles) and the daily breakout (needs 205) was never checked. Join the expiring contract's longer history before the
    switch day (the day after the expiring contract last traded more volume), shifted by the measured price gap on the
    day before the switch. -> (series, switch_day, gap) or (nxt, None, None) when it cannot be measured."""
    if nxt is None or front is None or nxt.empty or front.empty:
        return nxt, None, None
    m = front[["time", "close", "volume"]].merge(nxt[["time", "close", "volume"]], on="time", suffixes=("_f", "_n"))
    if len(m) < 10:
        return nxt, None, None
    m["day"] = m["time"].dt.normalize()
    v = m.groupby("day")[["volume_f", "volume_n"]].sum()
    days = list(v.index)
    lead = [d for d in days if v.at[d, "volume_f"] > v.at[d, "volume_n"]]
    sw = days[days.index(lead[-1]) + 1] if lead and days.index(lead[-1]) + 1 < len(days) else (days[0] if not lead else None)
    if sw is None:
        return nxt, None, None                           # the expiring contract still leads – nothing to stitch yet
    before = m[m["day"] < sw]
    ref = before[before["day"] == before["day"].max()] if len(before) else m[m["day"] == sw]
    gap = float((ref["close_n"] - ref["close_f"]).median())
    old = front[front["time"] < sw].copy()
    old[["open", "high", "low", "close"]] = old[["open", "high", "low", "close"]] + gap
    out = pd.concat([old, nxt[nxt["time"] >= sw]], ignore_index=True)
    return out.sort_values("time").drop_duplicates("time").reset_index(drop=True), sw, gap


def find_switch(front, nxt):
    """Most recent contract switch in a vendor-stitched front series, MEASURED from the overlap with the next
    contract's own data: at the first candle of a day, (next − front) jumps by (old − new). Returns list for
    crude.data.continuity, or [] if no clear switch."""
    if front is None or nxt is None or front.empty or nxt.empty:
        return []
    m = front[["time", "close"]].merge(nxt[["time", "close", "volume"]], on="time", suffixes=("_f", "_n"))
    if len(m) < 30:
        return []
    m["diff"] = m["close_n"] - m["close_f"]
    noise = m["diff"].diff().abs().median() or 1e-9
    firsts = m.index[m["time"].dt.normalize() != m["time"].dt.normalize().shift()]
    best = None
    for i in firsts:
        if i < 3 or i + 3 > len(m):
            continue
        step = m["diff"].iloc[i:i + 3].median() - m["diff"].iloc[i - 3:i].median()
        sc = abs(step) / noise
        if best is None or sc > best[0]:
            best = (sc, m.at[i, "time"], float(step), float(m.at[i, "close_f"]))
    if best and best[0] >= 6 and abs(best[2]) / best[3] >= 0.0005:
        return [(best[1], best[2], "measured")]
    return []


# ─────────────── messages ───────────────
def _f(x):
    return f"{x:,.2f}" if abs(x) < 1000 else f"{x:,.0f}"


LINE = "━━━━━━━━━━━━━━━━━━"
TFNAME = {"15m": "15-MIN (intraday)", "1h": "1-HOUR (intraday)", "3h": "POSITIONAL (3-hour candles)"}


def _lv(xs):
    return " · ".join(f"{_f(v)} ({n})" for v, n in xs) or "none nearby"


def _oi_line(oi):
    if not oi or oi.get("oi") is None:
        return "OI     : not available from the live quote"
    s = f"OI     : {oi['oi']:,.0f}"
    if oi.get("chg_pct") is None:
        return s + " · change: first reading this session (needs a 2nd scan 10-40 min later)"
    return s + f" ({oi['chg_pct']:+.2f}% in {oi['gap_min']:.0f} min, price {oi['d_price']:+.2f}) → {oi['label'] or 'flat – no clear buildup'}"


def _vol_line(sig, q):
    v = f"Volume : {sig['vol_x']}× usual for this time" if sig.get("vol_x") else "Volume : same-time comparison not available"
    if q and q.get("tradeVolume") is not None:
        v += f" · today {q['tradeVolume']:,.0f} lots"
    return v


def _why(sig, side, oi, sr_near):
    s = 1 if side == "BUY" else -1
    bits = [f"RSI {'dropped below 25 (oversold – sellers stretched)' if s > 0 else 'rose above 75 (overbought – buyers stretched)'}",
            f"the {sig['tf']} candle closed as {', '.join(p.split(' (')[0].lower() for p in sig['patterns'])}, showing "
            f"{'buyers pushing back from the lows' if s > 0 else 'sellers pushing back from the highs'}"]
    if sig.get("vol_x") and sig["vol_x"] >= 1.2:
        bits.append(f"on {sig['vol_x']}× normal volume (real participation)")
    elif sig.get("vol_x"):
        bits.append(f"but volume is only {sig['vol_x']}× normal (weaker confirmation)")
    if sr_near:
        bits.append(f"near {'support' if s > 0 else 'resistance'} {_f(sr_near[0])} ({sr_near[1]})")
    if oi and oi.get("label"):
        good = {"BUY": ("Short covering", "Long buildup"), "SELL": ("Long unwinding", "Short buildup")}[side]
        bits.append(f"OI shows {oi['label'].lower()}" + (" (supports the call)" if oi["label"] in good else " (does NOT support the call – caution)"))
    counter = (s > 0 and sig["trend"] == "DOWN") or (s < 0 and sig["trend"] == "UP")
    tail = (" This is a counter-trend reversal against the main " + sig["trend"].lower() + "trend, so risk is higher – smaller size.") if counter else ""
    return "Why this call: " + "; ".join(bits) + "." + tail


def call_msg(name, ex, c, sig, oi=None, q=None):
    side = sig["kind"]
    s = 1 if side == "BUY" else -1
    a = sig["atr"]
    lv = sig.get("levels") or dict(support=[], resistance=[])
    near = (lv["support"][:1] if s > 0 else lv["resistance"][:1])
    near = near[0] if near and abs(near[0][0] - sig["entry"]) <= 1.5 * a else None
    block = lv["resistance"] if s > 0 else lv["support"]
    warn = ""
    if block and s * (block[0][0] - sig["entry"]) < sig["risk"]:
        warn = f"\n⚠️ {'Resistance' if s > 0 else 'Support'} {_f(block[0][0])} ({block[0][1]}) comes before T1 – consider booking there."
    # 9-Nov (owner): same 2-message layout as every other call – CARD + WHY. Levels and logic unchanged.
    card = "\n".join([
        f"{'🟢 BUY' if s > 0 else '🔴 SELL'}  {name} FUT  ·  {TFNAME[sig['tf']]} RSI reversal",
        "━━━━━━━━━━━━━━",
        f"Entry   : {_f(sig['entry'] - 0.1 * a)} – {_f(sig['entry'] + 0.1 * a)}  (signal close {_f(sig['entry'])})",
        f"SL      : {_f(sig['sl'])}  ({'below' if s > 0 else 'above'} the reversal candles)",
        f"T1      : {_f(sig['t1'])}  (1R – book 50%, move SL to entry)",
        f"T2      : {_f(sig['t2'])}  (2R)",
        f"Lot     : {c.get('lot') or '-'}  ·  {pd.Timestamp(c['expiry']):%b} expiry  ·  {'MCX' if ex == 'MCX' else 'NSE'}"])
    why = "\n".join([
        f"📌 WHY – {name} {side} ({TFNAME[sig['tf']]})", "━━━━━━━━━━━━━━",
        f"• Chart   : {sig['tf']} candle {pd.Timestamp(sig['candle']):%d-%b %H:%M} (closed) – {', '.join(sig['patterns'])}",
        f"• RSI(14) : {sig['rsi_min'] if s > 0 else sig['rsi_max']:.1f} ({'oversold < 25' if s > 0 else 'overbought > 75'}) · now {sig['rsi']:.1f}",
        "• " + _vol_line(sig, q).replace("Volume :", "Volume  :", 1),
        "• " + _oi_line(oi).replace("OI     :", "OI      :", 1),
        f"• Trend   : {sig['trend']} (EMA20 {_f(sig['ema20'])} / EMA50 {_f(sig['ema50'])}" + (f", ADX {sig['adx']:.0f})" if sig.get("adx") else ")"),
        f"• Resistance: {_lv(lv['resistance'])}",
        f"• Support : {_lv(lv['support'])}",
        f"• Risk    : 1 : 2 · {_f(sig['risk'])} pts",
        f"• Exit    : SL or T2 · invalid if a candle closes {'below' if s > 0 else 'above'} {_f(sig['sl'])}"
        + (" · exit by session close" if sig["tf"] != "3h" else " · max 10 sessions, exit before expiry"),
        "• " + _why(sig, side, oi, near) + warn,
        WARN])
    return [card, why]


def watch_msg(name, ex, c, sig, oi=None, q=None):
    side = "BUY" if sig["kind"] == "WATCH_BUY" else "SELL"
    s = 1 if side == "BUY" else -1
    a = sig["atr"]
    lv = sig.get("levels") or dict(support=[], resistance=[])
    trig = sig["last_high"] if s > 0 else sig["last_low"]
    sl = (sig["swing_low3"] - 0.2 * a) if s > 0 else (sig["swing_high3"] + 0.2 * a)
    risk = max(s * (trig - sl), a)
    L = [f"🟡 WATCH {side} – {name} FUT | {TFNAME[sig['tf']]}", LINE,
         f"Contract : {c['symbol']} · expiry {pd.Timestamp(c['expiry']):%d-%b-%Y}",
         f"Price    : {_f(sig['close'])} · RSI(14) {sig['rsi']:.1f} ({'oversold < 25' if s > 0 else 'overbought > 75'})",
         f"No {'bullish' if s > 0 else 'bearish'} reversal candle yet – NOT a call.",
         f"Possible {side} if a {'bullish' if s > 0 else 'bearish'} reversal candle closes {'above' if s > 0 else 'below'} {_f(trig)}:",
         f"  SL ~{_f(trig - s * risk)} · T1 ~{_f(trig + s * risk)} · T2 ~{_f(trig + 2 * s * risk)} (final levels come with the call)", LINE,
         f"Resistance : {_lv(lv['resistance'])}",
         f"Support    : {_lv(lv['support'])}", LINE,
         _vol_line(sig, q), _oi_line(oi),
         f"Trend  : {sig['trend']}" + (f" (ADX {sig['adx']:.0f})" if sig.get("adx") else ""),
         f"Candle {pd.Timestamp(sig['candle']):%d-%b %H:%M} (closed).", WARN]
    return "\n".join(L)


OI_JUMP_MAX_PCT = 50.0      # a real OI change within 10-40 minutes is a few per cent


FEED_GRACE_MIN = 20         # minutes after the scheduled open before "no live data" is reported
EX_LABEL = {"MCX": "MCX", "NFO": "NSE"}


def feed_health(state, msgs, quotes, cmap, names, now):
    """10-Nov-2026 (Diwali Balipratipada: NSE closed, MCX morning closed, evening open from 17:00 – the engine scanned a
    frozen feed all day and stayed silent). Per exchange: when the session should be open for FEED_GRACE_MIN minutes and
    NO quote carries an exchange timestamp from the last 15 minutes, send ONE notice ("no live data – holiday / special
    session or feed problem; no calls until it resumes"); when live quotes are back, send ONE "resumed" notice.
    Information only – it never creates, blocks or changes a call."""
    hs = state.setdefault("feed", {})
    day = str(now.date())
    for ex in ("MCX", "NFO"):
        toks = [str(cmap[n]["token"]) for n, e in names if e == ex and n in cmap]
        if not toks or not is_open(ex, now) or (now - s_open(ex, now)).total_seconds() < FEED_GRACE_MIN * 60:
            continue
        times = [TP.quote_time(quotes.get(t)) for t in toks]
        times = [t for t in times if t is not None]
        live = any((now - t).total_seconds() <= 15 * 60 for t in times)
        h = hs.setdefault(ex, {})
        if h.get("day") != day:
            h.clear(); h["day"] = day
        if not live:
            h["dead_scans"] = h.get("dead_scans", 0) + 1
            if h["dead_scans"] >= 2 and not h.get("warned"):
                h["warned"] = str(now)
                last = max(times).strftime("%d-%b %H:%M") if times else "none received"
                msgs.append(f"⚠️ NO LIVE DATA – {EX_LABEL[ex]}\n"
                            f"No fresh exchange prices since the scheduled open (last exchange time: {last}). "
                            "Likely an exchange holiday / special session, otherwise a data-feed problem. "
                            f"No {EX_LABEL[ex]} calls can be made until live data resumes – a message follows when it does.")
                print(f"[feed] {ex}: no live quotes ({len(times)}/{len(toks)} timestamps, newest {last}) – notice sent")
        else:
            if h.get("warned") and not h.get("resumed"):
                h["resumed"] = str(now)
                msgs.append(f"✅ LIVE DATA RESUMED – {EX_LABEL[ex]} at {now:%H:%M}. Scanning as normal; the first candles after a "
                            "late open are shorter than usual.")
                print(f"[feed] {ex}: live quotes resumed")
            h["dead_scans"] = 0


def oi_reading(state, symbol, q, now):
    """Current OI from the live quote; change only vs this engine's own snapshot 10-40 min earlier (never invented)."""
    if not q or not isinstance(q.get("opnInterest"), (int, float)) or q["opnInterest"] <= 0:
        return None
    snaps = state.setdefault("oi", {})
    prev = snaps.get(symbol)
    out = dict(oi=float(q["opnInterest"]), chg_pct=None)
    if prev:
        gap = (now - pd.Timestamp(prev["time"])).total_seconds() / 60
        if 10 <= gap <= 40 and pd.Timestamp(prev["time"]).normalize() == now.normalize() and prev["oi"] > 0:
            ch = (out["oi"] - prev["oi"]) / prev["oi"] * 100
            if abs(ch) > OI_JUMP_MAX_PCT:
                # 10-Nov: CRUDEOIL quote OI 9,336 -> 933,600 (+9,900 %) when the feed resumed after the holiday morning
                # (stale value in other units). Not a build-up: no change / label from an impossible jump.
                print(f"[dq] {symbol} quote OI jump {ch:+.0f}% in {gap:.0f} min ignored (stale / unit change)")
                snaps[symbol] = dict(time=str(now), oi=out["oi"], ltp=q.get("ltp") or 0)
                return out
            dp = (q.get("ltp") or 0) - prev["ltp"]
            lab = ("Flat OI" if abs(ch) < 0.2 or dp == 0 else
                   ("Long buildup" if ch > 0 else "Short covering") if dp > 0 else ("Short buildup" if ch > 0 else "Long unwinding"))
            out.update(chg_pct=ch, gap_min=gap, d_price=dp, label=lab if lab != "Flat OI" else None)
    if not prev or (now - pd.Timestamp(prev["time"])).total_seconds() / 60 >= 10:
        snaps[symbol] = dict(time=str(now), oi=out["oi"], ltp=q.get("ltp") or 0)
    return out


def oi_eod_note(state, name, symbol, oi, now):
    """25-Nov-2026: last OI reading of each session per MCX commodity (Angel serves no MCX OI history, AB1012)."""
    book = state.setdefault("oi_eod", {}).setdefault(name, {})
    book[str(pd.Timestamp(now).date())] = [symbol, float(oi)]
    for k in sorted(book)[:-6]:
        del book[k]


def oi_prev_day_change(state, name, now):
    """Yesterday's OI change in % (last reading of the previous session vs the one before), same contract only; else None."""
    book = (state.get("oi_eod") or {}).get(name) or {}
    days = [d for d in sorted(book) if d < str(pd.Timestamp(now).date())]
    if len(days) < 2:
        return None
    (s1, a), (s2, b) = book[days[-2]], book[days[-1]]
    if s1 != s2 or not a or a <= 0:
        return None
    return (b / a - 1) * 100


# ─────────────── scan ───────────────
def new_state():
    return dict(schema=1, seen=[], active=[], last_eval={}, switches={}, day=None, history=[])


def scan(api, master, now, state, only=None):
    msgs, rep = [], dict(time=str(now), instruments={}, errors=[])
    try:
        CS.void_records(state)                             # 10-Nov: results built from bad data are excluded
    except Exception as e_:
        print(f"[setup] void skipped: {type(e_).__name__}: {e_}")
    d = str(now.date())
    if state.get("day", {}) is None or (state.get("day") or {}).get("date") != d:
        prev = state.get("day")
        if prev and not prev.get("eod_sent"):
            msgs.append(eod_msg(prev, state))
        state["day"] = dict(date=d, alerts=0, watches=0, startup_sent=False, eod_sent=False, outcomes=[])
    names = [(n, "MCX") for n in MCX] + [(n, "NFO") for n in NFO]
    if only:
        names = [x for x in names if x[0] in only]
    quotes, cmap = {}, {}
    for name, ex in names:
        if is_open(ex, now) or _just_closed(ex, now):
            cc = contracts(master, name, ex, now)
            if cc:
                cmap[name] = cc
    for ex in ("MCX", "NFO"):
        toks = [cmap[n]["token"] for n, e in names if e == ex and n in cmap]
        if toks:
            try:
                quotes.update(api.quotes({ex: toks}))
            except Exception as e:
                rep["errors"].append(f"quotes {ex}: {type(e).__name__}")
    try:
        feed_health(state, msgs, quotes, cmap, names, now)
    except Exception as e_:
        print(f"[feed] health check skipped: {type(e_).__name__}: {e_}")
    for name, ex in names:
        info = rep["instruments"].setdefault(name, {})
        if not is_open(ex, now) and not _just_closed(ex, now):
            info["status"] = "session closed"
            continue
        c = contracts(master, name, ex, now)
        if c is None:
            info["status"] = "no live contract"; rep["errors"].append(f"{name}: no contract"); continue
        info["contract"] = c["symbol"]
        frames = {}
        for tf, iv, mins, days in TFS[:2]:
            df = None
            for attempt in range(3):                       # Angel rate limit (AB1021) returns nothing -> wait and retry
                try:
                    df = api.candles(ex, c["token"], iv, now - pd.Timedelta(days=days), now + pd.Timedelta(minutes=attempt))   # new minute = bypass the per-run cache
                except Exception as e:
                    rep["errors"].append(f"{name} {tf}: {type(e).__name__}")
                if df is not None and not df.empty:
                    break
                if hasattr(api, "failfast") and api.failfast():     # Angel is blocking us: wait for the pause to end ONCE
                    if attempt == 2 or not (hasattr(api, "wait_clear") and api.wait_clear()):   # (29-Oct: index / MCX data was
                        break                                                               # skipped all day, breakouts missed)
                    continue
                if attempt < 2 and hasattr(api, "api"):
                    import time; time.sleep(2 + 2 * attempt)
            if df is None or df.empty:
                info[tf] = "NO DATA"; rep["errors"].append(f"{name} {tf}: no candles")
                try:
                    from alerts import funnel as FN_
                    FN_.note(state, f"{'MCX' if ex == 'MCX' else 'INDEX'} data", "data", key=f"{name}|{tf}|{now:%Y-%m-%d %H}", now=now)
                except Exception:
                    pass
                continue
            frames[tf] = df.sort_values("time").drop_duplicates("time").reset_index(drop=True)
        if not c["is_front"] and c.get("prev_token") and "1h" in frames:   # on next month's contract: join the older history
            try:
                # 22-Dec: the expiring contract's history only matters BEFORE the switch day, so its bars before today are
                # fetched once per day (disk copy shared by the job) instead of 400 days of hourly bars in every 15-min scan
                fr_ = (api._day_hist("candles", ex, c["prev_token"], "ONE_HOUR", now - pd.Timedelta(days=400), now.normalize())
                       if hasattr(api, "_day_hist") else api.candles(ex, c["prev_token"], "ONE_HOUR", now - pd.Timedelta(days=400), now))
                st_, sw_, gap_ = stitch_prev(frames["1h"], fr_)
                if sw_ is not None:
                    frames["1h"] = st_
                    info["roll"] = f"history before {sw_:%d-%b} from the expiring contract, shifted {gap_:+.1f}"
            except Exception as e_:
                print(f"[roll] {name} stitch skipped: {type(e_).__name__}: {e_}")
        full_1h = frames["1h"].copy() if "1h" in frames else None   # RAW 400-day history for breakouts (as in the backtest)
        if c["is_front"] and c["next_token"] and "1h" in frames:
            key = f"{c['symbol']}|{d}"
            if key not in state["switches"]:
                try:
                    nx = api.candles(ex, c["next_token"], "ONE_HOUR", now - pd.Timedelta(days=100), now)
                except Exception:
                    nx = None
                state["switches"] = {k: v for k, v in state["switches"].items() if k.endswith(d)}
                state["switches"][key] = [(str(t), s, q) for t, s, q in find_switch(frames["1h"], nx)]
            sw = [(pd.Timestamp(t), s, q) for t, s, q in state["switches"][key]]
            if sw and full_1h is not None:                 # breakouts: remove the roll jump, keep all history
                for t_, step, q_ in sw:
                    if q_ == "measured":
                        full_1h.loc[full_1h["time"] < t_, ["open", "high", "low", "close"]] -= step
            if sw:
                for tf in frames:
                    frames[tf] = CD.continuity(frames[tf], sw)
                for tf in frames:
                    frames[tf] = frames[tf][frames[tf]["time"] >= sw[0][0] - pd.Timedelta(days=60)]
                info["roll"] = f"switch {sw[0][0]:%d-%b} adjusted by {sw[0][1]:+.1f}"
        full_1h = closed(full_1h if full_1h is not None else frames.get("1h"), ex, 60, now)
        cl = {tf: closed(frames.get(tf), ex, m, now) for tf, _, m, _ in TFS[:2]}
        if cl.get("1h") is not None:
            cl["3h"] = positional_candles(cl["1h"], ex, now)
        _follow_up(state, msgs, name, ex, cl.get("15m"), now)
        q = quotes.get(c["token"])
        oi = oi_reading(state, c["symbol"], q, now)
        info["oi"] = "n/a" if not oi else f"{oi['oi']:,.0f}" + ("" if oi.get("chg_pct") is None else f" ({oi['chg_pct']:+.2f}%)")
        if oi and ex == "MCX":
            oi_eod_note(state, name, c["symbol"], oi["oi"], now)
        _breakouts(state, msgs, info, name, ex, c, full_1h, cl.get("15m"), now, oi, q, sw_day=_switch_day(state, c, d), master=master, api=api)
        try:                                                     # 23-Dec: open calls on an expired contract follow the current one
            RP.roll_marks(state, name, ex, c, now)
        except Exception as e_:
            print(f"[report] mark roll {name} skipped: {type(e_).__name__}: {e_}")
        if ex == "MCX" and name in ("GOLD", "SILVER"):          # 6-Nov MCXD-002: intraday day-trend continuation – SHADOW only
            try:
                from alerts import mcx_dtc as DTC
                dd_ = BO.daily_candles(full_1h, None)
                dd_ = dd_[dd_["time"].dt.normalize() < now.normalize()] if dd_ is not None else None
                DTC.track(state, name, q, now, msgs)
                info["dtc"] = DTC.run(state, msgs, name, c, cl.get("15m"), full_1h, dd_, q, now,
                                      oi_prev=oi_prev_day_change(state, name, now)).get("why")
            except Exception as e_:
                print(f"[mcx-dtc] {name} skipped: {type(e_).__name__}: {e_}")
        if ex != "MCX" and name in ("NIFTY", "BANKNIFTY"):    # 22-Dec (owner "yes add"): 12:15 day-trend, EXPERIMENTAL
            try:
                from alerts import idx_dtc as IDTC
                dd_ = BO.daily_candles(full_1h, None)
                dd_ = dd_[dd_["time"].dt.normalize() < now.normalize()] if dd_ is not None else None
                IDTC.track(state, name, q, now, msgs)
                info["idx_dtc"] = IDTC.run(state, msgs, name, c, cl.get("15m"), full_1h, dd_, q, now).get("why")
            except Exception as e_:
                print(f"[idx-dtc] {name} skipped: {type(e_).__name__}: {e_}")
        try:                                               # 4-Nov: MFE / MAE of open calls on this contract (live ledger)
            RP.track_excursions(state, c["token"], cl.get("15m"), "15-min candle highs/lows")
        except Exception as e_:
            print(f"[ledger] {name} excursion update skipped: {type(e_).__name__}: {e_}")
        try:                                               # 29-Oct (owner): 1H BIG MOVE watch – information only, not a call
            from alerts import watch1h as W1
            sd = _switch_day(state, c, d)
            if name in _positional_only():                 # 17-Nov: aluminium – no intraday messages
                info["watch1h"] = "off: weekly / monthly only"
            elif sd is None or (now.normalize() - sd).days > 3:
                lab_ = None
                if full_1h is not None and len(full_1h):              # 30-Oct: OI over the hour from the live 1-minute OI
                    from alerts import four_hour as FH
                    b_ = full_1h.iloc[-1]
                    co_ = FH.candle_oi(api, ex, c["token"], b_["time"], pd.Timestamp(b_["time"]) + pd.Timedelta(hours=1),
                                       float(b_["close"]) - float(b_["open"]))
                    lab_ = (co_ or {}).get("label")
                info["watch1h"] = "sent" if W1.check(state, msgs, name, "MCX" if ex == "MCX" else "INDEX", full_1h, now,
                                                     oi=lab_ or (oi or {}).get("label")) else "none"
        except Exception as e_:
            print(f"[watch1h] {name} skipped: {type(e_).__name__}: {e_}")
        for tf, _, mins, _ in TFS:
            if not RSI_REVERSAL_CALLS:
                break
            dfc = cl.get(tf)
            if dfc is None or len(dfc) < 60:
                info[tf] = f"insufficient candles ({0 if dfc is None else len(dfc)})"; continue
            last = str(dfc["time"].iloc[-1])
            k = f"{name}|{tf}"
            if state["last_eval"].get(k) == last:
                info[tf] = f"no new candle (last {last[5:16]})"; continue
            state["last_eval"][k] = last
            age = (now - min(dfc["time"].iloc[-1] + pd.Timedelta(minutes=mins), s_close(ex, dfc["time"].iloc[-1]))).total_seconds() / 60
            if is_open(ex, now) and age > max(2 * mins, 40) and tf != "3h":
                info[tf] = f"STALE (last candle ended {age:.0f} min ago)"; continue
            sig = S.evaluate(dfc, tf, cl.get("1h"))
            info[tf] = f"{sig['kind'] or 'none'} · RSI {sig.get('rsi')} · {sig.get('why', ', '.join(sig.get('patterns', [])))}"
            sid = f"{k}|{last}|{sig['kind']}"
            if sig.get("suppressed"):
                state["day"]["suppressed"] = state["day"].get("suppressed", 0) + 1
                print(f"[suppressed] {name} {tf} {sig['why']}")
            if not sig["kind"] or sid in state["seen"]:
                continue
            state["seen"] = (state["seen"] + [sid])[-2000:]
            if sig["kind"] in ("BUY", "SELL") and oi and oi.get("label") in {"BUY": ("Short buildup", "Long unwinding"), "SELL": ("Long buildup", "Short covering")}[sig["kind"]]:
                info[tf] += f" | suppressed: OI {oi['label']} contradicts {sig['kind']}"
                state["day"]["suppressed"] = state["day"].get("suppressed", 0) + 1
                continue
            if sig["kind"] in ("BUY", "SELL"):
                # adjusted history never changes the signal candle itself (offset 0 after the last switch)
                msgs.extend(call_msg(name, ex, c, sig, oi, q))
                state["day"]["alerts"] += 1
                state["active"].append(dict(id=sid, name=name, ex=ex, tf=tf, side=sig["kind"], entry=sig["entry"], sl=sig["sl"],
                                            t1=sig["t1"], t2=sig["t2"], time=last, t1_hit=False, contract=c["symbol"], expiry=c["expiry"]))
            else:
                msgs.append(watch_msg(name, ex, c, sig, oi, q))
                state["day"]["watches"] += 1
    try:                                                   # stock futures – never allowed to break the MCX/index alerts
        import sys
        from alerts import stocks as STK
        STK.scan(api, master, now, state, msgs, rep, sys.modules[__name__])
    except Exception as e:
        rep["errors"].append(f"stock futures scan failed: {type(e).__name__}: {str(e)[:100]}")
    if not state["day"]["startup_sent"] and now.hour >= 8 and any(is_open(e, now) for e in ("MCX", "NFO")):
        msgs.insert(0, startup_msg(now, rep))
        state["day"]["startup_sent"] = True
    if is_open("MCX", now):                                # 10-Nov: LIVE trigger / stop / target messages for MCX hammer setups
        try:
            CS.live_watch(state, msgs, api, now, ex="MCX")
        except Exception as e_:
            print(f"[setup] MCX live watch skipped: {type(e_).__name__}: {e_}")
    try:                                                   # 30-Oct: 4-hour calls – stop / target / time exits on the live price
        from alerts import four_hour as FH
        FH.track(state, msgs, api, now, is_open)
    except Exception as e_:
        print(f"[4h] tracking skipped: {type(e_).__name__}: {e_}")
    try:                                                   # 30-Oct: high / low after every open call (one quote call per exchange)
        for seg_, ex_ in (("NSE", "NFO"), ("MCX", "MCX")):
            if not is_open(ex_, now):
                continue
            tk_ = sorted({r["mark_key"] for r in state.get("ledger", []) if r["seg"] == seg_ and r["status"] == "OPEN" and r.get("mark_key")})
            if tk_:
                RP.track(state, api.quotes({ex_: tk_}) or {}, now)
    except Exception as e_:
        print(f"[report] tracking skipped: {type(e_).__name__}: {e_}")
    try:                                                   # 17-Nov owner: Angel candles work after the close too
        from alerts import four_hour as FH2
        FH2.late_activate(state, msgs, api, now)
        n_bf = RP.backfill_hilo(state, api, now)
        if n_bf:
            print(f"[report] high / low filled from candles for {n_bf} call(s)")
    except Exception as e_:
        print(f"[report] high / low backfill skipped: {type(e_).__name__}: {e_}")
    # end-of-day call reports (table image + text): Index + Stock after the NSE close, MCX after the MCX close
    for seg, ex, flag in (("NSE", "NFO", "rep_nse"), ("MCX", "MCX", "rep_mcx")):
        if state["day"].get(flag) or now.weekday() >= 5 or is_open(ex, now) or not _after_close(ex, now):
            continue
        state["day"][flag] = True
        try:
            toks = sorted({r["mark_key"] for r in state.get("ledger", []) if r["seg"] == seg and r["status"] == "OPEN" and r.get("mark_key")})
            qq = api.quotes({ex: toks}) if toks else {}
            marks = {t: qq.get(t) for t in toks}
            msgs += RP.build(state, seg, now, marks, os.getenv("ALERTS_STATE_DIR", "state/alerts"))
        except Exception as e:
            rep["errors"].append(f"report {seg}: {type(e).__name__}: {str(e)[:80]}")
    try:                                                   # 6-Nov: signal funnel summary once a day after the MCX close
        from alerts import funnel as FN
        if not state["day"].get("funnel_sent") and now.weekday() < 5 and not is_open("MCX", now) and _after_close("MCX", now):
            state["day"]["funnel_sent"] = True
            fm = FN.summary(state, d)
            if fm:
                msgs.append(fm)
    except Exception as e_:
        print(f"[funnel] summary skipped: {type(e_).__name__}: {e_}")
    try:                                                   # 1H BIG MOVE watch: end-of-day summary per exchange
        from alerts import watch1h as W1
        for ex_, segs in (("NFO", ["INDEX"]), ("MCX", ["MCX"])):
            fk = f"watch1h_sum_{ex_}"
            if _just_closed(ex_, now) and not state["day"].get(fk):
                state["day"][fk] = True
                sm = W1.summary_msg(state, d, segs)
                if sm:
                    msgs.append(sm)
    except Exception as e_:
        print(f"[watch1h] summary skipped: {type(e_).__name__}: {e_}")
    if all(not is_open(ex, now) for ex in ("MCX", "NFO")) and now > CD.session_close(now) and not state["day"]["eod_sent"]:
        state["day"]["eod_sent"] = True                  # replaced by the call reports above
    return state, msgs, rep


def _after_close(ex, now):
    """True from 5 minutes after this exchange's close until midnight (NSE 15:30; MCX = the day's MCX close)."""
    if ex == "NFO":
        return now >= now.normalize() + pd.Timedelta(hours=15, minutes=35)
    try:
        return now > CD.session_close(now) + pd.Timedelta(minutes=5)
    except Exception:
        return now >= now.normalize() + pd.Timedelta(hours=23, minutes=35)


def _switch_day(state, c, d):
    sw = state["switches"].get(f"{c['symbol']}|{d}") or []
    return pd.Timestamp(sw[0][0]).normalize() if sw else None


from alerts import strategies as ST
SHADOW_ONLY = ST.shadow_bo()          # 4-Nov (owner: fewer, better calls): from the strategy registry – SELL breakouts (3h
                                      # negative after costs; daily / monthly < 30 trades) are logged with outcomes, not sent


def _promote_shadow_sells(state, msgs, name, ex, c, q, now, oi=None):
    """30-Oct (owner): open 3h SELL calls that were only logged today are sent now, with the current price, and tracked
    like every call (follow-ups, daily report)."""
    for p in state.get("bo_active", []):
        if p["name"] != name or p.get("shadow") != "3h SELL (log only, not sent)" or str(p.get("opened", ""))[:10] != str(now.date()):
            continue
        p.pop("shadow", None)
        ltp = float((q or {}).get("ltp") or 0) or None
        s_ = -1 if p["side"] == "SELL" else 1
        where = ""
        if ltp:
            if s_ * (ltp - p["stop"]) <= 0:
                where = " · ⚠️ price is already beyond the stop-loss – do not enter"
            elif s_ * (ltp - p["target"]) >= 0:
                where = " · price is already at the target – do not enter"
            else:
                where = f" · move so far {s_ * (ltp - p['entry']):+,.1f} pts"
        msgs.append(f"🔴 {'SELL' if s_ < 0 else 'BUY'} – {name} FUT ({ex}) · SWING (3-hour candles) · signal at {pd.Timestamp(p['opened']):%H:%M}\n"
                    f"Contract : {p.get('contract')}\n• Entry  : {p['entry']:,.2f}\n• Stop-loss : {p['stop']:,.2f}\n• Target : {p['target']:,.2f}\n"
                    f"• Now    : {ltp:,.2f}{where}\n" if ltp else "")
        if not ltp:
            msgs[-1] = (f"🔴 SELL – {name} FUT ({ex}) · 3-hour · signal at {pd.Timestamp(p['opened']):%H:%M} · entry {p['entry']:,.2f} · "
                        f"SL {p['stop']:,.2f} · target {p['target']:,.2f}")
        msgs[-1] += "\n• " + _oi_line(oi)
        msgs[-1] += ("\nThis 3h SELL was logged only (28-Oct rule) and is now sent; 3h SELL breakouts lost money in the 2022-26 "
                     "backtest – smaller size. Alert only – not investment advice.")
        seg = "MCX" if ex == "MCX" else "NSE"
        RP.add(state, key=p.get("key"), mark_key=p.get("token"), seg=seg, cat="FUTURES", name=name, symbol=p.get("contract"),
               type=RP.CALL_TYPE.get(p["tf"], "Positional"), side=p["side"], entry=p["entry"], sl=p["stop"], target=p["target"],
               tick=p.get("tick"), lot=c.get("lot"), mult=RP.mult_for(name, ex, c.get("lot")), time=p.get("opened"))
        state["day"]["alerts"] = state["day"].get("alerts", 0) + 1


def _shadow_rec(name, tf, side, plan, last, now, c, key, label):
    return dict(name=name, tf=tf, side=side, entry=plan["entry"], stop=plan["sl"], target=plan["target"], risk=plan["risk_unit"],
                best=plan["entry"], trailed=False, n=0, last_candle=last, tick=plan["tick"], checked=str(now),
                contract=c["symbol"], key=key, token=c["token"], shadow=label, opened=str(now))


def ha_tags(fr, sig):
    """HA-1 conditions (STRATEGY-PROGRAM-001): RSI(14) < 75 and/or prior compression (20-bar range in ATR ≤ its 100-bar median)."""
    tags = []
    if sig.get("rsi") is not None and sig["rsi"] < 75:
        tags.append("RSI<75")
    try:
        a = I.atr(fr, 14)
        comp = (fr["high"].rolling(20).max() - fr["low"].rolling(20).min()) / a
        if comp.iloc[-1] <= comp.rolling(100, min_periods=40).median().iloc[-1]:
            tags.append("compression")
    except Exception:
        pass
    return tags


def _positional_only():
    """17-Nov-2026 (owner): commodities that get weekly / monthly calls only (alerts/rulebook.POSITIONAL_ONLY)."""
    try:
        from alerts import rulebook as RB_
        return RB_.POSITIONAL_ONLY
    except Exception:
        return set()


def _breakouts(state, msgs, info, name, ex, c, h1full, c15, now, oi, q, sw_day=None, master=None, api=None):
    """Volume-breakout alerts on 3-hour and daily candles + trailing-stop follow-ups."""
    if h1full is None or h1full.empty:
        info["breakout"] = "no 1-hour history"; return
    if "volume" in h1full and float(h1full["volume"].tail(100).fillna(0).sum()) == 0:
        info["not_traded"] = True                         # 28-Oct: ALUMINIUM / ZINC mega contracts show no volume
        info["breakout"] = "skipped: contract not traded (zero volume) – volume rule cannot work"; return
    frames = {"3h": positional_candles(h1full, ex, now)}
    dd = BO.daily_candles(h1full, None)
    if dd is not None and len(dd) and is_open(ex, now):                # today's daily candle is still forming
        dd = dd[dd["time"].dt.normalize() < now.normalize()]
    frames["1d"] = dd
    wk = BO.weekly_candles(dd)                                      # completed weeks only (current week still forming)
    if wk is not None and len(wk) and pd.Timestamp(wk["time"].iloc[-1]).to_period("W") == now.to_period("W"):
        wk = wk.iloc[:-1]
    # weekly calls OFF 28-Oct (stop 3 weekly ATR = 13-28 % away). 6-Nov (owner approved, WKMO-001, 20 years): weekly BUY back on
    # with a 2 weekly-ATR stop and a 3R target (+0.64R, 146 trades); weekly SELL is registry SHADOW (−0.23R) – logged only.
    if wk is not None and len(wk) >= 25:
        frames["1w"] = wk
    if ex == "MCX" and api is not None:                             # 6-Nov: monthly-candle BUY (needs > 16 months of history)
        try:
            mo = _monthly_hist(state, api, ex, c, name, now)
            if mo is not None:
                frames["1M"] = mo
        except Exception as e_:
            print(f"[1M] {name} monthly candles skipped: {type(e_).__name__}: {e_}")
    frames["1m"] = dd                                               # monthly breakout is checked on daily closes
    htf = BO.htf_levels(dd)
    state.setdefault("bo_active", [])
    _promote_shadow_sells(state, msgs, name, ex, c, q, now, oi)
    pos_only = name in _positional_only()                           # 17-Nov (owner): aluminium weekly / monthly only
    if ex == "MCX" and not pos_only:                                 # 30-Oct (approved): 4-hour BUY
        try:
            from alerts import four_hour as FH
            info["4h"] = FH.on_candles(state, msgs, api, name, ex, c, h1full, FH.four_hour(h1full, ex, now), q, now,
                                       RP.mult_for(name, ex, c.get("lot")), dtrend=BO.daily_trend(dd, now))
        except Exception as e_:
            print(f"[4h] {name} skipped: {type(e_).__name__}: {e_}")
    if ex == "MCX" or name in ("NIFTY", "BANKNIFTY"):                # 6-Nov (owner mission): rulebook – validated rules on 1h-1d
        try:
            from alerts import rulebook as RB, four_hour as FH_
            if ex == "MCX":
                f4 = FH_.four_hour(h1full, ex, now)
                rbf = {"1h": RB.complete(h1full.reset_index(drop=True), "1h", ex, now),
                       "2h": RB.complete(RB.blocks(h1full, ex, 2), "2h", ex, now),
                       "3h": RB.complete(RB.blocks(h1full, ex, 3), "3h", ex, now),      # 17-Nov: gold 3h 10-candle rule
                       "4h": f4.drop(columns=["end"]) if f4 is not None else None, "1d": dd}
            else:
                rbf = {"1d": dd,                                    # index: daily rules (LONG20-001)
                       "1h": RB.complete(h1full.reset_index(drop=True), "1h", ex, now)}   # 7-Nov: owner 1h OI rule (EXPERIMENTAL)
            info["rulebook"] = RB.run(state, msgs, api, name, ex, c, rbf, dd, q, now, RP.mult_for(name, ex, c.get("lot")),
                                      "MCX" if ex == "MCX" else "INDEX", oi=oi,
                                      after_close=not is_open("MCX" if ex == "MCX" else "NFO", now))   # 17-Nov: held to the next open
        except Exception as e_:
            print(f"[rulebook] {name} skipped: {type(e_).__name__}: {e_}")
    if ex == "MCX" and name in ("GOLD", "SILVER", "ZINC"):          # 2-Dec QR-002 (owner: "SHADOW trading only"): QR-001
        try:                                                        # shortlist paper-traded – logged in state["qrshadow"], never sent
            from alerts import qr_shadow as QS
            info["qr_shadow"] = QS.run(state, name, c, h1full, q, now)
        except Exception as e_:
            print(f"[qr-shadow] {name} skipped: {type(e_).__name__}: {e_}")
    if ex == "MCX" and name == "SILVER":                             # 3-Dec QR-009 (owner: "SHADOW tracking only"): Easy Trendline
        try:                                                        # BUY paper-traded – logged in state["qr9shadow"], never sent
            from alerts import qr9_shadow as Q9
            info["qr9_shadow"] = Q9.run(state, name, c, api, now, ex)
        except Exception as e_:
            print(f"[qr9-shadow] {name} skipped: {type(e_).__name__}: {e_}")
    if ex == "MCX" and _cfg("PAPER_EBUY", True):                     # 4-Nov: E_BUY_v1 PAPER ONLY (never sent, alerts/paper.py)
        try:
            from alerts import paper as PP
            gf = {}
            if _cfg("INTEL_SHADOW", True):
                from alerts import intel as IN
                gf = IN.shadow_fields("BUY", "breakout", h1full, daily=dd, intraday=c15, plan=None, tag=f"{name} 1h paper")
            info["paper_ebuy"] = PP.on_candles(state, name, ex, c.get("symbol"), h1full if sw_day is None or
                                               pd.Timestamp(h1full["time"].iloc[-1]).normalize() != sw_day else None, now, grade_fields=gf)
        except Exception as e_:
            print(f"[paper] {name} skipped: {type(e_).__name__}: {e_}")
    if ex == "MCX" and not pos_only:                                 # 29-Oct (approved, live): candle-setup calls
        try:
            lv_ = (q or {}).get("ltp")
            CS.OI_NOTE = _oi_line(oi).replace("OI     : ", "")          # 30-Oct: OI line in every setup message
            CS.on_mcx(state, msgs, name, ex, c, dd, frames["3h"], c15, now, live=float(lv_) if lv_ not in (None, "", 0) else None)
            info["setups"] = " · ".join(f"{r['setup']} {r['status']}" for r in state["candle_setups"]["open"] if r["name"] == name) or "none"
        except Exception as e_:
            print(f"[setup] {name} skipped: {type(e_).__name__}: {e_}")
    from alerts import funnel as FN
    _fun = []
    for tf, fr in frames.items():
        BO.manage(state, msgs, name, tf, fr, c15, now)
        if fr is None or len(fr) < 30:
            info[f"bo_{tf}"] = "insufficient candles"; continue
        if pos_only and tf not in ("1w", "1m", "1M"):            # 17-Nov: aluminium – no 3-hour / daily breakout calls
            info[f"bo_{tf}"] = "off: weekly / monthly only for this commodity"; continue
        last = str(fr["time"].iloc[-1])
        k = f"BO|{name}|{tf}"
        if state["last_eval"].get(k) == last:
            continue
        state["last_eval"][k] = last
        sig = (BO.evaluate_weekly(fr) if tf == "1w" else BO.evaluate_monthly(fr) if tf == "1m"
               else BO.evaluate_monthly_candle(fr) if tf == "1M"
               else BO.evaluate_mcx_daily(fr) if (tf == "1d" and ex == "MCX")
               else BO.evaluate(fr, n_buy=BO.BUY_LOOKBACK_MCX.get(tf) if ex == "MCX" else None))
        info[f"bo_{tf}"] = f"{sig['side'] or 'none'} · {sig.get('why', '')} · vol {sig.get('vol_x') or 0:.2f}×"
        if sig.get("hh") is not None:
            state.setdefault("status", {})[f"{name}|{tf}"] = dict(candle=last, close=round(sig["close"], 2), buy_above=round(sig["hh"], 2),
                                                                   sell_below=round(sig["ll"], 2), ema200=round(sig["ema200"], 2),
                                                                   vol_x=round(sig.get("vol_x") or 0, 2), result=sig["side"] or sig.get("why"))
        if not sig["side"] and tf in PATTERN_TFS:                     # no breakout -> chart pattern (INST-PAT-001)
            ps = PT.evaluate(fr)
            info[f"pat_{tf}"] = ps.get("pattern") or ps.get("why")
            if ps["side"]:
                sig = ps
        if not sig["side"]:
            continue
        _rule = f"{'MCX' if ex == 'MCX' else 'INDEX'} {tf} {sig['side']}" + (" pattern" if sig.get("pattern") else "")
        FN.note(state, _rule, "signal", key=f"{name}|{last}", now=now)
        _fun.append((tf, _rule, f"{name}|{last}"))
        if sw_day is not None and pd.Timestamp(sig["candle"]).normalize() == sw_day:
            info[f"bo_{tf}"] += " · skipped: contract-switch day (volume distorted)"; continue
        if tf not in ("1w", "1M") and oi and oi.get("label") and oi["label"] not in {"BUY": ("Long buildup", "Short covering"), "SELL": ("Short buildup", "Long unwinding")}[sig["side"]]:
            # 6-Nov: weekly / monthly calls are not blocked by a one-day OI snapshot (not part of their tested rule)
            info[f"bo_{tf}"] += f" · skipped: OI {oi['label']} does not confirm"; continue
        if any(p["name"] == name and p["tf"] in (tf, "1d", "1m", "1w", "1M") and tf in ("1d", "1m", "1w", "1M") and p["tf"] != "3h"
               and not p.get("shadow") for p in state["bo_active"]) and tf in ("1d", "1m", "1w", "1M"):
            info[f"bo_{tf}"] += " · already in an open daily/monthly call"; continue
        shadow_only = (tf, sig["side"]) in SHADOW_ONLY
        mcx_d1 = ex == "MCX" and tf == "1d" and sig["side"] == "BUY" and not sig.get("pattern")
        if mcx_d1 and not ST.is_live("BO_1d_BUY_MCX"):
            shadow_only = True                                   # ROLLCHECK-001 (owner approved 6-Nov): MCX daily 20-day + ADX -> logged only
        if any(p["name"] == name and p["tf"] == tf and bool(p.get("shadow")) == shadow_only for p in state["bo_active"]):
            info[f"bo_{tf}"] += " · already in an open breakout alert" + (" (log-only)" if shadow_only else ""); continue
        sid = f"{k}|{last}|{sig['side']}" + (f"|{sig['pattern']}" if sig.get("pattern") else "")
        if sid in state["seen"]:
            continue
        state["seen"] = (state["seen"] + [sid])[-2000:]
        lv = S.levels(fr, h1full, sig["close"], sig["atr"]) if TP.finite(sig.get("close"), sig.get("atr")) else dict(support=[], resistance=[])
        live = (q or {}).get("ltp")
        live = float(live) if live not in (None, "", 0) else None
        s_ = 1 if sig["side"] == "BUY" else -1
        k_, tr_ = BO.stop_k(tf), BO.target_r(tf, ex, sig["side"])
        if tf == "1w" and sig["side"] == "SELL" and not sig.get("pattern"):     # 25-Nov owner: weekly SELL on S/R levels
            ws_ = BO.weekly_sell_levels(fr, dd, sig)
            if ws_:
                k_, tr_ = ws_["k"], ws_["tr"]; sig["sr_note"] = ws_["why"]
        plan = TP.futures_plan(name=name, ex=ex, contract=c["symbol"], tf=tf, side=sig["side"], signal_time=sig["candle"],
                               signal_close=sig.get("close"), atr=sig.get("atr"), stop_mult=k_, target_r=tr_,
                               tick=c.get("tick"), lot=c.get("lot"), mult=RP.mult_for(name, ex, c.get("lot")),
                               max_sl_pct=BO.MAX_SL_PCT.get(tf, 4.0), live=live, quote=q, now=now, require_live=is_open(ex, now),
                               levels=lv)
        if not plan["valid"]:
            print(f"[rejected] {name} {tf} {sig['side']}: {plan['reason']}")
            info[f"bo_{tf}"] += f" · skipped: {plan['reason']}"; continue
        if tf == "3h" and sig["side"] == "SELL":         # 30-Oct: no 3h SELL into support before the target (tested: −0.17R -> −0.10R)
            sup_ = [x for x in (lv.get("support") or []) if x[0] < plan["entry"]]
            if sup_ and plan.get("risk_unit") and (plan["entry"] - sup_[0][0]) < BO.TARGET_R["3h"] * plan["risk_unit"]:
                why_ = f"support {sup_[0][0]:,.2f} ({sup_[0][1]}) before the {BO.TARGET_R['3h']:g}R target"
                print(f"[rejected] {name} {tf} SELL: {why_}")
                info[f"bo_{tf}"] += f" · skipped: {why_}"; continue
        key = f"{name}|{tf}|{last}"
        clash = None if shadow_only else ST.conflict(state, name, sig["side"], tf, now=now)
        if clash:                                         # 4-Nov: no contradictory / duplicate live calls on one instrument
            print(f"[conflict] {name} {tf} {sig['side']} not sent: {clash}")
            info[f"bo_{tf}"] += f" · not sent: {clash}"
            state["bo_active"].append(_shadow_rec(name, tf, sig["side"], plan, last, now, c, key + "|CONFLICT", f"conflict ({clash})"))
            continue
        if shadow_only:                                   # 28-Oct approval: 3h SELL lost money in every test -> log only
            state["bo_active"].append(_shadow_rec(name, tf, sig["side"], plan, last, now, c, key, f"{tf} {sig['side']} (registry SHADOW, not sent)"))
            _sid = "BO_1d_BUY_MCX" if (ex == "MCX" and tf == "1d" and sig["side"] == "BUY" and not sig.get("pattern")) else ST.bo_id(tf, sig["side"])
            info[f"bo_{tf}"] += f" · {tf} {sig['side']} logged only (registry SHADOW: {ST.S[_sid][7]})"
            print(f"[shadow] {name} {tf} {sig['side']} logged only: entry {plan['entry']} SL {plan['sl']} target {plan['target']}")
            continue
        gi = _intel_grade(name, tf, sig, fr, dd, c15, plan, oi)          # P2/P3 4-Nov: shadow grade (never blocks unless INTEL_BLOCK)
        if gi and gi["grade"] == "NO TRADE" and _cfg("INTEL_BLOCK", False):
            info[f"bo_{tf}"] += " · rejected by grade: " + "; ".join(gi["reasons_against"][:3]); continue
        opt = BO.option_idea(master, name, ex, plan["entry"], sig["side"], tf, now) if master is not None else None
        msgs.append(BO.call_msg(name, ex, c, tf, sig, lv, plan=plan))
        reason = BO.reason_msg(name, tf, sig, lv, oi, q, htf=htf)
        if gi and _cfg("INTEL_IN_MESSAGE", False):
            reason = reason.replace("Not investment advice.", f"• Grade   : {gi['grade']} (rule-based quality, not a probability) – "
                                    + "; ".join((gi["reasons_for"] + gi["reasons_against"])[:4]) + "\nNot investment advice.")
        if plan.get("warn"):
            reason = reason.replace("Not investment advice.", f"• Note    : {plan['warn']}\nNot investment advice.")
        if sig.get("sr_note"):
            reason = reason.replace("Not investment advice.", f"• Levels  : {sig['sr_note']}\nNot investment advice.")
        ev_ = ST.evidence_line(ST.bo_id(tf, sig["side"]))
        if ev_:
            reason = reason.replace("Not investment advice.", ev_ + "\nNot investment advice.")
        if tf == "3h" and sig["side"] == "BUY":            # 28-Oct approval: high-accuracy variant HA-1, log only
            try:
                ha = TP.futures_plan(name=name, ex=ex, contract=c["symbol"], tf=tf, side="BUY", signal_time=sig["candle"],
                                     signal_close=sig.get("close"), atr=sig.get("atr"), stop_mult=3.0, target_r=0.5, tick=c.get("tick"),
                                     lot=c.get("lot"), mult=RP.mult_for(name, ex, c.get("lot")), max_sl_pct=2.5, live=live, quote=q,
                                     now=now, require_live=is_open(ex, now), min_rr=0.45)
                tags = ha_tags(fr, sig)
                if ha["valid"] and tags:
                    state["bo_active"].append(_shadow_rec(name, tf, "BUY", ha, last, now, c, key + "|HA1", "HA-1 " + "+".join(tags)))
            except Exception as e_:
                print("HA-1 shadow skipped:", e_)
        state["bo_active"].append(dict(name=name, tf=tf, side=sig["side"], entry=plan["entry"], stop=plan["sl"], target=plan["target"],
                                       risk=plan["risk_unit"], best=plan["entry"], trailed=False, n=0, last_candle=last, tick=plan["tick"],
                                       checked=str(now), contract=c["symbol"], key=key, token=c["token"]))
        seg = "MCX" if ex == "MCX" else "NSE"
        RP.add(state, key=key, mark_key=c["token"], seg=seg, cat="FUTURES", name=name, symbol=c["symbol"], type=RP.CALL_TYPE[tf],
               side=sig["side"], entry=plan["entry"], sl=plan["sl"], target=plan["target"], tick=plan["tick"],
               lot=c.get("lot"), mult=plan["mult"], time=str(now),
               **({} if not gi else dict(grade=gi["grade"], grade_v=_intel_version(), grade_pts=gi["points"],
                                         regime=gi["context"]["regime"]["primary"], family="breakout",
                                         why_for=gi["reasons_for"][:5], why_against=gi["reasons_against"][:5])))
        if opt and api is not None:
            ok, prem, onotes, oskip = OF.check(api, ex, name, opt, plan["entry"], dd, now)
            oplan = TP.option_plan(premium=prem, sl_pct=BO.OPT_SL_TG.get(tf, (0.35, 0.8))[0], tg_pct=BO.OPT_SL_TG.get(tf, (0.35, 0.8))[1],
                                   tick=opt.get("tick"), lot=opt["lot"]) if ok else dict(valid=False, reason=oskip)
            if not oplan["valid"]:
                reason = reason.replace("Not investment advice.", f"• Option  : no option-buy call – {oplan['reason']}\nNot investment advice.")
            else:
                reason = reason.replace("Not investment advice.", f"• Option  : {' · '.join(onotes)}\nNot investment advice.")
                msgs.append(BO.option_msg(name, ex, tf, sig, opt, oplan["entry"], oplan=oplan)[0])
                RP.add(state, key=key + "|OPT", mark_key=c["token"], seg=seg, cat="OPTION BUY", name=name, symbol=opt["symbol"],
                       type=RP.CALL_TYPE[tf], side="BUY", entry=oplan["entry"], sl=oplan["sl"], target=oplan["target"], tick=oplan["tick"],
                       lot=opt["lot"], mult=opt["lot"], time=str(now), und_entry=plan["entry"], und_side=sig["side"])
        msgs.append(reason)
        state["day"]["alerts"] += 1
        FN.note(state, _rule, "sent", key=f"{name}|{last}", now=now)
    for tf_, rule_, key_ in _fun:                                   # 6-Nov funnel: why each signal was not sent
        stg, why = FN.classify(info.get(f"bo_{tf_}"))
        if stg:
            FN.note(state, rule_, stg, why, key=key_, now=now)


def _monthly_hist(state, api, ex, c, name, now):
    """Completed monthly candles (≈ 4.5 years) for the 1M rule. The long daily history is fetched once per new month per
    instrument (≤ 7 Angel calls a month); the candles are kept in the state between runs."""
    mc = state.setdefault("mcache", {})
    cur = str(pd.Timestamp(now).to_period("M"))
    e = mc.get(name) or {}
    if e.get("month") != cur:
        if e.get("tried") and (pd.Timestamp(now) - pd.Timestamp(e["tried"])).total_seconds() < 3600:
            rows = e.get("rows")
        else:
            d = api.candles(ex, c["token"], "ONE_DAY", now - pd.Timedelta(days=1700), now)
            mo = BO.monthly_candles(d.sort_values("time").drop_duplicates("time").reset_index(drop=True), now) if d is not None and len(d) else None
            if mo is None or len(mo) < 16:
                mc[name] = dict(e, tried=str(now))
                rows = e.get("rows")
            else:
                rows = [[str(r.time), float(r.open), float(r.high), float(r.low), float(r.close), float(r.volume)]
                        for r in mo.tail(40).itertuples()]
                mc[name] = dict(month=cur, rows=rows, tried=str(now))
    else:
        rows = e.get("rows")
    if not rows:
        return None
    m = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])
    m["time"] = pd.to_datetime(m["time"])
    return m


def _cfg(key, default):
    try:
        import config as C_
        return getattr(C_, key, default)
    except Exception:
        return default


def _intel_version():
    from alerts import intel as IN
    return IN.GRADE_VERSION


def _intel_grade(name, tf, sig, fr, dd, c15, plan, oi):
    """Shadow grade of a futures setup (alerts/intel.py). Any error -> None (never blocks a call)."""
    if not _cfg("INTEL_SHADOW", True):
        return None
    try:
        from alerts import intel as IN
        g = IN.grade(sig["side"], "breakout", fr, daily=dd, intraday=c15, plan=dict(plan, atr=sig.get("atr")),
                     oi_label=(oi or {}).get("label"))
        print(f"[intel] {name} {tf} {sig['side']}: grade {g['grade']} ({g['points']} pts) · {g['context']['regime']['primary']} · "
              f"for: {'; '.join(g['reasons_for']) or '-'} · against: {'; '.join(g['reasons_against']) or '-'}")
        return g
    except Exception as e:
        print(f"[intel] {name} {tf} grade skipped: {type(e).__name__}: {e}")
        return None


def _just_closed(ex, now):
    c = s_close(ex, now)
    return now.weekday() < 5 and c < now <= c + pd.Timedelta(minutes=20)


def _follow_up(state, msgs, name, ex, c15, now):
    keep = []
    for a in state["active"]:
        if a["name"] != name:
            keep.append(a); continue
        s = 1 if a["side"] == "BUY" else -1
        done, note = False, None
        bars = c15[c15["time"] > pd.Timestamp(a["time"])] if c15 is not None else pd.DataFrame()
        for b in bars.itertuples():
            stop = a["entry"] if a["t1_hit"] else a["sl"]
            if (b.low <= stop) if s > 0 else (b.high >= stop):
                note = ("➖ Exit at cost after T1" if a["t1_hit"] else "❌ SL hit"); done = True; break
            if not a["t1_hit"] and ((b.high >= a["t1"]) if s > 0 else (b.low <= a["t1"])):
                a["t1_hit"] = True
                msgs.append(f"🎯 T1 hit – {name} {a['side']} ({a['tf']}) at {_f(a['t1'])}. Book half, SL to entry {_f(a['entry'])}.")
            if (b.high >= a["t2"]) if s > 0 else (b.low <= a["t2"]):
                note = "✅ T2 hit – alert complete"; done = True; break
        if c15 is not None and len(c15):
            a["time"] = max(a["time"], str(c15["time"].iloc[-1])) if not done else a["time"]
        if not done:
            end = s_close(ex, pd.Timestamp(a["id"].split("|")[2])) if a["tf"] != "3h" else None
            if end is not None and now >= end:
                note, done = "⏹ Session over – intraday alert closed" + (" (T1 was hit)" if a["t1_hit"] else " without T1/SL"), True
            elif a["tf"] == "3h" and (CD.trading_days_between(pd.Timestamp(a["id"].split("|")[2]).normalize(), now.normalize()) >= 10
                                      or CD.trading_days_between(now.normalize(), a["expiry"]) <= ROLL_DAYS[ex]):
                note, done = "⏹ Positional alert closed (10 sessions / near expiry)", True
        if done:
            msgs.append(f"{note} – {name} {a['side']} ({a['tf']}) from {pd.Timestamp(a['id'].split('|')[2]):%d-%b %H:%M}, entry {_f(a['entry'])}")
            state["day"]["outcomes"].append(dict(name=name, tf=a["tf"], side=a["side"], result=note))
        else:
            keep.append(a)
    state["active"] = keep


def startup_msg(now, rep):
    ok = [n for n, i in rep["instruments"].items() if i.get("contract")]
    return (f"📡 BUY/SELL ALERTS ACTIVE – {now:%d-%b-%Y %H:%M} IST\n"
            "Strategy: VOLUME BREAKOUT – close beyond the 20-candle high/low with volume > 1.5× average, in the 200-EMA "
            "trend direction. Swing (3-hour candles) + positional (daily candles). SL 2 ATR, then 3-ATR trailing stop updates.\n"
            f"Instruments with data now: {', '.join(n for n in ok if not rep['instruments'][n].get('not_traded')) or 'none (markets closed)'}\n"
            + (f"Not traded (zero volume, no calls possible): {', '.join(n for n in ok if rep['instruments'][n].get('not_traded'))}\n"
               if any(rep['instruments'][n].get('not_traded') for n in ok) else "")
            + (f"Data problems: {'; '.join(rep['errors'][:6])}\n" if rep["errors"] else "") + WARN)


def eod_msg(day, state):
    """6-Dec-2026 owner: short daily summary; the full scorecard only on Fridays."""
    o = day.get("outcomes", [])
    d = pd.Timestamp(day["date"])
    lines = [f"📋 DAY SUMMARY {d:%d-%b}", f"Calls sent: {day['alerts']}"]
    if o:
        lines.append("Closed: " + ", ".join(f"{x['name']} {x['side']} {x['result'].split(' –')[0]}" for x in o))
    if state.get("active"):
        lines.append("Open: " + ", ".join(f"{a['name']} {a['side']}" for a in state["active"]))
    sc = _scorecard(state) if d.weekday() == 4 else ""
    return "\n".join(lines) + (("\n\n" + sc) if sc else "")


def _scorecard(state):
    try:
        from alerts import scorecard as SC
        return SC.text(state)
    except Exception as e:
        print(f"[scorecard] skipped: {type(e).__name__}: {e}")
        return ""
