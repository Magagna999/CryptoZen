import { Area, AreaChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from "recharts";
import { Async, Badge, Card, CardHeader, ChartTip, Empty, PageHeader, Stat, Table, Td, Th, Unavailable } from "../components/ui";
import { pct, signedUsd, usd } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { NewsAB } from "../lib/types";

interface A { resolved_predictions: number; brier_model: number | null; brier_market: number | null; log_loss_model: number | null; log_loss_market: number | null; calibration: { bin: string; predicted: number; observed: number; n: number }[]; closed_trades: number; win_rate: number | null; avg_win: number | null; avg_loss: number | null; realized_pnl: number; max_drawdown: { usd: number; pct: number } | null; equity_points: number; pnl_series: { ts: string; cumulative_pnl: number }[]; models: { model: string; n: number; brier: number }[] }

export default function Analytics() {
  const q = useApi<A>("/analytics");
  const eq = useApi<{ ts: string; equity: number }[]>("/portfolio/equity");
  const ab = useApi<NewsAB>("/analytics/news-ab");
  const a = q.data;
  const f = (n: number | null | undefined, d = 4) => (n == null ? "—" : n.toFixed(d));
  const better = a && a.brier_model != null && a.brier_market != null ? a.brier_model < a.brier_market : null;
  return (
    <>
      <PageHeader title="Analytics" sub="Forecast quality is measured only on markets that have actually resolved" />
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-4 mb-5">
        <Stat label="Win rate" value={a?.win_rate != null ? `${a.win_rate.toFixed(1)}%` : "—"} sub={`${a?.closed_trades ?? 0} closed trades`} hint="Share of closed positions with positive P&L" />
        <Stat label="Brier score (AI)" value={f(a?.brier_model)} sub={a?.brier_market != null ? `Market: ${f(a.brier_market)} ${better ? "· AI better ✓" : "· market better"}` : `${a?.resolved_predictions ?? 0} resolved predictions`} hint="Lower is better. 0.25 = coin flip." />
        <Stat label="Log loss (AI)" value={f(a?.log_loss_model)} sub={a?.log_loss_market != null ? `Market: ${f(a.log_loss_market)}` : "Needs resolved markets"} hint="Lower is better. 0.693 = coin flip." />
        <Stat label="Max drawdown" value={a?.max_drawdown ? `${a.max_drawdown.pct.toFixed(2)}%` : "—"} sub={a?.max_drawdown ? usd(a.max_drawdown.usd) + " peak-to-trough" : "Needs equity history"} delta={a?.max_drawdown ? -a.max_drawdown.pct : null} />
      </div>
      <div className="grid xl:grid-cols-2 gap-5 mb-5">
        <Card><CardHeader title="Historical performance" sub="Portfolio equity over time" />
          <div className="h-64 px-2 pb-3"><Async q={eq} empty={{ when: (x) => x.length < 2, node: <Empty title="Not enough history" sub="Equity snapshots accumulate while the backend runs." /> }} skeleton={3}>
            {(x) => <ResponsiveContainer><AreaChart data={x}><defs><linearGradient id="ae" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="rgb(var(--info))" stopOpacity={0.3} /><stop offset="100%" stopColor="rgb(var(--info))" stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="ts" tickFormatter={(t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} minTickGap={50} />
              <YAxis domain={["auto", "auto"]} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={56} /><Tooltip content={<ChartTip fmt={usd} />} /><Area dataKey="equity" name="Equity" stroke="rgb(var(--info))" strokeWidth={2} fill="url(#ae)" isAnimationActive={false} /></AreaChart></ResponsiveContainer>}</Async></div></Card>
        <Card><CardHeader title="Cumulative realized P&L" sub="Closed positions" />
          <div className="h-64 px-2 pb-3">{!a?.pnl_series.length ? <Empty title="No closed trades yet" sub="Realized P&L appears when positions resolve or are closed." /> : <ResponsiveContainer><LineChart data={a.pnl_series}><CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="ts" tickFormatter={(t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} /><YAxis stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={50} /><Tooltip content={<ChartTip fmt={signedUsd} />} /><ReferenceLine y={0} stroke="rgb(var(--line))" /><Line dataKey="cumulative_pnl" name="Realized" stroke="rgb(var(--pos))" strokeWidth={2} dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer>}</div></Card>
      </div>
      <div className="grid xl:grid-cols-2 gap-5">
        <Card><CardHeader ai title="Model calibration" sub="Predicted probability vs. observed frequency (resolved markets)" />
          <div className="h-64 px-2 pb-3">{!a?.calibration.length ? <Unavailable title="Calibration" reason="No predictions have resolved yet. Brier score, log loss and calibration need real market outcomes — none are fabricated." /> : <ResponsiveContainer><LineChart data={a.calibration}><CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="bin" stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} /><YAxis domain={[0, 1]} tickFormatter={(v) => `${v * 100}%`} stroke="rgb(var(--faint))" fontSize={11} tickLine={false} axisLine={false} width={44} /><Tooltip content={<ChartTip fmt={(v: number) => pct(v)} />} /><Legend /><Line dataKey="predicted" name="Predicted" stroke="rgb(var(--ai))" strokeWidth={2} /><Line dataKey="observed" name="Observed" stroke="rgb(var(--pos))" strokeWidth={2} /></LineChart></ResponsiveContainer>}</div></Card>
        <Card><CardHeader title="Model performance" />
          {!a?.models.length ? <Empty title="No scored models yet" sub="Each model is scored once its predictions resolve." /> : <Table><thead><tr><Th>Model</Th><Th right>Resolved</Th><Th right>Brier</Th></tr></thead><tbody>{a.models.map((m) => <tr key={m.model}><Td mono>{m.model}</Td><Td right mono>{m.n}</Td><Td right mono>{f(m.brier)}</Td></tr>)}</tbody></Table>}
          {a && a.closed_trades > 0 && <div className="px-5 pb-5 grid grid-cols-2 gap-3 text-[12.5px]"><div className="rounded-xl bg-raised p-3"><div className="label">Avg win</div><div className="num mt-1 text-pos">{signedUsd(a.avg_win)}</div></div><div className="rounded-xl bg-raised p-3"><div className="label">Avg loss</div><div className="num mt-1 text-neg">{signedUsd(a.avg_loss)}</div></div></div>}</Card>
      </div>
      <Card className="mt-5"><CardHeader ai title="Do news help the AI?" sub="Same question asked twice: with headlines, and without (control, never traded). Compared on markets that have since resolved." />
        <div className="px-5 pb-5">
          {!ab.data ? <div className="text-mute">Loading…</div> : ab.data.resolved === 0 ? (
            <div className="text-mute text-[12.5px]">No result yet. {ab.data.news_runs} news analyses, {ab.data.pairs} with a control; {ab.data.pending} pairs are waiting for their market to resolve. A fair answer needs at least {ab.data.min_for_conclusion} resolved pairs on 15+ different markets — event markets take weeks or months to resolve, so this will take time.</div>
          ) : (<div className="space-y-3">
            <div className="grid sm:grid-cols-4 gap-3">{[["Resolved pairs", `${ab.data.resolved} (${ab.data.markets} markets)`], ["Brier with news", f(ab.data.brier_news)], ["Brier without news", f(ab.data.brier_control)], ["Market price", f(ab.data.brier_market)]].map(([l, v]) => <div key={l as string} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num text-[16px] font-semibold mt-1">{v}</div></div>)}</div>
            <div className="text-[12.5px]">Improvement from news (Brier, higher = better): <span className="num font-semibold">{ab.data.gain_vs_control! >= 0 ? "+" : ""}{ab.data.gain_vs_control!.toFixed(4)}</span> <span className="text-mute">[{ab.data.gain_ci![0].toFixed(4)}, {ab.data.gain_ci![1].toFixed(4)}]</span> · {ab.data.conclusive ? <Badge tone={ab.data.gain_ci![0] > 0 ? "pos" : ab.data.gain_ci![1] < 0 ? "neg" : "mute"}>{ab.data.gain_ci![0] > 0 ? "news help" : ab.data.gain_ci![1] < 0 ? "news hurt" : "no significant difference"}</Badge> : <Badge tone="warn">too few pairs to conclude</Badge>}</div>
            <p className="text-faint text-[12px]">Even if news improve the AI, it only matters if the AI then beats the market price: compare “Brier with news” to “Market price”.</p>
          </div>)}
        </div></Card>
    </>
  );
}
