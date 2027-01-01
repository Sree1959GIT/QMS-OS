// The demo-mode walks of docs/DEMO.md: the guided walk (section 5; the demo filled by `python -m qms_os.seed --full`,
// R-183) and the workflow walk (section 6; slice 11 review, decision 5). Run locally only, by hand, against a server in
// demo mode whose accounts were made by `python -m qms_os.auth demo-account` (R-81), with the org admin and the account
// admin granted on the host: never the test-only bootstrap, which demo mode does not have. Not part of CI (the default
// config's testDir is e2e). QMS_DEMO_ACCOUNTS holds the synthetic accounts of section 3 as JSON ({"ma": Account, ...})
// for the life of the run; nothing is written to disk. Both tests change the demo: each run needs a fresh one.
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test";

import type { Account } from "../e2e/account";
import { watchCsp } from "../e2e/csp";
import { totpForSubmit, totpStep } from "../e2e/totp";
import { openWorkflow, REQUEST, template } from "../e2e/workflow";

declare const process: { env: Record<string, string | undefined> };

const accounts = JSON.parse(process.env.QMS_DEMO_ACCOUNTS ?? "{}") as Record<string, Account | undefined>;
/** The last authenticator step each account used: a step is accepted once. */
const used = new Map<string, number>();

async function code(account: Account): Promise<string> {
  await expect.poll(() => totpStep(), { timeout: 35_000 }).toBeGreaterThan(used.get(account.email) ?? 0);
  const now = await totpForSubmit(account.totp_secret);
  used.set(account.email, totpStep());
  return now;
}

async function signIn(page: Page, account: Account, name: string): Promise<void> {
  await page.goto("/");
  await expect(page.getByText("Not signed in.")).toBeVisible();
  await page.getByLabel("Email").fill(account.email);
  await page.getByLabel("Password").fill(account.password);
  await page.getByLabel("Authenticator code").fill(await code(account));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(`Signed in as ${name}.`)).toBeVisible();
}

/** The demo's step-up window is the standard 5 minutes, so normally no dialog comes; if it does, confirm it with a
 * code from a later step than the sign-in's (each step is accepted once). */
async function confirmIfAsked(page: Page, account: Account, done: Locator) {
  const dialog = page.getByRole("dialog");
  await expect(dialog.or(done)).toBeVisible();
  if (await dialog.isVisible()) {
    await dialog.getByLabel("Authenticator code").fill(await code(account));
    await dialog.getByRole("button", { name: "Confirm" }).click();
  }
  await expect(done).toBeVisible();
}

