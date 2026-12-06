import { ArrowDown, ArrowUp, Search, Sparkles } from "lucide-react";
import { useState } from "react";
import { LadderCard } from "../components/LadderCard";
import { MarketDetail } from "../components/market";
import { Async, Badge, Card, Empty, Input, PageHeader, Select, Table, Td, Th, cx } from "../components/ui";
import { cents, usdC, until } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Market } from "../lib/types";

export default function Markets() {
  const [q, setQ] = useState(""); const [asset, setAsset] = useState(""); const [sort, setSort] = useState("volume_24h"); const [order, setOrder] = useState("desc");
  const [minLiq, setMinLiq] = useState("0"); const [maxSpread, setMaxSpread] = useState("1"); const [ends, setEnds] = useState("");
  const [sel, setSel] = useState<Market | null>(null);
  const qs = new URLSearchParams({ q, asset, sort, order, min_liquidity: minLiq || "0", max_spread: maxSpread || "1", limit: "300" });
  if (ends) qs.set("ends_within_days", ends);
  const res = useApi<{ total: number; items: Market[]; source: any }>(`/markets?${qs}`, { key: ["markets", qs.toString()] });
  const head = (k: string, label: string, right = true) => (
    <Th right={right}><button className={cx("inline-flex items-center gap-1 hover:text-ink", sort === k && "text-ink")} onClick={() => { if (sort === k) setOrder(order === "desc" ? "asc" : "desc"); else { setSort(k); setOrder("desc"); } }}>{label}{sort === k && (order === "desc" ? <ArrowDown size={11} /> : <ArrowUp size={11} />)}</button></Th>
  );
  const src = res.data?.source;
  return (
    <>
      <PageHeader title="Markets" sub="Live crypto prediction markets from Polymarket (Gamma + CLOB). Prices update over WebSocket." right={src && <>{src.stale && <Badge tone="warn">Stale · {src.error}</Badge>}<Badge tone={src.stream.connected ? "pos" : "warn"} dot>{src.stream.connected ? "Live stream" : "Stream offline"}</Badge></>} />
      <LadderCard />
      <Card>
        <div className="p-4 flex flex-wrap gap-3 border-b">
          <div className="relative flex-1 min-w-[220px]"><Search size={14} className="absolute left-3 top-3 text-faint" /><Input className="pl-9 font-sans" placeholder="Search markets…" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          <Select className="w-32" value={asset} onChange={(e) => setAsset(e.target.value)}><option value="">All assets</option>{["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB"].map((a) => <option key={a}>{a}</option>)}</Select>
          <Select className="w-44" value={minLiq} onChange={(e) => setMinLiq(e.target.value)}><option value="0">Any liquidity</option><option value="5000">Liquidity ≥ $5K</option><option value="25000">Liquidity ≥ $25K</option><option value="100000">Liquidity ≥ $100K</option></Select>
          <Select className="w-36" value={maxSpread} onChange={(e) => setMaxSpread(e.target.value)}><option value="1">Any spread</option><option value="0.02">Spread ≤ 0.02</option><option value="0.05">Spread ≤ 0.05</option></Select>
          <Select className="w-40" value={ends} onChange={(e) => setEnds(e.target.value)}><option value="">Any resolution date</option><option value="1">Within 1 day</option><option value="7">Within 7 days</option><option value="30">Within 30 days</option><option value="90">Within 90 days</option></Select>
        </div>
        <Async q={res} empty={{ when: (d) => d.items.length === 0, node: <Empty title={src?.error ? "No market data" : "No markets match your filters"} sub={src?.error ? `Polymarket API error: ${src.error}` : "Try loosening the filters."} /> }} skeleton={8}>
          {(d) => (<>
            <Table>
              <thead><tr><Th>Market</Th>{head("yes_price", "YES")}<Th right>NO</Th>{head("liquidity", "Liquidity")}{head("volume_24h", "24h vol")}{head("volume", "Volume")}{head("spread", "Spread")}{head("end_date", "Resolves")}<Th right>AI</Th></tr></thead>
              <tbody>{d.items.map((m) => (
                <tr key={m.id} onClick={() => setSel(m)} className="cursor-pointer hover:bg-raised/60 transition-colors">
                  <Td className="max-w-[420px]"><div className="font-medium truncate">{m.question}</div><div className="text-faint text-[11.5px] mt-0.5 flex gap-1.5">{m.assets.map((a) => <span key={a} className="text-mute">{a}</span>)}{m.event_title && <span className="truncate">· {m.event_title}</span>}</div></Td>
                  <Td right mono className="text-pos">{cents(m.yes_price)}</Td><Td right mono className="text-neg">{cents(m.no_price)}</Td>
                  <Td right mono>{usdC(m.liquidity)}</Td><Td right mono>{usdC(m.volume_24h)}</Td><Td right mono>{usdC(m.volume)}</Td>
                  <Td right mono className={m.spread > 0.05 ? "text-warn" : ""}>{m.spread.toFixed(3)}</Td><Td right mono>{until(m.end_date)}</Td>
                  <Td right>{m.ai ? <Badge tone={m.ai.edge > 0.05 ? "ai" : "mute"}><Sparkles size={10} />{(m.ai.p_model * 100).toFixed(0)}%</Badge> : <span className="text-faint">—</span>}</Td>
                </tr>))}</tbody>
            </Table>
            <div className="px-5 py-3 text-mute text-[12px]">Showing {d.items.length} of {d.total} markets{src?.skipped_invalid ? ` · ${src.skipped_invalid} non-binary markets skipped` : ""}</div>
          </>)}
        </Async>
      </Card>
      <MarketDetail market={sel} onClose={() => setSel(null)} />
    </>
  );
}
