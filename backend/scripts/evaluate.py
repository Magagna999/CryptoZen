"""Walk-forward evaluation: does anything beat the Polymarket price?   python -m scripts.evaluate [--data ../data]

Point-in-time rules (no look-ahead):
  * Decision time T = (scheduled end_date) - horizon. Only markets still OPEN at T are candidates, exactly like live.
  * Market price = last daily price at or before T (must be < 36h old). Spot/vol/volume use candles closed before T.
  * Train/test split is by TIME (earliest 60% of decisions train, latest 40% test) - never random.
  * Uncertainty = block bootstrap over clusters (asset x resolution day), because ladder markets
    (BTC>90k, >95k, >100k ... same day) are strongly correlated, so n_markets overstates the evidence.
KNOWN LIMIT: historical prices are DAILY (the CLOB returns no finer series for closed markets), so the market price
at T is up to 36h old. Results are only trustworthy for the freshest bucket (see the staleness guard in the report).
NOT modelled: spread, fees, slippage, depth. A positive result here is a necessary, not sufficient, condition.
"""
import argparse
import bisect
import csv
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.linear_model import LogisticRegression

SYMBOL = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT", "DOGE": "DOGEUSDT", "BNB": "BNBUSDT"}
rng = np.random.default_rng(7)


def parse_question(q: str):
    """-> (kind, strike) for price-threshold markets, else (None, None)."""
    ql = q.lower().replace(",", "")
    m = re.search(r"\$\s*([\d\.]+)\s*([km]?)\b", ql)
    if not m or "between" in ql or "up or down" in ql:
        return None, None
    try:
        k = float(m.group(1).rstrip("."))
    except ValueError:
        return None, None
    k *= {"k": 1e3, "m": 1e6}.get(m.group(2), 1)
    if re.search(r"\b(above|greater than|over|higher than)\b", ql):
        return "above", k
    if re.search(r"\b(below|less than|under|lower than)\b", ql):
        return "below", k
    if re.search(r"\b(reach|hit)\b", ql):
        return "touch_up", k
    if re.search(r"\b(dip|fall|drop)\b", ql):
        return "touch_down", k
    return None, None


def barrier_prob(kind, S, K, sigma, tau):
    """Driftless lognormal model. tau in years. Touch probs use the reflection principle."""
    if sigma <= 0 or tau <= 0:
        return None
    v = sigma * math.sqrt(tau)
    if kind in ("above", "below"):
        p_above = norm.cdf((math.log(S / K) - 0.5 * sigma**2 * tau) / v)
        p = p_above if kind == "above" else 1 - p_above
    elif kind == "touch_up":
        p = 0.99 if S >= K else 2 * norm.cdf(-math.log(K / S) / v)
    else:
        p = 0.99 if S <= K else 2 * norm.cdf(-math.log(S / K) / v)
    return min(0.99, max(0.01, p))


def logit(p):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    return np.log(p / (1 - p))


def load(data: Path):
    markets = [json.loads(l) for l in (data / "polymarket_resolved.jsonl").open()]
    prices: dict[str, tuple[list, list]] = {}
    hourly = data / "polymarket_prices_hourly.csv"
    src = hourly if hourly.exists() else data / "polymarket_prices.csv"
    print(f"price source: {src.name}")
    for r in csv.DictReader(src.open()):
        t, p = prices.setdefault(r["market_id"], ([], []))
        t.append(int(r["t"]))
        p.append(float(r["p"]))
    candles = {}
    for a, sym in SYMBOL.items():
        f = data / f"candles_1h_{sym}.csv"
        if f.exists():
            df = pd.read_csv(f, parse_dates=["open_time_utc"])
            secs = df["open_time_utc"].dt.as_unit("s").astype("int64").to_numpy()  # unit-safe (pandas may parse as us/ns)
            assert 1.5e9 < secs[0] < 2.2e9 and 1.5e9 < secs[-1] < 2.2e9, f"candle timestamps out of range for {a}: {secs[0]}"
            candles[a] = (secs, df["close"].to_numpy(), df["volume"].to_numpy())
    flow: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    ff = data / "polymarket_flow_hourly.csv"
    if ff.exists():
        fdf = pd.read_csv(ff)
        for mid, g in fdf.groupby(fdf["market_id"].astype(str)):
            g = g.sort_values("hour_ts")
            flow[mid] = (g["hour_ts"].to_numpy(), g[["n", "yes_buy_usd", "yes_sell_usd", "no_buy_usd", "no_sell_usd", "big_usd", "wallets"]].to_numpy(float))
        print(f"flow data for {len(flow)} markets")
    return markets, prices, candles, flow


