"""QR-002 Phase 1 – SHADOW paper trading of the QR-001 shortlist (research exp/stock-call-audit, research/qr, 2-Dec-2026).

Owner, 2-Dec-2026: "Approve the shortlisted GOLD, SILVER and ZINC strategies for SHADOW trading only. Do not modify existing
production strategies or issue customer-facing calls from these experimental rules."

=> This module NEVER appends to `msgs`, never writes the call ledger and never places orders. It only keeps its own records in
   state["qrshadow"]: open / closed paper trades and an append-only, hash-chained forward log of every signal and exit.

Rules are the exact QR-001 configurations (research/qr/signals.py + exits.py):
  * signal on a COMPLETED candle of the rule's timeframe (MCX day-anchored 1h / 2h / 4h blocks from 09:00);
  * entry = the NEXT candle's open; stop = entry -/+ k x ATR14 (Wilder) of the signal candle;
  * stop is checked before the target inside a candle; a gap through stop / target fills at that candle's open;
  * exits: fixed R target, TIME (hold to the max-hold candle) or TRAIL (stop follows best close - 2 ATR, never loosens);
  * max hold = 24 candles (1h, 2h) / 20 candles (4h) counted from the signal candle + 1, closed at that candle's close;
  * a trade never holds across a contract roll: closed at the last close on the old contract;
  * costs = 0.0175 % + 2 ticks per round trip, deducted in R.
Any change to a rule's configuration must get a new VERSION (new forward record); the frozen config hash is logged with each event.
"""
import hashlib
import json

import numpy as np
import pandas as pd

STAT = 0.000175
TICK = {"GOLD": 1.0, "SILVER": 1.0, "ZINC": 0.05}
MAXH = {"1h": 24, "2h": 24, "4h": 20}
HOURS = {"1h": 1, "2h": 2, "4h": 4}

# rid: (commodity, tf, signal, filter, side, stop ATR x, exit, QR-001 TEST 2026 record)
RULES = {
    "QR1_ZINC_4h_EMAPB9_A1_05R":   ("ZINC", "4h", "EMAPB_9", None, "BUY", 1.0, "0.5R", "80 trades 80.0% won +0.16R PF1.73"),
    "QR1_ZINC_4h_EMAPB9_A15_05R":  ("ZINC", "4h", "EMAPB_9", None, "BUY", 1.5, "0.5R", "61 trades 82.0% won +0.20R PF2.18"),
    "QR1_ZINC_2h_EMAPB13_A2_05R":  ("ZINC", "2h", "EMAPB_13", None, "BUY", 2.0, "0.5R", "71 trades 77.5% won +0.14R PF1.64"),
    "QR1_ZINC_2h_EMAPB20_A2_05R":  ("ZINC", "2h", "EMAPB_20", None, "BUY", 2.0, "0.5R", "55 trades 80.0% won +0.19R PF2.01"),
    "QR1_GOLD_1h_DON30_A2_TIME":   ("GOLD", "1h", "DON_30", None, "BUY", 2.0, "TIME", "40 trades 40% won +0.44R PF1.80"),
    "QR1_GOLD_2h_DON30_A15_TRAIL": ("GOLD", "2h", "DON_30", None, "BUY", 1.5, "TRAIL", "23 trades 52% won +0.97R PF3.38"),
    "QR1_GOLD_2h_HA5_RSI60_A2_25R": ("GOLD", "2h", "HA_5", "RSI60", "BUY", 2.0, "2.5R", "20 trades 50% won +0.43R PF1.91"),
    "QR1_SILVER_2h_ATREX15_A2_TRAIL": ("SILVER", "2h", "ATREX_1.5", None, "BUY", 2.0, "TRAIL", "21 trades 48% won +0.72R PF3.68"),
}
VERSION = "v1"
NAMES = tuple(sorted({r[0] for r in RULES.values()}))


def config_hash(rid):
    return hashlib.sha256(json.dumps([rid, VERSION, RULES[rid][:7], MAXH[RULES[rid][1]]]).encode()).hexdigest()[:16]


