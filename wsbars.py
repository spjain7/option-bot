"""Live 1-minute futures bars from the Angel WebSocket (written by wsfeed.py, read by angel.Angel).

Why (29-Oct-2026): Angel's historical-candle API answers "Access denied because of exceeding access rate" at rates far below
its published limit (many users on the SmartAPI forum since Aug/Sep-2026). On 27-29 Oct the bot lost NIFTY / BANKNIFTY /
MCX / stock data for most of each day. The WebSocket stream is a different service: one connection gives live ticks for
hundreds of futures, and the candles are built here, so the engines need the candle API only once a day for older history.

Files (in .cache/ws): bars_<token>.csv (completed minutes: time,open,high,low,close,volume,oi), live_<token>.json (the minute
still forming), status.json (collector start, last tick per exchange, tokens). Times are IST, bar label = minute start.
"""
import json
import time
from pathlib import Path
import pandas as pd

DIR = Path(__file__).parent / ".cache" / "ws"
COLS = ["time", "open", "high", "low", "close", "volume", "oi"]
MINUTES = {"ONE_MINUTE": 1, "THREE_MINUTE": 3, "FIVE_MINUTE": 5, "TEN_MINUTE": 10, "FIFTEEN_MINUTE": 15,
           "THIRTY_MINUTE": 30, "ONE_HOUR": 60, "ONE_DAY": None}
OPEN = {"NFO": (9, 15), "MCX": (9, 0)}
CLOSE = {"NFO": (15, 30), "MCX": (23, 55)}
FRESH_SEC = 180


def _dir(d=None):
    p = Path(d) if d else DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


# ─────────────── writer side (wsfeed.py) ───────────────
class Builder:
    """Ticks -> 1-minute bars. Bar volume = change of the day's cumulative traded volume since the previous bar."""

    def __init__(self, d=None):
        self.d = _dir(d)
        self.cur, self.cum, self.grew = {}, {}, set()

    def tick(self, token, t, ltp, cum_vol, oi):
        m = pd.Timestamp(t).floor("min")
        b = self.cur.get(token)
        if b is not None and m > b["time"]:
            self._close(token)
            b = None
        last = self.cum.get(token)
        if last and cum_vol and cum_vol < 0.5 * last and token not in self.grew:
            # 9-Nov FIX: new session. A collector started before the open first sees the PREVIOUS day's total
            # (e.g. NFO 27,300 at 08:42); today's counter then restarts near 0 and, with max(), every bar stayed 0
            # until today's total passed yesterday's (NIFTY ~12:20, MCX 100 % of the morning). Restart the baseline –
            # only while the counter has never grown (a stale value); once it grows, a glitchy low tick is ignored.
            self.cum[token] = 0
            if b is not None:
                b["v0"], b["v"] = 0, cum_vol
        if b is None:
            prev = self.cum.get(token, cum_vol)
            self.cur[token] = b = dict(time=m, open=ltp, high=ltp, low=ltp, close=ltp, v0=prev, v=cum_vol, oi=oi)
        else:
            b["high"], b["low"], b["close"] = max(b["high"], ltp), min(b["low"], ltp), ltp
            b["v"], b["oi"] = max(b["v"], cum_vol), oi if oi else b["oi"]
        if last is not None and cum_vol > last:
            self.grew.add(token)
        self.cum[token] = max(self.cum.get(token, 0), cum_vol)

    def _close(self, token):
        b = self.cur.pop(token)
        vol = max(b["v"] - b["v0"], 0)
        with open(self.d / f"bars_{token}.csv", "a") as f:
            f.write(f"{b['time']:%Y-%m-%d %H:%M},{b['open']},{b['high']},{b['low']},{b['close']},{vol},{b['oi']}\n")

    def flush(self, now):
        """Close minutes that are over (no tick needed) and write the forming minute of every token."""
        m = pd.Timestamp(now).floor("min")
        for tok in [t for t, b in self.cur.items() if b["time"] < m]:
            self._close(tok)
        for tok, b in self.cur.items():
            x = dict(b, time=str(b["time"]), volume=max(b["v"] - b["v0"], 0))
            tmp = self.d / f"live_{tok}.tmp"
            tmp.write_text(json.dumps({k: x[k] for k in COLS}))
            tmp.replace(self.d / f"live_{tok}.json")


