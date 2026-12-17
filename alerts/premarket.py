"""8 am view: how far prices have moved since the Indian futures closed (info only, no calls, no orders).

- MCX: international futures on Yahoo (COMEX / NYMEX, 5-minute bars) x USD/INR, from the MCX close (23:30 IST in US summer,
  23:55 IST in US winter) to now. Estimated MCX price = MCX close x (1 + $ move) x (1 + rupee move).
- Index: GIFT Nifty last price from the NSE website's market-status feed, compared with the NIFTY futures close. The same
  move (in %) is applied to BANKNIFTY / FINNIFTY as a rough guide.
Any failure returns nothing and the card falls back to the last close. Moves above MAX_MOVE are ignored (roll jumps, bad ticks).
"""
import datetime as dt
from zoneinfo import ZoneInfo

IST, NY = ZoneInfo("Asia/Kolkata"), ZoneInfo("America/New_York")
MAX_MOVE = 0.08
DOLLAR = {"CRUDEOIL": ("CL=F", "WTI crude"), "NATURALGAS": ("NG=F", "US gas"), "GOLD": ("GC=F", "COMEX gold"),
          "SILVER": ("SI=F", "COMEX silver"), "COPPER": ("HG=F", "COMEX copper"), "ALUMINIUM": ("ALI=F", "COMEX aluminium")}


def mcx_close_time(day):
    """MCX evening close on `day` (IST): 23:55 while the US is on winter time, else 23:30."""
    dst = dt.datetime(day.year, day.month, day.day, 12, tzinfo=NY).dst()
    return dt.datetime(day.year, day.month, day.day, 23, 30 if dst else 55, tzinfo=IST)


def _bars(ticker):
    import yfinance as yf
    d = yf.download(ticker, period="5d", interval="5m", progress=False, auto_adjust=False)
    if d is None or d.empty:
        return None
    d.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in d.columns]
    s = d["close"].dropna()
    s = s[s > 0]
    s.index = s.index.tz_convert(IST)
    return s


def move_since(s, t0):
    """(fraction moved from the last bar at or before t0 to the last bar, time of last bar) or None."""
    if s is None or s.empty:
        return None
    before = s[s.index <= t0]
    if before.empty or s.index[-1] <= t0:
        return None
    m = float(s.iloc[-1]) / float(before.iloc[-1]) - 1
    return (m, s.index[-1]) if abs(m) <= MAX_MOVE else None


def mcx_moves(names, asof, bars=_bars):
    """{sym: (total move, text)} since the MCX close on `asof`; symbols without a $ price get (None, reason)."""
    t0 = mcx_close_time(asof); out = {}
    try:
        fx = move_since(bars("INR=X"), t0)
    except Exception as e:                                               # noqa: BLE001
        print("premarket fx:", e); fx = None
    for n in names:
        if n not in DOLLAR:
            out[n] = (None, "no $ price, levels from close"); continue
        tk, word = DOLLAR[n]
        try:
            m = move_since(bars(tk), t0)
        except Exception as e:                                           # noqa: BLE001
            print("premarket", tk, e); m = None
        if not m:
            out[n] = (None, f"{word} price not available, levels from close"); continue
        r = fx[0] if fx else 0.0
        tot = (1 + m[0]) * (1 + r) - 1
        txt = f"{word} {m[0] * 100:+.1f}%" + (f", rupee {r * 100:+.1f}%" if fx and abs(r) >= 0.0005 else "")
        out[n] = (tot, txt)
    return out


def gift_nifty(get=None):
    """(last price, time text) of GIFT Nifty from nseindia.com market status, or None."""
    try:
        if get is None:
            import time
            from curl_cffi import requests as cr
            j = None
            for i in range(4):                                          # the NSE site sometimes answers with an empty page
                try:
                    s = cr.Session(impersonate="chrome")
                    s.get("https://www.nseindia.com/", timeout=20)
                    j = s.get("https://www.nseindia.com/api/marketStatus", timeout=20).json()
                    if (j.get("giftnifty") or {}).get("LASTPRICE"):
                        break
                except Exception as e:                                   # noqa: BLE001
                    print("premarket gift nifty try", i + 1, e)
                time.sleep(5 * (i + 1))
            j = j or {}
        else:
            j = get()
        g = j.get("giftnifty") or {}
        px = float(str(g.get("LASTPRICE", "")).replace(",", ""))
        return (px, str(g.get("TIMESTMP", ""))) if px > 0 else None
    except Exception as e:                                               # noqa: BLE001
        print("premarket gift nifty:", e); return None


def index_moves(names, nifty_close, gift=gift_nifty):
    """{sym: (move, text)} from GIFT Nifty vs the NIFTY futures close."""
    g = gift()
    if not g or not nifty_close:
        return {n: (None, "GIFT Nifty not available, levels from close") for n in names}
    m = g[0] / nifty_close - 1
    if abs(m) > MAX_MOVE:
        return {n: (None, "GIFT Nifty price looks wrong, not used") for n in names}
    pts = g[0] - nifty_close
    out = {}
    for n in names:
        if n == "NIFTY":
            out[n] = (m, f"GIFT Nifty {pts:+,.0f}")
        else:
            out[n] = (m, f"GIFT Nifty {m * 100:+.1f}%")
    return out