def flow_features(flow, mid, T):
    f = flow.get(mid)
    if f is None:
        return {}
    h, v = f
    a = (h >= T - 86400) & (h + 3600 <= T)
    b = (h >= T - 2 * 86400) & (h + 3600 <= T - 86400)
    cur, prev = v[a], v[b]
    gross = cur[:, 1:5].sum()
    signed = cur[:, 1].sum() - cur[:, 2].sum() - cur[:, 3].sum() + cur[:, 4].sum()  # net YES-equivalent buying, USD
    pgross = prev[:, 1:5].sum()
    return dict(f_imb=signed / (gross + 1.0), f_vol=math.log1p(gross), f_spike=math.log((gross + 1.0) / (pgross + 1.0)),
                f_big=cur[:, 5].sum() / (gross + 1.0), f_n=math.log1p(cur[:, 0].sum()))


def build(markets, prices, candles, flow, horizon_days: float, max_age_h: float = 36.0):
    rows = []
    for m in markets:
        if m["market_id"] not in prices or not m["end_date"] or not m["assets"] or m["assets"][0] not in candles:
            continue
        end = datetime.fromisoformat(m["end_date"]).timestamp()
        T = end - horizon_days * 86400
        ts, ps = prices[m["market_id"]]
        i = bisect.bisect_right(ts, T) - 1
        if i < 0 or T - ts[i] > max_age_h * 3600:
            continue  # not open / no recent price at T
        p_mkt = ps[i]
        j = bisect.bisect_right(ts, T - 86400) - 1
        mom1 = p_mkt - ps[j] if j >= 0 and T - 86400 - ts[j] <= max(36, max_age_h) * 3600 else 0.0
        ct, cc, cv = candles[m["assets"][0]]
        k = bisect.bisect_right(ct, T - 3600) - 1  # candle that OPENED >= 1h before T has closed
        if k < 24 * 15:
            continue
        S = cc[k]
        r = np.diff(np.log(cc[k - 24 * 14 : k + 1]))
        sigma = float(r.std() * math.sqrt(8760))
        ret7 = float(math.log(S / cc[k - 24 * 7]))
        volr = float(cv[k - 23 : k + 1].sum() / (cv[k - 24 * 7 + 1 : k + 1].sum() / 7 + 1e-9))
        kind, K = parse_question(m["question"])
        p_bar = barrier_prob(kind, S, K, sigma, horizon_days / 365) if kind else None
        day = datetime.fromtimestamp(end, timezone.utc).strftime("%Y-%m-%d")
        rows.append(dict(stale_h=(T - ts[i]) / 3600, market_id=m["market_id"], T=T, y=m["resolved_yes"], p_mkt=min(0.99, max(0.01, p_mkt)), mom1=mom1,
                         p_bar=p_bar, ret7=ret7, sigma=sigma, volr=volr, ltau=math.log(horizon_days),
                         cluster=f"{m['assets'][0]}|{day}", asset=m["assets"][0], kind=kind or "other", **flow_features(flow, m["market_id"], T)))
    return pd.DataFrame(rows).sort_values("T").reset_index(drop=True)


def brier(p, y):
    return (p - y) ** 2


def logloss(p, y):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def cluster_ci(df: pd.DataFrame, per_row: np.ndarray, n_boot=1000):
    """Mean and 95% CI of per_row, bootstrapping whole clusters."""
    g = pd.Series(per_row).groupby(df["cluster"].to_numpy()).agg(["sum", "count"])
    s, c = g["sum"].to_numpy(), g["count"].to_numpy()
    n = len(g)
    means = []
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        means.append(s[idx].sum() / c[idx].sum())
    return per_row.mean(), np.percentile(means, 2.5), np.percentile(means, 97.5), n


