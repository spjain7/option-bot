"""Daily key-levels card for MCX commodity futures and NSE index futures (7-Dec-2026, owner: "daily and weekly important
levels for every commodity and index fut, for the day and the week, so we can plan trades").

Information only: no buy / sell call, no order. Source = official exchange bhavcopies already saved every night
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
MCX_NAMES = os.getenv("LEVELS_MCX", "CRUDEOIL,NATURALGAS,GOLD,SILVER,COPPER,ZINC,ALUMINIUM,LEAD,NICKEL").split(",")
NSE_NAMES = os.getenv("LEVELS_NSE", "NIFTY,BANKNIFTY,FINNIFTY,MIDCPNIFTY").split(",")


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
    return _clean(pd.concat(rows, ignore_index=True))


def _clean(df):
    df = df[["date", "symbol", "expiry", "open", "high", "low", "close", "oi"]].drop_duplicates(["date", "symbol", "expiry"])
    return df[(df.high > 0) & (df.low > 0)].sort_values(["symbol", "expiry", "date"]).reset_index(drop=True)


# ───────────────────────── levels ─────────────────────────
def piv(h, l, c):
    p = (h + l + c) / 3; bc = (h + l) / 2; tc = 2 * p - bc
    return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + (h - l), "S2": p - (h - l), "BC": min(bc, tc), "TC": max(bc, tc),
            "H": h, "L": l, "C": c}


def next_session(d):
    d = d + dt.timedelta(days=1)
    while d.weekday() >= 5:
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
    return out


def nearest(L, k=2):
    px = L["close"]; cand = []
    for blk, names in (("day", ("P", "R1", "R2", "S1", "S2", "H", "L")), ("week", ("P", "R1", "S1", "H", "L")), ("month", ("P", "H", "L"))):
        if blk in L:
            tag = {"day": "", "week": "W", "month": "M"}[blk]
            for n in names:
                lab = {"H": "PDH", "L": "PDL"}.get(n, n) if blk == "day" else f"{tag}{n}" if n not in "HL" else f"P{tag}{n}"
                cand.append((float(L[blk][n]), lab))
    up = sorted({v: n for v, n in cand if v > px}.items())[:k]
    dn = sorted({v: n for v, n in cand if v < px}.items(), reverse=True)[:k]
    return up, dn


def fmt(x, ref):
    return f"{x:,.0f}" if ref >= 1000 else f"{x:,.1f}" if ref >= 100 else f"{x:,.2f}"


ICON = {"CRUDEOIL": "🛢", "NATURALGAS": "🔥", "GOLD": "🥇", "SILVER": "🥈", "COPPER": "🟤", "ZINC": "⚙️", "ALUMINIUM": "⚙️",
        "LEAD": "⚙️", "NICKEL": "⚙️"}
NAMES = {"day": {"P": "Day Pivot", "R1": "Day R1", "R2": "Day R2", "S1": "Day S1", "S2": "Day S2", "H": "Prev Day High", "L": "Prev Day Low"},
         "week": {"P": "Week Pivot", "R1": "Week R1", "S1": "Week S1", "H": "Last Week High", "L": "Last Week Low"},
         "month": {"P": "Month Pivot", "H": "Last Month High", "L": "Last Month Low"}}
MERGE = 0.0006                                                         # levels within 0.06 % are one zone (shown with ⭐)


def ladder(L, k=5):
    """all levels sorted; near-equal ones merged into one zone. Returns (above, below), nearest first, k each."""
    px = L["close"]; lv = sorted((float(L[b][n]), lab) for b, m in NAMES.items() if b in L for n, lab in m.items())
    zones = []
    for v, lab in lv:
        if zones and abs(v / zones[-1][0] - 1) < MERGE:
            zones[-1][1].append(lab)
        else:
            zones.append([v, [lab]])
    up = [z for z in zones if z[0] > px][:k]
    dn = [z for z in zones if z[0] < px][::-1][:k]
    return up, dn


def nearest(L, k=2):
    up, dn = ladder(L, k)
    return [(v, " + ".join(n)) for v, n in up], [(v, " + ".join(n)) for v, n in dn]


def card(L):
    r = L["close"]; f = lambda x: fmt(x, r)  # noqa: E731
    D = L["day"]; cw = (D["TC"] - D["BC"]) / r * 100
    icon = ICON.get(L["sym"], "📈")
    up, dn = ladder(L)
    row = lambda z: f"{'⭐ ' if len(z[1]) > 1 else '• '}{f(z[0])}  {' + '.join(z[1])}"  # noqa: E731
    out = [f"{icon} {L['sym']} · {L['expiry']:%b} Fut",
           f"Levels for {L['for']:%a %d-%b} · last close {f(r)}",
           "",
           "🔴 RESISTANCE (above)"] + ([row(z) for z in up[::-1]] or ["• none nearby"]) + [
           f"━━━━  {f(r)}  last close  ━━━━", "🟢 SUPPORT (below)"] + ([row(z) for z in dn] or ["• none nearby"]) + [
           "",
           f"📊 CPR {f(D['BC'])} – {f(D['TC'])} ({'narrow' if cw < 0.2 else 'wide' if cw > 0.6 else 'normal'})"]
    if "week" in L:
        out.append(f"📆 Last week  H {f(L['week']['H'])} · L {f(L['week']['L'])}")
    if "wk_so_far" in L:
        out.append(f"📆 This week  H {f(L['wk_so_far'][0])} · L {f(L['wk_so_far'][1])}")
    if "month" in L:
        out.append(f"🗓 Last month H {f(L['month']['H'])} · L {f(L['month']['L'])}" + ("" if L["month"]["full"] else " (contract part-month)"))
    out += ["", "⭐ = two or more levels together (stronger zone)", "ℹ️ Levels only – not a buy/sell call."]
    return "\n".join(out)


def messages(df, names, seg=None):
    """one message per instrument."""
    return [card(L) for L in (levels(df, n) for n in names) if L]


def main(seg, dry=False):
    d = os.getenv("LEVELS_DIR")
    df = (load_mcx(d) if d else load_mcx()) if seg == "mcx" else (load_nse(d) if d else load_nse())
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()
    nxt = next_session(df.date.max().date())
    if nxt < today:                                                    # the new day's file did not arrive: never post stale levels
        print(f"::warning::levels skipped: last data {df.date.max().date()} is stale"); return []
    msgs = messages(df, MCX_NAMES if seg == "mcx" else NSE_NAMES)
    for m in msgs:
        print(m, "\n")
        if not dry and os.getenv("LEVELS_TELEGRAM") == "1":
            from crude.run import telegram
            print("telegram:", telegram(m))
    return msgs


if __name__ == "__main__":
    main(sys.argv[1], dry="--dry" in sys.argv)
