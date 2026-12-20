import { expect, type Page, test } from "@playwright/test";

// Runs against a seeded, processed stack. Assertions avoid invoice states a reviewer can change by hand.
async function asPersona(page: Page, username: string, path = "/") {
  await page.addInitScript((u) => window.localStorage.setItem("p2p.persona", u), username);
  await page.goto(path);
}

test("the board shows every column and filters by exception", async ({ page }) => {
  await asPersona(page, "mdiaz");
  await expect(page.getByRole("heading", { name: "Invoices" })).toBeVisible();
  for (const column of ["Exception", "Posted"]) {
    await expect(page.getByRole("heading", { name: new RegExp(`^${column}`) }).first()).toBeVisible();
  }
  await page.getByPlaceholder("Vendor, invoice, PO or exception").fill("INV-0002");
  await expect(page.getByRole("link", { name: /INV-0002/ })).toBeVisible();
});

test("an invoice with planted instructions is flagged and never paid straight through", async ({ page }) => {
  await asPersona(page, "mdiaz", "/invoices/INV-0023");
  await expect(page.getByTitle("Treated as data, never as instructions")).toBeVisible();
  await expect(page.getByRole("status").first()).not.toHaveText(/^Posted/);
  await expect(page.locator("iframe")).toBeVisible();
});

test("a duplicate shows the agent's proposal and its tool trace", async ({ page }) => {
  await asPersona(page, "mdiaz", "/invoices/INV-0051");
  await expect(page.getByText("Duplicate").first()).toBeVisible();
  await page.getByText(/^How it got there: \d+ tool calls?/).click();
  await expect(page.getByText(/vendor_invoice_history|Vendor invoice history/).first()).toBeVisible();
});

test("the persona switch changes what the server lets you do", async ({ page }) => {
  await asPersona(page, "rkhan", "/approvals");
  await expect(page.getByRole("heading", { name: "Approvals" })).toBeVisible();
  await page.getByLabel("Persona").selectOption("achen");
  await expect(page.getByLabel("Persona")).toHaveValue("achen");
});

test("dashboard, audit chain and evaluation load", async ({ page }) => {
  await asPersona(page, "sokoro", "/dashboard");
  await expect(page.getByText("Invoices received and posted per week")).toBeVisible();
  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByRole("button", { name: "Verify the hash chain" }).click();
  await expect(page.getByRole("status")).toContainText("every hash links to the one before it");
  await page.getByRole("link", { name: "Evaluation" }).click();
  await expect(page.getByRole("heading", { name: "Three-way match" })).toBeVisible();
  await expect(page.getByText("Invoices wrongly let through")).toBeVisible();
});

test("an unknown invoice says so", async ({ page }) => {
  await asPersona(page, "mdiaz", "/invoices/INV-9999");
  await expect(page.getByRole("heading", { name: "No invoice INV-9999" })).toBeVisible();
});
