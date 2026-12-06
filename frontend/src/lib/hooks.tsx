import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, ApiError } from "./api";
import type { Settings } from "./types";

/** Polls the backend; refresh interval comes from Settings → Preferences. */
export function useApi<T>(path: string, opts: { live?: boolean; enabled?: boolean; key?: QueryKey } = {}) {
  const { refreshMs } = usePrefs();
  return useQuery<T, ApiError>({
    queryKey: opts.key ?? [path], queryFn: () => api.get<T>(path), enabled: opts.enabled ?? true,
    refetchInterval: opts.live === false ? false : refreshMs, retry: (n, e) => e.status !== 0 && e.status < 500 ? false : n < 1,
    placeholderData: (prev) => prev,
  });
}

export function useAction<TIn, TOut>(fn: (v: TIn) => Promise<TOut>, invalidate: string[][] = [], onDone?: (r: TOut) => void) {
  const qc = useQueryClient();
  const { toast } = useToast();
  return useMutation<TOut, ApiError, TIn>({
    mutationFn: fn,
    onSuccess: (r) => { invalidate.forEach((k) => qc.invalidateQueries({ queryKey: k })); onDone?.(r); },
    onError: (e) => toast(e.message, "error"),
  });
}

// ---------- preferences (theme + refresh) ----------
const PrefCtx = createContext({ refreshMs: 15000, decimals: 2, setTheme: (_: "dark" | "light") => {} });
export const usePrefs = () => useContext(PrefCtx);
export function PrefsProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<"dark" | "light">(() => (localStorage.getItem("theme") as any) || "dark");
  const [refreshMs, setRefresh] = useState(15000);
  const [decimals, setDec] = useState(2);
  const setTheme = useCallback((t: "dark" | "light") => { setThemeState(t); localStorage.setItem("theme", t); }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => {
    api.get<Settings>("/settings").then((s) => { setRefresh(s.preferences.refresh_seconds * 1000); setDec(s.preferences.currency_decimals); setTheme(s.preferences.theme); }).catch(() => {});
  }, [setTheme]);
  const v = useMemo(() => ({ refreshMs, decimals, setTheme }), [refreshMs, decimals, setTheme]);
  return <PrefCtx.Provider value={v}>{children}</PrefCtx.Provider>;
}

// ---------- toasts ----------
type Toast = { id: number; msg: string; kind: "info" | "error" | "success" };
const ToastCtx = createContext<{ toast: (m: string, k?: Toast["kind"]) => void }>({ toast: () => {} });
export const useToast = () => useContext(ToastCtx);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const toast = useCallback((msg: string, kind: Toast["kind"] = "info") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, msg, kind }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), 5500);
  }, []);
  return (
    <ToastCtx.Provider value={{ toast }}>
      {children}
      <div className="fixed bottom-5 right-5 z-[100] flex flex-col gap-2 w-[360px] max-w-[calc(100vw-2rem)]">
        {items.map((t) => (
          <div key={t.id} role="status" className={`animate-fade-up card px-4 py-3 text-[13px] border-l-4 ${t.kind === "error" ? "border-l-neg" : t.kind === "success" ? "border-l-pos" : "border-l-ai"}`}>{t.msg}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
