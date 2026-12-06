import { useQueryClient } from "@tanstack/react-query";
import { Activity, BarChart3, Bell, Bot, Brain, Gauge, LayoutDashboard, LineChart, ListChecks, Menu, Settings as Cog, ShieldAlert, Wallet, X, Zap } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAccount, useConnect, useDisconnect } from "wagmi";
import { api } from "../lib/api";
import { ago, short } from "../lib/format";
import { useAction, useApi, useToast } from "../lib/hooks";
import type { Alert, Health } from "../lib/types";
import { Badge, Button, cx, Modal } from "./ui";

const NAV = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/wallet", label: "MetaMask Wallet", icon: Wallet },
  { to: "/markets", label: "Markets", icon: LineChart },
  { to: "/intelligence", label: "AI Intelligence", icon: Brain, ai: true },
  { to: "/agent", label: "AI Agent", icon: Bot, ai: true },
  { to: "/portfolio", label: "Portfolio", icon: BarChart3 },
  { to: "/transactions", label: "Transactions", icon: ListChecks },
  { to: "/risk", label: "Risk Management", icon: ShieldAlert },
  { to: "/analytics", label: "Analytics", icon: Gauge },
  { to: "/settings", label: "Settings", icon: Cog },
];

function Logo() {
  return (
    <div className="flex items-center gap-2.5 px-2">
      <div className="size-8 rounded-lg bg-gradient-to-br from-ai to-info grid place-items-center"><Zap size={16} className="text-white" /></div>
      <div className="leading-tight"><div className="font-semibold tracking-tight">CryptoScope</div><div className="text-[10.5px] tracking-[0.18em] text-ai font-medium">AI</div></div>
    </div>
  );
}

function Sidebar({ onNav }: { onNav?: () => void }) {
  const { data: h } = useApi<Health>("/health");
  const { data: txs } = useApi<{ id: number }[]>("/transactions?status=proposed", { key: ["tx-pending-count"] });
  return (
    <aside className="flex flex-col h-full w-60 bg-surface border-r p-4 gap-6">
      <Logo />
      <nav className="flex flex-col gap-0.5 flex-1">
        {NAV.map(({ to, label, icon: Icon, ai }) => (
          <NavLink key={to} to={to} end={to === "/"} onClick={onNav}
            className={({ isActive }) => cx("focus-ring group flex items-center gap-3 h-9 px-3 rounded-lg text-[13.5px] transition-colors relative",
              isActive ? "bg-raised text-ink font-medium" : "text-mute hover:text-ink hover:bg-raised/60")}>
            {({ isActive }) => (<>
              {isActive && <span className="absolute left-0 top-2 bottom-2 w-0.5 rounded bg-ai" />}
              <Icon size={16} className={cx(ai && "text-ai")} /><span className="flex-1">{label}</span>
              {to === "/transactions" && (txs?.length ?? 0) > 0 && <span className="num text-[11px] bg-ai/20 text-ai rounded px-1.5">{txs!.length}</span>}
            </>)}
          </NavLink>
        ))}
      </nav>
      <div className="rounded-xl bg-raised p-3 space-y-2 text-[12px]">
        <div className="flex items-center justify-between"><span className="text-mute">Execution</span><Badge tone={h?.mode === "live" ? "neg" : "warn"}>{(h?.mode ?? "paper").toUpperCase()}</Badge></div>
        <div className="flex items-center justify-between"><span className="text-mute">AI agent</span>{h?.agent.running ? <Badge tone="ai" dot>Running</Badge> : <Badge>Stopped</Badge>}</div>
      </div>
    </aside>
  );
}

function ConnectionChips() {
  const { data: h, error } = useApi<Health>("/health");
  const online = !!h && !error;
  const pm = h?.polymarket;
  const chip = (ok: boolean | undefined, label: string, warn?: boolean, title?: string) => (
    <span title={title} className="hidden md:inline-flex items-center gap-1.5 text-[12px] text-mute">
      <span className={cx("size-1.5 rounded-full", ok ? (warn ? "bg-warn" : "bg-pos animate-pulse-dot") : "bg-neg")} />{label}
    </span>
  );
  return (
    <div className="flex items-center gap-4">
      {chip(online, online ? "Backend" : "Backend offline", false, error?.message)}
      {chip(online && !!pm && pm.markets > 0 && !pm.error, pm?.stale ? "Data stale" : "Polymarket", !!pm?.stale, pm?.error ?? `${pm?.markets ?? 0} crypto markets`)}
      {chip(!!pm?.stream.connected, "Live stream", !pm?.stream.connected, pm?.stream.last_error ?? `${pm?.stream.messages ?? 0} messages`)}
    </div>
  );
}

