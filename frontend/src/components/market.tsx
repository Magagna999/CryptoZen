import { Sparkles } from "lucide-react";
import { useState } from "react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../lib/api";
import { ago, cents, dateShort, num, pct, short, usd, usdC } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { Decision, Market, NewsPreview, Tx } from "../lib/types";
import { AIBadge, Async, Badge, Button, ChartTip, Empty, Field, Input, Modal, ProbBar, Segmented, Table, Td, Th } from "./ui";
import { useNavigate } from "react-router-dom";

interface Book { bids: { price: number; size: number }[]; asks: { price: number; size: number }[]; best_bid: number | null; best_ask: number | null; spread: number | null; midpoint: number | null }

export function MarketDetail({ market, onClose }: { market: Market | null; onClose: () => void }) {
  const [interval, setInterval_] = useState("1w");
  const [tab, setTab] = useState<"book" | "trades" | "holders">("book");
  const [propose, setPropose] = useState(false);
  const [showNews, setShowNews] = useState(false);
  const [newsRefresh, setNewsRefresh] = useState(0);
  const { toast } = useToast();
  const id = market?.id;
  const hist = useApi<{ t: number; p: number }[]>(`/markets/${id}/history?interval=${interval}&fidelity=${interval === "1h" ? 1 : interval === "1d" ? 5 : interval === "6h" ? 15 : 60}`, { enabled: !!id, live: false, key: ["hist", id, interval] });
  const book = useApi<Book>(`/markets/${id}/book`, { enabled: !!id && tab === "book" });
  const trades = useApi<any[]>(`/markets/${id}/trades?limit=25`, { enabled: !!id && tab === "trades" });
  const holders = useApi<any[]>(`/markets/${id}/holders?limit=20`, { enabled: !!id && tab === "holders" });
  const newsQ = useApi<NewsPreview>(`/news/preview?market_id=${id}${newsRefresh ? "&refresh=true" : ""}`, { enabled: !!id && showNews, live: false, key: ["news", id, newsRefresh] });
  const decisions = useApi<Decision[]>(`/decisions?market_id=${id}&limit=1`, { enabled: !!id, key: ["dec-market", id] });
  const analyze = useAction(() => api.post<Decision>(`/agent/analyze/${id}`), [["dec-market", id!], ["/decisions?limit=50"], ["/transactions?status=proposed"]], (d) => toast(`AI estimate ${pct(d.p_model)} vs market ${pct(d.p_market)} → ${d.action}`, "success"));
  if (!market) return null;
  const m = market, last = decisions.data?.[0];
  return (
    <Modal open onClose={onClose} wide title={<span className="leading-snug">{m.question}</span>}
      footer={<><Button onClick={onClose}>Close</Button><a href={m.url} target="_blank" rel="noreferrer"><Button>Open on Polymarket ↗</Button></a><Button variant="ai" loading={analyze.isPending} onClick={() => analyze.mutate(undefined as never)}><Sparkles size={14} />Analyze with AI</Button><Button variant="primary" onClick={() => setPropose(true)}>Propose trade</Button></>}>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-5">
        {[[m.yes_label.toLowerCase() === "yes" ? "YES" : `YES · ${m.yes_label}`, cents(m.yes_price)], [m.no_label.toLowerCase() === "no" ? "NO" : `NO · ${m.no_label}`, cents(m.no_price)], ["Spread", m.spread.toFixed(3)], ["Resolves", dateShort(m.end_date)], ["Liquidity", usdC(m.liquidity)], ["Volume", usdC(m.volume)], ["24h volume", usdC(m.volume_24h)], ["Tick / min size", `${m.tick_size ?? "—"} / ${m.min_order_size ?? "—"}`]].map(([l, v]) => (
          <div key={l} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num text-[16px] font-semibold mt-1">{v}</div></div>
        ))}
      </div>
      {last && (
        <div className="rounded-xl border border-ai/30 bg-ai/5 p-4 mb-5">
          <div className="flex items-center gap-2 mb-2"><AIBadge>Latest AI view · {ago(last.created_at)}</AIBadge><Badge tone={last.edge > 0 ? "pos" : "mute"}>edge {(last.edge * 100).toFixed(1)}%</Badge></div>
          <ProbBar market={last.p_market} model={last.p_model} low={last.p_low} high={last.p_high} />
          <div className="flex justify-between text-[12px] text-mute mt-2"><span>Market {pct(last.p_market)}</span><span className="text-ai">AI {pct(last.p_model)} ({pct(last.p_low, 0)}–{pct(last.p_high, 0)})</span></div>
          <p className="text-mute mt-2 text-[12.5px]">{last.rationale}</p>
        </div>
      )}
      <div className="flex items-center justify-between mb-2"><h2>Price history · YES</h2><Segmented value={interval} onChange={setInterval_} options={["1h", "6h", "1d", "1w", "1m"].map((v) => ({ value: v, label: v }))} /></div>
      <div className="h-56 -ml-2">
        <Async q={hist} empty={{ when: (d) => d.length === 0, node: <Empty title="No price history" sub="Polymarket returned no points for this interval." /> }} skeleton={3}>
          {(d) => (
            <ResponsiveContainer><AreaChart data={d}>
              <defs><linearGradient id="g" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="rgb(var(--info))" stopOpacity={0.35} /><stop offset="100%" stopColor="rgb(var(--info))" stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="t" tickFormatter={(t) => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" })} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} minTickGap={40} />
              <YAxis domain={[0, 1]} tickFormatter={(v) => `${Math.round(v * 100)}¢`} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={40} />
              <Tooltip content={<ChartTip fmt={(v: number) => cents(v)} />} />
              <Area dataKey="p" name="YES" stroke="rgb(var(--info))" strokeWidth={2} fill="url(#g)" isAnimationActive={false} />
            </AreaChart></ResponsiveContainer>
          )}
        </Async>
      </div>
      <div className="mt-5">
        <div className="flex items-center justify-between mb-2"><h2>News the AI would read</h2><div className="flex gap-2">{showNews && <Button size="sm" loading={newsQ.isFetching} onClick={() => setNewsRefresh((n) => n + 1)}>Refresh</Button>}{!showNews && <Button size="sm" onClick={() => setShowNews(true)}>Show headlines</Button>}</div></div>
        {showNews && <Async q={newsQ} skeleton={3} empty={{ when: (d) => d.items.length === 0, node: <div className="text-mute text-[12.5px] pb-2">No relevant headlines in the last days{newsQ.data?.errors.length ? ` (source errors: ${newsQ.data.errors.join("; ")})` : ""}. Search used: <span className="num">{newsQ.data?.query}</span></div> }}>
          {(n) => (<div className="space-y-1.5">
            {!n.used_for_ai && <div className="text-warn text-[12px]">Preview only: this is a price market, so the agent does not use news for it.</div>}
            {n.items.map((i) => (<a key={i.url} href={i.url} target="_blank" rel="noreferrer noopener" className="flex gap-3 rounded-lg bg-raised/60 hover:bg-raised px-3 py-2 text-[12.5px]"><span className="num text-faint shrink-0 w-[92px]">{new Date(i.published_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</span><span className="flex-1 min-w-0"><span className="block truncate">{i.title}</span><span className="text-faint text-[11.5px]">{i.source || i.provider}</span></span></a>))}
            <div className="text-faint text-[11.5px]">Search: <span className="num">{n.query}</span> · sources: {n.providers.join(", ")}{n.from_cache ? " · cached" : ""}{n.errors.length ? ` · issues: ${n.errors.join("; ")}` : ""}</div>
          </div>)}
        </Async>}
      </div>
      <div className="mt-5 mb-2"><Segmented value={tab} onChange={setTab} options={[{ value: "book", label: "Order book" }, { value: "trades", label: "Recent trades" }, { value: "holders", label: "Top holders" }]} /></div>
      {tab === "book" && (
        <Async q={book} empty={{ when: (b) => !b.bids.length && !b.asks.length, node: <Empty title="Empty order book" /> }} skeleton={4}>
          {(b) => (
            <div className="grid grid-cols-2 gap-4 text-[12.5px]">
              {([["Bids", b.bids, "pos"], ["Asks", b.asks, "neg"]] as const).map(([t, rows, c]) => {
                const max = Math.max(...rows.slice(0, 8).map((r) => r.size), 1);
                return (<div key={t}><div className="label mb-1.5 flex justify-between"><span>{t}</span><span>Size</span></div>
                  {rows.slice(0, 8).map((r) => (<div key={r.price} className="relative flex justify-between py-1 px-2 num"><div className={`absolute inset-y-0 ${t === "Bids" ? "right-0" : "left-0"} ${c === "pos" ? "bg-pos/10" : "bg-neg/10"}`} style={{ width: `${(r.size / max) * 100}%` }} /><span className={`relative ${c === "pos" ? "text-pos" : "text-neg"}`}>{cents(r.price)}</span><span className="relative">{num(r.size, 0)}</span></div>))}</div>);
              })}
            </div>
          )}
        </Async>
      )}
      {tab === "trades" && (
        <Async q={trades} empty={{ when: (d) => !d.length, node: <Empty title="No recent trades" /> }} skeleton={4}>
          {(d) => <Table><thead><tr><Th>Time</Th><Th>Side</Th><Th>Outcome</Th><Th right>Price</Th><Th right>Shares</Th></tr></thead><tbody>
            {d.map((t, i) => <tr key={i}><Td>{ago(t.timestamp)}</Td><Td><Badge tone={t.side === "BUY" ? "pos" : "neg"}>{t.side}</Badge></Td><Td>{t.outcome}</Td><Td right mono>{cents(t.price)}</Td><Td right mono>{num(t.size, 0)}</Td></tr>)}</tbody></Table>}
        </Async>
      )}
      {tab === "holders" && (
        <Async q={holders} empty={{ when: (d) => !d.length, node: <Empty title="No holder data" /> }} skeleton={4}>
          {(d) => <Table><thead><tr><Th>Wallet</Th><Th>Outcome</Th><Th right>Shares</Th><Th right>Value</Th><Th right>P&L</Th></tr></thead><tbody>
            {d.map((p, i) => <tr key={i}><Td mono>{short(p.wallet)}</Td><Td>{p.outcome}</Td><Td right mono>{num(p.size, 0)}</Td><Td right mono>{usdC(p.current_value)}</Td><Td right mono>{usdC(p.unrealized_pnl)}</Td></tr>)}</tbody></Table>}
        </Async>
      )}
      <ProposeModal market={m} open={propose} onClose={() => setPropose(false)} />
    </Modal>
  );
}

export function ProposeModal({ market, open, onClose }: { market: Market; open: boolean; onClose: () => void }) {
  const [outcome, setOutcome] = useState<"YES" | "NO">("YES");
  const [size, setSize] = useState("25");
  const nav = useNavigate();
  const { toast } = useToast();
  const n = Number(size);
  const err = !size || Number.isNaN(n) ? "Enter an amount" : n <= 0 ? "Must be greater than 0" : n < 1 ? "Minimum $1" : null;
  const price = outcome === "YES" ? market.yes_ask : market.no_ask;
  const mut = useAction(() => api.post<Tx>("/transactions/manual", { market_id: market.id, outcome, size_usd: n }), [["/transactions?status=proposed"]], (t) => { toast(`Transaction #${t.id} created — review and sign it in the Transaction Center`, "success"); onClose(); nav("/transactions"); });
  return (
    <Modal open={open} onClose={onClose} title="Propose a trade" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!!err} loading={mut.isPending} onClick={() => mut.mutate(undefined as never)}>Create proposal</Button></>}>
      <p className="text-mute mb-4 text-[12.5px]">{market.question}</p>
      <div className="space-y-4">
        <Segmented value={outcome} onChange={setOutcome} options={[{ value: "YES", label: `YES · ${cents(market.yes_ask)}` }, { value: "NO", label: `NO · ${cents(market.no_ask)}` }]} />
        <Field label="Amount (USD)" error={err}><Input type="number" min={1} step="1" value={size} onChange={(e) => setSize(e.target.value)} /></Field>
        {!err && <div className="rounded-xl bg-raised p-3 text-[12.5px] grid grid-cols-2 gap-2"><span className="text-mute">Limit price</span><span className="num text-right">{cents(price)}</span><span className="text-mute">Est. shares</span><span className="num text-right">{num(n / price, 2)}</span><span className="text-mute">Max payout</span><span className="num text-right">{usd(n / price)}</span></div>}
        <p className="text-faint text-[12px]">Nothing executes yet — you'll review the risk checks and sign with MetaMask next.</p>
      </div>
    </Modal>
  );
}
