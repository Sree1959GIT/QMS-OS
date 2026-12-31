// The words the owner of the live test mailbox reads (MVP-4 slice 14c, part 2; decisions 11b and 11c, R-171), in Chromium
// against the production build. There is no live mailbox: the scope is a synthetic one over the simulated provider, and
// this test changes two answers of the server on their way to the screen, the mailbox's name and the provider's state.
// Nothing asks Google.
import { expect, test } from "@playwright/test";

import { done, open, person, setUpOk, writes } from "./people";

const MINE = "/api/v1/mailbox-scopes";
const WORDS = "Mode: live test mailbox (invented messages only).";

test("the owner reads that opening asks Google, what the mode is, and why nothing can be fetched", async ({ browser,
  request }) => {
  test.setTimeout(90_000);
  const admin = await person(browser, request, "VIEWER");
  const owner = await person(browser, request, "VIEWER");
  const { id } = await setUpOk<{ id: number }>(admin, "POST", "/api/v1/org/mailbox-scopes",
    { owner_id: owner.id, mailbox_ref: owner.account.email, folders: null });
  await setUpOk(owner, "POST", `${MINE}/${String(id)}/opt-in`, {});
  await admin.close();
  const { page } = owner;

  // a synthetic mailbox: nothing about Google
  await open(owner, "Complaints and messages", "My mailbox scopes");
  const opens = page.getByRole("button", { name: `Open the proposals of mailbox scope ${String(id)}` });
  await expect(opens).toBeVisible();
  await expect(page.getByText(/asks Google/)).toHaveCount(0);

  let provider: object = { status: "up", integration_mode: "live" };
  await page.route(`**${MINE}`, async (route) => {
    const rows = await (await route.fetch()).json() as object[];
    await route.fulfill({ json: rows.map((r) => ({ ...r, mailbox_ref: "live.box@example.com" })) });
  });
  await page.route(`**${MINE}/${String(id)}/sync`, async (route) => {
    const state = await (await route.fetch()).json() as object;
    await route.fulfill({ json: { ...state, mail_provider: provider } });
  });
  await page.getByRole("region", { name: "My mailbox scopes" }).getByRole("button", { name: "Refresh" }).click();
  await expect(opens).toHaveAccessibleDescription("Opening asks Google whether the mailbox answers. Mail is fetched only "
    + "by \"Sync now\".");
  await opens.click();
  const sync = page.getByRole("region", { name: "Mail sync" });
  await expect(sync).toContainText(`The mail provider answers. ${WORDS}`);

  for (const [problem, text] of [
    ["provider_denied", "The access to the mailbox has ended or is refused. A new sign-in is needed."],
    ["provider_certificate", "The certificate of the mail provider is not trusted on this computer, so nothing was sent "
      + "to it."]] as const) {
    provider = { status: "down", integration_mode: "live", problem };
    await page.getByRole("button", { name: "Read again" }).click();
    await expect(sync).toContainText(`${text} ${WORDS}`);
  }
  expect(writes(owner)).toEqual([]);                                 // reading it all sent nothing
  await done(owner);
});
