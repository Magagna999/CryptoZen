# CryptoScope AI

A desktop-style web application for analysing **cryptocurrency prediction markets on Polymarket** with an AI
forecaster. It shows live market data, produces independent probability estimates, proposes trades, runs risk
checks, and lets you review and authorize each trade with **MetaMask**.

- **Frontend:** React · TypeScript · Vite · Tailwind CSS · wagmi + viem · Recharts
- **Backend:** Python · FastAPI · SQLAlchemy (SQLite by default, PostgreSQL supported)
- **Data:** Polymarket Gamma + CLOB + Data API v2 + market WebSocket (public, read-only, no key) — see [`docs/POLYMARKET_API.md`](docs/POLYMARKET_API.md)

## Quick start

Requirements: **Python 3.11+** and **Node.js 18+**.

```bash
./start.sh            # Linux / macOS  — installs everything, builds the UI, opens http://localhost:8000
```
```bat
start.bat             :: Windows
```

That is all: the script creates `.env`, a Python virtualenv, installs dependencies, builds the UI once and serves
API + UI from a single process. Open **http://localhost:8000**. Everything else (wallet, markets, agent, risk,
settings) is done in the browser.

| Command | What it does |
|---|---|
| `./start.sh` | Production mode (single process, port 8000) |
| `./start.sh --rebuild` | Force a fresh UI build first |
| `./start.sh dev` | Development: backend with auto-reload (8000) + Vite hot-reload UI (http://localhost:5173) |
| `HOST=0.0.0.0 PORT=9000 ./start.sh` | Change bind address / port |

Manual equivalent:
```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd ../frontend && npm install && npm run build
cd ../backend && .venv/bin/uvicorn app.main:app --port 8000
```

## On a Mac (step by step)
1. Install the tools once (Terminal). The Python that ships with macOS is too old (3.9), so use Homebrew:
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"   # skip if you have brew
   brew install python@3.12 node
   ```
   Open a **new** Terminal window afterwards. (`python@3.12` provides `python3.12`; the launcher finds it by itself.)
2. Get the code on the right branch:
   ```bash
   git clone -b claude/kind-dirac-p026fb https://github.com/Magagna999/CryptoZen && cd CryptoZen
   ```
3. Start it: `./start.sh` — or **double-click `start.command`** in Finder (first time: right-click -> Open).
   If you get "permission denied": `chmod +x start.sh start.command`.
4. Use **Chrome, Brave, Edge or Firefox** for the wallet: MetaMask does not exist for Safari. On a Mac the launcher opens the first of
   those it finds (`BROWSER_APP="Brave Browser" ./start.sh` to choose). Otherwise open http://localhost:8000 yourself in one of them.
5. The launcher keeps the Mac from idle-sleeping while it runs (`caffeinate`), because sleep pauses the agent and the data recording.
   Closing the lid still sleeps the Mac. Keep it plugged in and the lid open (or use an external display) for long recordings.
6. macOS may ask "Do you want the application Python to accept incoming network connections?": the server only listens on localhost,
   so either answer is fine.

## If it does not start
Run the built-in diagnosis and read the output (it also tells you what to send when asking for help):
```bash
./start.sh --check        # Windows:  start.bat check
```
| Symptom | Cause / fix |
|---|---|
| Only a `README.md`, no `backend/` folder | You are on `main`, which holds no code. Use the feature branch: `git checkout claude/kind-dirac-p026fb` (or clone with `-b claude/kind-dirac-p026fb`) |
| `Python 3.11+ required` | Install Python 3.11-3.13 (Windows: tick "Add python.exe to PATH"). Very new versions (3.14) may lack prebuilt packages |
| `Node.js 18+` missing | Install from https://nodejs.org |
| `port 8000 is already in use` | `PORT=8001 ./start.sh` (Windows: `set PORT_OVERRIDE=8001 & start.bat`) |
| Windows window closes instantly | Use the updated `start.bat` (stays open); or run it from a Command Prompt |
| `pip` build error (C++/Rust compiler) | A dependency has no wheel for your Python version: use Python 3.12 or 3.13 |
| Page opens but "Backend offline" | The server stopped: read the terminal; check `http://localhost:8000/api/health` |
| Markets empty / "Polymarket" red | No internet, VPN or firewall blocking `gamma-api.polymarket.com`; the page shows the error |

## First-run checklist (all in the UI)
1. **Markets** — live crypto markets appear immediately (no key needed).
2. **Settings → Agent** — choose the AI provider (**DeepSeek** or **Anthropic Claude**) and paste its API key to enable AI estimates and the agent. The key is stored only in your local database. Without a key the AI
   pages say *unavailable*; nothing is simulated.
3. **MetaMask Wallet** — connect MetaMask. The page shows what your MetaMask address holds (POL, pUSD, USDC.e, USDC) and, in **Polymarket account**, where your Polymarket funds really live: an *account wallet* that is a different address from MetaMask (cash in pUSD + positions value). If it is not found automatically, paste the address from your polymarket.com profile menu in Settings → Wallet. Then press **Run wallet test**: it checks browser, connection, network, balance reads, a no-gas signature and backend verification, and tells you where and why it stops.
4. **Settings → Risk limits** — set the paper bankroll and limits.
5. **AI Agent → Start**, or open any market → **Analyze with AI** / **Propose trade**.
6. **Transactions** — review the risk checks and **Authorize with MetaMask**.

## Configuration (`.env`)
See [`.env.example`](.env.example). All optional: `DATABASE_URL` (PostgreSQL: `docker compose up -d db`),
`DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL` (default `deepseek-flash`), `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `ETHERSCAN_API_KEY` (on-chain tx history), `GAMMA_API_URL`, `CORS_ORIGINS`.
Preferences, limits and filters are edited in **Settings** and stored in the database.

## What is real, and what is not (please read)
**Real and verified against live Polymarket data**
- 1,900+ open crypto markets, YES/NO token IDs, prices, spreads, liquidity, volume, resolution dates, order books,
  price history, public trades/holders, and live WebSocket quotes.
- EIP-712 authorization signed in MetaMask and **cryptographically verified server-side** (signer must match the
  connected address; replay, wrong signer, wrong chain are rejected). Tested.
- Risk engine (position size, exposure, concentration, daily loss, open positions, spread, emergency stop), enforced
  at proposal time and again at authorization time, plus slippage check against the live ask.
- Settlement when Polymarket marks a market resolved; Brier score, log loss, calibration, win rate and drawdown are
  computed only from real resolved outcomes (empty until some resolve).

**Not implemented / limitations**
- **Execution is paper trading only.** An authorized trade is filled in a local ledger at the live ask. Placing real
  orders needs Polymarket CLOB L1/L2 authentication and a funded account; the *Live* mode is shown as unavailable
  rather than faked. Your funds are never moved and no private key touches the app.
- AI estimates require your own key (DeepSeek or Anthropic). Request formats are verified against the official docs and
  covered by mocked tests, and the real DeepSeek endpoint was reached (authentication error path), but **no successful live
  LLM call has been made** — verify with your key (Settings -> Agent, then Markets -> Analyze with AI).
- The agent only **proposes**; it never executes without your signature.
- PostgreSQL is supported by configuration (SQLAlchemy/psycopg) but was **not exercised** in testing (SQLite was).
- Only 2-outcome markets are supported (multi-outcome markets are skipped and counted).
- Not financial advice; LLM probabilities are not guaranteed to be calibrated — Analytics shows how well they do.

## Research & data
See [`docs/RESEARCH.md`](docs/RESEARCH.md): historical study (no edge found for spot/barrier/money-flow vs the Polymarket price on crypto-threshold markets), data download scripts, and the in-app **prospective recording** (Settings -> Data recording) that collects executable-price data for a proper forward test.

## What the agent looks at, and how it saves tokens
Markets are classified into three **strategy profiles** (Settings -> Agent): *Events & regulation* (LLM on, 1-365 days),
*Price thresholds* and *Short up/down* (record data only, **no tokens**: the historical study found no edge there).
Before any LLM call, a free planning step (`Agent -> Preview next cycle`) skips: record-only profiles, markets already held
or with a pending proposal, markets whose risk room is used up, unchanged markets (re-asked only if the price moved >= 5 points
or after 24h), further variants of an already-picked event/correlated group, recently failed calls (back-off), and
everything beyond the **daily call budget** (default 100). If nothing can be traded (emergency stop, drawdown, max open
positions, daily loss, no cash) the cycle makes zero calls. Every LLM call is logged. Data recording continues for all kinds.

## News for event markets
For **event** markets (regulation, launches, company actions) the agent first reads recent **headlines** (free sources: Google News
RSS and Cointelegraph RSS verified; GDELT implemented but not reachable from the build sandbox, so unverified). Each headline carries its
publication time (UTC); results are cached per market (6h), requests are spaced and a source that errors rests for 15 minutes.
Headlines that mention odds / prediction markets / Polymarket are dropped so the AI never sees the market's own price. Preview what the AI
would read in any market's detail window (**News the AI would read**, free of AI cost). To measure whether news help, ~20% of agent analyses
also run a **control without news** (stored, never traded); **Analytics -> Do news help the AI?** compares both against the real outcomes
once markets resolve (needs >= 30 resolved pairs on 15+ markets; event markets resolve slowly). Settings -> Agent -> News.
Headlines are public information the market has probably already priced in: whether they give an edge is exactly what that test decides.

## Money-management rules (all editable in Settings, enforced at proposal AND again at signature)
| Rule | Default | Notes |
|---|---|---|
| Stake sizing | **fixed $15** | Kelly is opt-in: it trusts the model's edge/confidence, which are not proven calibrated |
| Edge after fees | min 5 pp | Polymarket taker fee `shares x rate x p x (1-p)` (rate per market from Gamma, e.g. 0.01 crypto); makers pay none |
| Position size / cash | $100 / available | |
| Total exposure / single market | 50% / 25% of equity | |
| **Correlated group** | **10%** | same asset + same resolution day (BTC>90k, >95k...) counts as one bet |
| **Book depth** | **10%** | order size vs. depth within 5c of the touch; unknown depth = no trade |
| **Asset, all dates** | **25%** | total exposure to one asset across every resolution day (BTC Dec + BTC Jan) |
| **Drawdown** | **15%** from peak | reaching it engages the emergency stop **automatically** and stops the agent |
| Open positions / daily loss | 10 / $100 | |
The agent clamps its stake to the smallest remaining room instead of just being rejected.

**Automatic exits** (paper mode, Settings -> Risk limits): stop-loss 50% of cost, take-profit (off), and closing *losing*
positions 12h before resolution. Triggers use the mid price (a wide spread alone never fires); the exit executes at the bid
minus the taker fee, is logged with its reason and notified. Exits also run during an emergency stop. In a binary market the
price can jump to 0 or 1, so a stop cannot guarantee a maximum loss, and no research here shows that stops add value.
In a future live mode exits would have to be proposed for your signature (live execution is not implemented).

## Tests
```bash
cd backend && .venv/bin/python -m pytest -q          # 150 tests, no network (mocked HTTP + fake WebSocket server)
                                                     # research tests need `pip install -r requirements-research.txt`, otherwise they are skipped
cd backend && .venv/bin/python -m scripts.verify_polymarket   # live smoke test of all Polymarket endpoints
cd backend && .venv/bin/python -m scripts.scan_ladders_live     # strike-ladder consistency at executable prices (also runs inside the app)
cd frontend && npm run typecheck
cd frontend && node e2e/flow.cjs                     # browser E2E with an injected test wallet (needs the app running)
cd frontend && node e2e/wallet-test.cjs              # E2E of the 'Test wallet' diagnostic (ok / rejected / not connected)
cd frontend && node e2e/wallet-page.cjs              # E2E of balances + Polymarket account card (3 situations)
```

## Continuous integration
`.github/workflows/ci.yml` runs on every push/PR: backend with pinned versions (`backend/requirements-ci.lock`, Python 3.13, plus a
second run under `TZ=Europe/Rome` to catch time-zone bugs), backend with the latest dependencies (Python 3.12), lint (`ruff`),
frontend typecheck + production build, and launcher-script checks. The browser E2E scripts are not in CI (they need Playwright and
live Polymarket data); run them locally.

## Layout
```
backend/app/polymarket/   read-only Polymarket clients (gamma, clob, data_api, stream) — no wallet code
backend/app/services/     decision logic, agent loop, transactions (EIP-712), risk, portfolio, analytics
backend/app/api.py        REST API (OpenAPI docs at http://localhost:8000/docs)
frontend/src/             design system (components/ui.tsx, index.css tokens), layout, 10 pages
```
