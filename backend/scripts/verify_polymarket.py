"""Live smoke test of the read-only Polymarket integration. Needs internet; no API keys.

    python -m scripts.verify_polymarket        (from the backend/ directory)
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.polymarket.service import PolymarketService  # noqa: E402


async def main() -> int:
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")

    svc = PolymarketService(enable_stream=False)
    c = await svc.refresh(force=True)
    check("Gamma: crypto markets retrieved", c.markets and not c.error, f"({len(c.markets)} markets, {c.skipped_invalid} non-binary skipped; {c.error or 'no error'})")
    if not c.markets:
        return 1
    m = max(c.markets.values(), key=lambda x: x["volume_24h"])
    print(f"      sample: {m['question']}\n      YES={m['yes_price']:.3f} NO={m['no_price']:.3f} liq=${m['liquidity']:,.0f} ends {m['end_date']}")
    check("Gamma: YES/NO token ids present", m["yes_token_id"] and m["no_token_id"] and m["yes_token_id"] != m["no_token_id"])
    book = await svc.clob.order_book(m["yes_token_id"])
    check("CLOB: order book", book and book.bids and book.asks, f"(bid {book.best_bid} / ask {book.best_ask})" if book else "")
    check("CLOB: spread + midpoint", await svc.clob.spread(m["yes_token_id"]) is not None and await svc.clob.midpoint(m["yes_token_id"]) is not None)
    hist = await svc.clob.price_history(m["yes_token_id"], "1w", 60)
    check("CLOB: price history", len(hist) > 0, f"({len(hist)} points)")
    trades, _ = await svc.data.trades(condition=m["condition_id"], limit=5)
    check("Data API: public trades", len(trades) > 0, f"({len(trades)} returned)")
    holders, _ = await svc.data.positions(condition=m["condition_id"], limit=5)
    check("Data API: market holders / positions", len(holders) > 0, f"({len(holders)} returned)")

    svc.stream.assets = {mm["yes_token_id"] for mm in sorted(c.markets.values(), key=lambda x: -x["volume_24h"])[:20]}
    svc.stream.start()
    t0 = time.time()
    while time.time() - t0 < 20 and svc.stream.messages < 3:
        await asyncio.sleep(0.5)
    check("WebSocket: live market-channel messages", svc.stream.messages >= 3, f"({svc.stream.messages} msgs, err={svc.stream.last_error})")
    await svc.aclose()
    print("\nALL CHECKS PASSED" if ok else "\nSOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
