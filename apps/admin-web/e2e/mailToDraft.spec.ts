// From mail to complaint to reply draft on the screens (MVP-4 clean-up slice; ADR 0011 cases M8 and M9; R-151, R-163) in
// Chromium against the production build on one origin, synthetic only: the owner of a mailbox opens the proposals of
// their scope, fetches the mail with "Sync now" (R-169; a second press adds nothing), registers a complaint from one
// proposal in their own words and drafts the reply, which waits under "Message drafts". Refused by the server, and shown
// as it answers: a cancelled step-up, a proposal already decided, a reply by someone who reads the complaint but not the
// message, and anything by a person who may not read the complaint. The mail is the simulated provider's fixture mail;
// the second test syncs it through the same route as set-up.
import { expect, test } from "@playwright/test";

import { done, HEX64, open, person, type Person, press, setUp, setUpOk, STEP_UP_WINDOW_MS, writes } from "./people";
import { totpForSubmit } from "./totp";

const NAV = "Complaints and messages";
const MINE = "/api/v1/mailbox-scopes";
const REGISTER = "/api/v1/complaints/from-mail-proposal";
const QUOTE = "18 December 2026 is three days late for us.";          // the one complaint in the fixture mail
type Proposal = { id: number; kind: string; status: string; sha256: string; quote: string };
type Complaint = { id: number; summary: string; detail: string; mail_proposal_id: number;
  evidence: { kind: string; ref_id: number; sha256: string }[] };
type Draft = { id: number; status: string; subject: string; recipients: string[]; in_reply_to: string;
  complaint_id: number; outbox: unknown };

/** An active scope over the owner's mailbox (its screens: mailboxScopes.spec.ts), nothing synced yet. */
async function activeScope(admin: Person, owner: Person): Promise<number> {
  await fresh(admin);
  const { id } = await setUpOk<{ id: number }>(admin, "POST", "/api/v1/org/mailbox-scopes",
    { owner_id: owner.id, mailbox_ref: owner.account.email, folders: null });
  await fresh(owner);
  await setUpOk(owner, "POST", `${MINE}/${String(id)}/opt-in`, {});
  return id;
}

/** One of the scope's two lists, whole: it must fit on one page (R-172; more than one: mailPages.spec.ts). */
async function whole<T>(owner: Person, scope: number, list: string): Promise<T[]> {
  const page = await setUpOk<{ items: T[]; next: number | null }>(owner, "GET", `${MINE}/${String(scope)}/${list}`);
  expect(page.next).toBeNull();
  return page.items;
}

/** What is stored for the scope: the filed messages and the proposals. */
async function stored(owner: Person, scope: number): Promise<{ messages: unknown[]; proposals: Proposal[] }> {
  return { messages: await whole<unknown>(owner, scope, "messages"),
    proposals: await whole<Proposal>(owner, scope, "proposals") };
}

async function complaintProposal(owner: Person, scope: number): Promise<Proposal> {
  const found = (await whole<Proposal>(owner, scope, "proposals")).filter((p) => p.kind === "complaint");
  expect(found).toHaveLength(1);
  return found[0] as Proposal;
}

/** Confirms a step-up for a set-up request when the window is about to lapse. */
async function fresh(p: Person): Promise<void> {
  if (Date.now() - p.lastFresh > STEP_UP_WINDOW_MS - 15_000) {
    await setUpOk(p, "POST", "/api/v1/auth/step-up", { code: await totpForSubmit(p.account.totp_secret) });
  }
}

/** Opens the scope's proposals on the owner's screen; returns their article. */
async function openProposals(p: Person, scope: number) {
  await open(p, NAV, "My mailbox scopes");
  await p.page.getByRole("button", { name: `Open the proposals of mailbox scope ${String(scope)}` }).click();
  const article = p.page.getByRole("article", { name: `Mail proposals of mailbox scope ${String(scope)}` });
  await expect(article.getByRole("button", { name: "Sync now" })).toBeEnabled();
  return article;
}

