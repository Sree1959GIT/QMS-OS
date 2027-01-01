// From mail to complaint on the screens (MVP-4 clean-up slice; ADR 0011 case M8; R-151, R-163): the owner opens the
// proposals of an active scope and registers a complaint from a complaint proposal still to be decided, in their own
// words. Shown is only what the proposals route returns; the form starts empty; the plain accept and discard are not
// offered; every refusal shown is the server's and nothing is loaded again after one. No request outside the screens'
// list (testApi.ts) is made. "Sync now" (R-169): only the press starts a sync, once; counts only, no mail text.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { MyMailboxScopes } from "./MailboxScopes";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";

const MINE = "/api/v1/mailbox-scopes";
const LIST = `${MINE}/2/proposals`;
const SYNC = `${MINE}/2/sync`;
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

const page = (items: unknown[], next: number | null = null) => ({ items, next });
const pageOf = (...ids: number[]) => ids.map((id) => proposal(id));

const FETCHED = { kind: "delta", committed_at: "2026-12-01T09:04:00+00:00", seen: 10, stored: 8, already_present: 1,
  refused: 1, conflicts: 0, out_of_scope: 0 };
const state = (over: object = {}) => ({ integration_mode: "simulated", state: "ok", scope_id: 2, cursor: "held",
  mail_provider: { status: "up", provider_id: "sim-mail", provider_version: "fixture-mailbox/1",
    integration_mode: "simulated" }, evidence_store: { status: "configured" }, effects: [], batches: 4,
  messages_stored: 8, messages_refused: 1, last_batch: FETCHED, ...over });
const synced = (over: object = {}) => ({ scope_id: 2, provider_id: "sim-mail", integration_mode: "simulated", batches: 4,
  kinds: ["delta"], seen: 10, stored: 8, already_present: 1, refused: 1, conflicts: 0, out_of_scope: 0, proposals: 7,
  reconciled: false, more: false, ...over });

