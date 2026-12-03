"""QR-009 SHADOW tracking of the SILVER Easy Trendline BUY (research exp/stock-call-audit, research/qr8 strategy I01 = public
Pine script github.com/Steinwealth/EasyTrendline, replicated; QR-008: 102 trades 73.5% won, UNSEEN 71.4%, PF 2.3; random entries
with the same exits win 65.4%, so the edge is NOT proven - that is what this shadow record is for).

Owner, 3-Dec-2026: "Add the SILVER Easy Trendline BUY ... to SHADOW tracking only. Do not send customer-facing calls."
=> never appends to msgs, never writes the call ledger, never places orders. Own records in state["qr9shadow"] with an append-only
hash-chained log (signal / entry / exit).

Every scan the rule is REPLAYED on the last 90 days of CLOSED 30-minute candles of the current contract (api.candles, cached per run)
exactly as research/qr8 (strategies.i01 + run.easytrend_sim). Replay on 60+ day windows reproduces every research trade
(tests/test_qr9_shadow.py); 25 days does not (EMA200 / trendline warm-up), hence the separate 90-day fetch.
  * trendlines from swing pivots (lookback 6, slope = ATR(6)/6); BUY when price breaks the falling line, EMA50 > EMA200 and
    SMA14(RSI14) > 48; buy-stop at line + 0.1 x daily ATR(5) (previous completed day), valid on the next 30m candle only;
  * stop 1.5 x daily ATR from the fill; after +0.7 ATR (close) the stop goes to entry + 0.3 ATR; trailing 2 x ATR behind the close;
  * exits at a close: RSI14 < 40 and close < EMA20 for 3 candles once +0.5 ATR in profit; close below the rising trendline once
    +0.8 ATR in profit; otherwise 200 candles; positions may be held overnight; a contract roll closes the paper trade.
Only signals after the first run of this module are recorded (no back-filled history)."""
import hashlib
import json

import numpy as np
import pandas as pd

RID = "QR9_SILVER_30m_EASYTREND_BUY"
VERSION = "v1"
NAME = "SILVER"
COST = 0.000535
L = 6


def config_hash():
    return hashlib.sha256(json.dumps([RID, VERSION, L, 0.1, 1.5, 0.7, 0.3, 2.0, 40, 3, 0.5, 0.8, 200, COST]).encode()).hexdigest()[:16]


def _ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def _rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def _atr(h, l, c, n):
    pc = np.r_[c[0], c[:-1]]
    return _rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), n)


