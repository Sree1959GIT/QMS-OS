// From mail to complaint on the screens (MVP-4 clean-up slice; ADR 0011 case M8; R-151, R-163): the owner opens the
// proposals of an active scope and registers a complaint from a complaint proposal still to be decided, in their own
// words. Shown is only what the proposals route returns; the form starts empty; the plain accept and discard are not
// offered; every refusal shown is the server's and nothing is loaded again after one. No request outside the screens'
// list (testApi.ts) is made.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { MyMailboxScopes } from "./MailboxScopes";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";

const MINE = "/api/v1/mailbox-scopes";
const LIST = `${MINE}/2/proposals`;
const REGISTER = "/api/v1/complaints/from-mail-proposal";
const QUOTE = "18 December 2026 is three days late for us.";
const SHA = "a".repeat(64);
const scope = (id: number, state: string) => ({ id, owner_id: 9, mailbox_ref: "person@fixture-org.example",
  folders: null, state, granted_by_id: 1, granted_at: "2026-12-01T09:00:00+00:00", opted_in_at: null,
  opted_out_at: null, revoked_at: null, revoked_by_id: null });
const SCOPES = [scope(1, "awaiting_owner"), scope(2, "active"), scope(3, "withdrawn"), scope(4, "revoked")];
const proposal = (id: number, over: object = {}) => ({ id, sha256: SHA, rules: "mail-facts/1", parser: "mail-parse/1",
  kind: "complaint", span: [0, 43], value: "late", status: "proposed", decided_by_id: null, decided_at: null,
  created_at: "2026-12-01T09:05:00+00:00", folder: "Inbox", readable: true, quote: QUOTE, ...over });
const DECIDED = { status: "accepted", decided_by_id: 9, decided_at: "2026-12-01T09:10:00+00:00" };
const MIXED = [proposal(11), proposal(12, { kind: "commitment", value: "ships", quote: "We will ship it." }),
  proposal(13, DECIDED), proposal(14, { status: "discarded" }), proposal(15, { quote: null }),
  proposal(16, { sha256: "b".repeat(64), readable: false, quote: null }), proposal(17)];

let calls: Call[] = [];
function stub(replies: Record<string, Reply[]> = {}) {
  calls = stubApi({ [`GET ${MINE}`]: ok(SCOPES), [`GET ${LIST}`]: ok(MIXED), ...replies });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(unlisted(calls)).toEqual([]);
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

async function openProposals() {
  fireEvent.click(await screen.findByRole("button", { name: "Open the proposals of mailbox scope 2" }));
  return screen.findByRole("article", { name: "Mail proposals of mailbox scope 2" });
}
async function openForm(article: HTMLElement, id = 11) {
  fireEvent.click(await within(article).findByRole("button",
    { name: `Write a complaint from mail proposal ${String(id)}` }));
  return within(article).getByRole("form", { name: `Register a complaint from mail proposal ${String(id)}` });
}
const field = (form: HTMLElement, label: string) =>
  within(form).getByLabelText<HTMLInputElement | HTMLTextAreaElement>(label);
function write(form: HTMLElement) {
  fireEvent.change(field(form, "Summary"), { target: { value: "Late delivery (fixture)" } });
  fireEvent.change(field(form, "Detail"), { target: { value: "Three days late.\nSecond line." } });
  fireEvent.click(within(form).getByRole("button", { name: "Register complaint" }));
}
const SENT = { scope_id: 2, proposal_id: 11, summary: "Late delivery (fixture)",
  detail: "Three days late.\nSecond line." };

describe("the proposals of a scope", () => {
  it("are offered for an active scope only, and nothing is asked for before the owner opens them", async () => {
    stub();
    render(<MyMailboxScopes />);
    await screen.findByRole("table", { name: "My mailbox scope list" });
    expect(screen.getAllByRole("button", { name: /proposals/ }).map((b) => b.getAttribute("aria-label")))
      .toEqual(["Open the proposals of mailbox scope 2"]);
    expect(calls.map((c) => c.path)).toEqual([MINE]);
    await openProposals();
    await screen.findByRole("table", { name: "Mail proposal list" });
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([`GET ${MINE}`, `GET ${LIST}`]);
  });

  it("show what the route returns, and offer only a complaint proposal still to be decided", async () => {
    stub();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    const table = await within(article).findByRole("table", { name: "Mail proposal list" });
    const rows = within(table).getAllByRole("row").slice(1)
      .map((r) => [...r.querySelectorAll("td")].slice(0, 11).map((c) => c.textContent));
    expect(rows[0]).toEqual(["11", "complaint", "late", QUOTE, "Inbox", SHA, "0 to 43", "mail-facts/1, mail-parse/1",
      "2026-12-01T09:05:00+00:00", "proposed", "no"]);
    expect(rows[2]?.slice(9)).toEqual(["accepted", "2026-12-01T09:10:00+00:00 by person 9"]);
    expect(rows[4]?.[3]).toBe("not available");
    expect(rows[5]?.slice(0, 6)).toEqual(["16", "complaint", "late", "not readable", "Inbox", "b".repeat(64)]);
    expect(rows[6]?.[3]).toBe(QUOTE);                                         // the ones after it are still shown
    expect(within(article).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent))
      .toEqual(["Read again", "Write a complaint from mail proposal 11",      // no plain accept, no discard
        "Write a complaint from mail proposal 15", "Write a complaint from mail proposal 16",
        "Write a complaint from mail proposal 17"]);
    expect(within(article).queryByRole("form")).toBeNull();
  });

  it("say so when there is none, and show a refusal generically", async () => {
    stub({ [`GET ${LIST}`]: [{ status: 200, body: [] }, ...refusal(404, "mailbox scope not found")] });
    render(<MyMailboxScopes />);
    const article = await openProposals();
    expect(await within(article).findByText("No proposal in this scope.")).toBeTruthy();
    fireEvent.click(within(article).getByRole("button", { name: "Read again" }));
    expect((await within(article).findByRole("alert")).textContent).toBe("Error 404: Not available.");
    expect(within(article).queryByRole("table")).toBeNull();
  });

  it("close when the owner withdraws from the scope", async () => {
    stub({ [`GET ${MINE}`]: [{ status: 200, body: SCOPES }, { status: 200, body: [scope(2, "withdrawn")] }],
      [`POST ${MINE}/2/opt-out`]: ok(scope(2, "withdrawn")) });
    render(<MyMailboxScopes />);
    await openProposals();
    fireEvent.click(screen.getByRole("button", { name: "Withdraw from mailbox scope 2" }));
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
  });
});

