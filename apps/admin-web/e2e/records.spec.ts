// The read-only record screens (MVP-3 slice 7; ADR 0010 (h); R-112 A, R-122) in Chromium against the production build
// on one origin. The e2e server holds FXD-01 to FXD-07 and the skill registry records (apps/api/tests/e2e_server.py,
// load_records). A quality representative (QMS role MA: confidential document grant) and a viewer (VIEWER: public),
// both org admins from the test-only bootstrap, each in a browser context of their own. Each sees exactly the rows
// the server lets them read, with statuses, dates, classification and the full digest; every request the screens
// make is a GET to a record route, and the same request made directly with the same session (a fetch from the same
// page, after the screens' requests were recorded) gives the same status and body; a record the viewer may not read is
// a 404 when asked for directly, and the screens never asked for it. (Playwright's own request context is not used for
// the direct requests: it does not send the session cookie, which is `Secure`, over plain HTTP to 127.0.0.1.)
import { expect, type Page, type Response, test } from "@playwright/test";

import { bootstrap, signIn } from "./account";
import { watchCsp } from "./csp";

const RECORD = /^\/api\/v1\/(documents(\/\d+)?|skills\/versions(\/\d+)?|agent-role-profiles(\/\d+)?)$/;
const HEX64 = /^[0-9a-f]{64}$/;
type Seen = { method: string; path: string; status: number; body: unknown };

/** Records every API response the page receives until the returned function is called, which stops recording and
 * gives each one's method, path, status and JSON body. */
function watchApi(page: Page): () => Promise<Seen[]> {
  const pending: Promise<Seen>[] = [];
  const record = (r: Response) => {
    const url = new URL(r.url());
    if (url.pathname.startsWith("/api/")) {
      pending.push(r.json().then((body: unknown) => ({ method: r.request().method(),
        path: `${url.pathname}${url.search}`, status: r.status(), body })));
    }
  };
  page.on("response", record);
  return () => {
    page.off("response", record);
    return Promise.all(pending);
  };
}

/** A GET made directly from the signed-in page (same origin, the session cookie), as the person could make it. */
async function direct(page: Page, path: string): Promise<{ status: number; body: unknown }> {
  return page.evaluate(async (path) => {
    const r = await fetch(path, { credentials: "same-origin" });
    return { status: r.status, body: (await r.json()) as unknown };
  }, path);
}

/** Each request the screens made was a GET to a record route, and the same request made directly with the same
 * session gives the same status and body. */
async function sameAsDirect(page: Page, seen: Seen[]): Promise<void> {
  expect(seen.length).toBeGreaterThan(0);
  for (const s of seen) {
    expect(`${s.method} ${s.path}`).toMatch(new RegExp(`^GET ${RECORD.source.slice(1, -1)}$`));
    expect(await direct(page, s.path), s.path).toEqual({ status: s.status, body: s.body });
  }
}

function openRecords(page: Page, title: string) {
  return page.getByRole("navigation", { name: "Records" }).getByRole("button", { name: title }).click();
}

const idOf = async (page: Page, name: RegExp) =>
  Number(((await page.getByRole("article", { name }).getAttribute("aria-label")) ?? "").split(" ").at(-1));

