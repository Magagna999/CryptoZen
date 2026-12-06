import { Check, Copy, ExternalLink, Wallet } from "lucide-react";
import { useAccount, useBalance, useBlockNumber, useChainId, useConnect, useDisconnect, useReadContracts, useSwitchChain } from "wagmi";
import { formatUnits } from "viem";
import { Async, Badge, Button, Card, CardBody, CardHeader, Empty, PageHeader, Table, Td, Th, Unavailable } from "../components/ui";
import { ago, num, short } from "../lib/format";
import { useApi, useToast } from "../lib/hooks";
import { EXPLORERS, TOKENS, erc20Abi, wagmiConfig } from "../lib/wagmi";
import { useState } from "react";
import { WalletTest } from "../components/WalletTest";
import { PolymarketAccountCard } from "../components/PolymarketAccount";

export default function WalletPage() {
  const { address, isConnected, connector, status } = useAccount();
  const chainId = useChainId();
  const { connect, connectors, isPending, error } = useConnect();
  const { disconnect } = useDisconnect();
  const { switchChain, isPending: switching } = useSwitchChain();
  const { toast } = useToast();
  const [copied, setCopied] = useState(false);
  const chain = wagmiConfig.chains.find((c) => c.id === chainId);
  const native = useBalance({ address, query: { enabled: !!address, refetchInterval: 20000 } });
  const block = useBlockNumber({ watch: false, query: { enabled: isConnected, refetchInterval: 15000 } });
  const tokens = TOKENS[chainId] ?? [];
  const bal = useReadContracts({ contracts: tokens.map((t) => ({ address: t.address, abi: erc20Abi, functionName: "balanceOf", args: [address!] as const, chainId })), query: { enabled: !!address && tokens.length > 0, refetchInterval: 20000 } });
  const hist = useApi<{ available: boolean; reason?: string; items: any[] }>(`/wallet/history?address=${address}&chain_id=${chainId}`, { enabled: !!address, key: ["wh", address, chainId], live: false });
  const hasMM = typeof window !== "undefined" && !!(window as any).ethereum;
  return (
    <>
      <PageHeader title="MetaMask Wallet" sub="Connect to review balances and authorize trades. Keys never leave MetaMask." />
      <div className="grid lg:grid-cols-3 gap-5">
        <Card className="lg:col-span-1">
          <CardHeader title="Connection" right={isConnected ? <Badge tone="pos" dot>Connected</Badge> : <Badge>Disconnected</Badge>} />
          <CardBody className="space-y-4">
            {!isConnected ? (<>
              <div className="rounded-xl bg-raised p-4 text-center"><div className="size-12 rounded-2xl bg-ai/15 text-ai grid place-items-center mx-auto mb-3"><Wallet size={22} /></div>
                <div className="font-medium">Connect your wallet</div><p className="text-mute text-[12.5px] mt-1">Used to sign EIP-712 authorizations for AI-proposed trades and to show your balances.</p></div>
              <Button variant="ai" className="w-full" loading={isPending || status === "connecting"} onClick={() => connect({ connector: connectors[0] })}>Connect MetaMask</Button>
              {!hasMM && <p className="text-warn text-[12.5px]">MetaMask was not detected in this browser. <a className="underline" href="https://metamask.io/download" target="_blank" rel="noreferrer">Install it</a> and reload.</p>}
              {error && <p className="text-neg text-[12.5px]">{error.message}</p>}
            </>) : (<>
              <div><div className="label mb-1">Address</div><div className="flex items-center gap-2"><span className="num break-all text-[12.5px]">{address}</span>
                <button className="text-mute hover:text-ink" aria-label="Copy" onClick={() => { navigator.clipboard.writeText(address!); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? <Check size={14} className="text-pos" /> : <Copy size={14} />}</button>
                {EXPLORERS[chainId] && <a className="text-mute hover:text-ink" href={`${EXPLORERS[chainId]}/address/${address}`} target="_blank" rel="noreferrer"><ExternalLink size={14} /></a>}</div></div>
              <dl className="text-[12.5px] grid grid-cols-2 gap-y-2.5">
                <dt className="text-mute">Wallet</dt><dd className="text-right">{connector?.name}</dd>
                <dt className="text-mute">Network</dt><dd className="text-right">{chain?.name ?? `Chain ${chainId}`}</dd>
                <dt className="text-mute">Chain ID</dt><dd className="text-right num">{chainId}</dd>
                <dt className="text-mute">Native token</dt><dd className="text-right">{chain?.nativeCurrency.symbol ?? "—"}</dd>
                <dt className="text-mute">Latest block</dt><dd className="text-right num">{block.data?.toString() ?? "—"}</dd>
                <dt className="text-mute">Status</dt><dd className="text-right"><Badge tone={chainId === 137 ? "pos" : "warn"}>{chainId === 137 ? "Ready (Polygon)" : "Switch to Polygon for Polymarket"}</Badge></dd>
              </dl>
              <div className="flex gap-2 flex-wrap">{wagmiConfig.chains.filter((c) => c.id !== chainId).map((c) => <Button key={c.id} size="sm" loading={switching} onClick={() => switchChain({ chainId: c.id }, { onError: (e) => toast(e.message, "error") })}>Switch to {c.name}</Button>)}
                <Button size="sm" variant="danger" onClick={() => disconnect()}>Disconnect</Button></div>
            </>)}
          </CardBody>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title="MetaMask token balances" sub="What your MetaMask address holds on-chain. Polymarket trades with pUSD, which usually sits in your Polymarket account wallet (card below)." />
          {!isConnected ? <Empty title="Connect a wallet to see balances" /> : (
            <Table><thead><tr><Th>Asset</Th><Th>Network</Th><Th right>Balance</Th></tr></thead><tbody>
              <tr><Td className="font-medium">{native.data?.symbol ?? chain?.nativeCurrency.symbol}</Td><Td className="text-mute">{chain?.name}</Td><Td right mono>{native.isLoading ? "…" : native.error ? <span className="text-neg">error</span> : num(Number(native.data?.formatted), 4)}</Td></tr>
              {tokens.map((t, i) => { const r = bal.data?.[i]; return <tr key={t.address}><Td className="font-medium">{t.symbol}{t.label && <span className="block text-faint text-[11.5px] font-normal">{t.label}</span>}</Td><Td className="text-mute">{chain?.name}</Td><Td right mono>{bal.isLoading ? "…" : r?.status === "success" ? num(Number(formatUnits(r.result as bigint, t.decimals)), 2) : <span className="text-neg">error</span>}</Td></tr>; })}
              {!tokens.length && <tr><Td className="text-mute" >No tracked tokens on this network.</Td><Td /><Td /></tr>}
            </tbody></Table>)}
        </Card>
        <PolymarketAccountCard />
        <WalletTest />
        <Card className="lg:col-span-3">
          <CardHeader title="Transaction history" sub="On-chain activity for the connected address" />
          {!isConnected ? <Empty title="Connect a wallet to see history" /> : (
            <Async q={hist} skeleton={3}>{(h) => !h.available ? <Unavailable title="On-chain history" reason={h.reason} /> : !h.items.length ? <Empty title="No transactions found" /> : (
              <Table><thead><tr><Th>Hash</Th><Th>Method</Th><Th>From</Th><Th>To</Th><Th>When</Th><Th>Status</Th></tr></thead><tbody>
                {h.items.map((t) => <tr key={t.hash}><Td mono><a className="text-info hover:underline" target="_blank" rel="noreferrer" href={`${EXPLORERS[chainId]}/tx/${t.hash}`}>{short(t.hash)}</a></Td><Td>{t.method || "transfer"}</Td><Td mono>{short(t.from)}</Td><Td mono>{short(t.to)}</Td><Td className="text-mute">{ago(t.ts)}</Td><Td><Badge tone={t.ok ? "pos" : "neg"}>{t.ok ? "Success" : "Failed"}</Badge></Td></tr>)}</tbody></Table>)}</Async>)}
        </Card>
      </div>
    </>
  );
}
