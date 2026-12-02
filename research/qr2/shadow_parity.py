"""Parity check: the live shadow module (option-bot alerts/qr_shadow.py) replayed scan-by-scan on the research 1-hour data must
reproduce the research engine's trades (research/qr exits + signals) for the 8 shortlisted rules.
python -m research.qr2.shadow_parity /path/to/ob-main"""
import importlib.util
import sys
import numpy as np
import pandas as pd
from research.qr import data as D, exits as X, filters as FL, screen as SC, signals as SG

START = pd.Timestamp("2025-06-01")


def load(ob):
    sp = importlib.util.spec_from_file_location("qr_shadow", f"{ob}/alerts/qr_shadow.py")
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    return m


def research_trades(sym, tf, sig, filt, scheme):
    f = SG.context(sym, tf)
    m = {nm: bm for nm, fam, g, bm, sm in SG.build(f, sym)}[sig].copy()
    if filt:
        m &= FL.build(f)[filt][1]
    R, Xx = X.outcomes(f, sym, False, SC.MAXH[tf], sides=(1,))[1]
    s = SC.SCH.index(scheme)
    idx, rr = X.trades(m, R[s], Xx[s])
    t = f["time"].to_numpy()[idx]
    return pd.DataFrame({"signal_time": pd.to_datetime(t), "R_research": rr})


def replay(QS, sym):
    h = D.series(sym, "1h").reset_index(drop=True)
    tok = np.cumsum(h["brk"].to_numpy(bool))
    state = {}
    st0 = np.searchsorted(h["time"].to_numpy(), np.datetime64(START))
    for j in range(st0, len(h)):
        now = h["time"].iat[j] + pd.Timedelta(minutes=61)
        h1 = h.iloc[max(0, j - 4000): j + 1][["time", "open", "high", "low", "close", "volume"]]
        QS.run(state, sym, {"token": str(tok[j])}, h1, {"ltp": float(h["close"].iat[j])}, now)
    return state


def main(ob):
    QS = load(ob)
    out = []
    for sym in QS.NAMES:
        state = replay(QS, sym)
        cl = pd.DataFrame(state["qrshadow"]["closed"])
        for rid, (nm, tf, sig, filt, side, k, ex_, rec) in QS.RULES.items():
            if nm != sym:
                continue
            scheme = f"ATR{k:g}|{ex_}"
            rt = research_trades(sym, tf, sig, {"RSI60": "RSI60_with"}.get(filt), scheme)
            rt = rt[rt.signal_time >= START + pd.Timedelta(days=30)]          # skip the warm-up boundary
            lv = cl[cl.rule == rid].copy() if len(cl) else pd.DataFrame(columns=["signal_time", "R"])
            lv["signal_time"] = pd.to_datetime(lv["signal_time"])
            lv = lv[lv.signal_time >= START + pd.Timedelta(days=30)]
            mg = rt.merge(lv[["signal_time", "R", "why"]], on="signal_time", how="outer", indicator=True)
            both = mg[mg._merge == "both"]
            out.append(dict(rule=rid, research_n=len(rt), shadow_n=len(lv), matched=len(both),
                            only_research=int((mg._merge == "left_only").sum()), only_shadow=int((mg._merge == "right_only").sum()),
                            max_abs_R_diff=float((both.R_research - both.R).abs().max()) if len(both) else np.nan,
                            research_meanR=rt.R_research.mean(), shadow_meanR=lv.R.mean() if len(lv) else np.nan,
                            log_intact=QS.verify_log(state)))
            if len(mg[mg._merge != "both"]):
                print(rid, mg[mg._merge != "both"].to_string())
    df = pd.DataFrame(out)
    df.to_csv("research/qr2/results/shadow_parity.csv", index=False)
    print(df.round(4).to_string())


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/home/claude/ob-main")
