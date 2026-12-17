// The message drafts screen (MVP-4 slice 12; ADR 0011 (m); R-138 A, R-123, R-152): the exact message and the full digest
// are shown; approving or discarding sends exactly that digest with its version and nothing else; a decided draft
// offers nothing; every refusal shown is the server's; no request outside the screens' list (testApi.ts) is made.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { Drafts } from "./Drafts";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";

const PATH = "/api/v1/message-drafts";
const D1 = "1".repeat(56) + "89abcdef";
const D2 = "2".repeat(56) + "89abcdef";
const D3 = "3".repeat(56) + "89abcdef";
const SHA = "a".repeat(64);
const BODY = "Dear customer,\n\n  the part leaves on Friday <b>not bold</b>.\n\tRegards\n";

const draft = (over: object = {}) => ({ id: 4, version: 2, status: "draft", from: "person@fixture-org.example",
  recipients: ["buyer@customer.example", "copy@customer.example"], subject: "Late delivery", body: BODY,
  attachments: [SHA], in_reply_to: "b".repeat(64), sender_id: 9, digest: D2, decided_by_id: null, decided_at: null,
  created_at: "2026-12-01T09:00:00+00:00", updated_at: "2026-12-01T09:05:00+00:00", integration_mode: "simulated",
  complaint_id: 7, outbox: null, ...over });
const APPROVED = draft({ version: 3, status: "approved", digest: D3, decided_by_id: 9,
  decided_at: "2026-12-01T09:10:00+00:00", outbox: { id: 1, status: "pending", draft_version: 2, digest: D2,
    sender_mode: null, external_message_id: null, delivered_at: null } });
const action = (id: number, name: string, confirmed: string | null, digest: string, agent: number | null) => ({ id,
  draft_id: 4, action: name, expected_version: id - 1, version: id, actor_kind: agent === null ? "person" : "agent",
  person_id: 9, agent_id: agent, confirmed_digest: confirmed, digest, content: {}, at: "2026-12-01T09:00:00+00:00" });
const HISTORY = [action(1, "create", null, D1, 3), action(2, "revise", D1, D2, null)];

