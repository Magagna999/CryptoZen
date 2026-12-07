// Browser test of the Wallet page: pUSD/USDC.e token rows and the "Polymarket account" card in three situations.
// Balances come from an injected EIP-1193 provider (balanceOf answered per token); the backend answer is intercepted.
const { chromium } = require("playwright");
const { privateKeyToAccount, generatePrivateKey } = require("viem/accounts");
const { decodeFunctionData, encodeFunctionResult, parseAbi } = require("viem");
const MC = parseAbi(["function aggregate3((address target, bool allowFailure, bytes callData)[] calls) payable returns ((bool success, bytes returnData)[] returnData)"]);
const BASE = process.env.BASE || "http://localhost:8000";
const PUSD = "0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb", USDCE = "0x2791bca1f2de4661ed88a30c99a7a9449aa84174";
const ACCOUNT = "0x" + "ab".repeat(20);

const word = (n) => "0x" + BigInt(n).toString(16).padStart(64, "0");
// Answers balanceOf(holder) per token, and decodes Multicall3.aggregate3 (what wagmi's useReadContracts sends on Polygon).
function answerCall(to, data, signer) {
  if (data.startsWith("0x82ad56cb")) {
    const { args: [calls] } = decodeFunctionData({ abi: MC, data });
    return encodeFunctionResult({ abi: MC, functionName: "aggregate3", result: calls.map((c) => ({ success: true, returnData: answerCall(c.target, c.callData, signer) })) });
  }
  if (data.startsWith("0x4d2301cc")) return word(1_500_000_000_000_000_000n);          // Multicall3.getEthBalance: viem reads the native balance this way on Polygon
  if (data.startsWith("0x70a08231")) {
    const holder = "0x" + data.slice(34);
    if (to.toLowerCase() === PUSD) return word(holder.toLowerCase() === signer.toLowerCase() ? 3_000_000n : 12_500_000n);   // 3 pUSD in MetaMask, 12.5 in the account wallet
  }
  return word(0n);
}

async function newPage(browser, signer, chain) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1500 } });
  await page.exposeFunction("__call", (to, data) => answerCall(to, data, signer));
  await page.addInitScript(([address, chain, PUSD, USDCE]) => {
    localStorage.setItem("mm_auth", "1"); let ch = chain;
    const hex = (n) => "0x" + BigInt(n).toString(16).padStart(64, "0");
    window.ethereum = { isMetaMask: true, on() {}, removeListener() {},
      async request({ method, params }) {
        if (method === "eth_requestAccounts" || method === "eth_accounts") return [address];
        if (method === "eth_chainId") return ch;
        if (method === "wallet_switchEthereumChain") { ch = params[0].chainId; return null; }
        if (method === "eth_getBalance") return hex(1_500_000_000_000_000_000n);       // 1.5 POL
        if (method === "eth_blockNumber") return "0x10";
        if (method === "eth_call") return window.__call(params[0].to, params[0].data);
        throw new Error("unsupported " + method);
      } };
  }, [signer, chain, PUSD, USDCE]);
  return page;
}
const body = async (p) => (await p.locator("main").innerText()).replace(/\s+/g, " ");

(async () => {
  const signer = privateKeyToAccount(generatePrivateKey()).address;
  const browser = await chromium.launch(); const results = [];
  const check = (name, ok, extra = "") => { results.push(ok); console.log(ok ? "PASS" : "FAIL", name, ok ? "" : extra); };
  const shot = (n) => (process.env.SHOT_DIR || "/tmp") + `/${n}.png`;

  // 1) linked account wallet with funds and positions
  let p = await newPage(browser, signer, "0x89");
  await p.route("**/api/wallet/polymarket*", (r) => r.fulfill({ json: { signer, account_wallet: ACCOUNT, source: "profile", same_as_signer: false, portfolio_value: 321.5, open_positions: 3, open_positions_more: false, has_activity: true } }));
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" }); await p.getByText("Separate account wallet").waitFor({ timeout: 10000 }); await p.waitForTimeout(1200);
  let t = await body(p);
  check("token rows: pUSD labelled as Polymarket collateral, USDC.e as legacy", /pUSD\s*Polymarket collateral/.test(t) && /USDC\.e\s*legacy/.test(t), t.slice(0, 0));
  check("MetaMask balances read per asset: 1.5 POL and 3 pUSD", /POL Polygon 1\.5 /.test(t) && /pUSD Polymarket collateral Polygon 3 /.test(t), t.slice(t.indexOf("ASSET"), t.indexOf("ASSET") + 200));
  check("account card: separate wallet, cash $12.50 pUSD, value $321.50, 3 positions", /Separate account wallet/.test(t) && /\$12\.50/.test(t) && /\$321\.50/.test(t) && /3 open positions/.test(t));
  check("no 'no activity' warning when there is activity", !/No Polymarket activity found/.test(t));
  await p.screenshot({ path: shot("wallet-account-found") }); await p.close();

  // 2) nothing found: honest message with the next step
  p = await newPage(browser, signer, "0x89");
  await p.route("**/api/wallet/polymarket*", (r) => r.fulfill({ json: { signer, account_wallet: signer, source: "profile", same_as_signer: true, portfolio_value: 0, open_positions: 0, open_positions_more: false, has_activity: false } }));
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" }); await p.getByText("No Polymarket activity found").waitFor({ timeout: 10000 });
  t = await body(p);
  check("no activity: explains how to set the account wallet", /Same address as MetaMask/.test(t) && /profile menu/.test(t) && /Settings → Wallet/.test(t));
  await p.screenshot({ path: shot("wallet-account-none") }); await p.close();

  // 3) wallet on another network: no wrong data, offer to switch
  p = await newPage(browser, signer, "0x1");
  await p.route("**/api/wallet/polymarket*", (r) => r.fulfill({ json: { signer, account_wallet: ACCOUNT, source: "settings", same_as_signer: false, portfolio_value: 10, open_positions: 1, open_positions_more: false, has_activity: true } }));
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" }); await p.getByText("Cash is read on Polygon").waitFor({ timeout: 10000 });
  t = await body(p);
  check("wrong network: cash not shown (no misleading zero), switch offered, source noted", /Cash · pUSD —/i.test(t) && /Switch to Polygon/.test(t) && /\(set in Settings\)/.test(t));
  await p.close();

  await browser.close();
  if (results.includes(false)) process.exit(1);
  console.log("WALLET PAGE E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e.message.split("\n").slice(0, 5).join(" | ")); process.exit(1); });
