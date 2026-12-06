"""Independent probability estimation with Claude.

The model is deliberately NOT shown the market price, so its estimate is
independent of the market-implied probability. Without an API key the
estimator reports itself as unavailable; it never invents numbers.
"""
import json
import re
from datetime import datetime, timezone

import httpx

from ..config import env

SYSTEM = (
    "You are a calibrated forecasting analyst for cryptocurrency prediction markets. "
    "Estimate the probability that the market resolves YES using base rates, the resolution criteria, "
    "time remaining and what you know. You are not told the current market price. Be honest about "
    "uncertainty; avoid extreme probabilities unless the outcome is nearly determined. "
    "Respond with ONLY a JSON object: "
    '{"probability": number 0-1, "confidence": number 0-1 (how much the evidence supports your estimate), '
    '"low": number, "high": number (80% credible interval for the probability), '
    '"rationale": string (2-4 sentences), "factors": [short strings]}'
)


class EstimatorUnavailable(Exception):
    pass


def status(api_key: str) -> dict:
    return {
        "available": bool(api_key),
        "provider": "anthropic",
        "model": env.anthropic_model,
        "reason": None if api_key else "No Anthropic API key configured (Settings → Agent, or ANTHROPIC_API_KEY).",
    }


async def estimate(market: dict, api_key: str) -> dict:
    if not api_key:
        raise EstimatorUnavailable("No Anthropic API key configured")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    user = (
        f"Today is {now}.\nMarket question: {market['question']}\n"
        f"Event: {market.get('event_title') or '-'}\nResolution date: {market.get('end_date') or 'unknown'}\n"
        f"Resolution criteria / description:\n{(market.get('description') or '')[:2500]}"
    )
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": env.anthropic_model, "max_tokens": 700, "system": SYSTEM,
                  "messages": [{"role": "user", "content": user}]},
        )
    if r.status_code >= 400:
        raise RuntimeError(f"Anthropic API {r.status_code}: {r.text[:200]}")
    text = "".join(b.get("text", "") for b in r.json().get("content", []))
    return parse_estimate(text)


def parse_estimate(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Model returned no JSON")
    d = json.loads(m.group(0))
    clamp = lambda x: min(0.99, max(0.01, float(x)))  # noqa: E731
    p = clamp(d["probability"])
    low, high = clamp(d.get("low", p)), clamp(d.get("high", p))
    return {
        "probability": p,
        "confidence": min(1.0, max(0.0, float(d.get("confidence", 0.5)))),
        "low": min(low, p),
        "high": max(high, p),
        "rationale": str(d.get("rationale", ""))[:1500],
        "factors": [str(x)[:200] for x in (d.get("factors") or [])][:8],
    }
