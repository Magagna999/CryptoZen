"""Live ladder scan with EXECUTABLE prices (real bid/ask, taker fees, order-book depth).   python -m scripts.scan_ladders_live

For each adjacent pair (easier, harder) of one event's strike ladder, the guaranteed-payoff trade is
    BUY YES(easy) at its ASK   +   BUY NO(hard) at 1 - BID(hard)      -> pays >= $1 in every outcome
    cost = ask_e + (1 - bid_h) + taker fees      =>  guaranteed profit per unit = bid_h - ask_e - fees
This is the ONLY honest test of the idea: the historical series has no bid/ask, so it cannot tell a tradable gap from the
midpoint of an empty book. Depth is read from the order books of both legs (size you could actually take at the touch).
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.polymarket.service import PolymarketService  # noqa: E402
from app.services.ladders import build_ladders, pair_economics  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-volume", type=float, default=5000)
    ap.add_argument("--depth", action="store_true", help="fetch order books for the best candidates to size the opportunity")
    a = ap.parse_args()
    svc = PolymarketService(enable_stream=False)
    cache = await svc.refresh(force=True)
    if cache.error and not cache.markets:
        print("Polymarket unavailable:", cache.error)
        return
    mk = [m for m in cache.markets.values() if m["volume"] >= a.min_volume]
    ladders = build_ladders(mk)
    pairs = []
    for key, members in ladders.items():
        for e, h in zip(members, members[1:]):
            if min(e["yes_price"], h["yes_price"]) < 0.02:
                continue
            pairs.append({**pair_economics(e, h), "event": key[0], "kind": key[1], "end": key[2][:10], "easy": e, "hard": h})
    print(f"{len(mk)} open crypto markets | {len(ladders)} strike ladders | {len(pairs)} adjacent pairs with real quotes (price >= 2c)\n")
    mid_viol = [p for p in pairs if p["mid_gap"] > 0]
    exe = [p for p in pairs if p["gross"] > 0]
    pos = [p for p in pairs if p["net"] > 0]
    print(f"incoherent at the MID price (p_hard > p_easy):          {len(mid_viol):4d}  ({len(mid_viol) / max(len(pairs), 1):.2%})  <- what the historical series can show")
    print(f"incoherent at the TOUCH (bid_hard > ask_easy):          {len(exe):4d}  ({len(exe) / max(len(pairs), 1):.2%})")
    print(f"guaranteed profit after taker fees (net > 0):           {len(pos):4d}  ({len(pos) / max(len(pairs), 1):.2%})  <- the only ones that are a trade\n")
    top = sorted(pairs, key=lambda p: -p["net"])[:8]
    print("closest to (or past) profitability:")
    for p in top:
        e, h = p["easy"], p["hard"]
        print(f"  net {p['net']:+.4f} gross {p['gross']:+.4f} fees {p['fees']:.4f} | {p['kind']:10s} {p['end']} | {e['question'][:38]} ask {e['yes_ask']:.3f} / {h['question'][-22:]} bid {h['yes_bid']:.3f}")
    if pos and a.depth:
        print("\ndepth of the profitable pairs (shares takeable at the touch):")
        for p in sorted(pos, key=lambda p: -p["net"])[:5]:
            be = await svc.clob.order_book(p["easy"]["yes_token_id"])
            bh = await svc.clob.order_book(p["hard"]["yes_token_id"])
            sz = min(be.asks[0].size if be and be.asks else 0, bh.bids[0].size if bh and bh.bids else 0)
            print(f"  net {p['net']:+.4f}/unit x ~{sz:,.0f} units at the touch = ~${p['net'] * sz:,.2f} guaranteed | {p['easy']['question'][:50]}")
    await svc.aclose()


if __name__ == "__main__":
    asyncio.run(main())
