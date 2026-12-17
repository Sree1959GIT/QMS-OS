// The message drafts screen (MVP-4 slice 12; ADR 0011 (m); R-138 A, R-123, R-152) in Chromium against the production
// build on one origin, synthetic only. The person whose message it is sees the exact message and its full digest; the
// screen sends exactly that digest. A draft changed meanwhile is refused by the server (`digest_mismatch`) and shown as
// refused; after the step-up window the approval opens one dialog and is sent once more, unchanged. Someone else, a
// quality representative included, sees nothing.
import { expect, test } from "@playwright/test";

import { done, HEX64, open, person, press, refused, setUp, setUpOk, STEP_UP_WINDOW_MS, writes } from "./people";
import { totpForSubmit } from "./totp";

const DRAFTS = "/api/v1/message-drafts";
const NAV = "Complaints and messages";
const BODY = "Dear customer,\n\n  your part leaves on Friday <b>as agreed</b>.\n\nRegards";
type Draft = { id: number; version: number; digest: string; status: string;
  outbox: { status: string; digest: string; draft_version: number } | null };

test("drafts review: the exact message and the full digest are shown and sent; a changed draft is refused by the "
  + "server; one dialog after the step-up window; a decided draft is final", async ({ browser, request }) => {
  test.setTimeout(180_000);
  const sender = await person(browser, request, "VIEWER");
  const message = { recipients: ["buyer@customer.example"], subject: "Delivery of your part", body: BODY,
    attachments: [] };
  const first = await setUpOk<Draft>(sender, "POST", DRAFTS, message);
  const id = String(first.id);
  expect(first.digest).toMatch(HEX64);

  const { page } = sender;
  const article = page.getByRole("article", { name: `Message draft ${id}` });
  const approve = article.getByRole("form", { name: `Approve message draft ${id}` });
  const shown = approve.getByLabel(`Digest to confirm (Approve message draft ${id})`);
  await open(sender, NAV, "Message drafts");
  await page.getByRole("button", { name: `Open message draft ${id}` }).click();
  await expect(shown).toHaveText(first.digest);
  await expect(article.getByLabel("Digest", { exact: true })).toHaveText(first.digest);
  expect(await article.getByLabel("Body").textContent()).toBe(BODY);
  await expect(article).toContainText("buyer@customer.example");
  await expect(article).toContainText(sender.account.email);

  // the message changes after it was shown: the digest on the screen is refused, and the draft stays a draft
  const second = await setUpOk<Draft>(sender, "POST", `${DRAFTS}/${id}/revise`, { ...message,
    recipients: ["buyer@customer.example", "someone-else@customer.example"], expected_version: first.version,
    digest: first.digest });
  expect(second.digest).not.toBe(first.digest);
  const button = approve.getByRole("button", { name: "Approve this digest" });
  expect(await press(sender, button, refused(article, "digest_mismatch", 409)))
    .toEqual([{ path: `${DRAFTS}/${id}/approve`, body: { expected_version: first.version, digest: first.digest } }]);
  expect(await setUpOk<Draft>(sender, "GET", `${DRAFTS}/${id}`)).toMatchObject({ status: "draft", outbox: null });

  // read again: the new recipients and digest; after the step-up window, one dialog and one retry, the same body
  await article.getByRole("button", { name: "Read again" }).click();
  await expect(shown).toHaveText(second.digest);
  await expect(article).toContainText("someone-else@customer.example");
  await page.waitForTimeout(Math.max(0, sender.lastFresh + STEP_UP_WINDOW_MS + 2_000 - Date.now()));
  const before = sender.requests.length;
  const stepUps = sender.stepUps;
  await button.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toHaveCount(1);
  expect(await setUpOk<Draft>(sender, "GET", `${DRAFTS}/${id}`)).toMatchObject({ status: "draft" });
  await dialog.getByLabel("Authenticator code").fill(await totpForSubmit(sender.account.totp_secret));
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(article.getByRole("status")).toHaveText(
    `Approve message draft ${id}: accepted by the server for version ${String(second.version)} with digest ${second.digest}.`);
  const sent = { path: `${DRAFTS}/${id}/approve`, body: { expected_version: second.version, digest: second.digest } };
  expect(writes(sender, before)).toEqual([sent, sent]);
  expect(sender.stepUps - stepUps).toBe(1);
  await expect(article.getByRole("form")).toHaveCount(0);
  await expect(article.getByLabel("Digest of the queued message")).toHaveText(second.digest);
  expect(await setUpOk<Draft>(sender, "GET", `${DRAFTS}/${id}`)).toMatchObject({ status: "approved",
    outbox: { status: "pending", digest: second.digest, draft_version: second.version } });

  // another draft, discarded: final, nothing queued
  const other = await setUpOk<Draft>(sender, "POST", DRAFTS, message);
  const otherId = String(other.id);
  await open(sender, NAV, "CAPAs");
  await open(sender, NAV, "Message drafts");
  await page.getByRole("button", { name: `Open message draft ${otherId}` }).click();
  const last = page.getByRole("article", { name: `Message draft ${otherId}` });
  expect(await press(sender, last.getByRole("button", { name: "Discard this digest" }),
    last.getByRole("status"))).toContainEqual({ path: `${DRAFTS}/${otherId}/discard`,
    body: { expected_version: other.version, digest: other.digest } });
  expect(await setUpOk<Draft>(sender, "GET", `${DRAFTS}/${otherId}`)).toMatchObject({ status: "discarded",
    outbox: null });

  // a quality representative sees no draft of someone else, and the API says it does not exist
  const ma = await person(browser, request, "MA");
  await open(ma, NAV, "Message drafts");
  await expect(ma.page.getByText("No message draft of yours.")).toBeVisible();
  expect((await setUp(ma, "GET", `${DRAFTS}/${id}`)).status).toBe(404);
  await done(sender, ma);
});