def write_status(st, d=None):
    p = _dir(d) / "status.tmp"
    p.write_text(json.dumps(st, default=str))
    p.replace(_dir(d) / "status.json")


# ─────────────── reader side (angel.Angel) ───────────────
def status(d=None):
    try:
        return json.loads((_dir(d) / "status.json").read_text())
    except Exception:
        return None


def usable(st, exch, token, now):
    """True when the collector covers this token and its feed for this exchange is live (or ran to the session close)."""
    if not st or str(token) not in set(map(str, st.get("tokens", []))):
        return False
    last = (st.get("last_tick") or {}).get(exch)
    if not last:
        return False
    last = pd.Timestamp(last)
    if (now - last).total_seconds() <= FRESH_SEC:
        return True
    close = now.normalize() + pd.Timedelta(hours=CLOSE[exch][0], minutes=CLOSE[exch][1])
    return last.normalize() == now.normalize() and now >= close and last >= close - pd.Timedelta(minutes=10)


def minutes(token, day, d=None):
    """Today's 1-minute bars (completed + the forming one) for a token."""
    p = _dir(d) / f"bars_{token}.csv"
    try:
        df = pd.read_csv(p, names=COLS, header=None, parse_dates=["time"])
    except Exception:
        df = pd.DataFrame(columns=COLS)
    try:
        live = json.loads((_dir(d) / f"live_{token}.json").read_text())
        live["time"] = pd.Timestamp(live["time"])
        df = pd.concat([df, pd.DataFrame([live])], ignore_index=True)
    except Exception:
        pass
    if df.empty:
        return df
    df["time"] = pd.to_datetime(df["time"])
    df = df[df["time"].dt.normalize() == pd.Timestamp(day).normalize()]
    return merge_minutes(df)


def lot(token, d=None):
    """Contract lot size from the collector's token map (written by wsfeed.py since 7-Nov), or None."""
    try:
        t = pd.read_csv(_dir(d) / "tokens.csv", dtype=str)
        v = pd.to_numeric(t.loc[t["token"] == str(token), "lot"], errors="coerce").dropna()
        return float(v.iloc[-1]) if len(v) and v.iloc[-1] > 0 else None
    except Exception:
        return None


def rest_units(df, token, exch, d=None):
    """7-Nov-2026 FIX: WebSocket volume -> the units of Angel's REST candles. Measured on 6-Nov after the merge fix: for NFO
    futures the WebSocket/REST volume ratio equalled the lot size (NIFTY 64.99 vs lot 65, BPCL 1977.7 vs 1975, KPITTECH
    789 vs 775) – the WebSocket counts shares, getCandleData counts lots; MCX matched (CRUDEOIL ratio 1.0). Unconverted, the
    hourly check failed for NFO all day (REST fallback -> rate limits) and, had it passed, today's bars would carry ~lot x the
    volume of the REST history they are joined to. NFO without a known lot -> None (caller uses REST; units never mixed)."""
    if df is None or exch != "NFO" or df.empty:
        return df
    n = lot(token, d)
    if n is None:
        return None
    out = df.copy()
    out["volume"] = out["volume"] / n
    return out


