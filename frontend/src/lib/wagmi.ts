import { createConfig, custom, fallback, http } from "wagmi";
import { mainnet, polygon } from "wagmi/chains";
import { injected } from "wagmi/connectors";

function transport() {
  const eth = typeof window !== "undefined" ? (window as any).ethereum : undefined;
  return eth ? fallback([custom(eth), http()]) : http();
}

// MetaMask via the injected-provider connector. No private key ever reaches the app or backend.
export const wagmiConfig = createConfig({
  chains: [polygon, mainnet],
  connectors: [injected({ target: "metaMask" })],
  // Reads go through the wallet's own RPC when available (public RPC only as a fallback).
  transports: { [polygon.id]: transport(), [mainnet.id]: transport() },
});

// Native USDC and bridged USDC.e on Polygon (Polymarket historically settled in USDC.e).
// pUSD is the collateral Polymarket trades with (official docs: concepts/pusd, resources/contracts; ERC-20, 6 decimals, Polygon).
// USDC / USDC.e are shown because they are what wallets usually hold; they must be wrapped into pUSD before they can back trades.
export const PUSD = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB" as const;
export const TOKENS: Record<number, { symbol: string; label?: string; address: `0x${string}`; decimals: number }[]> = {
  [polygon.id]: [
    { symbol: "pUSD", label: "Polymarket collateral", address: PUSD, decimals: 6 },
    { symbol: "USDC.e", label: "legacy · wrap to pUSD to trade", address: "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174", decimals: 6 },
    { symbol: "USDC", label: "native · swap/wrap to trade", address: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", decimals: 6 },
  ],
  [mainnet.id]: [{ symbol: "USDC", address: "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", decimals: 6 }],
};
export const erc20Abi = [
  { type: "function", name: "balanceOf", stateMutability: "view", inputs: [{ name: "a", type: "address" }], outputs: [{ type: "uint256" }] },
] as const;
export const EXPLORERS: Record<number, string> = { 137: "https://polygonscan.com", 1: "https://etherscan.io" };
