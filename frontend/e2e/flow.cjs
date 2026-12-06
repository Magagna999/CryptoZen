// End-to-end browser test of the wallet → propose → EIP-712 sign → position flow.
// Playwright has no MetaMask, so an EIP-1193 provider is injected that signs with a throw-away test key.
// Run (backend serving the built UI on :8000):  node e2e/flow.cjs
const { chromium } = require("playwright");
const { privateKeyToAccount, generatePrivateKey } = require("viem/accounts");
const BASE = process.env.BASE || "http://localhost:8000";

(async () => {
  const acct = privateKeyToAccount(generatePrivateKey());
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.exposeFunction("__sign", async (td) => acct.signTypedData(JSON.parse(td)));
  await page.addInitScript((address) => {
    let chain = "0x89";
    const listeners = {};
    window.ethereum = {
      isMetaMask: true,
      on: (e, f) => { (listeners[e] ||= []).push(f); }, removeListener() {},
      async request({ method, params }) {
        if (method === "eth_requestAccounts") { localStorage.setItem("mm_auth", "1"); return [address]; }
        if (method === "eth_accounts") return localStorage.getItem("mm_auth") ? [address] : [];  // like MetaMask: empty until the user approves
        if (method === "eth_chainId") return chain;
        if (method === "wallet_switchEthereumChain") { chain = params[0].chainId; (listeners.chainChanged || []).forEach((f) => f(chain)); return null; }
        if (method === "eth_signTypedData_v4") return window.__sign(params[1]);
        if (method === "eth_getBalance") return "0x0";
        if (method === "eth_call") return "0x" + "0".repeat(64);
        if (method === "eth_blockNumber") return "0x1";
        throw new Error("unsupported " + method);
      },
    };
  }, acct.address);

  const step = (m) => console.log("•", m);
  await page.goto(BASE + "/wallet", { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "Connect MetaMask" }).first().click();
  await page.getByText(acct.address).first().waitFor({ timeout: 10000 });
  step("wallet connected: " + acct.address);
  const net = await page.getByText("Polygon").first().textContent();
  step("network shown: " + net.trim());

  await page.goto(BASE + "/markets", { waitUntil: "networkidle" });
  await page.getByPlaceholder("Search markets…").fill("bitcoin");
  await page.locator("tbody tr").first().waitFor();
  await page.locator("tbody tr").first().click();
  await page.getByRole("button", { name: "Propose trade" }).click();
  await page.locator('input[type=number]').fill("20");
  await page.getByRole("button", { name: "Create proposal" }).click();
  await page.waitForURL("**/transactions");
  step("proposal created, in Transaction Center");
  await page.locator("tbody tr").first().click();
  await page.getByText("What you are authorizing").waitFor();
  await page.screenshot({ path: process.env.SHOT_DIR ? process.env.SHOT_DIR + "/review.png" : "/tmp/review.png" });
  await page.getByRole("button", { name: "Authorize with MetaMask" }).click();
  await page.getByText("Filled (paper)").waitFor({ timeout: 15000 });
  step("signature accepted by backend, paper fill recorded");

  await page.goto(BASE + "/portfolio", { waitUntil: "networkidle" });
  await page.locator("tbody tr").first().waitFor();
  const row = (await page.locator("tbody tr").first().innerText()).replace(/\s+/g, " ");
  step("open position: " + row);
  await page.screenshot({ path: process.env.SHOT_DIR ? process.env.SHOT_DIR + "/portfolio.png" : "/tmp/portfolio.png" });
  await browser.close();
  if (errors.length) { console.error("PAGE ERRORS:", errors); process.exit(1); }
  console.log("E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e.message.split("\n").slice(0,6).join(" | ")); process.exit(1); });
