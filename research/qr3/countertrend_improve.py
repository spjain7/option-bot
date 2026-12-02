"""Owner 2-Dec-2026: "test what can improve accuracy" of the counter-trend MCX 2h BUY calls (daily trend NOT up).
Every counter-trend MOMO / EMA 9/21 BUY signal (5 commodities, Jul-2022..Dec-2026) gets interpretable conditions known at the
signal close. Conditions are judged on Jul-2022..2024 (discover), must hold on 2025 (validate); 2026 is reported only.
Exits tested: the live ones (MOMO 2/3 ATR, EMA 3/6 ATR) and a 1:1 version (stop 2 ATR, target 2 ATR)."""
import numpy as np
import pandas as pd
from research.qr import data as Q, signals as SG, ind as I
from research.qr3.trend_change import sim


def build():
    rows = []
    for sym in ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"):
        f = SG.context(sym, "2h")
        f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
        o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        a = f.atr.to_numpy(); brk = f.brk.to_numpy(bool); dtr = f.dtr.to_numpy(); datr = f.datr.to_numpy()
        dd = Q.series(sym, "1d").set_index("day")
        de20, de50 = dd.close.ewm(span=20, adjust=False).mean(), dd.close.ewm(span=50, adjust=False).mean()
        pv = pd.DataFrame({"de20": de20, "de50": de50, "ll10": dd.low.rolling(10).min(), "hh20d": dd.high.rolling(20).max(),
                           "pd_bull": (dd.close > dd.open).astype(float), "wk_up": (dd.close > dd.close.shift(5)).astype(float)}).shift(1)
        j = f.join(pv, on="day")
        e20h, e50h = I.ema(c, 80), I.ema(c, 200)                 # ~4h-equivalent EMA20/50 on 2h candles x2 / x4
        rng = h - l; body = np.abs(c - o); pos = (c - l) / np.where(rng > 0, rng, np.nan)
        e9, e21 = I.ema(c, 9), I.ema(c, 21)
        X = pd.DataFrame({
            "above_daily_EMA20": c > j.de20.to_numpy(),
            "above_daily_EMA50": c > j.de50.to_numpy(),
            "daily_EMAs_close (gap < 1 ATR)": ((j.de50 - j.de20).abs() / datr).to_numpy() < 1.0,
            "rally_from_10d_low >= 2 dATR": (c - j.ll10.to_numpy()) / datr >= 2,
            "rally_from_10d_low < 1 dATR": (c - j.ll10.to_numpy()) / datr < 1,
            "above_prev_day_high": c > f.pdh.to_numpy(),
            "above_VWAP": c > f.vwap.to_numpy(),
            "higher_TF_up (2h EMA80 > EMA200)": e20h > e50h,
            "prev_day_bullish": j.pd_bull.to_numpy() == 1,
            "week_up (close > 5 sessions ago)": j.wk_up.to_numpy() == 1,
            "RSI_2h > 60": f.rsi.to_numpy() > 60,
            "ADX_2h >= 25": f.adx.to_numpy() >= 25,
            "volume >= 1.5x": f.volx.to_numpy() >= 1.5,
            "gap_up_today": f.gap.to_numpy() >= 0.2,
            "morning (09-13)": f.tmin.to_numpy() < 13 * 60,
            "evening (17+)": f.tmin.to_numpy() >= 17 * 60,
            "near_20d_high (< 1 dATR)": (j.hh20d.to_numpy() - c) / datr < 1,
            "daily_trend_down (not neutral)": dtr == -1,
        })
        per = np.where(f.time < "2025-01-01", "DISC", np.where(f.time < "2026-01-01", "VAL", "TEST"))
        sigs = {"MOMO": ((body >= 1.5 * a) & (c > o) & (pos >= 0.8), 2.0, 3.0), "EMA921": ((e9 > e21) & np.r_[False, e9[:-1] <= e21[:-1]], 3.0, 6.0)}
        for nm, (m, k, r) in sigs.items():
            idx = np.flatnonzero(m & (dtr != 1))
            for ex, (kk, rr) in (("live", (k, r)), ("1:1", (2.0, 2.0))):
                for i, R in sim(o, h, l, c, a, idx, kk, rr, 50, brk):
                    rows.append(dict(sym=sym, signal=nm, exit=ex, time=f.time.iat[i], per=per[i], R=R, **X.iloc[i].to_dict()))
    return pd.DataFrame(rows)


def run():
    T = build()
    conds = [c for c in T.columns if c not in ("sym", "signal", "exit", "time", "per", "R")]
    out = []
    for ex, g in T.groupby("exit"):
        base = {p: (g[g.per == p].R > 0).mean() for p in ("DISC", "VAL", "TEST")}
        for cnd in conds:
            for val in (True, False):
                s = g[g[cnd] == val]
                r = dict(exit=ex, condition=("" if val else "NOT ") + cnd)
                for p in ("DISC", "VAL", "TEST"):
                    z = s[s.per == p].R
                    r[f"{p}_n"] = len(z); r[f"{p}_win"] = (z > 0).mean() if len(z) else np.nan; r[f"{p}_mean"] = z.mean() if len(z) else np.nan
                    r[f"{p}_base"] = base[p]
                out.append(r)
        # pairs of conditions that both help on DISC
        singles = [(c_, v) for c_ in conds for v in (True, False)]
        for i_ in range(len(singles)):
            for j_ in range(i_ + 1, len(singles)):
                (c1, v1), (c2, v2) = singles[i_], singles[j_]
                if c1 == c2:
                    continue
                s = g[(g[c1] == v1) & (g[c2] == v2)]
                d = s[s.per == "DISC"].R
                if len(d) < 25:
                    continue
                r = dict(exit=ex, condition=f"{'' if v1 else 'NOT '}{c1} AND {'' if v2 else 'NOT '}{c2}")
                for p in ("DISC", "VAL", "TEST"):
                    z = s[s.per == p].R
                    r[f"{p}_n"] = len(z); r[f"{p}_win"] = (z > 0).mean() if len(z) else np.nan; r[f"{p}_mean"] = z.mean() if len(z) else np.nan
                    r[f"{p}_base"] = base[p]
                out.append(r)
    O = pd.DataFrame(out)
    O.to_csv("research/qr3/results/countertrend_conditions.csv", index=False)
    ok = O[(O.DISC_n >= 25) & (O.VAL_n >= 8) & (O.DISC_win >= O.DISC_base + 0.08) & (O.VAL_win >= O.VAL_base + 0.08) & (O.DISC_mean > 0) & (O.VAL_mean > 0)]
    print("conditions tested:", len(O), " passing discover + validate:", len(ok))
    print("2026 of those: n>=8:", (ok.TEST_n >= 8).sum(), " beat 2026 base:", ((ok.TEST_n >= 8) & (ok.TEST_win > ok.TEST_base)).sum(),
          " 2026 mean>0:", ((ok.TEST_n >= 8) & (ok.TEST_mean > 0)).sum())
    cols = ["exit", "condition", "DISC_n", "DISC_win", "DISC_base", "VAL_n", "VAL_win", "VAL_base", "TEST_n", "TEST_win", "TEST_base", "TEST_mean"]
    print(ok.sort_values(["exit", "VAL_win"], ascending=[True, False])[cols].round(3).to_string())
    ok.to_csv("research/qr3/results/countertrend_conditions_passing.csv", index=False)
    T.to_csv("research/qr3/results/countertrend_trades.csv", index=False)


if __name__ == "__main__":
    run()
