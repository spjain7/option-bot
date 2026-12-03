"""QR-009 SHADOW tracking of the 17 stock-futures rules that survived QR-008 (research branch exp/stock-call-audit, research/qr8 + qr9).

Owner, 3-Dec-2026: "Add the SILVER Easy Trendline BUY and all 17 surviving stock strategies to SHADOW tracking only. Do not send
customer-facing calls."  => this module NEVER sends Telegram, never writes the call ledger, never places orders. It keeps its own
state file (qr9/state.json on the qr9-shadow branch) with open / closed paper trades and an append-only, hash-chained log of every
signal, entry and exit.

Data: the official NSE futures end-of-day files that the nightly "Research - NSE futures" job already saves (research-nse-fut
branch): near-month contract each day, rolled the day after expiry and ratio back-adjusted - the same continuous series the research
used (research/qr8/data.py _nse_continuous), so live signals match the backtest exactly (parity test in tests/test_qr9_shadow.py).
(The cash price was checked as a proxy and does NOT match well enough: several rules lose 5-15 points of accuracy on cash.)
Rules are replayed every evening on the adjusted daily series exactly as the research simulator (research/qr8/sim.py):
  signal at a CLOSE -> entry at the NEXT session's OPEN -> exit at the CLOSE of the first session whose exit condition is true
  (checked from the entry session itself), one trade at a time per rule, max 250 sessions. No stop, no target (as published).
Only signals on or after the first run of this module are recorded (no back-filled history).
python -m cashstock.qr9_shadow [--dry]   (run by .github/workflows/research-nse-fut.yml after the nightly fetch)"""
import hashlib
import json
import os
import sys
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STATE = Path(os.getenv("QR9_STATE", str(ROOT / "state/qr9/state.json")))
FUT = ROOT / "research/data/nse_fut"
VERSION = "v1"
COST = 0.0006            # round-trip cost used in research for stock futures (statutory + spread)

# rid: (symbol, family, side, variant, QR-008 record)
RULES = {
    "QR9_IDFCFIRSTB_BB_BUY_TREND": ("IDFCFIRSTB", "BB", "BUY", "TREND", "20 tr 90.0% (UNSEEN 5/5) PF 6.7"),
    "QR9_MUTHOOTFIN_HZ_BUY":       ("MUTHOOTFIN", "HZ", "BUY", "ORIG", "36 tr 88.9% (UNSEEN 92.9%) PF 3.9"),
    "QR9_SIEMENS_HZ_BUY":          ("SIEMENS", "HZ", "BUY", "ORIG", "40 tr 87.5% (UNSEEN 72.7%) PF 5.0"),
    "QR9_MOTHERSON_MADEV_SELL":    ("MOTHERSON", "MADEV", "SELL", "ORIG", "42 tr 83.3% (UNSEEN 90.0%) PF 1.5"),
    "QR9_NHPC_MADEV_SELL":         ("NHPC", "MADEV", "SELL", "ORIG", "41 tr 82.9% (UNSEEN 87.5%) PF 2.9"),
    "QR9_HINDUNILVR_MADEV_SELL":   ("HINDUNILVR", "MADEV", "SELL", "ORIG", "49 tr 79.6% (UNSEEN 92.3%) PF 1.4"),
    "QR9_OIL_BB_SELL":             ("OIL", "BB", "SELL", "ORIG", "43 tr 79.1% (UNSEEN 94.1%) PF 3.1"),
    "QR9_EICHERMOT_MADEV_BUY":     ("EICHERMOT", "MADEV", "BUY", "ORIG", "64 tr 78.1% (UNSEEN 80.0%) PF 4.5"),
    "QR9_VOLTAS_MADEV_BUY":        ("VOLTAS", "MADEV", "BUY", "ORIG", "63 tr 77.8% (UNSEEN 81.8%) PF 2.0"),
    "QR9_JSWSTEEL_MADEV_BUY":      ("JSWSTEEL", "MADEV", "BUY", "ORIG", "49 tr 75.5% (UNSEEN 78.6%) PF 1.8"),
    "QR9_IDFCFIRSTB_BB_BUY":       ("IDFCFIRSTB", "BB", "BUY", "ORIG", "60 tr 75.0% (UNSEEN 86.7%) PF 1.7"),
    "QR9_AMBUJACEM_MADEV_BUY":     ("AMBUJACEM", "MADEV", "BUY", "ORIG", "64 tr 75.0% (UNSEEN 80.0%) PF 1.4"),
    "QR9_HINDPETRO_MADEV_BUY":     ("HINDPETRO", "MADEV", "BUY", "ORIG", "82 tr 74.4% (UNSEEN 79.2%) PF 2.1"),
    "QR9_CONCOR_MADEV_SELL":       ("CONCOR", "MADEV", "SELL", "ORIG", "67 tr 73.1% (UNSEEN 81.2%) PF 3.3"),
    "QR9_BEL_MADEV_BUY":           ("BEL", "MADEV", "BUY", "ORIG", "70 tr 72.9% (UNSEEN 84.2%) PF 2.1"),
    "QR9_AMBUJACEM_BB_BUY":        ("AMBUJACEM", "BB", "BUY", "ORIG", "94 tr 72.3% (UNSEEN 88.9%) PF 1.3"),
    "QR9_COLPAL_BB_SELL":          ("COLPAL", "BB", "SELL", "ORIG", "100 tr 71.0% (UNSEEN 80.6%) PF 2.1"),
}
SYMBOLS = tuple(sorted({r[0] for r in RULES.values()}))
FAMILY = {"BB": "Bollinger range trading (Commodity_Trader_AI): close at/through the 20-day 2-SD band, exit back inside",
          "HZ": "Hurst + Z-score mean reversion (Commodity-Futures-Strategy-Archetype-Research): |Z20| > 2 with Hurst < 0.5, exit Z through 0",
          "MADEV": "5% from SMA20 + RSI14 extreme (Commodity_Trader_AI): exit when the condition is no longer true"}


