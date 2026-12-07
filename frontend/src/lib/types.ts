export interface Market {
  id: string; condition_id: string; question: string; slug: string | null; event_title: string | null; category: string | null;
  description: string; image: string | null; yes_label: string; no_label: string; yes_token_id: string; no_token_id: string;
  yes_price: number; no_price: number; yes_bid: number; yes_ask: number; no_ask: number; spread: number;
  liquidity: number; volume: number; volume_24h: number; end_date: string | null; active: boolean; closed: boolean;
  accepting_orders: boolean; tick_size: number | null; min_order_size: number | null; resolution_status: string | null;
  assets: string[]; url: string;
  ai?: { p_model: number; edge: number; confidence: number; action: string; at: string } | null;
}
export interface Check { name: string; passed: boolean; detail: string }
export interface Decision {
  id: number; created_at: string; market_id: string; question: string; p_model: number; p_market: number; p_market_now?: number | null;
  edge: number; confidence: number; p_low: number; p_high: number; action: string; size_usd: number; status: string;
  rationale: string; factors: string[]; risk_checks: Check[]; model: string; tx_id: number | null; resolved_outcome: number | null;
  news?: NewsItem[] | null; arm?: string | null;
}
export interface Tx {
  id: number; created_at: string; updated_at: string; market_id: string; question: string; outcome: "YES" | "NO"; price: number;
  size_usd: number; shares: number; status: "proposed" | "awaiting_signature" | "confirmed" | "failed" | "rejected";
  source: string; mode: string; wallet_address: string | null; error: string | null; risk_checks: Check[];
  p_model: number | null; p_market: number | null; fill_price: number | null; fee_usd: number | null; depth_usd: number | null; signed: boolean;
  live_price?: number | null; recheck?: Check[] | null;
}
export interface Portfolio {
  starting_capital: number; cash: number; positions_value: number; equity: number; invested: number; realized_pnl: number;
  unrealized_pnl: number; total_pnl: number; total_pnl_pct: number; daily_pnl: number; daily_pnl_pct: number;
  open_positions: number; closed_positions: number; mode: string;
}
export interface Position {
  id: number; market_id: string; question: string; outcome: string; shares: number; avg_price: number; cost: number; price: number;
  value: number; pnl: number; pnl_pct: number; status: string; opened_at: string; closed_at: string | null; stale: boolean; exit_reason: string | null;
}
export interface AgentState {
  running: boolean; current: { market_id: string; question: string; since: number } | null; last_cycle_at: number | null;
  next_cycle_at: number | null; cycles: number; last_error: string | null;
  estimator?: { available: boolean; provider: string; model: string; reason: string | null }; config?: Record<string, number>;
  emergency_stop?: boolean; idle_reason?: string | null; last_skips?: Record<string, number>;
  usage?: { calls_24h: number; budget: number };
}
export interface SourceStatus {
  markets: number; error: string | null; stale: boolean; age_seconds: number | null; skipped_invalid: number;
  stream: { enabled: boolean; connected: boolean; assets: number; messages: number; reconnects: number; last_error: string | null };
}
export interface Health {
  ok: boolean; mode: string; emergency_stop: boolean; polymarket: SourceStatus; agent: AgentState;
  estimator: { available: boolean; model: string; reason: string | null }; unread_alerts: number;
}
export interface Alert { id: number; created_at: string; severity: "info" | "warning" | "critical"; kind: string; title: string; body: string; read: boolean }
export interface Settings {
  wallet: { allowed_address: string; account_wallet: string; default_chain_id: number; execution_mode: "paper" | "live" };
  profiles: Record<"events" | "price" | "updown", { enabled: boolean; use_llm: boolean; min_days: number; max_days: number }>;
  agent: { daily_call_budget: number; reanalyze_min_move: number; reanalyze_min_gap_minutes: number; sizing_mode: "fixed" | "kelly"; fixed_stake_usd: number; provider: "anthropic" | "deepseek"; model: string; thinking: boolean; interval_minutes: number; markets_per_cycle: number; reanalyze_after_minutes: number; min_edge: number; min_confidence: number; kelly_fraction: number; max_slippage: number };
  risk: { starting_capital: number; max_position_usd: number; max_exposure_pct: number; max_daily_loss_usd: number; max_market_concentration_pct: number; max_open_positions: number; max_group_pct: number; max_asset_pct: number; max_depth_pct: number; max_drawdown_pct: number; emergency_stop: boolean };
  filters: { min_liquidity: number; min_volume: number; max_spread: number; min_days_to_resolution: number; max_days_to_resolution: number; keywords: string };
  notifications: { in_app: boolean; browser: boolean; min_severity: string; on_proposal: boolean; on_risk: boolean; on_transaction: boolean };
  exits: { enabled: boolean; stop_loss_pct: number; take_profit_pct: number; pre_resolution_hours: number };
  news: { enabled: boolean; providers: string[]; lookback_days: number; max_items: number; cache_hours: number; control_share: number };
  recording: { enabled: boolean; interval_minutes: number; top_n: number; min_liquidity: number };
  preferences: { theme: "dark" | "light"; refresh_seconds: number; currency_decimals: number; compact_numbers: boolean };
  secrets?: { anthropic_configured: boolean; deepseek_configured: boolean };
}

export interface Plan {
  idle_reason: string | null; eligible: number; eligible_by_kind: Record<string, number>; skipped: Record<string, number>;
  calls_24h: number; budget: number; budget_left: number | null;
  picks: { id: string; question: string; kind: string; yes_price: number; end_date: string | null; volume_24h: number }[];
}

export interface PolymarketAccount {
  signer: string; account_wallet: string; source: "profile" | "settings"; same_as_signer: boolean;
  portfolio_value: number | null; open_positions: number; open_positions_more: boolean; has_activity: boolean;
}

export interface LadderBest { net: number; gross: number; fees: number; kind: string; end: string; event: string; easy: { id: string; question: string; ask: number }; hard: { id: string; question: string; bid: number } }
export interface LadderStatus {
  now: { markets: number; ladders: number; pairs: number; mid_violations: number; touch_violations: number; profitable: number; best_net: number | null; best: LadderBest[] };
  history: { scans: number; pairs_checked: number; mid_violations: number; touch_violations: number; profitable: number; best_net_ever: number | null; since: string | null };
}

export interface NewsItem { title: string; url: string; source: string; published_at: string; provider: string }
export interface NewsPreview { query: string; terms: string[]; providers: string[]; from_cache: boolean; errors: string[]; used_for_ai: boolean; items: NewsItem[] }
export interface NewsAB {
  pairs: number; resolved: number; pending: number; news_runs: number; no_news_runs: number; min_for_conclusion: number;
  brier_news?: number; brier_control?: number; brier_market?: number; gain_vs_control?: number; gain_ci?: [number, number]; news_vs_market?: number; markets?: number; conclusive?: boolean;
}
