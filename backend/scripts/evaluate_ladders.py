"""Cross-market consistency test: are strike ladders priced coherently?   python -m scripts.evaluate_ladders

A ladder = markets of ONE Polymarket event with the same kind and end date, differing only in strike
("BTC above $90k / $95k / $100k on Dec 31", "BTC dip to $40k / $35k / ..."). A harder strike can never be MORE likely
than an easier one. If p_hard > p_easy then   BUY YES(easy) + BUY NO(hard)   pays at least $1 in EVERY outcome
(YES(easy)=1 unless easy fails, NO(hard)=1 unless hard hits; both fail only together) and costs 1 - (p_hard - p_easy).

What this script can and cannot say
  * prices are the CLOB /prices-history series (hourly), NOT bid/ask. On thin markets that series can be a stale last trade, so a
    "violation" may not be executable. Results are therefore an UPPER BOUND on the opportunity; the app's forward recording
    (real bid/ask + depth) is the confirmation step.
  * costs are assumptions swept explicitly: half-spread per leg and Polymarket's taker fee rate*p*(1-p) per leg (0.01 crypto).
  * the payoff is realised from the real market resolutions, and the "payoff >= 1" guarantee is checked against them.
"""
import argparse
import bisect
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.marketdata.question import parse_question  # noqa: E402
from scripts.evaluate import cluster_ci  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "data"
FEE_RATE = 0.01


def load(min_volume: float):
    ms = {}
    for m in map(json.loads, (DATA / "polymarket_resolved.jsonl").open()):
        if not (m.get("end_date") and m.get("event_title") and m["assets"] and m["volume"] >= min_volume):
            continue
        kind, strike = parse_question(m["question"])
        if kind:
            m["kind"], m["strike"] = kind, strike
            ms[m["market_id"]] = m
    px = defaultdict(lambda: ([], []))
    for r in csv.DictReader((DATA / "polymarket_prices_hourly.csv").open()):
        if r["market_id"] in ms:
            t, p = px[r["market_id"]]
            t.append(int(r["t"]))
            p.append(float(r["p"]))
    return ms, px


def families(ms):
    fam = defaultdict(list)
    for m in ms.values():
        fam[(m["event_title"], m["kind"], m["end_date"])].append(m)
    return {k: sorted(v, key=lambda m: m["strike"] if m["kind"] in ("above", "touch_up") else -m["strike"]) for k, v in fam.items() if len(v) >= 2}


def fee(p, rate=FEE_RATE):
    return rate * p * (1 - p)


def build(ms, px, horizons, max_age_h, min_price, placeholder=True, stats=None):
    stats = stats if stats is not None else defaultdict(int)
    rows = []
    for key, members in families(ms).items():
        end = datetime.fromisoformat(members[0]["end_date"]).timestamp()
        for h in horizons:
            T = end - h * 86400
            quotes = []
            for m in members:  # easiest -> hardest
                ts, ps = px.get(m["market_id"], ([], []))
                i = bisect.bisect_right(ts, T) - 1
                if i >= 0 and T - ts[i] <= max_age_h * 3600:
                    quotes.append((m, ps[i]))
            for (a, pa), (b, pb) in zip(quotes, quotes[1:]):  # adjacent pairs of markets that BOTH have a fresh price
                if pa < min_price or pb < min_price:
                    continue  # dust at the 1-cent tick tells nothing
                if placeholder and (abs(pa - 0.5) < 1e-9 or abs(pb - 0.5) < 1e-9):
                    stats["placeholder"] += 1  # exactly 0.50 = midpoint of an EMPTY book (bid 0.001 / ask 0.999) or an untraded opening price
                    continue
                rows.append(dict(cluster=f"{key[0]}|{key[2][:10]}", kind=key[1], h=h, pe=pa, ph=pb, v=pb - pa, ye=a["resolved_yes"], yh=b["resolved_yes"],
                                 vol=min(a["volume"], b["volume"]), asset=a["assets"][0]))
    return pd.DataFrame(rows)


