"""Daily key-levels card for MCX commodity futures and NSE index futures (7-Dec-2026, owner: "daily and weekly important
levels for every commodity and index fut, for the day and the week, so we can plan trades").

Information only: no buy / sell call, no order. 7-Dec (owner): no remarks / disclaimer lines and no "pivot" wording in the
card; adds Golden Reversal (61.8-65 % of the 20-session range, both ways), Liquidity Sweep (untaken daily swing highs / lows,
last 60 sessions) and Trap levels (latest failed break of the prior 20-session high / low, not traded through since). Source = official exchange bhavcopies already saved every night
(MCX: research/data/mcx_bhav/days/*.csv, NSE: research/data/nse_bhav_raw/*.zip) - no Angel API calls.

Per instrument, on the contract with the most open interest on the last day (its own price history, so a roll to the
next month never mixes two contracts):
  Day   : classic floor pivot from the last session (P, R1, R2, S1, S2), PDH / PDL / close, CPR (BC-TC)
  Week  : pivot from the last COMPLETED week + its high / low; this week's high / low so far
  Month : pivot from the last COMPLETED month + its high / low
  Nearest resistance above / support below the last close, across all of these.
  python -m alerts.levels mcx|nse [--dry]
"""
import datetime as dt
import glob
import io
import os
import sys
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MCX_DIR = ROOT / "research" / "data" / "mcx_bhav" / "days"
NSE_DIR = ROOT / "research" / "data" / "nse_bhav_raw"
MCX_NAMES = os.getenv("LEVELS_MCX", "CRUDEOIL,NATURALGAS,GOLD,SILVER,COPPER,ZINC,ALUMINIUM").split(",")
NSE_NAMES = os.getenv("LEVELS_NSE", "NIFTY,BANKNIFTY,FINNIFTY,SENSEX").split(",")
SPOT_SYMS = {"SENSEX": "^BSESN"}   # 23-Dec-2026 (owner): Sensex added; no BSE bhavcopy here, so daily spot from Yahoo


# ───────────────────────── data ─────────────────────────
def load_mcx(d=MCX_DIR, names=None):
    fs = sorted(glob.glob(str(Path(d) / "*.csv")))[-80:]
    df = pd.concat((pd.read_csv(f) for f in fs), ignore_index=True)
    df = df[(df.instrument == "FUTCOM") & df.symbol.isin(names or MCX_NAMES)]
    df = df.assign(date=pd.to_datetime(df.date), expiry=pd.to_datetime(df.expiry, format="%d%b%Y", errors="coerce"), oi=df.oi_lots)
    return _clean(df)


def load_nse(d=NSE_DIR, names=None):
    rows = []
    for f in sorted(glob.glob(str(Path(d) / "*.zip")))[-80:]:
        z = zipfile.ZipFile(f)
        x = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        x.columns = [c.strip() for c in x.columns]
        x = x[(x.FinInstrmTp.str.strip() == "IDF") & x.TckrSymb.str.strip().isin(names or NSE_NAMES)]
        rows.append(pd.DataFrame({"date": pd.Timestamp(Path(f).stem), "symbol": x.TckrSymb.str.strip(), "expiry": pd.to_datetime(x.XpryDt),
                                  "open": x.OpnPric, "high": x.HghPric, "low": x.LwPric, "close": x.ClsPric, "oi": x.OpnIntrst}))
    df = _clean(pd.concat(rows, ignore_index=True))
    for sym in [n for n in (names or NSE_NAMES) if n in SPOT_SYMS]:
        try:
            sp = load_spot(sym, df.date.max())
            if len(sp):
                df = _clean(pd.concat([df, sp], ignore_index=True))
        except Exception as e:                                          # Sensex must never block the NSE cards
            print(f"::warning::{sym} spot not loaded: {e}")
    return df


def weekly_expiry(d, wd=3):
    """next weekly expiry weekday (Thu for Sensex) on or after date d."""
    return d + dt.timedelta(days=(wd - d.weekday()) % 7)