let calls: Call[] = [];
function stub(replies: Record<string, Reply[]> = {}) {
  calls = stubApi({ [`GET ${MINE}`]: ok(SCOPES), [`GET ${LIST}`]: ok(page(MIXED)), [`GET ${SYNC}`]: ok(state()), ...replies });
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
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([`GET ${MINE}`, `GET ${LIST}`, `GET ${SYNC}`]);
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
      .toEqual(["Sync now", "Read again", "Write a complaint from mail proposal 11",      // no plain accept, no discard
        "Write a complaint from mail proposal 15", "Write a complaint from mail proposal 16",
        "Write a complaint from mail proposal 17"]);
    expect(within(article).queryByRole("form")).toBeNull();
  });

  it("say so when there is none, and show a refusal generically", async () => {
    stub({ [`GET ${LIST}`]: [{ status: 200, body: page([]) }, ...refusal(404, "mailbox scope not found")] });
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

describe("syncing the mailbox", () => {
  const button = (article: HTMLElement) => within(article).findByRole<HTMLButtonElement>("button", { name: "Sync now" });
  const part = (article: HTMLElement) => within(article).getByRole("region", { name: "Mail sync" });
  const reads = (path: string) => calls.filter((c) => c.method === "GET" && c.path === path).length;
  const COUNTS = "Stored: 8; already there: 1; refused: 1; outside the scope: 0; in another folder than before: 0; "
    + "new proposals: 7.";

  for (const [label, over, shown] of [
    ["simulated and up", {}, ["The mail provider answers. Mode: simulated (invented mail, no real mailbox).",
      "Last fetch that brought something: 2026-12-01T09:04:00+00:00. Messages of this mailbox stored: 8; refused and "
      + "not stored: 1."]],
    ["test and without an approval", { mail_provider: { status: "not_approved", integration_mode: "test" } },
      ["The connection to this mailbox has no approval in use, so nothing is fetched. Mode: test (a stand-in on this "
      + "computer, no real mailbox)."]],
    ["down", { mail_provider: { status: "down", integration_mode: "simulated" } },
      ["The mail provider does not answer. Mode: simulated"]],
    ["without a provider, which has no mode", { mail_provider: { status: "not_configured" } },
      ["No mail provider is set up.Nothing has"]],
    ["without an evidence store", { evidence_store: { status: "not_configured" } },
      ["No evidence store is set up, so nothing can be stored."]],
    ["never fetched", {}, ["Nothing has been fetched yet. Messages of this mailbox stored: 0; refused and not stored: "
      + "0."]],
    ["in a state or mode this screen does not know, as the server names it",
      { mail_provider: { status: "resting", integration_mode: "other" } }, ["Mail provider: resting. Mode: other."]],
    ["live and up", { mail_provider: { status: "up", integration_mode: "live" } },
      ["The mail provider answers. Mode: live test mailbox (invented messages only)."]],
    ["live, with an ended access", { mail_provider: { status: "down", integration_mode: "live",
      problem: "provider_denied" } }, ["The access to the mailbox has ended or is refused. A new sign-in is needed. "
      + "Mode: live test mailbox (invented messages only)."]],
    ["live, with a certificate that is not trusted", { mail_provider: { status: "down", integration_mode: "live",
      problem: "provider_certificate" } }, ["The certificate of the mail provider is not trusted on this computer, so "
      + "nothing was sent to it. Mode: live"]],
    ["down for a reason this screen does not know", { mail_provider: { status: "down", integration_mode: "live",
      problem: "other" } }, ["The mail provider does not answer. Mode: live"]],
  ] as const) {
    it(`shows the state in plain words: ${label}; opening the view sends no POST`, async () => {
      const fresh = label.startsWith("never") || label.startsWith("without a provider")
        ? { last_batch: null, messages_stored: 0, messages_refused: 0 } : {};
      stub({ [`GET ${SYNC}`]: ok(state({ ...over, ...fresh })) });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      expect((await button(article)).disabled).toBe(false);
      for (const text of shown) expect(part(article).textContent).toContain(text);
      expect(posts(calls)).toEqual([]);
    });
  }

  it("is not offered before an active scope is opened, nor when the server gives no state", async () => {
    stub({ [`GET ${SYNC}`]: refusal(404, "mailbox scope not found") });
    render(<MyMailboxScopes />);
    await screen.findByRole("table", { name: "My mailbox scope list" });               // all four states are listed
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
    const article = await openProposals();
    expect((await within(part(article)).findByRole("alert")).textContent).toBe("Error 404: Not available.");
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
  });

  it("sends one request for a double press, says that it runs, then shows its counts and loads the proposals again",
    async () => {
      stub({ [`GET ${LIST}`]: [{ status: 200, body: page([]) }, { status: 200, body: page(MIXED) }],
        [`GET ${SYNC}`]: [{ status: 200, body: state({ last_batch: null, messages_stored: 0, messages_refused: 0 }) },
          { status: 200, body: state() }], [`POST ${SYNC}`]: ok(synced()) });
      const answer = globalThis.fetch;
      let release: () => void = () => undefined;
      const held = new Promise<void>((r) => { release = r; });
      vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
        const reply = await answer(path, init);
        if (init.method === "POST") await held;
        return reply;
      });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      const press = await button(article);
      fireEvent.click(press);
      fireEvent.click(press);
      expect(press.disabled).toBe(true);
      expect(within(article).getByRole("status").textContent).toContain("Syncing: new mail is being fetched.");
      expect([reads(LIST), reads(SYNC)]).toEqual([1, 1]);
      release();
      await waitFor(() => expect(within(article).getByRole("status").textContent).toBe(`Sync finished. ${COUNTS}`));
      await waitFor(() => expect(press.disabled).toBe(false));
      expect(posts(calls)).toEqual([{ method: "POST", path: SYNC, body: {}, csrf: null }]);
      expect(within(article).getByRole("table", { name: "Mail proposal list" })).toBeTruthy();
      expect(part(article).textContent).toContain("Messages of this mailbox stored: 8; refused and not stored: 1.");
      expect([reads(LIST), reads(SYNC)]).toEqual([2, 2]);
    });

  for (const [label, body, shown] of [
    ["nothing new, though the server also answers more", { batches: 0, kinds: [], seen: 0, stored: 0, already_present: 0,
      refused: 0, proposals: 0, more: true }, "Sync finished: nothing new."],
    ["that it stopped at its limit", { batches: 100, more: true },
      `Sync stopped at its limit before the end; not everything was read. ${COUNTS}`],
  ] as const) {
    it(`says ${label}`, async () => {
      stub({ [`POST ${SYNC}`]: ok(synced(body)) });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      fireEvent.click(await button(article));
      await waitFor(() => expect(within(article).getByRole("status").textContent).toBe(shown));
      expect(posts(calls)).toHaveLength(1);
    });
  }

  for (const [status, detail, shown] of [
    [404, "mailbox scope not found", "Error 404: Not available."],
    [409, "another sync of this mailbox scope committed first; nothing of this page is kept",
      "Error 409: another sync of this mailbox scope committed first; nothing of this page is kept"],
    [502, "the mail provider gave a malformed page", "Error 502: the mail provider gave a malformed page"],
    [503, "the mail provider is unavailable; nothing was synced",
      "Error 503: the mail provider is unavailable; nothing was synced"],
  ] as const) {
    it(`shows a ${String(status)} as the other screens do, and loads and tries nothing again`, async () => {
      stub({ [`POST ${SYNC}`]: refusal(status, detail) });
      render(<MyMailboxScopes />);
      const article = await openProposals();
      fireEvent.click(await button(article));
      expect((await within(part(article)).findByRole("alert")).textContent).toBe(shown);
      await waitFor(() => expect(within(article).queryByRole("status")).toBeNull());
      expect((await button(article)).disabled).toBe(false);
      expect(within(article).getByRole("table", { name: "Mail proposal list" })).toBeTruthy();       // still there
      expect(posts(calls)).toHaveLength(1);
      expect([reads(LIST), reads(SYNC)]).toEqual([1, 1]);
    });
  }
});

