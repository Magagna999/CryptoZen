"""Download real historical data for model evaluation/training. Nothing is synthesised.

    python -m scripts.fetch_history            # full download (rescans every closed crypto market)
    python -m scripts.fetch_history --update   # incremental: only new markets' prices + new candles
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
    """All closed+settled binary crypto markets via GET /markets/keyset?tag_id=21&closed=true.

    Listing directly (not via events) also catches markets that settled inside still-open events.
    A full rescan is cheap (~100 markets per 0.2s), which makes incremental updates trivially correct:
    ids are creation-ordered but markets close at different times, so we never stop at 'last seen id'.
    """
    http = ApiClient("https://gamma-api.polymarket.com", timeout=60)
    out, cur, seen, scanned = [], None, set(), 0
    for page in range(max_pages):
        q = {"limit": 100, "tag_id": 21, "closed": "true", "order": "id", "ascending": "false", "include_tag": "true"}
        if cur:
            q["after_cursor"] = cur
        d = await http.get("/markets/keyset", q)
        rows = d.get("markets") or []
        scanned += len(rows)
        for raw in rows:
            m = Market.from_gamma(raw)
            if not m or not m.closed or m.resolved_yes is None or m.id in seen or m.volume < min_volume:
                continue
            if raw.get("umaResolutionStatus") not in ("resolved", None):
                continue
            seen.add(m.id)
            ev = (raw.get("events") or [{}])[0]
            out.append({
                "market_id": m.id, "condition_id": m.condition_id, "question": m.question, "event_title": ev.get("title"),
                "tags": m.tags, "assets": m.assets, "yes_label": m.yes_label, "no_label": m.no_label,
                "yes_token_id": m.yes_token_id, "no_token_id": m.no_token_id, "resolved_yes": m.resolved_yes,
                "start_date": _dt(raw.get("startDate")).isoformat() if _dt(raw.get("startDate")) else None,
                "end_date": m.end_date.isoformat() if m.end_date else None,
                "closed_time": raw.get("closedTime"), "volume": m.volume, "liquidity": m.liquidity,
                "description": m.description[:1500],
            })
        cur = d.get("next_cursor")
        if page % 25 == 0:
            print(f"  scanned {scanned} closed markets, kept {len(out)}", flush=True)
        if not cur:
            break
    print(f"  scan complete: {scanned} closed markets, kept {len(out)} resolved binary (volume >= ${min_volume:,.0f})", flush=True)
    await http.aclose()
    return out


async def resolved_markets_via_events(min_volume: float, max_pages: int) -> list[dict]:
    """Second source: closed Crypto-tagged EVENTS (GET /events/keyset?tag_slug=crypto&closed=true), most-traded first.

    The two listings overlap by only a few percent (verified), so neither alone is complete: we take the union.
    """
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
                if not m or not m.closed or m.resolved_yes is None or m.id in seen or m.volume < min_volume:
                    continue
                if raw.get("umaResolutionStatus") not in ("resolved", None):
                    continue
                seen.add(m.id)
                sd = _dt(raw.get("startDate"))
                out.append({
                    "market_id": m.id, "condition_id": m.condition_id, "question": m.question, "event_title": m.event_title,
                    "tags": m.tags, "assets": m.assets, "yes_label": m.yes_label, "no_label": m.no_label,
                    "yes_token_id": m.yes_token_id, "no_token_id": m.no_token_id, "resolved_yes": m.resolved_yes,
                    "start_date": sd.isoformat() if sd else None, "end_date": m.end_date.isoformat() if m.end_date else None,
                    "closed_time": raw.get("closedTime"), "volume": m.volume, "liquidity": m.liquidity,
                    "description": m.description[:1500],
                })
        cur = d.get("next_cursor")
        if page % 20 == 0:
            print(f"  events page {page + 1}: {len(out)} markets", flush=True)
        if not cur:
            break
    print(f"  events scan complete: {len(out)} markets", flush=True)
    await http.aclose()
    return out


async def hourly_prices(markets: list[dict], path: Path, window_days: float = 9.0):
    """Hourly YES-token prices for the last `window_days` before the scheduled end, via windowed queries.

    Verified: interval=max&fidelity=60 returns EMPTY for closed markets, but startTs/endTs + fidelity=60 works
    (the endpoint caps a response at ~400 points, so keep windows <= ~16 days at fidelity 60).
    """
    http = ApiClient("https://clob.polymarket.com", timeout=60, concurrency=6)
    done = set()
    if path.exists():
        done = {r["market_id"] for r in csv.DictReader(path.open())}
    empty_p = path.with_name(path.stem + "_empty.txt")  # markets the API has no hourly window for: do not re-ask every run
    empty = set(empty_p.read_text().split()) if empty_p.exists() else set()
    todo = [m for m in markets if m["market_id"] not in done and m["market_id"] not in empty]
    print(f"  hourly: {len(done)} markets on disk, {len(empty)} known empty; fetching {len(todo)}", flush=True)
    new_file = not path.exists()
    rows = 0
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["market_id", "t", "p"])

        async def one(m):
            nonlocal rows
            end = int(datetime.fromisoformat(m["end_date"]).timestamp())
            try:
                h = (await http.get("/prices-history", {"market": m["yes_token_id"], "startTs": int(end - window_days * 86400), "endTs": end, "fidelity": 60})).get("history") or []
            except Exception as e:
                print("  skip", m["market_id"], str(e)[:80])
                return
            for pt in h:
                w.writerow([m["market_id"], pt["t"], pt["p"]])
            if not h:
                empty.add(m["market_id"])
            rows += len(h)

        for i in range(0, len(todo), 60):
            await asyncio.gather(*(one(m) for m in todo[i : i + 60]))
            if (i // 60) % 20 == 0:
                print(f"  hourly: {min(i + 60, len(todo))}/{len(todo)} markets, {rows} points", flush=True)
    empty_p.write_text("\n".join(sorted(empty)))
    await http.aclose()
    return rows


async def price_histories(markets: list[dict], path: Path, append: bool = False):
    http = ApiClient("https://clob.polymarket.com", timeout=60, concurrency=6)
    rows, empty = 0, 0
    done = set()
    if path.exists():
        done = {r["market_id"] for r in csv.DictReader(path.open())}
        markets = [m for m in markets if m["market_id"] not in done]
        print(f"  {len(done)} markets already have prices on disk; fetching {len(markets)} more", flush=True)
    new_file = not path.exists()
    with path.open("w" if new_file else "a", newline="") as f:
        w = csv.writer(f)
        if new_file:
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


def last_candle_ms(path: Path) -> int | None:
    if not path.exists():
        return None
    last = None
    for last in csv.reader(path.open()):
        pass
    try:
        return int(datetime.fromisoformat(last[0]).timestamp() * 1000)
    except Exception:
        return None


async def candles(symbol: str, start_ms: int, append: bool = False) -> int:
    http = ApiClient("https://data-api.binance.vision", timeout=30)
    path = DATA / f"candles_1h_{symbol}.csv"
    last = last_candle_ms(path) if append else None
    if last:  # only candles after the last one on disk (the still-forming current candle is dropped below)
        start_ms = last + 3600_000
    n, t = 0, start_ms
    with path.open("a" if last else "w", newline="") as f:
        w = csv.writer(f)
        if not last:
            w.writerow(["open_time_utc", "open", "high", "low", "close", "volume"])
        while True:
            k = await http.get("/api/v3/klines", {"symbol": symbol, "interval": "1h", "limit": 1000, "startTime": t})
            if not k:
                break
            raw_n = len(k)
            k = [r for r in k if r[6] < datetime.now(timezone.utc).timestamp() * 1000]  # closed candles only
            if not k:  # only the still-forming candle was returned: we are up to date
                break
            for r in k:
                w.writerow([datetime.fromtimestamp(r[0] / 1000, timezone.utc).isoformat(), r[1], r[2], r[3], r[4], r[5]])
            n += len(k)
            t = k[-1][0] + 3600_000
            if raw_n < 1000:
                break
    await http.aclose()
    return n


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-prices", action="store_true")
    ap.add_argument("--hourly", action="store_true", help="also fetch hourly prices for the last 9 days before each market's end")
    ap.add_argument("--min-volume", type=float, default=5000)
    ap.add_argument("--max-pages", type=int, default=5000)
    ap.add_argument("--max-events-pages", type=int, default=600)
    ap.add_argument("--since", default="2023-01-01")
    ap.add_argument("--update", action="store_true", help="incremental: rescan the market list, fetch prices only for NEW markets, append new candles")
    ap.add_argument("--reuse", action="store_true", help="reuse data/polymarket_resolved.jsonl instead of re-downloading it")
    ap.add_argument("--price-min-days", type=float, default=3, help="only fetch price history for markets open at least this long")
    ap.add_argument("--price-min-volume", type=float, default=20000)
    a = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    f_res = DATA / "polymarket_resolved.jsonl"
    known = {}
    if f_res.exists() and (a.update or a.reuse):
        known = {m["market_id"]: m for m in map(json.loads, f_res.open())}
    if a.reuse and known:
        ms, new = list(known.values()), []
        print(f"Reusing {len(ms)} resolved markets from disk")
    else:
        print("Resolved Polymarket crypto markets (source 1: markets listing)…")
        scanned = await resolved_markets(a.min_volume, a.max_pages)
        print("Resolved Polymarket crypto markets (source 2: events listing)…")
        scanned += await resolved_markets_via_events(a.min_volume, a.max_events_pages)
        new = [m for m in scanned if m["market_id"] not in known]
        merged = {**{m["market_id"]: m for m in scanned}, **known}  # keep earlier records untouched
        ms = list(merged.values())
        with f_res.open("w") as f:
            for m in ms:
                f.write(json.dumps(m) + "\n")
        print(f"  {len(new)} new markets (total {len(ms)})")
    notes = [f"- `polymarket_resolved.jsonl`: {len(ms)} resolved binary crypto markets (volume >= ${a.min_volume:,.0f}). Sources (union, de-duplicated by market id): `GET https://gamma-api.polymarket.com/markets/keyset?tag_id=21&closed=true` and `GET .../events/keyset?tag_slug=crypto&closed=true` (public, no auth). Last update {now()}."]

    def days(m):
        try:
            return (datetime.fromisoformat(m["end_date"]) - datetime.fromisoformat(m["start_date"])).total_seconds() / 86400
        except Exception:
            return 0

    if not a.skip_prices:
        pool = ms  # price_histories skips markets whose prices are already on disk
        sel = [m for m in pool if days(m) >= a.price_min_days and m["volume"] >= a.price_min_volume]
        print(f"Price histories for {len(sel)} markets (>= {a.price_min_days}d long, volume >= ${a.price_min_volume:,.0f})…")
        rows, empty = await price_histories(sel, DATA / "polymarket_prices.csv", append=a.update)
        notes.append(f"- `polymarket_prices.csv`: daily YES-token price history for markets lasting >= {a.price_min_days}d with volume >= ${a.price_min_volume:,.0f} (this run added {rows} points for {len(sel)} markets, {empty} returned no history). Source: `GET https://clob.polymarket.com/prices-history?interval=max&fidelity=1440`. Last update {now()}.")
    if a.hourly:
        selh = [m for m in ms if days(m) >= a.price_min_days and m["volume"] >= a.price_min_volume and m.get("end_date")]
        print(f"Hourly price windows for {len(selh)} markets…")
        rows = await hourly_prices(selh, DATA / "polymarket_prices_hourly.csv")
        notes.append(f"- `polymarket_prices_hourly.csv`: hourly YES-token prices for the last 9 days before the scheduled end (this run added {rows} points). Source: `GET https://clob.polymarket.com/prices-history?startTs=&endTs=&fidelity=60`. Last update {now()}.")
    print("Candles…")
    start = int(datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc).timestamp() * 1000)
    for sym in SYMBOLS:
        n = await candles(sym, start, append=a.update)
        print(f"  {sym}: +{n} candles")
        notes.append(f"- `candles_1h_{sym}.csv`: hourly candles since {a.since}. Source: `GET https://data-api.binance.vision/api/v3/klines` (Binance public market-data mirror). Last update {now()}.")
    (DATA / "SOURCES.md").write_text("# Data provenance\nAll files were downloaded by `backend/scripts/fetch_history.py` from the public APIs below; nothing is generated or hand-typed.\n\n" + "\n".join(notes) + "\n")
    print("done")


if __name__ == "__main__":
    asyncio.run(main())
