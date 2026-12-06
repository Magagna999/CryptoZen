"""Historical public trades (money flow) for resolved markets, from the Data API v2.   python -m scripts.fetch_trades

GET https://data-api.polymarket.com/v2/trades?condition=<conditionId>&limit=100&cursor=...  (newest first, no auth).
Per market we keep only trades in the last `--days` before the scheduled end (that is all the flow features need),
paging newest->oldest until older than the window. The endpoint ignores start/end for the condition shape, hence paging.
Resumable: markets already listed in data/polymarket_trades_done.txt are skipped.
Trades are aggregated into HOURLY buckets while downloading (raw trades would be >1 GB):
Output: data/polymarket_flow_hourly.csv
  market_id,hour_ts,n,yes_buy_usd,yes_sell_usd,no_buy_usd,no_sell_usd,big_usd,wallets
  usd = size * price of the traded token; big = single trades >= $1,000; wallets = distinct proxy wallets.
"""
import argparse
import asyncio
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.polymarket.http import ApiClient  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "data"


def select(min_volume: float, min_days: float):
    out = []
    for m in map(json.loads, (DATA / "polymarket_resolved.jsonl").open()):
        if not m.get("end_date") or not m.get("start_date") or not m["assets"] or m["volume"] < min_volume:
            continue
        try:
            d = (datetime.fromisoformat(m["end_date"]) - datetime.fromisoformat(m["start_date"])).total_seconds() / 86400
        except ValueError:
            continue
        if d >= min_days:
            out.append(m)
    # deterministic, time-mixed order so that a partial run is still a fair sample
    out.sort(key=lambda m: hash(m["market_id"]) % 1000003)
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-volume", type=float, default=100000)
    ap.add_argument("--min-days", type=float, default=3)
    ap.add_argument("--days", type=float, default=5, help="keep trades from the last N days before end")
    ap.add_argument("--max-pages", type=int, default=80)
    ap.add_argument("--concurrency", type=int, default=12, help="parallel requests; /v2/trades allows 300 req/10s")
    ap.add_argument("--limit", type=int, default=0, help="only process this many markets (0 = all)")
    a = ap.parse_args()
    out_p, done_p = DATA / "polymarket_flow_hourly.csv", DATA / "polymarket_flow_done.txt"
    done = set(done_p.read_text().split()) if done_p.exists() else set()
    todo = [m for m in select(a.min_volume, a.min_days) if m["market_id"] not in done]
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(todo)} markets to fetch ({len(done)} done already)", flush=True)
    http = ApiClient("https://data-api.polymarket.com", timeout=60, concurrency=a.concurrency)
    new = not out_p.exists()
    f, fd = out_p.open("a", newline=""), done_p.open("a")
    w = csv.writer(f)
    if new:
        w.writerow(["market_id", "hour_ts", "n", "yes_buy_usd", "yes_sell_usd", "no_buy_usd", "no_sell_usd", "big_usd", "wallets"])
    stats = {"rows": 0, "capped": 0, "failed": 0}

    async def one(m):
        end = datetime.fromisoformat(m["end_date"]).timestamp()
        lo, cur, rows, capped = end - a.days * 86400, None, [], True
        try:
            for _ in range(a.max_pages):
                q = {"condition": m["condition_id"], "limit": 100}
                if cur:
                    q["cursor"] = cur
                j = await http.get("/v2/trades", q)
                data = j.get("data") or []
                for t in data:
                    if t["timestamp"] >= lo:
                        rows.append(t)
                pg = j.get("pagination") or {}
                if not data or data[-1]["timestamp"] < lo or not pg.get("has_more"):
                    capped = False
                    break
                cur = pg.get("next_cursor")
        except Exception as e:
            stats["failed"] += 1
            print("  failed", m["market_id"], str(e)[:80], flush=True)
            return
        agg = {}
        for t in rows:
            h = t["timestamp"] // 3600 * 3600
            b = agg.setdefault(h, {"n": 0, "yb": 0.0, "ys": 0.0, "nb": 0.0, "ns": 0.0, "big": 0.0, "w": set()})
            usd = float(t["size"]) * float(t["price"])
            key = ("y" if str(t["token_id"]) == m["yes_token_id"] else "n") + ("b" if t["side"] == "BUY" else "s")
            b["n"] += 1
            b[key] += usd
            b["big"] += usd if usd >= 1000 else 0.0
            b["w"].add(t.get("proxy_wallet", ""))
        for h, b in sorted(agg.items()):
            w.writerow([m["market_id"], h, b["n"], round(b["yb"], 2), round(b["ys"], 2), round(b["nb"], 2), round(b["ns"], 2), round(b["big"], 2), len(b["w"])])
        fd.write(m["market_id"] + "\n")
        stats["rows"] += len(rows)
        stats["capped"] += int(capped)  # hit max-pages before reaching the window start: window is incomplete

    for i in range(0, len(todo), 30):
        await asyncio.gather(*(one(m) for m in todo[i : i + 30]))  # 30 markets in flight, throttled by the client's semaphore
        f.flush(), fd.flush()
        if (i // 30) % 10 == 0:
            print(f"  {min(i + 30, len(todo))}/{len(todo)} markets, {stats['rows']} trades, {stats['capped']} capped, {stats['failed']} failed", flush=True)
    await http.aclose()
    print("done", stats)


if __name__ == "__main__":
    asyncio.run(main())
