// The approval of a technical connection up the reporting line (MVP-4 slice 14a; ADR 0012 (2), (3); R-155, R-156,
// R-160), in the browser against the production build, three signed-in people. The IT admin proposes for a position of
// their own; the holder above finds it under "Waiting for me" and approves the exact digest; the IT admin puts it into
// use; when the approver's position loses the power, it pauses, and the person whose power is given back approves it
// again. Provider gmail in mode test, with synthetic names: nothing is fetched. Then the same for two local AI models
// (R-168), which nobody loads or calls, and a proposal of the live test mailbox (R-171): its words, and the server's
// refusal of any other address; no such mailbox exists and nothing is asked. Runs after structure.spec.ts on the same server.
import { expect, test } from "@playwright/test";

import { done, HEX64, open, person, type Person, press, reload, setUp, setUpOk } from "./people";

const PATH = "/api/v1/org/structure";
type Change = { id: number; digest: string };
type Overview = { version: number; positions: { id: number; title: string }[]; limits: { time_zone: string } | null };

test("a technical connection is approved up the reporting line, put into use, paused and approved again", async ({
  browser, request }) => {
  test.setTimeout(150_000);
  const boss = await person(browser, request, "MD", true);
  const admin = await person(browser, request, "VIEWER");
  const it = await person(browser, request, "AUDITEE", false, true);
  const above = await person(browser, request, "AUDITOR");
  const label = it.account.email.slice(4, 12);

  /** A change to the structure, proposed by the org admin and approved by the holder at the top. */
  async function change(kind: string, fields: object): Promise<void> {
    const c = await setUpOk<Change>(admin, "POST", `${PATH}/changes`, { kind, fields });
    const { version } = await setUpOk<Overview>(boss, "GET", PATH);
    await setUpOk(boss, "POST", `${PATH}/changes/${String(c.id)}/approve`, { expected_version: version,
      digest: c.digest });
  }
  const id = async (title: string) => (await setUpOk<Overview>(admin, "GET", PATH)).positions
    .find((p) => p.title === title)?.id;
  const holder = (position_id: number | undefined, p: Person) => change("add_holder", { position_id, person_id: p.id,
    starts_on: null, ends_on: null, replaces_current: false });
  const power = (position_id: number | undefined, action: string) => change("add_power", { position_id,
    action, subject: "technical_connection" });

  await change("set_limits", { step_limit_days: 3, use_limit_days: 7, working_week: "1111100",
    time_zone: "Europe/Paris" });
  await change("add_position", { title: `Head ${label}`, above_id: await id("Top position (fixture)"),
    department_id: null, step_limit_days: null });
  const head = await id(`Head ${label}`);
  await change("add_position", { title: `IT ${label}`, above_id: head, department_id: null, step_limit_days: 2 });
  const place = await id(`IT ${label}`);
  await holder(head, above);
  await holder(place, it);
  await power(head, "approve");
  await power(place, "propose");

  // the IT admin proposes; they are offered no approval
  await reload(it);
  await open(it, "Technical connections", "Connectors");
  const connectors = it.page.getByRole("region", { name: "Connectors" });
  const form = connectors.getByRole("form", { name: "Propose a connection" });
  await form.getByLabel("Provider").selectOption("gmail");
  await form.getByRole("textbox", { name: "Mailbox" }).fill("intake@fixture-org.example");
  await form.getByLabel("Hosts it may reach").fill("imap.fixture-mail.example");
  await form.getByLabel("Name of the secret, never its value").fill("test-mail-secret");
  const sent = await press(it, form.getByRole("button", { name: "Propose" }), connectors.getByRole("status"));
  expect(sent.at(-1)?.body).toMatchObject({ position_id: place, expected_version: 0, configuration: { mode: "test",
    provider: "gmail", scopes: ["gmail.readonly"] } });
  const one = connectors.getByRole("article", { name: "mail version 1" });
  await expect(one).toContainText("waiting for approval");
  await expect(one.getByRole("row", { name: new RegExp(`^Head ${label} 3 `) })).toContainText("has the turn");
  await expect(one.getByRole("button")).toHaveCount(0);
  const nobody = await setUpOk<{ decide: unknown[] }>(it, "GET", "/api/v1/connections");
  expect(nobody.decide).toEqual([]);

  // the holder above sees it, in full, and approves exactly the digest shown
  await reload(above);
  await expect(above.page.getByRole("button", { name: "Connectors" })).toHaveCount(0);
  await open(above, "Technical connections", "Waiting for me");
  const waiting = above.page.getByRole("region", { name: "Waiting for me" });
  const mine = waiting.getByRole("article", { name: "mail version 1" });
  await expect(mine).toContainText("imap.fixture-mail.example");
  await expect(mine).toContainText("(Europe/Paris)");
  const approve = mine.getByRole("form", { name: "Approve version 1" });
  const digest = await approve.locator("code").textContent() ?? "";
  expect(digest).toMatch(HEX64);
  const said = await press(above, approve.getByRole("button", { name: "Approve" }), waiting.getByRole("status"));
  expect(said.at(-1)).toEqual({ path: "/api/v1/connections/mail/versions/1/approve", body: { digest } });

  // put into use by the IT admin
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await expect(one).toContainText("approved, not in use yet");
  await press(it, one.getByRole("button", { name: "Put into use" }), connectors.getByRole("status"));
  await expect(one).toContainText("approved and in use");

  // the position loses the power: paused at once, and given back it stays paused until approved again
  const detail = await setUpOk<{ powers: { id: number; state: string }[] }>(admin, "GET",
    `${PATH}/positions/${String(head)}`);
  await setUpOk(admin, "POST", `${PATH}/powers/${String(detail.powers.find((p) => p.state === "current")?.id)}/end`);
  await power(head, "approve");
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await expect(one).toContainText("paused: nothing is fetched");
  const direct = await setUp(it, "POST", "/api/v1/connections/mail/versions/1/resume", { digest });
  expect([direct.status, direct.body.reason]).toEqual([403, "self"]);
  await waiting.getByRole("button", { name: "Refresh" }).click();
  await press(above, mine.getByRole("button", { name: "Approve again" }), waiting.getByRole("status"));
  await expect(mine).toContainText("Approved again after a pause");

  // a rejection needs a reason, and ends the newer version
  await press(it, form.getByRole("button", { name: "Propose" }), connectors.getByRole("article",
    { name: "mail version 2" }));
  await waiting.getByRole("button", { name: "Refresh" }).click();
  const two = waiting.getByRole("article", { name: "mail version 2" });
  const reject = two.getByRole("form", { name: "Reject version 2" });
  await expect(reject.getByRole("button", { name: "Reject" })).toBeDisabled();
  await reject.getByLabel("Reason").fill("Not needed (fixture)");
  await reject.getByRole("button", { name: "Reject" }).click();
  await expect(two).toHaveCount(0);
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await expect(connectors.getByRole("article", { name: "mail version 2" })).toContainText("Not needed (fixture)");
  await press(it, one.getByRole("button", { name: "Revoke" }), connectors.getByRole("status"));
  await expect(one).toContainText("revoked");

  // local AI models: proposed on the same screen, shown in full with every digest, approved and put into use
  const [address, small, large] = ["http://127.0.0.1:11439", `sha256:${"a1".repeat(32)}`, `sha256:${"b2".repeat(32)}`];
  await connectors.getByLabel("Kind of connection").selectOption({ label: "Local AI models" });
  await expect(connectors.getByRole("article")).toHaveCount(0);
  await form.getByLabel("Address on this computer").fill(address);
  await form.getByRole("button", { name: "Add another model" }).click();
  for (const [n, name, itsDigest, level] of [["1", "fixture-model:1b", small, "internal"],
    ["2", "fixture-model:cloud", large, "public"]] as const) {
    const group = form.getByRole("group", { name: `Model ${n}` });
    await group.getByLabel("Exact name").fill(name);
    await group.getByLabel("Digest, sha256: and 64 characters").fill(itsDigest);
    await group.getByLabel("Most sensitive data it may be given").selectOption(level);
  }
  await form.getByRole("button", { name: "Propose" }).click();
  await expect(connectors.getByRole("alert")).toContainText("must not be that of a cloud model");
  await form.getByRole("group", { name: "Model 2" }).getByLabel("Exact name").fill("fixture-other:2b");
  await press(it, form.getByRole("button", { name: "Propose" }), connectors.getByRole("status"));
  const models = connectors.getByRole("article", { name: "model version 1" });
  for (const text of [address, "fixture-model:1b", small, "fixture-other:2b", large])
    await expect(models).toContainText(text);
  await waiting.getByRole("button", { name: "Refresh" }).click();
  const theirs = waiting.getByRole("article", { name: "model version 1" });
  await expect(theirs.getByRole("row", { name: `fixture-other:2b ${large} public` })).toBeVisible();
  await press(above, theirs.getByRole("button", { name: "Approve" }), waiting.getByRole("status"));
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await press(it, models.getByRole("button", { name: "Put into use" }), connectors.getByRole("status"));
  await expect(models).toContainText("approved and in use");
  await connectors.getByLabel("Kind of connection").selectOption({ label: "Mailbox" });
  await expect(one).toContainText("revoked");

  // the live test mailbox: only the address the server was started with, named in words for whoever approves
  const words = "live test mailbox (invented messages only)";
  await form.getByLabel("Mode").selectOption({ label: words });
  await expect(form.getByLabel("Hosts it may reach")).toHaveCount(0);
  await form.getByLabel("Name of the secret, never its value").fill("gmail-test-secret");
  await form.getByRole("textbox", { name: "Mailbox" }).fill("other.box@example.com");
  await form.getByRole("button", { name: "Propose" }).click();
  await expect(connectors.getByRole("alert")).toContainText("Error 422");
  await form.getByRole("textbox", { name: "Mailbox" }).fill("live.box@example.com");
  const live = await press(it, form.getByRole("button", { name: "Propose" }), connectors.getByRole("status"));
  expect(live.at(-1)?.body).toMatchObject({ configuration: { mode: "live", provider: "gmail",
    mailbox: "live.box@example.com", scopes: ["gmail.readonly"],
    egress_hosts: ["gmail.googleapis.com", "oauth2.googleapis.com"] } });
  await waiting.getByRole("button", { name: "Refresh" }).click();
  const third = waiting.getByRole("article", { name: "mail version 3" });
  await expect(third).toContainText(`Mode: ${words}. Digest:`);
  await expect(third).toContainText("gmail.googleapis.com, oauth2.googleapis.com");
  await press(above, third.getByRole("button", { name: "Approve" }), waiting.getByRole("status"));
  await connectors.getByRole("button", { name: "Refresh" }).click();
  await press(it, connectors.getByRole("article", { name: "mail version 3" }).getByRole("button", { name: "Revoke" }),
    connectors.getByRole("status"));
  await done(it, above);
  await boss.close();
  await admin.close();
});
