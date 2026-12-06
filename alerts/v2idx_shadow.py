"""Intraday Research V2 – SHADOW (paper) tracking of the NIFTY / BANKNIFTY futures SELL family
"price at or below the previous week's low" (owner 6-Dec-2026: "ok do" to paper-tracking the lead; research branch
exp/intraday-v2, research/v2). NEVER sends Telegram, never writes the call ledger, never places orders, makes no Angel API
call. Own state file v2idx/state.json on the v2idx-shadow branch with every paper trade and an append-only hash-chained log.

Data: the 1-minute futures bars the live WebSocket collector already records (ws-bars branch). Front contract per day,
ratio back-adjusted at the roll, NSE session 09:15-15:30, resampled to 5-minute bars. Features, rules and the trade
simulation are copied unchanged from research/v2/events.py + discover.py (rules frozen in alerts/v2idx_rules.json,
quintile edges = research TRAIN <= 2018):
  signal at a 5m/15m/30m close -> entry at the next 5-minute open -> stop entry + 1 x ATR14(signal tf), target
  entry - k x ATR14 -> stop first if one 5m bar touches both -> otherwise exit at the session's last 5m close.
  First signal of the session only, per rule. Net R = gross R - round-trip cost (0.025 %).
Only sessions on or after the first run are recorded (no back-fill). A session with < 90 % of its 1-minute bars is skipped
and logged as such.  python -m alerts.v2idx_shadow [--dry] [--bars DIR]"""
import glob
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.getenv("V2IDX_STATE", str(ROOT / "state/v2idx/state.json")))
CFG = json.loads((Path(__file__).parent / "v2idx_rules.json").read_text())
VERSION = CFG["version"]
COST = CFG["cost"]
NAMES = ("NIFTY", "BANKNIFTY")
TF_MIN = {"5m": 5, "15m": 15, "30m": 30}
MIN_BARS = 0.9 * 375
WARMUP = 21                      # earlier sessions needed (20-day trend / volume, 14-day ranges, ATR)


# ── data ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def load_bars(d):
    fs = sorted(glob.glob(str(Path(d) / "**" / "ws_*.csv.gz"), recursive=True))
    x = pd.concat([pd.read_csv(f) for f in fs], ignore_index=True)
    x = x[x["name"].isin(NAMES) & x["symbol"].astype(str).str.endswith("FUT")].copy()
    x["time"] = pd.to_datetime(x["time"]); x["expiry"] = pd.to_datetime(x["expiry"])
    t = x.time.dt.strftime("%H:%M"); x = x[(t >= "09:15") & (t < "15:30")]
    return x.drop_duplicates(["symbol", "time"], keep="last")


def continuous(x, name):
    """front contract per session (nearest expiry >= session day), ratio back-adjusted at each roll."""
    s = x[x["name"] == name].copy(); s["day"] = s.time.dt.normalize()
    if s.empty:
        return None
    front = s[s.expiry >= s.day].groupby("day").expiry.min()
    s = s[s.expiry == s.day.map(front)].sort_values("time").reset_index(drop=True)
    days = list(front.index); adj = pd.Series(1.0, index=front.index)
    for a, b in zip(days[:-1], days[1:]):
        if front[b] != front[a]:                              # roll: old / new close on the last common minute before b
            o = x[(x.symbol.isin(s[s.day == a].symbol.unique())) & (x.time < b)].sort_values("time")
            n = x[(x.expiry == front[b]) & (x["name"] == name) & (x.time < b)].sort_values("time")
            m = o.merge(n, on="time", suffixes=("_o", "_n")).tail(1)
            r = float(m.close_n.iloc[0] / m.close_o.iloc[0]) if len(m) else 1.0
            adj[adj.index < b] *= r
    f = s.day.map(adj).to_numpy()
    for c in ("open", "high", "low", "close"):
        s[c] = s[c] * f
    return s


