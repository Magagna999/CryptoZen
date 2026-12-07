# Does anything beat the Polymarket price? (research log)

Reproduce: `cd backend && pip install -r requirements-research.txt && python -m scripts.fetch_history --hourly && python -m scripts.fetch_trades && python -m scripts.check_data && python -m scripts.evaluate --max-age-h 3`
Data lives in `data/` (git-ignored); provenance in `data/SOURCES.md`. Update later with `--update` (incremental, resumable).

## Data (2026-12-06)
| File | Content |
|---|---|
| `polymarket_resolved.jsonl` | 136,850 resolved binary crypto markets = **union** of two Gamma listings (they overlap by only ~4%, so neither alone is complete) |
| `polymarket_prices_hourly.csv` | hourly YES price, last 9 days before scheduled end (~3.2M points). *Closed markets return no data for `interval=max&fidelity=60`; windowed `startTs/endTs` queries work, max ~400 points/response.* |
| `polymarket_prices.csv` | daily history (21k markets) |
| `polymarket_flow_hourly.csv` | trades from Data API `/v2/trades?condition=`, aggregated into hourly USD buckets by side/outcome, large trades, distinct wallets (last 5 days before end; resumable, ~8.9k markets with volume >= $100k) |
| `candles_1h_*.csv` | Binance spot hourly candles, 6 assets, 2023-01 → now |

## Method (what prevents fooling ourselves)
* Decision time `T = scheduled end - horizon`; only markets still open at T; every feature uses data strictly before T.
* **Time-ordered split** (first 60% train, last 40% test). Never random.
* **Uncertainty by block bootstrap over clusters (asset x resolution day)**: ladder markets (BTC>90k, >95k, ...) are not independent.
* **Freshness guard**: with daily prices (up to 36h old) a model that sees exact spot "beats" the stale price. This produced a fake +0.011 Brier gain; with prices <= 3h old the gain vanished. Use `--max-age-h 3`.
* Unit tests for the parsing / barrier / flow code (`tests/test_research.py`); a timestamp-unit bug (pandas us vs ns) once silently produced nonsense and now trips an assertion.

## Results (test period 2026-02 → 2026-12, prices <= 3h old)
Brier gain vs the market price (positive = better), 95% CI:

| Horizon | Barrier+spot model | Logistic (market+barrier+spot) | + money flow vs without |
|---|---|---|---|
| 1 day | +0.0010 [-0.0001, +0.0021] | +0.0002 [-0.0003, +0.0007] | +0.0004 [-0.0004, +0.0011] |
| 3 days | -0.0002 [-0.0013, +0.0008] | +0.0000 [-0.0008, +0.0008] | +0.0003 [-0.0008, +0.0016] |
| 7 days | -0.0008 [-0.0025, +0.0006] | +0.0008 [-0.0013, +0.0029] | too little data |

**Conclusion: no evidence that spot price, a lognormal barrier model, or hourly money-flow add information beyond the
market price.** Crypto-threshold markets look efficiently priced at these horizons.

## Leads that are NOT edges (yet)
* Selling YES (buying NO) when the recalibrated model sits >5pp below the market shows +4-6c gross per share at 1-3 days
  (CI excludes 0), but: gross at mid, no spread/fees/slippage; several slices were inspected (multiple testing); it may
  just be the known YES-overpricing / favourite-longshot bias. Needs executable prices and a pre-registered re-test on
  fresh forward data.

