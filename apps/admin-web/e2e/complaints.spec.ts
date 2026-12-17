// The complaint and CAPA screens (MVP-4 slice 12; ADR 0011 (m); R-138 A, R-146, R-152) in Chromium against the
// production build on one origin, synthetic only: a complaint and the CAPA it raises go from detected to closed on the
// screens alone, by three people (the owner, the approver and the verifier). Each action sends exactly the digest and
// version shown. The server refuses, and the screen shows as refused: someone who is not the owner (`not_qualified`), a
// record changed since it was read (`stale_version`), the approver verifying (`self`) and a complaint closed before its
// CAPA (`capa_open`). Registering the complaint is not on the screens (R-152) and goes through the API.
import { expect, type Locator, test } from "@playwright/test";

import { done, HEX64, open, person, type Person, press, refused, setUp, setUpOk } from "./people";

const NAV = "Complaints and messages";
const SCREEN = { complaint: "Complaints", capa: "CAPAs" };
const PATH = { complaint: "/api/v1/complaints", capa: "/api/v1/capas" };
const NAME = { complaint: "complaint", capa: "CAPA" };
const ARTICLE = { complaint: "Complaint", capa: "CAPA" };
type Kind = keyof typeof PATH;
type Item = { id: number; status: string; version: number; digest: string; capa_ids?: number[] };

const DUE = new Date(Date.now() + 365 * 86_400_000).toISOString().slice(0, 10);

/** Opens the record afresh on its screen, as the person would. */
async function view(p: Person, kind: Kind, id: number): Promise<Locator> {
  await open(p, NAV, kind === "complaint" ? "CAPAs" : "Complaints");
  await open(p, NAV, SCREEN[kind]);
  await p.page.getByRole("button", { name: `Open ${NAME[kind]} ${String(id)}`, exact: true }).click();
  const article = p.page.getByRole("article", { name: `${ARTICLE[kind]} ${String(id)}`, exact: true });
  await expect(article.getByLabel("Digest", { exact: true })).toHaveText(HEX64);
  return article;
}

/** One action on an opened record: fills its fields, confirms the digest shown, waits for the server's answer. */
async function confirm(p: Person, article: Locator, kind: Kind, id: number, title: string, segment: string,
  typed: Record<string, string>, sentFields: object, refusal?: [string, number]): Promise<void> {
  const name = `${title} ${NAME[kind]} ${String(id)}`;
  const form = article.getByRole("form", { name, exact: true });
  const digest = (await form.getByLabel(`Digest to confirm (${name})`).textContent()) ?? "";
  expect(digest).toMatch(HEX64);
  await expect(article.getByLabel("Digest", { exact: true })).toHaveText(digest);
  const version = Number(/\(version (\d+)\)/.exec((await form.textContent()) ?? "")?.[1]);
  for (const [label, value] of Object.entries(typed)) {
    await form.getByLabel(label).fill(value);
  }
  const outcome = refusal ? refused(article, ...refusal) : article.getByRole("status").filter({
    hasText: `${name}: accepted by the server for version ${String(version)} with digest ${digest}.` });
  const sent = await press(p, form.getByRole("button", { name: "Confirm this digest" }), outcome);
  expect(sent.length).toBeGreaterThan(0);
  for (const s of sent) {
    expect(s).toEqual({ path: `${PATH[kind]}/${String(id)}/${segment}`,
      body: { ...sentFields, expected_version: version, digest } });
  }
}

