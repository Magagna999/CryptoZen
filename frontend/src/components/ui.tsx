import clsx from "clsx";
import { AlertTriangle, Inbox, Loader2, Sparkles, X } from "lucide-react";
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";
import type { ApiError } from "../lib/api";
import { tone } from "../lib/format";

export const cx = clsx;

export function Card({ className, children, ...p }: { className?: string; children: ReactNode } & React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cx("card animate-fade-up", className)} {...p}>{children}</div>;
}
export function CardHeader({ title, sub, right, ai }: { title: ReactNode; sub?: ReactNode; right?: ReactNode; ai?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-3 px-5 pt-4 pb-3">
      <div className="min-w-0">
        <h2 className="flex items-center gap-2">{ai && <Sparkles size={14} className="text-ai" />}{title}</h2>
        {sub && <p className="text-mute text-[12px] mt-0.5">{sub}</p>}
      </div>
      {right && <div className="flex items-center gap-2 shrink-0">{right}</div>}
    </div>
  );
}
export const CardBody = ({ className, children }: { className?: string; children: ReactNode }) => <div className={cx("px-5 pb-5", className)}>{children}</div>;

export function PageHeader({ title, sub, right }: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3 mb-5">
      <div><h1>{title}</h1>{sub && <p className="text-mute mt-1">{sub}</p>}</div>
      <div className="flex items-center gap-2">{right}</div>
    </div>
  );
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ai" | "ghost" | "danger" | "pos"; size?: "sm" | "md"; loading?: boolean };
export function Button({ variant = "ghost", size = "md", loading, className, children, disabled, ...p }: BtnProps) {
  const v = {
    primary: "bg-ink text-bg hover:bg-ink/90", ai: "bg-ai text-white hover:bg-ai/90", pos: "bg-pos text-bg hover:bg-pos/90",
    danger: "bg-neg text-white hover:bg-neg/90", ghost: "bg-raised text-ink hover:bg-line border",
  }[variant];
  return (
    <button disabled={disabled || loading} className={cx("focus-ring inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-colors disabled:opacity-45 disabled:cursor-not-allowed whitespace-nowrap",
      size === "sm" ? "h-8 px-3 text-[12.5px]" : "h-9 px-4", v, className)} {...p}>
      {loading && <Loader2 size={14} className="animate-spin" />}{children}
    </button>
  );
}

const TONES = {
  pos: "bg-pos/12 text-pos", neg: "bg-neg/12 text-neg", warn: "bg-warn/12 text-warn", info: "bg-info/12 text-info",
  ai: "bg-ai/15 text-ai", mute: "bg-raised text-mute",
};
export function Badge({ tone: t = "mute", children, dot }: { tone?: keyof typeof TONES; children: ReactNode; dot?: boolean }) {
  return <span className={cx("inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11.5px] font-medium", TONES[t])}>{dot && <span className="size-1.5 rounded-full bg-current animate-pulse-dot" />}{children}</span>;
}
export const AIBadge = ({ children = "AI" }: { children?: ReactNode }) => <Badge tone="ai"><Sparkles size={11} />{children}</Badge>;

export function Stat({ label, value, sub, delta, hint }: { label: string; value: ReactNode; sub?: ReactNode; delta?: number | null; hint?: string }) {
  return (
    <Card className="p-5" title={hint}>
      <div className="label">{label}</div>
      <div className={cx("num text-[26px] font-semibold mt-2 tracking-tight", delta != null && tone(delta))}>{value}</div>
      {sub && <div className="text-mute text-[12px] mt-1">{sub}</div>}
    </Card>
  );
}

export const Delta = ({ v, children }: { v: number | null | undefined; children: ReactNode }) => <span className={cx("num", tone(v))}>{children}</span>;

export function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string | null; children: ReactNode }) {
  return (
    <label className="block">
      <span className="label block mb-1.5">{label}</span>
      {children}
      {error ? <span className="text-neg text-[12px] mt-1 block">{error}</span> : hint ? <span className="text-faint text-[12px] mt-1 block">{hint}</span> : null}
    </label>
  );
}
const inputCls = "focus-ring h-9 rounded-lg bg-raised border px-3 text-ink placeholder:text-faint";
const wFull = (c?: string) => (/(^|\s)w-/.test(c ?? "") ? "" : "w-full");
export const Input = ({ className, ...p }: InputHTMLAttributes<HTMLInputElement>) => <input className={cx(inputCls, wFull(className), "num", className)} {...p} />;
export const Select = ({ className, children, ...p }: SelectHTMLAttributes<HTMLSelectElement>) => <select className={cx(inputCls, wFull(className), className)} {...p}>{children}</select>;

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} onClick={() => onChange(!checked)}
      className={cx("focus-ring relative h-6 w-11 rounded-full transition-colors shrink-0", checked ? "bg-ai" : "bg-line")}>
      <span className={cx("absolute top-0.5 size-5 rounded-full bg-white transition-all", checked ? "left-[22px]" : "left-0.5")} />
    </button>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[] }) {
  return (
    <div className="inline-flex rounded-lg bg-raised p-0.5 border">
      {options.map((o) => (
        <button key={o.value} onClick={() => onChange(o.value)} className={cx("focus-ring h-7 px-3 rounded-md text-[12.5px] font-medium transition-colors", value === o.value ? "bg-surface text-ink shadow-sm" : "text-mute hover:text-ink")}>{o.label}</button>
      ))}
    </div>
  );
}

