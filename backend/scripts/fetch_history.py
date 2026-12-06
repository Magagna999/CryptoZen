"""Download real historical data for model evaluation/training. Nothing is synthesised.

    python -m scripts.fetch_history            # everything
    python -m scripts.fetch_history --skip-prices   # only the resolved-market list + candles

Writes to <repo>/data/ and a provenance file data/SOURCES.md.
  polymarket_resolved.jsonl   one resolved binary crypto market per line (Gamma API /events/keyset?closed=true)
  polymarket_prices.csv       market_id,t,p   daily YES-token price history (CLOB /prices-history, fidelity=1440)
  candles_1h_<SYMBOL>.csv     open_time_utc,open,high,low,close,volume   (Binance public market-data mirror)
"""
import argparse
import asyncio
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.polymarket.http import ApiClient  # noqa: E402
from app.polymarket.models import Market, _dt  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "data"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT"]
now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")  # noqa: E731


async def resolved_markets(min_volume: float, max_pages: int) -> list[dict]:
    http = ApiClient("https://gamma-api.polymarket.com", timeout=60)
    out, cur, seen = [], None, set()
    for page in range(max_pages):
        q = {"limit": 100, "tag_slug": "crypto", "closed": "true", "order": "volume", "ascending": "false"}
        if cur:
            q["after_cursor"] = cur
        d = await http.get("/events/keyset", q)
        for ev in d.get("events") or []:
            for raw in ev.get("markets") or []:
                m = Market.from_gamma(raw, ev)
                # only markets that truly settled to a single outcome
                if not m or not m.closed or m.resolved_yes is None or m.id in seen or m.volume < min_volume:
                    continue
                if raw.get("umaResolutionStatus") not in ("resolved", None):
                    continue
                seen.add(m.id)
                out.append({
                    "market_id": m.id, "condition_id": m.condition_id, "question": m.question, "event_title": m.event_title,
                    "tags": m.tags, "assets": m.assets, "yes_label": m.yes_label, "no_label": m.no_label,
                    "yes_token_id": m.yes_token_id, "no_token_id": m.no_token_id, "resolved_yes": m.resolved_yes,
                    "start_date": (_dt(raw.get("startDate")) or "") and _dt(raw.get("startDate")).isoformat(),
                    "end_date": m.end_date.isoformat() if m.end_date else None,
                    "closed_time": raw.get("closedTime"), "volume": m.volume, "liquidity": m.liquidity,
                    "description": m.description[:1500],
                })
        cur = d.get("next_cursor")
        print(f"  page {page + 1}: {len(out)} resolved markets so far", flush=True)
        if not cur:
            break
    await http.aclose()
    return out


async def price_histories(markets: list[dict], path: Path):
    http = ApiClient("https://clob.polymarket.com", timeout=60, concurrency=6)
    rows, empty = 0, 0
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["market_id", "t", "p"])

        async def one(m):
            nonlocal rows, empty
            try:
                h = (await http.get("/prices-history", {"market": m["yes_token_id"], "interval": "max", "fidelity": 1440})).get("history") or []
            except Exception as e:
                print("  skip", m["market_id"], str(e)[:80])
                return
            if not h:
                empty += 1
            for pt in h:
                w.writerow([m["market_id"], pt["t"], pt["p"]])
            rows += len(h)

        for i in range(0, len(markets), 60):
            await asyncio.gather(*(one(m) for m in markets[i : i + 60]))
            print(f"  prices: {min(i + 60, len(markets))}/{len(markets)} markets, {rows} points", flush=True)
    await http.aclose()
    return rows, empty


async def candles(symbol: str, start_ms: int) -> int:
    http = ApiClient("https://data-api.binance.vision", timeout=30)
    n, t = 0, start_ms
    with (DATA / f"candles_1h_{symbol}.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time_utc", "open", "high", "low", "close", "volume"])
        while True:
            k = await http.get("/api/v3/klines", {"symbol": symbol, "interval": "1h", "limit": 1000, "startTime": t})
            if not k:
                break
            for r in k:
                w.writerow([datetime.fromtimestamp(r[0] / 1000, timezone.utc).isoformat(), r[1], r[2], r[3], r[4], r[5]])
            n += len(k)
            t = k[-1][0] + 3600_000
            if len(k) < 1000:
                break
    await http.aclose()
    return n


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-prices", action="store_true")
    ap.add_argument("--min-volume", type=float, default=5000)
    ap.add_argument("--max-pages", type=int, default=80)
    ap.add_argument("--since", default="2023-01-01")
    ap.add_argument("--reuse", action="store_true", help="reuse data/polymarket_resolved.jsonl instead of re-downloading it")
    ap.add_argument("--price-min-days", type=float, default=3, help="only fetch price history for markets open at least this long")
    ap.add_argument("--price-min-volume", type=float, default=20000)
    a = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    f_res = DATA / "polymarket_resolved.jsonl"
    if a.reuse and f_res.exists():
        ms = [json.loads(l) for l in f_res.open()]
        print(f"Reusing {len(ms)} resolved markets from disk")
    else:
        print("Resolved Polymarket crypto markets…")
        ms = await resolved_markets(a.min_volume, a.max_pages)
        with f_res.open("w") as f:
            for m in ms:
                f.write(json.dumps(m) + "\n")
    notes = [f"- `polymarket_resolved.jsonl`: {len(ms)} resolved binary crypto markets, min volume ${a.min_volume:,.0f}. Source: `GET https://gamma-api.polymarket.com/events/keyset?tag_slug=crypto&closed=true` (public, no auth). Downloaded {now()}."]
    if not a.skip_prices:
        def days(m):
            try:
                return (datetime.fromisoformat(m["end_date"]) - datetime.fromisoformat(m["start_date"])).total_seconds() / 86400
            except Exception:
                return 0
        sel = [m for m in ms if days(m) >= a.price_min_days and m["volume"] >= a.price_min_volume]
        print(f"Price histories for {len(sel)} markets (>= {a.price_min_days}d long, volume >= ${a.price_min_volume:,.0f})…")
        rows, empty = await price_histories(sel, DATA / "polymarket_prices.csv")
        notes.append(f"- `polymarket_prices.csv`: {rows} daily YES-token price points for {len(sel)} markets lasting >= {a.price_min_days}d with volume >= ${a.price_min_volume:,.0f}; {empty} returned no history. Source: `GET https://clob.polymarket.com/prices-history?interval=max&fidelity=1440`. Downloaded {now()}.")
    print("Candles…")
    start = int(datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc).timestamp() * 1000)
    for s in SYMBOLS:
        n = await candles(s, start)
        print(f"  {s}: {n} candles")
        notes.append(f"- `candles_1h_{s}.csv`: {n} hourly candles since {a.since}. Source: `GET https://data-api.binance.vision/api/v3/klines` (Binance public market-data mirror). Downloaded {now()}.")
    (DATA / "SOURCES.md").write_text("# Data provenance\nAll files were downloaded by `backend/scripts/fetch_history.py` from the public APIs below; nothing is generated or hand-typed.\n\n" + "\n".join(notes) + "\n")
    print("done")


if __name__ == "__main__":
    asyncio.run(main())
