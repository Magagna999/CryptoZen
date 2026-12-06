"""Market-channel WebSocket (wss://ws-subscriptions-clob.polymarket.com/ws/market). Public, no auth.

Protocol (official AsyncAPI spec): send {"assets_ids":[...],"type":"market"} after connecting, then
send the text `PING` every 10s (server replies `PONG`). Dynamic changes use
{"operation":"subscribe|unsubscribe","assets_ids":[...]}. Events: book, price_change,
last_trade_price, tick_size_change, best_bid_ask / market_resolved (the last two need
`custom_feature_enabled: true`).

The stream reconnects with exponential backoff and re-subscribes to everything on every reconnect.
"""
import asyncio
import json
import logging
import random
from collections.abc import Awaitable, Callable

import websockets

from .models import OrderBook, _num

log = logging.getLogger(__name__)
WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
Handler = Callable[[dict], Awaitable[None] | None]


class MarketStream:
    def __init__(self, on_event: Handler, url: str = WS_URL, ping_interval: float = 10.0,
                 backoff_base: float = 1.0, backoff_max: float = 30.0):
        self.on_event, self.url = on_event, url
        self.ping_interval, self.backoff_base, self.backoff_max = ping_interval, backoff_base, backoff_max
        self.assets: set[str] = set()
        self.connected = False
        self.reconnects = 0
        self.messages = 0
        self.last_message_at: float | None = None
        self.last_error: str | None = None
        self._ws = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    def start(self):
        if not self._task or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop.set()
        if self._ws:
            await self._ws.close()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def set_assets(self, assets: set[str]):
        """Diff against the current subscription and update without reconnecting."""
        add, remove = assets - self.assets, self.assets - assets
        self.assets = set(assets)
        if self._ws and self.connected:
            if add:
                await self._send({"operation": "subscribe", "assets_ids": sorted(add)})
            if remove:
                await self._send({"operation": "unsubscribe", "assets_ids": sorted(remove)})

    async def _send(self, obj):
        try:
            await self._ws.send(json.dumps(obj))
        except Exception as e:
            self.last_error = f"send: {e}"

    async def _run(self):
        attempt = 0
        while not self._stop.is_set():
            try:
                async with websockets.connect(self.url, ping_interval=None, open_timeout=15) as ws:
                    self._ws, self.connected, attempt = ws, True, 0
                    if self.assets:
                        await ws.send(json.dumps({"assets_ids": sorted(self.assets), "type": "market",
                                                  "custom_feature_enabled": True}))
                    hb = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            await self._handle(raw)
                    finally:
                        hb.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"[:200]
            self.connected, self._ws = False, None
            if self._stop.is_set():
                break
            self.reconnects += 1
            delay = min(self.backoff_max, self.backoff_base * 2**attempt) * (0.5 + random.random() / 2)
            attempt += 1
            await asyncio.sleep(delay)

    async def _heartbeat(self, ws):
        while True:
            await asyncio.sleep(self.ping_interval)
            await ws.send("PING")

    async def _handle(self, raw):
        import time

        self.last_message_at = time.time()
        if raw in ("PONG", "pong"):
            return
        try:
            data = json.loads(raw)
        except ValueError:
            return  # ignore non-JSON frames
        for ev in data if isinstance(data, list) else [data]:  # server may batch events in an array
            if not isinstance(ev, dict) or "event_type" not in ev:
                continue
            self.messages += 1
            norm = normalise_event(ev)
            if norm:
                res = self.on_event(norm)
                if asyncio.iscoroutine(res):
                    await res


def normalise_event(ev: dict) -> dict | None:
    """Map raw WS payloads into small internal dicts: {type, token_id, ...}."""
    t = ev.get("event_type")
    if t == "book":
        b = OrderBook.from_clob(ev)
        return {"type": "book", "token_id": b.token_id, "best_bid": b.best_bid, "best_ask": b.best_ask,
                "midpoint": b.midpoint, "spread": b.spread}
    if t == "price_change":
        return {"type": "price_change", "changes": [
            {"token_id": c.get("asset_id"), "best_bid": _num(c.get("best_bid")), "best_ask": _num(c.get("best_ask"))}
            for c in ev.get("price_changes") or []]}
    if t == "best_bid_ask":
        return {"type": "best_bid_ask", "token_id": ev.get("asset_id"), "best_bid": _num(ev.get("best_bid")),
                "best_ask": _num(ev.get("best_ask")), "spread": _num(ev.get("spread"))}
    if t == "last_trade_price":
        return {"type": "last_trade", "token_id": ev.get("asset_id"), "price": _num(ev.get("price")),
                "size": _num(ev.get("size")), "side": ev.get("side")}
    if t == "market_resolved":
        return {"type": "resolved", "market": ev.get("market"), "winning_asset_id": ev.get("winning_asset_id"),
                "winning_outcome": ev.get("winning_outcome")}
    return None  # tick_size_change / new_market etc. are not needed