# ── indicators (identical to research/qr/ind.py) ────────────────────────────────────────────────────────────────────
def _ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def _wilder(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def _atr(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]
    return _wilder(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), n)


def _rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    up, dn = _wilder(np.clip(d, 0, None), n), _wilder(np.clip(-d, 0, None), n)
    return 100 - 100 / (1 + up / np.where(dn > 0, dn, np.nan))


def _shift(x, k=1):
    x = np.asarray(x, float)
    return np.r_[np.full(k, np.nan), x[:-k]]


def _heikin(o, h, l, c):
    hc = (o + h + l + c) / 4
    ho = np.empty_like(c); ho[0] = (o[0] + c[0]) / 2
    for i in range(1, len(c)):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    return ho, hc


def signal_mask(f, sig, filt=None):
    """BUY mask over the candles of f (research/qr/signals.build + filters.build, BUY side)."""
    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    a = _atr(h, l, c, 14)
    fam, par = sig.split("_", 1)
    if fam == "EMAPB":
        n = int(par); en, et = _ema(c, n), _ema(c, 50)
        m = (en > et) & (l <= en) & (c > en) & (c > o)
    elif fam == "DON":
        N = int(par)
        hh = _shift(pd.Series(h).rolling(N, min_periods=N).max().to_numpy())
        with np.errstate(invalid="ignore"):
            m = (c > hh) & ~(_shift(c) > _shift(hh))
    elif fam == "HA":
        k = int(par); ho, hc = _heikin(o, h, l, c); hb = hc > ho
        rb = pd.Series(hb).rolling(k).sum().to_numpy() == k
        m = rb & np.nan_to_num(_shift(~hb, k)).astype(bool)
    elif fam == "ATREX":
        k = float(par)
        pmid, prng, pa = _shift((h + l) / 2), _shift(h - l), _shift(a)
        with np.errstate(invalid="ignore"):
            m = (prng >= k * pa) & (_shift(c) < _shift(o)) & (c > pmid)
    else:
        raise ValueError(sig)
    if filt == "RSI60":
        with np.errstate(invalid="ignore"):
            m = m & (_rsi(c, 14) > 60)
    return np.nan_to_num(np.asarray(m, float)).astype(bool), a


