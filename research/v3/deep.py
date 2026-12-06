"""V3 deep dive on the setup trades: gross edge, sniper score inside setups, selective probability engine, losing trades.

1. GROSS vs NET: expectancy before costs per setup x side x mode x k (does any edge exist before costs?).
2. SNIPER INSIDE SETUPS: the owner's 8 factors scored at the setup bar (HTF 15, level 20, sweep/breakout 20, volume 15, candle 10,
   volatility 10, room 5, session 5) -> hit and net expectancy by score band, per setup family, with vs without the filter.
3. PROBABILITY ENGINE: LightGBM fitted on TRAIN only, one model per family (REVERSAL = SWEEP + ORTRAP, BREAKOUT = COMPBO,
   CONTINUATION = VWAPPB) and one universal model, target = hit of k R before the stop (k = 0.33, 0.5, 1). Probabilities
   calibrated on VAL (isotonic). Trades = the top 0.1 / 0.5 / 1 / 2 / 5 / 10 % of TRAIN probabilities, one trade per
   instrument and day (the first above the threshold). Reported on VAL and TEST against each family's break-even accuracy.
4. LOSING TRADES (TRAIN, 0.5 R target): direction right but premature (target reached later in the session after the stop),
   stop too close (MAE stopped within 1.3 R and target reached later), late signal (setup bar already > 1 ATR from the level),
   costs consumed the edge (gross win, net loss), wrong regime (daily trend against the trade), volatility (day range > 1.2 x
   daily ATR at the signal), and whether the retest entry of the same setup would have won.
python -m research.v3.deep"""
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from research.v3 import analyze as AN

warnings.filterwarnings("ignore")
OUT = AN.OUT
FAM = {"SWEEP": "REVERSAL", "ORTRAP": "REVERSAL", "COMPBO": "BREAKOUT", "VWAPPB": "CONTINUATION"}
FEAT = ["depth", "wick_body", "rvol", "body", "lw", "uw", "engulf", "mss", "vwap_side", "dtrend_al", "tod", "day_rng", "open_move",
        "vwap_dev", "R_atr", "cost_r", "box", "body_dir", "vol_decline", "or_w", "gap", "imp", "delay_min", "mins_left", "side"]
TOPS = [0.001, 0.005, 0.01, 0.02, 0.05, 0.10]


def sniper(T):
    s = T.side.to_numpy()
    f = {}
    f["HTF"] = T.dtrend_al.fillna(0).to_numpy() == 1
    f["LVL"] = T.setup.isin(["SWEEP", "ORTRAP"]).to_numpy() | (np.abs(T.vwap_dev.to_numpy()) <= 0.5)
    f["SWP"] = T.setup.isin(["SWEEP", "ORTRAP", "COMPBO"]).to_numpy()
    f["VOL"] = T.rvol.fillna(0).to_numpy() >= 1.5
    f["CDL"] = (T.engulf.to_numpy() == 1) | (s * T.body.fillna(0).to_numpy() >= 0.5) | (np.where(s > 0, T.lw, T.uw).astype(float) >= 0.5)
    f["VOLA"] = T.day_rng.fillna(9).to_numpy() <= 1.0
    f["TGT"] = T.mins_left.to_numpy() >= 60
    f["SES"] = (T.tod.to_numpy() >= 15) & (T.mins_left.to_numpy() > 60)
    w = dict(HTF=15, LVL=20, SWP=20, VOL=15, CDL=10, VOLA=10, TGT=5, SES=5)
    return sum(f[k].astype(int) * v for k, v in w.items())


def first_per_day(d):
    return d.sort_values("sig_time").groupby(["sym", "day"], sort=False).head(1)