def config_hash(rid):
    return hashlib.sha256(json.dumps([rid, VERSION, RULES[rid][:4], COST]).encode()).hexdigest()[:16]


# ── indicators: identical to research/qr8/ind.py ─────────────────────────────────────────────────────────────────────
def _sma(x, n):
    return pd.Series(x).rolling(n).mean().to_numpy()


def _std(x, n):
    return pd.Series(x).rolling(n).std().to_numpy()


def _rsi_sma(c, n=14):
    d = np.diff(c, prepend=np.nan)
    g = pd.Series(np.where(d > 0, d, 0)).rolling(n).mean(); lo = pd.Series(np.where(d < 0, -d, 0)).rolling(n).mean()
    return (100 - 100 / (1 + g / lo)).to_numpy()


def _hurst(c, win=252, lags=(2, 4, 8, 16, 32)):
    x = np.log(c); n = len(x); H = np.full(n, np.nan); L = np.log(lags)
    sds = np.column_stack([pd.Series(x).diff(k).rolling(win).std().to_numpy() for k in lags])
    ok = ~np.isnan(sds).any(1)
    Y = np.log(sds[ok]); Lm = L - L.mean()
    H[ok] = ((Y - Y.mean(1, keepdims=True)) * Lm).sum(1) / (Lm ** 2).sum()
    return H


def _shift(a):
    a = np.asarray(a, float)
    return np.r_[np.nan, a[:-1]]


def masks(c, family, side, variant):
    """(signal, exit) boolean arrays on daily closes – research/qr8/strategies.py d03 / d07 / d09 (+ TREND filter)."""
    c = np.asarray(c, float); s = 1 if side == "BUY" else -1
    if family == "BB":
        m, sd = _sma(c, 20), _std(c, 20)
        on = (c <= m - 2 * sd) if s > 0 else (c >= m + 2 * sd)
        sig = on & ~(_shift(on) > 0); ex = ~on
    elif family == "MADEV":
        m = _sma(c, 20); dev = (c - m) / m; r = _rsi_sma(c, 14)
        on = ((dev < -0.05) & (r < 30)) if s > 0 else ((dev > 0.05) & (r > 70))
        sig = on & ~(_shift(on) > 0); ex = ~on
    elif family == "HZ":
        z = (c - _sma(c, 20)) / _std(c, 20); H = _hurst(c)
        sig = (H < 0.5) & ((z < -2) if s > 0 else (z > 2)); ex = (z >= 0) if s > 0 else (z <= 0)
    else:
        raise ValueError(family)
    if variant == "TREND":
        s200 = _sma(c, 200); sig = sig & ((c > s200) if s > 0 else (c < s200))
    return np.nan_to_num(sig.astype(float)).astype(bool), np.nan_to_num(ex.astype(float)).astype(bool) & ~np.isnan(c)


