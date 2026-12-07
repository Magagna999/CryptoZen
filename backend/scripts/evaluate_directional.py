"""Stress test of the one apparent pattern (buy NO on mid-priced threshold markets): by type/horizon/time and, decisively, vs the underlying's own direction.   python -m scripts.evaluate_directional"""
import bisect, csv, json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.marketdata.question import market_kind, parse_question
from scripts.evaluate import cluster_ci

DATA = Path(__file__).resolve().parents[2] / "data"
ms = {m["market_id"]: m for m in map(json.loads, open(str(DATA / "polymarket_resolved.jsonl"))) if m.get("end_date") and m["volume"] >= 20000}
px = defaultdict(lambda: ([], []))
for r in csv.DictReader(open(str(DATA / "polymarket_prices_hourly.csv"))):
    if r["market_id"] in ms:
        t, p = px[r["market_id"]]; t.append(int(r["t"])); p.append(float(r["p"]))
rows = []
for mid, (ts, ps) in px.items():
    m = ms[mid]
    if market_kind(m) != "price": continue
    end = datetime.fromisoformat(m["end_date"]).timestamp(); k, _ = parse_question(m["question"])
    sub = k or ("between" if "between" in m["question"].lower() else "other")
    for h in (1, 3):
        T = end - h * 86400; i = bisect.bisect_right(ts, T) - 1
        if i < 0 or T - ts[i] > 3 * 3600 or abs(ps[i] - .5) < 1e-9: continue
        rows.append(dict(sub=sub, h=h, p=ps[i], y=m["resolved_yes"], end=end, asset=m["assets"][0] if m["assets"] else "?",
                         cluster=f"{m['event_title']}|{m['end_date'][:10]}", month=datetime.fromtimestamp(end, timezone.utc).strftime("%Y-%m")))
d = pd.DataFrame(rows)
mid = d[(d.p >= .35) & (d.p < .85)].copy()
mid["no_ev"] = mid.p - mid.y   # EV of BUY NO at the mid, per $1 share, before costs
def show(name, g, minn=80):
    if len(g) < minn: print(f"  {name:28s} n={len(g):5d} - too few"); return
    m, lo, hi, n = cluster_ci(g, g.no_ev.to_numpy()); print(f"  {name:28s} n={len(g):5d} clusters={n:4d}  avg price {g.p.mean():.3f} realised {g.y.mean():.3f}  buy-NO EV {m:+.4f} [{lo:+.3f},{hi:+.3f}]")
print(f"Price markets with a fresh price in [0.35,0.85): n={len(mid)} clusters={mid.cluster.nunique()}")
show("ALL", mid)
print("\nby market type:");   [show(k, g) for k, g in mid.groupby("sub")]
print("\nby horizon:");       [show(f"{k}d before end", g) for k, g in mid.groupby("h")]
print("\nby asset:");         [show(k, g) for k, g in mid.groupby("asset")]
print("\nby time (is it stable, or a quirk of one period?):")
mid["half"] = np.where(mid.end <= mid.end.median(), "FIRST half", "SECOND half")
for k, g in mid.groupby("half"): show(f"{k} ({datetime.fromtimestamp(g.end.min(),timezone.utc):%Y-%m} .. {datetime.fromtimestamp(g.end.max(),timezone.utc):%Y-%m})", g)
mid["year"] = pd.to_datetime(mid.end, unit="s").dt.year
for k, g in mid.groupby("year"): show(f"year {k}", g)
print("\nby quarter (last 8):")
mid["q"] = pd.to_datetime(mid.end, unit="s").dt.to_period("Q").astype(str)
for k, g in list(mid.groupby("q"))[-8:]: show(k, g, 60)
# honest out-of-sample test: rule fixed on the first half, evaluated on the second, with explicit costs
tr, te = mid[mid.half == "FIRST half"], mid[mid.half == "SECOND half"]
print(f"\nOUT-OF-SAMPLE: rule 'buy NO when 0.35<=p<0.85' decided on the first half (EV {tr.no_ev.mean():+.4f}), tested on the second half:")
for cost in (0.0, 0.01, 0.02, 0.03, 0.05):
    m, lo, hi, n = cluster_ci(te, (te.no_ev - cost).to_numpy()); print(f"  assumed cost {cost:.0%}/share -> net EV {m:+.4f} [{lo:+.4f},{hi:+.4f}]  ({n} clusters)")

