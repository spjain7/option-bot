"""ARM Sniper V5 (owner's Pine) = V4 engines + per-commodity automatic engine choice. Tested on MCX 5-minute front-month
futures (2022/23 -> Dec-2026) with research/v3/arm_v4.py's bar-for-bar engine. Also every engine separately, so the V5
choice (made from ~56 recent TradingView trades) can be checked against 3+ years.  python -m research.v3.arm_v5"""
import warnings
import numpy as np
import pandas as pd
from research.v3 import arm_v4 as A
from research.qr8 import data as D
warnings.filterwarnings("ignore")
LOT = {"SILVER": 30, "GOLD": 100, "CRUDEOIL": 100, "NATURALGAS": 1250, "COPPER": 2500, "ALUMINIUM": 5000, "ZINC": 5000}
TICK = {"SILVER": 1, "GOLD": 1, "CRUDEOIL": 1, "NATURALGAS": 0.1, "COPPER": 0.05, "ALUMINIUM": 0.05, "ZINC": 0.05}
AUTO = {"SILVER": ("BUY-PB", "SELL-BO"), "GOLD": ("BUY-PB",), "CRUDEOIL": ("SELL-BO",), "NATURALGAS": ("SELL-BO",),
        "COPPER": ("SELL-BO",), "ALUMINIUM": ("SELL-BO",), "ZINC": ()}
ENG = {"BUY-PB": "enableBuyPB", "BUY-BO": "enableBuyBO", "SELL-PB": "enableSellPB", "SELL-BO": "enableSellBO"}


def run(sym, engines):
    d = D.m5(sym)[["time", "open", "high", "low", "close", "volume"]].sort_values("time").reset_index(drop=True)
    p = dict(A.P, tick=TICK[sym], **{v: (k in engines) for k, v in ENG.items()})
    T = A.backtest(d, p, "TV")
    if len(T):
        T["net_rs_lot"] = T.net_pts * LOT[sym]; T["sym"] = sym
    return T


def summ(T):
    if T is None or not len(T):
        return dict(trades=0)
    w = T.net_pts > 0; s = A.summary(T)
    return dict(trades=len(T), accuracy=w.mean(), avg_R=T.R.mean(), pf_R=T.R[T.R > 0].sum() / -T.R[T.R <= 0].sum(), net_rs_lot=T.net_rs_lot.sum(),
                worst_streak=s["worst_streak"], per_month=s["per_month"], first=str(T.time.min())[:10])


if __name__ == "__main__":
    rows, alltr = [], []
    for sym in ["SILVER", "GOLD", "CRUDEOIL", "NATURALGAS", "COPPER", "ALUMINIUM"]:
        for eng in ["V5 AUTO"] + list(ENG):
            T = run(sym, AUTO[sym] if eng == "V5 AUTO" else (eng,))
            if eng == "V5 AUTO" and len(T):
                alltr.append(T)
            for per, x in (("2023-26 all", T), ("27 Oct-2 Dec 2026", T[T.time >= "2026-10-27"] if len(T) else T),
                           ("2023-Oct 2026 (before TV window)", T[T.time < "2026-10-27"] if len(T) else T)):
                rows.append(dict(sym=sym, engine=eng, period=per, **summ(x)))
        print(sym, flush=True)
    R = pd.DataFrame(rows); R.to_csv("research/v2/results/arm_v5_results.csv", index=False)
    pd.concat(alltr).to_csv("research/v2/results/arm_v5_auto_trades.csv", index=False)
    print(R.round(3).to_string())