def _rsi(c, n=14):
    d = np.diff(c, prepend=c[0]); up = _rma(np.clip(d, 0, None), n); dn = _rma(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def to30(c15):
    """closed 15m candles -> 30m candles anchored at 09:00 (only complete pairs at the end)."""
    d = c15[["time", "open", "high", "low", "close"]].copy(); d["time"] = pd.to_datetime(d.time)
    day = d.time.dt.normalize(); k = day + ((d.time - day) // pd.Timedelta("30min")) * pd.Timedelta("30min")
    g = d.groupby(k.rename("t")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                     n=("open", "size")).reset_index().rename(columns={"t": "time"})
    if len(g) and g.n.iat[-1] < 2 and (d.time.iat[-1] - g.time.iat[-1]) < pd.Timedelta("15min"):
        g = g.iloc[:-1]                                          # the 30m candle is still forming
    g["day"] = g.time.dt.normalize()
    return g.drop(columns="n").reset_index(drop=True)


def lines(d):
    h, l, c = (d[k].to_numpy(float) for k in ("high", "low", "close")); n = len(c)
    a = _atr(h, l, c, L) / L
    ph = np.full(n, np.nan); pl = np.full(n, np.nan)
    hh = pd.Series(h).rolling(2 * L + 1, center=True).max().to_numpy(); ll = pd.Series(l).rolling(2 * L + 1, center=True).min().to_numpy()
    for i in range(2 * L, n):
        j = i - L
        if h[j] == hh[j]:
            ph[i] = h[j]
        if l[j] == ll[j]:
            pl[i] = l[j]
    upper = np.zeros(n); lower = np.zeros(n); sph = spl = 0.0; upos = np.zeros(n); sa = np.zeros(n); sb = np.zeros(n)
    for i in range(n):
        if not np.isnan(ph[i]):
            sph = a[i]
        if not np.isnan(pl[i]):
            spl = a[i]
        sa[i] = sph; sb[i] = spl
        upper[i] = ph[i] if not np.isnan(ph[i]) else (upper[i - 1] - sph if i else 0)
        lower[i] = pl[i] if not np.isnan(pl[i]) else (lower[i - 1] + spl if i else 0)
        upos[i] = 0 if not np.isnan(ph[i]) else (1 if c[i] > upper[i] - sph * L else (upos[i - 1] if i else 0))
    return upper - sa * L, lower + sb * L, upos


def trades(d, daily):
    """replay on 30m candles d; daily = daily candles (day, high, low, close). Returns list of trades (last may be OPEN)."""
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close")); n = len(c)
    upL, loL, upos = lines(d)
    e50, e200, e20 = _ema(c, 50), _ema(c, 200), _ema(c, 20); r = _rsi(c, 14); rs = pd.Series(r).rolling(14).mean().to_numpy()
    atrD = pd.Series(_atr(daily.high.to_numpy(float), daily.low.to_numpy(float), daily.close.to_numpy(float), 5), index=daily.day).shift(1)
    aD = d.day.map(atrD).to_numpy(float)
    prev = np.r_[np.nan, upos[:-1]]
    sig = (upos > prev) & (e50 > e200) & (rs > 48) & (aD > 0)
    epx = upL + 0.1 * aD
    out = []; busy = -1
    for i in np.flatnonzero(sig[:-1]):
        e = i + 1
        if e <= busy or np.isnan(epx[i]):
            continue
        px = epx[i]
        if h[e] < px:
            continue
        px = max(px, o[e]); A = aD[i]; sl = px - 1.5 * A; cnt = 0; why = None; xi = None
        for j in range(e, min(n, e + 201)):
            if l[j] <= sl:
                xi = j; xp = min(sl, o[j]) if j > e else sl; why = "stop"; break
            pa = (c[j] - px) / A
            if pa >= 0.5:
                cnt = cnt + 1 if (r[j] < 40 and c[j] < e20[j]) else 0
                if cnt >= 3:
                    xi = j; xp = c[j]; why = "RSI exit"; break
            else:
                cnt = 0
            if pa >= 0.8 and c[j] < loL[j]:
                xi = j; xp = c[j]; why = "trendline exit"; break
            if pa >= 0.7:
                sl = max(sl, px + 0.3 * A)
            sl = max(sl, c[j] - 2 * A)
        t = dict(signal_time=str(d.time.iat[i]), entry_time=str(d.time.iat[e]), entry=round(float(px), 2), atrD=round(float(A), 2))
        if xi is None and e + 200 < n:
            xi = e + 200; xp = c[xi]; why = "200 candles"
        if xi is None:
            t.update(status="OPEN", stop=round(float(sl), 2), last_close=float(c[-1]), open_ret=round((c[-1] / px - 1) - COST, 5))
            out.append(t); break
        t.update(status="CLOSED", exit_time=str(d.time.iat[xi]), exit=round(float(xp), 2), ret=round(float(xp / px - 1) - COST, 5), why=why)
        out.append(t); busy = xi
    return out


def store(state):
    st = state.setdefault("qr9shadow", {})
    for k, v in (("since", None), ("open", None), ("closed", []), ("log", []), ("seen", []), ("token", None)):
        st.setdefault(k, v)
    return st


def _log(st, now, ev, data):
    prev = st["log"][-1]["hash"] if st["log"] else "GENESIS"
    body = dict(t=str(now), ev=ev, rule=RID, version=VERSION, config=config_hash(), data=data, prev=prev)
    body["hash"] = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    st["log"].append(body)


def verify_log(state):
    prev = "GENESIS"
    for b in store(state)["log"]:
        x = {k: v for k, v in b.items() if k != "hash"}
        if b["prev"] != prev or hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest() != b["hash"]:
            return False
        prev = b["hash"]
    return True


def closed30(df, now):
    d = df[["time", "open", "high", "low", "close"]].copy(); d["time"] = pd.to_datetime(d.time)
    d = d[d.time + pd.Timedelta("30min") <= pd.Timestamp(now)].drop_duplicates("time").sort_values("time").reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def run(state, name, c, api, now, ex="MCX"):
    """called every scan for MCX names; acts only for SILVER (current contract c). Never sends anything."""
    if name != NAME or api is None or not (c or {}).get("token"):
        return None
    raw = api.candles(ex, c["token"], "THIRTY_MINUTE", pd.Timestamp(now) - pd.Timedelta(days=90), pd.Timestamp(now))
    if raw is None or len(raw) < 250:
        return "not enough 30m candles"
    st = store(state)
    if st["since"] is None:
        st["since"] = str(now)
    token = str((c or {}).get("token") or "")
    if st["token"] and token and token != st["token"] and st["open"]:            # roll: close at the last old-contract close
        o = st["open"]; px = o.get("last_close") or o["entry"]
        o.update(status="CLOSED", exit_time=str(now), exit=px, ret=round(px / o["entry"] - 1 - COST, 5), why="contract roll")
        st["closed"].append(o); _log(st, now, "exit", dict(key=o["key"], exit=px, ret=o["ret"], why="contract roll")); st["open"] = None
    st["token"] = token or st["token"]
    d = closed30(raw, now)
    daily = d.groupby("day").agg(high=("high", "max"), low=("low", "min"), close=("close", "last")).reset_index()
    since = pd.Timestamp(st["since"])
    status = "no signal"
    for t in trades(d, daily):
        if pd.Timestamp(t["signal_time"]) + pd.Timedelta("30min") <= since:
            continue
        key = f"{RID}|{t['signal_time']}"
        if any(x["key"] == key for x in st["closed"]):
            continue
        if key not in st["seen"]:
            st["seen"] = (st["seen"] + [key])[-500:]
            _log(st, now, "signal+entry", dict(key=key, entry_time=t["entry_time"], entry=t["entry"], atrD=t["atrD"]))
            print(f"[qr9-shadow] {RID} BUY {NAME} filled {t['entry']} at {t['entry_time']} – logged only, never sent")
        rec = dict(key=key, rule=RID, version=VERSION, config=config_hash(), token=token, **{k: v for k, v in t.items()})
        if t["status"] == "CLOSED":
            st["closed"].append(rec); st["open"] = None
            _log(st, now, "exit", dict(key=key, exit_time=t["exit_time"], exit=t["exit"], ret=t["ret"], why=t["why"]))
            status = f"closed {t['ret'] * 100:+.2f}% ({t['why']})"
        else:
            st["open"] = rec; status = f"open {t['open_ret'] * 100:+.2f}%"
    return status


def summary(state):
    st = store(state); r = np.array([x["ret"] for x in st["closed"]], float)
    return dict(rule=RID, since=st["since"], closed=len(r), open=st["open"] is not None, win=float((r > 0).mean()) if len(r) else None,
                mean_ret=float(r.mean()) if len(r) else None, log_intact=verify_log(state),
                research="QR-008: 102 trades 73.5% won (UNSEEN 71.4%), PF 2.32; random entries with these exits 65.4%")
