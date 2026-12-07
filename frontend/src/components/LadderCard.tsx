import { Scale } from "lucide-react";
import { ago } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { LadderStatus } from "../lib/types";
import { Async, Badge, Button, Card, CardBody, CardHeader } from "./ui";

const c = (n: number | null | undefined) => (n == null ? "—" : `${n > 0 ? "+" : ""}${(n * 100).toFixed(2)}¢`);

/** Cross-market check: a harder strike can never be more likely than an easier one. */
export function LadderCard() {
  const q = useApi<LadderStatus>("/ladders", { live: false });
  return (
    <Card className="mb-5">
      <CardHeader title={<span className="flex items-center gap-2"><Scale size={15} className="text-info" />Strike-ladder consistency</span>}
        sub="A harder strike can never be more likely than an easier one. If it is, buying YES on the easy one and NO on the hard one wins at least $1 in every outcome. Checked at real bid/ask, after taker fees."
        right={<Button size="sm" loading={q.isFetching} onClick={() => q.refetch()}>Scan now</Button>} />
      <CardBody>
        <Async q={q} skeleton={2}>{(d) => (
          <div className="space-y-4">
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              {[["Ladders", d.now.ladders], ["Pairs checked", d.now.pairs], ["Incoherent at mid", d.now.mid_violations], ["Incoherent at the touch", d.now.touch_violations]].map(([l, v]) => (
                <div key={l as string} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num text-[18px] font-semibold mt-1">{v}</div></div>))}
              <div className={`rounded-xl p-3 ${d.now.profitable ? "bg-pos/12" : "bg-raised"}`}><div className="label">Profitable after fees</div><div className={`num text-[18px] font-semibold mt-1 ${d.now.profitable ? "text-pos" : ""}`}>{d.now.profitable}</div></div>
            </div>
            {d.now.best.length > 0 && (
              <div><div className="label mb-1.5">Closest pairs · net per unit (YES easy + NO hard)</div>
                {d.now.best.slice(0, 3).map((b) => (
                  <div key={b.easy.id + b.hard.id} className="flex items-center gap-3 py-1.5 text-[12.5px] border-b border-line/50 last:border-0">
                    <span className={`num w-20 shrink-0 ${b.net > 0 ? "text-pos" : "text-mute"}`}>{c(b.net)}</span>
                    <span className="truncate text-mute">{b.easy.question} <span className="text-faint">ask {b.easy.ask.toFixed(3)}</span> · {b.hard.question.slice(-26)} <span className="text-faint">bid {b.hard.bid.toFixed(3)}</span></span>
                  </div>))}
              </div>)}
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-mute">
              <Badge tone={d.history.profitable ? "pos" : "mute"}>{d.history.profitable ? `${d.history.profitable} profitable pair(s) seen` : "no profitable pair seen yet"}</Badge>
              {d.history.scans > 0 ? <span>Recorded {d.history.scans} scan{d.history.scans === 1 ? "" : "s"} since {ago(d.history.since)} · {d.history.pairs_checked.toLocaleString()} pairs checked · best ever {c(d.history.best_net_ever)}</span>
                : <span>No scans recorded yet — they run with the data recording (Settings → Data recording).</span>}
            </div>
            <p className="text-faint text-[12px]">Historical study (14.5k pairs): ladders were coherent; the few large gaps were midpoints of empty books, not tradable. Live scans use executable quotes. Confirm depth before trusting any candidate.</p>
          </div>)}</Async>
      </CardBody>
    </Card>
  );
}
