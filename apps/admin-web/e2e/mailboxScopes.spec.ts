// The mailbox scope screens (MVP-4 slice 12; ADR 0011 (m), (b); R-138 A, R-142, R-152) in Chromium against the
// production build on one origin, synthetic only: an org admin grants a scope over another person's mailbox, the owner
// opts in on their own screen, and either ends it. The server refuses a second open scope (its own words) and an org
// admin's own mailbox (a generic 403, R-72); no request asks for a message.
import { expect, test } from "@playwright/test";

import { done, open, person, type Person, press, setUpOk } from "./people";

const ORG = "/api/v1/org/mailbox-scopes";
const MINE = "/api/v1/mailbox-scopes";
type Scope = { id: number; state: string; folders: string[] | null };

async function openOrg(p: Person) {
  await open(p, "Organisation", "Mailbox scopes");
  return p.page.getByRole("region", { name: "Mailbox scopes", exact: true });
}

test("mailbox scopes: grant, opt in, withdraw, grant again, revoke; refusals are the server's", async ({ browser,
  request }) => {
  test.setTimeout(180_000);
  const admin = await person(browser, request, "VIEWER");
  const owner = await person(browser, request, "VIEWER");
  const address = owner.account.email;

  const screen = await openOrg(admin);
  const form = screen.getByRole("form", { name: "New mailbox scope" });
  const rows = screen.getByRole("row").filter({ hasText: address });
  const fill = async (p: Person, folders: string) => {
    const select = form.getByRole("combobox", { name: /^Owner/ });
    await expect(select.locator(`option[value="${String(p.id)}"]`)).toBeAttached();
    await select.selectOption(String(p.id));
    await expect(form.getByLabel("Mailbox (the owner's own address)")).toHaveValue(p.account.email);
    await form.getByLabel("Folders (one per line)").fill(folders);
  };
  const submit = form.getByRole("button", { name: "Grant mailbox scope" });
  const body = (p: Person, folders: string[]) => ({ path: ORG, body: { owner_id: p.id, mailbox_ref: p.account.email,
    folders } });

  await fill(owner, "Complaints\nInbox");
  expect(await press(admin, submit, rows.filter({ hasText: "awaiting_owner" })))
    .toContainEqual(body(owner, ["Complaints", "Inbox"]));
  const [scope] = await setUpOk<Scope[]>(owner, "GET", MINE);
  expect(scope).toMatchObject({ state: "awaiting_owner", folders: ["Complaints", "Inbox"] });
  const id = String(scope?.id);

  // refused by the server: a second open scope, and the org admin's own mailbox
  await fill(owner, "Other");
  await press(admin, submit, screen.getByRole("alert").filter({
    hasText: /^Error 422: the mailbox already has an open scope; revoke it first$/ }));
  await fill(admin, "Inbox");
  await press(admin, submit, screen.getByRole("alert").filter({ hasText: /^Error 403: Not available\.$/ }));
  expect(await setUpOk<Scope[]>(admin, "GET", MINE)).toEqual([]);

  // the owner opts in to that scope, then withdraws; both on their own screen
  await open(owner, "Complaints and messages", "My mailbox scopes");
  const mine = owner.page.getByRole("region", { name: "My mailbox scopes" });
  const row = mine.getByRole("row").filter({ hasText: "folders: Complaints; Inbox" });
  await expect(row).toContainText("awaiting_owner");
  expect(await press(owner, mine.getByRole("button", { name: `Opt in to mailbox scope ${id}` }),
    row.filter({ hasText: "active" }))).toContainEqual({ path: `${MINE}/${id}/opt-in`, body: {} });
  expect((await setUpOk<Scope[]>(owner, "GET", MINE)).map((s) => s.state)).toEqual(["active"]);
  expect(await press(owner, mine.getByRole("button", { name: `Withdraw from mailbox scope ${id}` }),
    row.filter({ hasText: "withdrawn" }))).toEqual([{ path: `${MINE}/${id}/opt-out`, body: {} }]);
  await expect(row.getByRole("button")).toHaveCount(0);

  // a new grant is a new scope; the org admin revokes it before the owner acts
  await openOrg(admin);
  await fill(owner, "Complaints");
  const waiting = rows.filter({ hasText: "awaiting_owner" });
  await press(admin, submit, waiting);
  const next = String((await setUpOk<Scope[]>(owner, "GET", MINE)).find((s) => s.state === "awaiting_owner")?.id);
  expect(next).not.toBe(id);
  expect(await press(admin, screen.getByRole("button", { name: `Revoke mailbox scope ${next}` }),
    rows.filter({ hasText: "revoked" }))).toContainEqual({ path: `${ORG}/${next}/revoke`, body: {} });
  expect((await setUpOk<Scope[]>(owner, "GET", MINE)).map((s) => s.state)).toEqual(["withdrawn", "revoked"]);
  await mine.getByRole("button", { name: "Refresh" }).click();
  await expect(mine.getByRole("row").filter({ hasText: "revoked" })).toHaveCount(1);
  await expect(mine.getByRole("button", { name: /^(Opt in|Withdraw)/ })).toHaveCount(0);
  await done(admin, owner);
});
