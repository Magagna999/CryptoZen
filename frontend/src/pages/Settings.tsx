import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { Async, Badge, Button, Card, CardBody, CardHeader, Field, Input, PageHeader, Segmented, Select, Switch } from "../components/ui";
import { useAction, useApi, usePrefs, useToast } from "../lib/hooks";
import { ago, dateTime } from "../lib/format";
import type { Settings } from "../lib/types";

type Sec = "wallet" | "agent" | "risk" | "filters" | "recording" | "notifications" | "preferences";
interface Rec { enabled: boolean; interval_minutes: number; top_n: number; snapshots: number; markets: number; labelled: number; last_at: string | null; last_errors: string[] | null }
type Rule = { min?: number; max?: number; int?: boolean; gt?: number };
const RULES: Record<string, Rule> = {
  "agent.interval_minutes": { min: 1, max: 1440, int: true }, "agent.markets_per_cycle": { min: 1, max: 25, int: true }, "agent.reanalyze_after_minutes": { min: 5, max: 10080, int: true },
  "agent.min_edge": { min: 0, max: 0.5 }, "agent.min_confidence": { min: 0, max: 1 }, "agent.kelly_fraction": { gt: 0, max: 1 }, "agent.fixed_stake_usd": { gt: 0 }, "agent.daily_call_budget": { min: 0, int: true }, "agent.reanalyze_min_move": { min: 0, max: 0.5 }, "agent.reanalyze_min_gap_minutes": { min: 1, int: true },
  "news.lookback_days": { min: 1, max: 30, int: true }, "news.max_items": { min: 1, max: 15, int: true }, "news.cache_hours": { min: 0.1, max: 72 }, "news.control_share": { min: 0, max: 1 },
  "profiles.events.min_days": { min: 0 }, "profiles.events.max_days": { gt: 0 }, "profiles.price.min_days": { min: 0 }, "profiles.price.max_days": { gt: 0 }, "profiles.updown.min_days": { min: 0 }, "profiles.updown.max_days": { gt: 0 }, "agent.max_slippage": { min: 0, max: 0.3 },
  "risk.starting_capital": { gt: 0 }, "risk.max_position_usd": { gt: 0 }, "risk.max_exposure_pct": { gt: 0, max: 100 }, "risk.max_daily_loss_usd": { gt: 0 }, "risk.max_market_concentration_pct": { gt: 0, max: 100 }, "risk.max_open_positions": { min: 1, max: 200, int: true }, "risk.max_group_pct": { gt: 0, max: 100 }, "risk.max_asset_pct": { gt: 0, max: 100 }, "exits.stop_loss_pct": { min: 0, max: 100 }, "exits.take_profit_pct": { min: 0 }, "exits.pre_resolution_hours": { min: 0 }, "risk.max_depth_pct": { gt: 0, max: 100 }, "risk.max_drawdown_pct": { gt: 0, max: 100 },
  "filters.min_liquidity": { min: 0 }, "filters.min_volume": { min: 0 }, "filters.max_spread": { min: 0, max: 1 }, 
  "recording.interval_minutes": { min: 5, max: 1440, int: true }, "recording.top_n": { min: 1, max: 100, int: true }, "recording.min_liquidity": { min: 0 },
  "preferences.refresh_seconds": { min: 5, max: 300, int: true }, "preferences.currency_decimals": { min: 0, max: 4, int: true },
};
function validate(path: string, v: unknown): string | null {
  const r = RULES[path];
  if (!r) return null;
  const n = Number(v);
  if (v === "" || Number.isNaN(n)) return "Enter a number";
  if (r.int && !Number.isInteger(n)) return "Must be a whole number";
  if (r.gt != null && n <= r.gt) return `Must be greater than ${r.gt}`;
  if (r.min != null && n < r.min) return `Minimum ${r.min}`;
  if (r.max != null && n > r.max) return `Maximum ${r.max}`;
  return null;
}

