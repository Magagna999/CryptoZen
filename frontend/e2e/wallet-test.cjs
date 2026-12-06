// Browser test of the "Test wallet" diagnostic with an injected EIP-1193 provider (3 scenarios).
// Run (backend serving the built UI on :8000):  node e2e/wallet-test.cjs
const { chromium } = require("playwright");
const { privateKeyToAccount, generatePrivateKey } = require("viem/accounts");
const BASE = process.env.BASE || "http://localhost:8000";

async function newPage(browser, acct, { startChain = "0xa", reject = false, authorized = true }) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await page.exposeFunction("__sign", async (td) => acct.signTypedData(JSON.parse(td)));
  await page.addInitScript(([address, startChain, reject, authorized]) => {
    let chain = startChain; const L = {};
    if (authorized) localStorage.setItem("mm_auth", "1"); else localStorage.removeItem("mm_auth");
    window.ethereum = { isMetaMask: true, on: (e, f) => { (L[e] ||= []).push(f); }, removeListener() {},
      async request({ method, params }) {
        if (method === "eth_requestAccounts") { localStorage.setItem("mm_auth", "1"); return [address]; }
        if (method === "eth_accounts") return localStorage.getItem("mm_auth") ? [address] : [];
        if (method === "eth_chainId") return chain;
        if (method === "wallet_switchEthereumChain") { chain = params[0].chainId; (L.chainChanged || []).forEach((f) => f(chain)); return null; }
        if (method === "eth_signTypedData_v4") { if (reject) { const e = new Error("User rejected the request."); e.code = 4001; throw e; } return window.__sign(params[1]); }
        if (method === "eth_getBalance") return "0x2386f26fc10000";
        if (method === "eth_call") return "0x" + "0".repeat(64);
        if (method === "eth_blockNumber") return "0x1";
        throw new Error("unsupported " + method);
      } };
  }, [acct.address, startChain, reject, authorized]);
  return page;
}
const text = async (page, sel) => (await page.locator(sel).first().innerText()).replace(/\s+/g, " ");

(async () => {
  const acct = privateKeyToAccount(generatePrivateKey());
  const browser = await chromium.launch();
  const out = [];
  const check = (name, ok, extra = "") => { out.push(ok); console.log(ok ? "PASS" : "FAIL", name, extra); };

  // 1) wallet on the wrong network (Optimism) -> test switches to Polygon and everything passes
  let p = await newPage(browser, acct, { startChain: "0xa" });
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" });
  await p.getByRole("button", { name: "Run wallet test" }).click();
  await p.getByText("All checks passed").waitFor({ timeout: 15000 });
  const t1 = await text(p, "ol");
  check("happy path incl. automatic network switch", /Chain 137 \(Polygon\)/.test(t1) && /matches/.test(t1), t1.slice(0, 0));
  await p.screenshot({ path: (process.env.SHOT_DIR || "/tmp") + "/wallet-test-ok.png" });
  await p.close();

  // 2) user rejects the signature -> clear message and hint, test stops at step 5
  p = await newPage(browser, acct, { reject: true });
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" });
  await p.getByRole("button", { name: "Run wallet test" }).click();
  await p.getByText("Stopped at").waitFor({ timeout: 15000 });
  const t2 = await text(p, "ol");
  check("rejection is explained", /You rejected the request in MetaMask/.test(t2) && /Run the test again/.test(t2) && !/matches/.test(t2));
  await p.screenshot({ path: (process.env.SHOT_DIR || "/tmp") + "/wallet-test-rejected.png" });
  await p.close();

  // 3) not connected -> stops at step 2 with the instruction to connect
  p = await newPage(browser, acct, { authorized: false });
  await p.goto(BASE + "/wallet", { waitUntil: "networkidle" });
  await p.getByRole("button", { name: "Run wallet test" }).click();
  await p.getByText("Stopped at").waitFor({ timeout: 15000 });
  const t3 = await text(p, "ol");
  check("not-connected is explained", /No account is connected/.test(t3) && /Connect MetaMask/.test(t3));
  await p.close();

  await browser.close();
  if (out.includes(false)) process.exit(1);
  console.log("WALLET TEST E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e.message.split("\n").slice(0, 5).join(" | ")); process.exit(1); });
