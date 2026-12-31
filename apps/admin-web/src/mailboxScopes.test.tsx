// The mailbox scope screens (MVP-4 slice 12; ADR 0011 (m), (b); R-138 A, R-142, R-152): the org admin lists, grants and
// revokes; the owner lists, opts in and withdraws. The whole mailbox is granted only when chosen; the server's words are
// shown when it refuses, and a 403 stays generic (R-72); no message, subject or sender is asked for or shown.
// The proposals of an active scope: scopeProposals.test.tsx (R-163).
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { MailboxScopes, MyMailboxScopes } from "./MailboxScopes";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";
import { typedLines } from "./ui";

const ORG = "/api/v1/org/mailbox-scopes";
const MINE = "/api/v1/mailbox-scopes";
const PEOPLE = [{ id: 5, name: "Fixture Owner", email: "owner@fixture-org.example", role: "VIEWER",
  department_id: null, trained_auditor: false, active: true, classification: "internal", agents: [] }];
const scope = (id: number, state: string, folders: string[] | null = ["Complaints", "Inbox"]) => ({ id, owner_id: 5,
  mailbox_ref: "owner@fixture-org.example", folders, state, granted_by_id: 1,
  granted_at: "2026-12-01T09:00:00+00:00", opted_in_at: state === "awaiting_owner" ? null : "2026-12-01T09:05:00+00:00",
  opted_out_at: state === "withdrawn" ? "2026-12-01T09:10:00+00:00" : null,
  revoked_at: state === "revoked" ? "2026-12-01T09:10:00+00:00" : null, revoked_by_id: null });
const ALL = [scope(1, "awaiting_owner"), scope(2, "active", null), scope(3, "withdrawn"), scope(4, "revoked")];