def pnl(d: pd.DataFrame, half_spread: float, fee_rate=FEE_RATE) -> np.ndarray:
    """Realised P&L per $1 unit of BUY YES(easy) + BUY NO(hard), paying half a spread on each leg plus taker fees."""
    cost = (d.pe + half_spread) + (1 - d.ph + half_spread) + fee(d.pe, fee_rate) + fee(1 - d.ph, fee_rate)
    payoff = d.ye + (1 - d.yh)
    return (payoff - cost).to_numpy()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-volume", type=float, default=20000)
    ap.add_argument("--horizons", default="0.25,1,3,7")
    ap.add_argument("--max-age-h", type=float, default=2.0)
    ap.add_argument("--min-price", type=float, default=0.05)
    ap.add_argument("--keep-placeholder", action="store_true", help="do NOT drop prices of exactly 0.50 (empty-book midpoints)")
    a = ap.parse_args()
    ms, px = load(a.min_volume)
    stats = defaultdict(int)
    d = build(ms, px, [float(x) for x in a.horizons.split(",")], a.max_age_h, a.min_price, not a.keep_placeholder, stats)
    if stats["placeholder"]:
        print(f"dropped {stats['placeholder']} pairs where a price is exactly 0.50 (empty-book midpoint / untraded) - rerun with --keep-placeholder to include them")
    if d.empty:
        print("no ladder observations - run scripts.fetch_history --hourly first")
        return
    print(f"{len(ms)} threshold markets (vol >= ${a.min_volume:,.0f}) | {len(d)} adjacent ladder pairs at fixed horizons | {d.cluster.nunique()} ladders (clusters)")
    print(f"prices must be <= {a.max_age_h:g}h old and >= {a.min_price:g} (no tick dust)\n")

    pay = d.ye + (1 - d.yh)
    print(f"GUARANTEE CHECK on real resolutions: payoff >= 1 in {(pay >= 1).mean():.4%} of {len(d)} pairs "
          f"({int((pay < 1).sum())} resolution inconsistencies)\n")

    print("How often is a ladder incoherent?  (v = p_hard - p_easy)")
    for thr in (0.0, 0.005, 0.01, 0.02, 0.03, 0.05, 0.10):
        s = d[d.v > thr]
        print(f"  v > {thr:5.3f}: {len(s):6d} pairs ({len(s) / len(d):6.2%}) in {s.cluster.nunique():5d} ladders   median v {s.v.median() if len(s) else float('nan'):.3f}")

    print("\nRealised P&L per $1 unit AFTER costs, by size of the violation (cluster-bootstrap 95% CI)")
    print("  assumed half-spread per leg:   0.5c           1c            2c")
    for lo, hi in ((0.0, 0.01), (0.01, 0.02), (0.02, 0.04), (0.04, 0.08), (0.08, 1.0)):
        s = d[(d.v > lo) & (d.v <= hi)]
        if len(s) < 30:
            print(f"  v in ({lo:.2f},{hi:.2f}]: n={len(s)} - too few")
            continue
        cells = []
        for hs in (0.005, 0.01, 0.02):
            m, l, u, n = cluster_ci(s, pnl(s, hs))
            cells.append(f"{m:+.4f}[{l:+.3f},{u:+.3f}]")
        print(f"  v in ({lo:.2f},{hi:.2f}]: n={len(s):5d} ladders={s.cluster.nunique():4d}  " + "  ".join(cells))

    print("\nBy horizon, violations v > 0.02 (half-spread 1c):")
    for h, s in d[d.v > 0.02].groupby("h"):
        if len(s) >= 20:
            m, l, u, n = cluster_ci(s, pnl(s, 0.01))
            print(f"  {h:>5g}d before end: n={len(s):5d} ladders={n:4d}  {m:+.4f} [{l:+.4f},{u:+.4f}]   (all pairs at this horizon: {int((d.h == h).sum())})")
    print("\nBy kind, violations v > 0.02 (half-spread 1c):")
    for k, s in d[d.v > 0.02].groupby("kind"):
        if len(s) >= 20:
            m, l, u, n = cluster_ci(s, pnl(s, 0.01))
            print(f"  {k:11s}: n={len(s):5d} ladders={n:4d}  {m:+.4f} [{l:+.4f},{u:+.4f}]")

    print("\nCAVEATS: hourly price series, not bid/ask (a stale last trade looks like a violation); no depth/size limit; fee 0.01 on both legs;")
    print("         adjacent pairs of one ladder are correlated (clusters = ladders). Confirm with executable prices before believing any number.")


if __name__ == "__main__":
    main()
