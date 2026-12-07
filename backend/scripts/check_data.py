"""Integrity checks on data/ before it is used for evaluation or training.   python -m scripts.check_data"""
import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"
problems: list[str] = []


def bad(msg):
    problems.append(msg)
    print("  ✗", msg)


def ok(msg):
    print("  ✓", msg)


print("polymarket_resolved.jsonl")
ms = [json.loads(l) for l in (DATA / "polymarket_resolved.jsonl").open()]
ids = Counter(m["market_id"] for m in ms)
(bad(f"{sum(1 for v in ids.values() if v > 1)} duplicate market ids") if any(v > 1 for v in ids.values()) else ok(f"{len(ms)} markets, no duplicate ids"))
now = datetime.now(timezone.utc)
fut = [m for m in ms if m["end_date"] and datetime.fromisoformat(m["end_date"]) > now and m["closed_time"] and datetime.fromisoformat(m["closed_time"].replace(" ", "T") + ("+00:00" if "+" not in m["closed_time"] else "")) < now]
print(f"  i  {len(fut)} markets were closed/resolved EARLY (end_date in the future) — expected for 'by <date>' markets")
assert all(m["resolved_yes"] in (0, 1) for m in ms) or bad("non-binary resolved_yes")
ok(f"YES base rate {sum(m['resolved_yes'] for m in ms) / len(ms):.1%}")
no_tok = [m for m in ms if not m["yes_token_id"] or m["yes_token_id"] == m["no_token_id"]]
(bad(f"{len(no_tok)} markets with missing/identical token ids") if no_tok else ok("YES/NO token ids present and distinct"))

print("polymarket_prices.csv")
p = DATA / "polymarket_prices.csv"
if p.exists():
    rows, bad_p, per, last_t = 0, 0, Counter(), {}
    dup = 0
    for r in csv.DictReader(p.open()):
        rows += 1
        t, pr = int(r["t"]), float(r["p"])
        if not 0 <= pr <= 1 or t < 1.5e9 or t > now.timestamp() + 86400:
            bad_p += 1
        if last_t.get(r["market_id"]) == t:
            dup += 1
        last_t[r["market_id"]] = t
        per[r["market_id"]] += 1
    (bad(f"{bad_p} invalid price/timestamp rows") if bad_p else ok(f"{rows} price points over {len(per)} markets, all in [0,1] with sane timestamps"))
    (bad(f"{dup} duplicate timestamps") if dup else ok("no duplicate timestamps"))
    known = {m["market_id"] for m in ms}
    (bad("price rows for unknown markets") if set(per) - known else ok("every price series belongs to a known market"))

print("candles")
for f in sorted(DATA.glob("candles_1h_*.csv")):
    prev, n, gaps, badv = None, 0, 0, 0
    for r in csv.DictReader(f.open()):
        t = datetime.fromisoformat(r["open_time_utc"])
        o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
        if not (l <= min(o, c) and h >= max(o, c) and l > 0):
            badv += 1
        if prev and (t - prev).total_seconds() != 3600:
            gaps += 1
        prev, n = t, n + 1
    first = next(csv.DictReader(f.open()))["open_time_utc"][:10]
    (bad if badv else ok)(f"{f.name}: {n} candles {first} → {prev.date()}, {gaps} gaps, {badv} invalid OHLC")
print("\nPROBLEMS FOUND" if problems else "\nALL CHECKS PASSED")
sys.exit(1 if problems else 0)
