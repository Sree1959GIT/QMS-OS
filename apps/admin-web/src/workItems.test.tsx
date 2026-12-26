// The complaint and CAPA screens (MVP-4 slice 12; ADR 0011 (m); R-138 A, R-146, R-152): lists, details with their
// transitions, and one form per action the record's status offers; each sends exactly the digest and version shown and
// the action's own fields to its own route; every refusal shown is the server's, with its code; registering a
// complaint by hand is not offered (from mail: scopeProposals.test.tsx; replies: complaintReply.test.tsx); no request outside the screens' list (testApi.ts) is made.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { type Call, ok, posts, refusal, type Reply, session, stubApi, unlisted } from "./testApi";
import { Capas, Complaints } from "./WorkItems";

const D = "d".repeat(56) + "01234567";
const D_NEXT = "e".repeat(56) + "01234567";
const SHA = "a".repeat(64);
const BASE = { id: 7, version: 3, status: "triaged", summary: "Parcel arrived dented", detail: "Seen at the gate.",
  owner_id: 5, proposal: null, due_date: null, overdue: false, blocked_from: null, approved_by_id: null,
  verified_by_id: null, closed_by_id: null, created_by_id: 6, created_at: "2026-12-01T09:00:00+00:00",
  updated_at: "2026-12-01T09:05:00+00:00", digest: D };
const complaint = (over: object = {}) => ({ ...BASE, kind: "complaint", capa_ids: [2], mail_proposal_id: null,
  evidence: [{ kind: "document_revision", ref_id: 11, sha256: SHA }], ...over });
const capa = (over: object = {}) => ({ ...BASE, kind: "capa", complaint_id: 4, ...over });
const TRANSITION = { id: 1, item_kind: "complaint", item_id: 7, action: "triage", from_status: "detected",
  to_status: "triaged", expected_version: 2, version: 3, actor_id: 1, authority: "MA", machine: "work-item/1",
  confirmed_digest: "1".repeat(64), payload: { schema: "x", fields: { owner_id: 5, note: "for the gate" } },
  payload_digest: "2".repeat(64), result_digest: D, at: "2026-12-01T09:05:00+00:00" };

const PATHS = { complaint: "/api/v1/complaints", capa: "/api/v1/capas" };
type Kind = keyof typeof PATHS;
const NAME = { complaint: "complaint", capa: "CAPA" };
const ARTICLE = { complaint: "Complaint 7", capa: "CAPA 7" };

