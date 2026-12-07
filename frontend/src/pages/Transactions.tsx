import { CheckCircle2, ExternalLink, ShieldCheck, XCircle } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useAccount, useChainId, useSignTypedData, useSwitchChain } from "wagmi";
import { api, ApiError } from "../lib/api";
import { Async, Badge, Button, Card, Empty, Modal, PageHeader, Segmented, Table, Td, Th } from "../components/ui";
import { WalletChip } from "../components/layout";
import { ago, cents, dateTime, num, pct, short, usd } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { Check, Settings, Tx } from "../lib/types";

const TONE = { proposed: "info", awaiting_signature: "warn", confirmed: "pos", failed: "neg", rejected: "mute" } as const;
const LABEL = { proposed: "Proposed", awaiting_signature: "Awaiting signature", confirmed: "Confirmed", failed: "Failed", rejected: "Rejected" } as const;
const FILTERS = { pending: "proposed,awaiting_signature", confirmed: "confirmed", failed: "failed,rejected", all: "" };

export function Checks({ checks }: { checks: Check[] | null | undefined }) {
  if (!checks?.length) return <div className="text-mute text-[12.5px]">No risk checks recorded.</div>;
  return (<div className="grid sm:grid-cols-2 gap-2">{checks.map((c) => (
    <div key={c.name} className={`flex items-start gap-2 rounded-lg px-3 py-2 ${c.passed ? "bg-pos/8" : "bg-neg/10"}`}>
      {c.passed ? <CheckCircle2 size={15} className="text-pos mt-0.5 shrink-0" /> : <XCircle size={15} className="text-neg mt-0.5 shrink-0" />}
      <div className="min-w-0"><div className="font-medium text-[12.5px]">{c.name}</div><div className="text-mute text-[11.5px] break-words">{c.detail}</div></div>
    </div>))}</div>);
}

function Review({ id, onClose }: { id: number; onClose: () => void }) {
  const { data: tx, error, refetch } = useApi<Tx>(`/transactions/${id}`, { key: ["tx", id] });
  const { data: settings } = useApi<Settings>("/settings", { live: false });
  const { address, isConnected } = useAccount();
  const chainId = useChainId();
  const { switchChainAsync } = useSwitchChain();
  const { signTypedDataAsync } = useSignTypedData();
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const invalidate = [["/transactions?status=proposed,awaiting_signature"], ["/transactions"], ["/portfolio"], ["/dashboard"], ["tx-pending-count"], ["/risk"]];
  const reject = useAction(() => api.post(`/transactions/${id}/reject`), invalidate, () => { toast("Transaction rejected", "info"); onClose(); });

  async function authorize() {
    if (!tx || !isConnected || !address) return;
    setBusy(true);
    try {
      const td = await api.get<any>(`/transactions/${id}/typed-data`);
      if (chainId !== td.domain.chainId) await switchChainAsync({ chainId: td.domain.chainId });
      const signature = await signTypedDataAsync({ domain: td.domain, types: td.types, primaryType: td.primaryType, message: td.message });
      const done = await api.post<Tx>(`/transactions/${id}/authorize`, { address, signature });
      qc.invalidateQueries();
      toast(done.status === "confirmed" ? `Confirmed (paper) @ ${cents(done.fill_price)}` : `Failed: ${done.error}`, done.status === "confirmed" ? "success" : "error");
      await refetch();
    } catch (e: any) {
      toast(e instanceof ApiError ? e.message : e?.shortMessage || e?.message || "Signature cancelled", "error");
    } finally { setBusy(false); }
  }
  const actionable = tx && (tx.status === "proposed" || tx.status === "awaiting_signature");
  const checks = tx?.recheck ?? tx?.risk_checks;
  const blocked = checks?.some((c) => !c.passed);
  const wrongSigner = !!(settings?.wallet.allowed_address && address && settings.wallet.allowed_address.toLowerCase() !== address.toLowerCase());
  return (
    <Modal open onClose={onClose} wide title={tx ? `Transaction #${tx.id}` : "Transaction"}
      footer={tx && actionable ? <>
        <Button onClick={() => reject.mutate(undefined as never)} loading={reject.isPending}>Reject</Button>
        {!isConnected ? <WalletChip /> : <Button variant="ai" loading={busy} disabled={blocked || wrongSigner} onClick={authorize}><ShieldCheck size={15} />Authorize with MetaMask</Button>}
      </> : <Button onClick={onClose}>Close</Button>}>
      {error && !tx ? <div className="text-neg">{error.message}</div> : !tx ? <div className="text-mute">Loading…</div> : (
        <div className="space-y-5">
          <div><div className="font-medium text-[15px]">{tx.question}</div><div className="flex gap-2 mt-2"><Badge tone={TONE[tx.status]}>{LABEL[tx.status]}</Badge><Badge tone={tx.source === "agent" ? "ai" : "mute"}>{tx.source === "agent" ? "AI proposal" : "Manual"}</Badge><Badge tone="warn">{tx.mode.toUpperCase()}</Badge></div></div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {[["Side", `BUY ${tx.outcome}`], ["Amount", usd(tx.size_usd)], ["Limit price", cents(tx.price)], ["Est. shares", num(tx.shares)],
              ["Taker fee (est.)", tx.fee_usd != null ? usd(tx.fee_usd, 3) : "—"], ["Book depth (5¢)", tx.depth_usd != null ? usd(tx.depth_usd, 0) : "—"], ["Live ask", tx.live_price != null ? cents(tx.live_price) : "—"], ["AI probability", tx.p_model != null ? pct(tx.p_model) : "—"], ["Market (YES)", tx.p_market != null ? pct(tx.p_market) : "—"], ["Max payout", usd(tx.shares)]].map(([l, v]) => (
              <div key={l} className="rounded-xl bg-raised p-3"><div className="label">{l}</div><div className="num text-[15px] font-semibold mt-1">{v}</div></div>))}
          </div>
          <div><h2 className="mb-2">Risk checks {actionable && <span className="text-mute font-normal text-[12px]">(re-evaluated live)</span>}</h2><Checks checks={checks} /></div>
          {tx.error && <div className="rounded-xl border border-neg/30 bg-neg/8 p-3 text-neg text-[12.5px]">{tx.error}</div>}
          {tx.status === "confirmed" && <div className="rounded-xl bg-pos/8 p-3 text-[12.5px]">Filled (paper) at <b className="num">{cents(tx.fill_price)}</b> · signed by <span className="num">{short(tx.wallet_address)}</span></div>}
          {actionable && <div className="rounded-xl border bg-raised/60 p-4 text-[12.5px] space-y-1.5">
            <div className="font-medium flex items-center gap-2"><ShieldCheck size={15} className="text-ai" />What you are authorizing</div>
            <p className="text-mute">MetaMask will ask you to sign an <b>EIP-712 typed message</b> describing exactly this order (market, side, limit price, amount, nonce). It is <b>not</b> an on-chain transaction: no gas, no funds move. The backend verifies the signature, re-checks risk limits and price slippage, then records the fill in <b>paper mode</b>. Live order placement on Polymarket's CLOB is not implemented.</p>
            {wrongSigner && <p className="text-neg">Only {short(settings!.wallet.allowed_address)} may authorize (Settings → Wallet). Switch account in MetaMask.</p>}
            {blocked && <p className="text-neg">Authorization is disabled while a risk check fails.</p>}
          </div>}
        </div>)}
    </Modal>
  );
}

