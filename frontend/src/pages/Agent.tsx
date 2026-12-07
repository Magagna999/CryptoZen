import { Bot, Play, Square } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { Checks } from "./Transactions";
import { Async, Badge, Button, Card, CardBody, CardHeader, Empty, PageHeader, Table, Td, Th } from "../components/ui";
import { ago, cents, dateTime, pct, tone, usd } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { AgentState, Decision, Plan, Tx } from "../lib/types";
import { useState } from "react";

interface Log { id: number; ts: string; level: string; message: string }

export default function Agent() {
  const st = useApi<AgentState>("/agent");
  const dec = useApi<Decision[]>("/decisions?limit=50", { key: ["/decisions?limit=50"] });
  const logs = useApi<Log[]>("/agent/logs?limit=40");
  const props = useApi<Tx[]>("/transactions?status=proposed,awaiting_signature", { key: ["/transactions?status=proposed,awaiting_signature"] });
  const [open, setOpen] = useState<number | null>(null);
  const [showPlan, setShowPlan] = useState(false);
  const plan = useApi<Plan>("/agent/plan", { enabled: showPlan, live: false, key: ["plan", showPlan] });
  const { toast } = useToast();
  const start = useAction(() => api.post("/agent/start"), [["/agent"], ["/health"]], () => toast("Agent started", "success"));
  const stop = useAction(() => api.post("/agent/stop"), [["/agent"], ["/health"]], () => toast("Agent stopped", "info"));
  const a = st.data;
  const sel = dec.data?.find((d) => d.id === open);
  return (
    <>
      <PageHeader title="AI Agent" sub="Analyzes markets, runs risk checks and proposes trades. It never executes without your signature."
        right={a?.running ? <Button variant="danger" loading={stop.isPending} onClick={() => stop.mutate(undefined as never)}><Square size={14} />Stop agent</Button> : <Button variant="ai" loading={start.isPending} disabled={a?.emergency_stop} onClick={() => start.mutate(undefined as never)}><Play size={14} />Start agent</Button>} />
      <div className="grid lg:grid-cols-3 gap-5 mb-5">
        <Card className="p-5"><div className="label">Status</div><div className="mt-2.5">{a?.running ? <Badge tone="ai" dot>Running</Badge> : <Badge>Stopped</Badge>}</div>
          <dl className="mt-4 text-[12.5px] space-y-2"><div className="flex justify-between"><dt className="text-mute">Cycles</dt><dd className="num">{a?.cycles ?? 0}</dd></div>
            <div className="flex justify-between"><dt className="text-mute">Last cycle</dt><dd>{a?.last_cycle_at ? ago(a.last_cycle_at) : "—"}</dd></div>
            <div className="flex justify-between"><dt className="text-mute">Next cycle</dt><dd>{a?.next_cycle_at ? new Date(a.next_cycle_at * 1000).toLocaleTimeString() : "—"}</dd></div>
            <div className="flex justify-between"><dt className="text-mute">Model</dt><dd className="num text-[12px]">{a?.estimator?.model}</dd></div></dl>
          {a?.estimator && !a.estimator.available && <p className="text-warn text-[12.5px] mt-3">{a.estimator.reason} <Link to="/settings" className="underline">Settings</Link></p>}
          {a?.emergency_stop && <p className="text-neg text-[12.5px] mt-3">Emergency stop is active.</p>}
          {a?.last_error && <p className="text-neg text-[12px] mt-3 break-words">Last error: {a.last_error}</p>}</Card>
        <Card className="lg:col-span-2"><CardHeader ai title="Current analysis" />
          <CardBody>{a?.current ? <div><div className="font-medium">{a.current.question}</div><div className="mt-3 h-1 rounded bg-raised overflow-hidden"><div className="h-full w-1/3 bg-ai rounded animate-[shimmer_1.4s_infinite]" /></div><div className="text-mute text-[12px] mt-2">Started {ago(a.current.since)}</div></div> : <div className="text-mute">{a?.running ? "Waiting for the next cycle…" : "Agent is idle."}</div>}</CardBody></Card>
      </div>
      <Card className="mb-5">
        <CardHeader ai title="Next cycle — what would be analyzed" sub="A free dry run: no tokens are spent. Everything that cannot become a trade is skipped before the AI is called."
          right={<><Badge tone={a?.usage && a.usage.budget && a.usage.calls_24h >= a.usage.budget ? "neg" : "mute"}>{a?.usage ? `${a.usage.calls_24h} / ${a.usage.budget || "∞"} AI calls (24h)` : "…"}</Badge>
            <Button size="sm" loading={plan.isFetching} onClick={() => { setShowPlan(true); plan.refetch(); }}>Preview next cycle</Button></>} />
        <CardBody>
          {a?.idle_reason && <div className="rounded-xl border border-warn/30 bg-warn/8 p-3 text-[12.5px] mb-3">Last cycle made <b>no AI calls</b>: {a.idle_reason}.</div>}
          {!showPlan ? <div className="text-mute text-[12.5px]">Press “Preview next cycle” to see which markets would be sent to the AI and why the others are skipped.</div> : plan.error ? <div className="text-neg text-[12.5px]">{plan.error.message}</div> : !plan.data ? <div className="text-mute">Loading…</div> : (
            <div className="space-y-4">
              {plan.data.idle_reason && <div className="rounded-xl border border-warn/30 bg-warn/8 p-3 text-[12.5px]">No AI calls would be made: <b>{plan.data.idle_reason}</b>.</div>}
              <div className="flex flex-wrap gap-2 text-[12px]">{Object.entries(plan.data.eligible_by_kind).map(([k, n]) => <Badge key={k} tone={k === "event" ? "ai" : "mute"}>{k}: {n} tradable</Badge>)}<Badge tone="ai">{plan.data.picks.length} would be analyzed</Badge></div>
              {plan.data.picks.length > 0 && <Table><thead><tr><Th>Would analyze</Th><Th>Kind</Th><Th right>YES</Th><Th right>24h volume</Th></tr></thead><tbody>{plan.data.picks.map((m) => <tr key={m.id}><Td className="max-w-[460px] truncate">{m.question}</Td><Td><Badge tone={m.kind === "event" ? "ai" : "mute"}>{m.kind}</Badge></Td><Td right mono>{cents(m.yes_price)}</Td><Td right mono>{usd(m.volume_24h, 0)}</Td></tr>)}</tbody></Table>}
              {Object.keys(plan.data.skipped).length > 0 && <div><div className="label mb-1.5">Skipped (tokens saved)</div><div className="grid sm:grid-cols-2 gap-1.5">{Object.entries(plan.data.skipped).map(([why, n]) => <div key={why} className="flex justify-between rounded-lg bg-raised/60 px-3 py-1.5 text-[12.5px]"><span className="text-mute">{why}</span><span className="num">{n}</span></div>)}</div></div>}
            </div>)}
        </CardBody>
      </Card>
      <div className="grid xl:grid-cols-5 gap-5">
        <Card className="xl:col-span-3"><CardHeader title="Decision history" />
          <Async q={dec} empty={{ when: (d) => !d.length, node: <Empty icon={<Bot size={20} />} title="No decisions recorded" sub="Decisions appear after the agent (or a manual “Analyze with AI”) evaluates a market." /> }}>
            {(d) => <Table><thead><tr><Th>When</Th><Th>Market</Th><Th>Action</Th><Th right>Edge</Th><Th right>Size</Th><Th>Execution</Th></tr></thead><tbody>
              {d.map((r) => <tr key={r.id} className="cursor-pointer hover:bg-raised/60" onClick={() => setOpen(r.id)}><Td className="text-mute whitespace-nowrap">{ago(r.created_at)}</Td><Td className="max-w-[300px] truncate">{r.question}</Td>
                <Td><Badge tone={r.action === "HOLD" ? "mute" : "ai"}>{r.action.replace("_", " ")}</Badge></Td><Td right mono className={tone(r.edge)}>{(r.edge * 100).toFixed(1)}%</Td><Td right mono>{r.size_usd ? usd(r.size_usd) : "—"}</Td>
                <Td><Badge tone={r.status === "proposed" ? "info" : r.status === "blocked" ? "neg" : "mute"}>{r.status === "proposed" ? "Proposed" : r.status === "blocked" ? "Blocked by risk" : "No edge"}</Badge></Td></tr>)}</tbody></Table>}
          </Async></Card>
        <div className="xl:col-span-2 space-y-5">
          <Card><CardHeader title="Proposed operations" right={<Link className="text-info text-[12px]" to="/transactions">Review →</Link>} />
            <Async q={props} empty={{ when: (d) => !d.length, node: <div className="px-5 pb-5 text-mute">No operations awaiting review.</div> }} skeleton={2}>
              {(d) => <div className="divide-y divide-line/60">{d.map((t) => <div key={t.id} className="px-5 py-3"><div className="truncate font-medium text-[13px]">{t.question}</div><div className="flex gap-2 mt-1.5 items-center text-[12px]"><Badge tone={t.outcome === "YES" ? "pos" : "neg"}>BUY {t.outcome}</Badge><span className="num">{usd(t.size_usd)}</span><Badge tone={t.risk_checks.every((c) => c.passed) ? "pos" : "neg"}>{t.risk_checks.every((c) => c.passed) ? "Risk OK" : "Risk issue"}</Badge></div></div>)}</div>}
            </Async></Card>
          <Card><CardHeader title="Activity log" />
            <Async q={logs} empty={{ when: (d) => !d.length, node: <div className="px-5 pb-5 text-mute">No activity yet.</div> }} skeleton={3}>
              {(d) => <div className="max-h-72 overflow-auto px-5 pb-4 space-y-1.5 font-mono text-[11.5px]">{d.map((l) => <div key={l.id} className="flex gap-2"><span className="text-faint shrink-0">{new Date(l.ts).toLocaleTimeString()}</span><span className={l.level === "error" ? "text-neg" : l.level === "warning" ? "text-warn" : "text-mute"}>{l.message}</span></div>)}</div>}
            </Async></Card>
        </div>
      </div>
      {sel && (
        <div className="fixed inset-0 z-50 grid place-items-center p-4 bg-black/60" onMouseDown={() => setOpen(null)}>
          <Card className="max-w-2xl w-full max-h-[85vh] overflow-auto p-6" onMouseDown={(e) => e.stopPropagation()}>
            <div className="flex justify-between gap-3"><h2 className="text-[16px]">{sel.question}</h2><button onClick={() => setOpen(null)} className="text-mute">✕</button></div>
            <div className="text-mute text-[12px] mt-1">{dateTime(sel.created_at)} · {sel.model}</div>
            <div className="grid grid-cols-4 gap-3 my-4 text-center">{[["AI", pct(sel.p_model)], ["Market", pct(sel.p_market)], ["Edge", `${(sel.edge * 100).toFixed(1)}%`], ["Confidence", pct(sel.confidence, 0)]].map(([l, v]) => <div key={l} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num font-semibold mt-1">{v}</div></div>)}</div>
            <p className="text-[13px] mb-4">{sel.rationale}</p><h2 className="mb-2">Risk checks</h2><Checks checks={sel.risk_checks} />
            {sel.tx_id && <div className="mt-4"><Link to="/transactions"><Button variant="ai">Open transaction #{sel.tx_id}</Button></Link></div>}
          </Card>
        </div>
      )}
    </>
  );
}
