"""QR-003 strategy discovery on 20 years of daily MCX data — reverse-engineering what precedes winning vs losing moves.
Labels: every day x side x entry style x stop x reward:risk x holding period -> net R (engine.py). A 'win' is a trade that
reaches its target (or closes above zero) net of realistic costs; the comparison sample is EVERY other day, winners, losers
and ordinary days alike, so nothing is fitted to winners only.
Methods (each produces explicit, readable entry rules):
  TREE     shallow decision trees (depth <= 3) -> each leaf is a rule
  ASSOC    association rules: pairs / triples of conditions (feature quintiles, candle-sequence symbols, structure flags)
  CANDLE   candle-sequence (2- and 3-day symbol) conditional probabilities
  CLUSTER  k-means clusters of pre-move conditions -> clusters with a high hit rate
  KNN      historical analogues: nearest 20-day price shapes (Euclid prefilter + DTW re-rank), trade when analogues agree
Protocol: rules are found on DISC (2006-2016) only, kept only if they also hold on VAL (2017-2021); TEST (2022..3-Nov-2026) and
FWD (4-Nov..2-Dec-2026) are reported, never used for a choice.   python -m research.qr3.discover"""
import itertools
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr3 import data as D, engine as E

OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
RES = Path("/home/claude/rd/qr3")
GATE = dict(disc_n=30, disc_win=0.60, val_n=15, val_win=0.60)


