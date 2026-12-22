"""22-Dec: daily OI after the monthly roll (Angel AB1012 when fromdate is before the new contract's listing).
Run: python tests/test_angel_oi_roll.py"""
import sys, tempfile
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import angel as A  # noqa: E402


def check(name, cond):
    assert cond, name
    print("✅", name)


class Fake:
    """getOIData refuses (AB1012) when fromdate is earlier than `listed`; counts calls."""
    def __init__(self, listed):
        self.listed, self.n, self.froms = pd.Timestamp(listed), 0, []

    def getOIData(self, p):
        self.n += 1; self.froms.append(p["fromdate"])
        if pd.Timestamp(p["fromdate"]) < self.listed:
            return {"status": False, "message": "Invalid Bad Request", "errorcode": "AB1012", "data": None}
        return {"status": True, "data": [{"time": "2026-12-18T00:00:00+05:30", "openInterest": 1000},
                                         {"time": "2026-12-19T00:00:00+05:30", "openInterest": 1200}]}


def make(fake):
    a = A.Angel.__new__(A.Angel)
    a.api = fake
    a._setup(cache_dir=tempfile.mkdtemp(), ws_dir=tempfile.mkdtemp(), ws=False)
    a._now = lambda: pd.Timestamp("2026-12-21 08:44")
    return a


now = pd.Timestamp("2026-12-21 08:44")
f = Fake("2026-11-01")                       # listed 50 days ago: 60-day request refused, 40-day works
a = make(f)
d = a.oi_daily("NFO", "36700", now)
check("young contract: shorter window used after AB1012", d is not None and len(d) == 2 and f.n == 2)
check("second scan the same day: disk copy, no request", a.oi_daily("NFO", "36700", now) is not None and f.n == 2)

g = Fake("2026-12-20")                       # every window refused
b = make(g)
check("all windows refused -> None", b.oi_daily("NFO", "1", now) is None)
n0 = g.n
check("refused series not asked again today", b.oi_daily("NFO", "1", now) is None and g.n == n0)
check("next day: asked again", b.oi_daily("NFO", "1", now + pd.Timedelta(days=1)) is None and g.n > n0)

h = Fake("2020-01-01")                       # old contract: one request as before
c = make(h)
check("normal contract: one request, 60-day window", c.oi_daily("NFO", "2", now) is not None and h.n == 1 and h.froms[0].startswith("2026-10-22"))
check("request kinds counted for the log", c.stats.get("by_kind", {}).get("getOIData:NFO:ONE_DAY") == 1)
print("all angel OI-roll checks passed")