# ── candles ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def frame(h1, tf, partial=False):
    """Completed day-anchored MCX candles of tf from COMPLETED 1-hour candles. A 2h / 4h block counts as complete when it has
    its full number of hours or when a later 1-hour candle exists (the last block of a session is shorter)."""
    if h1 is None or not len(h1):
        return None
    d = h1.sort_values("time").drop_duplicates("time").reset_index(drop=True)
    d["time"] = pd.to_datetime(d["time"])
    if tf == "1h":
        return d[["time", "open", "high", "low", "close"]].reset_index(drop=True)
    hrs = HOURS[tf]
    day = d["time"].dt.normalize()
    k = day + pd.to_timedelta(9 + ((d["time"].dt.hour - 9).clip(lower=0) // hrs) * hrs, unit="h")
    g = d.groupby(k)
    out = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"), n=("close", "size"))
    out = out.reset_index().rename(columns={"index": "time", "time": "time"})
    out.columns = ["time", "open", "high", "low", "close", "n"]
    if partial:                                               # include a still-forming last block (used for roll exits)
        return out.drop(columns="n").reset_index(drop=True)
    last_ok = (out["n"] >= hrs) | (out.index < len(out) - 1)
    return out[last_ok].drop(columns="n").reset_index(drop=True)


# ── one trade, same arithmetic as research/qr/exits._walk ────────────────────────────────────────────────────────────
def simulate(f, i, k_stop, exit_, maxh, a_i, cost_frac):
    """Trade from signal candle i (BUY). Returns dict(status OPEN/CLOSED, entry, stop, risk, R, exit_px, exit_time, why, mfe, mae)."""
    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    n = len(c)
    if i + 1 >= n:
        return dict(status="PENDING")
    e = o[i + 1]; stop = e - k_stop * a_i; risk = e - stop
    cr = cost_frac * e / risk
    L = i + 1 + maxh
    tgt = e + float(exit_[:-1]) * risk if exit_.endswith("R") else None
    tstop, best = stop, e
    mfe = mae = 0.0
    for j in range(i + 1, min(L, n - 1) + 1):
        oj, hj, lj, cj = o[j], h[j], l[j], c[j]
        mfe = max(mfe, (hj - e) / risk); mae = min(mae, (lj - e) / risk)
        s_ = tstop if exit_ == "TRAIL" else stop
        if j > i + 1 and oj <= s_:
            return dict(status="CLOSED", entry=e, stop=stop, risk=risk, R=(oj - e) / risk - cr, exit_px=oj, exit_j=j, why="gap through stop", mfe=mfe, mae=mae)
        if lj <= s_:
            return dict(status="CLOSED", entry=e, stop=stop, risk=risk, R=(s_ - e) / risk - cr, exit_px=s_, exit_j=j,
                        why="trailing stop" if exit_ == "TRAIL" and s_ > stop else "stop", mfe=mfe, mae=mae)
        if tgt is not None and hj >= tgt:
            px = oj if (j > i + 1 and oj >= tgt) else tgt
            return dict(status="CLOSED", entry=e, stop=stop, risk=risk, R=(px - e) / risk - cr, exit_px=px, exit_j=j, why="target", mfe=mfe, mae=mae)
        if exit_ == "TRAIL":
            if cj > best:
                best = cj
            tstop = max(tstop, best - 2.0 * a_i)
    if n - 1 >= L:
        return dict(status="CLOSED", entry=e, stop=stop, risk=risk, R=(c[L] - e) / risk - cr, exit_px=c[L], exit_j=L, why="max hold", mfe=mfe, mae=mae)
    return dict(status="OPEN", entry=e, stop=stop, risk=risk, R=(c[n - 1] - e) / risk - cr, exit_px=None, exit_j=None, why="open",
                mfe=mfe, mae=mae, trail_stop=tstop if exit_ == "TRAIL" else None)


# ── store + immutable forward log ───────────────────────────────────────────────────────────────────────────────────
def store(state):
    return state.setdefault("qrshadow", dict(open=[], closed=[], log=[], seen=[]))


def _log(st, now, event, rid, data):
    prev = st["log"][-1]["hash"] if st["log"] else "genesis"
    body = dict(seq=len(st["log"]) + 1, time=str(now), event=event, rule=rid, version=VERSION, config=config_hash(rid), data=data)
    body["prev"] = prev
    body["hash"] = hashlib.sha256((prev + json.dumps(body, sort_keys=True, default=str)).encode()).hexdigest()[:24]
    st["log"].append(body)                                   # append-only: never trimmed or rewritten


def verify_log(state):
    """True when the hash chain is intact (nothing edited or removed)."""
    prev = "genesis"
    for b in store(state)["log"]:
        x = {k: v for k, v in b.items() if k != "hash"}
        if x.get("prev") != prev or hashlib.sha256((prev + json.dumps(x, sort_keys=True, default=str)).encode()).hexdigest()[:24] != b["hash"]:
            return False
        prev = b["hash"]
    return True


def run(state, name, c, h1, q, now):
    """Every scan, per MCX commodity: detect new signals on completed candles, advance open paper trades. Never sends anything."""
    if name not in NAMES:
        return {}
    st = store(state)
    token = str((c or {}).get("token") or "")
    ltp = float((q or {}).get("ltp") or 0)
    info = {}
    tfs = {r[1] for r in RULES.values() if r[0] == name}
    frames = {tf: frame(h1, tf) for tf in tfs}
    frames_p = {tf: frame(h1, tf, partial=True) for tf in tfs}
    tk = st.setdefault("tokens", {})
    if token and (name not in tk or tk[name]["token"] != token):
        tk[name] = dict(token=token, since=str(now))
    tok_since = pd.Timestamp(tk[name]["since"]) if name in tk else None
    # 1) advance open trades
    keep = []
    for r in st["open"]:
        if r["name"] != name:
            keep.append(r); continue
        rid = r["rule"]; _, tf, sig, filt, side, k, ex_, _ = RULES[rid]
        f = frames.get(tf)
        if r.get("token") and token and r["token"] != token:               # contract rolled: close at the last old-contract close
            if r.get("entry") is None and r.get("roll_R") is None:          # research: no trade when the roll comes first
                _log(st, now, "cancel", rid, dict(key=r["key"], why="contract roll before entry"))
                continue
            if r.get("entry") is None:                                      # entry candle = the old contract's last, shorter one
                r.update(entry=r["roll_entry"], risk=r["roll_risk"], stop=r["roll_entry"] - k * r["atr"], entry_time=r.get("roll_entry_time"),
                         cost_R=r["cost_frac"] * r["roll_entry"] / r["roll_risk"])
            # research: the trade is resolved on the old contract's candles up to its last close (stop / target inside the final,
            # shorter block included) -> result computed on the previous scan with the forming block treated as complete
            px = r.get("roll_px") or r.get("last_close") or r["entry"]
            R = r["roll_R"] if r.get("roll_R") is not None else (px - r["entry"]) / r["risk"] - r["cost_R"]
            r.update(status="CLOSED", exit_px=px, R=round(R, 4), why="contract roll", closed=str(now), exit_time=r.get("last_time"))
            st["closed"].append(r); _log(st, now, "exit", rid, dict(key=r["key"], exit_px=px, R=round(R, 4), why="contract roll"))
            continue
        if f is None or not len(f):
            keep.append(r); continue
        idx = np.flatnonzero(f["time"].to_numpy() == np.datetime64(pd.Timestamp(r["signal_time"])))
        if not len(idx):
            keep.append(r); continue
        res = simulate(f, int(idx[0]), k, ex_, MAXH[tf], r["atr"], r["cost_frac"])
        fp = frames_p.get(tf)
        if res["status"] in ("OPEN", "PENDING") and fp is not None and len(fp) > idx[0] + 1:
            # provisional result with the still-forming last candle treated as complete: used only if the contract rolls next
            rp = simulate(fp, int(idx[0]), k, ex_, MAXH[tf], r["atr"], r["cost_frac"])
            r.update(roll_R=round(rp["R"], 4), roll_px=rp["exit_px"] if rp["status"] == "CLOSED" else float(fp["close"].iat[-1]),
                     last_time=str(fp["time"].iat[rp["exit_j"]] if rp["status"] == "CLOSED" else fp["time"].iat[-1]),
                     roll_entry=rp["entry"], roll_risk=rp["risk"], roll_entry_time=str(fp["time"].iat[int(idx[0]) + 1]))
        if res["status"] == "PENDING":
            keep.append(r); continue
        if r.get("entry") is None:
            r.update(entry=res["entry"], stop=res["stop"], risk=res["risk"], cost_R=r["cost_frac"] * res["entry"] / res["risk"],
                     entry_time=str(f["time"].iat[int(idx[0]) + 1]))
            _log(st, now, "entry", rid, dict(key=r["key"], entry=res["entry"], stop=round(res["stop"], 4), entry_time=r["entry_time"]))
        r.update(mfe=round(res["mfe"], 3), mae=round(res["mae"], 3), last_close=float(f["close"].iat[-1]))
        if res["status"] == "CLOSED":
            r.update(status="CLOSED", exit_px=res["exit_px"], exit_time=str(f["time"].iat[res["exit_j"]]), R=round(res["R"], 4),
                     why=res["why"], closed=str(now))
            st["closed"].append(r)
            _log(st, now, "exit", rid, dict(key=r["key"], exit_px=res["exit_px"], exit_time=r["exit_time"], R=r["R"], why=res["why"],
                                            mfe=r["mfe"], mae=r["mae"]))
        else:
            r.update(open_R=round(res["R"], 4), trail_stop=res.get("trail_stop"))
            keep.append(r)
    st["open"] = keep
    # 2) new signals on the last completed candles of each rule's timeframe (last 3, so a missed scan does not lose one;
    #    never earlier than the first scan of this module -> no back-filled history)
    since = pd.Timestamp(st.setdefault("since", str(now)))
    for rid, (nm, tf, sig, filt, side, k, ex_, rec) in RULES.items():
        if nm != name:
            continue
        f = frames.get(tf)
        if f is None or len(f) < 120:
            info[rid] = "not enough candles"; continue
        m, a = signal_mask(f, sig, filt)
        info[rid] = "no signal"
        for i in range(len(f) - 3, len(f)):
            t_end = f["time"].iat[i] + pd.Timedelta(hours=HOURS[tf])
            if not m[i] or t_end <= since:
                continue
            key = f"{rid}|{f['time'].iat[i]:%Y-%m-%d %H:%M}"
            if key in st["seen"]:
                info[rid] = "already recorded"; continue
            st["seen"] = (st["seen"] + [key])[-2000:]
            sig_t = f["time"].iat[i]
            if tok_since is not None and since < tok_since and sig_t < tok_since.normalize():
                # research: a signal on the expiring contract's last candle is not traded (the entry would be on the new one)
                _log(st, now, "skip", rid, dict(key=key, why="signal candle on the previous contract (roll) – no trade"))
                continue
            busy = any(r["rule"] == rid for r in st["open"]) or any(
                r["rule"] == rid and r.get("exit_time") and pd.Timestamp(r["exit_time"]) >= sig_t for r in st["closed"][-20:])
            cf = STAT + 2 * TICK[name] / float(f["close"].iat[i])
            data = dict(key=key, signal_time=str(sig_t), signal_close=float(f["close"].iat[i]), atr=float(a[i]),
                        ltp_at_detection=ltp or None, detected=str(now), token=token, skipped_busy=busy)
            _log(st, now, "signal", rid, data)
            if busy:                                                # research: one trade at a time per rule (no overlap)
                info[rid] = "signal while a trade is open – logged, not taken"; continue
            st["open"].append(dict(rule=rid, name=name, tf=tf, side=side, key=key, signal_time=str(sig_t), atr=float(a[i]),
                                   cost_frac=cf, token=token, entry=None, status="OPEN", detected=str(now),
                                   ltp_at_detection=ltp or None, version=VERSION, config=config_hash(rid)))
            info[rid] = "SIGNAL (shadow, not sent)"
            print(f"[qr-shadow] {rid} {name} BUY signal on {tf} candle {sig_t} – logged only, never sent")
    return info


# ── review ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def overlaps(state):
    """Pairs of rules whose paper trades were open at the same time on the same commodity (correlated exposure)."""
    st = store(state)
    rows = [r for r in st["closed"] + st["open"] if r.get("entry_time")]
    out = {}
    for x in range(len(rows)):
        for y in range(x + 1, len(rows)):
            a, b = rows[x], rows[y]
            if a["name"] != b["name"] or a["rule"] == b["rule"]:
                continue
            a0, a1 = pd.Timestamp(a["entry_time"]), pd.Timestamp(a.get("exit_time") or "2100-01-01")
            b0, b1 = pd.Timestamp(b["entry_time"]), pd.Timestamp(b.get("exit_time") or "2100-01-01")
            if a0 <= b1 and b0 <= a1:
                k_ = tuple(sorted((a["rule"], b["rule"])))
                out[k_] = out.get(k_, 0) + 1
    return out


def summary(state):
    st = store(state)
    rows = []
    for rid in RULES:
        cl = [r for r in st["closed"] if r["rule"] == rid]
        R = np.array([r["R"] for r in cl], float)
        rows.append(dict(rule=rid, version=VERSION, closed=len(cl), open=sum(r["rule"] == rid for r in st["open"]),
                         win=float((R > 0).mean()) if len(R) else None, mean_R=float(R.mean()) if len(R) else None,
                         sum_R=float(R.sum()) if len(R) else 0.0, research=RULES[rid][7]))
    return dict(rules=rows, overlaps={" & ".join(k): v for k, v in overlaps(state).items()}, log_events=len(st["log"]),
                log_intact=verify_log(state))