def replay(d, family, side, variant, cap=250):
    """trades on a daily frame (columns day, open, close): list of dicts; the last one may be OPEN (or PENDING entry)."""
    o, c = d.open.to_numpy(float), d.close.to_numpy(float); day = d.day.to_numpy(); n = len(c)
    sig, ex = masks(c, family, side, variant); s = 1 if side == "BUY" else -1
    out = []; busy = -1
    for i in np.flatnonzero(sig):
        e = i + 1
        if e <= busy:
            continue
        if e >= n:                                                     # signal on the latest close: entry tomorrow
            out.append(dict(signal=str(day[i])[:10], signal_close=float(c[i]), status="PENDING")); break
        j = e; L = min(e + cap - 1, n - 1); xi = None
        while j <= L:
            if ex[j]:
                xi = j; break
            j += 1
        if xi is None and e + cap - 1 < n:
            xi = e + cap - 1
        t = dict(signal=str(day[i])[:10], signal_close=float(c[i]), entry_day=str(day[e])[:10], entry=float(o[e]))
        if xi is None:
            t.update(status="OPEN", last_day=str(day[-1])[:10], last_close=float(c[-1]),
                     open_ret=round(s * (c[-1] / o[e] - 1) - COST, 5)); out.append(t); break
        t.update(status="CLOSED", exit_day=str(day[xi])[:10], exit=float(c[xi]), ret=round(s * (c[xi] / o[e] - 1) - COST, 5),
                 days=int(xi - e + 1))
        out.append(t); busy = xi
    return out


def continuous(A, sym):
    """near-month futures, rolled the day after expiry, ratio back-adjusted with both contracts' closes on the old contract's last
    day (identical to research/qr8/data.py _nse_continuous). A: rows date, symbol, expiry, open, high, low, close."""
    a = A[(A.symbol == sym) & (A.close > 0)].sort_values(["date", "expiry"])
    d = a.groupby("date").head(1).reset_index(drop=True).rename(columns={"date": "time"})
    sw = np.flatnonzero((d.expiry != d.expiry.shift()).to_numpy())[1:]
    f = np.ones(len(d))
    for i in sw:
        r = a[(a.date == d.time.iat[i - 1]) & (a.expiry == d.expiry.iat[i])].close
        if len(r):
            f[:i] *= float(r.iloc[0]) / d.close.iat[i - 1]
    for k in ("open", "high", "low", "close"):
        d[k] = d[k] * f
    for k in ("open", "high", "low"):                                # NSE prints 0 for O/H/L on no-trade days
        d[k] = d[k].where(d[k] > 0, d["close"])
    d["day"] = pd.to_datetime(d.time).dt.normalize()
    return d.drop_duplicates("day").reset_index(drop=True)


def load_futures(years=4):
    fs = sorted(FUT.glob("20*.parquet"))[-years:]
    A = pd.concat([pd.read_parquet(f) for f in fs], ignore_index=True)
    A = A[(A.kind == "STK") & A.symbol.isin(SYMBOLS)].copy()
    A["date"] = pd.to_datetime(A.date); A["expiry"] = pd.to_datetime(A.expiry)
    return A


def adjusted(P, sym):
    """EQ (or BE) daily bars, back-adjusted with NSE PREVCLOSE (splits, bonus, rights, dividends)."""
    x = P[(P.symbol == sym) & P.series.isin(["EQ", "BE"])].sort_values("date").drop_duplicates("date", keep="last")
    x = x[x.close > 0].reset_index(drop=True)
    if not len(x):
        return x
    f = (x.prevclose / x.close.shift()).fillna(1.0).to_numpy()
    f = np.where((f > 0) & np.isfinite(f), f, 1.0)
    cum = np.cumprod(f[::-1])[::-1]                                   # product of later factors
    adj = np.r_[cum[1:], 1.0]
    for k in ("open", "high", "low", "close"):
        x[k] = x[k] * adj
    x["day"] = pd.to_datetime(x.date).dt.normalize()
    return x


# ── state + hash-chained log ─────────────────────────────────────────────────────────────────────────────────────────
def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def store(st):
    st.setdefault("since", None); st.setdefault("open", {}); st.setdefault("closed", []); st.setdefault("log", [])
    st.setdefault("seen", [])
    return st


def _log(st, now, ev, rid, data):
    prev = st["log"][-1]["hash"] if st["log"] else "GENESIS"
    body = dict(t=str(now), ev=ev, rule=rid, version=VERSION, config=config_hash(rid), data=data, prev=prev)
    body["hash"] = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    st["log"].append(body)