def load_spot(sym, upto, dl=None):
    """daily spot candles (Yahoo) up to the last NSE data day, shaped like the bhavcopy rows; one constant expiry."""
    if dl is None:
        import yfinance as yf
        dl = lambda t: yf.download(t, period="6mo", interval="1d", progress=False, auto_adjust=False)  # noqa: E731
    d = dl(SPOT_SYMS[sym])
    if d is None or d.empty:
        return pd.DataFrame()
    if isinstance(d.columns, pd.MultiIndex):
        d.columns = d.columns.get_level_values(0)
    d = d.reset_index().rename(columns=str.lower)
    d["date"] = pd.to_datetime(d["date"]).dt.tz_localize(None).dt.normalize()
    d = d[d.date <= upto]
    if d.empty:
        return pd.DataFrame()
    exp = pd.Timestamp(weekly_expiry(next_session(d.date.max().date())))
    return pd.DataFrame({"date": d.date, "symbol": sym, "expiry": exp, "open": d.open, "high": d.high, "low": d.low,
                         "close": d.close, "oi": 1})


def _clean(df):
    df = df[["date", "symbol", "expiry", "open", "high", "low", "close", "oi"]].drop_duplicates(["date", "symbol", "expiry"])
    return df[(df.high > 0) & (df.low > 0)].sort_values(["symbol", "expiry", "date"]).reset_index(drop=True)


# ───────────────────────── levels ─────────────────────────
def piv(h, l, c):
    p = (h + l + c) / 3; bc = (h + l) / 2; tc = 2 * p - bc
    return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + (h - l), "S2": p - (h - l), "BC": min(bc, tc), "TC": max(bc, tc),
            "H": h, "L": l, "C": c}


def next_session(d, seg="nse"):
    """next trading day after d – skips weekends AND exchange holidays (28-Dec-2026: after Christmas + the weekend the
    cards were skipped, because 25-Dec counted as the session after 24-Dec)."""
    from alerts import holidays as HOL
    closed = HOL.mcx_closed if seg == "mcx" else HOL.nse_closed
    d = d + dt.timedelta(days=1)
    while closed(d):
        d += dt.timedelta(days=1)
    return d


def levels(df, sym):
    """levels for one symbol from its max-OI contract on the last day; None if no data."""
    s = df[df.symbol == sym]
    if s.empty:
        return None
    last = s.date.max(); today = s[s.date == last]
    exp = today.sort_values("oi").expiry.iloc[-1]
    c = s[s.expiry == exp].set_index("date").sort_index()
    d = c.iloc[-1]; nxt = next_session(last.date())
    out = {"sym": sym, "expiry": exp, "asof": last.date(), "for": nxt, "close": float(d.close), "day": piv(d.high, d.low, d.close)}
    wk = c.index.to_period("W-SUN"); cur_w = pd.Period(nxt, "W-SUN")      # the week the next session belongs to
    done = c[wk < cur_w]; this = c[wk == cur_w]
    if len(done):
        lw = done[done.index.to_period("W-SUN") == done.index[-1].to_period("W-SUN")]
        out["week"] = piv(lw.high.max(), lw.low.min(), lw.close.iloc[-1]); out["week"]["n"] = len(lw)
    if len(this):
        out["wk_so_far"] = (float(this.high.max()), float(this.low.min()))
    mo = c.index.to_period("M"); cur_m = pd.Period(nxt, "M")
    done = c[mo < cur_m]
    if len(done):
        lm = done[done.index.to_period("M") == done.index[-1].to_period("M")]
        out["month"] = piv(lm.high.max(), lm.low.min(), lm.close.iloc[-1]); out["month"]["n"] = len(lm)
        out["month"]["full"] = lm.index[0].day <= 7                         # contract traded from the start of that month
    out.update(structure(c))
    pc = c.close.shift()
    tr = pd.concat([c.high - c.low, (c.high - pc).abs(), (c.low - pc).abs()], axis=1).max(axis=1)
    out["atr"] = float(tr.tail(14).mean())
    if len(c) >= 2:                                                    # last session vs the one before (inside / outside day)
        p2 = c.iloc[-2]
        out["yday"] = {"date": last.date(), "H": float(d.high), "L": float(d.low),
                       "kind": "inside" if d.high < p2.high and d.low > p2.low else "outside" if d.high > p2.high and d.low < p2.low else ""}
    rng = d.high - d.low                                               # day-bias key: trend | yesterday's close location | week colour
    clv = (d.close - d.low) / rng if rng > 0 else 0.5
    wk_open = c[c.index.to_period("W-SUN") == c.index[-1].to_period("W-SUN")].open.iloc[0]
    if len(c) >= 10:
        out["bias_key"] = "|".join(["up" if d.close > c.close.tail(20).mean() else "down",
                                    "strong" if clv >= 0.7 else "weak" if clv <= 0.3 else "mid",
                                    "green" if d.close >= wk_open else "red"])
    return out


