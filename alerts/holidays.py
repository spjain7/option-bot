"""Exchange trading holidays (owner 25-Dec-2026: "today is market holiday, why am I getting Angel issue?").
NSE/BSE list for 2027 from NSE circular NSE/FAOP/78112 (22-Dec-2026), weekday dates only (weekends never trade).
MCX: on most NSE holidays the MCX evening session still trades, so MCX has its own lists. MCX's 2027 calendar was not
checked yet – only the dates below are known; add the rest when MCX publishes its circular."""
import datetime as _dt

NSE = {
    "2026-12-25",                                                   # Christmas
    "2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14", "2027-04-15", "2027-04-19",
    "2027-05-17", "2027-06-16", "2027-10-29",                       # 29-Oct: Diwali (Muhurat session only)
}
MCX_CLOSED = {"2026-12-25"}                                         # both MCX sessions closed
MCX_EVENING_CLOSED = {"2027-01-01"}                                 # morning trades, evening closed (New Year)


def _d(day=None):
    day = day or _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=5, minutes=30)
    return day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else str(day)[:10]


def nse_closed(day=None):
    s = _d(day); w = _dt.date.fromisoformat(s).weekday()
    return w >= 5 or s in NSE


def mcx_closed(day=None):
    s = _d(day); w = _dt.date.fromisoformat(s).weekday()
    return w >= 5 or s in MCX_CLOSED


if __name__ == "__main__":                                          # used by scripts/market_loop.sh
    import sys
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    closed = {"nse": nse_closed(), "mcx": mcx_closed(), "all": nse_closed() and mcx_closed()}[what]
    print("closed" if closed else "open")
