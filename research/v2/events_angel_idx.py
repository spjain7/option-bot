"""Event tables for NIFTY/BANKNIFTY from the Angel 5-minute futures (Jul-2022 -> Dec-2026), same code as events.py.
Only bars from 1-Mar-2023 are kept (earlier rows are warm-up). -> /home/claude/rd/v2/ev2_{SYM}_{tf}.parquet"""
import pandas as pd
from research.v2 import events as EV, untouched as U
from research.qr8 import data as D
for sym in ("NIFTY", "BANKNIFTY"):
    d5 = U.load(sym)[["time", "open", "high", "low", "close", "volume", "day"]].reset_index(drop=True)
    for tf in ("5m", "15m", "30m"):
        b = EV.to_tf(d5, tf); F, atr, sid = EV.features(b, tf)
        base = pd.DataFrame(dict(time=b.time.to_numpy(), day=b.day.to_numpy(), close=b.close.to_numpy(), atr=atr, **F))
        parts = []
        for side in (1, -1):
            O = EV.outcomes(d5, b, atr, side); x = base.copy(); x["side"] = side
            for k, v in O.items():
                x[k] = v
            parts.append(x[x.valid == 1])
        ev = pd.concat(parts, ignore_index=True); ev["sym"] = sym; ev["tf"] = tf
        ev["cost_r"] = D.cost(sym) * ev.entry / ev.R
        ev = ev[ev.time >= "2023-03-01"]
        ev.to_parquet(EV.RD / f"ev2_{sym}_{tf}.parquet"); print(sym, tf, len(ev), ev.time.min(), ev.time.max(), flush=True)