def structure(c, swing_k=2, look=60, rng=20, trap_look=20):
    """golden reversal zones, liquidity (untaken swing highs / lows) and trap levels from daily bars of one contract."""
    h, l, cl = c.high.to_numpy(float), c.low.to_numpy(float), c.close.to_numpy(float); n = len(c); px = cl[-1]; out = {}
    if n >= 5:
        H, Lo = h[-rng:].max(), l[-rng:].min(); R = H - Lo
        if R > 0:                                                      # 61.8-65 % retracement of the 20-session range, both ways
            out["golden_up"] = (Lo + 0.618 * R, Lo + 0.65 * R)
            out["golden_dn"] = (H - 0.65 * R, H - 0.618 * R)
    hi, lo = [], []
    for j in range(max(swing_k, n - look), n - swing_k):              # confirmed swings, never traded through since
        if h[j] == h[j - swing_k:j + swing_k + 1].max() and h[j + 1:].max(initial=-1) < h[j] and h[j] > px:
            hi.append(h[j])
        if l[j] == l[j - swing_k:j + swing_k + 1].min() and l[j + 1:].min(initial=9e18) > l[j] and l[j] < px:
            lo.append(l[j])
    out["liq_up"] = sorted(hi)[:2]; out["liq_dn"] = sorted(lo, reverse=True)[:2]
    out["eq_up"] = any(abs(a / b - 1) < 0.0015 for i, a in enumerate(sorted(hi)) for b in sorted(hi)[i + 1:])
    out["eq_dn"] = any(abs(a / b - 1) < 0.0015 for i, a in enumerate(sorted(lo)) for b in sorted(lo)[i + 1:])
    for j in range(n - 1, max(rng, n - trap_look) - 1, -1):           # latest failed break of the prior 20-session high / low
        ph, pl = h[j - rng:j].max(), l[j - rng:j].min()
        if "trap_up" not in out and h[j] > ph and cl[j] < ph and h[j + 1:].max(initial=-1) < h[j]:
            out["trap_up"] = h[j]
        if "trap_dn" not in out and l[j] < pl and cl[j] > pl and l[j + 1:].min(initial=9e18) > l[j]:
            out["trap_dn"] = l[j]
    return out


def fmt(x, ref):
    return f"{x:,.0f}" if ref >= 1000 else f"{x:,.1f}" if ref >= 100 else f"{x:,.2f}"


ICON = {"CRUDEOIL": "🛢", "NATURALGAS": "🔥", "GOLD": "🥇", "SILVER": "🥈", "COPPER": "🟤", "ZINC": "⚙️", "ALUMINIUM": "⚙️",
        "LEAD": "⚙️", "NICKEL": "⚙️"}
# (label, weight): heavier = more widely watched level
NAMES = {"day": {"P": ("Day Mid", 1), "R1": ("Day R1", 1), "R2": ("Day R2", 1), "S1": ("Day S1", 1), "S2": ("Day S2", 1),
                 "H": ("Prev Day High", 2), "L": ("Prev Day Low", 2)},
         "week": {"P": ("Week Mid", 2), "R1": ("Week R1", 2), "S1": ("Week S1", 2), "H": ("Last Week High", 3), "L": ("Last Week Low", 3)},
         "month": {"P": ("Month Mid", 2), "H": ("Last Month High", 3), "L": ("Last Month Low", 3)}}
TAGS = ("Trap", "Liquidity", "Golden")                                  # tag shown on a level, in this priority


def points(L):
    lv = [(float(L[b][n]), lab, w) for b, m in NAMES.items() if b in L for n, (lab, w) in m.items()]
    lv += [(sum(L[k]) / 2, "Golden", 2) for k in ("golden_up", "golden_dn") if k in L]
    lv += [(v, "Liquidity", 3) for v in L.get("liq_up", []) + L.get("liq_dn", [])]
    lv += [(L[k], "Trap", 3) for k in ("trap_up", "trap_dn") if k in L]
    return sorted(lv)