export default function SettingsPage() {
  const q = useApi<Settings>("/settings", { live: false });
  const [s, setS] = useState<Settings | null>(null);
  const [sec, setSec] = useState<Sec>("wallet");
  const [key, setKey] = useState("");
  const rec = useApi<Rec>("/recording", { enabled: true });
  const capture = useAction(() => api.post<{ captured?: number }>("/recording/capture"), [["/recording"]], (r) => toast(`Recorded ${r.captured ?? 0} market snapshots`, "success"));
  const { toast } = useToast();
  const { setTheme } = usePrefs();
  useEffect(() => { if (q.data && !s) setS(q.data); }, [q.data]); // eslint-disable-line
  const save = useAction((v: Settings) => api.put<Settings>("/settings", v), [["/settings"], ["/health"], ["/risk"], ["/portfolio"]], (r) => { setS(r); setTheme(r.preferences.theme); toast("Settings saved", "success"); });
  const saveKey = useAction((v: { provider: string; value: string }) => api.put(`/settings/secret/${v.provider}`, { value: v.value }), [["/settings"], ["/health"], ["/agent"]], () => { setKey(""); toast("API key stored locally", "success"); });

  const set = (path: string, v: unknown) => setS((cur) => {
    if (!cur) return cur;
    const next: any = structuredClone(cur), parts = path.split(".");
    let o = next;
    for (const p of parts.slice(0, -1)) o = o[p];
    o[parts[parts.length - 1]] = v;
    return next as Settings;
  });
  const get = (path: string) => path.split(".").reduce((o: any, k) => o?.[k], s);
  const num = (path: string, label: string, hint?: string, step = "any") => (
    <Field label={label} hint={hint} error={validate(path, get(path))}>
      <Input type="number" step={step} value={get(path) ?? ""} onChange={(e) => set(path, e.target.value === "" ? "" : Number(e.target.value))} />
    </Field>
  );
  const sw = (path: string, label: string, sub?: string) => (
    <div className="flex items-center justify-between gap-4 py-3 border-b border-line/60 last:border-0">
      <div><div className="font-medium">{label}</div>{sub && <div className="text-mute text-[12px]">{sub}</div>}</div>
      <Switch label={label} checked={!!get(path)} onChange={(v) => set(path, v)} />
    </div>
  );
  const invalid = s ? Object.keys(RULES).some((p) => validate(p, get(p))) : false;
  const addrErr = s && ((s.wallet.allowed_address && !/^0x[0-9a-fA-F]{40}$/.test(s.wallet.allowed_address)) || (s.wallet.account_wallet && !/^0x[0-9a-fA-F]{40}$/.test(s.wallet.account_wallet))) ? "Not a valid 0x address" : null;
  const dirty = !!s && !!q.data && JSON.stringify({ ...s, secrets: 0 }) !== JSON.stringify({ ...q.data, secrets: 0 });

  return (
    <>
      <PageHeader title="Settings" sub="Everything is stored locally in the application database"
        right={<Button variant="primary" disabled={!dirty || invalid || !!addrErr} loading={save.isPending} onClick={() => s && save.mutate(s)}>Save changes</Button>} />
      <Async q={q} skeleton={6}>{() => s && (
        <div className="space-y-5">
          <Segmented value={sec} onChange={setSec} options={[{ value: "wallet", label: "Wallet" }, { value: "agent", label: "Agent" }, { value: "risk", label: "Risk limits" }, { value: "filters", label: "Market filters" }, { value: "recording", label: "Data recording" }, { value: "notifications", label: "Notifications" }, { value: "preferences", label: "Preferences" }]} />

          {sec === "wallet" && (
            <Card><CardHeader title="Wallet & execution" /><CardBody className="grid md:grid-cols-2 gap-5">
              <Field label="Execution mode" hint="Live on-chain order placement through Polymarket's CLOB is not implemented yet.">
                <Select value={s.wallet.execution_mode} onChange={(e) => set("wallet.execution_mode", e.target.value)}>
                  <option value="paper">Paper trading (simulated fills at live prices)</option><option value="live" disabled>Live trading — unavailable</option>
                </Select>
              </Field>
              <Field label="Signing network" hint="Chain used in the EIP-712 authorization domain">
                <Select value={s.wallet.default_chain_id} onChange={(e) => set("wallet.default_chain_id", Number(e.target.value))}>
                  <option value={137}>Polygon (137) — Polymarket</option><option value={1}>Ethereum (1)</option>
                </Select>
              </Field>
              <Field label="Polymarket account wallet (optional)" hint="The address shown in your polymarket.com profile menu. Polymarket holds funds and positions there, not in the MetaMask address. Leave empty to look it up automatically." error={s.wallet.account_wallet && !/^0x[0-9a-fA-F]{40}$/.test(s.wallet.account_wallet) ? "Not a valid 0x address" : null}>
                <Input className="font-mono text-[12px]" placeholder="0x…" value={s.wallet.account_wallet} onChange={(e) => set("wallet.account_wallet", e.target.value.trim())} />
              </Field>
              <Field label="Allowed signer address (optional)" hint="If set, only this address can authorize transactions" error={addrErr}>
                <Input className="font-mono text-[12px]" placeholder="0x…" value={s.wallet.allowed_address} onChange={(e) => set("wallet.allowed_address", e.target.value.trim())} />
              </Field>
            </CardBody></Card>
          )}

          {sec === "agent" && (<>
            <Card><CardHeader ai title="Agent configuration" /><CardBody className="grid md:grid-cols-3 gap-5">
              {num("agent.interval_minutes", "Cycle interval (min)", "How often the agent runs", "1")}
              {num("agent.markets_per_cycle", "Markets per cycle", "Each costs one LLM call", "1")}
              {num("agent.reanalyze_after_minutes", "Re-analyze at most after (min)", "Even if the price did not move", "60")}
              {num("agent.reanalyze_min_move", "…or sooner if the price moved by", "0.05 = 5 points since the last analysis", "0.01")}
              {num("agent.reanalyze_min_gap_minutes", "Minimum gap between analyses (min)", undefined, "5")}
              {num("agent.daily_call_budget", "Daily LLM call budget", "Per rolling 24h; 0 = unlimited", "10")}
              <Field label="Stake sizing" hint={s.agent.sizing_mode === "fixed" ? "Recommended until an edge is proven out-of-sample" : "Kelly trusts the model's edge and confidence — risky while uncalibrated"}>
                <Select value={s.agent.sizing_mode} onChange={(e) => set("agent.sizing_mode", e.target.value)}><option value="fixed">Fixed stake (recommended)</option><option value="kelly">Fractional Kelly</option></Select>
              </Field>
              {s.agent.sizing_mode === "fixed" ? num("agent.fixed_stake_usd", "Fixed stake (USD)", "Per proposal; still capped by every risk limit", "1") : num("agent.kelly_fraction", "Kelly fraction", "Fraction of full Kelly to stake", "0.05")}
              {num("agent.min_edge", "Minimum edge (after fees)", "0.05 = 5 percentage points", "0.01")}
              {num("agent.min_confidence", "Minimum confidence", "0–1", "0.05")}
              {num("agent.max_slippage", "Max slippage", "Fill vs. limit price", "0.005")}
            </CardBody></Card>
            <Card>
              <CardHeader ai title="News for event markets" sub="Before estimating an event market (regulation, launches, company actions) the agent reads recent headlines. Free public sources; headlines only, with their publication time. Headlines that mention betting odds or prediction markets are dropped so the AI never sees the market's own price." right={get("news.enabled") ? <Badge tone="ai" dot>On</Badge> : <Badge>Off</Badge>} />
              <CardBody className="space-y-5">
                {sw("news.enabled", "Use news", "Only for event markets; price markets never fetch news")}
                <div>
                  <div className="label mb-2">Sources</div>
                  <div className="flex flex-wrap gap-5">
                    {([["google", "Google News (search)", "verified"], ["cointelegraph", "Cointelegraph (crypto feed)", "verified"], ["gdelt", "GDELT (open news API)", "not verified here"]] as const).map(([id, label, note]) => (
                      <label key={id} className="flex items-center gap-2 text-[12.5px]"><Switch label={label} checked={(s.news.providers ?? []).includes(id)} onChange={(v) => set("news.providers", v ? [...s.news.providers, id] : s.news.providers.filter((x) => x !== id))} />{label} <span className="text-faint">· {note}</span></label>))}
                  </div>
                </div>
                <div className="grid md:grid-cols-4 gap-5">
                  {num("news.lookback_days", "Look back (days)", undefined, "1")}{num("news.max_items", "Max headlines", "Per analysis", "1")}{num("news.cache_hours", "Cache (hours)", "Per market; sources are rate-limited", "1")}
                  {num("news.control_share", "Control share", "Fraction of agent analyses also run WITHOUT news (never traded) to measure whether news help. 0 = off; costs extra calls", "0.05")}
                </div>
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Strategy profiles" sub="What the agent looks at, per kind of market. A profile with “Analyze with AI” off only records data and never spends tokens. Price markets are off by default: the historical study found no edge there." />
              <CardBody className="space-y-5">
                {([["events", "Events & regulation", "Regulation, launches, valuations, company actions. Weeks to months. The only kind where an LLM with news could plausibly help."], ["price", "Price thresholds", "“Will BTC dip to $X / be above $Y”. Efficiently priced in our tests; LLMs lack live spot data."], ["updown", "Short up/down", "5–15 minute candles. Pure noise for an LLM: record only."]] as const).map(([k, title, sub]) => (
                  <div key={k} className="rounded-xl bg-raised/50 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-3"><div><div className="font-medium">{title}</div><div className="text-mute text-[12px] max-w-xl">{sub}</div></div>
                      <div className="flex items-center gap-6"><label className="flex items-center gap-2 text-[12.5px]"><Switch label={`${title} enabled`} checked={!!get(`profiles.${k}.enabled`)} onChange={(v) => set(`profiles.${k}.enabled`, v)} />Enabled</label>
                        <label className="flex items-center gap-2 text-[12.5px]"><Switch label={`${title} use AI`} checked={!!get(`profiles.${k}.use_llm`)} onChange={(v) => set(`profiles.${k}.use_llm`, v)} /><span className={get(`profiles.${k}.use_llm`) ? "text-ai" : "text-mute"}>Analyze with AI (tokens)</span></label></div></div>
                    <div className="grid grid-cols-2 gap-5 mt-3 max-w-md">{num(`profiles.${k}.min_days`, "From (days to resolution)", undefined, "1")}{num(`profiles.${k}.max_days`, "To (days)", undefined, "1")}</div>
                  </div>))}
              </CardBody>
            </Card>
            <Card>
              {(() => {
                const prov = s.agent.provider;
                const label = prov === "deepseek" ? "DeepSeek" : "Anthropic Claude";
                const configured = prov === "deepseek" ? q.data?.secrets?.deepseek_configured : q.data?.secrets?.anthropic_configured;
                const defModel = prov === "deepseek" ? "deepseek-flash" : "claude-sonnet-5-5";
                return (<>
                  <CardHeader ai title="AI provider" sub="Which LLM produces the probability estimates. With no key there are no AI features (nothing is simulated)."
                    right={configured ? <Badge tone="pos">{label} key configured</Badge> : <Badge tone="warn">No {label} key</Badge>} />
                  <CardBody className="space-y-5">
                    <div className="grid md:grid-cols-3 gap-5">
                      <Field label="Provider"><Select value={prov} onChange={(e) => { set("agent.provider", e.target.value); set("agent.model", ""); setKey(""); }}><option value="anthropic">Anthropic Claude</option><option value="deepseek">DeepSeek</option></Select></Field>
                      <Field label="Model" hint={`Empty = default (${defModel})`}><Input className="font-mono text-[12px]" placeholder={defModel} value={s.agent.model} onChange={(e) => set("agent.model", e.target.value.trim())} /></Field>
                      {prov === "deepseek" && <div className="pt-6">{sw("agent.thinking", "Thinking mode", "Slower and costlier; may improve reasoning")}</div>}
                    </div>
                    <p className="text-faint text-[12px]">Changes to provider/model apply after “Save changes”. The key below is stored for the selected provider only.</p>
                    <div className="flex gap-3 items-end">
                      <div className="flex-1"><Field label={`${label} API key`} hint="Stored in the local database, never sent back to the browser"><Input type="password" autoComplete="off" placeholder={prov === "deepseek" ? "sk-…" : "sk-ant-…"} value={key} onChange={(e) => setKey(e.target.value)} /></Field></div>
                      <Button variant="ai" disabled={key.trim().length < 10} loading={saveKey.isPending} onClick={() => saveKey.mutate({ provider: prov, value: key })}>Save key</Button>
                    </div>
                  </CardBody>
                </>);
              })()}
            </Card>
          </>)}

          {sec === "risk" && (
            <Card><CardHeader title="Risk limits" /><CardBody className="grid md:grid-cols-3 gap-5">
              {num("risk.starting_capital", "Starting capital (USD)", "Paper bankroll", "100")}
              {num("risk.max_position_usd", "Max position size (USD)")}
              {num("risk.max_exposure_pct", "Max total exposure (%)")}
              {num("risk.max_daily_loss_usd", "Max daily loss (USD)")}
              {num("risk.max_market_concentration_pct", "Max single-market concentration (%)")}
              {num("risk.max_open_positions", "Max open positions", undefined, "1")}
              {num("risk.max_group_pct", "Max per correlated group (%)", "Same asset resolving the same day = one bet")}
              {num("risk.max_asset_pct", "Max per asset, all dates (%)", "Total exposure to e.g. BTC across every resolution day")}
              {num("risk.max_depth_pct", "Max % of book depth", "Order size vs. liquidity within 5¢ of the touch")}
              {num("risk.max_drawdown_pct", "Max drawdown (%)", "From peak equity; reaching it engages the emergency stop automatically")}
            </CardBody>
              <div className="px-5 pb-5 text-[12.5px] text-mute">Emergency stop is controlled from the red button in the top bar or the Risk Management page (not from this form, so a stale page can never switch it off). Releasing it starts a fresh drawdown baseline.</div>
            </Card>
          )}
          {sec === "risk" && (
            <Card><CardHeader title="Automatic exits" sub="Paper mode. Triggers use the mid price (a wide spread alone never triggers); the exit is executed at the bid minus the taker fee. In a binary market the price can jump to 0 or 1, so a stop cannot guarantee a maximum loss. Set a value to 0 to disable that rule." />
              <CardBody>
                {sw("exits.enabled", "Enable automatic exits", "Also runs during an emergency stop (it only reduces risk)")}
                <div className="grid md:grid-cols-3 gap-5 pt-4">
                  {num("exits.stop_loss_pct", "Stop-loss (% of cost)", "Close when the position lost this much", "5")}
                  {num("exits.take_profit_pct", "Take-profit (% of cost)", "0 = off", "5")}
                  {num("exits.pre_resolution_hours", "Exit losing positions this many hours before resolution", "0 = off", "1")}
                </div>
              </CardBody>
            </Card>
          )}

          {sec === "filters" && (
            <Card><CardHeader title="Market filters" sub="Tradability filters applied to every profile (the horizon is set per profile in the Agent tab)" /><CardBody className="grid md:grid-cols-3 gap-5">
              {num("filters.min_liquidity", "Min liquidity (USD)")}
              {num("filters.min_volume", "Min total volume (USD)")}
              {num("filters.max_spread", "Max spread", "0.05 = 5¢", "0.01")}
              <Field label="Keywords (optional)" hint="Comma-separated; market must contain one">
                <Input className="font-sans" placeholder="bitcoin, ethereum" value={s.filters.keywords} onChange={(e) => set("filters.keywords", e.target.value)} />
              </Field>
            </CardBody></Card>
          )}

          {sec === "recording" && (<>
            <Card>
              <CardHeader title="Data recording" sub="Stores order book, spread, depth, recent money flow and spot price for the most-traded markets, then labels each snapshot with the real outcome. This is the only way to test executable prices honestly: Polymarket keeps no historical order books."
                right={rec.data?.enabled ? <Badge tone="pos" dot>Recording</Badge> : <Badge>Off</Badge>} />
              <CardBody>
                {sw("recording.enabled", "Record market snapshots", "Runs in the background while the app is open; does not need the AI key")}
                <div className="grid md:grid-cols-3 gap-5 pt-4">
                  {num("recording.interval_minutes", "Interval (min)", "How often to record", "5")}
                  {num("recording.top_n", "Markets per sweep", "Most-traded first", "1")}
                  {num("recording.min_liquidity", "Min liquidity (USD)")}
                </div>
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Recorded so far" right={<><Button size="sm" loading={capture.isPending} onClick={() => capture.mutate(undefined as never)}>Record now</Button><a href="/api/recording/export.csv"><Button size="sm" variant="primary">Export CSV</Button></a></>} />
              <CardBody>
                <div className="grid sm:grid-cols-4 gap-3">
                  {[["Snapshots", rec.data?.snapshots ?? "…"], ["Markets", rec.data?.markets ?? "…"], ["Labelled with outcome", rec.data?.labelled ?? "…"], ["Last recorded", rec.data?.last_at ? ago(rec.data.last_at) : "never"]].map(([l, v]) => (
                    <div key={l as string} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num text-[18px] font-semibold mt-1">{v}</div></div>))}
                </div>
                {rec.data?.last_errors && rec.data.last_errors.length > 0 && <p className="text-warn text-[12px] mt-3">Last snapshot had partial data: {rec.data.last_errors.join("; ")}</p>}
                <p className="text-mute text-[12px] mt-3">Snapshots are labelled automatically once Polymarket marks the market resolved. A meaningful test needs weeks of data: leave the app running.</p>
              </CardBody>
            </Card>
          </>)}

          {sec === "notifications" && (
            <Card><CardHeader title="Notifications" /><CardBody>
              {sw("notifications.in_app", "In-app notifications")}
              {sw("notifications.on_proposal", "AI proposals")}
              {sw("notifications.on_risk", "Risk alerts")}
              {sw("notifications.on_transaction", "Transaction updates")}
              <div className="flex items-center justify-between gap-4 py-3 border-b border-line/60">
                <div><div className="font-medium">Browser notifications</div>
                  <div className="text-mute text-[12px]">Native desktop pop-ups while the app is open{typeof Notification !== "undefined" ? ` (permission: ${Notification.permission})` : ""}</div></div>
                <Switch label="Browser notifications" checked={s.notifications.browser} onChange={async (v) => {
                  if (v && "Notification" in window && Notification.permission !== "granted") {
                    const p = await Notification.requestPermission();
                    if (p !== "granted") { toast("Browser permission denied", "error"); return; }
                  }
                  set("notifications.browser", v);
                }} />
              </div>
              <div className="pt-4 max-w-xs">
                <Field label="Minimum severity">
                  <Select value={s.notifications.min_severity} onChange={(e) => set("notifications.min_severity", e.target.value)}>
                    <option value="info">Info and above</option><option value="warning">Warnings and above</option><option value="critical">Critical only</option>
                  </Select>
                </Field>
              </div>
            </CardBody></Card>
          )}

          {sec === "preferences" && (
            <Card><CardHeader title="Application preferences" /><CardBody className="grid md:grid-cols-3 gap-5">
              <Field label="Theme">
                <Select value={s.preferences.theme} onChange={(e) => { set("preferences.theme", e.target.value); setTheme(e.target.value as "dark" | "light"); }}>
                  <option value="dark">Dark</option><option value="light">Light</option>
                </Select>
              </Field>
              {num("preferences.refresh_seconds", "Live refresh (seconds)", "Polling interval for data", "1")}
              {num("preferences.currency_decimals", "Currency decimals", undefined, "1")}
            </CardBody></Card>
          )}
        </div>
      )}</Async>
    </>
  );
}
