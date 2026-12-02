"""Trade-by-trade list (2026 + Nov-2026) of the 5 intraday candidates, in actual contract prices and Rs per lot, so the owner can
check each one on a chart: entry, stop, target, highest high / lowest low while open, best profit, worst loss, exit, P&L."""
import json
import numpy as np
import pandas as pd
from research.qr import data as D, exits as X, filters as FL, screen as SC, signals as SG
from research.qr4 import intraday as Q4          # sets realistic costs

RS = {"CRUDEOIL": 100, "SILVER": 30, "GOLD": 100, "COPPER": 2500, "ZINC": 5000}
CANDS = [("SILVER", "1hI", -1, "VWAPMR_2", "SES_afternoon", "ATR2|0.5R", "1h · afternoon · price closes back inside the VWAP +2 SD band"),
         ("SILVER", "30m", -1, "ADXC_35", "OI_SB", "ATR1.5|0.75R", "30m · ADX ≥ 35 down-trend continuation + previous-day OI short build-up"),
         ("CRUDEOIL", "30m", 1, "ST_10_3", "", "ATR2|0.5R", "30m · Supertrend (10, 3) flips up"),
         ("CRUDEOIL", "30m", 1, "ADXC_35", "VOL_mid", "ATR2|0.5R", "30m · ADX ≥ 35 up-trend continuation + normal volatility"),
         ("CRUDEOIL", "1hI", 1, "ST_10_2", "ADX_low20", "ATR2|0.5R", "1h · Supertrend (10, 2) flips up while ADX < 20")]


def raw_factor(sym, days):
    rolls = D.ROLLS.get(sym, {})
    return np.array([np.prod([r for e, r in rolls.items() if d <= e]) if rolls else 1.0 for d in days])


def run(cands=None, out_name="tradelist.json"):
    out = []
    for sym, tf, sd, sig, filt, sch, desc in (cands or CANDS):
        f = SG.context(sym, tf)
        m = {nm: (b, s) for nm, fam, g, b, s in SG.build(f, sym)}[sig][0 if sd > 0 else 1].copy()
        if filt:
            F = FL.build(f)
            for fn in filt.split("+"):
                m &= F[fn][1] if sd > 0 else F[fn][2]
        R, Xx = X.outcomes(f, sym, tf in SG.INTRA, SC.MAXH.get(tf, 0))[sd]; s = SC.SCH.index(sch)
        idx, rr = X.trades(m, R[s], Xx[s])
        fac = raw_factor(sym, f.day)
        o, h, l, c = (f[x].to_numpy(float) / fac for x in ("open", "high", "low", "close"))
        a = f.atr.to_numpy() / fac
        k = float(sch.split("|")[0][3:]); ex_ = sch.split("|")[1]; tr_ = float(ex_[:-1]) if ex_.endswith("R") else None
        trades = []
        for i, r in zip(idx, rr):
            sp = f.split.iat[i]
            if sp not in ("TEST", "FWD"):
                continue
            j = int(Xx[s][i]); e = o[i + 1]; risk = k * a[i]
            stop = e - sd * risk; tgt = e + sd * tr_ * risk if tr_ else np.nan
            cost_R = D.cost_frac(sym, e) * e / risk
            gross = r + cost_R; ex = e + sd * gross * risk
            hi, lo = h[i + 1:j + 1].max(), l[i + 1:j + 1].min()
            best = (hi - e) if sd > 0 else (e - lo); worst = (lo - e) if sd > 0 else (e - hi)
            tol = 0.02 * risk
            if tr_ is None:
                why = "stop" if abs(ex - stop) <= tol else ("trailing stop / time exit" if sd * (ex - e) > 0 else "trailing stop / time exit (loss)")
            elif sd * (ex - tgt) >= -tol:
                why = "target"
            elif sd * (ex - stop) <= tol:
                why = "stop" if abs(ex - stop) <= tol else "stop (gap through)"
            else:
                why = "session close"
            trades.append(dict(period="2026" if sp == "TEST" else "Nov-26 (fresh)", signal=str(f.time.iat[i])[:16], entry_time=str(f.time.iat[i + 1])[:16],
                               exit_time=str(f.time.iat[j])[:16], entry=round(e, 2), stop=round(stop, 2), target=round(tgt, 2) if tr_ else "trail 2 ATR", high=round(hi, 2), low=round(lo, 2),
                               exit=round(ex, 2), why=why, best_rs=round(max(best, 0) * RS[sym]), worst_rs=round(min(worst, 0) * RS[sym]),
                               pnl_rs=round(r * risk * RS[sym]), R=round(float(r), 3)))
        T = pd.DataFrame(trades)
        eq = T.pnl_rs.cumsum(); dd = float((eq.cummax().clip(lower=0) - eq).max())
        summ = dict(trades=len(T), wins=int((T.pnl_rs > 0).sum()), win_rate=float((T.pnl_rs > 0).mean()), total_rs=int(T.pnl_rs.sum()),
                    best_trade=int(T.pnl_rs.max()), worst_trade=int(T.pnl_rs.min()), avg_rs=int(T.pnl_rs.mean()), max_dd_rs=int(dd),
                    avg_best_rs=int(T.best_rs.mean()), avg_worst_rs=int(T.worst_rs.mean()))
        out.append(dict(sym=sym, side="BUY" if sd > 0 else "SELL", desc=desc, scheme=sch, lot=f"1 lot = Rs {RS[sym]} per point",
                        summary=summ, trades=trades))
        print(sym, sig, summ)
    json.dump(out, open(f"research/qr4/results/{out_name}", "w"), indent=1)


if __name__ == "__main__":
    run()
