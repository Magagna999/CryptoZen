import { getBalance } from "@wagmi/core";
import { CheckCircle2, Circle, Loader2, ShieldCheck, TriangleAlert, XCircle } from "lucide-react";
import { useState } from "react";
import { useAccount, useChainId, useConfig, useSignTypedData, useSwitchChain } from "wagmi";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import type { Settings } from "../lib/types";
import { Badge, Button, Card, CardBody, CardHeader, cx } from "./ui";

type State = "idle" | "running" | "ok" | "warn" | "fail";
interface Step { id: string; label: string; state: State; detail?: string; hint?: string }

const STEPS: [string, string][] = [
  ["provider", "MetaMask detected in this browser"],
  ["connected", "Wallet connected to the app"],
  ["network", "Correct network selected"],
  ["chain", "Can read from the blockchain"],
  ["sign", "Signature produced in MetaMask"],
  ["server", "Signature verified by the backend"],
];

function explain(e: any): { detail: string; hint: string } {
  const code = e?.code ?? e?.cause?.code, msg: string = e?.shortMessage || e?.message || String(e);
  if (code === 4001 || /user rejected|denied|rejected/i.test(msg)) return { detail: "You rejected the request in MetaMask.", hint: "Run the test again and press “Sign” in the MetaMask popup." };
  if (code === -32002 || /already pending/i.test(msg)) return { detail: "MetaMask already has a pending request.", hint: "Open the MetaMask extension, finish or reject the pending popup, then retry." };
  if (/chain.*not configured|unrecognized chain|4902/i.test(msg)) return { detail: "The network is not available in MetaMask.", hint: "Add the network in MetaMask (Settings → Networks) and retry." };
  if (/locked|unlock/i.test(msg)) return { detail: "MetaMask is locked.", hint: "Unlock MetaMask and retry." };
  return { detail: msg.slice(0, 220), hint: "If this persists, send this message to whoever supports the app." };
}