# ── features known at the close of day t ────────────────────────────────────────────────────────────────────────────
def features(d):
    o, h, l, c, v = (d[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    a = E.atr20(h, l, c)
    s = lambda x: pd.Series(x)
    F = pd.DataFrame(index=d.index)
    for n in (1, 3, 5, 10, 20, 60):
        F[f"r{n}"] = (c - s(c).shift(n).to_numpy()) / a
    for n in (20, 60, 250):
        hi, lo = s(h).rolling(n, min_periods=n // 2).max().to_numpy(), s(l).rolling(n, min_periods=n // 2).min().to_numpy()
        F[f"pos{n}"] = (c - lo) / np.where(hi - lo > 0, hi - lo, np.nan)
    a5 = s(np.maximum(h - l, 1e-9)).rolling(5).mean().to_numpy(); a60 = s(np.maximum(h - l, 1e-9)).rolling(60).mean().to_numpy()
    F["compress"] = a5 / a60
    F["compress_chg"] = F.compress - F.compress.shift(5)
    rng = h - l
    F["nr7"] = (rng <= s(rng).rolling(7).min().to_numpy()).astype(float)
    F["inside"] = ((h <= s(h).shift().to_numpy()) & (l >= s(l).shift().to_numpy())).astype(float)
    F["range_atr"] = rng / a
    for n in (20, 50, 200):
        m = s(c).rolling(n, min_periods=n // 2).mean().to_numpy()
        F[f"d_sma{n}"] = (c - m) / a
    m20 = s(c).rolling(20).mean()
    F["slope20"] = ((m20 - m20.shift(5)) / a).to_numpy()
    F["accel"] = F.r5 - F.r5.shift(5)
    up = np.sign(np.diff(c, prepend=c[0]))
    run = np.zeros(len(c))
    for i in range(1, len(c)):
        run[i] = run[i - 1] + up[i] if np.sign(run[i - 1]) == up[i] else up[i]
    F["streak"] = run
    F["clv"] = (c - l) / np.where(rng > 0, rng, np.nan)
    F["body"] = (c - o) / a
    F["gap"] = (o - s(c).shift().to_numpy()) / a
    F["vol_ratio"] = v / s(v).rolling(20, min_periods=5).mean().to_numpy()
    hh20, ll20 = s(h).rolling(20).max().shift().to_numpy(), s(l).rolling(20).min().shift().to_numpy()
    F["d_hh20"] = (hh20 - c) / a; F["d_ll20"] = (c - ll20) / a
    F["res_tests"] = s((s(h).rolling(20).max().to_numpy() - h) <= 0.25 * a).rolling(20).sum().to_numpy()
    F["sup_tests"] = s((l - s(l).rolling(20).min().to_numpy()) <= 0.25 * a).rolling(20).sum().to_numpy()
    sd20 = s(c).rolling(20).std().to_numpy()
    F["z20"] = (c - m20.to_numpy()) / np.where(sd20 > 0, sd20, np.nan)
    dlt = np.diff(c, prepend=c[0]); gu = s(np.clip(dlt, 0, None)).ewm(alpha=1 / 14, adjust=False).mean(); gd = s(np.clip(-dlt, 0, None)).ewm(alpha=1 / 14, adjust=False).mean()
    F["rsi"] = (100 - 100 / (1 + gu / gd.replace(0, np.nan))).to_numpy()
    wk = d.time.dt.to_period("W")
    wo = d.groupby(wk).open.transform("first"); wc = d.groupby(wk).close.transform("last")
    whi = d.groupby(wk).high.transform("max"); wlo = d.groupby(wk).low.transform("min")
    first_of_week = (wk != wk.shift())
    prev = pd.DataFrame({"wdir": np.sign(wc - wo), "wclv": (wc - wlo) / (whi - wlo).replace(0, np.nan)})
    wtab = prev.groupby(wk).last().shift(1)            # the last COMPLETED week
    F["wdir"] = wk.map(wtab.wdir).to_numpy(); F["wclv"] = wk.map(wtab.wclv).to_numpy()
    F["dow"] = d.time.dt.dayofweek.to_numpy(); F["month"] = d.time.dt.month.to_numpy(); F["dom"] = d.time.dt.day.to_numpy()
    # candle symbols: direction x size (body vs 0.5 ATR) x close location (top / bottom half) -> 8 symbols
    sym = ((c > o).astype(int) * 4 + (np.abs(c - o) > 0.5 * a).astype(int) * 2 + (F.clv.fillna(0.5).to_numpy() >= 0.5).astype(int))
    F["c1"] = sym; F["c2"] = s(sym).shift(1).fillna(-1).to_numpy() * 8 + sym; F["c3"] = s(sym).shift(2).fillna(-1).to_numpy() * 64 + F.c2
    return F, a


CONT = ["r1", "r3", "r5", "r10", "r20", "r60", "pos20", "pos60", "pos250", "compress", "compress_chg", "range_atr", "d_sma20", "d_sma50",
        "d_sma200", "slope20", "accel", "streak", "clv", "body", "gap", "vol_ratio", "d_hh20", "d_ll20", "res_tests", "sup_tests", "z20", "rsi", "wclv"]
DISC_F = ["nr7", "inside", "wdir", "dow", "month"]


def items(F, disc):
    """conditions as boolean masks: quintiles of continuous features (edges from DISC only) + discrete values."""
    out = {}
    for f in CONT:
        x = F[f].to_numpy(float)
        q = np.nanquantile(x[disc], [0.2, 0.4, 0.6, 0.8])
        b = np.digitize(x, q); ok = ~np.isnan(x)
        lo = [None, *q]; hi = [*q, None]
        for k in range(5):
            nm = (f"{f} < {hi[k]:.3g}" if lo[k] is None else f"{f} >= {lo[k]:.3g}" if hi[k] is None else f"{lo[k]:.3g} <= {f} < {hi[k]:.3g}")
            out[nm] = ok & (b == k)
        out[f"{f} < {q[1]:.3g}"] = ok & (b <= 1); out[f"{f} >= {q[2]:.3g}"] = ok & (b >= 3)
    for f in DISC_F:
        for vv in np.unique(F[f].dropna()):
            out[f"{f}={int(vv)}"] = (F[f] == vv).to_numpy()
    return out


def edges(F, disc):
    return {f: np.nanquantile(F[f].to_numpy(float)[disc], [0.2, 0.4, 0.6, 0.8]).round(4).tolist() for f in CONT}


# ── evaluation of a rule mask on one outcome row ────────────────────────────────────────────────────────────────────
def evaluate(mask, R, X, split, time_):
    idx, rr = E.take(mask, R, X)
    sp = split[idx] if len(idx) else np.array([])
    out = {}
    for k in ("DISC", "VAL", "TEST", "FWD"):
        z = rr[sp == k] if len(idx) else np.array([])
        out[f"{k}_n"] = len(z); out[f"{k}_win"] = float((z > 0).mean()) if len(z) else np.nan; out[f"{k}_mean"] = float(z.mean()) if len(z) else np.nan
        if len(z):
            neg = z[z <= 0].sum()
            out[f"{k}_pf"] = float(z[z > 0].sum() / -neg) if neg < 0 else np.inf
    te = idx[sp == "TEST"] if len(idx) else idx
    months = (D.TEST_END - D.VAL_END).days / 30.44
    out["TEST_per_month"] = len(te) / months
    out["trades"] = (idx, rr)
    return out


def passes(ev):
    return (ev["DISC_n"] >= GATE["disc_n"] and ev["DISC_win"] >= GATE["disc_win"] and ev["DISC_mean"] > 0
            and ev["VAL_n"] >= GATE["val_n"] and ev["VAL_win"] >= GATE["val_win"] and ev["VAL_mean"] > 0)


CFG = E.configs()
CFG_ARR = np.array([[e, k, rr, h] for e, k, rr, h in CFG], float)


def cfg_name(p):
    e, k, rr, h = CFG[p]
    return E.ENTRIES[e], k, rr, h


def prepare(sym):
    d = D.daily(sym)
    F, a = features(d)
    nb = E.next_break(d.brk.to_numpy(bool))
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    oc = {sd: E.outcomes(o, h, l, c, a, nb, D.COST[sym], float(sd), CFG_ARR) for sd in (1, -1)}
    return d, F, a, oc


# ── methods ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def m_assoc(sym, d, F, oc, found, max_items=3):
    split = d.split.to_numpy(); disc = split == "DISC"
    I = items(F, disc)
    names = list(I); M = np.array([I[k] for k in names])
    # also candle sequences as single items
    for col in ("c2", "c3"):
        vals, cnt = np.unique(F[col][disc], return_counts=True)
        for vv in vals[cnt >= 60]:
            names.append(f"{col}={int(vv)}"); M = np.vstack([M, (F[col] == vv).to_numpy()])
    # screening on signal-level DISC hit rate (cheap), full non-overlapping evaluation for the best
    screen_cfgs = [p for p, (e, k, rr, h) in enumerate(CFG) if rr == 1.0 and k in (1.0, 1.5)]
    for sd in (1, -1):
        R, X = oc[sd]
        W = (R[screen_cfgs][:, disc] > 0).astype(np.float32); V = (~np.isnan(R[screen_cfgs][:, disc])).astype(np.float32)
        Md = M[:, disc].astype(np.float32)
        # single + pairs via matrix products (counts of wins and valid signals)
        cand = []
        nI = len(names)
        pair_idx = [(i,) for i in range(nI)] + [(i, j) for i in range(nI) for j in range(i + 1, nI)]
        # compute pair masks lazily in blocks
        for blk in range(0, len(pair_idx), 4000):
            combos = pair_idx[blk:blk + 4000]
            PM = np.array([Md[c_[0]] * (Md[c_[1]] if len(c_) > 1 else 1.0) for c_ in combos], np.float32)
            wins = PM @ W.T; vals = PM @ V.T
            rate = np.where(vals >= 60, wins / np.maximum(vals, 1), 0)
            best = np.argwhere(rate >= 0.62)
            for a_, b_ in best:
                cand.append((float(rate[a_, b_]), combos[a_], screen_cfgs[b_]))
        cand.sort(reverse=True)
        seen = set()
        for rate, combo, p in cand[:3000]:
            key = (combo, CFG[p][3])
            if key in seen:
                continue
            seen.add(key)
            mask = np.ones(len(d), bool)
            for i in combo:
                mask &= M[i]
            # every entry style / stop / RR for this condition set and holding period
            for q, (e, k, rr, h) in enumerate(CFG):
                if h != CFG[p][3]:
                    continue
                ev = evaluate(mask, R[q], X[q], split, d.time)
                if passes(ev):
                    found.append(dict(method="ASSOC" if all(not names[i].startswith("c") for i in combo) else "CANDLE+ASSOC",
                                      sym=sym, side="BUY" if sd > 0 else "SELL", rule=" AND ".join(names[i] for i in combo), cfg=q, **ev))


def m_tree(sym, d, F, oc, found):
    from sklearn.tree import DecisionTreeClassifier
    split = d.split.to_numpy(); disc = split == "DISC"
    X_ = F[CONT + DISC_F].to_numpy(float)
    Xd = np.nan_to_num(X_, nan=-999)
    tree_cfgs = [p for p, (e, k, rr, h) in enumerate(CFG) if rr in (1.0, 1.5) and k in (1.0, 1.5)]
    cols = CONT + DISC_F
    for sd in (1, -1):
        R, X = oc[sd]
        for p in tree_cfgs:
            ok = disc & ~np.isnan(R[p])
            if ok.sum() < 300:
                continue
            y = (R[p][ok] > 0).astype(int)
            t = DecisionTreeClassifier(max_depth=3, min_samples_leaf=max(60, int(0.03 * ok.sum())), random_state=0).fit(Xd[ok], y)
            leaf_all = t.apply(Xd)
            tr = t.tree_
            for leaf in np.unique(t.apply(Xd[ok])):
                val = tr.value[leaf][0]; pw = val[1] / val.sum()
                if pw < 0.60:
                    continue
                mask = leaf_all == leaf
                ev = evaluate(mask, R[p], X[p], split, d.time)
                if passes(ev):
                    found.append(dict(method="TREE", sym=sym, side="BUY" if sd > 0 else "SELL", rule=_path(t, leaf, cols), cfg=p, **ev))


def _path(t, leaf, cols):
    tr = t.tree_; parent = {}
    for nd in range(tr.node_count):
        if tr.children_left[nd] != -1:
            parent[tr.children_left[nd]] = (nd, "<=")
            parent[tr.children_right[nd]] = (nd, ">")
    conds = []; nd = leaf
    while nd in parent:
        p, op = parent[nd]
        conds.append(f"{cols[tr.feature[p]]} {op} {tr.threshold[p]:.3f}")
        nd = p
    return " AND ".join(reversed(conds))


def m_cluster(sym, d, F, oc, found, k=12):
    from sklearn.cluster import KMeans
    split = d.split.to_numpy(); disc = split == "DISC"
    cols = ["r5", "r20", "r60", "pos20", "pos250", "compress", "d_sma50", "slope20", "accel", "clv", "z20", "rsi"]
    X_ = F[cols].to_numpy(float); ok = ~np.isnan(X_).any(1)
    mu, sdv = X_[disc & ok].mean(0), X_[disc & ok].std(0)
    Z = (X_ - mu) / sdv
    km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(Z[disc & ok])
    lab = np.full(len(d), -1); lab[ok] = km.predict(Z[ok])
    for sd in (1, -1):
        R, X = oc[sd]
        for cl in range(k):
            mask = lab == cl
            for p in range(len(CFG)):
                ev = evaluate(mask, R[p], X[p], split, d.time)
                if passes(ev):
                    cen = km.cluster_centers_[cl] * sdv + mu
                    desc = ", ".join(f"{c_}≈{v_:.2f}" for c_, v_ in zip(cols, cen))
                    found.append(dict(method="CLUSTER", sym=sym, side="BUY" if sd > 0 else "SELL", rule=f"nearest of 12 condition clusters = #{cl} ({desc})",
                                      cfg=p, **ev))


def run(syms=None):
    rows = []
    for sym in syms or D.SYMS:
        t0 = time.time()
        d, F, a, oc = prepare(sym)
        found = []
        m_tree(sym, d, F, oc, found); n1 = len(found)
        m_cluster(sym, d, F, oc, found); n2 = len(found)
        m_assoc(sym, d, F, oc, found); n3 = len(found)
        print(f"[qr3] {sym}: tree {n1}, cluster {n2 - n1}, assoc/candle {n3 - n2} rules passed DISC+VAL ({time.time() - t0:.0f}s)", flush=True)
        for f_ in found:
            idx, rr = f_.pop("trades")
            e, k, rr_, h = cfg_name(f_["cfg"])
            f_.update(entry=e, stop_atr=k, rr=rr_, hold_days=h, trade_idx=idx.tolist())
        rows += found
        pd.DataFrame(found).to_parquet(RES / f"found_{sym}.parquet")
    return pd.DataFrame(rows)


if __name__ == "__main__":
    run(sys.argv[1:] or None)