def report(df, horizon):
    n_all = len(df)
    cut = int(n_all * 0.6)
    train, test = df.iloc[:cut].copy(), df.iloc[cut:].copy()
    if df["stale_h"].max() > 6:
        print("\n  !! market prices up to %.0fh old are included: headline gains below can be pure staleness artefacts; trust only the 'FAIR TEST' bucket." % df["stale_h"].max())
    print(f"\n=== horizon {horizon:g}d before resolution: {n_all} decisions, {df['cluster'].nunique()} independent clusters "
          f"(train {len(train)}, test {len(test)} = clusters {test['cluster'].nunique()}) ===")
    print(f"    train {datetime.fromtimestamp(train['T'].min(), timezone.utc):%Y-%m-%d}..{datetime.fromtimestamp(train['T'].max(), timezone.utc):%Y-%m-%d}   "
          f"test {datetime.fromtimestamp(test['T'].min(), timezone.utc):%Y-%m-%d}..{datetime.fromtimestamp(test['T'].max(), timezone.utc):%Y-%m-%d}   YES rate test {test['y'].mean():.1%}")
    y = test["y"].to_numpy()
    base_b, base_l = brier(test["p_mkt"].to_numpy(), y), logloss(test["p_mkt"].to_numpy(), y)
    m, lo, hi, ncl = cluster_ci(test, base_b)
    print(f"  market price   Brier {m:.4f} [{lo:.4f},{hi:.4f}]   logloss {logloss(test['p_mkt'].to_numpy(), y).mean():.4f}")

    # barrier model on the parseable subset
    sub_tr, sub_te = train[train.p_bar.notna()], test[test.p_bar.notna()]
    if len(sub_te) > 30:
        ys = sub_te["y"].to_numpy()
        d_b = brier(sub_te["p_mkt"].to_numpy(), ys) - brier(sub_te["p_bar"].to_numpy(), ys)  # >0 => barrier better
        m, lo, hi, ncl = cluster_ci(sub_te, d_b)
        verdict = "BARRIER BETTER" if lo > 0 else "MARKET BETTER" if hi < 0 else "no significant difference"
        print(f"  barrier model  (n={len(sub_te)}, clusters={ncl}) Brier gain vs market {m:+.4f} [{lo:+.4f},{hi:+.4f}] -> {verdict}")

    # STALENESS GUARD: prices are daily points up to 36h old while spot is exact at T. A model can look good simply by
    # being fresher than the price it is compared to. Only the 0-6h bucket is a fair comparison.
    if len(sub_te):
        print("  barrier gain by age of the market price (only the freshest bucket is a fair test):")
        for lo, hi in ((0, 6), (6, 12), (12, 24), (24, 36)):
            b = sub_te[(sub_te.stale_h >= lo) & (sub_te.stale_h < hi)]
            if len(b) >= 80:
                yb = b["y"].to_numpy()
                m, lo_, hi_, ncl = cluster_ci(b, brier(b["p_mkt"].to_numpy(), yb) - brier(b["p_bar"].to_numpy(), yb))
                tag = "  <- FAIR TEST" if lo == 0 else ""
                print(f"    age {lo:2d}-{hi:2d}h: n={len(b):5d} clusters={ncl:4d} gain {m:+.4f} [{lo_:+.4f},{hi_:+.4f}]{tag}")

    # logistic recalibration + features, trained on train only
    feats = ["lp", "lb", "has_bar", "mom1", "ret7", "sigma", "volr", "ltau"]
    for d in (train, test):
        d["lp"] = logit(d["p_mkt"].to_numpy())
        d["has_bar"] = d["p_bar"].notna().astype(float)
        d["lb"] = logit(d["p_bar"].fillna(0.5).to_numpy())
    lr = LogisticRegression(C=0.5, max_iter=2000).fit(train[feats], train["y"])
    p_lr = lr.predict_proba(test[feats])[:, 1]
    d_lr = brier(test["p_mkt"].to_numpy(), y) - brier(p_lr, y)
    m, lo, hi, ncl = cluster_ci(test, d_lr)
    verdict = "MODEL BETTER" if lo > 0 else "MARKET BETTER" if hi < 0 else "no significant difference"
    print(f"  logistic (market+barrier+spot feats) Brier gain vs market {m:+.4f} [{lo:+.4f},{hi:+.4f}] (clusters={ncl}) -> {verdict}")

    # does the model's disagreement with the market predict outcomes? (realised - market price, by disagreement bucket)
    test["edge"] = p_lr - test["p_mkt"].to_numpy()
    for name, mask in (("edge > +5pp", test.edge > 0.05), ("edge < -5pp", test.edge < -0.05)):
        s = test[mask]
        if len(s) >= 30:
            realised = (s["y"] - s["p_mkt"]).to_numpy()  # per-share P&L of buying YES at the market mid
            if name.startswith("edge <"):
                realised = -realised  # buying NO
            m, lo, hi, ncl = cluster_ci(s, realised)
            print(f"  {name}: n={len(s)} clusters={ncl}  avg gross P&L per $1 share {m:+.4f} [{lo:+.4f},{hi:+.4f}]  (before spread/fees)")
        else:
            print(f"  {name}: only {len(s)} cases - too few to say anything")


