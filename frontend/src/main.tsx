import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { WagmiProvider } from "wagmi";
import App from "./App";
import { PrefsProvider, ToastProvider } from "./lib/hooks";
import { wagmiConfig } from "./lib/wagmi";
import "./index.css";

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 4000, refetchOnWindowFocus: true } } });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <WagmiProvider config={wagmiConfig}>
      <QueryClientProvider client={qc}>
        <PrefsProvider><ToastProvider><BrowserRouter><App /></BrowserRouter></ToastProvider></PrefsProvider>
      </QueryClientProvider>
    </WagmiProvider>
  </React.StrictMode>,
);