export default function Transactions() {
  const [f, setF] = useState<keyof typeof FILTERS>("pending");
  const [open, setOpen] = useState<number | null>(null);
  const q = useApi<Tx[]>(`/transactions?status=${FILTERS[f]}`, { key: ["/transactions?status=" + FILTERS[f]] });
  const counts = useApi<Tx[]>("/transactions?limit=500", { key: ["/transactions"] });
  const c = (s: string[]) => counts.data?.filter((t) => s.includes(t.status)).length ?? 0;
  return (
    <>
      <PageHeader title="Transaction Center" sub="Review every proposed order, check risk, then authorize with MetaMask" />
      <Card>
        <div className="p-4 border-b flex flex-wrap items-center gap-3">
          <Segmented value={f} onChange={setF} options={[{ value: "pending", label: `Pending · ${c(["proposed", "awaiting_signature"])}` }, { value: "confirmed", label: `Confirmed · ${c(["confirmed"])}` }, { value: "failed", label: `Failed / rejected · ${c(["failed", "rejected"])}` }, { value: "all", label: "All" }]} />
        </div>
        <Async q={q} empty={{ when: (d) => !d.length, node: <Empty title={f === "pending" ? "Nothing waiting for review" : "No transactions"} sub={f === "pending" ? "AI proposals and manual trades from the Markets page appear here." : undefined} /> }} skeleton={5}>
          {(d) => <Table><thead><tr><Th>#</Th><Th>Market</Th><Th>Side</Th><Th right>Amount</Th><Th right>Price</Th><Th>Source</Th><Th>Status</Th><Th>Created</Th><Th /></tr></thead><tbody>
            {d.map((t) => (<tr key={t.id} className="hover:bg-raised/60 cursor-pointer" onClick={() => setOpen(t.id)}>
              <Td mono>{t.id}</Td><Td className="max-w-[360px] truncate">{t.question}</Td><Td><Badge tone={t.outcome === "YES" ? "pos" : "neg"}>BUY {t.outcome}</Badge></Td>
              <Td right mono>{usd(t.size_usd)}</Td><Td right mono>{cents(t.fill_price ?? t.price)}</Td><Td><Badge tone={t.source === "agent" ? "ai" : "mute"}>{t.source}</Badge></Td>
              <Td><Badge tone={TONE[t.status]}>{LABEL[t.status]}</Badge></Td><Td className="text-mute">{ago(t.created_at)}</Td><Td><ExternalLink size={13} className="text-faint" /></Td></tr>))}</tbody></Table>}
        </Async>
      </Card>
      {open != null && <Review id={open} onClose={() => setOpen(null)} />}
    </>
  );
}
