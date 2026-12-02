"""trade lists (2024 -> Nov-2026) of the pivot candidates that held >= 65 % at 1:1 in 2024 and 2025, in contract prices / Rs per lot."""
import json
import numpy as np
import pandas as pd
from research.qr import data as Q, exits as X, screen as SC, signals as SG
from research.qr4 import intraday as Q4
from research.qr4.tradelist import RS as RS0, raw_factor
from research.qr6 import pivots as PV

RS = dict(RS0, COPPER=2500, CRUDEOIL=100)
C = [("CRUDEOIL", "15m", 1, "R1", "BOUNCE", "morning 09-13", "ATR1|1R", "15m · morning (09:00-13:00): price dips to yesterday's R1 pivot and the candle closes back above it, green"),
     ("CRUDEOIL", "30m", 1, "R1", "BOUNCE", "morning 09-13", "CANDLE|1R", "30m · same R1 bounce in the morning, stop below the signal candle's low"),
     ("GOLD", "30m", 1, "PDH", "RETEST", "morning 09-13", "ATR1|1R", "30m · morning: after breaking above yesterday's high, price retests it and closes above"),
     ("SILVER", "30m", 1, "R3", "BOUNCE", "CPR narrow", "ATR1|1R", "30m · narrow-CPR day: price dips to R3 and closes back above it, green")]


def run():
    out = []
    for sym, tf, sd, lvl, kind, filt, sch, desc in C:
        f = SG.context(sym, tf); f.attrs["sym"] = sym
        lv, cprw = PV.levels(f); EV = PV.events(f, lv); FI = PV.filters(f, cprw, lv["P"])
        m = EV[(lvl, kind)][0 if sd > 0 else 1] & FI[filt][0 if sd > 0 else 1]
        R, Xx = X.outcomes(f, sym, True, 0)[sd]; s = SC.SCH.index(sch)
        idx, rr = X.trades(m, R[s], Xx[s])
        fac = raw_factor(sym, f.day)
        o, h, l, c = (f[x].to_numpy(float) / fac for x in ("open", "high", "low", "close"))
        a = f.atr.to_numpy() / fac; L_ = lv[lvl] / fac
        trades = []
        for i, r in zip(idx, rr):
            if f.time.iat[i].year < 2024:
                continue
            j = int(Xx[s][i]); e = o[i + 1]
            risk = (1.0 * a[i]) if sch.startswith("ATR1|") else ((e - (l[i] - 0.1 * a[i])) if sd > 0 else ((h[i] + 0.1 * a[i]) - e))
            stop, tgt = e - sd * risk, e + sd * risk
            hi, lo = h[i + 1:j + 1].max(), l[i + 1:j + 1].min()
            cost_R = Q.cost_frac(sym, e) * e / risk; ex = e + sd * (r + cost_R) * risk
            tol = 0.02 * risk
            why = "target" if sd * (ex - tgt) >= -tol else ("stop" if sd * (ex - stop) <= tol else "session close")
            trades.append(dict(period=str(f.time.iat[i].year) + (" (fresh)" if f.split.iat[i] == "FWD" else ""), signal=str(f.time.iat[i])[:16],
                               entry_time=str(f.time.iat[i + 1])[:16], exit_time=str(f.time.iat[j])[:16], level=round(L_[i], 2), entry=round(e, 2),
                               stop=round(stop, 2), target=round(tgt, 2), high=round(hi, 2), low=round(lo, 2), exit=round(ex, 2), why=why,
                               best_rs=round(max((hi - e) if sd > 0 else (e - lo), 0) * RS[sym]), worst_rs=round(min((lo - e) if sd > 0 else (e - hi), 0) * RS[sym]),
                               pnl_rs=round(r * risk * RS[sym]), R=round(float(r), 3)))
        T = pd.DataFrame(trades)
        out.append(dict(sym=sym, side="BUY" if sd > 0 else "SELL", desc=desc, scheme=sch, lot=f"1 lot = Rs {RS[sym]} per point", trades=trades,
                        summary=dict(trades=len(T), win_rate=float((T.pnl_rs > 0).mean()), total_rs=int(T.pnl_rs.sum()))))
        print(sym, tf, lvl, kind, {y: f"{len(g)} {100 * (g.pnl_rs > 0).mean():.0f}% Rs {g.pnl_rs.sum():,.0f}" for y, g in T.groupby(T.period)})
    json.dump(out, open("research/qr6/results/pivot_tradelist.json", "w"), indent=1)


if __name__ == "__main__":
    run()