let calls: Call[] = [];
function stub(replies: Record<string, Reply[]> = {}) {
  calls = stubApi({ [`GET ${ORG}`]: ok(ALL), "GET /api/v1/org/people": ok(PEOPLE), [`GET ${MINE}`]: ok(ALL),
    ...replies });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(unlisted(calls)).toEqual([]);
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

const actionsOf = (table: HTMLElement) => within(table).getAllByRole("button").map((b) => b.getAttribute("aria-label"));

async function orgForm() {
  render(<MailboxScopes />);
  await screen.findByRole("table", { name: "Mailbox scope list" });
  const form = screen.getByRole("form", { name: "New mailbox scope" });
  fireEvent.change(within(form).getByLabelText("Owner"), { target: { value: "5" } });
  return form;
}
const grant = (form: HTMLElement) =>
  fireEvent.click(within(form).getByRole("button", { name: "Grant mailbox scope" }));

describe("the org admin's screen", () => {
  it("lists every scope with its state and offers to revoke only an open one", async () => {
    stub();
    render(<MailboxScopes />);
    const table = await screen.findByRole("table", { name: "Mailbox scope list" });
    const cells = within(table).getAllByRole("row").slice(1)
      .map((r) => [...r.querySelectorAll("td")].slice(0, 5).map((c) => c.textContent));
    expect(cells).toEqual([
      ["1", "Fixture Owner", "owner@fixture-org.example", "folders: Complaints; Inbox", "awaiting_owner"],
      ["2", "Fixture Owner", "owner@fixture-org.example", "the whole mailbox", "active"],
      ["3", "Fixture Owner", "owner@fixture-org.example", "folders: Complaints; Inbox", "withdrawn"],
      ["4", "Fixture Owner", "owner@fixture-org.example", "folders: Complaints; Inbox", "revoked"]]);
    expect(actionsOf(table)).toEqual(["Revoke mailbox scope 1", "Revoke mailbox scope 2"]);
  });

  it("grants named folders, the owner's own address filled in, exactly as typed", async () => {
    stub({ [`POST ${ORG}`]: ok(scope(5, "awaiting_owner")) });
    const form = await orgForm();
    expect(within(form).getByLabelText<HTMLInputElement>(/^Mailbox/).value).toBe("owner@fixture-org.example");
    fireEvent.change(within(form).getByLabelText("Folders (one per line)"), { target: { value: "Inbox\n\n Odd name \n" } });
    grant(form);
    await waitFor(() => expect(posts(calls)).toEqual([{ method: "POST", path: ORG, csrf: null,
      body: { owner_id: 5, mailbox_ref: "owner@fixture-org.example", folders: ["Inbox", " Odd name "] } }]));
    await waitFor(() => expect(within(form).getByLabelText<HTMLSelectElement>("Owner").value).toBe(""));
    expect(calls.filter((c) => c.method === "GET" && c.path === ORG)).toHaveLength(2);
  });

  it("sends the whole mailbox only when that is chosen; no folder typed is an empty list the server refuses",
    async () => {
      stub({ [`POST ${ORG}`]: [...refusal(422, "folders is null (the whole mailbox) or a list of 1 to 20 folder names"),
        { status: 200, body: scope(5, "awaiting_owner", null) }] });
      const form = await orgForm();
      grant(form);
      expect((await screen.findByRole("alert")).textContent)
        .toBe("Error 422: folders is null (the whole mailbox) or a list of 1 to 20 folder names");
      fireEvent.change(within(form).getByLabelText("Covers"), { target: { value: "mailbox" } });
      grant(form);
      await waitFor(() => expect(posts(calls).map((c) => (c.body as { folders: unknown }).folders))
        .toEqual([[], null]));
      await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    });

  it("revokes one scope", async () => {
    stub({ [`POST ${ORG}/2/revoke`]: ok(scope(2, "revoked")) });
    render(<MailboxScopes />);
    fireEvent.click(await screen.findByRole("button", { name: "Revoke mailbox scope 2" }));
    await waitFor(() => expect(posts(calls)).toEqual([{ method: "POST", path: `${ORG}/2/revoke`, body: {},
      csrf: null }]));
  });

  it("shows the server's 403 generically and its 422 in its own words", async () => {
    stub({ [`POST ${ORG}`]: [...refusal(403, "an org admin cannot grant a scope over their own mailbox"),
      ...refusal(422, "the mailbox already has an open scope; revoke it first")] });
    const form = await orgForm();
    grant(form);
    expect((await screen.findByRole("alert")).textContent).toBe("Error 403: Not available.");
    grant(form);
    await waitFor(() => expect(screen.getByRole("alert").textContent)
      .toBe("Error 422: the mailbox already has an open scope; revoke it first"));
    expect(within(form).getByLabelText<HTMLSelectElement>("Owner").value).toBe("5");
  });
});

describe("the owner's screen", () => {
  it("offers to opt in to a scope that waits for the owner, and to withdraw from an open one", async () => {
    stub();
    render(<MyMailboxScopes />);
    const table = await screen.findByRole("table", { name: "My mailbox scope list" });
    expect(actionsOf(table)).toEqual(["Opt in to mailbox scope 1", "Withdraw from mailbox scope 1",
      "Open the proposals of mailbox scope 2", "Withdraw from mailbox scope 2"]);
    expect(within(table).getAllByRole("row")[1]?.textContent).toContain("folders: Complaints; Inbox");
  });

  it("says that opening the live test mailbox asks Google, and says nothing for an address under .example", async () => {
    stub({ [`GET ${MINE}`]: ok([scope(2, "active"), { ...scope(3, "active"), mailbox_ref: "live.box@example.com" },
      { ...scope(4, "awaiting_owner"), mailbox_ref: "live.box@example.com" }]) });
    render(<MyMailboxScopes />);
    const live = await screen.findByRole("button", { name: "Open the proposals of mailbox scope 3" });
    const words = "Opening asks Google whether the mailbox answers. Mail is fetched only by \"Sync now\".";
    expect(document.getElementById(live.getAttribute("aria-describedby") ?? "")?.textContent).toBe(words);
    expect(screen.getAllByText(/asks Google/)).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Open the proposals of mailbox scope 2" })
      .getAttribute("aria-describedby")).toBeNull();
  });

  for (const [button, path] of [["Opt in to mailbox scope 1", `${MINE}/1/opt-in`],
    ["Withdraw from mailbox scope 2", `${MINE}/2/opt-out`]] as const) {
    it(`${button}: one request to its route, then the list again`, async () => {
      stub({ [`POST ${path}`]: ok(scope(1, "active")) });
      render(<MyMailboxScopes />);
      fireEvent.click(await screen.findByRole("button", { name: button }));
      await waitFor(() => expect(posts(calls)).toEqual([{ method: "POST", path, body: {}, csrf: null }]));
      await waitFor(() => expect(calls.filter((c) => c.path === MINE)).toHaveLength(2));
    });
  }

  it("shows the server's refusal", async () => {
    stub({ [`POST ${MINE}/1/opt-in`]: refusal(422, "the scope cannot be opted into: it is revoked") });
    render(<MyMailboxScopes />);
    fireEvent.click(await screen.findByRole("button", { name: "Opt in to mailbox scope 1" }));
    expect((await screen.findByRole("alert")).textContent)
      .toBe("Error 422: the scope cannot be opted into: it is revoked");
  });

  it("says so when there is none", async () => {
    stub({ [`GET ${MINE}`]: ok([]) });
    render(<MyMailboxScopes />);
    expect(await screen.findByText("No scope of your mailbox.")).toBeTruthy();
  });
});

describe("in the shell", () => {
  it("only an org admin is offered the grants; everyone is offered their own scopes, and the opt-in steps up once",
    async () => {
      stub({ "GET /api/v1/auth/session": ok(session(false)), "POST /api/v1/auth/step-up": ok({}),
        [`POST ${MINE}/1/opt-in`]: [STALE, { status: 200, body: scope(1, "active") }] });
      render(<App />);
      const nav = await screen.findByRole("navigation", { name: "Complaints and messages" });
      expect(screen.queryByRole("button", { name: "Mailbox scopes" })).toBeNull();
      fireEvent.click(within(nav).getByRole("button", { name: "My mailbox scopes" }));
      fireEvent.click(await screen.findByRole("button", { name: "Opt in to mailbox scope 1" }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
      fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
      await waitFor(() => expect(posts(calls).filter((c) => c.path === `${MINE}/1/opt-in`)).toHaveLength(2));
      cleanup();
      stub({ "GET /api/v1/auth/session": ok(session(true)) });
      render(<App />);
      fireEvent.click(within(await screen.findByRole("navigation", { name: "Organisation" }))
        .getByRole("button", { name: "Mailbox scopes" }));
      expect(await screen.findByRole("table", { name: "Mailbox scope list" })).toBeTruthy();
    });
});

describe("typedLines", () => {
  it("keeps every name as typed and drops empty lines", () => {
    expect(typedLines("")).toEqual([]);
    expect(typedLines("Inbox\n\nA b \n")).toEqual(["Inbox", "A b "]);
  });
});
