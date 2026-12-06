import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import settings_store
from app.db import SessionLocal, init_db
from app.main import app
from app.services import agent, estimator

init_db()
MARKET = {"question": "Will X happen?", "event_title": "E", "end_date": "2026-12-31T00:00:00+00:00", "description": "Resolves YES if X."}
GOOD = {"probability": 0.37, "confidence": 0.7, "low": 0.25, "high": 0.5, "rationale": "because", "factors": ["a", "b"]}


def run(handler, **kw):
    estimator._transport = httpx.MockTransport(handler)
    try:
        return asyncio.run(estimator.estimate(MARKET, "sk-test", **kw))
    finally:
        estimator._transport = None


def test_deepseek_request_matches_official_format():
    seen = {}

    def h(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(GOOD)}, "finish_reason": "stop"}]})

    out = run(h, provider="deepseek")
    b = seen["body"]
    assert seen["url"] == "https://api.deepseek.com/chat/completions" and seen["auth"] == "Bearer sk-test"
    assert b["model"] == "deepseek-flash" and b["response_format"] == {"type": "json_object"}
    assert b["thinking"] == {"type": "disabled"} and b["temperature"] == 0.3
    assert "json" in (b["messages"][0]["content"] + b["messages"][1]["content"]).lower()  # required by JSON mode
    assert "price" not in b["messages"][1]["content"].lower()  # the model is never shown the market price
    assert out["probability"] == 0.37 and out["model"] == "deepseek:deepseek-flash" and out["factors"] == ["a", "b"]


def test_deepseek_thinking_mode_omits_temperature_and_raises_budget():
    seen = {}

    def h(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(GOOD), "reasoning_content": "..."}, "finish_reason": "stop"}]})

    run(h, provider="deepseek", model="deepseek-v4-pro", thinking=True)
    b = seen["body"]
    assert b["model"] == "deepseek-v4-pro" and b["thinking"] == {"type": "enabled"} and "temperature" not in b and b["max_tokens"] >= 4000


def test_deepseek_errors_are_friendly():
    def err(code, msg):
        return lambda req: httpx.Response(code, json={"error": {"message": msg, "type": "x", "code": "x"}})

    with pytest.raises(RuntimeError, match="401.*invalid or revoked.*Authentication Fails"):
        run(err(401, "Authentication Fails, Your api key: ****test is invalid"), provider="deepseek")
    with pytest.raises(RuntimeError, match="402.*insufficient"):
        run(err(402, "Insufficient Balance"), provider="deepseek")


def test_deepseek_empty_or_truncated_reply_is_an_error_not_a_guess():
    with pytest.raises(ValueError):  # JSON mode can return whitespace only
        run(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "   "}, "finish_reason": "stop"}]}), provider="deepseek")
    with pytest.raises(RuntimeError, match="max_tokens"):
        run(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}), provider="deepseek", thinking=True)


def test_anthropic_request_and_parse():
    seen = {}

    def h(req):
        seen["url"], seen["key"], seen["body"] = str(req.url), req.headers["x-api-key"], json.loads(req.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Here: " + json.dumps(GOOD)}]})

    out = run(h, provider="anthropic")
    assert seen["url"] == "https://api.anthropic.com/v1/messages" and seen["key"] == "sk-test" and out["probability"] == 0.37
    assert out["model"].startswith("anthropic:")


def test_parse_clamps_and_orders_interval():
    p = estimator.parse_estimate('{"probability": 1.5, "confidence": 3, "low": 0.9, "high": 0.2}')
    assert p["probability"] == 0.99 and p["confidence"] == 1.0 and p["low"] <= p["probability"] <= p["high"]


def test_provider_selection_via_settings_and_api():
    with SessionLocal() as db:
        db.execute(__import__("sqlalchemy").text("DELETE FROM settings"))
        db.commit()
    with TestClient(app) as c:
        st = c.get("/api/settings").json()
        assert st["agent"]["provider"] == "deepseek" and st["secrets"] == {"anthropic_configured": False, "deepseek_configured": False}
        st["agent"].update(provider="anthropic", model="", thinking=False)
        assert c.put("/api/settings", json=st).json()["agent"]["provider"] == "anthropic"
        st["agent"].update(provider="deepseek")
        assert c.put("/api/settings", json=st).json()["agent"]["provider"] == "deepseek"
        assert c.get("/api/health").json()["estimator"]["model"] == "deepseek-flash"
        assert c.post("/api/agent/start").status_code == 409  # no key yet -> clear refusal
        assert c.put("/api/settings/secret/deepseek", json={"value": "sk-abcdefghij"}).json()["deepseek_configured"] is True
        assert c.get("/api/health").json()["estimator"]["available"] is True
        assert "sk-abcdefghij" not in c.get("/api/settings").text  # the key is never sent back to the browser
        assert c.put("/api/settings/secret/openai", json={"value": "x"}).status_code == 404
        st["agent"]["provider"] = "bogus"
        assert c.put("/api/settings", json=st).status_code == 422
