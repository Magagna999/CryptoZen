"""Independent probability estimation with an LLM (Anthropic Claude or DeepSeek).

The model is deliberately NOT shown the market price, so its estimate is independent of the market-implied
probability. Without an API key the estimator reports itself as unavailable; it never invents numbers.

DeepSeek: OpenAI-compatible `POST https://api.deepseek.com/chat/completions` (verified against the official docs):
`response_format={"type":"json_object"}` (the prompt must contain the word "json"), `thinking={"type":"disabled"}`
to turn thinking mode off (it is on by default and then `temperature` is not supported).
"""
import json
import re
from datetime import datetime, timezone

import httpx

from ..config import env
from ..polymarket.http import ApiClient, ApiError

SYSTEM = (
    "You are a calibrated forecasting analyst for cryptocurrency prediction markets. "
    "Estimate the probability that the market resolves YES using base rates, the resolution criteria, "
    "time remaining and what you know. You are not told the current market price. Be honest about "
    "uncertainty; avoid extreme probabilities unless the outcome is nearly determined. "
    "Respond with ONLY a JSON object (json), for example: "
    '{"probability": 0.35, "confidence": 0.6, "low": 0.2, "high": 0.5, '
    '"rationale": "2-4 sentences", "factors": ["short factor", "another factor"]} '
    "where probability is 0-1, confidence is 0-1 (how much the evidence supports the estimate), and low/high are the "
    "bounds of an 80% credible interval for the probability."
)

DEFAULT_MODEL = {"anthropic": lambda: env.anthropic_model, "deepseek": lambda: env.deepseek_model}
_transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock transport here


NEWS_NOTE = (
    " You are also given recent news HEADLINES (most recent first, UTC timestamps; headlines only, they may be incomplete, repetitive or irrelevant). "
    "Treat them as evidence about what has happened recently, weigh how reliable the source is, ignore irrelevant ones, and do not assume that "
    "the absence of news means nothing happened."
)


class EstimatorUnavailable(Exception):
    pass


def model_for(provider: str, model: str = "") -> str:
    return model or DEFAULT_MODEL[provider]()


def status(provider: str, api_key: str, model: str = "") -> dict:
    return {"available": bool(api_key), "provider": provider, "model": model_for(provider, model),
            "reason": None if api_key else f"No {provider.capitalize()} API key configured (Settings → Agent, or the .env file)."}


def _user_prompt(market: dict, news: list | None = None) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    block = ""
    if news:
        lines = [f"- {n.published_at:%Y-%m-%d %H:%M} UTC | {n.source or n.provider} | {n.title}" for n in news]
        block = "\nRecent news headlines:\n" + "\n".join(lines) + "\n"
    return (f"Now it is {now}.\nMarket question: {market['question']}\nEvent: {market.get('event_title') or '-'}\n"
            f"Resolution date: {market.get('end_date') or 'unknown'}\n"
            f"Resolution criteria / description:\n{(market.get('description') or '')[:2500]}\n{block}\nAnswer with the json object only.")


def _friendly(provider: str, e: ApiError) -> RuntimeError:
    detail = e.message
    try:
        detail = json.loads(e.message).get("error", {}).get("message", detail)
    except (ValueError, AttributeError):
        pass
    hint = {401: "the API key is invalid or revoked", 402: "insufficient account balance", 403: "access denied for this key",
            429: "rate limited (try a longer cycle interval)"}.get(e.status, "")
    return RuntimeError(f"{provider.capitalize()} API {e.status}{' — ' + hint if hint else ''}: {detail[:160]}")


async def estimate(market: dict, api_key: str, provider: str = "anthropic", model: str = "", thinking: bool = False, news: list | None = None) -> dict:
    if not api_key:
        raise EstimatorUnavailable(f"No {provider.capitalize()} API key configured")
    model = model_for(provider, model)
    user = _user_prompt(market, news)
    system = SYSTEM + (NEWS_NOTE if news else "")
    try:
        if provider == "deepseek":
            http = ApiClient("https://api.deepseek.com", transport=_transport, timeout=120, max_retries=2)
            body = {"model": model, "max_tokens": 4000 if thinking else 800, "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "thinking": {"type": "enabled" if thinking else "disabled"}}
            if not thinking:
                body["temperature"] = 0.3  # not supported in thinking mode
            try:
                data = await http.post("/chat/completions", body, headers={"Authorization": f"Bearer {api_key}"})
            finally:
                await http.aclose()
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
            if choice.get("finish_reason") == "length" and not text.strip():
                raise RuntimeError("DeepSeek hit max_tokens before answering (try disabling thinking mode)")
        else:
            http = ApiClient("https://api.anthropic.com", transport=_transport, timeout=90, max_retries=2)
            try:
                data = await http.post("/v1/messages", {"model": model, "max_tokens": 700, "system": system,
                                                         "messages": [{"role": "user", "content": user}]},
                                       headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
            finally:
                await http.aclose()
            text = "".join(b.get("text", "") for b in data.get("content", []))
    except ApiError as e:
        raise _friendly(provider, e) from e
    out = parse_estimate(text)
    out["model"] = f"{provider}:{model}"
    return out


def parse_estimate(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("Model returned no JSON (empty or non-JSON reply)")
    d = json.loads(m.group(0))
    clamp = lambda x: min(0.99, max(0.01, float(x)))  # noqa: E731
    p = clamp(d["probability"])
    low, high = clamp(d.get("low", p)), clamp(d.get("high", p))
    return {"probability": p, "confidence": min(1.0, max(0.0, float(d.get("confidence", 0.5)))), "low": min(low, p),
            "high": max(high, p), "rationale": str(d.get("rationale", ""))[:1500],
            "factors": [str(x)[:200] for x in (d.get("factors") or [])][:8]}