## Not yet tested
* The LLM estimator (needs an LLM key - DeepSeek or Anthropic, and only on markets resolved after the model's knowledge cutoff).
* Non-price markets (regulation, launches, FDV) where an LLM + news could have an edge; no news data yet.
* Real execution costs: historical order books do not exist in the API and must be recorded going forward.

## Prospective recording (running inside the app)
Polymarket keeps no historical order books, so executable prices can only be tested on data recorded going forward.
The app now stores, for the most-traded markets every 15 min **and** at every AI decision:
best bid/ask, spread, depth within 5c on both sides, book imbalance, last trade, signed/gross USD flow over 1h/24h
(from the Data API), spot price + 24h/7d return + annualised vol (Binance mirror). Each snapshot is labelled with the real
outcome once the market resolves. Configure/inspect/export in **Settings -> Data recording** (or `GET /api/recording/export.csv`).

Test it later (needs several hundred labelled snapshots, i.e. weeks of the app running):
`python -m scripts.evaluate_forward cryptoscope_snapshots.csv` - tests the "trade against the market when the barrier model
disagrees" lead at the REAL bid/ask (fees still excluded) with cluster-bootstrap intervals.

## Using only the data we already have: is the price itself mis-calibrated? (2026-12-07)
`python -m scripts.evaluate_calibration`, `python -m scripts.evaluate_directional`.

**Calibration** (37.9k fresh-price observations, hourly price <= 3h old, exact 0.50 placeholders dropped, 3.6k day-level clusters):
threshold-price markets are well calibrated at the extremes (< 35% and > 85%: EV ~ 0). In the middle (35-85%) YES looks over-priced:
price 0.48 -> 43% realised, price 0.75 -> 69%; naive 'buy NO' = +4.6c / +6.1c per share before costs, CIs excluding 0. It survives
splits by horizon (1d/3d), asset (BTC/ETH/SOL/XRP), first/second half and an out-of-sample rule (+3.6c net at a 2c cost assumption).
Event markets: 1.4k observations / 443 clusters, nothing significant.

**But it is a directional bet, not a pricing error.** Monthly buy-NO EV vs the Bitcoin monthly return: correlation **-0.87**. Months with BTC
up lose (Aug-2026 BTC +25%: -11.8c; May-2025 +11%: -21.9c), months with BTC down win (Nov-2026 -23%: +22c). Selling 'above $K' is short
crypto, and 2025-Q4 to 2026 was a falling market. Quarter-level EV changes sign (2025Q1 -10c, 2026Q3 -6.7c, 2026Q4 +14c); day-level
clusters overstate independence because consecutive days share one price path. Regression EV = a + b*ret: b = -0.76 (each +10% BTC month
costs 7.6c per NO share); the direction-free part a = **+3.1c, 95% CI [0.0, +5.4c]**, before spread and fees - indistinguishable from zero
after costs. 'Between' (range) and touch_down markets show no bias.

**Conclusion:** with only the data we hold there is no reliable edge. The earlier 'buy NO when the model is 5pp below the market' lead is
largely this same short-crypto exposure and should be treated as closed. Caveat: only ~20 months of regime (mostly bearish).

## Cross-market consistency: strike ladders (2026-12-06)
**Idea.** In one event, a harder strike can never be more likely than an easier one ("BTC above $95k" <= "above $90k"). If
p_hard > p_easy, BUY YES(easy) + BUY NO(hard) pays >= $1 in *every* outcome and costs 1 - (p_hard - p_easy): an arbitrage that needs
no forecast. (Verified on 14,467 real pairs: payoff >= 1 in 100% of resolutions.)

**Historical result** (`python -m scripts.evaluate_ladders`; 17k threshold markets, 1.4k ladders, hourly prices <= 2h old):
ladders are almost always coherent - any violation in 2.3% of adjacent pairs, > 1c in 0.2%, > 2c in 0.1% (15 pairs). Violations
< 1c lose money after costs (-0.8c at a 1c half-spread, CI crosses 0 at 0.5c). The few large gaps (14-44c) were inspected one by one:
they are **not tradable** - the hourly series has no bid/ask and for thin markets it is the midpoint of an almost empty book (e.g. SOL
"above $100" at exactly 0.50 three days before expiry while "above $90" was at 0.06).

**Live result with executable prices** (`python -m scripts.scan_ladders_live`): 756 open crypto markets, 37 ladders, 91 adjacent
pairs: **0 incoherent even at the mid, 0 at the touch, 0 profitable after fees**; the closest pairs lose 0.6-1.8c per unit
(the spread exceeds the gap). One snapshot proves little, so the app now scans every ladder at each recording cycle
(`ladder_scans` table, Markets page card, `GET /api/ladders`) and raises one notification if a guaranteed-profit pair ever appears
(with the reminder to verify depth). In a few weeks this gives the real frequency of such gaps.

**Conclusion so far:** no evidence of an exploitable ladder arbitrage; market makers keep these ladders coherent.

### Consequence for the earlier studies (important)
`/prices-history` returns midpoints/last prices, so thin markets can carry **placeholder values** (0.50 for an empty book). In the
barrier / spot / money-flow evaluations this adds noise to the *market* price, which would make a model look *better*, not worse.
Those studies found no model gain, so their conclusion ("no edge vs the market price") is not weakened, but their absolute Brier
numbers include this noise. Forward-recorded bid/ask snapshots are the clean data going forward.

## News for event markets (2026-12-07)
* **Sources verified live:** Google News RSS (searchable; headline + source + UTC pubDate) and Cointelegraph RSS. GDELT DOC API is implemented
  from its public docs but was unreachable from the build sandbox (connection reset by the egress proxy): unverified.
* **Coverage on real event markets:** after fixing the query builder (distinctive proper nouns only, quoted multi-word names, identifiers/dates optional,
  specific words when the only capitalised term is a generic asset name) 9 of 10 sampled event markets returned relevant headlines
  from the last days (Reuters, Benzinga, BeInCrypto, ...). Two bugs found on the way: over-quoted queries returned nothing; bursts made Google answer
  HTTP 503, hence request spacing, caching and a 15-minute cool-down per provider.
* **Independence kept:** headlines about odds / prediction markets are filtered out, so the model is still never shown the market price.
* **Point-in-time:** every item has a UTC timestamp; `select(as_of=...)` drops anything published later, and the exact headlines used are stored with
  each decision (`decisions.news`) so any analysis can be replayed.
* **Open question (not answered):** do headlines improve the forecast? The app runs a paired control (same question without news, ~20% of agent
  analyses, never traded) and `GET /api/analytics/news-ab` compares Brier scores against outcomes. Until >= 30 pairs on 15+ markets have resolved
  there is no answer, and event markets resolve over weeks or months. Headlines are public: the market may already reflect them.
