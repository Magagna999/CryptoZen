"""Technical check of the news backfill WITHOUT any LLM call:  python -m scripts.backtest_news_coverage [--n 40]

For resolved EVENT markets created after the forecaster's knowledge cut-off, ask the news providers for headlines published BEFORE a
forecast moment (3 days before the market closed) and report how many markets have any relevant headline. It says whether a point-in-time
news backtest is feasible; it says nothing about whether news improves forecasts (that needs the LLM A/B in Analytics).
"""
import argparse
import asyncio
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.marketdata.news import NewsClient  # noqa: E402
from app.marketdata.question import market_kind  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "data" / "polymarket_resolved.jsonl"


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T")).astimezone().astimezone(tz=__import__("datetime").timezone.utc)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--cutoff", default="2026-06-01", help="markets created on/after this date (model knowledge cut-off)")
    ap.add_argument("--providers", default="google")
    ap.add_argument("--lookback", type=int, default=7)
    a = ap.parse_args()
    ms = [m for m in map(json.loads, DATA.open()) if (m.get("start_date") or "") >= a.cutoff and m.get("closed_time")
          and market_kind({"question": m["question"], "event_title": m.get("event_title"), "assets": m.get("assets")}) == "event"]
    by_event = {}
    for m in ms:  # one market per event: ladders of the same event are not independent samples
        by_event.setdefault(m["event_title"], m)
    pool = [m for m in by_event.values() if ts(m["closed_time"]) - ts(m["start_date"]) >= timedelta(days=4)]
    random.Random(1).shuffle(pool)
    pool = pool[: a.n]
    print(f"{len(ms)} event markets created >= {a.cutoff} | {len(by_event)} distinct events | {len(pool)} sampled (open >= 4 days)")
    c, hit, leaks, rows = NewsClient(), 0, 0, []
    for m in pool:
        as_of = ts(m["closed_time"]) - timedelta(days=3)
        items, errs = await c.fetch(m, a.providers.split(","), a.lookback, 8, as_of)
        leaks += sum(i.published_at > as_of for i in items)
        hit += bool(items)
        rows.append((bool(items), len(items), m["question"][:60], errs[:1]))
    for r in rows[:15]:
        print(f"  {'OK ' if r[0] else '-- '} {r[1]} | {r[2]} {r[3] or ''}")
    print(f"\nmarkets with >=1 relevant headline before the forecast moment: {hit}/{len(pool)} ({hit / max(len(pool), 1):.0%});  headlines from the future: {leaks} (must be 0)")
    await c.aclose()


if __name__ == "__main__":
    asyncio.run(main())