test("the owner syncs their mailbox with the button; a mail proposal becomes a complaint and its reply a draft, on the "
  + "screens; a cancelled step-up changes nothing; nobody else can reply", async ({ browser, request }) => {
  test.setTimeout(240_000);
  const admin = await person(browser, request, "VIEWER");
  const owner = await person(browser, request, "VIEWER");
  const scope = await activeScope(admin, owner);
  const { page } = owner;

  // opening fetches nothing; the owner's press fetches the mail once, without a step-up, and shows the proposals
  const opened = owner.requests.length;
  const article = await openProposals(owner, scope);
  await expect(article.getByText("No proposal in this scope.")).toBeVisible();
  await expect(article).toContainText("The mail provider answers. Mode: simulated (invented mail, no real mailbox).");
  await expect(article).toContainText("Nothing has been fetched yet.");
  expect(writes(owner, opened)).toEqual([]);
  const [sync, asked] = [article.getByRole("button", { name: "Sync now" }), owner.stepUps];
  const syncRequest = { path: `${MINE}/${String(scope)}/sync`, body: {} };
  expect(await press(owner, sync, article.getByRole("status").filter({ hasText: /^Sync finished/ })))
    .toEqual([syncRequest]);
  await expect(article.getByRole("status")).toHaveText(/^Sync finished\. Stored: 9; already there: 1; refused: 0; /);
  await expect(article.getByRole("table", { name: "Mail proposal list" })).toBeVisible();
  const first = await stored(owner, scope);
  expect([first.messages.length > 0, first.proposals.length > 0]).toEqual([true, true]);

  // a second press adds no message and no proposal
  await expect(sync).toBeEnabled();
  expect(await press(owner, sync, article.getByRole("status").filter({ hasText: "nothing new" })))
    .toEqual([syncRequest]);
  expect(await stored(owner, scope)).toEqual(first);
  expect(owner.stepUps).toBe(asked);
  const proposal = await complaintProposal(owner, scope);

  // the proposals: the short quote, no subject, sender or other words of the message; no plain accept or discard
  await expect(article.getByRole("row").filter({ hasText: QUOTE })).toContainText(proposal.sha256);
  for (const text of ["buyer.a@", "Delivery date for order", "Original Message"]) {
    await expect(article).not.toContainText(text);
  }
  await expect(article.getByRole("button", { name: /^Write a complaint/ })).toHaveCount(1);
  await expect(article.getByRole("button", { name: /accept|discard/i })).toHaveCount(0);
  await article.getByRole("button", { name: `Write a complaint from mail proposal ${String(proposal.id)}` }).click();
  const form = article.getByRole("form", { name: `Register a complaint from mail proposal ${String(proposal.id)}` });
  await expect(form.getByLabel("Summary")).toHaveValue("");
  await expect(form.getByLabel("Detail")).toHaveValue("");
  const written = { summary: "Delivery three days late (fixture)", detail: "The promised date does not fit (fixture)." };
  await form.getByLabel("Summary").fill(written.summary);
  await form.getByLabel("Detail").fill(written.detail);

  // after the step-up window: cancelled, the server registers nothing and what was typed stays
  await page.waitForTimeout(Math.max(0, owner.lastFresh + STEP_UP_WINDOW_MS + 2_000 - Date.now()));
  const register = form.getByRole("button", { name: "Register complaint" });
  const before = owner.requests.length;
  await register.click();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
  await expect(article.getByRole("alert")).toHaveText(/^Error 401: .+/);
  const sent = { path: REGISTER, body: { scope_id: scope, proposal_id: proposal.id, ...written } };
  expect(writes(owner, before)).toEqual([sent]);
  await expect(form.getByLabel("Summary")).toHaveValue(written.summary);
  expect((await complaintProposal(owner, scope)).status).toBe("proposed");
  expect(await setUpOk<Complaint[]>(owner, "GET", "/api/v1/complaints")).toEqual([]);

  // confirmed: one complaint, in the person's words, with the message as its evidence; its id is shown
  expect(await press(owner, register, article.getByRole("status"))).toEqual([sent, sent]);
  const [complaint] = await setUpOk<Complaint[]>(owner, "GET", "/api/v1/complaints") as [Complaint];
  expect(complaint).toMatchObject({ ...written, mail_proposal_id: proposal.id,
    evidence: [{ kind: "mail_message", sha256: proposal.sha256 }] });
  const id = String(complaint.id);
  await expect(article.getByRole("status")).toHaveText(
    `Complaint ${id} registered from mail proposal ${String(proposal.id)}. It is listed under "Complaints".`);
  await expect(article.getByRole("row").filter({ hasText: QUOTE })).toContainText("accepted");
  await expect(article.getByRole("form")).toHaveCount(0);

  // the reply, on the complaint: saved as a draft, nothing queued, and no trace of it on the complaint
  await open(owner, NAV, "Complaints");
  await page.getByRole("button", { name: `Open complaint ${id}`, exact: true }).click();
  const view = page.getByRole("article", { name: `Complaint ${id}`, exact: true });
  await expect(view.getByLabel("Digest", { exact: true })).toHaveText(HEX64);
  const shown = await view.textContent();
  const reply = view.getByRole("form", { name: `Draft a reply to complaint ${id}` });
  const save = reply.getByRole("button", { name: "Save as message draft" });
  await expect(save).toBeDisabled();
  const message = { subject: "Your delivery (fixture)", body: "Dear customer,\n\nwe are looking into it.\n\nRegards" };
  const evidence = complaint.evidence[0]?.ref_id as number;
  const fill = async (f: typeof reply) => {
    await f.getByLabel("Answers mail message").selectOption(String(evidence));
    await f.getByLabel("Recipients (one address per line)").fill("buyer@customer.example");
    await f.getByLabel("Subject").fill(message.subject);
    await f.getByLabel("Body").fill(message.body);
  };
  await fill(reply);
  const wanted = { path: `/api/v1/complaints/${id}/reply-drafts`, body: { ...message,
    recipients: ["buyer@customer.example"], in_reply_to: proposal.sha256 } };
  expect(await press(owner, save, view.getByRole("status"))).toContainEqual(wanted);
  const [draft] = await setUpOk<Draft[]>(owner, "GET", "/api/v1/message-drafts") as [Draft];
  expect(draft).toMatchObject({ status: "draft", outbox: null, in_reply_to: proposal.sha256,
    complaint_id: complaint.id, subject: message.subject, recipients: ["buyer@customer.example"] });
  await expect(view.getByRole("status")).toHaveText(
    `Message draft ${String(draft.id)} is saved under "Message drafts". Nothing is sent.`);
  await view.getByRole("button", { name: "Read again" }).click();
  await expect(view.getByRole("status")).toHaveCount(0);
  await expect.poll(() => view.textContent()).toBe(shown);
  await open(owner, NAV, "Message drafts");
  await page.getByRole("button", { name: `Open message draft ${String(draft.id)}` }).click();
  const drafted = page.getByRole("article", { name: `Message draft ${String(draft.id)}` });
  await expect(drafted).toContainText(proposal.sha256);
  await expect(drafted.getByRole("form", { name: /^Approve message draft/ })).toBeVisible();     // still to be reviewed

  // a quality representative reads the complaint, not the message: refused in the server's words, no draft
  const ma = await person(browser, request, "MA");
  await open(ma, NAV, "Complaints");
  await ma.page.getByRole("button", { name: `Open complaint ${id}`, exact: true }).click();
  const theirs = ma.page.getByRole("article", { name: `Complaint ${id}`, exact: true });
  const attempt = theirs.getByRole("form", { name: `Draft a reply to complaint ${id}` });
  await fill(attempt);
  expect(await press(ma, attempt.getByRole("button", { name: "Save as message draft" }), theirs.getByRole("alert")))
    .toContainEqual(wanted);
  await expect(theirs.getByRole("alert")).toHaveText(
    "Error 422: in_reply_to must be the SHA-256 of a mail original you can read");
  await expect(attempt.getByLabel("Subject")).toHaveValue(message.subject);
  expect(await setUpOk<Draft[]>(ma, "GET", "/api/v1/message-drafts")).toEqual([]);

  // a person who may not read the complaint: not listed, and to the server it does not exist, reply or not
  await open(admin, NAV, "Complaints");
  await expect(admin.page.getByText("No complaint you may read.")).toBeVisible();
  await fresh(admin);
  const [own, missing] = [await setUp(admin, "POST", wanted.path, wanted.body),
    await setUp(admin, "POST", "/api/v1/complaints/999999/reply-drafts", wanted.body)];
  expect(own.status).toBe(404);
  expect(own).toEqual(missing);
  expect(await setUpOk<Draft[]>(admin, "GET", "/api/v1/message-drafts")).toEqual([]);
  await done(owner, ma, admin);
});

