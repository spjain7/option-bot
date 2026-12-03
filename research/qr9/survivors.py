"""QR-009 step 1: full detail of the 17 QR-008 survivors (70%+, beat random after BH, profitable, held UNSEEN) + SILVER Easy Trendline BUY."""
import json
import numpy as np, pandas as pd
from research.qr8 import strategies as ST, data as D
from research.qr9 import common as C

EXIT = {"D03": ("none (as published)", "none", "Z-score of close vs SMA20 crosses back through 0 (BUY: Z >= 0; SELL: Z <= 0); max 250 sessions"),
        "D07": ("none (as published)", "none", "first close back inside the band (BUY: close > lower band; SELL: close < upper band)"),
        "D09": ("none (as published)", "none", "first close where the entry condition is no longer true (BUY: close no longer >5% below SMA20 or RSI14 >= 30)"),
        "I01": ("1.5 x daily ATR(5) from entry; moves to entry +0.3 ATR after +0.7 ATR; trails 2 x ATR behind the close", "none",
                "RSI14 < 40 and close < EMA20 for 3 bars once +0.5 ATR in profit; or close below the rising trendline once +0.8 ATR in profit")}
ENTRY = {("D03", "BUY"): "Z = (close - SMA20) / SD20 < -2 and rolling 252-day Hurst exponent < 0.5; enter next open",
         ("D03", "SELL"): "Z > +2 and Hurst < 0.5; enter next open",
         ("D07", "BUY"): "close <= lower Bollinger band (SMA20 - 2 SD20) after a close above it; enter next open",
         ("D07", "SELL"): "close >= upper Bollinger band (SMA20 + 2 SD20) after a close below it; enter next open",
         ("D09", "BUY"): "close more than 5% below SMA20 and RSI14 (simple-average) < 30; enter next open",
         ("D09", "SELL"): "close more than 5% above SMA20 and RSI14 > 70; enter next open",
         ("I01", "BUY"): "30m: close breaks above the falling swing trendline (pivots 6, ATR slope), EMA50 > EMA200, SMA14 of RSI14 > 48; buy-stop 0.1 x daily ATR(5) above the line"}


def run():
    E = pd.read_csv("research/qr8/results/eligible_runs.csv")
    S = E[(E.win >= 0.7) & (E.q_bh < 0.05) & (E.exp > 0) & (E.UNSEEN_win >= 0.7)].copy()
    S = pd.concat([S, E[(E.sym == "SILVER") & (E.sid == "I01") & (E.side == "BUY") & (E["var"] == "ORIG")]])
    T = pd.concat([pd.read_parquet(f"/home/claude/rd/qr8/out/trades_{k}.parquet") for k in ("stocks", "intraday")])
    out = []
    for r in S.sort_values("win", ascending=False).itertuples():
        s = 1 if r.side == "BUY" else -1
        t = T[(T.sym == r.sym) & (T.sid == r.sid) & (T.side == s) & (T["var"] == r.var)].sort_values("entry_time")
        if r.kind == "STOCK":
            L = C.enrich(t, r.sym, s)
        else:
            L = pd.DataFrame(dict(entry_day=t.entry_time.dt.strftime("%Y-%m-%d %H:%M"), exit_day=t.exit_time.dt.strftime("%Y-%m-%d %H:%M"),
                                  entry=t.entry.round(1), exit=t.exit.round(1), best_pct=(t.mfe * 100).round(2), worst_pct=(-t.mae * 100).round(2),
                                  pnl_pct=(t.ret * 100).round(2), pnl_rs=(t.ret * t.entry * 30).round(), best_rs=(t.mfe * t.entry * 30).round(),
                                  worst_rs=(-t.mae * t.entry * 30).round(), days=t.bars, period=t.period, reason=t.reason))
            L["high"] = np.nan; L["low"] = np.nan
        rr = t.ret.to_numpy(); w = rr[rr > 0]; lo = rr[rr <= 0]
        exitrule = EXIT[r.sid]; yrs = (pd.Timestamp(t.entry_time.max()) - pd.Timestamp(t.entry_time.min())).days / 365.25
        out.append(dict(rank=len(out) + 1, sym=r.sym, sector=C.sector(r.sym) if r.kind == "STOCK" else "Commodity", sid=r.sid,
                        strategy=ST.REG[r.sid]["name"], source=ST.REG[r.sid]["source"], url=ST.REG[r.sid]["url"], side=r.side, version=r.var,
                        entry=ENTRY[(r.sid, r.side)] + ("; only when close is on the trend side of SMA200" if r.var == "TREND" else ""),
                        tf=ST.REG[r.sid]["tf"], stop=exitrule[0], target=exitrule[1], exit=exitrule[2],
                        n=len(rr), wins=int(len(w)), losses=int(len(lo)), win=float(r.win), unseen_n=int(r.UNSEEN_n), unseen_win=float(r.UNSEEN_win),
                        rr=float(w.mean() / -lo.mean()) if len(lo) else None, exp_pct=float(rr.mean() * 100), pf=float(r.pf),
                        maxdd_pct=float(r.maxdd * 100), max_losing_streak=C.streak(rr), per_year=float(len(rr) / max(yrs, 1)),
                        random_win=float(r.random_win), q=float(r.q_bh), lot=int(C.lots().get(r.sym, 30)) if r.kind == "STOCK" else 30,
                        net_rs=float(L.pnl_rs.sum()), trades=json.loads(L.to_json(orient="records"))))
    json.dump(out, open("research/qr9/results/survivors.json", "w"))
    return out


if __name__ == "__main__":
    o = run()
    for x in o:
        print(x["rank"], x["sym"], x["sid"], x["side"], x["version"], x["n"], f'{x["win"]:.1%}', f'U {x["unseen_win"]:.1%}', f'rnd {x["random_win"]:.1%}',
              f'rr {x["rr"]:.2f}', f'exp {x["exp_pct"]:.2f}%', f'pf {x["pf"]:.2f}', f'dd {x["maxdd_pct"]:.1f}%', "streak", x["max_losing_streak"],
              f'{x["per_year"]:.1f}/yr', "Rs", round(x["net_rs"]))
