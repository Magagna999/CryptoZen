import { PieChart as PieIcon } from "lucide-react";
import { useState } from "react";
import { Area, AreaChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../lib/api";
import { Async, Badge, Button, Card, CardHeader, ChartTip, Empty, PageHeader, Segmented, Stat, Table, Td, Th } from "../components/ui";
import { cents, dateShort, num, pctRaw, signedUsd, tone, usd, usdC } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { Portfolio, Position } from "../lib/types";

const COLORS = ["#8B7CFF", "#4C8DFF", "#2EBD85", "#F0B90B", "#F6465D", "#38BDF8", "#C084FC", "#94A3B8"];

export default function PortfolioPage() {
  const [tab, setTab] = useState<"open" | "closed">("open");
  const sum = useApi<Portfolio>("/portfolio");
  const pos = useApi<Position[]>(`/portfolio/positions?status=${tab}`, { key: ["/portfolio/positions?status=" + tab] });
  const open = useApi<Position[]>("/portfolio/positions?status=open", { key: ["/portfolio/positions?status=open"] });
  const eq = useApi<{ ts: string; equity: number; cash: number }[]>("/portfolio/equity");
  const exp = useApi<{ total: number; by_market: { question: string; value: number }[]; by_side: { YES: number; NO: number }; cash: number }>("/portfolio/exposure");
  const { toast } = useToast();
  const close = useAction((id: number) => api.post(`/portfolio/positions/${id}/close`), [["/portfolio"], ["/portfolio/positions?status=open"], ["/portfolio/positions?status=closed"], ["/risk"], ["/dashboard"]], () => toast("Position closed at current market price", "success"));
  const p = sum.data;
  const alloc = exp.data ? [...exp.data.by_market.map((m) => ({ name: m.question.slice(0, 40), value: m.value })), { name: "Cash", value: Math.max(0, exp.data.cash) }].filter((x) => x.value > 0.005) : [];
  return (
    <>
      <PageHeader title="Portfolio" sub="Paper-trading ledger marked to live Polymarket prices" />
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-4 mb-5">
        <Stat label="Equity" value={p ? usd(p.equity) : "…"} sub={p && `Cash ${usd(p.cash)}`} />
        <Stat label="Unrealized P&L" value={p ? signedUsd(p.unrealized_pnl) : "…"} delta={p?.unrealized_pnl} sub={p && `${usd(p.positions_value)} market value`} />
        <Stat label="Realized P&L" value={p ? signedUsd(p.realized_pnl) : "…"} delta={p?.realized_pnl} sub={p && `${p.closed_positions} closed`} />
        <Stat label="Total return" value={p ? pctRaw(p.total_pnl_pct) : "…"} delta={p?.total_pnl} sub={p && signedUsd(p.total_pnl)} />
      </div>
      <div className="grid xl:grid-cols-3 gap-5 mb-5">
        <Card className="xl:col-span-2"><CardHeader title="Equity curve" />
          <div className="h-64 px-2 pb-3"><Async q={eq} empty={{ when: (x) => x.length < 2, node: <Empty title="Not enough history yet" sub="Equity snapshots are recorded every few minutes while the backend runs." /> }} skeleton={3}>
            {(x) => <ResponsiveContainer><AreaChart data={x}><defs><linearGradient id="pe" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="rgb(var(--ai))" stopOpacity={0.35} /><stop offset="100%" stopColor="rgb(var(--ai))" stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="ts" tickFormatter={(t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} minTickGap={50} />
              <YAxis domain={["auto", "auto"]} tickFormatter={usdC} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={56} /><Tooltip content={<ChartTip fmt={usd} />} />
              <Area dataKey="equity" name="Equity" stroke="rgb(var(--ai))" strokeWidth={2} fill="url(#pe)" isAnimationActive={false} /></AreaChart></ResponsiveContainer>}</Async></div></Card>
        <Card><CardHeader title="Allocation" sub="By market, incl. cash" />
          <div className="h-64">{alloc.length <= 1 && !open.data?.length ? <Empty icon={<PieIcon size={20} />} title="No positions" sub="Allocation appears once you hold positions." /> : (
            <ResponsiveContainer><PieChart><Pie data={alloc} dataKey="value" nameKey="name" innerRadius={56} outerRadius={88} paddingAngle={2} stroke="none" isAnimationActive={false}>{alloc.map((_, i) => <Cell key={i} fill={alloc[i].name === "Cash" ? "rgb(var(--line))" : COLORS[i % COLORS.length]} />)}</Pie><Tooltip content={<ChartTip fmt={usd} />} /></PieChart></ResponsiveContainer>)}</div></Card>
      </div>
      {exp.data && exp.data.total > 0 && <Card className="mb-5"><CardHeader title="Exposure breakdown" sub="Current market value by side" />
        <div className="px-5 pb-5 grid sm:grid-cols-2 gap-4">{(["YES", "NO"] as const).map((s) => <div key={s} className="rounded-xl bg-raised p-4 flex justify-between"><span><Badge tone={s === "YES" ? "pos" : "neg"}>{s}</Badge></span><span className="num font-semibold">{usd(exp.data!.by_side[s])}</span></div>)}</div></Card>}
      <Card>
        <div className="p-4 border-b"><Segmented value={tab} onChange={setTab} options={[{ value: "open", label: "Open positions" }, { value: "closed", label: "Closed positions" }]} /></div>
        <Async q={pos} empty={{ when: (d) => !d.length, node: <Empty title={tab === "open" ? "No open positions" : "No closed positions"} sub="Positions are created when you authorize a transaction in the Transaction Center." /> }} skeleton={4}>
          {(d) => <Table><thead><tr><Th>Market</Th><Th>Side</Th><Th right>Shares</Th><Th right>Avg</Th><Th right>{tab === "open" ? "Now" : "Exit"}</Th><Th right>Value</Th><Th right>P&L</Th><Th>{tab === "open" ? "Opened" : "Closed"}</Th>{tab === "closed" && <Th>Exit</Th>}{tab === "open" && <Th />}</tr></thead><tbody>
            {d.map((r) => <tr key={r.id}><Td className="max-w-[340px] truncate">{r.question}{r.stale && <Badge tone="warn">stale</Badge>}</Td><Td><Badge tone={r.outcome === "YES" ? "pos" : "neg"}>{r.outcome}</Badge></Td><Td right mono>{num(r.shares)}</Td><Td right mono>{cents(r.avg_price)}</Td><Td right mono>{cents(r.price)}</Td><Td right mono>{usd(r.value)}</Td>
              <Td right mono className={tone(r.pnl)}>{signedUsd(r.pnl)} <span className="text-[11px]">({pctRaw(r.pnl_pct, 1)})</span></Td><Td className="text-mute">{dateShort(tab === "open" ? r.opened_at : r.closed_at)}</Td>{tab === "closed" && <Td className="text-mute max-w-[220px]"><span className="block truncate" title={r.exit_reason ?? ""}>{r.exit_reason ?? "Resolved"}</span></Td>}
              {tab === "open" && <Td><Button size="sm" loading={close.isPending && close.variables === r.id} onClick={() => close.mutate(r.id)}>Close</Button></Td>}</tr>)}</tbody></Table>}
        </Async>
      </Card>
    </>
  );
}