export function Progress({ value, max = 100, warnAt = 80, danger = 100 }: { value: number; max?: number; warnAt?: number; danger?: number }) {
  const p = Math.min(100, (value / max) * 100);
  const c = (value / max) * 100 >= danger ? "bg-neg" : (value / max) * 100 >= warnAt ? "bg-warn" : "bg-pos";
  return <div className="h-1.5 rounded-full bg-raised overflow-hidden"><div className={cx("h-full rounded-full transition-all duration-500", c)} style={{ width: `${p}%` }} /></div>;
}

export const Skeleton = ({ className }: { className?: string }) => <div className={cx("skeleton", className)} />;
export const Spinner = () => <Loader2 className="animate-spin text-mute" size={18} />;

export function Empty({ title, sub, action, icon }: { title: string; sub?: ReactNode; action?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center text-center py-12 px-6">
      <div className="size-11 rounded-xl bg-raised grid place-items-center text-mute mb-3">{icon ?? <Inbox size={20} />}</div>
      <div className="font-medium">{title}</div>
      {sub && <div className="text-mute text-[12.5px] mt-1 max-w-md">{sub}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
export function ErrorBox({ error, retry }: { error: ApiError | Error | string; retry?: () => void }) {
  const msg = typeof error === "string" ? error : error.message;
  return (
    <div className="flex items-start gap-3 rounded-xl border border-neg/30 bg-neg/8 p-4 m-4">
      <AlertTriangle size={18} className="text-neg shrink-0 mt-0.5" />
      <div className="min-w-0 flex-1"><div className="font-medium text-neg">Something went wrong</div><div className="text-mute text-[12.5px] mt-0.5 break-words">{msg}</div></div>
      {retry && <Button size="sm" onClick={retry}>Retry</Button>}
    </div>
  );
}
export function Unavailable({ title, reason }: { title: string; reason: ReactNode }) {
  return <Empty icon={<AlertTriangle size={20} />} title={`${title} — unavailable`} sub={reason} />;
}

/** Standard loading / error / empty handling for any query. */
export function Async<T>({ q, empty, skeleton = 5, children }: {
  q: { data?: T; isLoading: boolean; error: ApiError | null; refetch: () => void };
  empty?: { when: (d: T) => boolean; node: ReactNode }; skeleton?: number; children: (d: T) => ReactNode;
}) {
  if (q.error && !q.data) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  if (q.isLoading || q.data === undefined) return <div className="p-5 space-y-2.5">{Array.from({ length: skeleton }).map((_, i) => <Skeleton key={i} className="h-9" />)}</div>;
  if (empty?.when(q.data)) return <>{empty.node}</>;
  return <>{children(q.data)}</>;
}

export function Modal({ open, onClose, title, children, footer, wide }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center p-4 bg-black/60 backdrop-blur-sm" onMouseDown={onClose}>
      <div role="dialog" aria-modal className={cx("card w-full max-h-[90vh] overflow-auto animate-fade-up", wide ? "max-w-3xl" : "max-w-xl")} onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between px-6 py-4 border-b sticky top-0 bg-surface z-10"><h2 className="text-[16px]">{title}</h2><button onClick={onClose} aria-label="Close" className="focus-ring text-mute hover:text-ink rounded"><X size={18} /></button></div>
        <div className="p-6">{children}</div>
        {footer && <div className="px-6 py-4 border-t flex justify-end gap-2 sticky bottom-0 bg-surface">{footer}</div>}
      </div>
    </div>
  );
}

export const Th = ({ children, right, className }: { children?: ReactNode; right?: boolean; className?: string }) => <th className={cx("label font-medium px-4 py-2.5 text-left whitespace-nowrap border-b", right && "text-right", className)}>{children}</th>;
export const Td = ({ children, right, className, mono }: { children?: ReactNode; right?: boolean; className?: string; mono?: boolean }) => <td className={cx("px-4 py-3 border-b border-line/60", right && "text-right", mono && "num", className)}>{children}</td>;
export const Table = ({ children }: { children: ReactNode }) => <div className="overflow-x-auto"><table className="w-full text-[13px]">{children}</table></div>;

/** Probability gauge: market-implied vs AI estimate on one 0–100 track. */
export function ProbBar({ market, model, low, high }: { market: number; model?: number | null; low?: number; high?: number }) {
  return (
    <div className="relative h-2 rounded-full bg-raised">
      {low != null && high != null && <div className="absolute inset-y-0 rounded-full bg-ai/25" style={{ left: `${low * 100}%`, width: `${(high - low) * 100}%` }} />}
      <div className="absolute -top-0.5 h-3 w-1 rounded bg-info" style={{ left: `calc(${market * 100}% - 2px)` }} title={`Market ${(market * 100).toFixed(1)}%`} />
      {model != null && <div className="absolute -top-1 h-4 w-1.5 rounded bg-ai" style={{ left: `calc(${model * 100}% - 3px)` }} title={`AI ${(model * 100).toFixed(1)}%`} />}
    </div>
  );
}

export function ChartTip({ active, payload, label, fmt }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="card px-3 py-2 text-[12px] shadow-xl">
      <div className="text-mute mb-1">{typeof label === "number" && label > 1e9 ? new Date(label * (label < 1e12 ? 1000 : 1)).toLocaleString() : label}</div>
      {payload.map((p: any) => <div key={p.dataKey} className="flex items-center gap-2"><span className="size-2 rounded-full" style={{ background: p.color || p.stroke }} /><span className="text-mute">{p.name}</span><span className="num ml-auto pl-3">{fmt ? fmt(p.value) : p.value}</span></div>)}
    </div>
  );
}
