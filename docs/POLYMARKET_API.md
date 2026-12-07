# Polymarket integration (read-only)

Code: `backend/app/polymarket/`. **No wallet, signing or order-placement code lives there.**
All endpoints below were checked against the official OpenAPI/AsyncAPI specs published at
`docs.polymarket.com` (`/api-spec/gamma-openapi.yaml`, `/api-spec/clob-openapi.yaml`,
`data-api.polymarket.com/v2/openapi.json`, Market Channel AsyncAPI) **and** called live
(`python -m scripts.verify_polymarket`). Last verified: 2026-12-06.

> The URLs in the original brief (`/developers/gamma-markets-api/...`) are outdated; the current docs are at
> `https://docs.polymarket.com/llms.txt`. Notably the Data API now has a **`/v2`** surface (v1 routes are being
> retired) and `/markets` / `/events` have **keyset** variants.

## Authentication

| API | Base URL | Auth for what we use |
|---|---|---|
| Gamma | `https://gamma-api.polymarket.com` | None |
| CLOB (public market data) | `https://clob.polymarket.com` | None |
| Data API | `https://data-api.polymarket.com` | None |
| Market WebSocket | `wss://ws-subscriptions-clob.polymarket.com/ws/market` | None |

CLOB *trading* endpoints (post/cancel order, user trades, user WebSocket channel) need L1/L2 credentials derived from
a wallet signature. They are deliberately **not** implemented here.

## Endpoints used

| Client method | Endpoint | Notes / response (normalised model) |
|---|---|---|
| `GammaClient.iter_events / crypto_markets` | `GET /events/keyset` `?tag_slug=crypto&closed=false&limit=100&order=volume24hr&ascending=false&after_cursor=` | `{events:[{id,slug,title,tags[],markets[]}], next_cursor}`. `offset` is rejected (422). **`limit>50` requires `Accept-Encoding: gzip`** (otherwise HTTP 406 `gzip_required`) — the client always sends it. |
| `GammaClient.market` | `GET /markets/{id}` | Single market, open or closed; used for resolution checks. |
| `GammaClient.search` | `GET /public-search?q=` | Raw passthrough. |
| `ClobClient.order_book` | `GET /book?token_id=` | `{market, asset_id, bids[], asks[], tick_size, min_order_size, last_trade_price, timestamp}`. **Levels are sorted ascending (worst first)** — we re-sort. 404 *"No orderbook exists…"* → `None`. |
| `ClobClient.order_books` | `POST /books` body `[{"token_id": "..."}]` | Batch of the above (chunks of 100). |
| `ClobClient.spread` / `midpoint` | `GET /spread`, `GET /midpoint` `?token_id=` | `{"spread":"0.001"}`, `{"mid":"0.0385"}` (strings). |
| `ClobClient.price_history` | `GET /prices-history?market=<TOKEN id>&interval=&fidelity=` or `&startTs=&endTs=` | `{history:[{t,p}]}`. `interval` ∈ `max,all,1m,1w,1d,6h,1h`; `fidelity` in minutes. |
| `ClobClient.time` | `GET /time` | Unix seconds. |
| `DataClient.positions` | `GET /v2/positions?user=&condition=&status=&limit=&cursor=` | `{data:[…], pagination:{has_more,next_cursor}}`. Needs `user` and/or `condition` (400 otherwise). With only `condition` it lists a market's holders. |
| `DataClient.trades` | `GET /v2/trades?user=&condition=&limit=&cursor=` | Same envelope; `side` BUY/SELL, `price`, `size`, `timestamp`, `transaction_hash`. Global feed when no filter. |
| `MarketStream` | `wss://…/ws/market` | See below. |

### Account wallet & collateral (wallet page; verified against docs.polymarket.com, 2026-12-06)
* Collateral for **all** trading is **pUSD**: ERC-20, 6 decimals, Polygon, `0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB`
  (docs: *concepts/pusd*, *resources/contracts*). USDC.e wraps into pUSD via CollateralOnramp `0x93070a84...B8ee`.