describe("registering a complaint from a proposal", () => {
  it("starts empty, sends the person's own words once, shows the new complaint's id and the proposals again",
    async () => {
      stub({ [`GET ${LIST}`]: [{ status: 200, body: MIXED }, { status: 200, body: [proposal(11, DECIDED)] }],
        [`POST ${REGISTER}`]: ok({ id: 71 }) });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      const form = await openForm(article);
      expect([field(form, "Summary").value, field(form, "Detail").value]).toEqual(["", ""]);
      expect([field(form, "Summary").required, field(form, "Detail").required]).toEqual([true, true]);
      expect(form.textContent).not.toContain(QUOTE);
      write(form);
      expect((await within(article).findByRole("status")).textContent)
        .toBe("Complaint 71 registered from mail proposal 11. It is listed under \"Complaints\".");
      expect(posts(calls)).toEqual([{ method: "POST", path: REGISTER, body: SENT, csrf: null }]);
      expect(within(article).queryByRole("form")).toBeNull();                      // decided: nothing more to offer
      expect(within(article).queryByRole("button", { name: /^Write a complaint/ })).toBeNull();
      expect(calls.filter((c) => c.path === LIST)).toHaveLength(2);
    });

  it("another proposal opens an empty form of its own", async () => {
    stub();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    fireEvent.change(field(await openForm(article, 11), "Summary"), { target: { value: "typed for 11" } });
    const other = await openForm(article, 15);
    expect(field(other, "Summary").value).toBe("");
    expect(within(article).getAllByRole("form")).toHaveLength(1);
  });

  for (const [label, reply, shown] of [
    ["a proposal already decided, in the server's words",
      refusal(422, "the proposal has already been decided; a decision is final"),
      "Error 422: the proposal has already been decided; a decision is final"],
    ["a 403 without a code generically (R-72)", refusal(403, "only a signed-in person"), "Error 403: Not available."],
    ["a 404 generically", refusal(404, "proposal not found"), "Error 404: Not available."],
  ] as const) {
    it(`shows ${label}, keeps what was typed and loads nothing again`, async () => {
      stub({ [`POST ${REGISTER}`]: [...reply] });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      const form = await openForm(article);
      write(form);
      expect((await within(article).findByRole("alert")).textContent).toBe(shown);
      expect(within(article).queryByRole("status")).toBeNull();
      expect([field(form, "Summary").value, field(form, "Detail").value]).toEqual([SENT.summary, SENT.detail]);
      expect(calls.filter((c) => c.path === LIST)).toHaveLength(1);
      expect(posts(calls)).toHaveLength(1);
    });
  }

  it("asks for a step-up once: cancelled, nothing is registered; confirmed, the same request is sent once more",
    async () => {
      stub({ "GET /api/v1/auth/session": ok(session(false)), "POST /api/v1/auth/step-up": ok({}),
        [`POST ${REGISTER}`]: [STALE, STALE, { status: 200, body: { id: 71 } }] });
      render(<App />);
      fireEvent.click(within(await screen.findByRole("navigation", { name: "Complaints and messages" }))
        .getByRole("button", { name: "My mailbox scopes" }));
      const article = await openProposals();
      const form = await openForm(article);
      write(form);
      fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
      expect((await within(article).findByRole("alert")).textContent)
        .toBe("Error 401: confirm with a current authenticator code");
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(field(form, "Summary").value).toBe(SENT.summary);
      expect(posts(calls).map((c) => c.path)).toEqual([REGISTER]);
      fireEvent.click(within(form).getByRole("button", { name: "Register complaint" }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
      fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
      expect((await within(article).findByRole("status")).textContent).toContain("Complaint 71 registered");
      const sent = posts(calls).filter((c) => c.path === REGISTER);
      expect(sent.map((c) => [c.body, c.csrf])).toEqual(Array(3).fill([SENT, "token-from-the-session"]));
    });
});
