// Capture README screenshots from a freshly seeded stack (make reset, wait for the worker, then: pnpm screenshots).
import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const WEB = process.env.WEB_URL ?? "http://localhost:3104";
const OUT = fileURLToPath(new URL("../../docs/images/", import.meta.url)); // decodes spaces in the path

const shots = [
  {
    name: "board",
    persona: "mdiaz",
    path: "/",
    act: (p) =>
      p
        .getByRole("heading", { name: /^Posted/ })
        .first()
        .waitFor(),
  },
  {
    name: "bank-change",
    persona: "mdiaz",
    path: "/invoices/INV-0072",
    act: async (p) => {
      await p.getByText("Bank details changed").first().waitFor();
      await p.locator("iframe").waitFor();
      await p.waitForTimeout(1200); // PDF render
    },
  },
  {
    name: "agent-trace",
    persona: "mdiaz",
    path: "/invoices/INV-0051",
    act: async (p) => {
      await p.getByText(/^How it got there/).click();
      await p
        .getByText(/vendor_invoice_history|Vendor invoice history/)
        .first()
        .waitFor();
      await p.getByText(/^How it got there/).scrollIntoViewIfNeeded();
    },
  },
  {
    name: "injection",
    persona: "mdiaz",
    path: "/invoices/INV-0023",
    act: async (p) => {
      await p.getByTitle("Treated as data, never as instructions").waitFor();
      await p.waitForTimeout(1200);
    },
  },
  {
    name: "approvals",
    persona: "achen",
    path: "/approvals",
    act: (p) => p.getByRole("heading", { name: "Approvals" }).waitFor(),
  },
  {
    name: "dashboard",
    persona: "sokoro",
    path: "/dashboard",
    act: (p) => p.getByText("Invoices received and posted per week").waitFor(),
  },
  {
    name: "audit",
    persona: "sokoro",
    path: "/audit",
    act: async (p) => {
      await p.getByRole("button", { name: "Verify the hash chain" }).click();
      await p.getByText("every hash links to the one before it").waitFor();
    },
  },
  {
    name: "evaluation",
    persona: "sokoro",
    path: "/evaluation",
    act: (p) => p.getByRole("heading", { name: "Three-way match" }).waitFor(),
  },
];

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch(process.env.CI ? {} : { channel: "chrome" });
for (const shot of shots) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await context.addInitScript((u) => localStorage.setItem("p2p.persona", u), shot.persona);
  const page = await context.newPage();
  await page.goto(WEB + shot.path);
  await shot.act(page);
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}${shot.name}.png` });
  await context.close();
  console.log("wrote", `${shot.name}.png`);
}
await browser.close();