test("a proposal decided meanwhile is refused by the server, and nothing is registered", async ({ browser, request }) => {
  test.setTimeout(180_000);
  const admin = await person(browser, request, "VIEWER");
  const owner = await person(browser, request, "VIEWER");
  const scope = await activeScope(admin, owner);
  await setUpOk(owner, "POST", `${MINE}/${String(scope)}/sync`, {});
  const proposal = await complaintProposal(owner, scope);
  const article = await openProposals(owner, scope);
  await article.getByRole("button", { name: `Write a complaint from mail proposal ${String(proposal.id)}` }).click();
  const form = article.getByRole("form", { name: `Register a complaint from mail proposal ${String(proposal.id)}` });
  await form.getByLabel("Summary").fill("Too late (fixture)");
  await form.getByLabel("Detail").fill("Decided elsewhere (fixture).");
  await fresh(owner);
  await setUpOk(owner, "POST", `${MINE}/${String(scope)}/proposals/${String(proposal.id)}/discard`, {});
  await press(owner, form.getByRole("button", { name: "Register complaint" }), article.getByRole("alert"));
  await expect(article.getByRole("alert")).toHaveText(
    "Error 422: the proposal has already been decided; a decision is final");
  await expect(form.getByLabel("Summary")).toHaveValue("Too late (fixture)");           // nothing loaded again by itself
  expect(await setUpOk<Complaint[]>(owner, "GET", "/api/v1/complaints")).toEqual([]);
  await article.getByRole("button", { name: "Read again" }).click();
  await expect(article.getByRole("row").filter({ hasText: QUOTE })).toContainText("discarded");
  await expect(article.getByRole("form")).toHaveCount(0);
  await admin.close();
  await done(owner);
});