* Funds and positions are held in an **account wallet** (Deposit Wallet for accounts deployed since 2026-05-04; legacy Proxy
  or Safe wallets), which is a *different address* from the MetaMask signer (docs: *trading/wallets-auth*).
* `GET gamma /public-profile?address=<signer>` -> `proxyWallet` (the account wallet). **Caveat (observed):** for an address with no
  linked wallet the API still answers 200 with `proxyWallet` equal to the queried address, so "same address" means *no separate
  account wallet known*, not "no account". The app lets you set the account wallet manually (Settings -> Wallet).
* `GET data /v2/value?user=<account wallet>` -> `{data:{proxy_wallet, value}}`: mark-to-market value of positions, **cash not included**
  (cash = pUSD balance of the account wallet, read on-chain).
* Backend endpoint `GET /api/wallet/polymarket?address=` exposes only: account wallet, whether it equals the signer, portfolio
  value, open-position count. No profile text is passed on.
* V2 markets use new position tokens/contracts (docs: *migrate/polymarket-v2*); only relevant for live order placement, which is not implemented.

### Market identity & outcome tokens
A Gamma market carries `conditionId` and `clobTokenIds` (a **JSON-encoded string** `"[\"<yes>\",\"<no>\"]"`), with
`outcomes` and `outcomePrices` encoded the same way. Token *i* corresponds to outcome *i*. We keep only 2-outcome
markets and expose outcome 0 as `yes_*`, outcome 1 as `no_*` (labels retained, so `Up`/`Down` markets work).
Markets with other shapes, out-of-range prices or missing ids are dropped and counted in `skipped_invalid`.

### Crypto identification (`classify.py`)
1. The crypto universe comes from `tag_slug=crypto` on Gamma events.
2. `is_crypto` is also derived from event tag slugs (`crypto`, `bitcoin`, `ethereum`, `solana`, `xrp`, …) and word-boundary
   keyword matching on the question/title; `assets` lists detected symbols (BTC, ETH, SOL, XRP, DOGE, …).
   `cryptography` is deliberately excluded.

### WebSocket protocol (`stream.py`)
* Connect, then send `{"assets_ids":[…token ids…],"type":"market","custom_feature_enabled":true}`.
* Send the text frame `PING` every 10 s; server answers `PONG`.
* Change subscriptions without reconnecting: `{"operation":"subscribe"|"unsubscribe","assets_ids":[…]}`.
* Events handled: `book`, `price_change`, `best_bid_ask`, `last_trade_price`, `market_resolved` (others ignored).
* Reconnects with exponential backoff + jitter and re-subscribes to everything.
* Live quotes update the in-memory market cache (`yes_bid`, `yes_ask`, `spread`, `yes_price` = midpoint).

## Reliability
`http.py`: retries network errors/timeouts, HTTP 429 and 500/502/503/504 (exponential backoff + jitter, `Retry-After`
honoured, max 4 retries); other 4xx fail fast as `ApiError`; 404 → `NotFound`; bounded concurrency (8). Official limits
(docs → *Rate Limits*; Cloudflare, throttled rather than rejected): Gamma 4,000 req/10 s (`/events` 500, `/markets` 300),
CLOB 9,000/10 s (`/book` 1,500, `/prices-history` 1,000), Data API v2 800/10 s (`/v2/trades` 300, `/v2/positions` 200).
The app's usage is far below these. If Gamma fails, the **last good snapshot is served and flagged stale**; nothing is
ever synthesised.

## Tests
`pytest` (24 tests, no network): normalisation, validation rejects, crypto classification, order-book ordering, retry /
429 / `Retry-After` / give-up, keyset paging, 404 handling, CLOB + Data API parsing, last-good cache, stream quote
application, and a local fake WebSocket server covering subscribe, heartbeat, malformed frames, reconnect +
re-subscribe, and dynamic subscribe/unsubscribe. `python -m scripts.verify_polymarket` runs the live smoke test.
