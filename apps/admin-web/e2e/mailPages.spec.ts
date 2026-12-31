// The proposals of a mailbox in pages (R-172) in Chromium against the production build on one origin, synthetic only: a
// mailbox with 22 invented mails, one proposal each, so two pages (tests/e2e_server.py, MANY_MAILBOX). "Older" and
// "Newer" ask for the list only; a registered complaint leaves the owner on the page; what was typed is not lost
// without a question; "Read again" and "Sync now" go to the first page.
import { expect, test } from "@playwright/test";

import { done, open, person, press, setUpOk, writes } from "./people";

const MINE = "/api/v1/mailbox-scopes";
const MANY_MAILBOX = "many.mails@fixture-org.example";

test("the owner turns the pages of their mail proposals", async ({ browser, request }) => {
  test.setTimeout(150_000);
  const admin = await person(browser, request, "VIEWER");
  const owner = await person(browser, request, "VIEWER");
  await setUpOk(admin, "PATCH", `/api/v1/org/people/${String(owner.id)}`, { email: MANY_MAILBOX });
  const { id } = await setUpOk<{ id: number }>(admin, "POST", "/api/v1/org/mailbox-scopes",
    { owner_id: owner.id, mailbox_ref: MANY_MAILBOX, folders: null });
  await setUpOk(owner, "POST", `${MINE}/${String(id)}/opt-in`, {});
  await admin.close();
  const { page } = owner;
  await open(owner, "Complaints and messages", "My mailbox scopes");
  await page.getByRole("button", { name: `Open the proposals of mailbox scope ${String(id)}` }).click();
  const article = page.getByRole("article", { name: `Mail proposals of mailbox scope ${String(id)}` });
  const pages = article.getByRole("navigation", { name: "Pages of proposals" });
  const newer = pages.getByRole("button", { name: "Newer" });
  const older = pages.getByRole("button", { name: "Older" });
  const rows = article.getByRole("table", { name: "Mail proposal list" }).locator("tbody tr");
  const ids = async () => (await rows.locator("td:first-child").allTextContents()).map(Number);
  const sync = article.getByRole("button", { name: "Sync now" });
  await expect(article.getByText("No proposal in this scope.")).toBeVisible();
  await expect(pages).toHaveCount(0);
  await press(owner, sync, article.getByRole("status").filter({ hasText: /^Sync finished\. Stored: 22;/ }));

  // the first page: the newest twenty
  await expect(pages).toContainText("Page 1");
  await expect(rows).toHaveCount(20);
  await expect(newer).toBeDisabled();
  const first = await ids();
  expect(first).toEqual([...first].sort((a, b) => b - a));

  // the second one: the two that are left; nothing but the list was asked for
  const from = owner.requests.length;
  await older.click();
  await expect(pages).toContainText("Page 2");
  await expect(rows).toHaveCount(2);
  await expect(older).toBeDisabled();
  const second = await ids();
  expect(Math.max(...second)).toBeLessThan(Math.min(...first));
  await newer.click();
  await expect(pages).toContainText("Page 1");
  await expect.poll(ids).toEqual(first);
  await older.click();
  await expect(pages).toContainText("Page 2");
  const list = `${MINE}/${String(id)}/proposals`;
  const next = `${list}?before=${String(Math.min(...first))}`;
  expect(owner.requests.slice(from).map((r) => `${r.method()} ${r.url().slice(new URL(r.url()).origin.length)}`))
    .toEqual([`GET ${next}`, `GET ${list}`, `GET ${next}`]);

  // a complaint from the second page: the owner stays there
  const [chosen, other] = second as [number, number];
  const form = (n: number) => article.getByRole("form", { name: `Register a complaint from mail proposal ${String(n)}` });
  const write = (n: number) => article.getByRole("button", { name: `Write a complaint from mail proposal ${String(n)}` });
  await write(chosen).click();
  await form(chosen).getByLabel("Summary").fill("Arrived damaged (fixture)");
  await form(chosen).getByLabel("Detail").fill("One box (fixture).");
  expect(await press(owner, form(chosen).getByRole("button", { name: "Register complaint" }),
    article.getByRole("status").filter({ hasText: /^Complaint \d+ registered/ }))).not.toEqual([]);
  await expect(pages).toContainText("Page 2");
  await expect(rows.first()).toContainText("accepted");
  await expect(write(chosen)).toHaveCount(0);

  // something typed: the page changes only after a yes
  const questions: string[] = [];
  let yes = false;
  page.on("dialog", (d) => { questions.push(d.message()); void (yes ? d.accept() : d.dismiss()); });
  await write(other).click();
  await form(other).getByLabel("Summary").fill("typed");
  await newer.click();
  await expect(pages).toContainText("Page 2");
  await expect(form(other).getByLabel("Summary")).toHaveValue("typed");
  yes = true;
  await newer.click();
  await expect(pages).toContainText("Page 1");
  await expect(article.getByRole("form")).toHaveCount(0);
  expect(questions).toEqual(Array(2).fill("Change the page? What you typed for the complaint is lost."));

  // "Read again" and "Sync now" go to the first page
  for (const button of [article.getByRole("button", { name: "Read again" }), sync]) {
    await older.click();
    await expect(pages).toContainText("Page 2");
    await button.click();
    await expect(pages).toContainText("Page 1");
    await expect(rows).toHaveCount(20);
    await expect(older).toBeEnabled();
  }
  await expect(article.getByRole("status")).toHaveText("Sync finished: nothing new.");
  expect(writes(owner, from).map((w) => w.path)).toEqual(
    expect.arrayContaining(["/api/v1/complaints/from-mail-proposal", `${MINE}/${String(id)}/sync`]));
  expect(questions).toHaveLength(2);
  await done(owner);
});