def main():
    T = AN.load()
    T["family"] = T.setup.map(FAM)
    # 1. gross vs net
    G = []
    for key, d in T.groupby(["group", "setup", "sideS", "mode"]):
        for k in AN.KS:
            for p in ("TRAIN", "VAL", "TEST"):
                x = d[d.per == p]
                if len(x):
                    G.append(dict(group=key[0], setup=key[1], side=key[2], mode=key[3], k=k, period=p, n=len(x), hit=x[f"hit{k}"].mean(),
                                  gross=(x[f"R{k}"] + x.cost_r).mean(), net=x[f"R{k}"].mean(), cost=x.cost_r.median(), R_atr=x.R_atr.median()))
    G = pd.DataFrame(G); G.to_csv(OUT / "v3_gross_net.csv", index=False)
    # 2. sniper inside setups
    T["score"] = sniper(T)
    T["sband"] = pd.cut(T.score, [-1, 69, 84, 94, 100], labels=["<70", "70-84", "85-94", "95-100"]).astype(str)
    SN = []
    for key, d in T.groupby(["group", "family", "sband", "per"]):
        for k in (0.33, 0.5, 1.0):
            SN.append(dict(group=key[0], family=key[1], band=key[2], period=key[3], k=k, n=len(d), hit=d[f"hit{k}"].mean(), net=d[f"R{k}"].mean()))
    pd.DataFrame(SN).to_csv(OUT / "v3_sniper_in_setups.csv", index=False)
    # 3. probability engine
    import lightgbm as lgb
    T["setup_c"] = T.setup.astype("category").cat.codes; T["mode_c"] = T["mode"].astype("category").cat.codes
    F = FEAT + ["setup_c", "mode_c"]
    PE = []
    for g in ("IDX", "STK", "MCX"):
        for fam in ("REVERSAL", "BREAKOUT", "CONTINUATION", "UNIVERSAL"):
            d = T[(T.group == g) & ((T.family == fam) | (fam == "UNIVERSAL"))]
            for k in (0.33, 0.5, 1.0):
                tr, va = d.per == "TRAIN", d.per == "VAL"
                if tr.sum() < 2000 or va.sum() < 500:
                    continue
                X = d[F].astype(float).to_numpy(); y = d[f"hit{k}"].to_numpy().astype(int)
                m = lgb.LGBMClassifier(n_estimators=300, num_leaves=15, learning_rate=0.03, min_child_samples=100, subsample=0.8, subsample_freq=1,
                                       colsample_bytree=0.8, verbose=-1).fit(X[tr], y[tr])
                p = m.predict_proba(X)[:, 1]
                iso = IsotonicRegression(out_of_bounds="clip").fit(p[va], y[va]); pc = iso.predict(p)
                dd = d.assign(p=p, pc=pc)
                for q in TOPS:
                    thr = np.quantile(p[tr], 1 - q)
                    sel = first_per_day(dd[dd.p >= thr])
                    for per in ("TRAIN", "VAL", "TEST"):
                        x = sel[sel.per == per]
                        if len(x):
                            PE.append(dict(group=g, family=fam, k=k, top=q, period=per, n=len(x), hit=x[f"hit{k}"].mean(), net=x[f"R{k}"].mean(),
                                           net2x=(x[f"R{k}"] - x.cost_r).mean(), be=((1 + x.cost_r.median()) / (1 + k)), pred=x.pc.mean(),
                                           per_month=len(x) / max(1, (pd.Timestamp(x.sig_time.max()) - pd.Timestamp(x.sig_time.min())).days / 30.4)))
                print(g, fam, k, flush=True)
    pd.DataFrame(PE).to_csv(OUT / "v3_probability_engine.csv", index=False)
    # 4. losing trades (TRAIN, 0.5R)
    k = 0.5
    L = T[(T.per == "TRAIN") & (T[f"hit{k}"] == 0)].copy()
    L["premature"] = L[f"after{k}"] == 1
    L["stop_close"] = L.premature & (L.mae >= -1.3)
    L["late"] = np.abs(L.vwap_dev) > 3
    L["cost_ate"] = False
    L["wrong_regime"] = L.dtrend_al == 0
    L["hot_vol"] = L.day_rng > 1.2
    W = T[(T.per == "TRAIN")]
    cost_ate = ((W[f"R{k}"] + W.cost_r) > 0) & (W[f"R{k}"] <= 0)
    LA = L.groupby(["group", "setup", "mode"]).agg(losers=("premature", "size"), premature=("premature", "mean"), stop_close=("stop_close", "mean"),
                                                   wrong_regime=("wrong_regime", "mean"), hot_vol=("hot_vol", "mean"), stopped=("stopped", "mean")).reset_index()
    ca = W.assign(ca=cost_ate).groupby(["group", "setup", "mode"]).ca.mean().rename("cost_ate_share_of_all").reset_index()
    LA = LA.merge(ca, on=["group", "setup", "mode"])
    # retest instead of immediate: same setup event, both modes present
    key = ["sym", "sig_time", "setup", "variant", "side"]
    im = T[(T["mode"] == "IMM") & (T.per == "TRAIN")][key + [f"hit{k}", "group"]]; rt = T[(T["mode"] == "RET") & (T.per == "TRAIN")][key + [f"hit{k}"]]
    j = im.merge(rt, on=key, suffixes=("_imm", "_ret"))
    sw = j[j[f"hit{k}_imm"] == 0].groupby(["group", "setup"])[f"hit{k}_ret"].mean().rename("retest_would_win").reset_index()
    LA = LA.merge(sw, on=["group", "setup"], how="left")
    LA.to_csv(OUT / "v3_losers.csv", index=False)
    # rejections and session behaviour (all trades, TRAIN): accuracy by minute of session
    T["hour_bin"] = (T.tod // 60).astype(int)
    SS = T[T.per == "TRAIN"].groupby(["group", "hour_bin"]).agg(n=("hit0.5", "size"), hit05=("hit0.5", "mean"), net05=("R0.5", "mean"),
                                                                 hit1=("hit1.0", "mean"), net1=("R1.0", "mean")).reset_index()
    SS.to_csv(OUT / "v3_session.csv", index=False)
    print("done")


if __name__ == "__main__":
    main()
