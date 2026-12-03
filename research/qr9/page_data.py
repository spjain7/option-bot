"""assemble the QR-009 page data (survivors, 2006-14 check, portfolios, general rules, grid summary, ledgers)."""
import json
import numpy as np, pandas as pd, importlib.util
from research.qr9 import build as BU, portfolio as PF, common as C, grid as G
from research.qr8 import data as D

OUT = "/tmp/claude-0/-home-claude/9dfb3327-26db-5f33-89ad-b39b1ae569a9/scratchpad/qr9page/"


def num(v, k=4):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return None
    return round(float(v), k) if isinstance(v, (float, np.floating)) else (int(v) if isinstance(v, (np.integer,)) else v)


def clean(d):
    return {k: num(v) if not isinstance(v, (dict, list, str)) else v for k, v in d.items()}


def main():
    import os; os.makedirs(OUT, exist_ok=True)
    S = json.load(open("research/qr9/results/survivors.json"))
    spec = importlib.util.spec_from_file_location("q9", "/home/claude/ob-main/cashstock/qr9_shadow.py"); Q = importlib.util.module_from_spec(spec); spec.loader.exec_module(Q)
    P = pd.read_parquet(G.RD / "cash146.parquet")
    fam = {"D07": "BB", "D09": "MADEV", "D03": "HZ"}
    for s in S:
        s["id"] = f'{s["sym"]}·{s["sid"]}·{s["side"]}·{s["version"]}'
        s["last5"] = s["trades"][-5:]
        if s["sid"] in fam:                                          # 2006-2014 cash check (never used to select)
            d = G.adjusted(P, s["sym"])[["date", "open", "close"]].rename(columns={"date": "day"})
            tr = [t for t in Q.replay(d, fam[s["sid"]], s["side"], s["version"]) if t["status"] == "CLOSED" and t["entry_day"] < "2015-01-01"]
            r = np.array([t["ret"] for t in tr]); s["pre2015_n"] = len(r); s["pre2015_win"] = num((r > 0).mean()) if len(r) else None
            s["pre2015_exp"] = num(r.mean() * 100) if len(r) else None
    # portfolio of the 17 (+ SILVER)
    st = [s for s in S if s["sym"] != "SILVER"]
    F17 = PF.frame(st); port17 = clean(PF.stats(F17)); by17 = PF.by_year(F17).reset_index().round(4).to_dict("records")
    sec17 = PF.sectors(F17).reset_index().round(4).to_dict("records"); C17, m17, x17 = PF.monthly_corr(F17)
    port18 = clean(PF.stats(PF.frame(S)))
    # general rules
    T = BU.trades(); RC = pd.read_csv(G.OUT / "random_control.csv")
    gen = []; ledgers = {}
    Tr = BU.rupees(T)
    for name, side, entry, ex, exrule, tgt, stp in BU.PICK:
        t = Tr[Tr.strategy == name].sort_values("entry_day"); r = t.ret.to_numpy(); w, lo = r[r > 0], r[r <= 0]
        s_ = 1 if side == "BUY" else -1; ti = BU.KEYS[name][3]
        rc = RC[(RC.side == s_) & (RC.ti == ti) & (RC.exit_type == ex)]
        rand = float((rc.win * rc.n).sum() / rc.n.sum()) if len(rc) else None
        yrs = (t.entry_day.max() - t.entry_day.min()).days / 365.25
        eq = np.cumsum(r); dd = (eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min()
        per = {p: dict(n=int((t.period == p).sum()), win=num((t.ret[t.period == p] > 0).mean()), exp=num(t.ret[t.period == p].mean() * 100))
               for p in ("DISC", "VAL", "HOLD")}
        gen.append(clean(dict(id=name, side=side, entry=entry, exit_type=ex, exit=exrule, target=tgt, stop=stp, n=len(r), wins=len(w), losses=len(lo),
                              win=(r > 0).mean(), rr=w.mean() / -lo.mean(), exp_pct=r.mean() * 100, pf=w.sum() / -lo.sum(), maxdd_pct=dd * 100,
                              streak=C.streak(r), per_year=len(r) / yrs, random_win=rand, stocks=int(t.sym.nunique()), net_rs=float(t.pnl_rs.sum()))) | {"per": per})
        ledgers[name] = [[x.sym, str(x.signal_day.date()), str(x.entry_day.date()), str(x.exit_day.date()), x.entry_px, x.exit_px, x.high_px, x.low_px,
                          round(x.best * 100, 2), round(x.worst * 100, 2), round(x.ret * 100, 2), num(x.best_rs, 0), num(x.worst_rs, 0), num(x.pnl_rs, 0),
                          int(x.days), x.period[0], int(x.lot) if x.lot == x.lot else None] for x in t.itertuples()]
    # combined general portfolios
    def pstat(q):
        F = q.drop(columns=["entry", "exit"]).rename(columns={"entry_day": "entry", "exit_day": "exit"}); F["sector"] = F.sym.map(C.sector)
        F["strategy"] = q.strategy.values
        return F
    ports = {}
    for key, q in (("buy", Tr[Tr.side == "BUY"]), ("buy_dip", Tr[(Tr.side == "BUY") & (Tr.mkt_ret5 <= -0.03)]), ("all", Tr), ("all_dip", Tr[Tr.mkt_ret5 <= -0.03])):
        F = pstat(BU.no_overlap(q))
        _, cm, cx = PF.monthly_corr(F)
        ports[key] = dict(all=clean(PF.stats(F)), **{p: clean(PF.stats(F[F.period == p])) for p in ("DISC", "VAL", "HOLD")},
                          years=PF.by_year(F).reset_index().round(4).to_dict("records"), sectors=PF.sectors(F).reset_index().sort_values("trades", ascending=False).round(4).to_dict("records"),
                          corr_mean=num(cm), corr_max=num(cx))
    # grid summary
    Cd = pd.read_parquet(G.RD / "stock_candidates.parquet"); Cd["pre"] = np.minimum(Cd.D_win, Cd.V_win)
    gs = []
    for dn, vn, pw in [(8, 5, .7), (15, 8, .7), (15, 8, .8), (25, 12, .75)]:
        x = Cd[(Cd.D_n >= dn) & (Cd.V_n >= vn) & (Cd.pre >= pw) & (Cd.H_n >= 5)]
        gs.append(dict(rule=f"won >= {int(pw * 100)}% in 2006-16 (>= {dn} signals) and 2017-21 (>= {vn})", combos=len(x), stocks=int(x.sym.nunique()),
                       hold_win=num((x.H_win * x.H_n).sum() / x.H_n.sum()), share70=num((x.H_win >= 0.7).mean())))
    R2 = pd.read_csv(G.OUT.parent / "results/stage2_ranked.csv") if False else pd.read_csv("research/qr9/results/stage2_ranked.csv")
    top = R2.head(30)[["side", "A", "C", "B", "ti", "exit_type", "n_DISC", "win_DISC", "exp_DISC", "n_VAL", "win_VAL", "exp_VAL", "n_HOLD", "win_HOLD", "exp_HOLD"]]
    data = dict(survivors=[{k: v for k, v in s.items() if k != "trades"} for s in S], port17=port17, port18=port18, by17=by17, sec17=sec17,
                corr17=dict(mean=num(m17), max=num(x17)), general=gen, ports=ports, grid=gs, top=json.loads(top.round(5).to_json(orient="records")),
                labels=dict(A=len(G.a_labels()), B=len(G.b_labels()), C=len(G.c_labels())))
    json.dump(data, open(OUT + "data.json", "w"), default=str)
    led = {s["id"]: s["trades"] for s in S}
    json.dump(dict(survivors=led, general=ledgers), open(OUT + "ledger.json", "w"), default=str)
    print("ok", len(json.dumps(data)) / 1e6, os.path.getsize(OUT + "ledger.json") / 1e6)
    for g_ in gen:
        print(g_["id"], g_["n"], g_["win"], g_["random_win"], g_["exp_pct"], g_["pf"], g_["per_year"], g_["per"])
    print({k: (v["all"]["n"], v["all"]["win"], v["HOLD"]["win"], v["all"]["per_year"]) for k, v in ports.items()})


if __name__ == "__main__":
    main()