def verify_log(st):
    prev = "GENESIS"
    for b in st.get("log", []):
        x = {k: v for k, v in b.items() if k != "hash"}
        if b["prev"] != prev or hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest() != b["hash"]:
            return False
        prev = b["hash"]
    return True


def run(A, st, now, data_day):
    """process one NSE data day. A = NSE futures rows (>= 2 years). Returns per-rule status. Never sends anything."""
    st = store(st)
    if st["since"] is None:
        st["since"] = str(pd.Timestamp(data_day).date())
    since = pd.Timestamp(st["since"])
    info = {}
    frames = {s: continuous(A[A.date <= pd.Timestamp(data_day)], s) for s in SYMBOLS}
    for rid, (sym, fam, side, var, rec) in RULES.items():
        d = frames.get(sym)
        if d is None or len(d) < 300:
            info[rid] = "not enough data"; continue
        d = d[d.day <= pd.Timestamp(data_day)]
        tr = [t for t in replay(d, fam, side, var) if pd.Timestamp(t["signal"]) >= since]
        info[rid] = "no signal"
        for t in tr:
            key = f"{rid}|{t['signal']}"
            if key not in st["seen"]:
                st["seen"].append(key)
                _log(st, now, "signal", rid, dict(key=key, symbol=sym, side=side, signal_close=round(t["signal_close"], 2)))
                print(f"[qr9-shadow] {rid} {side} signal {sym} close {t['signal']} – logged only, never sent")
            o = st["open"].get(rid)
            if t["status"] == "PENDING":
                st["open"][rid] = dict(key=key, symbol=sym, side=side, signal=t["signal"], status="PENDING"); info[rid] = "SIGNAL (entry next open)"
                continue
            if o is None or o.get("status") == "PENDING" or o.get("key") != key:
                if not any(c_["key"] == key for c_ in st["closed"]):
                    _log(st, now, "entry", rid, dict(key=key, entry_day=t["entry_day"], entry=round(t["entry"], 2)))
                    o = dict(key=key, symbol=sym, side=side, signal=t["signal"], entry_day=t["entry_day"], entry=round(t["entry"], 2),
                             status="OPEN", version=VERSION, config=config_hash(rid))
                    st["open"][rid] = o
            if t["status"] == "CLOSED" and not any(c_["key"] == key for c_ in st["closed"]):
                c_ = dict(st["open"].get(rid) or {}, key=key, symbol=sym, side=side, signal=t["signal"], entry_day=t["entry_day"],
                          entry=round(t["entry"], 2), exit_day=t["exit_day"], exit=round(t["exit"], 2), ret=t["ret"], days=t["days"],
                          status="CLOSED")
                st["closed"].append(c_); st["open"].pop(rid, None)
                _log(st, now, "exit", rid, dict(key=key, exit_day=t["exit_day"], exit=round(t["exit"], 2), ret=t["ret"]))
                info[rid] = f"closed {t['ret'] * 100:+.2f}%"
            elif t["status"] == "OPEN":
                st["open"][rid].update(last_day=t["last_day"], last_close=round(t["last_close"], 2), open_ret=t["open_ret"])
                info[rid] = f"open {t['open_ret'] * 100:+.2f}%"
    st["last_day"] = str(pd.Timestamp(data_day).date()); st["log_intact"] = verify_log(st)
    return info


def summary(st):
    st = store(st); rows = []
    for rid in RULES:
        cl = [c for c in st["closed"] if c["key"].startswith(rid + "|")]
        r = np.array([c["ret"] for c in cl], float)
        rows.append(dict(rule=rid, closed=len(cl), open=rid in st["open"], win=float((r > 0).mean()) if len(r) else None,
                         mean_ret=float(r.mean()) if len(r) else None, research=RULES[rid][4]))
    return dict(rules=rows, since=st["since"], log_events=len(st["log"]), log_intact=verify_log(st))


def main(dry=False):
    A = load_futures()
    data_day = A.date.max()
    st = store(load_state())
    if st.get("last_day") == str(data_day.date()):
        print(f"[qr9-shadow] {data_day.date()} already processed"); return
    info = run(A, st, pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None), data_day)
    for k, v in info.items():
        print(f"[qr9-shadow] {k}: {v}")
    if not dry:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st, default=str))


if __name__ == "__main__":
    main(dry="--dry" in sys.argv)
