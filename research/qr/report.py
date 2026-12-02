"""Leaderboards for QR-001 from validate/ensemble outputs.   python -m research.qr.report
All rankings use TEST (2026 holdout, never used for selection). Win-rate leaderboard uses the high-win track
(selected on TRAIN+VAL only, target <= 0.75R)."""
import shutil
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import beta

RES = Path("/home/claude/rd/qr"); OUT = Path(__file__).parent / "results"
ART = ("CANDLE", "SWING")
SMALL_TF = ("3m", "5m")


def wilson_lo(k, n, z=1.96):
    if n == 0:
        return np.nan
    p = k / n; d = 1 + z * z / n
    return (p + z * z / (2 * n) - z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d


def run():
    OUT.mkdir(exist_ok=True)
    D = pd.read_csv(RES / "finalists_detail.csv")
    D["artifact"] = D.tf.isin(SMALL_TF) & D.scheme.str.startswith(ART) & (D.TEST_maxdd > 20)
    keep = ["id", "sym", "side", "tf", "signal", "filters", "scheme", "tier_test", "artifact", "TRAIN_n", "TRAIN_win", "TRAIN_mean",
            "VAL_n", "VAL_win", "VAL_mean", "TEST_n", "TEST_win", "TEST_win_lo", "TEST_mean", "TEST_pf", "TEST_maxdd", "TEST_maxstreak",
            "FWD_n", "FWD_mean", "OOS_per_month", "OOS_pct_months_pos", "OOS_mc_dd95", "bench_mean", "bench_p", "years", "regime"]
    D[keep].sort_values(["sym", "side", "TEST_mean"], ascending=[True, True, False]).to_csv(OUT / "leaderboard_by_commodity_side.csv", index=False)
    ok = D[(~D.artifact) & (D.TEST_n >= 15)]
    ok.sort_values("TEST_mean", ascending=False).head(20)[keep].to_csv(OUT / "top20_expectancy.csv", index=False)
    H = pd.read_parquet(RES / "highwin_track.parquet")
    H = H[H.TEST_n >= 20].copy()
    H["TEST_win_lo"] = [wilson_lo(w, n) for w, n in zip(H.TEST_w, H.TEST_n)]
    H = H.sort_values(["TEST_win", "TEST_mean"], ascending=False).drop_duplicates(["sym", "side", "tf", "signal", "scheme"])
    cols = ["sym", "side", "tf", "signal", "filters", "scheme", "TRAIN_n", "TRAIN_win", "VAL_n", "VAL_win", "TEST_n", "TEST_win", "TEST_win_lo",
            "TEST_mean", "TEST_pf", "TEST_dd", "TEST_cl", "FWD_n", "FWD_win", "FWD_mean"]
    H[H.TEST_mean > 0].head(20)[cols].to_csv(OUT / "top20_accuracy.csv", index=False)
    H[cols].to_csv(OUT / "highwin_track_test.csv", index=False)
    D[(D.TEST_mean <= 0) | D.artifact][keep].to_csv(OUT / "failed_finalists.csv", index=False)
    for f in ("funnel.json", "candidate_counts.csv", "ensembles.csv", "finalists_detail.csv"):
        shutil.copy(RES / f, OUT / f)
    return D, H


if __name__ == "__main__":
    D, H = run()
    print(pd.read_csv(OUT / "top20_expectancy.csv")[["id", "sym", "side", "tf", "signal", "filters", "scheme", "tier_test", "TEST_n", "TEST_win", "TEST_mean", "TEST_pf", "bench_p"]].round(3).to_string())
    print(pd.read_csv(OUT / "top20_accuracy.csv")[["sym", "side", "tf", "signal", "filters", "scheme", "TEST_n", "TEST_win", "TEST_win_lo", "TEST_mean", "TEST_pf"]].round(3).to_string())
