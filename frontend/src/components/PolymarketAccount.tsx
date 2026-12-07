import { Check, Copy, ExternalLink, Landmark } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { formatUnits } from "viem";
import { useAccount, useChainId, useReadContracts, useSwitchChain } from "wagmi";
import { num, short, usd } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { PolymarketAccount } from "../lib/types";
import { PUSD, TOKENS, EXPLORERS, erc20Abi } from "../lib/wagmi";
import { Badge, Button, Card, CardBody, CardHeader, Empty, ErrorBox } from "./ui";

/** Polymarket holds funds and positions in an ACCOUNT wallet (deposit / proxy / safe) that is NOT the MetaMask signer address. */
export function PolymarketAccountCard() {
  const { address, isConnected } = useAccount();
  const chainId = useChainId();
  const { switchChain, isPending } = useSwitchChain();
  const [copied, setCopied] = useState(false);
  const acct = useApi<PolymarketAccount>(`/wallet/polymarket?address=${address}`, { enabled: !!address, key: ["pm-acct", address], live: false });
  const wallet = acct.data?.account_wallet as `0x${string}` | undefined;
  const onPolygon = chainId === 137;
  const polygonTokens = (TOKENS[137] ?? []).filter((t) => t.address === PUSD || t.symbol === "USDC.e");
  const cash = useReadContracts({
    contracts: polygonTokens.map((t) => ({ address: t.address, abi: erc20Abi, functionName: "balanceOf", args: [wallet!] as const, chainId: 137 })),
    query: { enabled: !!wallet && onPolygon, refetchInterval: 30000 },
  });
  const a = acct.data;
  const amount = (i: number) => { const r = cash.data?.[i]; return r?.status === "success" ? Number(formatUnits(r.result as bigint, 6)) : null; };

  return (
    <Card className="lg:col-span-3">
      <CardHeader title="Polymarket account" sub="Where your Polymarket funds and positions actually live. This app is in paper mode and never moves them."
        right={a && <Badge tone={a.same_as_signer ? "mute" : "info"}>{a.same_as_signer ? "Same address as MetaMask" : "Separate account wallet"}</Badge>} />
      <CardBody>
        {!isConnected ? <Empty icon={<Landmark size={20} />} title="Connect a wallet to look up your Polymarket account" /> : acct.error ? <ErrorBox error={acct.error} retry={() => acct.refetch()} /> : !a ? <div className="text-mute">Looking up your account…</div> : (
          <div className="space-y-4">
            <div className="grid md:grid-cols-4 gap-3">
              <div className="rounded-xl bg-raised p-3 md:col-span-2 min-w-0">
                <div className="label">Account wallet {a.source === "settings" && <span className="normal-case tracking-normal text-faint">(set in Settings)</span>}</div>
                <div className="flex items-center gap-2 mt-1"><span className="num text-[12.5px] truncate" title={a.account_wallet}>{short(a.account_wallet)}</span>
                  <button className="text-mute hover:text-ink" aria-label="Copy account wallet" onClick={() => { navigator.clipboard.writeText(a.account_wallet); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? <Check size={14} className="text-pos" /> : <Copy size={14} />}</button>
                  <a className="text-mute hover:text-ink" href={`${EXPLORERS[137]}/address/${a.account_wallet}`} target="_blank" rel="noreferrer" aria-label="Open on Polygonscan"><ExternalLink size={14} /></a></div>
              </div>
              <div className="rounded-xl bg-raised p-3"><div className="label">Cash · pUSD</div><div className="num text-[18px] font-semibold mt-1">{!onPolygon ? "—" : cash.isLoading ? "…" : amount(0) == null ? "n/a" : usd(amount(0))}</div>
                {onPolygon && (amount(1) ?? 0) > 0 && <div className="text-faint text-[11.5px] mt-0.5">+ {num(amount(1), 2)} legacy USDC.e</div>}</div>
              <div className="rounded-xl bg-raised p-3"><div className="label">Positions value</div><div className="num text-[18px] font-semibold mt-1">{a.portfolio_value == null ? "n/a" : usd(a.portfolio_value)}</div>
                <div className="text-faint text-[11.5px] mt-0.5">{a.open_positions}{a.open_positions_more ? "+" : ""} open position{a.open_positions === 1 ? "" : "s"}</div></div>
            </div>
            {!onPolygon && <div className="flex items-center gap-3 text-[12.5px] text-warn">Cash is read on Polygon: your wallet is on another network. <Button size="sm" loading={isPending} onClick={() => switchChain({ chainId: 137 })}>Switch to Polygon</Button></div>}
            {!a.has_activity && (
              <div className="rounded-xl border border-warn/30 bg-warn/8 p-3 text-[12.5px]">
                No Polymarket activity found for this address. If you trade on polymarket.com, open your profile menu there, copy the <b>account wallet</b> address and paste it in <Link to="/settings" className="underline">Settings → Wallet</Link>: Polymarket keeps funds in that smart wallet, not in your MetaMask address.
              </div>)}
            <p className="text-faint text-[12px]">Source: Polymarket public profile and Data API (read-only). Cash is read from the chain with your wallet. pUSD is the collateral all Polymarket trading settles in.</p>
          </div>)}
      </CardBody>
    </Card>
  );
}
