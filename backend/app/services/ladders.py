"""Strike-ladder consistency scan with EXECUTABLE prices.

A harder strike can never be more likely than an easier one in the same event. If bid(hard) > ask(easy) then
BUY YES(easy) at its ask + BUY NO(hard) at 1 - bid(hard) pays at least $1 in every outcome and costs less than $1.
Profit per unit = bid_hard - ask_easy - taker fees on both legs. Pure functions; no I/O.
"""
from collections import defaultdict

from ..marketdata.question import parse_question
from .fees import fee_per_share


def build_ladders(markets: list[dict]) -> dict:
    """{(event, kind, end_date): [markets easiest -> hardest]} for events with >= 2 strikes."""
    fam = defaultdict(list)
    for m in markets:
        if not (m.get("active") and m.get("end_date") and m.get("event_title") and m.get("assets")):
            continue
        kind, strike = parse_question(m["question"])
        if kind:
            fam[(m["event_title"], kind, m["end_date"])].append({**m, "kind": kind, "strike": strike})
    return {k: sorted(v, key=lambda m: m["strike"] if m["kind"] in ("above", "touch_up") else -m["strike"]) for k, v in fam.items() if len(v) >= 2}


def pair_economics(easy: dict, hard: dict) -> dict:
    ask_e = easy["yes_ask"]
    no_ask_h = 1 - hard["yes_bid"]  # buying NO == selling YES into the YES bid
    fees = (fee_per_share(ask_e, easy.get("fee_rate", 0.0), easy.get("fee_exponent", 1.0))
            + fee_per_share(no_ask_h, hard.get("fee_rate", 0.0), hard.get("fee_exponent", 1.0)))
    gross = hard["yes_bid"] - ask_e
    return {"mid_gap": hard["yes_price"] - easy["yes_price"], "gross": gross, "fees": fees, "net": gross - fees, "cost": ask_e + no_ask_h + fees}


def scan(markets: list[dict], min_price: float = 0.02, min_volume: float = 5000.0) -> dict:
    mk = [m for m in markets if m["volume"] >= min_volume]
    ladders = build_ladders(mk)
    pairs = []
    for key, members in ladders.items():
        for e, h in zip(members, members[1:]):
            if min(e["yes_price"], h["yes_price"]) < min_price:
                continue  # dust at the 1-cent tick
            pairs.append({**pair_economics(e, h), "event": key[0], "kind": key[1], "end": key[2][:10], "easy": e, "hard": h})
    pairs.sort(key=lambda p: -p["net"])

    def brief(p):
        return {"net": round(p["net"], 5), "gross": round(p["gross"], 5), "fees": round(p["fees"], 5), "kind": p["kind"], "end": p["end"], "event": p["event"],
                "easy": {"id": p["easy"]["id"], "question": p["easy"]["question"], "ask": p["easy"]["yes_ask"]},
                "hard": {"id": p["hard"]["id"], "question": p["hard"]["question"], "bid": p["hard"]["yes_bid"]}}

    return {"markets": len(mk), "ladders": len(ladders), "pairs": len(pairs),
            "mid_violations": sum(1 for p in pairs if p["mid_gap"] > 0), "touch_violations": sum(1 for p in pairs if p["gross"] > 0),
            "profitable": sum(1 for p in pairs if p["net"] > 0), "best_net": pairs[0]["net"] if pairs else None,
            "best": [brief(p) for p in pairs[:5]]}
