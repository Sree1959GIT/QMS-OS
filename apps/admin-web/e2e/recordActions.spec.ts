// Review and approve actions on the record screens (MVP-3 slice 8; ADR 0010 (h); R-112 B, R-123) in Chromium against
// the production build on one origin. These tests change the fixture's records, so they run as their own project
// against a second e2e server of their own, started fresh (playwright.config.ts); the records are those the e2e
// server loads (apps/api/tests/e2e_server.py, load_records) and what the tests propose through the API from a
// signed-in page. Synthetic accounts from the test-only bootstrap, each in a browser context of its own: quality
// representatives (QMS role MA), one of them with a declared delegation, and an auditor (AUDITOR); all are org admins,
// so all may read role profiles; only MA reads the drafts (R-159). On each record the screen shows the full digest the person confirms and
// sends exactly that digest to the existing step-up route; every refusal is the server's (`self`, `not_qualified`,
// `delegation`, `digest_mismatch`) and is shown as refused with its code, and the record does not change; an approval
// after the step-up window opens exactly one dialog and is sent once more, with the same digest.
import { type Browser, type APIRequestContext, expect, type Locator, type Page, type Request,
  test } from "@playwright/test";

import { type Account, bootstrap, signIn } from "./account";
import { watchCsp } from "./csp";
import { totpForSubmit, totpStep } from "./totp";
import { call, ok, stepUpIfAsked } from "./workflow";

const DOCS = "/api/v1/documents";
const SKILLS = "/api/v1/skills/versions";
const PROFILES = "/api/v1/agent-role-profiles";
const STEP_UP_WINDOW_MS = 35_000;          // apps/api/tests/e2e_server.py
const ACTION = new RegExp("^/api/v1/(documents/revisions/\\d+/approve|documents/\\d+/obsoletion/approve|"
  + "skills/versions/\\d+/(review|approve)|agent-role-profiles/\\d+/(review|approve))$");
const HEX64 = /^[0-9a-f]{64}$/;

type Person = { account: Account; page: Page; signedInAt: number; lastFresh: number; actions: Request[];
  stepUps: Request[]; violations: () => Promise<string[]>; close: () => Promise<void> };

/** A fresh synthetic account signed in in a browser context of its own; records its action and step-up requests. */
async function person(browser: Browser, request: APIRequestContext, role: string, delegation = false):
  Promise<Person> {
  const account = await bootstrap(request, role, delegation);
  const context = await browser.newContext();
  const page = await context.newPage();
  const violations = await watchCsp(page);
  const p: Person = { account, page, signedInAt: 0, lastFresh: 0, actions: [], stepUps: [], violations,
    close: () => context.close() };
  page.on("request", (r) => {
    const path = new URL(r.url()).pathname;
    if (r.method() === "POST" && ACTION.test(path)) p.actions.push(r);
    if (r.method() === "POST" && path === "/api/v1/auth/step-up") p.stepUps.push(r);
  });
  page.on("response", (r) => {
    if (r.request().method() === "POST" && new URL(r.url()).pathname === "/api/v1/auth/step-up" && r.ok()) {
      p.lastFresh = Date.now();
    }
  });
  await signIn(page, account);
  p.signedInAt = p.lastFresh = Date.now();
  return p;
}