let calls: Call[] = [];
function stub(kind: Kind, item: object, replies: Record<string, Reply[]> = {}) {
  const p = PATHS[kind];
  calls = stubApi({ [`GET ${p}`]: ok([item]), [`GET ${p}/7`]: ok(item), [`GET ${p}/7/transitions`]: ok([TRANSITION]),
    ...replies });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(unlisted(calls)).toEqual([]);
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

async function open(kind: Kind) {
  render(kind === "complaint" ? <Complaints /> : <Capas />);
  fireEvent.click(await screen.findByRole("button", { name: `Open ${NAME[kind]} 7` }));
  const article = await screen.findByRole("article", { name: ARTICLE[kind] });
  await within(article).findByLabelText("Digest");
  return article;
}
const forms = (article: HTMLElement) => within(article).queryAllByRole("form").map((f) => f.getAttribute("aria-label"));
const confirm = (form: HTMLElement) =>
  fireEvent.click(within(form).getByRole("button", { name: "Confirm this digest" }));

// [form name, status it is offered from, URL segment, {label: typed}, the fields sent]
const ACTIONS: [string, string, string, Record<string, string>, object][] = [
  ["Triage", "detected", "triage", { "Owner (person id)": "5", "Note (optional)": "for the gate" },
    { owner_id: 5, note: "for the gate" }],
  ["Propose an action for", "triaged", "propose", { Proposal: "Pack in foam.", "Due date": "2027-01-15" },
    { proposal: "Pack in foam.", due_date: "2027-01-15" }],
  ["Check the evidence of", "proposed", "check-evidence", {}, {}],
  ["Submit for human review", "evidence_checked", "submit", {}, {}],
  ["Approve", "human_review", "approve", { "Note (optional)": "agreed" }, { note: "agreed" }],
  ["Reject", "human_review", "reject", { Note: "not enough" }, { note: "not enough" }],
  ["Record the execution of", "approved", "execute", { Note: "done" }, { note: "done" }],
  ["Verify independently", "executed", "verify", { Note: "effective" }, { note: "effective" }],
  ["Send to rework", "executed", "rework", { Note: "not effective" }, { note: "not effective" }],
  ["Send to rework", "rejected", "rework", { Note: "try again" }, { note: "try again" }],
  ["Close", "independently_verified", "close", {}, {}],
  ["Block", "approved", "block", { Note: "waiting for parts" }, { note: "waiting for parts" }],
  ["Unblock", "blocked", "unblock", {}, {}],
];
const RAISE: typeof ACTIONS[number] = ["Raise a CAPA from", "triaged", "raise-capa",
  { "CAPA summary": "Packing is weak", "CAPA detail": "Three dented parcels." },
  { summary: "Packing is weak", detail: "Three dented parcels." }];

describe("actions", () => {
  for (const kind of ["complaint", "capa"] as const) {
    for (const [title, status, segment, typed, sent] of kind === "complaint" ? [...ACTIONS, RAISE] : ACTIONS) {
      it(`${title} ${NAME[kind]} (${status}): sends exactly the digest and version shown and its own fields`,
        async () => {
          const item = kind === "complaint" ? complaint : capa;
          const next = item({ status: "closed", version: 4, digest: D_NEXT });
          stub(kind, item({ status }), {
            [`GET ${PATHS[kind]}/7`]: [{ status: 200, body: item({ status }) }, { status: 200, body: next }],
            [`POST ${PATHS[kind]}/7/${segment}`]: ok(next) });
          const article = await open(kind);
          const name = `${title} ${NAME[kind]} 7`;
          const form = within(article).getByRole("form", { name });
          expect(within(form).getByLabelText(`Digest to confirm (${name})`).textContent).toBe(D);
          for (const [label, value] of Object.entries(typed)) {
            fireEvent.change(within(form).getByLabelText(label), { target: { value } });
          }
          confirm(form);
          expect((await within(article).findByRole("status")).textContent)
            .toBe(`${name}: accepted by the server for version 3 with digest ${D}.`);
          expect(posts(calls)).toEqual([{ method: "POST", path: `${PATHS[kind]}/7/${segment}`,
            body: { ...sent, expected_version: 3, digest: D }, csrf: null }]);
          await waitFor(() => expect(forms(article)).toEqual([]));                // loaded again: closed is final
          expect(within(article).getByLabelText("Digest").textContent).toBe(D_NEXT);
          expect(calls.filter((c) => c.path === PATHS[kind])).toHaveLength(2);
        });
    }
  }

  const OFFERED: [string, string[]][] = [
    ["detected", ["Triage", "Block"]],
    ["human_review", ["Approve", "Reject", "Raise a CAPA from", "Block"]],
    ["executed", ["Verify independently", "Send to rework", "Raise a CAPA from", "Block"]],
    ["rejected", ["Send to rework", "Block"]],
    ["independently_verified", ["Close", "Block"]],
    ["blocked", ["Unblock"]],
    ["closed", []],
  ];
  for (const [status, titles] of OFFERED) {
    it(`offers on a ${status} record only what its status allows, and a CAPA never raises a CAPA`, async () => {
      stub("complaint", complaint({ status }));
      expect(forms(await open("complaint"))).toEqual(titles.map((t) => `${t} complaint 7`));
      cleanup();
      stub("capa", capa({ status }));
      expect(forms(await open("capa"))).toEqual(titles.filter((t) => t !== "Raise a CAPA from")
        .map((t) => `${t} CAPA 7`));
    });
  }

  it("leaves out an optional note that was typed and cleared, and marks the required fields", async () => {
    stub("complaint", complaint({ status: "detected" }), { "POST /api/v1/complaints/7/triage": ok(complaint()) });
    const form = within(await open("complaint")).getByRole("form", { name: "Triage complaint 7" });
    const owner = within(form).getByLabelText<HTMLInputElement>("Owner (person id)");
    const note = within(form).getByLabelText<HTMLInputElement>("Note (optional)");
    expect([owner.required, note.required]).toEqual([true, false]);
    fireEvent.change(note, { target: { value: "typed" } });
    fireEvent.change(note, { target: { value: "" } });
    fireEvent.change(owner, { target: { value: "5" } });
    confirm(form);
    await waitFor(() => expect(posts(calls).map((c) => c.body)).toEqual([{ owner_id: 5, expected_version: 3,
      digest: D }]));
  });
});

describe("refusals of the server", () => {
  const CODES: [number, string, string][] = [
    [403, "self", "the owner cannot close their own record"],
    [403, "not_qualified", "only the quality representative (MA) may close"],
    [403, "delegation", "a person with a delegation cannot approve"],
    [409, "stale_version", "the record has changed since it was read; read it again"],
    [409, "digest_mismatch", "the digest does not match the record at this version"],
    [409, "wrong_state", "close is not possible from triaged"],
    [409, "not_verified", "a record closes only after independent verification"],
    [409, "capa_open", "a complaint closes only when every CAPA it raised is closed"],
  ];
  for (const [status, reason, detail] of CODES) {
    it(`shows ${reason} as refused with its code, keeps what was typed and loads nothing again`, async () => {
      stub("complaint", complaint({ status: "independently_verified" }),
        { "POST /api/v1/complaints/7/close": refusal(status, detail, reason) });
      const article = await open("complaint");
      const form = within(article).getByRole("form", { name: "Close complaint 7" });
      fireEvent.change(within(form).getByLabelText("Note (optional)"), { target: { value: "kept" } });
      confirm(form);
      expect((await within(article).findByRole("alert")).textContent)
        .toBe(`Refused by the server (${reason}, ${String(status)}): ${detail}`);
      expect(within(article).queryByRole("status")).toBeNull();
      expect(within(form).getByLabelText<HTMLInputElement>("Note (optional)").value).toBe("kept");
      expect(calls.filter((c) => c.path === "/api/v1/complaints/7")).toHaveLength(1);
    });
  }

  it("\"Read again\" loads the changed record with its new digest and clears the refusal", async () => {
    const first = complaint({ status: "human_review" });
    stub("complaint", first, { "GET /api/v1/complaints/7": [{ status: 200, body: first },
      { status: 200, body: complaint({ status: "blocked", version: 4, digest: D_NEXT }) }],
    "POST /api/v1/complaints/7/approve": refusal(409, "the record has changed", "stale_version") });
    const article = await open("complaint");
    confirm(within(article).getByRole("form", { name: "Approve complaint 7" }));
    await within(article).findByRole("alert");
    fireEvent.click(within(article).getByRole("button", { name: "Read again" }));
    const form = await within(article).findByRole("form", { name: "Unblock complaint 7" });
    expect(within(form).getByLabelText("Digest to confirm (Unblock complaint 7)").textContent).toBe(D_NEXT);
    expect(within(article).queryByRole("alert")).toBeNull();
    expect(posts(calls)).toHaveLength(1);
  });

  for (const [label, reply, shown] of [
    ["a 422 with the server's words", refusal(422, "due_date must be a date after today"),
      "Error 422: due_date must be a date after today"],
    ["a 403 without a code generically (R-72)", refusal(403, "only a signed-in person"), "Error 403: Not available."],
    ["a 404 generically, even with a code", refusal(404, "CAPA not found", "self"), "Error 404: Not available."],
  ] as const) {
    it(`shows ${label}`, async () => {
      stub("capa", capa({ status: "triaged" }), { "POST /api/v1/capas/7/propose": [...reply] });
      const article = await open("capa");
      const form = within(article).getByRole("form", { name: "Propose an action for CAPA 7" });
      fireEvent.change(within(form).getByLabelText("Proposal"), { target: { value: "p" } });
      fireEvent.change(within(form).getByLabelText("Due date"), { target: { value: "2020-01-01" } });
      confirm(form);                                              // the screen sends it: the server's rule, not its own
      expect((await within(article).findByRole("alert")).textContent).toBe(shown);
      expect(posts(calls)).toHaveLength(1);
    });
  }
});

describe("lists and details", () => {
  it("show the record as the server sends it, its evidence, and every transition with its digests", async () => {
    stub("complaint", complaint({ overdue: true, due_date: "2026-11-30" }));
    const article = await open("complaint");
    const row = within(screen.getByRole("table", { name: "Complaints list" })).getAllByRole("row")[1] as HTMLElement;
    expect([...row.querySelectorAll("td")].slice(0, 7).map((c) => c.textContent)).toEqual(["7",
      "Parcel arrived dented", "triaged (overdue)", "3", "person 5", "2026-11-30", D]);
    const details = article.querySelector("dl") as HTMLElement;
    expect(within(details).getByText("triaged (overdue)").tagName).toBe("DD");
    expect(within(details).getByRole("list", { name: "Evidence" }).textContent)
      .toBe(`document_revision 11, SHA-256 ${SHA}`);
    const t = within(within(article).getByRole("table", { name: "Transitions" })).getAllByRole("row")[1] as HTMLElement;
    expect([...t.querySelectorAll("td")].map((c) => c.textContent)).toEqual(["3", "triage", "detected", "triaged",
      "person 1", "MA", "2026-12-01T09:05:00+00:00", "owner_id: 5; note: for the gate", "1".repeat(64),
      "2".repeat(64), D]);
    expect(posts(calls)).toEqual([]);
  });

  it("offer no way to register a complaint by hand (R-152) or from mail (R-163: on the owner's own screen)", async () => {
    stub("complaint", complaint());
    render(<Complaints />);
    await screen.findByRole("table", { name: "Complaints list" });
    expect(screen.queryAllByRole("form")).toEqual([]);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Refresh", "Open"]);
  });

  it("are offered in the shell to a person with no hints, who sees what the server returns", async () => {
    calls = stubApi({ "GET /api/v1/auth/session": ok(session(false)), "GET /api/v1/complaints": ok([]),
      "GET /api/v1/capas": ok([]) });
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Complaints and messages" });
    expect(within(nav).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["Complaints", "CAPAs", "Message drafts", "My mailbox scopes"]);
    fireEvent.click(within(nav).getByRole("button", { name: "Complaints" }));
    expect(await screen.findByText("No complaint you may read.")).toBeTruthy();
    fireEvent.click(within(nav).getByRole("button", { name: "CAPAs" }));
    expect(await screen.findByText("No CAPA you may read.")).toBeTruthy();
  });
});