test("demo walk-through: department, guideline, template, proposal, draft, validator refusal, fix, submit, "
  + "baseline by a second approver", async ({ page, browser }) => {
  test.setTimeout(180_000);
  const { ma, qa_head: head } = accounts;
  expect(ma && head, "QMS_DEMO_ACCOUNTS must hold the ma and qa_head accounts").toBeTruthy();
  if (!ma || !head) return;
  const violations = await watchCsp(page);

  // the quality representative, made org admin with grant-org-admin, signs in
  await signIn(page, ma, "Fixture MA");
  const org = page.getByRole("navigation", { name: "Organisation" });
  await expect(org).toBeVisible();

  // a department
  await org.getByRole("button", { name: "Departments" }).click();
  const code = `demo${String(totpStep()).slice(-4)}`;
  const create = page.getByRole("form", { name: "New department" });
  await create.getByLabel("Code").fill(code);
  await create.getByLabel("Name").fill("Demo Department (fixture)");
  await create.getByRole("button", { name: "Create department" }).click();
  const row = page.getByRole("table").getByRole("row").filter({ hasText: code });
  await confirmIfAsked(page, ma, row);
  await expect(row).toContainText("Demo Department (fixture)");

  // a guideline of the quality department and a template in it, on the Guidelines screen
  await template(page, "Demo audit template");

  // a proposal, its questions and answers, and a draft
  await openWorkflow(page, "Proposals");
  const form = page.getByRole("form", { name: "New proposal" });
  await form.getByLabel("Request").fill(REQUEST);
  await form.getByRole("button", { name: "Propose" }).click();
  const proposal = page.getByRole("article", { name: /^Proposal \d+$/ });
  await expect(proposal).toContainText("Rule: internal_audit");
  const answers = proposal.getByRole("form", { name: "Answer questions" });
  for (const step of ["plan", "conduct", "report"]) {
    await answers.locator(`input[aria-description="nodes.${step}.sla_days"]`).fill("5");
  }
  await answers.getByRole("button", { name: "Send answers" }).click();
  await expect(answers.locator('input[aria-description="nodes.plan.sla_days"]')).toHaveCount(0);
  const draft = proposal.getByRole("form", { name: "Draft a version" });
  await draft.getByLabel("Template").selectOption({ label: "Demo audit template (fixture) (internal) / Demo audit template" });
  await draft.getByLabel("Title").fill("Demo internal audit");
  await draft.getByRole("button", { name: "Create draft" }).click();

  // the validator refuses submission while the approval control is open
  const version = page.getByRole("article", { name: /^Version \d+$/ });
  await expect(version.getByRole("table", { name: "Validator results" })
    .getByRole("cell", { name: "open_question", exact: true }).first()).toBeVisible();
  await version.getByRole("button", { name: "Submit for approval" }).click();
  await expect(page.getByRole("alert")).toHaveText(/^Error 422: the workflow is incomplete: \d+ error\(s\)/);
  await expect(version).toContainText("status draft");

  // the fix: who approves the report, with what evidence and by when; then the submission is accepted
  const editor = version.getByLabel("Graph (JSON)");
  const graph = JSON.parse(await editor.inputValue()) as { nodes: Record<string, unknown>[] };
  Object.assign(graph.nodes.find((n) => n.id === "approve_report") ?? {},
    { role: "AUDITEE", evidence: ["signed audit report"], sla_days: 2 });
  await editor.fill(JSON.stringify(graph));
  await version.getByRole("button", { name: "Save graph" }).click();
  await expect(version.getByRole("status")).toHaveText("The validator reports no errors.");
  await version.getByRole("button", { name: "Submit for approval" }).click();
  await expect(version).toContainText("status proposed");
  const digest = (await version.textContent())?.match(/Digest ([0-9a-f]{64})\./)?.[1];
  expect(digest).toMatch(/^[0-9a-f]{64}$/);
  const versionId = (await version.getAttribute("aria-label"))?.replace("Version ", "") ?? "";

  // the author cannot approve their own version
  await openWorkflow(page, "Approval inbox");
  await page.getByRole("button", { name: `Review version ${versionId}` }).click();
  const own = page.getByRole("article", { name: `Review of version ${versionId}` });
  await expect(own.getByLabel("Digest")).toHaveText(digest as string);
  await own.getByRole("button", { name: "Approve this digest" }).click();
  await expect(page.getByRole("alert")).toHaveText("Error 403: Not available.");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByText("Not signed in.")).toBeVisible();

  // the head of Quality (fixture), a different qualified approver, baselines exactly the digest shown
  const context = await browser.newContext();
  const approver = await context.newPage();
  const approverViolations = await watchCsp(approver);
  await signIn(approver, head, "Fixture Quality Head");
  await expect(approver.getByRole("navigation", { name: "Organisation" })).toHaveCount(0);
  await openWorkflow(approver, "Approval inbox");
  await approver.getByRole("button", { name: `Review version ${versionId}` }).click();
  const review = approver.getByRole("article", { name: `Review of version ${versionId}` });
  await expect(review.getByLabel("Digest")).toHaveText(digest as string);
  await expect(review).toContainText("The validator reports no errors.");
  await review.getByRole("button", { name: "Approve this digest" }).click();
  const baselined = approver.getByRole("status").filter({ hasText: `Version ${versionId} baselined` });
  await confirmIfAsked(approver, head, baselined);
  await expect(baselined).toContainText(digest as string);

  for (const p of [page, approver]) {
    expect(await p.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
  }
  expect(await violations()).toEqual([]);
  expect(await approverViolations()).toEqual([]);
  console.log(`demo walk-through: department ${code}, version ${versionId} baselined, digest ${digest}`);
  await context.close();
});

type Walker = { account: Account; page: Page; violations: () => Promise<string[]>; close: () => Promise<void> };

async function walker(browser: Browser, local: string, name: string): Promise<Walker> {
  const account = accounts[local];
  if (!account) throw new Error(`QMS_DEMO_ACCOUNTS has no ${local}`);
  const context = await browser.newContext();
  const page = await context.newPage();
  const violations = await watchCsp(page);
  await signIn(page, account, name);
  return { account, page, violations, close: () => context.close() };
}

const open = (w: Walker, menu: string, screen: string) => w.page.getByRole("navigation", { name: menu })
  .getByRole("button", { name: screen, exact: true }).click();