def flow_report(df):
    """Does money flow add information beyond market price + barrier + spot? Same rows, same split, M1 vs M2."""
    fl = df[df.f_imb.notna()].copy() if "f_imb" in df else df.iloc[0:0]
    if len(fl) < 300:
        print(f"  flow features: only {len(fl)} decisions have trade data so far - skipped")
        return
    cut = int(len(fl) * 0.6)
    tr, te = fl.iloc[:cut].copy(), fl.iloc[cut:].copy()
    base = ["lp", "lb", "has_bar", "mom1", "ret7", "sigma", "volr", "ltau"]
    flowf = ["f_imb", "f_vol", "f_spike", "f_big", "f_n"]
    for d in (tr, te):
        d["lp"] = logit(d["p_mkt"].to_numpy())
        d["has_bar"] = d["p_bar"].notna().astype(float)
        d["lb"] = logit(d["p_bar"].fillna(0.5).to_numpy())
    y = te["y"].to_numpy()
    p1 = LogisticRegression(C=0.5, max_iter=3000).fit(tr[base], tr["y"]).predict_proba(te[base])[:, 1]
    p2 = LogisticRegression(C=0.5, max_iter=3000).fit(tr[base + flowf], tr["y"]).predict_proba(te[base + flowf])[:, 1]
    print(f"  FLOW subset: {len(fl)} decisions with trades (train {len(tr)}, test {len(te)}, test clusters {te['cluster'].nunique()})")
    for name, a_, b_ in (("M1 market+barrier+spot vs market", te["p_mkt"].to_numpy(), p1), ("M2 + money-flow vs market", te["p_mkt"].to_numpy(), p2), ("M2 + money-flow vs M1 (does flow add anything?)", p1, p2)):
        m, lo, hi, ncl = cluster_ci(te, brier(a_, y) - brier(b_, y))
        v = "BETTER" if lo > 0 else "WORSE" if hi < 0 else "no significant difference"
        print(f"    {name:52s} Brier gain {m:+.5f} [{lo:+.5f},{hi:+.5f}] -> {v}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--horizons", default="1,3,7")
    ap.add_argument("--max-age-h", type=float, default=36.0, help="max age of the market price at decision time (use 3 with hourly prices)")
    a = ap.parse_args()
    data = Path(a.data)
    markets, prices, candles, flow = load(data)
    print(f"{len(markets)} resolved markets, {len(prices)} with price history, spot candles for {sorted(candles)}")
    for h in [float(x) for x in a.horizons.split(",")]:
        df = build(markets, prices, candles, flow, h, a.max_age_h)
        if len(df) < 200:
            print(f"\nhorizon {h}d: only {len(df)} usable decisions - skipped")
            continue
        report(df, h)
        flow_report(df)


if __name__ == "__main__":
    sys.exit(main())
