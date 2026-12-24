// The organisation's structure in the browser (MVP-4 slice 13b; ADR 0012 (1), OC-2 A; R-154, R-158), against the
// production build, two signed-in people: an org admin proposes a holder, the holder of the topmost position reads the
// change with its full digest and approves exactly it. The proposer is offered no approval; a loop is refused with its
// code; the limits and the working week are saved the same way; the org admin ends the holding at once. Every request
// carries what the screen showed, each is on the screens' list, nothing is in web storage and the CSP is not violated.
// The head of a department is named the same way, and not on the department's own route (MVP-4 slice 13c; R-159).
import { expect, test } from "@playwright/test";

import { done, HEX64, open, person, press, refused, setUp, setUpOk } from "./people";

const PATH = "/api/v1/org/structure";
const [TOP, A] = ["Top position (fixture)", "Position A (fixture)"];

test("a change to the structure is proposed by one person and approved by the holder at the top", async ({ browser,
  request }) => {
  test.setTimeout(120_000);
  const boss = await person(browser, request, "MD", true);
  const admin = await person(browser, request, "VIEWER");
  await expect(boss.page.getByRole("navigation", { name: "Organisation" })).toHaveCount(0);

  // a department without a head: the org admin names nobody on its own route
  const unit = `Unit ${admin.account.email.slice(4, 12)}`;
  const made = await setUpOk<{ id: number }>(admin, "POST", "/api/v1/org/departments", { code: `u${unit.slice(5)}`,
    name: unit });
  const people = await setUpOk<{ id: number; name: string; email: string }[]>(admin, "GET", "/api/v1/org/people");
  const head = people.find((p) => p.email === "eng_pm@fixture-org.example");
  const direct = await setUp(admin, "PATCH", `/api/v1/org/departments/${String(made.id)}`, { head_user_id: head?.id });
  expect([direct.status, direct.body.reason]).toEqual([403, "needs_approval"]);

  // the org admin adds a position and a holder for it
  await open(admin, "Structure", "Structure changes");
  const changes = admin.page.getByRole("region", { name: "Structure changes" });
  const form = changes.getByRole("form", { name: "Propose a change" });
  await form.getByRole("combobox", { name: "Change", exact: true }).selectOption("add_position");
  await form.getByRole("combobox", { name: "Reports to" }).selectOption({ label: `– ${A}` });
  await form.getByLabel("Title").fill("Position B (fixture)");
  const status = changes.getByRole("status");
  const sent = await press(admin, form.getByRole("button", { name: "Propose" }), status);
  expect(sent.at(-1)?.body).toMatchObject({ kind: "add_position", fields: { title: "Position B (fixture)",
    department_id: null, step_limit_days: null } });
  await changes.getByRole("button", { name: /^Open change \d+$/ }).first().click();
  const own = changes.getByRole("article", { name: /^Change \d+$/ });
  await expect(own.getByRole("button", { name: "Approve" })).toHaveCount(0);

  // the holder at the top reads it and approves the digest shown (their own appointment made it version 2)
  await open(boss, "Structure", "Structure changes");
  const inbox = boss.page.getByRole("region", { name: "Structure changes" });
  await expect(inbox.getByRole("form", { name: "Propose a change" })).toHaveCount(0);
  await inbox.getByRole("button", { name: /^Open change \d+$/ }).first().click();
  const change = inbox.getByRole("article", { name: /^Change \d+$/ });
  await expect(change).toContainText("Position B (fixture)");
  const digest = await change.getByLabel("Digest to confirm (Approve this change)").textContent() ?? "";
  expect(digest).toMatch(HEX64);
  const approved = await press(boss, change.getByRole("button", { name: "Approve" }), inbox.getByRole("status"));
  expect(approved.at(-1)?.body).toEqual({ expected_version: 2, digest });
  await expect(change).toContainText("approved");
  await open(boss, "Structure", "Structure");
  const seen = boss.page.getByRole("region", { name: "Structure" });
  await expect(seen).toContainText("Version 3.");
  await expect(seen).toContainText("Vacant: Position B (fixture).");
  await expect(seen.getByRole("listitem", { name: TOP }).getByRole("listitem", { name: A })
    .getByRole("listitem", { name: "Position B (fixture)" })).toBeVisible();

  // a loop is refused by the server, with its code
  await changes.getByRole("button", { name: "Refresh" }).click();
  await form.getByRole("combobox", { name: "Change", exact: true }).selectOption("move_position");
  await form.getByRole("combobox", { name: "Position", exact: true }).selectOption({ label: `– ${A}` });
  await form.getByRole("combobox", { name: "Reports to" }).selectOption({ label: "– – Position B (fixture)" });
  await press(admin, form.getByRole("button", { name: "Propose" }), refused(changes, "loop", 409));

  // the time limits and a working week from Sunday to Thursday
  await open(admin, "Structure", "Time limits and holidays");
  const limits = admin.page.getByRole("region", { name: "Time limits and holidays" });
  await expect(limits).toContainText("No time limits, working week or time zone are set.");
  const week = limits.getByRole("form", { name: "Propose time limits" });
  await expect(week.getByRole("button", { name: "Propose limits" })).toBeDisabled();
  for (const d of ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"]) await week.getByLabel(d).check();
  await expect(week.getByRole("button", { name: "Propose limits" })).toBeDisabled();
  await week.getByRole("combobox", { name: "Time zone" }).selectOption("Europe/Paris");
  const asked = await press(admin, week.getByRole("button", { name: "Propose limits" }), limits.getByRole("status"));
  expect(asked.at(-1)).toEqual({ path: `${PATH}/changes`, body: { kind: "set_limits", fields: { step_limit_days: 3,
    use_limit_days: 7, working_week: "1111001", time_zone: "Europe/Paris" } } });
  await open(boss, "Structure", "Structure changes");
  await inbox.getByRole("button", { name: /^Open change \d+$/ }).first().click();
  await expect(change).toContainText("Monday, Tuesday, Wednesday, Thursday, Sunday");
  await press(boss, change.getByRole("button", { name: "Approve" }), inbox.getByRole("status"));
  await limits.getByRole("button", { name: "Refresh" }).click();
  await expect(limits).toContainText("Each approving step: 3 working days.");
  await expect(limits).toContainText("Time zone: Europe/Paris.");

  // one org admin ends a holding at once
  await open(admin, "Structure", "Structure");
  const structure = admin.page.getByRole("region", { name: "Structure" });
  await structure.getByRole("button", { name: `Open position ${A}` }).click();
  const position = structure.getByRole("article", { name: "Position" });
  await press(admin, position.getByRole("button", { name: /^End the holding of .+ now$/ }),
    position.getByRole("table", { name: "Holders" }).getByRole("cell", { name: "ended" }));
  await expect(structure).toContainText(`Vacant: ${A}; Position B (fixture).`);
  expect((await setUpOk<{ version: number }>(admin, "GET", PATH)).version).toBe(5);

  // the head of the new department: proposed by the org admin, approved by the holder at the top
  await open(admin, "Structure", "Structure changes");
  await form.getByRole("combobox", { name: "Change", exact: true }).selectOption("name_head");
  await form.getByRole("combobox", { name: "Department", exact: true }).selectOption({ label: unit });
  await form.getByRole("combobox", { name: "Person" }).selectOption(String(head?.id));
  await expect(form).toContainText("Head now: nobody.");
  const named = await press(admin, form.getByRole("button", { name: "Propose" }), status);
  expect(named.at(-1)?.body).toEqual({ kind: "name_head", fields: { department_id: made.id, person_id: head?.id,
    current_head_id: null } });
  await open(boss, "Structure", "Structure");
  await open(boss, "Structure", "Structure changes");
  await inbox.getByRole("button", { name: /^Open change \d+$/ }).first().click();
  await expect(change).toContainText(`${unit} (${String(made.id)})`);
  await expect(change).toContainText(`${head?.name ?? "?"} (${String(head?.id)})`);
  await press(boss, change.getByRole("button", { name: "Approve" }), inbox.getByRole("status"));
  const units = await setUpOk<{ id: number; head_user_id: number | null }[]>(admin, "GET", "/api/v1/org/departments");
  expect(units.find((d) => d.id === made.id)?.head_user_id).toBe(head?.id);
  await done(boss, admin);
});