def merge_minutes(df):
    """6-Nov-2026 FIX: one minute can be written in several rows – the collector's 15-second flush closes a minute while
    ticks stamped with that (lagging) exchange minute are still arriving; every row holds only the volume added since the
    previous row. Merge them: open first, high max, low min, close last, volume SUM, OI last. (Was: keep the last row ->
    WebSocket bars showed ~0 volume – MCX 0 %, NFO futures 11 % of minutes – so the hourly REST check failed on 'volume
    ratio 0.0', every engine fell back to REST and the day scans were rate-limited.)"""
    if df is None or df.empty:
        return df
    d = df.sort_values("time", kind="stable")
    g = d.groupby("time", sort=True)
    out = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                volume=("volume", "sum"), oi=("oi", "last")).reset_index()
    return out[[c for c in COLS if c in out.columns]].reset_index(drop=True)


def bucket_start(t, interval, exch):
    t = pd.Timestamp(t)
    if MINUTES[interval] is None:
        return t.normalize()
    h, m = OPEN[exch]
    anchor = t.normalize() + pd.Timedelta(hours=h, minutes=m)
    k = (t - anchor) // pd.Timedelta(minutes=MINUTES[interval])
    return anchor + k * pd.Timedelta(minutes=MINUTES[interval])


def aggregate(m1, interval, exch):
    """1-minute bars -> interval bars aligned to the session open (NSE 09:15, MCX 09:00), label = bar start."""
    if m1 is None or m1.empty:
        return pd.DataFrame(columns=COLS)
    x = m1.copy()
    if MINUTES[interval] is not None:   # 9-Nov FIX: drop pre-open minutes (stale previous-day prints, e.g. NIFTY 06:55,
        h, m = OPEN[exch]               # CRUDEOIL 03:26 / 08:45) – REST has no such bar, they made a phantom candle
        x = x[pd.to_datetime(x["time"]) >= pd.to_datetime(x["time"]).dt.normalize() + pd.Timedelta(hours=h, minutes=m)]
        if x.empty:
            return pd.DataFrame(columns=COLS)
    x["b"] = [bucket_start(t, interval, exch) for t in x["time"]]
    g = x.groupby("b", sort=True)
    out = pd.DataFrame(dict(time=list(g.groups.keys()), open=g["open"].first().values, high=g["high"].max().values,
                            low=g["low"].min().values, close=g["close"].last().values, volume=g["volume"].sum().values,
                            oi=g["oi"].last().values))
    return out.reset_index(drop=True)


def combine(hist, pre, ws, boundary):
    """hist: bars before today (REST, cached) · pre: today's REST bars up to the collector start · ws: WebSocket bars ·
    boundary: start of the bucket that holds the collector start (REST part + WS part are merged into one bar)."""
    parts = []
    if hist is not None and len(hist):
        parts.append(hist)
    if pre is not None and len(pre):
        pre = pre[pre["time"] <= boundary]
    if ws is not None and len(ws):
        if pre is not None and len(pre) and (pre["time"] == boundary).any() and (ws["time"] == boundary).any():
            r, w = pre[pre["time"] == boundary].iloc[0], ws[ws["time"] == boundary].iloc[0]
            mb = dict(time=boundary, open=r["open"], high=max(r["high"], w["high"]), low=min(r["low"], w["low"]), close=w["close"],
                      volume=r["volume"] + w["volume"])
            if "oi" in ws:
                mb["oi"] = w["oi"]
            pre = pd.concat([pre[pre["time"] < boundary], pd.DataFrame([mb])], ignore_index=True)
            ws = ws[ws["time"] > boundary]
        elif pre is not None and len(pre):
            ws = ws[ws["time"] > pre["time"].max()]
    for p in (pre, ws):
        if p is not None and len(p):
            parts.append(p)
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    return df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)