describe("the pages of the proposals", () => {
  const FIRST = `GET ${LIST}`;
  const at = (before: number) => `GET ${LIST}?before=${String(before)}`;
  const press = (article: HTMLElement, name: string) =>
    fireEvent.click(within(article).getByRole("button", { name }));
  const nav = (article: HTMLElement) => within(article).getByRole("navigation", { name: "Pages of proposals" });
  const ids = (article: HTMLElement) => within(within(article).getByRole("table", { name: "Mail proposal list" }))
    .getAllByRole("row").slice(1).map((r) => Number(r.querySelector("td")?.textContent));
  /** What is on the screen: the page's number, whether Newer and Older can be pressed, and the proposals' ids. */
  const shown = (article: HTMLElement) => [within(nav(article)).getByText(/^Page \d+$/).textContent,
    ...within(nav(article)).getAllByRole<HTMLButtonElement>("button").map((b) => !b.disabled), ids(article)];
  const asked = () => calls.map((c) => `${c.method} ${c.path}`).filter((r) => r !== `GET ${MINE}`);
  const three = (over: Record<string, Reply[]> = {}) => stub({ [FIRST]: ok(page(pageOf(36, 35), 35)),
    [at(35)]: ok(page(pageOf(34, 33), 33)), [at(33)]: ok(page(pageOf(32))), ...over });
  const type = async (article: HTMLElement, id: number) =>
    fireEvent.change(field(await openForm(article, id), "Detail"), { target: { value: "typed" } });
  let question: ReturnType<typeof vi.fn<(text?: string) => boolean>>;
  function answers(yes: boolean) {
    question = vi.fn<(text?: string) => boolean>(() => yes);
    vi.stubGlobal("confirm", question);
  }
  beforeEach(() => answers(true));

  it("offers no page when there is only one", async () => {
    stub();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await within(article).findByRole("table", { name: "Mail proposal list" });
    expect(within(article).queryByRole("navigation")).toBeNull();
  });

  it("goes to older proposals and back, one request each, and never asks for the state of the sync again", async () => {
    three();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => expect(shown(article)).toEqual(["Page 1", false, true, [36, 35]]));
    press(article, "Older");
    await waitFor(() => expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]));
    press(article, "Older");
    await waitFor(() => expect(shown(article)).toEqual(["Page 3", true, false, [32]]));
    press(article, "Newer");
    await waitFor(() => expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]));
    press(article, "Newer");
    await waitFor(() => expect(shown(article)).toEqual(["Page 1", false, true, [36, 35]]));
    expect(asked()).toEqual([FIRST, `GET ${SYNC}`, at(35), at(33), at(35), FIRST]);
    expect(question).not.toHaveBeenCalled();
  });

  it("sends one request for a double press", async () => {
    three();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => nav(article));
    const older = within(article).getByRole("button", { name: "Older" });
    fireEvent.click(older);
    fireEvent.click(older);
    await waitFor(() => expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]));
    expect(asked().slice(2)).toEqual([at(35)]);
  });

  it("\"Read again\" and \"Sync now\" go to the first page", async () => {
    three({ [`POST ${SYNC}`]: ok(synced()) });
    render(<MyMailboxScopes />);
    const article = await openProposals();
    for (const button of ["Read again", "Sync now"]) {
      await waitFor(() => expect(shown(article)[0]).toBe("Page 1"));
      await waitFor(() => expect(within(article).getByRole<HTMLButtonElement>("button", { name: button }).disabled)
        .toBe(false));
      press(article, "Older");
      await waitFor(() => expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]));
      press(article, button);
      await waitFor(() => expect(shown(article)).toEqual(["Page 1", false, true, [36, 35]]));
    }
    await waitFor(() => expect(within(article).getByRole("status").textContent).toContain("Sync finished."));
    expect(posts(calls).map((c) => c.path)).toEqual([SYNC]);
  });

  it("a registered complaint leaves the person on the page", async () => {
    three({ [at(35)]: [{ status: 200, body: page(pageOf(34, 33), 33) },
      { status: 200, body: page([proposal(34, DECIDED), proposal(33)], 33) }], [`POST ${REGISTER}`]: ok({ id: 71 }) });
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => nav(article));
    press(article, "Older");
    write(await openForm(article, 34));
    expect((await within(article).findByRole("status")).textContent).toContain("Complaint 71 registered");
    expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]);
    expect(within(article).queryByRole("form")).toBeNull();
    expect(asked().slice(2)).toEqual([at(35), `POST ${REGISTER}`, at(35)]);
    press(article, "Older");                                      // what was typed is registered: nothing to ask
    await waitFor(() => expect(shown(article)[0]).toBe("Page 3"));
    expect(question).not.toHaveBeenCalled();
  });

  for (const button of ["Newer", "Older", "Read again", "Sync now"]) {
    it(`"${button}" asks first when something was typed, and "no" changes nothing`, async () => {
      three({ [`POST ${SYNC}`]: ok(synced()) });
      answers(false);
      render(<MyMailboxScopes />);
      const article = await openProposals();
      await waitFor(() => nav(article));
      press(article, "Older");
      await type(article, 34);
      const before = asked().length;
      press(article, button);
      expect(question.mock.calls).toEqual([["Change the page? What you typed for the complaint is lost."]]);
      expect(asked()).toHaveLength(before);
      expect(shown(article)).toEqual(["Page 2", true, true, [34, 33]]);
      expect(field(within(article).getByRole("form"), "Detail").value).toBe("typed");
      expect(within(article).queryByRole("status")).toBeNull();
      question.mockReturnValue(true);
      press(article, button);
      await waitFor(() => expect(shown(article)[0]).toBe(button === "Older" ? "Page 3" : "Page 1"));
      expect(within(article).queryByRole("form")).toBeNull();
    });
  }

  it("does not ask when nothing is typed any more", async () => {
    three();
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => nav(article));
    await type(article, 36);
    fireEvent.change(field(within(article).getByRole("form"), "Detail"), { target: { value: "" } });
    press(article, "Older");
    await waitFor(() => expect(shown(article)[0]).toBe("Page 2"));
    expect(question).not.toHaveBeenCalled();
  });

  it("new mail that pushes the proposal off the first page takes nothing that was typed", async () => {
    three({ [FIRST]: [{ status: 200, body: page(pageOf(36, 35), 35) }, { status: 200, body: page(pageOf(38, 37), 37) }] });
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => nav(article));
    await type(article, 36);
    press(article, "Read again");
    await waitFor(() => expect(ids(article)).toEqual([38, 37]));
    expect(field(within(article).getByRole("form"), "Detail").value).toBe("typed");
    expect(question).not.toHaveBeenCalled();                                          // still the first page
  });

  it("shows a refused page generically; \"Read again\" starts from the first one", async () => {
    three({ [at(35)]: refusal(404, "mailbox scope not found") });
    render(<MyMailboxScopes />);
    const article = await openProposals();
    await waitFor(() => nav(article));
    press(article, "Older");
    expect((await within(article).findByRole("alert")).textContent).toBe("Error 404: Not available.");
    expect(within(article).queryByRole("table")).toBeNull();
    press(article, "Read again");
    await waitFor(() => expect(shown(article)).toEqual(["Page 1", false, true, [36, 35]]));
  });
});

describe("registering a complaint from a proposal", () => {
  it("starts empty, sends the person's own words once, shows the new complaint's id and the proposals again",
    async () => {
      stub({ [`GET ${LIST}`]: [{ status: 200, body: page(MIXED) }, { status: 200, body: page([proposal(11, DECIDED)]) }],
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
