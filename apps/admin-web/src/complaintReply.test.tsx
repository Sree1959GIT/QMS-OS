// The reply to a complaint on the screens (MVP-4 clean-up slice; ADR 0011 case M9; R-147, R-151, R-163): offered on a
// complaint that rests on mail, for the mail evidence the person picks; saved as a message draft of theirs, nothing
// sent. The complaint never shows that a reply exists. Every refusal shown is the server's and nothing is loaded again
// after one. No request outside the screens' list (testApi.ts) is made.
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";
import { Capas, Complaints } from "./WorkItems";

const PATH = "/api/v1/complaints";
const REPLY = `${PATH}/7/reply-drafts`;
const [SHA_A, SHA_B, SHA_DOC] = ["a", "b", "c"].map((c) => c.repeat(64)) as [string, string, string];
const MAIL = [{ kind: "document_revision", ref_id: 11, sha256: SHA_DOC }, { kind: "mail_message", ref_id: 21, sha256: SHA_A },
  { kind: "mail_message", ref_id: 22, sha256: SHA_B }];
const item = (over: object = {}) => ({ id: 7, version: 3, status: "triaged", summary: "Late delivery", detail: "Three days.",
  owner_id: 5, proposal: null, due_date: null, overdue: false, blocked_from: null, approved_by_id: null,
  verified_by_id: null, closed_by_id: null, created_by_id: 9, created_at: "2026-12-01T09:00:00+00:00",
  updated_at: "2026-12-01T09:05:00+00:00", digest: "d".repeat(64), kind: "complaint", capa_ids: [],
  mail_proposal_id: 11, evidence: MAIL, ...over });
const NAME = "Draft a reply to complaint 7";
const TYPED = { "Recipients (one address per line)": "buyer@customer.example\n\nsecond@customer.example\n",
  Subject: "Your delivery", Body: "Dear customer,\n\nwe are sorry." };
const SENT = { recipients: ["buyer@customer.example", "second@customer.example"], subject: "Your delivery",
  body: "Dear customer,\n\nwe are sorry.", in_reply_to: SHA_B };