def verify_ok(rest, ws, tol_px=0.003, tol_vol=0.35):
    """Compare REST and WebSocket bars of the same completed buckets -> (ok, note).
    6-Dec-2026: ONE odd bar (a bad tick in either feed) no longer switches the WebSocket bars off: with >= 4 common bars,
    up to 1 bar in 4 may differ in price; on 4-Dec a single 3.9 % high/low glitch on MCX kept REST in use all day and Angel
    refused about half of those REST requests."""
    if rest is None or ws is None or rest.empty or ws.empty:
        return None, "nothing to compare"
    j = rest.merge(ws, on="time", suffixes=("_r", "_w"))
    if j.empty:
        return None, "no common bars"
    dc = (j["close_w"] - j["close_r"]).abs() / j["close_r"]
    dh = ((j["high_w"] - j["high_r"]).abs() / j["high_r"]).combine((j["low_w"] - j["low_r"]).abs() / j["low_r"], max)
    bad = int(((dc > tol_px) | (dh > tol_px)).sum())
    allow = len(j) // 4 if len(j) >= 4 else 0
    px, hl = dc.max(), dh.max()
    vr = (j["volume_w"].sum() / j["volume_r"].sum()) if j["volume_r"].sum() > 0 else None
    z = int(((j["volume_r"] > 0) & (j["volume_w"] <= 0)).sum())   # 9-Nov: a day total can pass (0.67) while bars are 0
    ok = bad <= allow and (vr is None or abs(vr - 1) <= tol_vol) and z == 0
    zt = f" · zero-volume bars {z}" if z else ""
    bt = f" · odd bars {bad}/{len(j)}" if bad else ""
    return ok, (f"{len(j)} bars{zt}{bt} · close diff {px * 100:.2f}% · high/low diff {hl * 100:.2f}% · "
                f"volume ratio {vr if vr is None else round(vr, 2)}")


def export(out, step="FIVE_MINUTE", d=None):
    """All tokens' bars of the collector folder -> one gzip CSV (5-min bars with OI + symbol info) for the data branch."""
    dd = _dir(d)
    try:
        info = pd.read_csv(dd / "tokens.csv", dtype=str).set_index("token")
    except Exception:
        info = pd.DataFrame(columns=["exch", "name", "symbol", "expiry"])
    parts = []
    for p in sorted(dd.glob("bars_*.csv")):
        tok = p.stem[5:]
        try:
            m = pd.read_csv(p, names=COLS, header=None, parse_dates=["time"])
        except Exception:
            continue
        if m.empty:
            continue
        ex = info.at[tok, "exch"] if tok in info.index else "NFO"
        for day, g in m.groupby(m["time"].dt.normalize()):
            b = aggregate(merge_minutes(g), step, ex if ex in OPEN else "NFO")
            b.insert(0, "token", tok)
            for c in ("exch", "name", "symbol", "expiry"):
                b[c] = info.at[tok, c] if tok in info.index and c in info.columns else ""
            parts.append(b)
    if not parts:
        return 0
    df = pd.concat(parts, ignore_index=True)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False, compression="gzip")
    return len(df)


def now_epoch():
    return time.time()


def clip_spikes(df, pct=0.015):
    """6-Dec-2026: WebSocket bars used without the REST check: a bad tick can leave one bar with a high/low far outside
    its own open/close and both neighbours' closes. Clip such a wick to max/min(open, close) (never touches open/close)."""
    if df is None or len(df) < 3:
        return df
    d = df.copy()
    pc, nc = d["close"].shift(1).fillna(d["close"]), d["close"].shift(-1).fillna(d["close"])
    top = pd.concat([d["open"], d["close"], pc, nc], axis=1).max(axis=1)
    bot = pd.concat([d["open"], d["close"], pc, nc], axis=1).min(axis=1)
    hi_bad = d["high"] > top * (1 + pct); lo_bad = d["low"] < bot * (1 - pct)
    d.loc[hi_bad, "high"] = d.loc[hi_bad, ["open", "close"]].max(axis=1)
    d.loc[lo_bad, "low"] = d.loc[lo_bad, ["open", "close"]].min(axis=1)
    n = int(hi_bad.sum() + lo_bad.sum())
    if n:
        print(f"[ws] clipped {n} spike wick(s) in WebSocket bars")
    return d