def zones(L):
    """levels clustered into zones (gap < 0.15 ATR, width <= 0.3 ATR): dict(lo, hi, mid, score, labels, top)."""
    a = L.get("atr") or L["close"] * 0.01
    Z = []
    for v, lab, w in points(L):
        z = Z[-1] if Z else None
        if z and v - z["hi"] < 0.15 * a and v - z["lo"] <= 0.3 * a:
            z["hi"] = v; z["score"] += w; z["labels"].append(lab); z["sw"] += v * w; z["w"] += w
            if w > z["topw"]:
                z["top"], z["topw"], z["toplab"] = v, w, lab
        else:
            Z.append({"lo": v, "hi": v, "score": w, "labels": [lab], "sw": v * w, "w": w, "top": v, "topw": w, "toplab": lab})
    for z in Z:
        z["mid"] = z["sw"] / z["w"]
    return Z


def pick(L, k=3):
    """k resistances / k supports: the nearest zone + the strongest within 3 ATR, ordered outwards from the close."""
    px = L["close"]; a = L.get("atr") or px * 0.01; Z = zones(L); res = []
    for c in ([z for z in Z if z["lo"] > px], [z for z in Z if z["hi"] < px]):
        c = sorted(c, key=lambda z: abs(z["mid"] - px))
        if not c:
            res.append([]); continue
        rest = [z for z in c[1:] if abs(z["mid"] - px) <= 3 * a] or c[1:]
        res.append(sorted([c[0]] + sorted(rest, key=lambda z: -z["score"])[:k - 1], key=lambda z: abs(z["mid"] - px)))
    return res[0], res[1]


def nearest(L, k=2):
    up, dn = pick(L, k)
    return [(z["mid"], "+".join(z["labels"])) for z in up], [(z["mid"], "+".join(z["labels"])) for z in dn]


_PROF = None


def profile(sym):
    """day-behaviour statistics per instrument (alerts/levels_profile.json, built from 2023-26 5m / daily history):
    chance that the day's high / low reaches k x ATR from the previous close, usual move, and the time window in which the
    day's high / low formed."""
    global _PROF
    if _PROF is None:
        import json
        try:
            _PROF = json.loads((Path(__file__).with_name("levels_profile.json")).read_text())
        except Exception:
            _PROF = {}
    return _PROF.get(sym)


def touch(P, L, v):
    """historical chance (%) that the day reaches level v (measured from the last close in ATR units)."""
    a = L.get("atr")
    if not a:
        return None
    d = (v - L["close"]) / a; curve = P["touch_up"] if d > 0 else P["touch_dn"]
    i = min(int(round(abs(d) / P["grid_step"])), len(curve) - 1)
    return round(100 * curve[i])


KEYTXT = {"strong": "closed near its high", "weak": "closed near its low", "mid": "closed mid-range",
          "up": "Uptrend", "down": "Downtrend", "green": "week green so far", "red": "week red so far"}
FOMC = {"2026-12-09"}                                    # US Fed decision days (statement 14:00 New York); add new dates here


def _ist(d, hh, mm):
    """New-York clock time on date d -> IST 'HH:MM' (handles US daylight saving)."""
    from zoneinfo import ZoneInfo
    t = dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=ZoneInfo("America/New_York")).astimezone(ZoneInfo("Asia/Kolkata"))
    return t, f"{t:%H:%M}"


def events(L):
    """scheduled events for the session the card is for (recurring US data + expiry + Fed days)."""
    d = L["for"]; sym = L["sym"]; ev = []
    if sym in ("CRUDEOIL",) and d.weekday() == 2:
        ev.append(f"US crude stock data {_ist(d, 10, 30)[1]} IST – sharp spike likely")
    if sym == "NATURALGAS" and d.weekday() == 3:
        ev.append(f"US gas storage data {_ist(d, 10, 30)[1]} IST – sharp spike likely")
    if d.weekday() == 4 and d.day <= 7 and sym not in IDX_SYMS:
        ev.append(f"US jobs data (NFP) at {_ist(d, 8, 30)[1]} IST – big move likely")
    if str(d) in FOMC:
        t, s = _ist(d, 14, 0)
        ev.append(f"Fed decision tonight {s} IST" + (" – cautious trade" if sym in IDX_SYMS else ""))
    prev = d - dt.timedelta(days=1)
    if str(prev) in FOMC or str(d - dt.timedelta(days=2)) in FOMC and d.weekday() == 0:
        ev.append("Reacting to last night's US Fed decision – volatile open")
    if L["expiry"].date() == d:
        ev.append("Contract expiry today – volatile")
    return ev


