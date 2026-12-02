"""QR-002 Phase 10 — freeze every shortlisted configuration BEFORE any forward data after 2-Dec-2026 is looked at.
Writes research/qr2/frozen_registry.json: exact definitions, code hashes, research numbers at freeze time. Any material change to
a rule = a new version id and a new forward record; the registry is append-only (a version is never edited).
python -m research.qr2.freeze"""
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parents[2]
OUT = Path(__file__).parent / "frozen_registry.json"
FROZEN_AT = "2026-12-02T22:00:00+05:30"
DATA_EXPOSED_TO = "2026-12-02"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(ob_main="/home/claude/ob-main"):
    reg = json.loads(OUT.read_text()) if OUT.exists() else {"entries": []}
    have = {e["id"] for e in reg["entries"]}
    import importlib.util
    sp = importlib.util.spec_from_file_location("qs", f"{ob_main}/alerts/qr_shadow.py"); QS = importlib.util.module_from_spec(sp); sp.loader.exec_module(QS)
    new = []
    for rid, r in QS.RULES.items():
        new.append(dict(id=f"{rid}@{QS.VERSION}", kind="SHADOW (live paper trading, never sent)", commodity=r[0], tf=r[1], signal=r[2], filter=r[3],
                        side=r[4], stop_atr=r[5], exit=r[6], max_hold=QS.MAXH[r[1]], config_hash=QS.config_hash(rid), research_record=r[7],
                        code="option-bot main: alerts/qr_shadow.py", code_sha256=sha(f"{ob_main}/alerts/qr_shadow.py")))
    q = pd.read_csv(Path(__file__).parent / "results" / "qualification.csv")
    watch = q[(q.source == "QR-002 behaviour") & (q.TRVAL_mean > 0) & (q.TEST_n >= 20) & (q.bench_p <= 0.05) & (q.TEST_mean > 0)
              & ((q.rr.isna()) | (q.rr >= 1)) & q.stable].sort_values("TEST_win", ascending=False)
    for _, r in watch.iterrows():
        new.append(dict(id=f"QR2_{r.sym}_{r.tf}_{r.strategy}_{r.side}_{r.scheme}@v1", kind="FORWARD WATCH (offline, research data only)",
                        commodity=r.sym, tf=r.tf, signal=r.strategy, side=r.side, scheme=r.scheme,
                        research_record=f"TRAIN+VAL {int(r.TRVAL_n)} trades {r.TRVAL_win:.0%} {r.TRVAL_mean:+.2f}R | TEST {int(r.TEST_n)} trades "
                                        f"{r.TEST_win:.0%} {r.TEST_mean:+.2f}R PF {r.TEST_pf:.2f} | regime-matched bench p {r.bench_p:.3f} "
                                        f"(BH q=0.10 {'pass' if r.bh_pass else 'FAIL'})",
                        code="exp/stock-call-audit: research/qr2/behaviour.py setups() + research/qr/exits.py",
                        code_sha256={"behaviour.py": sha(ROOT / "research/qr2/behaviour.py"), "exits.py": sha(ROOT / "research/qr/exits.py"),
                                     "signals.py": sha(ROOT / "research/qr/signals.py")}))
    for e in new:
        if e["id"] not in have:
            e.update(frozen_at=FROZEN_AT, data_exposed_to=DATA_EXPOSED_TO)
            reg["entries"].append(e)
    reg["rule"] = ("Entries are never edited. Forward evaluation uses only data after data_exposed_to. A material change creates a new "
                   "id (@v2 ...) with its own forward record.")
    OUT.write_text(json.dumps(reg, indent=1))
    print(len(reg["entries"]), "frozen entries;", sum(e["kind"].startswith("SHADOW") for e in reg["entries"]), "shadow,",
          sum(e["kind"].startswith("FORWARD") for e in reg["entries"]), "forward-watch")


if __name__ == "__main__":
    main()