export function WalletChip() {
  const { address, isConnected, chain } = useAccount();
  const { connect, connectors, isPending, error } = useConnect();
  const { disconnect } = useDisconnect();
  const { toast } = useToast();
  useEffect(() => { if (error) toast(error.message.includes("not found") ? "MetaMask not detected. Install the extension and reload." : error.message, "error"); }, [error]); // eslint-disable-line
  if (isConnected)
    return <button onClick={() => disconnect()} title="Click to disconnect" className="focus-ring h-9 px-3 rounded-lg bg-raised border flex items-center gap-2 text-[12.5px]"><span className="size-2 rounded-full bg-pos" /><span className="num">{short(address)}</span><span className="text-mute hidden sm:inline">{chain?.name}</span></button>;
  return <Button variant="ai" loading={isPending} onClick={() => connect({ connector: connectors[0] })}><Wallet size={15} />Connect MetaMask</Button>;
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { data: h } = useApi<Health>("/health");
  const { data: alerts } = useApi<Alert[]>("/alerts?limit=15", { enabled: open });
  const { toast } = useToast();
  const seen = useRef<number | null>(null);
  const qc = useQueryClient();
  const read = useAction(() => api.post("/alerts/read"), [["health"], ["/health"], ["/alerts?limit=15"]]);
  const unread = h?.unread_alerts ?? 0;
  useEffect(() => {  // surface new alerts as toasts (+ optional browser notifications)
    if (seen.current !== null && unread > seen.current) api.get<Alert[]>("/alerts?limit=3").then((a) => a.filter((x) => !x.read).slice(0, unread - (seen.current ?? 0)).forEach((x) => { toast(`${x.title}${x.body ? " — " + x.body : ""}`, x.severity === "critical" ? "error" : "info"); if ("Notification" in window && Notification.permission === "granted") new Notification(x.title, { body: x.body }); })).catch(() => {});
    seen.current = unread;
  }, [unread]); // eslint-disable-line
  useEffect(() => { const f = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); }; document.addEventListener("mousedown", f); return () => document.removeEventListener("mousedown", f); }, []);
  const sev = { info: "text-info", warning: "text-warn", critical: "text-neg" } as const;
  return (
    <div className="relative" ref={ref}>
      <button aria-label="Notifications" onClick={() => setOpen((o) => !o)} className="focus-ring relative size-9 grid place-items-center rounded-lg bg-raised border text-mute hover:text-ink">
        <Bell size={16} />{unread > 0 && <span className="absolute -top-1 -right-1 num text-[10px] min-w-4 h-4 px-1 rounded-full bg-neg text-white grid place-items-center">{unread}</span>}
      </button>
      {open && (
        <div className="absolute right-0 mt-2 w-[380px] max-w-[92vw] card shadow-2xl z-50 overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 border-b"><h2>Notifications</h2><Button size="sm" onClick={() => { read.mutate(undefined, { onSuccess: () => qc.invalidateQueries() }); }}>Mark all read</Button></div>
          <div className="max-h-[420px] overflow-auto divide-y divide-line/60">
            {!alerts?.length && <div className="p-8 text-center text-mute">No notifications yet</div>}
            {alerts?.map((a) => (
              <div key={a.id} className={cx("px-4 py-3", !a.read && "bg-ai/5")}>
                <div className="flex items-center gap-2"><Activity size={13} className={sev[a.severity]} /><span className="font-medium flex-1">{a.title}</span><span className="text-faint text-[11px]">{ago(a.created_at)}</span></div>
                {a.body && <div className="text-mute text-[12px] mt-1 break-words">{a.body}</div>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function EmergencyStop() {
  const { data: h } = useApi<Health>("/health");
  const [open, setOpen] = useState(false);
  const { toast } = useToast();
  const toggle = useAction(async (engage: boolean) => {
    const s = await api.get<any>("/settings");
    if (engage) await api.post("/agent/stop");
    return api.put("/settings", { ...s, risk: { ...s.risk, emergency_stop: engage } });
  }, [["/health"], ["/risk"], ["/agent"], ["/settings"]], () => { setOpen(false); toast("Emergency stop updated", "success"); });
  const on = h?.emergency_stop;
  return (<>
    <Button variant={on ? "danger" : "ghost"} onClick={() => (on ? toggle.mutate(false) : setOpen(true))} className={cx(!on && "text-neg")}><ShieldAlert size={15} /><span className="hidden sm:inline">{on ? "STOPPED — release" : "Emergency stop"}</span></Button>
    <Modal open={open} onClose={() => setOpen(false)} title="Engage emergency stop?" footer={<><Button onClick={() => setOpen(false)}>Cancel</Button><Button variant="danger" loading={toggle.isPending} onClick={() => toggle.mutate(true)}>Halt all trading</Button></>}>
      <p className="text-mute">This immediately stops the AI agent and blocks every new transaction authorization until you release it. Existing positions are not touched.</p>
    </Modal>
  </>);
}

export function Shell() {
  const [drawer, setDrawer] = useState(false);
  return (
    <div className="h-full flex">
      <div className="hidden lg:block shrink-0"><Sidebar /></div>
      {drawer && <div className="lg:hidden fixed inset-0 z-40 flex"><div className="relative"><Sidebar onNav={() => setDrawer(false)} /></div><div className="flex-1 bg-black/60" onClick={() => setDrawer(false)} /></div>}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-16 shrink-0 border-b bg-bg/80 backdrop-blur sticky top-0 z-30 px-4 lg:px-8 flex items-center gap-3">
          <button className="lg:hidden focus-ring size-9 grid place-items-center rounded-lg bg-raised border" onClick={() => setDrawer((d) => !d)} aria-label="Menu">{drawer ? <X size={16} /> : <Menu size={16} />}</button>
          <ConnectionChips />
          <div className="ml-auto flex items-center gap-2"><EmergencyStop /><Notifications /><WalletChip /></div>
        </header>
        <main className="flex-1 overflow-auto"><div className="max-w-[1400px] mx-auto p-4 lg:p-8"><Outlet /></div></main>
      </div>
    </div>
  );
}