def bars5(s):
    k = s.time.dt.floor("5min")
    b = s.groupby(k).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                         volume=("volume", "sum"), day=("day", "first")).reset_index()
    return b[["time", "open", "high", "low", "close", "volume", "day"]]


# ── research code (research/v2/events.py, unchanged) ─────────────────────────────────────────────────────────────────
def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def to_tf(d5, tf):
    m = TF_MIN[tf]
    if m == 5:
        b = d5.copy(); b["last5"] = np.arange(len(d5)); return b
    start = d5.groupby("day").time.transform("min")
    k = start + ((d5.time - start) // pd.Timedelta(minutes=m)) * pd.Timedelta(minutes=m)
    g = d5.assign(k=k, i5=np.arange(len(d5))).groupby("k")
    return g.agg(time=("time", "first"), open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                 volume=("volume", "sum"), day=("day", "first"), last5=("i5", "max")).reset_index(drop=True)


def features(b, tf):
    o, h, l, c, v = (b[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    n = len(c); day = b.day.to_numpy()
    pc = np.r_[c[0], c[:-1]]
    atr = rma(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))), 14)
    first = np.r_[True, day[1:] != day[:-1]]
    sid = np.cumsum(first) - 1
    pos = np.arange(n) - np.flatnonzero(first)[sid]
    dd = b.groupby("day").agg(dh=("high", "max"), dl=("low", "min"), do=("open", "first"), dc=("close", "last"))
    dd["pdh"], dd["pdl"], dd["pdc"] = dd.dh.shift(1), dd.dl.shift(1), dd.dc.shift(1)
    dd["trend"] = (dd.dc > dd.dc.rolling(20).mean()).astype(float).shift(1)
    dd["pwh"] = dd.dh.rolling(5).max().shift(1); dd["pwl"] = dd.dl.rolling(5).min().shift(1)
    dd["datr"] = (dd.dh - dd.dl).rolling(14).mean().shift(1)
    m = dd.reindex(day)
    pdh, pdl, pdc, pwh, pwl, datr = (m[x].to_numpy() for x in ("pdh", "pdl", "pdc", "pwh", "pwl", "datr"))
    do = m["do"].to_numpy()
    s = pd.Series
    run_h = s(h).groupby(sid).cummax().to_numpy(); run_l = s(l).groupby(sid).cummin().to_numpy()
    tp = (h + l + c) / 3
    cv = s(v).groupby(sid).cumsum().to_numpy(); cpv = s(tp * v).groupby(sid).cumsum().to_numpy()
    vwap = np.where(cv > 0, cpv / np.where(cv > 0, cv, 1), np.nan)
    vw_lag = s(vwap).groupby(sid).shift(3).to_numpy()
    nor = max(1, 30 // TF_MIN[tf])
    orh = s(np.where(pos < nor, h, np.nan)).groupby(sid).transform("max").to_numpy()
    orl = s(np.where(pos < nor, l, np.nan)).groupby(sid).transform("min").to_numpy()
    ready = pos >= nor - 1
    orh = np.where(ready, orh, np.nan); orl = np.where(ready, orl, np.nan)
    slot = b.time.dt.strftime("%H:%M").to_numpy()
    sv = pd.DataFrame(dict(slot=slot, v=v)); avg = sv.groupby("slot").v.transform(lambda x: x.shift(1).rolling(20, min_periods=5).mean())
    with np.errstate(all="ignore"):
        rvol = v / avg.to_numpy()
        rng6 = s(h).rolling(6).max().to_numpy() - s(l).rolling(6).min().to_numpy()
        rg = h - l; nr7 = rg <= s(rg).rolling(7).min().to_numpy()
        sma20 = s(c).rolling(20).mean().to_numpy()
        rgn = np.where(rg > 0, rg, np.nan)
        F = dict(
            hour=(pos * TF_MIN[tf]) // 60, gap=(do - pdc) / datr,
            x_pdh=(c - pdh) / atr, x_pdl=(c - pdl) / atr, x_pwh=(c - pwh) / atr, x_pwl=(c - pwl) / atr,
            sweep_pdl=((run_l < pdl) & (c > pdl)).astype(float), sweep_pdh=((run_h > pdh) & (c < pdh)).astype(float),
            x_orh=(c - orh) / atr, x_orl=(c - orl) / atr, vwap_dev=(c - vwap) / atr, vwap_slope=(vwap - vw_lag) / atr,
            rvol=rvol, comp6=rng6 / atr, nr7=nr7.astype(float), mom3=(c - s(c).shift(3).to_numpy()) / atr, mom1=(c - pc) / atr,
            body=(c - o) / rgn, upw=(h - np.maximum(o, c)) / rgn, dnw=(np.minimum(o, c) - l) / rgn,
            dtrend=m["trend"].to_numpy(), x_sma20=(c - sma20) / atr,
            from_dh=(run_h - c) / atr, from_dl=(c - run_l) / atr, day_rng=(run_h - run_l) / datr)
    return F, atr


def rule_mask(F, conds):
    m = np.ones(len(F["x_pwl"]), bool)
    for c in conds:
        x = np.asarray(F[c["f"]], float)
        if "eq" in c:
            m &= x == c["eq"]
        else:
            ok = np.isfinite(x)
            if c.get("lo") is not None:
                ok &= x >= c["lo"]
            if c.get("hi") is not None:
                ok &= x < c["hi"]
            m &= ok
    return m


def trade(d5, i5_entry, R, side, k):
    """same-session simulation on 5m bars, stop (1R) first. -> dict or None if the session has no room."""
    day = d5.day.to_numpy(); e_i = i5_entry
    if e_i >= len(d5) or day[e_i] != day[e_i - 1]:
        return None
    z = np.flatnonzero(day == day[e_i]).max()
    if z - e_i < 2:
        return None
    o5, h5, l5, c5 = (d5[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    e = o5[e_i]
    for j in range(e_i, z + 1):
        fav = side * ((h5[j] if side > 0 else l5[j]) - e) / R
        adv = side * ((l5[j] if side > 0 else h5[j]) - e) / R
        if adv <= -1.0:
            return dict(entry=e, exit_i=j, outcome="STOP", gross=-1.0)
        if fav >= k:
            return dict(entry=e, exit_i=j, outcome="TARGET", gross=float(k))
    return dict(entry=e, exit_i=z, outcome="SESSION_CLOSE", gross=float(np.clip(side * (c5[z] - e) / R, -1, k)))


def session_trades(d5, day):
    """every rule's first signal on `day` (a complete session) -> list of trades."""
    out = []
    for tf in sorted({r["tf"] for r in CFG["rules"]}):
        b = to_tf(d5, tf); F, atr = features(b, tf)
        today = (b.day == day).to_numpy()
        for r in (x for x in CFG["rules"] if x["tf"] == tf):
            side = 1 if r["side"] == "BUY" else -1
            m = rule_mask(F, r["conds"]) & today & np.isfinite(atr) & (atr > 0)
            for i in np.flatnonzero(m):
                t = trade(d5, int(b["last5"].iloc[i]) + 1, float(atr[i]), side, r["k"])
                if t is None:
                    continue
                cost_r = COST * t["entry"] / float(atr[i])
                out.append(dict(rule=r["rid"], tf=tf, side=r["side"], k=r["k"], signal=str(b.time.iloc[i]),
                                entry_time=str(d5.time.iloc[int(b['last5'].iloc[i]) + 1]), entry=round(t["entry"], 2),
                                stop=round(t["entry"] - side * float(atr[i]), 2), target=round(t["entry"] + side * r["k"] * float(atr[i]), 2),
                                exit_time=str(d5.time.iloc[t["exit_i"]]), outcome=t["outcome"], r_gross=round(t["gross"], 3),
                                r_net=round(t["gross"] - cost_r, 3), atr=round(float(atr[i]), 2)))
                break                                          # first signal of the session only
    return out


# ── state + hash-chained log (same scheme as cashstock/qr9_shadow.py) ────────────────────────────────────────────────
def config_hash():
    return hashlib.sha256(json.dumps([VERSION, CFG["rules"], COST], sort_keys=True).encode()).hexdigest()[:16]


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def store(st):
    for k, v in (("since", None), ("trades", []), ("log", []), ("done", []), ("skipped", [])):
        st.setdefault(k, v)
    return st


def _log(st, now, ev, data):
    prev = st["log"][-1]["hash"] if st["log"] else "GENESIS"
    body = dict(t=str(now), ev=ev, version=VERSION, config=config_hash(), data=data, prev=prev)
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


def run(x, st, now, today):
    """process every complete session after the last processed one (from the first run onward). Never sends anything."""
    st = store(st)
    if st["since"] is None:
        st["since"] = str(pd.Timestamp(today).date())
    since = pd.Timestamp(st["since"])
    info = []
    for name in NAMES:
        s = continuous(x, name)
        if s is None:
            info.append(f"{name}: no bars"); continue
        d5 = bars5(s).reset_index(drop=True)
        n1 = s.groupby("day").size()
        for day in sorted(d5.day.unique()):
            day = pd.Timestamp(day); key = f"{name}|{day.date()}"
            if day < since or day > pd.Timestamp(today) or key in st["done"] or key in st["skipped"]:
                continue
            if (n1.index < day).sum() < WARMUP:
                info.append(f"{key}: warm-up ({int((n1.index < day).sum())} earlier sessions < {WARMUP}) – not recorded"); continue
            if n1.get(day, 0) < MIN_BARS:
                if day >= pd.Timestamp(today):               # today's bars may still be on their way – retry tomorrow
                    info.append(f"{key}: only {int(n1.get(day, 0))} one-minute bars so far – retried next run"); continue
                st["skipped"].append(key); _log(st, now, "skip_data", dict(key=key, bars_1m=int(n1.get(day, 0))))
                info.append(f"{key}: skipped ({int(n1.get(day, 0))} one-minute bars)"); continue
            tr = session_trades(d5, day)
            for t in tr:
                t.update(symbol=name, day=str(day.date()))
                st["trades"].append(t); _log(st, now, "trade", t)
                print(f"[v2idx-shadow] {name} {t['rule']} SELL {t['entry']} -> {t['outcome']} {t['r_net']:+.2f}R – paper only, never sent")
            st["done"].append(key); info.append(f"{key}: {len(tr)} paper trades")
    st["log_intact"] = verify_log(st)
    return info


def summary(st):
    st = store(st); T = pd.DataFrame(st["trades"])
    if T.empty:
        return dict(since=st["since"], trades=0, log_intact=verify_log(st))
    g = T.groupby("rule").agg(n=("r_net", "size"), hit=("outcome", lambda o: (o == "TARGET").mean()), exp=("r_net", "mean"))
    return dict(since=st["since"], trades=len(T), hit=float((T.outcome == "TARGET").mean()), exp=float(T.r_net.mean()),
                by_rule=g.reset_index().to_dict("records"), log_intact=verify_log(st))


def main(argv):
    bars = argv[argv.index("--bars") + 1] if "--bars" in argv else str(ROOT / "state/wsbars_all")
    x = load_bars(bars)
    now = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
    today = now.normalize() if now.strftime("%H:%M") >= "15:45" else now.normalize() - pd.Timedelta(days=1)
    st = store(load_state())
    for line in run(x, st, now, today):
        print("[v2idx-shadow]", line)
    s = summary(st); print("[v2idx-shadow] summary", json.dumps({k: v for k, v in s.items() if k != "by_rule"}, default=str))
    if "--dry" not in argv:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st, default=str))


if __name__ == "__main__":
    main(sys.argv[1:])