IDX_SYMS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"}
PLAN = {"NSE": ["09:15–10:15  sets the day's high or low most days – trade the break",
                "10:15–14:00  usually slow / sideways",
                "14:00–15:30  second move, often trends into the close"],
        "MCX": ["09:00–17:00  slow, usually inside the range",
                "17:00–20:00  Europe / US open – first real move",
                "20:00–23:30  biggest moves of the day"]}


def outlook(L):
    """today's view in plain words (no percentages). Bias from similar past days (trend | yesterday's close location | week
    colour, 2012-26 daily, pooled per segment: side of yesterday's range that gets tested, 83-85 % right out of sample)."""
    P = profile(L["sym"]) or {}; seg = P.get("seg") or ("NSE" if L["sym"] in IDX_SYMS else "MCX")
    B = (profile("_bias") or {}).get(seg, {})
    r = L["close"]; f = lambda x: fmt(x, r)  # noqa: E731
    D = L["day"]; up, dn = pick(L); a = L.get("atr")
    k = L.get("bias_key"); out = ["", "🔮 Today's view"]
    if k:
        t, cl, wk = k.split("|")
        head = f"{KEYTXT[t]}, {KEYTXT[wk]}. Yesterday {KEYTXT[cl]}"
        hi, lo = (B.get(k) or [0, 0.5, 0.5, 0.5])[2:4]
        if hi - lo >= 0.3:
            out.append(f"{head} – expect a move above {f(D['H'])} (yesterday's high) early;" + (f" dips toward {f(dn[0]['top'])} likely bought." if dn else ""))
        elif lo - hi >= 0.3:
            out.append(f"{head} – expect a move below {f(D['L'])} (yesterday's low) early;" + (f" rises toward {f(up[0]['top'])} likely sold." if up else ""))
        else:
            out.append(f"{head} – no clear side at the open, range start likely.")
    out += ["", f"🎯 Deciding level {f(D['P'])}", f"Above → buyers in charge · Below → sellers in charge"]
    tag = lambda z: next((f" ({t})" for t in TAGS if t in z["labels"]), "")  # noqa: E731
    lo_, hi_ = (r - P["dn_q"][0] * a, r + P["up_q"][0] * a) if P and a else (None, None)

    def nxt(zs, edge, word):
        """next level after the first; if it is beyond a normal day's reach, show the normal-day edge first."""
        if len(zs) < 2:
            return f", next {f(edge)} ({word})" if edge else ""
        v = zs[1]["top"]
        if edge and (v - edge) * (1 if word.endswith("high") else -1) > 0:
            return f", next {f(edge)} ({word}), then {f(v)}{tag(zs[1])}"
        return f", next {f(v)}{tag(zs[1])}"
    if up and dn:
        out += ["", "📍 Open",
                f"Above {f(up[0]['top'])} → strength" + nxt(up, hi_, "normal day high"),
                f"Below {f(dn[0]['top'])} → weakness" + nxt(dn, lo_, "normal day low"),
                f"In between → range {f(dn[0]['top'])} – {f(up[0]['top'])}"]
    out += ["", "⏰ Day plan"] + PLAN[seg]
    ev = events(L)
    if ev:
        out += [""] + [f"📰 {e}" for e in ev]
    if lo_ is not None:
        out += ["", f"📏 Normal day ≈ {f(hi_ - lo_)} points ({f(lo_)} – {f(hi_)})"]
    return out


def day_levels(L, k=2):
    """only the levels that matter today: zones inside ~1.3x a normal day's move; per side the nearest + the strongest."""
    P = profile(L["sym"]) or {}; a = L.get("atr") or L["close"] * 0.01; r = L["close"]
    reach_up = 1.3 * (P.get("up_q") or [0.6])[0] * a + 0.15 * a; reach_dn = 1.3 * (P.get("dn_q") or [0.6])[0] * a + 0.15 * a
    Z = zones(L); res = []
    for side, reach in ((1, reach_up), (-1, reach_dn)):
        c = sorted([z for z in Z if (z["top"] - r) * side > 0.15 * a], key=lambda z: abs(z["top"] - r))   # skip levels at the close
        inr = [z for z in c if abs(z["top"] - r) <= reach]               # only levels a normal day can reach
        if len(inr) < k:
            inr += [z for z in c if reach < abs(z["top"] - r) <= 1.3 * reach][:k - len(inr)]
        if not inr:                                                       # nothing near (e.g. after a gap): normal-day edge
            q = (P.get("up_q") if side > 0 else P.get("dn_q")) or [0.6]
            inr = [{"top": r + side * q[0] * a, "labels": [], "score": 0}]
        pick_ = inr[:1]
        for z in sorted(inr[1:], key=lambda z: -z["score"]):
            if len(pick_) < k and all(abs(z["top"] - y["top"]) >= 0.25 * a for y in pick_):
                pick_.append(z)
        res.append(sorted(pick_, key=lambda z: abs(z["top"] - r)))
    return res