test("a complaint and its CAPA from detected to closed on the screens; every refusal is the server's", async ({
  browser, request }) => {
  test.setTimeout(300_000);
  const ma = await person(browser, request, "MA");
  const docs = await setUpOk<{ id: number; doc_ref: string }[]>(ma, "GET", "/api/v1/documents");
  const fxd01 = docs.find((d) => d.doc_ref === "FXD-01") as { id: number };
  const revision = (await setUpOk<{ revisions: { id: number; revision_label: string }[] }>(ma, "GET",
    `/api/v1/documents/${String(fxd01.id)}`)).revisions.find((r) => r.revision_label === "B") as { id: number };
  const { id } = await setUpOk<Item>(ma, "POST", PATH.complaint, { summary: "Parcel arrived dented (fixture)",
    detail: "Seen at the gate (fixture).", evidence: [{ kind: "document_revision", ref_id: revision.id }] });
  const owner = await person(browser, request, "VIEWER");
  const verifier = await person(browser, request, "MA");
  const state = (kind: Kind, item: number) => setUpOk<Item>(ma, "GET", `${PATH[kind]}/${String(item)}`);
  const step = async (p: Person, kind: Kind, item: number, title: string, segment: string,
    typed: Record<string, string>, sentFields: object, refusal?: [string, number]) =>
    confirm(p, await view(p, kind, item), kind, item, title, segment, typed, sentFields, refusal);

  // before they own it, the owner may not read it: not listed, and the API says it does not exist
  await open(owner, NAV, "Complaints");
  await expect(owner.page.getByRole("region", { name: "Complaints" })).toBeVisible();
  await expect(owner.page.getByRole("button", { name: `Open complaint ${String(id)}`, exact: true })).toHaveCount(0);
  expect((await setUp(owner, "GET", `${PATH.complaint}/${String(id)}`)).status).toBe(404);

  const toOwner: [Record<string, string>, object] = [{ "Owner (person id)": String(owner.id) },
    { owner_id: owner.id }];
  const proposal = { Proposal: "Pack in foam (fixture).", "Due date": DUE };
  const proposed = { proposal: "Pack in foam (fixture).", due_date: DUE };
  await step(ma, "complaint", id, "Triage", "triage", ...toOwner);
  await step(ma, "complaint", id, "Propose an action for", "propose", proposal, proposed, ["not_qualified", 403]);
  expect((await state("complaint", id)).status).toBe("triaged");
  await step(owner, "complaint", id, "Propose an action for", "propose", proposal, proposed);
  await step(ma, "complaint", id, "Raise a CAPA from", "raise-capa",
    { "CAPA summary": "Packing is weak (fixture)", "CAPA detail": "Three dented parcels (fixture)." },
    { summary: "Packing is weak (fixture)", detail: "Three dented parcels (fixture)." });
  const capa = (await state("complaint", id)).capa_ids?.[0] as number;
  await step(owner, "complaint", id, "Check the evidence of", "check-evidence", {}, {});
  await step(owner, "complaint", id, "Submit for human review", "submit", {}, {});

  // the approver has the record open when someone else changes it: the server refuses what they read
  const stale = await view(ma, "complaint", id);
  await step(verifier, "complaint", id, "Block", "block", { Note: "wait (fixture)" }, { note: "wait (fixture)" });
  await confirm(ma, stale, "complaint", id, "Approve", "approve", {}, {}, ["stale_version", 409]);
  expect((await state("complaint", id)).status).toBe("blocked");
  await step(verifier, "complaint", id, "Unblock", "unblock", {}, {});

  const note: [Record<string, string>, object] = [{ Note: "done (fixture)" }, { note: "done (fixture)" }];
  await step(ma, "complaint", id, "Approve", "approve", {}, {});
  await step(owner, "complaint", id, "Record the execution of", "execute", ...note);
  await step(ma, "complaint", id, "Verify independently", "verify", ...note, ["self", 403]);
  await step(verifier, "complaint", id, "Verify independently", "verify", ...note);
  await step(ma, "complaint", id, "Close", "close", {}, {}, ["capa_open", 409]);
  expect((await state("complaint", id)).status).toBe("independently_verified");

  await step(ma, "capa", capa, "Triage", "triage", ...toOwner);
  await step(owner, "capa", capa, "Propose an action for", "propose", proposal, proposed);
  await step(owner, "capa", capa, "Check the evidence of", "check-evidence", {}, {});
  await step(owner, "capa", capa, "Submit for human review", "submit", {}, {});
  await step(ma, "capa", capa, "Approve", "approve", {}, {});
  await step(owner, "capa", capa, "Record the execution of", "execute", ...note);
  await step(verifier, "capa", capa, "Verify independently", "verify", ...note);
  await step(ma, "capa", capa, "Close", "close", {}, {});
  await step(ma, "complaint", id, "Close", "close", {}, {});

  expect((await state("capa", capa)).status).toBe("closed");
  expect((await state("complaint", id)).status).toBe("closed");
  const closed = await view(ma, "complaint", id);
  await expect(closed.getByRole("form")).toHaveCount(0);
  const history = closed.getByRole("table", { name: "Transitions" }).locator("tbody tr td:nth-child(2)");
  await expect(history).toHaveText(["register", "triage", "propose", "raise_capa", "check_evidence", "submit", "block",
    "unblock", "approve", "execute", "verify", "close"]);                     // no refused action is among them
  await done(ma, owner, verifier);
});
