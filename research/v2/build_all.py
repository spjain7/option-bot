from concurrent.futures import ProcessPoolExecutor
from research.v2 import events as EV
from research.qr8 import data as D
SYMS = EV.MCX + EV.IDX + D.BOT_STOCKS
def one(a):
    s, tf = a
    try:
        e = EV.build(s, tf); return f"{s} {tf} {len(e)} {e.time.min().date()} {e.time.max().date()}"
    except Exception as x:
        return f"{s} {tf} FAIL {type(x).__name__}: {x}"
if __name__ == "__main__":
    jobs = [(s, tf) for tf in ("15m", "30m", "5m") for s in SYMS]
    with ProcessPoolExecutor(2) as ex:
        for r in ex.map(one, jobs):
            print(r, flush=True)
