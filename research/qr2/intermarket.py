"""QR-002 Phase 4 — intermarket data (Yahoo Finance chart API, timestamped) and lead-lag / parity tests vs MCX.
Data limits (stated in the report): Yahoo 60-minute history reaches back ~730 days (from ~Dec-2024), so intermarket tests use
2025 (VAL) for any choice and 2026 (TEST) + forward for checking. No LME zinc / LME copper series is available (COMEX copper
HG=F is used for copper; zinc has no international series). Continuous Yahoo futures (=F) roll without adjustment: returns
across a roll hour are dropped.
Rule against look-ahead: an international bar is used for an MCX bar only if it ENDED at or before the MCX bar's end.
python -m research.qr2.intermarket fetch | analyse"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from research.qr import data as D, exits as X, signals as SG, screen as SC

DIR = Path("/home/claude/rd/im"); DIR.mkdir(parents=True, exist_ok=True)
OUT = Path(__file__).parent / "results"
TICKERS = {"COMEX_GOLD": "GC=F", "COMEX_SILVER": "SI=F", "WTI": "CL=F", "BRENT": "BZ=F", "COMEX_COPPER": "HG=F",
           "DXY": "DX-Y.NYB", "US10Y": "^TNX", "USDINR": "INR=X"}
PAIR = {"GOLD": "COMEX_GOLD", "SILVER": "COMEX_SILVER", "CRUDEOIL": "WTI", "COPPER": "COMEX_COPPER"}


def _chart(tk, interval, rng):
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{tk}"
    for k in range(5):
        r = requests.get(url, params=dict(interval=interval, range=rng, includePrePost="false"), headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        if r.status_code == 200:
            j = r.json()["chart"]["result"][0]
            q = j["indicators"]["quote"][0]
            d = pd.DataFrame(dict(time=pd.to_datetime(j["timestamp"], unit="s", utc=True), open=q["open"], high=q["high"], low=q["low"],
                                  close=q["close"], volume=q.get("volume")))
            return d.dropna(subset=["close"])
        time.sleep(3 + 3 * k)
    raise RuntimeError(f"{tk} {interval}: HTTP {r.status_code}")


def fetch():
    meta = {}
    for nm, tk in TICKERS.items():
        for interval, rng in (("60m", "730d"), ("1d", "5y")):
            d = _chart(tk, interval, rng)
            d.to_parquet(DIR / f"{nm}_{interval}.parquet")
            meta[f"{nm}_{interval}"] = dict(ticker=tk, rows=len(d), first=str(d.time.min()), last=str(d.time.max()))
            time.sleep(1)
    (OUT / "intermarket_data.json").write_text(json.dumps(meta, indent=1))
    print(pd.DataFrame(meta).T.to_string())


def intl_hourly(nm):
    d = pd.read_parquet(DIR / f"{nm}_60m.parquet")
    d["end_ist"] = (d.time + pd.Timedelta(hours=1)).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    d["r"] = np.log(d.close / d.close.shift())
    gap = (d.time - d.time.shift()) > pd.Timedelta(hours=4)              # session breaks / weekends: no return across them
    big = d.r.abs() > 6 * d.r.abs().rolling(200, min_periods=50).median()  # unadjusted roll jumps
    d.loc[gap | big, "r"] = np.nan
    return d[["end_ist", "close", "r"]]


def mcx_hourly(sym):
    h = D.series(sym, "1h").copy()
    h = h[~h.time.duplicated() & (h.time.dt.hour >= 9)]
    h["end"] = h.time + pd.Timedelta(hours=1)
    h["r"] = np.log(h.close / h.close.shift())
    h.loc[h.brk | (h.day != h.day.shift()), "r"] = np.nan             # overnight gaps and rolls handled separately
    h["r_next"] = h.r.shift(-1)
    return h


def _asof(h, x, col, name):
    x = x.rename(columns={col: name}).sort_values("end_ist")
    return pd.merge_asof(h.sort_values("end"), x[["end_ist", name]], left_on="end", right_on="end_ist", direction="backward",
                         tolerance=pd.Timedelta(minutes=59)).drop(columns="end_ist")


def analyse():
    rows = []
    usd = intl_hourly("USDINR")
    for sym, nm in PAIR.items():
        h = mcx_hourly(sym)
        x = intl_hourly(nm)
        h = _asof(h, x, "r", "ir")                        # international return over the hour that ended by the MCX bar end
        h = _asof(h, x.assign(c=x.close), "c", "ic")
        h = _asof(h, usd.assign(c=usd.close), "c", "usdinr")
        # 'lagged' info: intl hour that ended up to 30 min before the MCX bar end (MCX bars end at :00 IST, Globex at :30 IST)
        h["ir_lag"] = h.ir
        for sp in ("VAL", "TEST", "FWD"):
            g = h[(h.split == sp)].dropna(subset=["r", "ir", "r_next"])
            if len(g) < 50:
                continue
            rows.append(dict(sym=sym, intl=nm, split=sp, n=len(g), corr_same_hour=g.r.corr(g.ir), corr_intl_to_next_mcx=g.ir.corr(g.r_next),
                             corr_mcx_to_next_mcx=g.r.corr(g.r_next),
                             corr_resid_to_next=(g.ir - g.r).corr(g.r_next)))   # MCX lagging the international move?
        h.to_parquet(DIR / f"merged_{sym}.parquet")
    L = pd.DataFrame(rows)
    L.to_csv(OUT / "intermarket_leadlag.csv", index=False)
    print(L.round(4).to_string())
    return L


def parity_signal():
    """Tradeable test of the only mechanism the lead-lag can support: MCX lagging the international move in the last hour.
    BUY when (intl return - MCX return) over the hour that just ended >= k x its 2025 st.dev, SELL mirror. Exit schemes from the
    QR-001 engine (ATR1 stop, 1R / TIME). k and the scheme are chosen on VAL (2025) only; TEST 2026 + FWD reported."""
    out = []
    for sym in PAIR:
        m = pd.read_parquet(DIR / f"merged_{sym}.parquet")
        f = SG.context(sym, "1h")
        f = f.merge(m[["time", "ir", "r"]].drop_duplicates("time"), on="time", how="left")
        res = (f.ir - f.r).to_numpy()
        sd = np.nanstd(res[(f.split == "VAL").to_numpy()])
        oc = X.outcomes(f, sym, True, 0)
        for k in (1.0, 1.5, 2.0, 2.5):
            for side in (1, -1):
                mask = np.nan_to_num(side * res >= k * sd).astype(bool)
                R, Xx = oc[side]
                for sch in ("ATR1|1R", "ATR1|1.5R", "ATR1|TIME", "ATR1.5|1R"):
                    s = SC.SCH.index(sch)
                    idx, rr = X.trades(mask, R[s], Xx[s])
                    sp = f.split.to_numpy()[idx] if len(idx) else np.array([])
                    r = dict(sym=sym, k=k, side="BUY" if side > 0 else "SELL", scheme=sch)
                    for spn in ("VAL", "TEST", "FWD"):
                        z = rr[sp == spn] if len(idx) else np.array([])
                        r[f"{spn}_n"] = len(z); r[f"{spn}_win"] = (z > 0).mean() if len(z) else np.nan; r[f"{spn}_mean"] = z.mean() if len(z) else np.nan
                    out.append(r)
    P = pd.DataFrame(out)
    best = P[P.VAL_n >= 30].sort_values("VAL_mean", ascending=False).groupby(["sym", "side"]).head(1)
    P.to_csv(OUT / "intermarket_lag_signal_all.csv", index=False)
    best.to_csv(OUT / "intermarket_lag_signal_chosen_on_val.csv", index=False)
    print(best.round(3).to_string())
    return best


def daily_context():
    """Daily intermarket regimes as conditions on the shadow strategies' trades (gold/silver ratio, DXY trend, US10Y trend)."""
    def dly(nm):
        d = pd.read_parquet(DIR / f"{nm}_1d.parquet"); d["day"] = d.time.dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()
        return d.set_index("day").close
    gs = dly("COMEX_GOLD") / dly("COMEX_SILVER")
    ctx = pd.DataFrame({"gsr_up": gs > gs.rolling(50).mean(), "dxy_up": dly("DXY") > dly("DXY").rolling(50).mean(),
                        "y10_up": dly("US10Y") > dly("US10Y").rolling(50).mean()}).shift(1)   # previous US session only
    tr = pd.read_parquet("/home/claude/rd/qr/audit_trades_fixed.parquet")
    keep = [38, 43, 47, 69]
    tr = tr[tr.id.isin(keep)].copy()
    tr["day"] = pd.to_datetime(tr.time).dt.normalize()
    tr = tr.merge(ctx, left_on="day", right_index=True, how="left")
    rows = []
    for c in ("gsr_up", "dxy_up", "y10_up"):
        for (i, v), g in tr.dropna(subset=[c]).groupby(["id", c]):
            rows.append(dict(id=i, cond=c, value=bool(v), n=len(g), mean=g.R.mean(), win=(g.R > 0).mean()))
    T = pd.DataFrame(rows)
    T.to_csv(OUT / "intermarket_daily_conditions.csv", index=False)
    print(T.round(3).to_string())
    return T


if __name__ == "__main__":
    for p in sys.argv[1:] or ["fetch", "analyse", "parity_signal", "daily_context"]:
        globals()[p]()
