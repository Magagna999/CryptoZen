"""Is the Polymarket price calibrated? Realised frequency vs price by bucket, using only data already downloaded.   python -m scripts.evaluate_calibration"""
import bisect, csv, json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.marketdata.question import market_kind
from scripts.evaluate import cluster_ci

DATA = Path(__file__).resolve().parents[2] / "data"
ms = {m["market_id"]: m for m in map(json.loads, open(str(DATA / "polymarket_resolved.jsonl"))) if m.get("end_date") and m["volume"] >= 20000}
px = defaultdict(lambda: ([], []))
for r in csv.DictReader(open(str(DATA / "polymarket_prices_hourly.csv"))):
    if r["market_id"] in ms:
        t, p = px[r["market_id"]]; t.append(int(r["t"])); p.append(float(r["p"]))
rows = []
for mid, (ts, ps) in px.items():
    m = ms[mid]; end = datetime.fromisoformat(m["end_date"]).timestamp()
    for h in (1, 3):
        T = end - h * 86400; i = bisect.bisect_right(ts, T) - 1
        if i < 0 or T - ts[i] > 3 * 3600 or abs(ps[i] - 0.5) < 1e-9:   # fresh price; drop empty-book placeholders
            continue
        rows.append(dict(kind=market_kind(m), h=h, p=ps[i], y=m["resolved_yes"], cluster=f"{m['event_title']}|{m['end_date'][:10]}"))
d = pd.DataFrame(rows)
print(f"{len(d)} observations, {d.cluster.nunique()} clusters; by kind:", d.kind.value_counts().to_dict())
COST = 0.02   # assumed round-trip friction per share: 1c half-spread + ~1c taker fee (conservative placeholder, NOT measured)
bins = [0, .05, .15, .35, .65, .85, .95, 1.0001]
for kind in ("price", "event", "updown"):
    s = d[d.kind == kind]
    if len(s) < 200: print(f"\n[{kind}] only {len(s)} observations - skipped"); continue
    print(f"\n[{kind}]  n={len(s)} clusters={s.cluster.nunique()}   (EV per $1 share at the mid; positive = that side makes money BEFORE costs; cost assumption {COST:.0%})")
    print("   price bucket |    n | avg price | realised YES |  buy-YES EV [95% CI]   |  buy-NO EV [95% CI]")
    s = s.assign(b=pd.cut(s.p, bins, right=False))
    for b, g in s.groupby("b", observed=True):
        if len(g) < 60: continue
        ev_yes = (g.y - g.p).to_numpy(); ev_no = (g.p - g.y).to_numpy()
        my, ly, uy, _ = cluster_ci(g, ev_yes); mn, ln, un, _ = cluster_ci(g, ev_no)
        flag = lambda lo, m: " <-- beats cost" if lo > COST else ""
        print(f"   {str(b):13s}| {len(g):4d} |   {g.p.mean():.3f}   |    {g.y.mean():.3f}     | {my:+.3f} [{ly:+.3f},{uy:+.3f}]{flag(ly,my):15s}| {mn:+.3f} [{ln:+.3f},{un:+.3f}]{flag(ln,mn)}")
