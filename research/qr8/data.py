"""QR-008 data: every instrument the bot supports, daily + intraday (5m), one schema:
time, open, high, low, close, volume  (+ 'day').  Back-adjusted across contract rolls (ratio).  Cached in /home/claude/rd/qr8.
MCX  : GOLD SILVER CRUDEOIL COPPER ZINC (20y daily, 5m 2023-26) · ALUMINIUM (20y daily, 5m 2022-26) · NATURALGAS (daily 2016-26, 5m 2023-26)
       · LEAD (daily 2022-26, bhav)
NSE  : NIFTY BANKNIFTY FINNIFTY MIDCPNIFTY daily (near-month futures, NSE archive 2015-26); NIFTY / BANKNIFTY 5m (front-month futures
       1-min, 2013-Feb-2023, public GitHub data aeron7/nifty-banknifty-intraday-data)
BSE  : SENSEX daily + 5m from 1-min spot 2018-03..2024-03 (public GitHub data sandeepkapri/Sensex-Minute-Data)
STK  : every NSE stock future daily (near-month, 2015-26); the bot's 20 intraday stocks 5m (front-month futures 1-min 2013-Feb-2023)"""
from pathlib import Path
import glob
import numpy as np
import pandas as pd

C = Path("/home/claude/rd/qr8"); C.mkdir(parents=True, exist_ok=True)
ANG = Path("/home/claude/rd/research/data/angel/MCX")
NSEF = Path("/home/claude/wtS/research/data/nse_fut")
E1M = Path("/home/claude/rd/ext1m")
SENSEX1M = Path("/home/claude/ext/Sensex-Minute-Data/sensex_candlestick_data.csv")
MCX = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM", "LEAD"]
IDX = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]
BOT_STOCKS = ["RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "INFY", "TCS", "AXISBANK", "BHARTIARTL", "LT", "TATAMOTORS", "KOTAKBANK", "ITC",
              "BAJFINANCE", "MARUTI", "SUNPHARMA", "HINDALCO", "TATASTEEL", "ADANIENT", "M&M", "HCLTECH"]
# round-trip cost as a fraction of price: statutory + measured / typical bid-ask spread
COST = {"GOLD": 0.000435, "SILVER": 0.000535, "CRUDEOIL": 0.000435, "COPPER": 0.000475, "ZINC": 0.000985, "NATURALGAS": 0.00055,
        "ALUMINIUM": 0.0006, "LEAD": 0.0008, "NIFTY": 0.00025, "BANKNIFTY": 0.00025, "FINNIFTY": 0.0004, "MIDCPNIFTY": 0.0005,
        "SENSEX": 0.0003}
STK_COST = 0.0006
SESSION = {"MCX": ("09:00", "23:30"), "NSE": ("09:15", "15:30")}


def market(sym):
    return "MCX" if sym in MCX else "NSE"


def cost(sym):
    return COST.get(sym, STK_COST)


def _gap_adjust(d, win=None, thr=0.006):
    """ratio back-adjust at roll gaps: first bar of a day whose open jumps > max(4 x median gap, thr) (inside `win` day-of-month
    window if given). Used where no roll metadata exists."""
    d = d.sort_values("time").reset_index(drop=True)
    day = d.time.dt.normalize()
    first = (day != day.shift()).to_numpy()
    idx = np.flatnonzero(first)[1:]
    gap = np.log(d.open.to_numpy()[idx] / d.close.to_numpy()[idx - 1])
    med = pd.Series(np.abs(gap)).rolling(60, min_periods=10).median().bfill().to_numpy()
    ok = np.abs(gap) > np.maximum(4 * med, thr)
    if win is not None:
        dom = d.time.dt.day.to_numpy()[idx]; ok &= (dom >= win[0]) & (dom <= win[1])
    f = np.ones(len(d))
    for i in idx[ok]:
        f[:i] *= d.open.iat[i] / d.close.iat[i - 1]
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * f
    return d