def _name(z, L):
    lb = z["labels"]; top = z.get("toplab"); mon = (L["for"].replace(day=1) - dt.timedelta(days=1)).strftime("%B")
    above = z["top"] > L["close"]
    if "Trap" in lb:
        yd = "Prev Day High" in lb if above else "Prev Day Low" in lb
        what = "failed breakout" if above else "failed breakdown"
        return f"Trap (yesterday's {'high' if above else 'low'}, {what})" if yd else f"Trap ({what})"
    if "Liquidity" in lb:
        return "Liquidity (old swing level)"
    if "Golden" in lb:
        return "Golden"
    txt = {"Prev Day High": "Yesterday's high", "Prev Day Low": "Yesterday's low", "Last Week High": "Last week high",
           "Last Week Low": "Last week low", "Last Month High": f"{mon} high", "Last Month Low": f"{mon} low"}
    if top in txt:
        return txt[top]
    for lab in txt:
        if lab in lb:
            return txt[lab]
    return "Strong" if z["score"] >= 5 else ""


def _role(z, L):
    major = any(t in z["labels"] for t in TAGS) or z["score"] >= 5
    return ("Major " if major else "") + ("resistance" if z["top"] > L["close"] else "support")


def card(L):
    c0 = L["close"]; r = L.get("adj") or c0; f = lambda x: fmt(x, c0)  # noqa: E731
    L = {**L, "close": r}                       # 8 am view: pick levels around the expected open, not yesterday's close
    up, dn = day_levels(L); D = L["day"]; P = profile(L["sym"]) or {}; a = L.get("atr") or r * 0.01
    lo_, hi_ = (r - P["dn_q"][0] * a, r + P["up_q"][0] * a) if P else (None, None)
    cap = lambda s_: s_[0].upper() + s_[1:]  # noqa: E731
    out = [f"{ICON.get(L['sym'], '📈')} {L['sym']} {'Spot' if L['sym'] in SPOT_SYMS else 'Fut'} · {L['for']:%a %d-%b}"]
    if L.get("adj"):                                                      # owner 17-Dec: one plain line, no "spot", no yday H/L
        out.append(f"Close {f(c0)} → Expected open ~{f(r)} ({L['adj_note']})")
    elif L.get("adj_note"):
        out.append(f"Close {f(c0)} ({L['adj_note']})")
    else:
        out.append(f"Close {f(c0)}")
    y = L.get("yday")
    out.append("")
    out += [f"🔴 {f(z['top'])}  {cap(_role(z, L))}" for z in up[::-1]] or ["🔴 –"]
    out += [f"━━ {'~open ' if L.get('adj') else ''}{f(r)} ━━"]
    out += [f"🟢 {f(z['top'])}  {cap(_role(z, L))}" for z in dn] or ["🟢 –"]
    k = L.get("bias_key"); B = (profile("_bias") or {}).get("NSE" if L["sym"] in IDX_SYMS else "MCX", {})
    hi, lo = (B.get(k) or [0, 0.5, 0.5, 0.5])[2:4] if k else (0.5, 0.5)
    u0, d0 = (up[0]["top"] if up else None), (dn[0]["top"] if dn else None)
    late = "" if L["sym"] in IDX_SYMS else ", big move after 17:00"
    out.append("")
    if L.get("adj") and y and r > y["H"]:
        out.append(f"📍 Opening above yesterday's high {f(y['H'])} – staying above it = strength" + late)
    elif L.get("adj") and y and r < y["L"]:
        out.append(f"📍 Opening below yesterday's low {f(y['L'])} – staying below it = weakness" + late)
    elif hi - lo >= 0.3:
        out.append(f"📍 Upside day likely" + (f" – dips to {f(d0)} can be bought" if d0 else "") + late)
    elif lo - hi >= 0.3:
        out.append(f"📍 Downside day likely" + (f" – rises to {f(u0)} can be sold" if u0 else "") + late)
    elif u0 and d0:
        out.append(f"📍 Sideways day likely: {f(d0)} – {f(u0)}{late}")
    out.append(f"🎯 Trend changer {f(D['P'])} – above bullish, below bearish")

    def path(z0, zs, edge, side):
        steps = []
        if edge is not None and (edge - z0) * side > 0.1 * a:
            steps.append(edge)
        if len(zs) > 1 and (not steps or (zs[1]["top"] - steps[-1]) * side > 0.1 * a):
            steps.append(zs[1]["top"])
        steps = sorted(steps, key=lambda v: v * side)[:2]
        return " → " + ", then ".join(f(v) for v in steps) if steps else ""
    if u0:
        out.append(f"⬆️ Breaks {f(u0)}" + path(u0, up, hi_, 1))
    if d0:
        out.append(f"⬇️ Breaks {f(d0)}" + path(d0, dn, lo_, -1))
    out += [f"📰 {e}" for e in events(L)]
    return "\n".join(out)