test("records: each person sees exactly the rows the server lets them read, with status, dates, classification and "
  + "the full digest; the screens make only GET requests the person can make directly", async ({ page, request,
  browser }) => {
  const violations = await watchCsp(page);
  const ma = await bootstrap(request, "MA");
  await signIn(page, ma);
  const maSeen = watchApi(page);

  // documents: all seven (MA reads confidential documents), FXD-01's revisions with their full digests
  await openRecords(page, "Documents");
  const docs = page.getByRole("table", { name: "Document list" });
  await expect(docs.getByRole("row")).toHaveCount(8);
  await expect(docs.getByRole("row").filter({ hasText: "FXD-06" })).toContainText("confidential");
  await expect(docs.getByRole("row").filter({ hasText: "FXD-07" })).toContainText("obsolete");
  await page.getByRole("button", { name: "Open document FXD-01" }).click();
  const fxd01 = page.getByRole("article", { name: /^Document \d+$/ });
  const revisions = fxd01.getByRole("table", { name: "Revisions" });
  await expect(revisions.getByRole("row")).toHaveCount(4);
  await expect(revisions.getByRole("row").nth(1)).toContainText(/^A \(id \d+\)superseded2025-01-01—internal/);
  await expect(revisions.getByRole("row").nth(2)).toContainText(/^B \(id \d+\)approved2026-03-01—internal/);
  await expect(revisions.getByRole("row").nth(3)).toContainText(/^C \(id \d+\)draft2027-03-01—internal/);
  await expect(fxd01.getByLabel("Digest of revision C")).toHaveText("none (not submitted)");
  const fxd01Id = await idOf(page, /^Document \d+$/);
  const digestB = (await fxd01.getByLabel("Digest of revision B").textContent()) ?? "";
  expect(digestB).toMatch(HEX64);

  // skill versions: the approved one (from FXD-01 rev B) and the proposed confidential one, full digests
  await openRecords(page, "Skill versions");
  const versions = page.getByRole("table", { name: "Skill version list" });
  await expect(versions.getByRole("row")).toHaveCount(3);
  const approved = versions.getByRole("row").filter({ hasText: "document-review-reminder" });
  await expect(approved).toContainText("approved");
  await expect(approved).toContainText("internal");
  await expect(versions.getByRole("row").filter({ hasText: "cost-baseline-lookup" })).toContainText(
    /proposedconfidential/);
  const versionId = Number(await approved.getByRole("cell").first().textContent());
  const versionDigest = (await page.getByLabel(`Digest of skill version ${String(versionId)}`).textContent()) ?? "";
  expect(versionDigest).toMatch(HEX64);
  await page.getByRole("button", { name: `Open skill version ${String(versionId)}` }).click();
  const version = page.getByRole("article", { name: `Skill version ${String(versionId)}` });
  await expect(version.getByLabel("Digest", { exact: true })).toHaveText(versionDigest);
  await expect(version.getByLabel("Source revision digest")).toHaveText(digestB);
  await expect(version).toContainText("FXD-01 revision B");

  // role profiles: the proposed quality profile listing that skill version
  await openRecords(page, "Role profiles");
  const profiles = page.getByRole("table", { name: "Role profile list" });
  await expect(profiles.getByRole("row")).toHaveCount(2);
  await expect(profiles.getByRole("row").nth(1)).toContainText(
    new RegExp(`^\\d+quality1proposedinternal${String(versionId)}`));
  await expect(profiles.getByRole("row").nth(1).getByLabel(/^Digest of role profile \d+$/)).toHaveText(HEX64);

  await sameAsDirect(page, await maSeen());
  // the digest shown is the server's, in full
  const fxd01Direct = await direct(page, `/api/v1/documents/${String(fxd01Id)}`);
  expect((fxd01Direct.body as { revisions: { revision_label: string; digest: string | null }[] }).revisions
    .find((r) => r.revision_label === "B")?.digest).toBe(digestB);

  // a viewer (public documents only) in a browser of their own
  const viewerAccount = await bootstrap(request, "VIEWER");
  const context = await browser.newContext();
  const viewer = await context.newPage();
  const viewerViolations = await watchCsp(viewer);
  await signIn(viewer, viewerAccount);
  const viewerSeen = watchApi(viewer);
  await openRecords(viewer, "Documents");
  const viewerDocs = viewer.getByRole("table", { name: "Document list" });
  await expect(viewerDocs.getByRole("row")).toHaveCount(2);
  await expect(viewerDocs.getByRole("row").nth(1)).toContainText("FXD-05");
  await expect(viewerDocs.getByRole("row").nth(1)).toContainText("public");
  await openRecords(viewer, "Skill versions");
  await expect(viewer.getByText("No skill version you may read.")).toBeVisible();
  await openRecords(viewer, "Role profiles");                // an org admin reads role profiles (R-101)
  await expect(viewer.getByRole("table", { name: "Role profile list" }).getByRole("row")).toHaveCount(2);
  const seenByViewer = await viewerSeen();
  await sameAsDirect(viewer, seenByViewer);
  expect(seenByViewer.map((s) => s.path)).not.toContain(`/api/v1/documents/${String(fxd01Id)}`);
  // what the viewer may not read is the same 404 as a record that does not exist, asked for directly
  const hiddenAndMissing: [string, string][] = [[`/api/v1/documents/${String(fxd01Id)}`, "/api/v1/documents/999999"],
    [`/api/v1/skills/versions/${String(versionId)}`, "/api/v1/skills/versions/999999"]];
  for (const [hidden, missing] of hiddenAndMissing) {
    const r = await direct(viewer, hidden);
    expect(r.status).toBe(404);
    expect(r).toEqual(await direct(viewer, missing));
  }

  for (const p of [page, viewer]) {
    await expect(p.getByRole("dialog")).toHaveCount(0);
    expect(await p.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
  }
  expect(await violations()).toEqual([]);
  expect(await viewerViolations()).toEqual([]);
  await context.close();
});