let calls: Call[] = [];
function stub(replies: Record<string, Reply[]>) {
  calls = stubApi({ [`GET ${PATH}`]: ok([draft()]), [`GET ${PATH}/4`]: ok(draft()),
    [`GET ${PATH}/4/actions`]: ok(HISTORY), ...replies });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(unlisted(calls)).toEqual([]);
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

async function openDraft() {
  render(<Drafts />);
  fireEvent.click(await screen.findByRole("button", { name: "Open message draft 4" }));
  const article = await screen.findByRole("article", { name: "Message draft 4" });
  await within(article).findByLabelText("Digest");
  return article;
}
const press = (article: HTMLElement, verb: "Approve" | "Discard") => fireEvent.click(
  within(within(article).getByRole("form", { name: `${verb} message draft 4` }))
    .getByRole("button", { name: `${verb} this digest` }));

describe("reviewing a draft", () => {
  it("shows the exact message, its full digest wherever a digest is shown, and who wrote each version", async () => {
    stub({});
    const article = await openDraft();
    expect(within(article).getByLabelText("Body").textContent).toBe(BODY);
    const message = article.querySelector("dl[aria-label='Message']") as HTMLElement;
    for (const value of ["person@fixture-org.example", "buyer@customer.example, copy@customer.example",
      "Late delivery", "b".repeat(64)]) {
      expect(within(message).getByText(value).tagName).toBe("DD");
    }
    expect(within(message).getByRole("list", { name: "Attachments" }).textContent).toBe(SHA);
    expect(within(article).getByLabelText("Digest").textContent).toBe(D2);
    expect(screen.getByLabelText("Digest of message draft 4").textContent).toBe(D2);
    expect(within(article).getByText("simulated").tagName).toBe("DD");
    expect(within(article).getByText("not queued").tagName).toBe("DD");
    const rows = within(within(article).getByRole("table", { name: "Draft history" })).getAllByRole("row");
    expect(rows.slice(1).map((r) => [...r.querySelectorAll("td")].map((c) => c.textContent))).toEqual([
      ["1", "create", "agent 3 of person 9", "2026-12-01T09:00:00+00:00", "—", D1],
      ["2", "revise", "person 9", "2026-12-01T09:00:00+00:00", D1, D2]]);
    expect(posts(calls)).toEqual([]);                                     // opening a draft writes nothing
  });

  for (const verb of ["Approve", "Discard"] as const) {
    const path = `${PATH}/4/${verb.toLowerCase()}`;
    it(`${verb.toLowerCase()} sends exactly the digest and version shown, then loads the draft and the list again`,
      async () => {
        const after = verb === "Approve" ? APPROVED : draft({ version: 3, status: "discarded", digest: D3 });
        stub({ [`GET ${PATH}/4`]: [{ status: 200, body: draft() }, { status: 200, body: after }],
          [`POST ${path}`]: ok(after) });
        const article = await openDraft();
        const form = within(article).getByRole("form", { name: `${verb} message draft 4` });
        expect(within(form).getByLabelText(`Digest to confirm (${verb} message draft 4)`).textContent).toBe(D2);
        press(article, verb);
        expect((await within(article).findByRole("status")).textContent)
          .toBe(`${verb} message draft 4: accepted by the server for version 2 with digest ${D2}.`);
        expect(posts(calls)).toEqual([{ method: "POST", path, body: { expected_version: 2, digest: D2 },
          csrf: null }]);
        await waitFor(() => expect(within(article).queryByRole("form")).toBeNull());   // decided: final
        expect(calls.filter((c) => c.path === PATH)).toHaveLength(2);
        expect(calls.filter((c) => c.path === `${PATH}/4`)).toHaveLength(2);
        if (verb === "Approve") {
          expect(within(article).getByLabelText("Digest of the queued message").textContent).toBe(D2);
        }
      });
  }

  it("says so when the person has no draft", async () => {
    stub({ [`GET ${PATH}`]: ok([]) });
    render(<Drafts />);
    expect(await screen.findByText("No message draft of yours.")).toBeTruthy();
  });
});

describe("refusals of the server", () => {
  for (const [reason, detail] of [["digest_mismatch", "the draft has changed since it was read"],
    ["stale_version", "the expected version is not the draft's version"],
    ["wrong_state", "the draft is approved: nothing more can be done with it"]] as const) {
    it(`shows ${reason} as refused with its code and loads nothing again`, async () => {
      stub({ [`POST ${PATH}/4/approve`]: refusal(409, detail, reason) });
      const article = await openDraft();
      press(article, "Approve");
      expect((await within(article).findByRole("alert")).textContent)
        .toBe(`Refused by the server (${reason}, 409): ${detail}`);
      expect(within(article).queryByRole("status")).toBeNull();
      expect(calls.filter((c) => c.path === `${PATH}/4`)).toHaveLength(1);
      expect(within(article).getByLabelText("Digest").textContent).toBe(D2);
    });
  }

  it("\"Read again\" loads the changed draft, and only then is its new digest confirmed", async () => {
    const changed = draft({ version: 3, digest: D3, recipients: ["other@customer.example"] });
    stub({ [`GET ${PATH}/4`]: [{ status: 200, body: draft() }, { status: 200, body: changed }],
      [`POST ${PATH}/4/approve`]: [...refusal(409, "the draft has changed since it was read", "digest_mismatch"),
        ...refusal(409, "the draft has changed since it was read", "digest_mismatch"),
        { status: 200, body: APPROVED }] });
    const article = await openDraft();
    press(article, "Approve");
    await within(article).findByRole("alert");
    press(article, "Approve");                                            // not read again: the same digest is sent
    await waitFor(() => expect(posts(calls)).toHaveLength(2));
    await within(article).findByRole("alert");
    expect(calls.filter((c) => c.path === `${PATH}/4`)).toHaveLength(1);
    fireEvent.click(within(article).getByRole("button", { name: "Read again" }));
    await waitFor(() => expect(within(article).getByLabelText("Digest").textContent).toBe(D3));
    expect(within(article).getByText("other@customer.example").tagName).toBe("DD");
    press(article, "Approve");
    await waitFor(() => expect(posts(calls)).toHaveLength(3));
    expect(posts(calls).map((c) => c.body)).toEqual([{ expected_version: 2, digest: D2 },
      { expected_version: 2, digest: D2 }, { expected_version: 3, digest: D3 }]);
  });

  for (const [label, reply, shown] of [
    ["a 422 with the server's words", refusal(422, "the draft holds evidence you can no longer read"),
      "Error 422: the draft holds evidence you can no longer read"],
    ["a 403 without a code generically (R-72)", refusal(403, "only the signed-in person"),
      "Error 403: Not available."],
    ["a 404 generically (R-44, R-72)", refusal(404, "draft not found"), "Error 404: Not available."]] as const) {
    it(`shows ${label}`, async () => {
      stub({ [`POST ${PATH}/4/discard`]: [...reply] });
      const article = await openDraft();
      press(article, "Discard");
      expect((await within(article).findByRole("alert")).textContent).toBe(shown);
    });
  }
});

describe("in the shell", () => {
  it("is offered to a person with no hints; a stale step-up opens one dialog and the same request is sent once more",
    async () => {
      stub({ "GET /api/v1/auth/session": ok(session(false)), [`GET ${PATH}/4`]: [{ status: 200, body: draft() },
        { status: 200, body: APPROVED }], [`POST ${PATH}/4/approve`]: [STALE, { status: 200, body: APPROVED }],
      "POST /api/v1/auth/step-up": ok({ step_up_fresh: true }) });
      render(<App />);
      fireEvent.click(within(await screen.findByRole("navigation", { name: "Complaints and messages" }))
        .getByRole("button", { name: "Message drafts" }));
      fireEvent.click(await screen.findByRole("button", { name: "Open message draft 4" }));
      const article = await screen.findByRole("article", { name: "Message draft 4" });
      await within(article).findByLabelText("Digest");
      press(article, "Approve");
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
      fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
      await within(article).findByRole("status");
      expect(screen.queryByRole("dialog")).toBeNull();
      const sent = { method: "POST", path: `${PATH}/4/approve`, body: { expected_version: 2, digest: D2 },
        csrf: "token-from-the-session" };
      expect(posts(calls).filter((c) => c.path !== "/api/v1/auth/step-up")).toEqual([sent, sent]);
    });
});
