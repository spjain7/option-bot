"""QR-009 stage 2: top general (all-stock) entries from stage 1, simulated without overlap with every exit type on all 146 stocks;
exit chosen on DISC+VAL only. Output: trades with pre-entry features for stage 3.  python -m research.qr9.stage2"""
import time
from multiprocessing import Pool
import numpy as np, pandas as pd
from research.qr9 import grid as G, exits as X, common as C

RD = G.RD


def picks(k=12):
    R = pd.read_parquet(RD / "general_pooled.parquet")
    out = []
    for s in (1, -1):
        x = R[R.side == s].sort_values("pre", ascending=False).drop_duplicates(["A", "C", "trend"]).head(k)
        out += [dict(side=s, ai=int(r.ai), bi=int(r.bi), ci=int(r.ci), ti=int(r.trend), h=int(r.h), A=r.A, B=r.B, C=r.C) for r in x.itertuples()]
    return out


def features(d, P_mkt):
    c = d.close.to_numpy(float); h, l = d.high.to_numpy(float), d.low.to_numpy(float)
    pc = np.r_[np.nan, c[:-1]]; tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    atrp = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy() / c
    liq = pd.Series(d.value.to_numpy(float)).rolling(20).median().to_numpy()
    m = P_mkt.reindex(d.date).to_numpy()
    return pd.DataFrame(dict(date=d.date.to_numpy(), atrp=atrp, liq=liq, mkt_up=m[:, 0], mkt_ret5=m[:, 1], ret20=pd.Series(c).pct_change(20).to_numpy()))


def one(args):
    sym, rules, P_mkt = args
    P = pd.read_parquet(RD / "cash146.parquet", filters=[("symbol", "==", sym)])
    d = G.adjusted(P, sym)
    if len(d) < 600:
        return []
    Fe = features(d, P_mkt).set_index("date"); cache = {}; out = []
    for k, r in enumerate(rules):
        sig, atr = X.rule_mask(d, r["side"], r["ai"], r["bi"], r["ci"], r["ti"], cache)
        for ex in X.EXITS:
            T = X.simulate(d, r["side"], sig, ex, r["ai"], r["bi"], atr)
            if T is None:
                continue
            f = Fe.reindex(T.signal_day)
            T["rule"] = k; T["exit_type"] = ex; T["sym"] = sym
            for col in f.columns:
                T[col] = f[col].to_numpy()
            out.append(T)
    return out


def market_index():
    P = pd.read_parquet(RD / "cash146.parquet")
    rets = []
    for sym, g in P.groupby("symbol"):
        d = G.adjusted(P, sym); rets.append(d.set_index("date").close.pct_change().rename(sym))
    R = pd.concat(rets, axis=1).sort_index()
    idx = (1 + R.mean(1).fillna(0)).cumprod()
    return pd.DataFrame(dict(mkt_up=(idx > idx.rolling(200).mean()).astype(float), mkt_ret5=idx.pct_change(5)))


def run():
    t0 = time.time(); rules = picks(); M = market_index()
    syms = sorted(pd.read_parquet(RD / "cash146.parquet", columns=["symbol"]).symbol.unique())
    res = []
    with Pool(8) as p:
        for r in p.imap_unordered(one, [(s, rules, M) for s in syms]):
            res += r
    T = pd.concat(res, ignore_index=True)
    T["sector"] = T.sym.map(C.sector)
    T.to_parquet(RD / "stage2_trades.parquet")
    pd.DataFrame(rules).to_csv(G.OUT / "stage2_rules.csv")
    print("done", len(T), round(time.time() - t0))


if __name__ == "__main__":
    run()
