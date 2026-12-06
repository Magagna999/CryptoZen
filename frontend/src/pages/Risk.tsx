import { ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../lib/api";
import { Async, Badge, Button, Card, CardBody, CardHeader, ChartTip, Empty, PageHeader, Progress } from "../components/ui";
import { ago, usd } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { Alert } from "../lib/types";

interface Risk { limits: any; equity: number; cash: number; exposure: { usd: number; pct: number; limit_pct: number; by_side: any }; daily_loss: { usd: number; limit_usd: number }; positions: { open: number; limit: number }; concentration: { market_id: string; question: string; value: number; pct: number }[]; max_concentration_pct: number; groups: { group: string; value: number; pct: number }[]; max_group_pct: number; assets: { asset: string; value: number; pct: number }[]; max_asset_pct: number; drawdown: { peak: number; equity: number; pct: number }; alerts: Alert[] }

export default function RiskPage() {
  const q = useApi<Risk>("/risk");
  const { toast } = useToast();
  const toggle = useAction(async (engage: boolean) => { const s = await api.get<any>("/settings"); if (engage) await api.post("/agent/stop"); return api.put("/settings", { ...s, risk: { ...s.risk, emergency_stop: engage } }); }, [["/risk"], ["/health"], ["/agent"]], () => toast("Emergency stop updated", "success"));
  const r = q.data;
  const Gauge = ({ label, value, limit, fmt, sub }: { label: string; value: number; limit: number; fmt: (n: number) => string; sub?: string }) => (
    <Card className="p-5"><div className="flex justify-between items-baseline"><div className="label">{label}</div><div className="text-mute text-[12px]">limit {fmt(limit)}</div></div>
      <div className="num text-[24px] font-semibold mt-2 mb-3">{fmt(value)}</div><Progress value={value} max={limit} />{sub && <div className="text-mute text-[12px] mt-2">{sub}</div>}</Card>
  );
  return (
    <>
      <PageHeader title="Risk Management" sub="Limits are enforced on every proposal and again at authorization time" right={r && (r.limits.emergency_stop ? <Button variant="danger" onClick={() => toggle.mutate(false)} loading={toggle.isPending}>Release emergency stop</Button> : <Button variant="danger" onClick={() => toggle.mutate(true)} loading={toggle.isPending}><ShieldAlert size={15} />Emergency stop</Button>)} />
      {r?.limits.emergency_stop && <div className="rounded-xl border border-neg/40 bg-neg/10 p-4 mb-5 text-neg font-medium">Emergency stop is ACTIVE — the agent is halted and no transaction can be authorized.</div>}
      <Async q={q} skeleton={6}>{(r) => (<div className="space-y-5">
        <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-4">
          <Gauge label="Total exposure" value={r.exposure.pct} limit={r.exposure.limit_pct} fmt={(n) => `${n.toFixed(1)}%`} sub={`${usd(r.exposure.usd)} of ${usd(r.equity)} equity`} />
          <Gauge label="Daily loss (24h)" value={r.daily_loss.usd} limit={r.daily_loss.limit_usd} fmt={(n) => usd(n)} />
          <Gauge label="Largest concentration" value={r.max_concentration_pct} limit={r.limits.max_market_concentration_pct} fmt={(n) => `${n.toFixed(1)}%`} sub="Single market, % of equity" />
          <Gauge label="Open positions" value={r.positions.open} limit={r.positions.limit} fmt={(n) => String(Math.round(n))} sub={`Max position size ${usd(r.limits.max_position_usd, 0)}`} />
        </div>
        <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-4">
          <Gauge label="Correlated group" value={r.max_group_pct} limit={r.limits.max_group_pct} fmt={(n) => `${n.toFixed(1)}%`} sub="Same asset + same resolution day, % of equity" />
          <Gauge label="Largest asset (all dates)" value={r.max_asset_pct} limit={r.limits.max_asset_pct} fmt={(n) => `${n.toFixed(1)}%`} sub={r.assets.length ? r.assets.map((a) => `${a.asset} ${a.pct.toFixed(1)}%`).join(" · ") : "No open positions"} />
          <Gauge label="Drawdown from peak" value={r.drawdown.pct} limit={r.limits.max_drawdown_pct} fmt={(n) => `${n.toFixed(1)}%`} sub={`Peak ${usd(r.drawdown.peak)} · now ${usd(r.drawdown.equity)} · auto-stop at the limit`} />
          <Card className="p-5"><div className="label">Exposure by correlated group</div>
            {!r.groups.length ? <div className="text-mute mt-2 text-[12.5px]">No open positions.</div> : <div className="mt-2 space-y-1.5">{r.groups.slice(0, 5).map((g) => <div key={g.group} className="flex justify-between text-[12.5px]"><span className="text-mute">{g.group.startsWith("m:") ? "single market" : g.group.replace("|", " · ")}</span><span className="num">{usd(g.value)} <span className="text-faint">({g.pct.toFixed(1)}%)</span></span></div>)}</div>}</Card>
        </div>
        <div className="grid xl:grid-cols-2 gap-5">
          <Card><CardHeader title="Market concentration" sub="Share of equity per market vs. limit" />
            {!r.concentration.length ? <Empty title="No exposure" sub="You hold no open positions." /> : <div className="h-64 px-2 pb-3"><ResponsiveContainer><BarChart data={r.concentration.map((c) => ({ ...c, name: c.question.slice(0, 22) + "…" }))} layout="vertical" margin={{ left: 10 }}>
              <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" horizontal={false} /><XAxis type="number" tickFormatter={(v) => `${v}%`} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} /><YAxis type="category" dataKey="name" width={130} stroke="rgb(var(--mute))" fontSize={11} tickLine={false} axisLine={false} />
              <Tooltip content={<ChartTip fmt={(v: number) => `${v.toFixed(1)}%`} />} /><ReferenceLine x={r.limits.max_market_concentration_pct} stroke="rgb(var(--neg))" strokeDasharray="4 4" /><Bar dataKey="pct" name="% of equity" fill="rgb(var(--ai))" radius={[0, 4, 4, 0]} isAnimationActive={false} /></BarChart></ResponsiveContainer></div>}</Card>
          <Card><CardHeader title="Risk alerts" />
            {!r.alerts.length ? <Empty title="No risk alerts" sub="Alerts appear when a trade is blocked or a limit is hit." /> : <div className="divide-y divide-line/60 max-h-64 overflow-auto">{r.alerts.map((a) => <div key={a.id} className="px-5 py-3"><div className="flex items-center gap-2"><Badge tone={a.severity === "critical" ? "neg" : a.severity === "warning" ? "warn" : "info"}>{a.severity}</Badge><span className="font-medium flex-1 truncate">{a.title}</span><span className="text-faint text-[11px]">{ago(a.created_at)}</span></div><div className="text-mute text-[12px] mt-1">{a.body}</div></div>)}</div>}</Card>
        </div>
        <Card><CardHeader title="Position limits" right={<Link to="/settings" className="text-info text-[12px]">Edit in Settings →</Link>} />
          <CardBody><div className="grid sm:grid-cols-2 xl:grid-cols-5 gap-3">{[["Max position", usd(r.limits.max_position_usd, 0)], ["Max exposure", `${r.limits.max_exposure_pct}%`], ["Max daily loss", usd(r.limits.max_daily_loss_usd, 0)], ["Max concentration", `${r.limits.max_market_concentration_pct}%`], ["Max open positions", r.limits.max_open_positions], ["Max correlated group", `${r.limits.max_group_pct}%`], ["Max per asset", `${r.limits.max_asset_pct}%`], ["Max book depth used", `${r.limits.max_depth_pct}%`], ["Max drawdown", `${r.limits.max_drawdown_pct}%`]].map(([l, v]) => <div key={l as string} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num font-semibold mt-1 text-[16px]">{v}</div></div>)}</div></CardBody></Card>
      </div>)}</Async>
    </>
  );
}