export function WalletTest() {
  const [steps, setSteps] = useState<Step[]>(STEPS.map(([id, label]) => ({ id, label, state: "idle" })));
  const [running, setRunning] = useState(false);
  const [summary, setSummary] = useState<{ ok: boolean; text: string } | null>(null);
  const { address, isConnected } = useAccount();
  const chainId = useChainId();
  const config = useConfig();
  const { switchChainAsync } = useSwitchChain();
  const { signTypedDataAsync } = useSignTypedData();
  const { data: settings } = useApi<Settings>("/settings", { live: false });

  const set = (id: string, patch: Partial<Step>) => setSteps((s) => s.map((x) => (x.id === id ? { ...x, ...patch } : x)));

  async function run() {
    setRunning(true); setSummary(null);
    setSteps(STEPS.map(([id, label]) => ({ id, label, state: "idle" })));
    const fail = (id: string, e: any) => { const x = typeof e === "string" ? { detail: e, hint: "" } : e && "hint" in e && "detail" in e ? (e as { detail: string; hint: string }) : explain(e); set(id, { state: "fail", ...x }); setSummary({ ok: false, text: `Stopped at “${STEPS.find((s) => s[0] === id)![1]}”.` }); setRunning(false); };
    try {
      set("provider", { state: "running" });
      const eth = (window as any).ethereum;
      if (!eth) return fail("provider", "No wallet extension found (window.ethereum is missing).") as void;
      if (!eth.isMetaMask) set("provider", { state: "warn", detail: "A wallet is present but it does not identify as MetaMask.", hint: "If you have several wallets installed, disable the others or pick MetaMask in the popup." });
      else set("provider", { state: "ok", detail: "MetaMask found" });

      set("connected", { state: "running" });
      if (!isConnected || !address) return fail("connected", { detail: "No account is connected.", hint: "Press “Connect MetaMask” (top right), approve the popup, then run the test again." }) as void;
      set("connected", { state: "ok", detail: address });

      set("network", { state: "running" });
      const expected = settings?.wallet.default_chain_id ?? 137;
      let active = chainId;
      if (active !== expected) {
        try { await switchChainAsync({ chainId: expected }); active = expected; } catch (e) { return fail("network", e) as void; }
      }
      set("network", { state: "ok", detail: `Chain ${active}${active === 137 ? " (Polygon)" : ""}` });

      set("chain", { state: "running" });
      try { const b = await getBalance(config, { address, chainId: active }); set("chain", { state: "ok", detail: `${Number(b.formatted).toFixed(4)} ${b.symbol}` }); }
      catch (e) { set("chain", { state: "warn", ...explain(e), hint: "Reading balances failed but signing may still work." }); }

      set("sign", { state: "running", detail: "Approve the signature in the MetaMask popup (it costs no gas)…" });
      const td = await api.get<any>(`/wallet/challenge?address=${address}`);
      let signature: `0x${string}`;
      try { signature = await signTypedDataAsync({ domain: td.domain, types: td.types, primaryType: td.primaryType, message: td.message }); }
      catch (e) { return fail("sign", e) as void; }
      set("sign", { state: "ok", detail: `${signature.slice(0, 18)}…` });

      set("server", { state: "running" });
      try {
        const r = await api.post<{ signer: string; allowed_signer_ok: boolean; allowed_signer: string | null }>("/wallet/verify", { address, nonce: td.message.nonce, issued_at: td.message.issuedAt, signature });
        if (!r.allowed_signer_ok) {
          set("server", { state: "warn", detail: `Signer ${r.signer.slice(0, 8)}… verified`, hint: `This address is not the “allowed signer” in Settings → Wallet (${r.allowed_signer}); trades would be refused.` });
          setSummary({ ok: true, text: "Wallet works, but the connected address is not the allowed signer." });
        } else { set("server", { state: "ok", detail: `Recovered signer ${r.signer.slice(0, 8)}… matches` }); setSummary({ ok: true, text: "All checks passed. Your wallet can authorize trades." }); }
      } catch (e: any) { return fail("server", e.message) as void; }
    } catch (e) { setSummary({ ok: false, text: `Unexpected error: ${(e as Error).message}` }); }
    setRunning(false);
  }

  const icon = (s: State) => s === "ok" ? <CheckCircle2 size={18} className="text-pos" /> : s === "fail" ? <XCircle size={18} className="text-neg" /> : s === "warn" ? <TriangleAlert size={18} className="text-warn" /> : s === "running" ? <Loader2 size={18} className="animate-spin text-ai" /> : <Circle size={18} className="text-faint" />;
  return (
    <Card className="lg:col-span-3">
      <CardHeader title="Test wallet" sub="Checks the whole path in a few seconds: browser → MetaMask → network → signature → backend. No transaction, no gas, no funds move."
        right={<Button variant="ai" loading={running} onClick={run}><ShieldCheck size={15} />{summary ? "Run again" : "Run wallet test"}</Button>} />
      <CardBody>
        <ol className="space-y-2">
          {steps.map((s, i) => (
            <li key={s.id} className={cx("flex gap-3 rounded-xl px-3 py-2.5", s.state === "fail" ? "bg-neg/8" : s.state === "warn" ? "bg-warn/8" : "bg-raised/50")}>
              <span className="mt-0.5">{icon(s.state)}</span>
              <div className="min-w-0 flex-1">
                <div className="font-medium text-[13px]">{i + 1}. {s.label}</div>
                {s.detail && <div className={cx("text-[12px] break-words", s.state === "fail" ? "text-neg" : "text-mute", s.id !== "provider" && "num")}>{s.detail}</div>}
                {s.hint && <div className="text-[12px] text-ink/80 mt-0.5">→ {s.hint}</div>}
              </div>
            </li>
          ))}
        </ol>
        {summary && <div className="mt-4"><Badge tone={summary.ok ? "pos" : "neg"}>{summary.text}</Badge></div>}
      </CardBody>
    </Card>
  );
}