def _short(z):
    t = next((t for t in TAGS if t in z["labels"]), None)
    return f" ({t})" if t else ""


def premarket(Ls, seg):
    """add the 8 am expected open (GIFT Nifty / $ prices) to each instrument; failures leave the card on the last close."""
    from alerts import premarket as pm
    if seg == "mcx":
        mv = pm.mcx_moves([L["sym"] for L in Ls], Ls[0]["asof"])
    else:
        nf = next((L["close"] for L in Ls if L["sym"] == "NIFTY"), None)
        mv = pm.index_moves([L["sym"] for L in Ls], nf)
    for L in Ls:
        m, txt = mv.get(L["sym"], (None, None))
        L["adj_note"] = txt
        if m is not None:
            L["adj"] = L["close"] * (1 + m)
    return Ls


def messages(df, names, seg=None):
    """one message per instrument."""
    Ls = [L for L in (levels(df, n) for n in names) if L]
    if Ls and seg and os.getenv("LEVELS_PREMARKET") == "1":
        Ls = premarket(Ls, seg)
    return [card(L) for L in Ls]


def main(seg, dry=False):
    d = os.getenv("LEVELS_DIR")
    df = (load_mcx(d) if d else load_mcx()) if seg == "mcx" else (load_nse(d) if d else load_nse())
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()
    last = df.date.max().date(); nxt = next_session(last, seg)
    # never post stale levels: evening NSE card needs today's file (none on a holiday); morning MCX card needs the last session
    # to be the one right before today. Late manual runs (after midnight) use the next-session rule.
    morning = os.getenv("LEVELS_PREMARKET") == "1"                     # 8 am run: last data = the previous session
    ok = (last == today) if (seg == "nse" and not morning and os.getenv("LEVELS_STRICT", "1") == "1") else (nxt >= today)
    if not ok:
        print(f"::warning::levels skipped: last data {last} is not current for {today}"); return []
    sent = os.getenv("LEVELS_SENT_DIR")                                  # one card set per segment per data day (retry crons)
    # 28-Dec-2026: the morning marker is keyed by the session the card is FOR (nxt), not the data day – on 25-Dec a late
    # holiday run marked "24-Dec" and blocked 28-Dec's cards (same data day after the long weekend)
    mark = Path(sent) / (f"{seg}_{nxt}_am" if morning else f"{seg}_{last}") if sent else None
    if mark and mark.exists():
        print(f"levels for {seg} {last} already sent"); return []
    names = MCX_NAMES if seg == "mcx" else NSE_NAMES
    from alerts import holidays as HOL                                  # 25-Dec-2026: no cards on holidays
    if (seg == "mcx" and HOL.mcx_closed()) or (seg != "mcx" and HOL.nse_closed()):
        print(f"{seg}: exchange holiday – no levels card"); return 0
    from alerts.sensex_watch import only_today                          # 23-Dec-2026 (owner): one day SENSEX only
    if only_today():
        names = [] if seg == "mcx" else ["SENSEX"]
        print("SENSEX-only day: levels for SENSEX only")
    msgs = messages(df, names, seg) if names else []
    for m in msgs:
        print(m, "\n")
        if not dry and os.getenv("LEVELS_TELEGRAM") == "1":
            from crude.run import telegram
            print("telegram:", telegram(m))
    if mark and msgs and not dry and os.getenv("LEVELS_TELEGRAM") == "1":
        mark.parent.mkdir(parents=True, exist_ok=True); mark.write_text(str(today))
    return msgs


if __name__ == "__main__":
    main(sys.argv[1], dry="--dry" in sys.argv)