# ------------------------------------------------------------------ is it a pricing error, or just a bet that crypto falls?
print("\n" + "=" * 100 + "\nDIRECTIONAL CHECK: monthly buy-NO EV vs what the underlying actually did that month")

c = pd.read_csv(str(DATA / "candles_1h_BTCUSDT.csv"), parse_dates=["open_time_utc"])
c["m"] = c.open_time_utc.dt.strftime("%Y-%m")
mret = c.groupby("m").agg(o=("open", "first"), cl=("close", "last")); mret["ret"] = mret.cl / mret.o - 1
ab = mid[mid["sub"] == "above"].copy(); ab["m"] = pd.to_datetime(ab.end, unit="s").dt.strftime("%Y-%m")
mon = ab.groupby("m").agg(n=("no_ev", "size"), ev=("no_ev", "mean"), realised=("y", "mean"), price=("p", "mean")).join(mret[["ret"]])
mon = mon[mon.n >= 25]
print(mon.assign(ev=lambda x: x.ev.map("{:+.3f}".format), ret=lambda x: (x.ret * 100).map("{:+.1f}%".format), price=lambda x: x.price.round(3), realised=lambda x: x.realised.round(3)).to_string())
mm = mon.copy(); mm["evf"] = mon.ev.astype(float); 
print(f"\nmonths with positive buy-NO EV: {(mon.ev > 0).sum()} of {len(mon)}")
print(f"correlation(monthly buy-NO EV, BTC monthly return) = {np.corrcoef(mon.ev, mon.ret)[0,1]:+.2f}   (strongly negative = it is a bet that crypto falls)")
# block bootstrap by MONTH (consecutive days share the same price path, so day-level clusters overstate independence)
rng = np.random.default_rng(1); ev = mon.ev.to_numpy(); w = mon.n.to_numpy()
bs = [np.average(ev[i], weights=w[i]) for i in (rng.integers(0, len(ev), len(ev)) for _ in range(5000))]
print(f"month-block bootstrap of the average buy-NO EV: {np.average(ev, weights=w):+.4f}  95% CI [{np.percentile(bs,2.5):+.4f}, {np.percentile(bs,97.5):+.4f}]  ({len(ev)} months)")

# ------------------------------------------------------------------ what is left once the market direction is removed?
x = mon.ret.to_numpy(); y_ = mon.ev.to_numpy(); w = mon.n.to_numpy().astype(float)
def fit(ix):
    b, a = np.polyfit(x[ix], y_[ix], 1, w=np.sqrt(w[ix])); return a, b
a, b = fit(np.arange(len(x)))
bs_a = [fit(rng.integers(0, len(x), len(x)))[0] for _ in range(5000)]
print(f"\nregression  buy-NO EV = a + b * BTC_monthly_return   ->  a (EV if BTC is flat) = {a:+.4f}  95% CI [{np.percentile(bs_a,2.5):+.4f}, {np.percentile(bs_a,97.5):+.4f}]   slope b = {b:+.3f}")
print(f"  i.e. each +10% BTC month costs about {abs(b)*0.10*100:.1f}c per NO share; the rest, 'a', is the direction-free part (BEFORE spread+fees).")
flat = mon[(mon.ret.abs() < 0.07)]
print(f"months where BTC moved less than 7%: {len(flat)}  -> weighted average EV {np.average(flat.ev, weights=flat.n):+.4f}")