async function done(...people: Person[]): Promise<void> {
  for (const p of people) {
    expect(await p.page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
    expect(await p.violations()).toEqual([]);
    for (const r of p.actions) {
      expect(Object.keys(r.postDataJSON() as object)).toEqual(["digest"]);
    }
    await p.close();
  }
}

function openRecords(page: Page, title: string) {
  return page.getByRole("navigation", { name: "Records" }).getByRole("button", { name: title }).click();
}

/** Opens a record from its list (after another screen, so that it is loaded again) and returns its article. */
async function openRecord(page: Page, screen: string, button: string, article: string | RegExp): Promise<Locator> {
  await openRecords(page, screen === "Documents" ? "Role profiles" : "Documents");
  await openRecords(page, screen);
  await page.getByRole("button", { name: button }).click();
  return page.getByRole("article", { name: article });
}

const refused = (article: Locator, reason: string, status: number) => article.getByRole("alert")
  .filter({ hasText: new RegExp(`^Refused by the server \\(${reason}, ${String(status)}\\): .+`) });
const accepted = (article: Locator, name: string, digest: string) => article.getByRole("status")
  .filter({ hasText: `${name}: accepted by the server with digest ${digest}.` });

/** Presses the action's button with the digest shown; confirms a step-up if the server asked for one; then waits for
 * `outcome`. Returns the digest the request carried. */
async function press(who: Person, form: Locator, outcome: Locator): Promise<string> {
  const before = who.actions.length;
  await form.getByRole("button").click();
  await stepUpIfAsked(who.page, who.account, who.signedInAt, outcome);
  const sent = who.actions.slice(before);
  expect(sent.length).toBeGreaterThan(0);
  const digests = sent.map((r) => (r.postDataJSON() as { digest: string }).digest);
  expect(new Set(digests).size).toBe(1);
  return digests[0] as string;
}

async function get<T>(page: Page, path: string): Promise<T> {
  const r = await call(page, "GET", path);
  expect(r.status, path).toBe(200);
  return r.body as T;
}

type Doc = { id: number; doc_ref: string; revisions: { id: number; revision_label: string; status: string;
  digest: string | null }[] };
type Version = { id: number; skill_key: string; status: string; digest: string; reviewed_by_id: number | null;
  manifest: { process_owner: { person_id: number } } };
type Profile = { id: number; status: string; digest: string; reviewed_by_id: number | null;
  approved_by_id: number | null };

async function documentId(page: Page, ref: string): Promise<number> {
  const docs = await get<{ id: number; doc_ref: string }[]>(page, DOCS);
  return (docs.find((d) => d.doc_ref === ref) as { id: number }).id;
}

test("documents: self, delegation and digest_mismatch refused by the server and shown as refused; "
  + "the approval after the step-up window: one dialog, one retry with the digest shown", async ({ browser,
  request }) => {
  test.setTimeout(240_000);
  const author = await person(browser, request, "MA");
  const fxd01 = await documentId(author.page, "FXD-01");
  const revC = (await get<Doc>(author.page, `${DOCS}/${String(fxd01)}`)).revisions
    .find((r) => r.revision_label === "C") as Doc["revisions"][number];
  expect(revC.status).toBe("draft");
  // the author submits FXD-01 rev C (a fixture draft) and so contributes to it
  const d1 = (await ok(author.page, "POST", `${DOCS}/revisions/${String(revC.id)}/submit`)).digest as string;
  expect(d1).toMatch(HEX64);
  const name = `Approve revision C (id ${String(revC.id)})`;
  const revision = `${DOCS}/revisions/${String(revC.id)}`;
  const unchanged = async (digest: string) => expect(await get<{ status: string; digest: string }>(author.page,
    revision)).toMatchObject({ status: "draft", digest });

  // the author: self
  let article = await openRecord(author.page, "Documents", "Open document FXD-01", /^Document \d+$/);
  let form = article.getByRole("form", { name });
  await expect(form.getByLabel(`Digest to confirm (${name})`)).toHaveText(d1);
  await expect(article.getByLabel("Digest of revision C")).toHaveText(d1);
  expect(await press(author, form, refused(article, "self", 403))).toBe(d1);
  await unchanged(d1);

  // an auditor, org admin or not, is no author: the draft is not theirs to read, and so not to approve (R-159)
  const auditor = await person(browser, request, "AUDITOR");
  article = await openRecord(auditor.page, "Documents", "Open document FXD-01", /^Document \d+$/);
  await expect(article).toContainText("FXD-01");
  await expect(article.getByRole("form", { name })).toHaveCount(0);
  expect((await call(auditor.page, "GET", revision)).status).toBe(404);
  expect((await call(auditor.page, "POST", `${revision}/approve`, { digest: d1 })).status).toBe(404);
  await unchanged(d1);

  // a quality representative with a delegation
  const delegated = await person(browser, request, "MA", true);
  article = await openRecord(delegated.page, "Documents", "Open document FXD-01", /^Document \d+$/);
  form = article.getByRole("form", { name });
  expect(await press(delegated, form, refused(article, "delegation", 403))).toBe(d1);
  await unchanged(d1);

  // another quality representative opens the revision; the author then withdraws, changes and resubmits it
  const approver = await person(browser, request, "MA");
  article = await openRecord(approver.page, "Documents", "Open document FXD-01", /^Document \d+$/);
  form = article.getByRole("form", { name });
  await expect(form.getByLabel(`Digest to confirm (${name})`)).toHaveText(d1);
  await ok(author.page, "POST", `${revision}/withdraw`);
  await ok(author.page, "PATCH", revision, { effective_date: "2027-03-02" });
  const d2 = (await ok(author.page, "POST", `${revision}/submit`)).digest as string;
  expect(d2).toMatch(HEX64);
  expect(d2).not.toBe(d1);
  expect(await press(approver, form, refused(article, "digest_mismatch", 409))).toBe(d1);
  await unchanged(d2);

  // loaded again, the screen shows the new digest; after the step-up window the approval asks for a step-up once
  article = await openRecord(approver.page, "Documents", "Open document FXD-01", /^Document \d+$/);
  form = article.getByRole("form", { name });
  await expect(form.getByLabel(`Digest to confirm (${name})`)).toHaveText(d2);
  await approver.page.waitForTimeout(Math.max(0, approver.lastFresh + STEP_UP_WINDOW_MS + 2_000 - Date.now()));
  expect(totpStep()).toBeGreaterThan(totpStep(approver.lastFresh));
  const before = approver.actions.length;
  const stepUpsBefore = approver.stepUps.length;
  await form.getByRole("button", { name: "Approve this digest" }).click();
  const dialog = approver.page.getByRole("dialog");
  await expect(dialog).toHaveCount(1);
  await dialog.getByLabel("Authenticator code").fill(await totpForSubmit(approver.account.totp_secret));
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(accepted(article, name, d2)).toHaveCount(1);
  await expect(dialog).toHaveCount(0);
  const sent = approver.actions.slice(before);
  expect(sent).toHaveLength(2);
  expect(await Promise.all(sent.map(async (r) => (await r.response())?.status()))).toEqual([401, 200]);
  expect(sent.map((r) => r.postDataJSON() as unknown)).toEqual([{ digest: d2 }, { digest: d2 }]);
  expect(approver.stepUps.length - stepUpsBefore).toBe(1);
  expect(await get<{ status: string; digest: string }>(author.page, revision))
    .toMatchObject({ status: "approved", digest: d2 });
  await expect(article.getByRole("form", { name })).toHaveCount(0);           // approved: nothing more to approve

  await done(author, auditor, delegated, approver);
});

test("skill versions: the author's review refused (self) and shown as refused; another quality representative "
  + "reviews the digest shown; approving is refused for anyone but the process owner (not_qualified)", async ({
  browser, request }) => {
  test.setTimeout(180_000);
  const author = await person(browser, request, "MA");
  const versions = await get<Version[]>(author.page, SKILLS);
  const qaHead = (versions.find((v) => v.skill_key === "document-review-reminder") as Version).manifest
    .process_owner.person_id;
  const cost = versions.find((v) => v.skill_key === "cost-baseline-lookup") as Version;
  expect(cost.status).toBe("proposed");
  const fxd05 = await documentId(author.page, "FXD-05");
  const rev1 = (await get<Doc>(author.page, `${DOCS}/${String(fxd05)}`)).revisions
    .find((r) => r.revision_label === "1") as Doc["revisions"][number];
  const reviewDue = new Date(Date.now() + 365 * 86_400_000).toISOString().slice(0, 10);
  const own = await ok(author.page, "POST", SKILLS, { skill_key: "e2e-public-reminder",
    title: "E2E public reminder (fixture)", purpose: "Remind a reader of a public document (fixture).",
    triggers: ["a reader asks (fixture)"], process_owner_id: qaHead, source_revision_id: rev1.id,
    prohibited_actions: ["approve or change a document"], approval_points: ["the process owner approves"],
    tests: [{ question: "Which revision is cited?", expected: "FXD-05 rev 1" }], allowed_data_class: "public",
    review_due: reviewDue });
  const ownId = String(own.id);

  // the author may not review their own version
  let article = await openRecord(author.page, "Skill versions", `Open skill version ${ownId}`,
    `Skill version ${ownId}`);
  let form = article.getByRole("form", { name: `Review skill version ${ownId}` });
  await expect(form.getByLabel(`Digest to confirm (Review skill version ${ownId})`)).toHaveText(own.digest as string);
  expect(await press(author, form, refused(article, "self", 403))).toBe(own.digest);
  expect((await get<Version>(author.page, `${SKILLS}/${ownId}`)).status).toBe("proposed");

  // another quality representative reviews the proposed fixture version, then may not approve it
  const reviewer = await person(browser, request, "MA");
  const costId = String(cost.id);
  article = await openRecord(reviewer.page, "Skill versions", `Open skill version ${costId}`,
    `Skill version ${costId}`);
  form = article.getByRole("form", { name: `Review skill version ${costId}` });
  await expect(form.getByLabel(`Digest to confirm (Review skill version ${costId})`)).toHaveText(cost.digest);
  expect(await press(reviewer, form, accepted(article, `Review skill version ${costId}`, cost.digest)))
    .toBe(cost.digest);
  const reviewed = await get<Version>(reviewer.page, `${SKILLS}/${costId}`);
  expect(reviewed.status).toBe("reviewed");
  expect(reviewed.reviewed_by_id).not.toBeNull();
  form = article.getByRole("form", { name: `Approve skill version ${costId}` });
  await expect(form.getByLabel(`Digest to confirm (Approve skill version ${costId})`)).toHaveText(cost.digest);
  expect(await press(reviewer, form, refused(article, "not_qualified", 403))).toBe(cost.digest);
  expect((await get<Version>(reviewer.page, `${SKILLS}/${costId}`)).status).toBe("reviewed");

  await done(author, reviewer);
});

test("role profiles: self (review and approval), not_qualified and delegation refused by the server and shown as "
  + "refused; another quality representative reviews and approves the digest shown", async ({ browser,
  request }) => {
  test.setTimeout(240_000);
  const author = await person(browser, request, "MA");
  const p = await ok(author.page, "POST", PROFILES, { profile_key: "project",
    purpose: "Assist a project manager (fixture).", max_classification: "public", skill_version_ids: [] });
  const id = String(p.id);
  const digest = p.digest as string;
  const review = `Review role profile ${id}`;
  const approve = `Approve role profile ${id}`;
  const open = (who: Person) => openRecord(who.page, "Role profiles", `Open role profile ${id}`,
    `Role profile ${id}`);
  const state = async () => get<Profile>(author.page, `${PROFILES}/${id}`);

  let article = await open(author);
  let form = article.getByRole("form", { name: review });
  await expect(form.getByLabel(`Digest to confirm (${review})`)).toHaveText(digest);
  expect(await press(author, form, refused(article, "self", 403))).toBe(digest);
  expect((await state()).status).toBe("proposed");

  const steward = await person(browser, request, "MA");
  article = await open(steward);
  expect(await press(steward, article.getByRole("form", { name: review }), accepted(article, review, digest)))
    .toBe(digest);
  expect((await state()).status).toBe("reviewed");

  const auditor = await person(browser, request, "AUDITOR");                 // an org admin reads profiles
  article = await open(auditor);
  form = article.getByRole("form", { name: approve });
  await expect(form.getByLabel(`Digest to confirm (${approve})`)).toHaveText(digest);
  expect(await press(auditor, form, refused(article, "not_qualified", 403))).toBe(digest);

  const delegated = await person(browser, request, "MA", true);
  article = await open(delegated);
  expect(await press(delegated, article.getByRole("form", { name: approve }),
    refused(article, "delegation", 403))).toBe(digest);

  article = await open(author);
  expect(await press(author, article.getByRole("form", { name: approve }), refused(article, "self", 403)))
    .toBe(digest);
  expect(await state()).toMatchObject({ status: "reviewed", approved_by_id: null });

  article = await open(steward);
  expect(await press(steward, article.getByRole("form", { name: approve }), accepted(article, approve, digest)))
    .toBe(digest);
  const approved = await state();
  expect(approved.status).toBe("approved");
  expect(approved.approved_by_id).not.toBeNull();
  await expect(article.getByRole("form")).toHaveCount(0);

  await done(author, steward, auditor, delegated);
});
