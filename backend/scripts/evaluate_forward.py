"""Forward test on the app's own recorded snapshots (executable prices).   python -m scripts.evaluate_forward export.csv

Input: the CSV from Settings -> Data recording -> Export CSV (or GET /api/recording/export.csv).
Tests, on snapshots whose market has since resolved, the one lead from the historical study: trading AGAINST the market
when the spot/barrier model disagrees by > threshold, but now at the real bid/ask captured at that moment:
    buy YES at ask  if p_model - mid >  +thr :  pnl/share = y - ask
    buy NO  at 1-bid if p_model - mid <  -thr :  pnl/share = bid - y
Fees and slippage beyond the touch are NOT included (Polymarket fee schedules vary by market).
Uncertainty: block bootstrap over (asset, resolution day) clusters.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.evaluate import barrier_prob, cluster_ci, parse_question  # noqa: E402


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    df = df[df["resolved_yes"].notna()].copy()
    rows = []
    for r in df.itertuples():
        kind, K = parse_question(r.question)
        if not kind or pd.isna(r.spot_price) or pd.isna(r.spot_vol_ann) or pd.isna(r.yes_bid) or pd.isna(r.yes_ask):
            continue
        tau = (datetime.fromisoformat(str(r.end_date)) - datetime.fromisoformat(str(r.ts))).total_seconds() / 86400 / 365
        p = barrier_prob(kind, float(r.spot_price), K, float(r.spot_vol_ann), tau)
        if p is None:
            continue
        rows.append(dict(y=int(r.resolved_yes), bid=r.yes_bid, ask=r.yes_ask, mid=(r.yes_bid + r.yes_ask) / 2, p=p, spread=r.yes_ask - r.yes_bid,
                         cluster=f"{r.asset}|{str(r.end_date)[:10]}", market_id=r.market_id))
    return pd.DataFrame(rows)


def evaluate(d: pd.DataFrame, thr: float = 0.05) -> dict:
    out = {"n": len(d), "clusters": d["cluster"].nunique() if len(d) else 0}
    if not len(d):
        return out
    out["brier_mid"], out["brier_model"] = float(((d.mid - d.y) ** 2).mean()), float(((d.p - d.y) ** 2).mean())
    long = d[d.p - d.mid > thr]
    short = d[d.p - d.mid < -thr]
    pnl = np.concatenate([(long.y - long.ask).to_numpy(), (short.bid - short.y).to_numpy()])
    sub = pd.concat([long, short])
    out["trades"] = len(sub)
    if len(sub) >= 30:
        out["pnl_mean"], out["pnl_lo"], out["pnl_hi"], out["pnl_clusters"] = cluster_ci(sub, pnl)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--threshold", type=float, default=0.05)
    a = ap.parse_args()
    raw = pd.read_csv(a.csv)
    print(f"{len(raw)} snapshots, {raw['resolved_yes'].notna().sum()} labelled with an outcome")
    d = prepare(raw)
    r = evaluate(d, a.threshold)
    print(f"usable (price-threshold markets with spot): {r['n']} snapshots in {r['clusters']} clusters")
    if r["n"] < 200 or "pnl_mean" not in r:
        print(f"Not enough data yet to conclude anything (need several hundred labelled snapshots and >=30 signals; have {r.get('trades', 0)} signals). Keep the app running.")
        return
    print(f"Brier  mid {r['brier_mid']:.4f}  vs barrier model {r['brier_model']:.4f}")
    print(f"signal trades at the REAL touch: {r['trades']}  avg pnl/share {r['pnl_mean']:+.4f} [{r['pnl_lo']:+.4f},{r['pnl_hi']:+.4f}] (clusters {r['pnl_clusters']}), before fees")


if __name__ == "__main__":
    main()