async function press(w: Walker, button: Locator, outcome: Locator): Promise<void> {
  await button.click();
  await confirmIfAsked(w.page, w.account, outcome);
}

const MESSAGES = "Complaints and messages";

/** Opens one complaint from the list; returns what the screen shows of it. */
async function complaint(w: Walker, id: number): Promise<Locator> {
  await open(w, MESSAGES, "Complaints");
  await w.page.getByRole("button", { name: `Open complaint ${String(id)}`, exact: true }).click();
  return w.page.getByRole("article", { name: `Complaint ${String(id)}`, exact: true });
}

test("the guided walk through the filled demo, by job title", async ({ browser }) => {
  test.setTimeout(420_000);

  // steps 1 to 7: the Quality Manager, who is also the organisation admin here
  const quality = await walker(browser, "ma", "Fixture MA");
  await open(quality, "Structure", "Structure");
  for (const title of ["Managing Director (fixture)", "Warehouse Supervisor (fixture)"]) {
    await expect(quality.page.getByText(title).first()).toBeVisible();
  }
  await open(quality, "Records", "Documents");
  await expect(quality.page.getByRole("table", { name: "Document list" }).locator("tbody tr")).toHaveCount(2);
  await quality.page.getByRole("button", { name: "Open document DEMO-02" }).click();
  const document = quality.page.getByRole("article", { name: "Document 2" });
  await expect(document).toContainText("draft (submitted)");
  await press(quality, document.getByRole("button", { name: "Approve this digest" }), document.getByRole("status"));
  await expect(document.getByRole("table", { name: "Revisions" })).toContainText("approved");

  await open(quality, MESSAGES, "Complaints");
  const list = quality.page.getByRole("table", { name: "Complaints list" }).locator("tbody tr");
  await expect(list).toHaveCount(5);
  for (const [n, status] of ["detected", "human_review", "executed", "closed", "proposed"].entries()) {
    await expect(list.nth(n)).toContainText(status);
  }
  let view = await complaint(quality, 1);
  const triage = view.getByRole("form", { name: "Triage complaint 1" });
  await triage.getByLabel("Owner (person id)").fill("7");
  await press(quality, triage.getByRole("button", { name: "Confirm this digest" }), view.getByRole("status"));
  await expect(view).toContainText("person 7");
  view = await complaint(quality, 2);
  await press(quality, view.getByRole("form", { name: "Approve complaint 2" })
    .getByRole("button", { name: "Confirm this digest" }), view.getByRole("status"));
  view = await complaint(quality, 3);
  const own = view.getByRole("form", { name: "Verify independently complaint 3" });
  await own.getByLabel("Note").fill("I approved this myself.");
  await press(quality, own.getByRole("button", { name: "Confirm this digest" }), view.getByRole("alert"));
  await expect(view.getByRole("alert")).toContainText("Refused by the server (self, 403)");
  await open(quality, MESSAGES, "CAPAs");
  await expect(quality.page.getByRole("table", { name: "CAPAs list" }).locator("tbody tr")).toHaveCount(1);
  await open(quality, MESSAGES, "Message drafts");
  await expect(quality.page.getByText("No message draft of yours.")).toBeVisible();

  await open(quality, "Organisation", "Mailbox scopes");
  const grant = quality.page.getByRole("form", { name: "New mailbox scope" });
  await grant.getByRole("combobox", { name: "Owner" }).selectOption({ label: "Fixture Sales Head" });
  await grant.getByLabel("Covers").selectOption({ label: "the whole mailbox" });
  await press(quality, grant.getByRole("button", { name: "Grant mailbox scope" }),
    quality.page.getByRole("table", { name: "Mailbox scope list" }));
  await expect(quality.page.getByRole("table", { name: "Mailbox scope list" })).toContainText("awaiting_owner");

  // steps 8 to 12: the Head of Sales
  const sales = await walker(browser, "mkt_head", "Fixture Sales Head");
  await open(sales, MESSAGES, "Message drafts");
  await expect(sales.page.getByRole("table", { name: "Message draft list" }).locator("tbody tr")).toHaveCount(2);
  await sales.page.getByRole("button", { name: "Open message draft 1" }).click();
  const draft = sales.page.getByRole("article", { name: "Message draft 1" });
  await expect(draft).toContainText("ten new tubes are on their way");
  await press(sales, draft.getByRole("button", { name: "Approve this digest" }), draft.getByRole("status"));
  await expect(draft).toContainText("pending, version 1");
  await open(sales, MESSAGES, "My mailbox scopes");
  const opens = sales.page.getByRole("button", { name: "Open the proposals of mailbox scope 1" });
  await press(sales, sales.page.getByRole("button", { name: "Opt in to mailbox scope 1" }), opens);
  await opens.click();
  const proposals = sales.page.getByRole("article", { name: "Mail proposals of mailbox scope 1" });
  await expect(proposals).toContainText("simulated (invented mail, no real mailbox)");
  await proposals.getByRole("button", { name: "Sync now" }).click();
  await expect(proposals.getByRole("status")).toContainText("Sync finished. Stored: 9;");
  await proposals.getByRole("button", { name: /^Write a complaint from mail proposal/ }).first().click();
  const form = proposals.getByRole("form", { name: /^Register a complaint/ });
  await form.getByLabel("Summary").fill("Delivery three days late (fixture)");
  await form.getByLabel("Detail").fill("The promised date does not fit the plan of the customer (fixture).");
  await press(sales, form.getByRole("button", { name: "Register complaint" }),
    proposals.getByRole("status").filter({ hasText: "Complaint 6 registered" }));
  view = await complaint(sales, 6);
  const reply = view.getByRole("form", { name: "Draft a reply to complaint 6" });
  await reply.getByLabel("Answers mail message").selectOption({ index: 1 });
  await reply.getByLabel("Recipients (one address per line)").fill("buyer.a@customer-a.example");
  await reply.getByLabel("Subject").fill("Your delivery (fixture)");
  await reply.getByLabel("Body").fill("Dear customer,\n\nwe are looking into it.");
  await press(sales, reply.getByRole("button", { name: "Save as message draft" }),
    view.getByRole("status").filter({ hasText: "Message draft 3 is saved" }));

  // step 13: the Head of Quality Inspection checks an action somebody else took and approved
  const inspection = await walker(browser, "qa_head", "Fixture Quality Head");
  await open(inspection, MESSAGES, "Complaints");
  await expect(inspection.page.getByRole("table", { name: "Complaints list" }).locator("tbody tr")).toHaveCount(1);
  view = await complaint(inspection, 3);
  const verify = view.getByRole("form", { name: "Verify independently complaint 3" });
  await verify.getByLabel("Note").fill("Three later lots were measured: all tubes fit (fixture).");
  await press(inspection, verify.getByRole("button", { name: "Confirm this digest" }), view.getByRole("status"));

  // steps 14 to 17: the IT Administrator proposes, the Managing Director approves, the IT Administrator puts into use
  const it = await walker(browser, "it_head", "Fixture IT Head");
  await open(it, "Technical connections", "Connectors");
  const connectors = it.page.getByRole("region", { name: "Connectors" });
  const propose = connectors.getByRole("form", { name: "Propose a connection" });
  await propose.getByRole("textbox", { name: "Mailbox" }).fill("intake@fixture-org.example");
  await propose.getByLabel("Hosts it may reach").fill("mail.fixture-org.example");
  await propose.getByLabel("Name of the secret, never its value").fill("test-mail-secret");
  const version = connectors.getByRole("article", { name: "mail version 1" });
  await press(it, propose.getByRole("button", { name: "Propose" }), version);
  await expect(version).toContainText("waiting for approval");
  await expect(version.getByRole("button")).toHaveCount(0);
  const director = await walker(browser, "md", "Fixture Top Management");
  await open(director, "Technical connections", "Waiting for me");
  const waiting = director.page.getByRole("region", { name: "Waiting for me" });
  await press(director, waiting.getByRole("button", { name: "Approve", exact: true }), waiting.getByRole("status"));
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await press(it, version.getByRole("button", { name: "Put into use" }), connectors.getByRole("status"));
  await expect(version).toContainText("approved and in use");

  // steps 18 and 19: the Quality Manager closes what was checked, and finds the complaint from the mail
  view = await complaint(quality, 3);
  await press(quality, view.getByRole("form", { name: "Close complaint 3" })
    .getByRole("button", { name: "Confirm this digest" }), view.getByRole("status"));
  await expect(quality.page.getByRole("table", { name: "Complaints list" }).locator("tbody tr").nth(2))
    .toContainText("closed");
  await expect(quality.page.getByRole("table", { name: "Complaints list" }).locator("tbody tr")).toHaveCount(6);

  for (const w of [quality, sales, inspection, it, director]) {
    expect(await w.page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
    expect(await w.violations()).toEqual([]);
    await w.close();
  }
});