def _clean(d):
    d = d[["time", "open", "high", "low", "close", "volume"]].dropna(subset=["close"]).copy()
    for k in ("open", "high", "low"):                        # NSE archive prints 0 for O/H/L on no-trade days
        d[k] = d[k].where(d[k] > 0, d["close"])
    d["high"] = d[["open", "high", "close"]].max(axis=1); d["low"] = d[["open", "low", "close"]].min(axis=1)
    d = d[(d.close > 0) & (d.high >= d.low)].drop_duplicates("time").sort_values("time").reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def _resample(d, rule):
    day = d.time.dt.normalize()
    k = day if rule == "1D" else day + ((d.time - day) // pd.Timedelta(rule)) * pd.Timedelta(rule)
    return d.groupby(k.rename("t")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                        volume=("volume", "sum")).reset_index().rename(columns={"t": "time"})


def _nse_contracts(kind):
    p = C / f"nsefut_{kind}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    fs = [pd.read_parquet(f) for f in sorted(NSEF.glob("20*.parquet"))]
    A = pd.concat(fs); A = A[A.kind == kind]
    A["date"] = pd.to_datetime(A.date); A["expiry"] = pd.to_datetime(A.expiry)
    A = A[A.close > 0][["date", "symbol", "expiry", "open", "high", "low", "close", "contracts", "oi"]]
    A.to_parquet(p)
    return A


def _nse_continuous(A, sym):
    """near-month contract each day; roll on expiry day -> next contract from the day after expiry; ratio back-adjusted using both
    contracts' closes on the last day of the old one."""
    a = A[A.symbol == sym].sort_values(["date", "expiry"])
    near = a.groupby("date").head(1).set_index("date")
    nxt = a.groupby("date").nth(1).set_index("date")
    d = near.reset_index().rename(columns={"date": "time", "contracts": "volume"})
    sw = np.flatnonzero((d.expiry != d.expiry.shift()).to_numpy())[1:]
    f = np.ones(len(d))
    for i in sw:
        prev_day = d.time.iat[i - 1]; new_exp = d.expiry.iat[i]
        r = a[(a.date == prev_day) & (a.expiry == new_exp)].close
        if len(r):
            f[:i] *= float(r.iloc[0]) / d.close.iat[i - 1]
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * f
    return _clean(d)


def daily(sym):
    p = C / f"D_{sym}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    if sym in ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"):
        from research.qr3 import data as D3
        d = D3.daily(sym).copy(); d = _clean(d)
    elif sym == "ALUMINIUM":
        d = _clean(pd.read_csv(ANG / "ALUMINIUM30OCT26FUT_ONE_DAY.csv", parse_dates=["time"])); d = _gap_adjust(d, (25, 31))
        d = _gap_adjust(d, (1, 4))
    elif sym == "NATURALGAS":
        d = _clean(pd.read_csv(ANG / "NATURALGAS27OCT26FUT_ONE_DAY.csv", parse_dates=["time"])); d = _gap_adjust(d, (18, 30))
    elif sym == "LEAD":
        d = pd.read_parquet("/home/claude/rd/mcx_LEAD.parquet").sort_values("time").reset_index(drop=True)
        f = np.ones(len(d))
        for i in np.flatnonzero(d.switch.to_numpy()):
            if i > 0:
                f[:i] *= d.open.iat[i] / d.close.iat[i - 1]
        for c in ("open", "high", "low", "close"):
            d[c] = d[c] * f
        d = _clean(d)
    elif sym == "SENSEX":
        d = _clean(_resample(intraday1m("SENSEX"), "1D"))
    elif sym in IDX:
        d = _nse_continuous(_nse_contracts("IDX"), sym)
    else:
        d = _nse_continuous(_nse_contracts("STK"), sym)
    d = d.reset_index(drop=True)
    d.to_parquet(p)
    return d


def intraday1m(sym):
    if sym == "SENSEX":
        s = pd.read_csv(SENSEX1M)
        s["time"] = pd.to_datetime(s.Date + " " + s.Time, format="%d-%m-%Y %H:%M:%S")
        s = s.drop(columns=["Date", "Time", "Instrument"]).rename(columns=str.lower); s["volume"] = 0
        return _clean(s)
    f = E1M / f"{sym.replace('&', '_')}_F1.parquet"
    s = pd.read_parquet(f).rename(columns={"ts": "time"})
    return s


def m5(sym):
    """5-minute bars, regular session only."""
    p = C / f"M5_{sym.replace('&', '_')}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    if sym in ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"):
        from research.qr import data as Q
        d = Q.series(sym, "5m"); d = _clean(d)
    elif sym in ("NATURALGAS", "ALUMINIUM"):
        fn = {"NATURALGAS": "NATURALGAS24NOV26FUT", "ALUMINIUM": "ALUMINIUM30NOV26FUT"}[sym]
        d = _clean(pd.read_csv(ANG / f"{fn}_FIVE_MINUTE.csv", parse_dates=["time"]))
        d = d[d.time.dt.hour >= 9]; d = _gap_adjust(d, None, 0.02)
    else:
        s = intraday1m(sym)
        t = s.time.dt.strftime("%H:%M")
        s = s[(t >= "09:15") & (t < "15:30")]
        d = _clean(_resample(s, "5min"))
        d = _gap_adjust(d, (20, 31), 0.004)
    d = d.reset_index(drop=True)
    d.to_parquet(p)
    return d


def stock_universe():
    A = _nse_contracts("STK")
    last = A.date.max()
    cur = set(A[A.date >= last - pd.Timedelta(days=10)].symbol)
    n = A.groupby("symbol").date.nunique()
    return sorted(s for s in cur if n.get(s, 0) >= 750)          # >= ~3 years of history and still in F&O


def resample(d, rule):
    if rule == "5min":
        return d
    o = _clean(_resample(d, rule))
    return o


if __name__ == "__main__":
    for s in MCX + IDX:
        d = daily(s); print("D", s, len(d), d.time.min().date(), d.time.max().date())
    for s in ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM", "NIFTY", "BANKNIFTY", "SENSEX"] + BOT_STOCKS:
        d = m5(s); print("5m", s, len(d), d.time.min(), d.time.max())
    u = stock_universe(); print("stocks", len(u))
    for s in u:
        daily(s)