let calls: Call[] = [];
function stub(replies: Record<string, Reply[]> = {}, complaint: object = item()) {
  calls = stubApi({ [`GET ${PATH}`]: ok([complaint]), [`GET ${PATH}/7`]: ok(complaint),
    [`GET ${PATH}/7/transitions`]: ok([]), ...replies });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(unlisted(calls)).toEqual([]);
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

async function open(name = "complaint", article = "Complaint 7") {
  fireEvent.click(await screen.findByRole("button", { name: `Open ${name} 7` }));
  const view = await screen.findByRole("article", { name: article });
  await within(view).findByLabelText("Digest");
  return view;
}
const field = (form: HTMLElement, label: string) =>
  within(form).getByLabelText<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(label);
const save = (form: HTMLElement) => within(form).getByRole<HTMLButtonElement>("button", { name: "Save as message draft" });
function write(form: HTMLElement) {
  for (const [label, value] of Object.entries({ ...TYPED, "Answers mail message": "22" })) {
    fireEvent.change(field(form, label), { target: { value } });
  }
  fireEvent.click(save(form));
}
const values = (form: HTMLElement) => [...Object.keys(TYPED), "Answers mail message"].map((l) => field(form, l).value);

describe("drafting a reply", () => {
  it("answers the mail evidence the person picks, by its SHA-256, and is saved as a draft: nothing is sent", async () => {
    stub({ [`POST ${REPLY}`]: ok({ id: 31, complaint_id: 7 }) });
    render(<Complaints />);
    const article = await open();
    const form = within(article).getByRole("form", { name: NAME });
    expect(form.textContent).toContain("The reply is saved under \"Message drafts\"");
    expect(form.textContent).toContain("Nothing is sent.");
    expect([...field(form, "Answers mail message").querySelectorAll("option")].map((o) => o.textContent)).toEqual([
      "(choose)", `mail_message 21, SHA-256 ${SHA_A}`, `mail_message 22, SHA-256 ${SHA_B}`]);   // no document
    expect(save(form).disabled).toBe(true);                                            // never picked for the person
    expect(within(form).queryByLabelText(/attachment/i)).toBeNull();
    write(form);
    expect((await within(article).findByRole("status")).textContent)
      .toBe("Message draft 31 is saved under \"Message drafts\". Nothing is sent.");
    expect(posts(calls)).toEqual([{ method: "POST", path: REPLY, body: SENT, csrf: null }]);
    expect(values(form)).toEqual(["", "", "", ""]);
  });

  it("leaves no trace on the complaint: read again, it shows no reply or draft", async () => {
    stub({ [`POST ${REPLY}`]: ok({ id: 31, complaint_id: 7 }) });
    render(<Complaints />);
    const article = await open();
    const before = article.textContent;
    write(within(article).getByRole("form", { name: NAME }));
    await within(article).findByRole("status");
    fireEvent.click(within(article).getByRole("button", { name: "Read again" }));
    await vi.waitFor(() => expect(within(article).queryByRole("status")).toBeNull());
    expect(article.textContent).toBe(before);
    expect(within(article).queryByText(/31/)).toBeNull();
  });

  it("tells two filings of one original apart", async () => {
    stub({ [`POST ${REPLY}`]: ok({ id: 31 }) }, item({ evidence: [21, 22].map((ref_id) => ({ kind: "mail_message",
      ref_id, sha256: SHA_B })) }));
    render(<Complaints />);
    const form = within(await open()).getByRole("form", { name: NAME });
    expect(field(form, "Answers mail message").querySelectorAll("option")).toHaveLength(3);
    write(form);
    await screen.findByRole("status");
    expect(posts(calls).map((c) => c.body)).toEqual([SENT]);
  });

  it("is offered in every status, but only on a complaint that rests on mail, and never on a CAPA", async () => {
    stub({}, item({ status: "closed" }));
    render(<Complaints />);
    expect(within(await open()).getAllByRole("form").map((f) => f.getAttribute("aria-label"))).toEqual([NAME]);
    cleanup();
    stub({}, item({ status: "closed", evidence: MAIL.slice(0, 1) }));
    render(<Complaints />);
    expect(within(await open()).queryByRole("form")).toBeNull();
    cleanup();
    const capa = item({ kind: "capa", status: "closed" });
    calls = stubApi({ "GET /api/v1/capas": ok([capa]), "GET /api/v1/capas/7": ok(capa),
      "GET /api/v1/capas/7/transitions": ok([]) });
    render(<Capas />);
    expect(within(await open("CAPA", "CAPA 7")).queryByRole("form")).toBeNull();
  });
});

describe("refusals of the server", () => {
  for (const [label, reply, shown] of [
    ["a complaint the person may no longer read generically (404)", refusal(404, "complaint not found"),
      "Error 404: Not available."],
    ["a message the person cannot read, in the server's words",
      refusal(422, "in_reply_to must be the SHA-256 of a mail original you can read"),
      "Error 422: in_reply_to must be the SHA-256 of a mail original you can read"],
    ["a 403 without a code generically (R-72)", refusal(403, "only a signed-in person"), "Error 403: Not available."],
  ] as const) {
    it(`shows ${label}, keeps what was typed and loads nothing again`, async () => {
      stub({ [`POST ${REPLY}`]: [...reply] });
      render(<Complaints />);
      const article = await open();
      const form = within(article).getByRole("form", { name: NAME });
      write(form);
      expect((await within(article).findByRole("alert")).textContent).toBe(shown);
      expect(within(article).queryByRole("status")).toBeNull();
      expect(values(form)).toEqual([...Object.values(TYPED), "22"]);
      expect(calls.filter((c) => c.path === `${PATH}/7`)).toHaveLength(1);
      expect(posts(calls)).toHaveLength(1);
    });
  }

  it("a cancelled step-up saves nothing and keeps what was typed", async () => {
    stub({ "GET /api/v1/auth/session": ok(session(false)), [`POST ${REPLY}`]: [STALE] });
    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Complaints and messages" }))
      .getByRole("button", { name: "Complaints" }));
    const article = await open();
    const form = within(article).getByRole("form", { name: NAME });
    write(form);
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect((await within(article).findByRole("alert")).textContent)
      .toBe("Error 401: confirm with a current authenticator code");
    expect(values(form)).toEqual([...Object.values(TYPED), "22"]);
    expect(posts(calls).map((c) => c.path)).toEqual([REPLY]);
  });
});
