import { Bot, TrendingUp } from "lucide-react";
import { Link } from "react-router-dom";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AIBadge, Async, Badge, Card, CardBody, CardHeader, ChartTip, Empty, PageHeader, Stat, Table, Td, Th, Button } from "../components/ui";
import { ago, cents, pct, pctRaw, signedUsd, tone, usd, usdC } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { AgentState, Decision, Market, Portfolio } from "../lib/types";

interface Dash { portfolio: Portfolio; active_markets: number; pending_transactions: number; agent: AgentState; decisions: Decision[]; top_markets: Market[] }

export default function Dashboard() {
  const dash = useApi<Dash>("/dashboard");
  const eq = useApi<{ ts: string; equity: number }[]>("/portfolio/equity");
  const d = dash.data, p = d?.portfolio;
  return (
    <>
      <PageHeader title="Dashboard" sub="Portfolio, markets and AI agent at a glance" right={p && <Badge tone={p.mode === "live" ? "neg" : "warn"}>{p.mode === "live" ? "LIVE" : "PAPER TRADING"}</Badge>} />
      {dash.error && !d ? <Card><Async q={dash} children={() => null} /></Card> : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
            <Stat label="Total portfolio value" value={p ? usd(p.equity) : "…"} sub={p && <>Started with {usd(p.starting_capital, 0)}</>} />
            <Stat label="Available balance" value={p ? usd(p.cash) : "…"} sub={p && <>{usd(p.positions_value)} in positions</>} />
            <Stat label="Daily performance" value={p ? signedUsd(p.daily_pnl) : "…"} delta={p?.daily_pnl} sub={p && pctRaw(p.daily_pnl_pct)} />
            <Stat label="Total P&L" value={p ? signedUsd(p.total_pnl) : "…"} delta={p?.total_pnl} sub={p && `${pctRaw(p.total_pnl_pct)} · realized ${signedUsd(p.realized_pnl)}`} />
          </div>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
            <Stat label="Open positions" value={p?.open_positions ?? "…"} sub={<Link className="text-info hover:underline" to="/portfolio">View portfolio →</Link>} />
            <Stat label="Active markets" value={d?.active_markets ?? "…"} sub="Crypto, tradable on Polymarket" />
            <Stat label="Pending transactions" value={d?.pending_transactions ?? "…"} sub={<Link className="text-info hover:underline" to="/transactions">Review →</Link>} />
            <Card className="p-5"><div className="label">AI agent</div><div className="mt-2.5 flex items-center gap-2">{d?.agent.running ? <Badge tone="ai" dot>Running</Badge> : <Badge>Stopped</Badge>}<span className="text-mute text-[12px]">{d?.agent.cycles ?? 0} cycles</span></div><div className="text-mute text-[12px] mt-2 truncate">{d?.agent.current ? `Analyzing: ${d.agent.current.question}` : d?.agent.last_cycle_at ? `Last cycle ${ago(d.agent.last_cycle_at)}` : "No cycle run yet"}</div></Card>
          </div>
          <div className="grid xl:grid-cols-3 gap-5">
            <Card className="xl:col-span-2">
              <CardHeader title="Equity curve" sub="Mark-to-market portfolio value" />
              <div className="h-72 px-2 pb-3">
                <Async q={eq} empty={{ when: (x) => x.length < 2, node: <Empty icon={<TrendingUp size={20} />} title="Equity history is building" sub="A snapshot is stored every few minutes while the backend runs. The curve appears after the second one." /> }} skeleton={4}>
                  {(x) => (<ResponsiveContainer><AreaChart data={x}>
                    <defs><linearGradient id="eq" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="rgb(var(--pos))" stopOpacity={0.3} /><stop offset="100%" stopColor="rgb(var(--pos))" stopOpacity={0} /></linearGradient></defs>
                    <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="ts" tickFormatter={(t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} minTickGap={50} />
                    <YAxis domain={["auto", "auto"]} tickFormatter={(v) => usdC(v)} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={56} />
                    <Tooltip content={<ChartTip fmt={usd} />} /><Area dataKey="equity" name="Equity" stroke="rgb(var(--pos))" strokeWidth={2} fill="url(#eq)" isAnimationActive={false} />
                  </AreaChart></ResponsiveContainer>)}
                </Async>
              </div>
            </Card>
            <Card>
              <CardHeader title="Recent AI decisions" ai right={<Link to="/agent" className="text-info text-[12px] hover:underline">All →</Link>} />
              <Async q={dash} empty={{ when: (x) => !x.decisions.length, node: <Empty icon={<Bot size={20} />} title="No decisions yet" sub={d?.agent.running ? "The agent will record its first analysis shortly." : "Start the AI agent (needs an Anthropic API key) or analyze a market manually."} action={<Link to="/agent"><Button variant="ai" size="sm">Open AI Agent</Button></Link>} /> }} skeleton={4}>
                {(x) => <div className="divide-y divide-line/60">{x.decisions.slice(0, 6).map((r) => (
                  <div key={r.id} className="px-5 py-3"><div className="truncate font-medium text-[13px]">{r.question}</div>
                    <div className="flex items-center gap-2 mt-1.5 text-[12px]"><Badge tone={r.action === "HOLD" ? "mute" : "ai"}>{r.action.replace("_", " ")}</Badge><span className="text-mute">AI {pct(r.p_model, 0)} · mkt {pct(r.p_market, 0)}</span><span className={`num ml-auto ${tone(r.edge)}`}>{(r.edge * 100).toFixed(1)}%</span></div></div>))}</div>}
              </Async>
            </Card>
          </div>
          <Card>
            <CardHeader title="Most active markets" sub="By 24h volume" right={<Link to="/markets" className="text-info text-[12px] hover:underline">All markets →</Link>} />
            <Async q={dash} empty={{ when: (x) => !x.top_markets.length, node: <Empty title="No market data" sub="Polymarket data has not loaded yet." /> }} skeleton={5}>
              {(x) => <Table><thead><tr><Th>Market</Th><Th right>YES</Th><Th right>Liquidity</Th><Th right>24h volume</Th><Th right>Spread</Th></tr></thead><tbody>
                {x.top_markets.map((m) => <tr key={m.id}><Td className="max-w-[460px] truncate">{m.question}</Td><Td right mono className="text-pos">{cents(m.yes_price)}</Td><Td right mono>{usdC(m.liquidity)}</Td><Td right mono>{usdC(m.volume_24h)}</Td><Td right mono>{m.spread.toFixed(3)}</Td></tr>)}</tbody></Table>}
            </Async>
          </Card>
        </div>
      )}
    </>
  );
}
