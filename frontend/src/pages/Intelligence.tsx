import { Brain, Sparkles } from "lucide-react";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Link } from "react-router-dom";
import { Async, Badge, Button, Card, CardBody, CardHeader, ChartTip, Empty, PageHeader, ProbBar, Table, Td, Th, Unavailable } from "../components/ui";
import { ago, pct, tone, usd } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { AgentState, Decision } from "../lib/types";

export default function Intelligence() {
  const q = useApi<Decision[]>("/decisions?latest_per_market=true&limit=100", { key: ["/decisions?latest"] });
  const agent = useApi<AgentState>("/agent");
  const [open, setOpen] = useState<number | null>(null);
  const est = agent.data?.estimator;
  const sel = q.data?.find((d) => d.id === open) ?? q.data?.[0];
  return (
    <>
      <PageHeader title="AI Intelligence" sub="Independent probability estimates versus market-implied probabilities. The model is never shown the market price." right={est && <Badge tone={est.available ? "ai" : "warn"}>{est.available ? `Model: ${est.model}` : "Estimator unavailable"}</Badge>} />
      {est && !est.available && <Card className="mb-5"><Unavailable title="AI estimator" reason={<>{est.reason} <Link className="text-info underline" to="/settings">Open Settings</Link>. No probabilities are shown until the model actually runs.</>} /></Card>}
      <div className="grid xl:grid-cols-5 gap-5">
        <Card className="xl:col-span-3">
          <CardHeader ai title="Analyzed markets" sub="Most recent estimate per market, sorted by edge" />
          <Async q={q} empty={{ when: (d) => !d.length, node: <Empty icon={<Brain size={20} />} title="No analyses yet" sub="Open a market and press “Analyze with AI”, or start the agent." action={<Link to="/markets"><Button variant="ai" size="sm">Go to Markets</Button></Link>} /> }} skeleton={5}>
            {(d) => <Table><thead><tr><Th>Market</Th><Th right>Market</Th><Th right>AI</Th><Th right>Edge</Th><Th right>Conf.</Th><Th>Updated</Th></tr></thead><tbody>
              {[...d].sort((a, b) => Math.abs(b.edge) - Math.abs(a.edge)).map((r) => (
                <tr key={r.id} onClick={() => setOpen(r.id)} className={`cursor-pointer hover:bg-raised/60 ${sel?.id === r.id ? "bg-raised/60" : ""}`}>
                  <Td className="max-w-[320px]"><div className="truncate font-medium">{r.question}</div><div className="mt-1.5 w-40"><ProbBar market={r.p_market} model={r.p_model} low={r.p_low} high={r.p_high} /></div></Td>
                  <Td right mono className="text-info">{pct(r.p_market_now ?? r.p_market)}</Td><Td right mono className="text-ai">{pct(r.p_model)}</Td>
                  <Td right mono className={tone(r.edge)}>{(r.edge * 100).toFixed(1)}%</Td><Td right mono>{pct(r.confidence, 0)}</Td><Td className="text-mute">{ago(r.created_at)}</Td></tr>))}</tbody></Table>}
          </Async>
        </Card>
        <div className="xl:col-span-2 space-y-5">
          <Card>
            <CardHeader ai title="Model explanation" sub={sel?.question} />
            <CardBody>{!sel ? <div className="text-mute">Select an analysis.</div> : (<div className="space-y-4">
              <div className="grid grid-cols-3 gap-3 text-center">{[["Market-implied", pct(sel.p_market), "text-info"], ["AI estimate", pct(sel.p_model), "text-ai"], ["Edge", `${(sel.edge * 100).toFixed(1)}%`, tone(sel.edge)]].map(([l, v, c]) => <div key={l} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className={`num text-[20px] font-semibold mt-1 ${c}`}>{v}</div></div>)}</div>
              <div><div className="flex justify-between text-[12px] text-mute mb-1.5"><span>80% interval {pct(sel.p_low, 0)}–{pct(sel.p_high, 0)}</span><span>Confidence {pct(sel.confidence, 0)} · uncertainty ±{(((sel.p_high - sel.p_low) / 2) * 100).toFixed(0)}pp</span></div><ProbBar market={sel.p_market} model={sel.p_model} low={sel.p_low} high={sel.p_high} /></div>
              <p className="text-[13px] leading-relaxed">{sel.rationale || "No explanation returned."}</p>
              {sel.arm && <div className="text-[12px]"><Badge tone={sel.arm === "news" ? "ai" : "mute"}>{sel.arm === "news" ? `Read ${sel.news?.length ?? 0} headlines` : sel.arm === "no_news" ? "No relevant headlines found" : sel.arm}</Badge></div>}
              {sel.news && sel.news.length > 0 && <div className="space-y-1">{sel.news.map((n) => <a key={n.url} href={n.url} target="_blank" rel="noreferrer noopener" className="block text-[12px] text-mute hover:text-ink truncate"><span className="num text-faint">{new Date(n.published_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</span> · {n.source || n.provider} · {n.title}</a>)}</div>}
              {sel.factors.length > 0 && <ul className="space-y-1.5">{sel.factors.map((f, i) => <li key={i} className="flex gap-2 text-[12.5px] text-mute"><Sparkles size={12} className="text-ai mt-0.5 shrink-0" />{f}</li>)}</ul>}
              <div className="flex items-center gap-2 flex-wrap"><Badge tone={sel.action === "HOLD" ? "mute" : "ai"}>{sel.action.replace("_", " ")}</Badge><Badge tone={sel.status === "proposed" ? "info" : sel.status === "blocked" ? "neg" : "mute"}>{sel.status}</Badge>{sel.size_usd > 0 && <span className="num text-[12px] text-mute">{usd(sel.size_usd)}</span>}<span className="text-faint text-[11.5px] ml-auto">{sel.model}</span></div>
            </div>)}</CardBody>
          </Card>
          {q.data && q.data.length > 0 && <Card><CardHeader title="Edge by market" sub="AI estimate − market price (YES)" />
            <div className="h-60 px-2 pb-3"><ResponsiveContainer><BarChart data={[...q.data].sort((a, b) => b.edge - a.edge).slice(0, 12).map((d) => ({ name: d.question.slice(0, 18) + "…", edge: +(d.p_model - d.p_market).toFixed(3) }))}>
              <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="name" hide /><YAxis tickFormatter={(v) => `${(v * 100).toFixed(0)}pp`} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={44} />
              <Tooltip content={<ChartTip fmt={(v: number) => `${(v * 100).toFixed(1)}pp`} />} />
              <Bar dataKey="edge" name="AI − market" radius={[4, 4, 0, 0]} isAnimationActive={false}>{q.data.map((d, i) => <Cell key={i} fill={d.p_model - d.p_market >= 0 ? "rgb(var(--pos))" : "rgb(var(--neg))"} />)}</Bar></BarChart></ResponsiveContainer></div></Card>}
        </div>
      </div>
    </>
  );
}
