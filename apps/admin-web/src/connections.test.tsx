// The screens for technical connections (MVP-4 slice 14a; ADR 0012 (2), (3); R-160, for local AI models R-168): whose turn it is on the
// organisation's clock, the exact configuration and digest a person decides on, and what each action sends. Refusals
// are shown with the server's code; every request is on the screens' list; no action is offered that the state rules
// out.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { Connectors, moment, type Version, WaitingForMe } from "./Connections";
import { type Call, ok, posts, refusal, type Reply, session, stubApi, unlisted } from "./testApi";

const ADMIN = "/api/v1/admin/connectors/mail";
const MINE = "/api/v1/connections";
const DIGEST = "c".repeat(64);
const step = (position_id: number, extra: object = {}) => ({ position_id, limit_days: 3, started_at: null, due_at: null,
  ended_at: null, outcome: null, decided_by_id: null, as_deputy: null, ...extra });
const VERSION: Version = { id: 7, connector: "mail", version: 2, status: "proposed", state: "proposed", digest: DIGEST,
  configuration: { provider: "sim-mail", mode: "test", mailbox: "intake@fixture-org.example", scopes: ["mail-read"],
    egress_hosts: ["imap.fixture-mail.example"], secret_ref: "test-mail-secret" }, integration_mode: "test",
  proposed_by_id: 12, proposed_at: "2026-03-27T10:30:00Z", proposer_position_id: 3, approved_by_id: null,
  approved_at: null, approving_position_id: null, approved_as_deputy: null, use_by: null, confirmed_by_id: null,
  confirmed_at: null, activated_by_id: null, activated_at: null, ended_by_id: null, ended_at: null, end_reason: null,
  rejection_reason: null, time_zone: "Europe/Paris", steps: [
    step(2, { started_at: "2026-03-27T10:30:00Z", due_at: "2026-03-31T22:00:00Z" }), step(1)],
  turn_position_id: 2, paused_at: null, pause_reason: null, resumed: [] };
const APPROVED: Version = { ...VERSION, id: 6, version: 1, status: "approved", state: "approved", approved_by_id: 13,
  approved_at: "2026-03-27T11:00:00Z", approving_position_id: 2, approved_as_deputy: true,
  use_by: "2026-04-03T22:00:00Z", steps: [step(2, { started_at: "2026-03-27T10:30:00Z", due_at: "2026-03-31T22:00:00Z",
    ended_at: "2026-03-27T11:00:00Z", outcome: "approved", decided_by_id: 13, as_deputy: true }), step(1)] };
const NAMES = { positions: { "1": "Position T", "2": "Position B", "3": "Position C" },
  people: { "12": "Fixture Two", "13": "Fixture Three" } };
const OVERVIEW = { connector: "mail", latest_version: 2, approved_version: 1, versions: [APPROVED, VERSION],
  my_positions: [{ id: 3, title: "Position C" }], ...NAMES };
const WAITING = { decide: [], confirm: [], resume: [], in_force: [], ...NAMES };

const admin = (overview: object = {}, more: Record<string, Reply[]> = {}): Call[] =>
  stubApi({ [`GET ${ADMIN}`]: ok({ ...OVERVIEW, ...overview }), ...more });
const mine = (waiting: object = {}, more: Record<string, Reply[]> = {}): Call[] =>
  stubApi({ [`GET ${MINE}`]: ok({ ...WAITING, ...waiting }), ...more });
const card = async (version: number) => within(await screen.findByRole("article",
  { name: `mail version ${String(version)}` }));
const type = (e: HTMLElement, value: string) => fireEvent.change(e, { target: { value } });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
});

describe("the navigation", () => {
  const open = async (hints: object) => {
    const s = session(false);
    stubApi({ "GET /api/v1/auth/session": ok({ ...s, hints: { ...s.hints, ...hints } }) });
    render(<App />);
    await screen.findByText(/^Signed in as/);
    const nav = screen.queryByRole("navigation", { name: "Technical connections" });
    return nav ? within(nav).getAllByRole("button").map((b) => b.textContent) : null;
  };
  it("offers each screen to the person it is for", async () => {
    expect(await open({})).toBeNull();
    cleanup();
    expect(await open({ account_admin: true })).toEqual(["Connectors"]);
    cleanup();
    expect(await open({ connection_approver: true })).toEqual(["Waiting for me"]);
  });
});

describe("times", () => {
  it("are read on the version's own clock, summer time included", () => {
    expect(moment("2026-03-28T23:00:00Z", "Europe/Paris")).toMatch(/^Sun,? 29 Mar 2026, 00:00 \(Europe\/Paris\)$/);
    expect(moment("2026-03-31T22:00:00Z", "Europe/Paris")).toMatch(/^Wed,? 1 Apr 2026, 00:00 \(Europe\/Paris\)$/);
    expect(moment("2026-03-31T22:00:00Z", null)).toMatch(/^Tue,? 31 Mar 2026, 22:00 \(UTC\)$/);
  });
});

describe("connectors", () => {
  it("shows every version, newest first, with its route and who has the turn", async () => {
    const calls = admin();
    render(<Connectors />);
    const two = await card(2);
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label")))
      .toEqual(["mail version 2", "mail version 1"]);
    expect(two.getByText(DIGEST)).toBeTruthy();
    expect(two.getByText("intake@fixture-org.example")).toBeTruthy();
    const rows = within(two.getByRole("table", { name: "Route" })).getAllByRole("row").slice(1);
    expect(rows[0]?.textContent).toMatch(/^Position B3Wed,? 1 Apr 2026, 00:00 \(Europe\/Paris\)has the turn$/);
    expect(rows[1]?.textContent).toBe("Position T3–comes later");
    expect(two.queryAllByRole("button")).toEqual([]);
    const one = await card(1);
    expect(one.getByText(/^Approved by Fixture Three as deputy for Position B/)).toBeTruthy();
    expect(one.getByText(/^Lapses if it is not in use by Sat,? 4 Apr 2026, 00:00/)).toBeTruthy();
    expect(one.getAllByRole("button").map((b) => b.textContent)).toEqual(["Put into use", "Revoke"]);
    expect(posts(calls)).toEqual([]);
  });

  it("proposes the next version for a position of the person's own", async () => {
    const calls = admin({}, { [`POST ${ADMIN}/versions`]: ok(VERSION) });
    render(<Connectors />);
    const f = within(await screen.findByRole("form", { name: "Propose a connection" }));
    expect(f.getByText("Propose version 3")).toBeTruthy();
    type(f.getByLabelText("Hosts it may reach"), "b.fixture-mail.example, a.fixture-mail.example");
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    await screen.findByText(/^Proposed\. It goes up the reporting line/);
    expect(posts(calls).map((c) => c.body)).toEqual([{ position_id: 3, expected_version: 2, configuration: {
      ...VERSION.configuration, egress_hosts: ["b.fixture-mail.example", "a.fixture-mail.example"] } }]);
    expect(unlisted(calls)).toEqual([]);
  });

  it("asks for the read-only scope of the provider chosen, and says that Gmail is a fake", async () => {
    const calls = admin({ latest_version: 0, versions: [] }, { [`POST ${ADMIN}/versions`]: ok(VERSION) });
    render(<Connectors />);
    const f = within(await screen.findByRole("form", { name: "Propose a connection" }));
    const provider = f.getByLabelText<HTMLSelectElement>("Provider");
    expect([provider.value, [...provider.options].map((o) => o.value)]).toEqual(["sim-mail", ["sim-mail", "gmail"]]);
    type(provider, "gmail");
    expect(f.getByText(/^Mode test, read-only \(scope gmail\.readonly\)\. Gmail is a fake on this computer/)).toBeTruthy();
    type(f.getByLabelText("Mailbox"), "intake@fixture-org.example");
    type(f.getByLabelText("Hosts it may reach"), "gmail-api.fixture-mail.example");
    type(f.getByLabelText(/^Name of the secret/), "test-mail-secret");
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    await screen.findByText(/^Proposed\./);
    expect(posts(calls).map((c) => c.body)).toEqual([{ position_id: 3, expected_version: 0, configuration: {
      provider: "gmail", mode: "test", mailbox: "intake@fixture-org.example", scopes: ["gmail.readonly"],
      egress_hosts: ["gmail-api.fixture-mail.example"], secret_ref: "test-mail-secret" } }]);
    expect(unlisted(calls)).toEqual([]);
  });

  const LIVE = { provider: "gmail", mode: "live", mailbox: "live.box@example.com", scopes: ["gmail.readonly"],
    egress_hosts: ["gmail.googleapis.com", "oauth2.googleapis.com"], secret_ref: "gmail-test-secret" };
  const WORDS = "live test mailbox (invented messages only)";

  it("offers the live test mailbox only while the server says so, and sends exactly its two hosts", async () => {
    admin();
    render(<Connectors />);
    await screen.findByRole("form", { name: "Propose a connection" });
    expect(screen.queryByLabelText("Mode")).toBeNull();
    cleanup();
    const calls = admin({ live_offered: true }, { [`POST ${ADMIN}/versions`]: ok(VERSION) });
    render(<Connectors />);
    const f = within(await screen.findByRole("form", { name: "Propose a connection" }));
    const mode = f.getByLabelText<HTMLSelectElement>("Mode");
    expect([mode.value, [...mode.options].map((o) => o.textContent)]).toEqual(["test", ["test", WORDS]]);
    type(mode, "live");
    expect(f.getByLabelText<HTMLInputElement>("Mailbox").value).toBe("");     // the fixture address does not go with it
    expect([f.queryByLabelText("Provider"), f.queryByLabelText("Hosts it may reach")]).toEqual([null, null]);
    expect(f.getByText("Provider gmail. Hosts it may reach: gmail.googleapis.com, oauth2.googleapis.com.")).toBeTruthy();
    expect(f.getByText(/The server accepts no other address than the one it was started with\./)).toBeTruthy();
    type(f.getByLabelText("Mailbox"), LIVE.mailbox);
    type(f.getByLabelText(/^Name of the secret/), LIVE.secret_ref);
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    await screen.findByText(/^Proposed\./);
    expect(posts(calls).map((c) => c.body)).toEqual([{ position_id: 3, expected_version: 2, configuration: LIVE }]);
    expect(unlisted(calls)).toEqual([]);
  });

  it("names the live mode in words, and starts from the last live version only while live is offered", async () => {
    const version = { ...VERSION, configuration: LIVE, integration_mode: "live" };
    admin({ versions: [version], live_offered: true });
    render(<Connectors />);
    expect((await card(2)).getByText(WORDS)).toBeTruthy();
    expect((await card(2)).getByText(new RegExp(`^Mode: ${WORDS.replace(/[()]/g, "\\$&")}\\. Digest:$`))).toBeTruthy();
    const f = within(screen.getByRole("form", { name: "Propose a connection" }));
    expect(["Mode", "Mailbox"].map((l) => f.getByLabelText<HTMLInputElement>(l).value)).toEqual(["live", LIVE.mailbox]);
    cleanup();
    admin({ versions: [version], live_offered: false });
    render(<Connectors />);
    const g = within(await screen.findByRole("form", { name: "Propose a connection" }));
    expect(["Provider", "Mailbox", "Hosts it may reach"].map((l) => g.getByLabelText<HTMLInputElement>(l).value))
      .toEqual(["sim-mail", "", ""]);
  });

  it("shows a refusal of the live address with the server's words", async () => {
    admin({ live_offered: true }, { [`POST ${ADMIN}/versions`]: refusal(422, "the mailbox is not the one", "x") });
    render(<Connectors />);
    const f = within(await screen.findByRole("form", { name: "Propose a connection" }));
    type(f.getByLabelText("Mode"), "live");
    type(f.getByLabelText("Mailbox"), "other.box@example.com");
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    expect((await screen.findByRole("alert")).textContent).toContain("the mailbox is not the one");
  });

  it("offers no form without a position that may propose", async () => {
    admin({ my_positions: [] });
    render(<Connectors />);
    expect(await screen.findByText(/^You cannot propose a connection/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Propose a connection" })).toBeNull();
  });

  it("puts an approved version into use by its digest, and shows a refusal with its code", async () => {
    const calls = admin({}, { [`POST ${ADMIN}/versions/1/activate`]: refusal(409, "the approval has lapsed", "lapsed"),
      [`POST ${ADMIN}/versions/1/revoke`]: ok(APPROVED) });
    render(<Connectors />);
    fireEvent.click((await card(1)).getByRole("button", { name: "Put into use" }));
    expect((await screen.findByRole("alert")).textContent)
      .toBe("Refused by the server (lapsed, 409): the approval has lapsed");
    fireEvent.click((await card(1)).getByRole("button", { name: "Revoke" }));
    await screen.findByText("Revoke: accepted by the server for mail version 1.");
    expect(posts(calls).map((c) => c.body)).toEqual([{ digest: DIGEST }, {}]);
    expect(unlisted(calls)).toEqual([]);
  });

  it.each([["proposed", []], ["approved", ["Put into use", "Revoke"]], ["active", ["Revoke"]], ["paused", ["Revoke"]],
    ["old_rule", []], ["lapsed", []], ["void", []], ["rejected", []], ["revoked", []], ["superseded", []]])(
    "offers for %s only what the state allows", async (state, buttons) => {
      admin({ versions: [{ ...APPROVED, state }] });
      render(<Connectors />);
      expect((await card(1)).queryAllByRole("button").map((b) => b.textContent)).toEqual(buttons);
    });
});

describe("local AI models", () => {
  const MODEL_ADMIN = "/api/v1/admin/connectors/model";
  const model = (name: string, letter: string, max_data_class = "internal") =>
    ({ name, digest: `sha256:${letter.repeat(64)}`, max_data_class });
  const ONE = model("fixture-model:1b", "a");
  const TWO = model("fixture-other:2b", "b", "public");
  const MODELS: Version = { ...VERSION, connector: "model", version: 1, configuration: { provider: "ollama-local",
    mode: "test", endpoint: "http://127.0.0.1:11439", models: [ONE, TWO] } };
  const open = async (overview: object = {}, more: Record<string, Reply[]> = {}): Promise<Call[]> => {
    const calls = admin({}, { [`GET ${MODEL_ADMIN}`]: ok({ ...OVERVIEW, connector: "model", latest_version: 1,
      approved_version: null, versions: [MODELS], ...overview }), ...more });
    render(<Connectors />);
    await card(2);
    type(screen.getByLabelText("Kind of connection"), "model");
    await screen.findByText(/^Local models only\. No model may be used without an approval in use\./);
    return calls;
  };
  const shown = async () => within(await screen.findByRole("article", { name: "model version 1" }));
  const rows = (c: ReturnType<typeof within>) => within(c.getByRole("table", { name: "Models" })).getAllByRole("row")
    .slice(1).map((r) => [...r.children].map((d) => d.textContent));
  const form = async () => within(await screen.findByRole("form", { name: "Propose a connection" }));
  const fill = (f: ReturnType<typeof within>, n: number, m: typeof ONE) => {
    const g = within(f.getByRole("group", { name: `Model ${String(n)}` }));
    type(g.getByLabelText("Exact name"), m.name);
    type(g.getByLabelText(/^Digest/), m.digest);
    type(g.getByLabelText("Most sensitive data it may be given"), m.max_data_class);
  };

  it("are a list of their own that shows every model with its whole digest and data limit", async () => {
    const calls = await open();
    const c = await shown();
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(c.getByText("http://127.0.0.1:11439")).toBeTruthy();
    expect(rows(c)).toEqual([ONE, TWO].map((m) => [m.name, m.digest, m.max_data_class]));
    expect(c.queryByText("Mailbox")).toBeNull();
    type(screen.getByLabelText("Kind of connection"), "mail");
    expect((await card(2)).getByText("intake@fixture-org.example")).toBeTruthy();
    expect(screen.queryByRole("article", { name: "model version 1" })).toBeNull();
    expect([posts(calls), unlisted(calls)]).toEqual([[], []]);
  });

  it("are proposed with exactly the fields typed, nothing filled in for the person", async () => {
    const calls = await open({ latest_version: 0, versions: [] }, { [`POST ${MODEL_ADMIN}/versions`]: ok(MODELS) });
    const f = await form();
    expect(f.getByText(/^Mode test, local models on this computer only\./)).toBeTruthy();
    expect(f.getByLabelText<HTMLInputElement>("Address on this computer").value).toBe("");
    expect(f.getByLabelText<HTMLSelectElement>("Most sensitive data it may be given").value).toBe("public");
    type(f.getByLabelText("Address on this computer"), "http://127.0.0.1:11439");
    fill(f, 1, ONE);
    fireEvent.click(f.getByRole("button", { name: "Add another model" }));
    fill(f, 2, model("fixture-mistake:3b", "c"));
    fireEvent.click(f.getByRole("button", { name: "Add another model" }));
    fill(f, 3, TWO);
    fireEvent.click(f.getByRole("button", { name: "Remove model 2" }));
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    await screen.findByText(/^Proposed\. It goes up the reporting line/);
    expect(posts(calls).map((c) => [c.path, c.body])).toEqual([[`${MODEL_ADMIN}/versions`, { position_id: 3,
      expected_version: 0, configuration: MODELS.configuration }]]);
    expect(unlisted(calls)).toEqual([]);
  });

  it("start from the last version, one to eight of them, and a refusal keeps what was typed", async () => {
    await open({}, { [`POST ${MODEL_ADMIN}/versions`]: refusal(422, "each model may be given once") });
    const f = await form();
    expect(f.getAllByRole("group").map((g) => within(g).getByLabelText<HTMLInputElement>("Exact name").value))
      .toEqual([ONE.name, TWO.name]);
    for (let n = 3; n <= 8; n += 1) fireEvent.click(f.getByRole("button", { name: "Add another model" }));
    expect(f.getAllByRole("group")).toHaveLength(8);
    expect(f.queryByRole("button", { name: "Add another model" })).toBeNull();
    for (let n = 8; n >= 2; n -= 1) fireEvent.click(f.getByRole("button", { name: `Remove model ${String(n)}` }));
    expect(f.queryByRole("button", { name: /^Remove/ })).toBeNull();
    fireEvent.click(f.getByRole("button", { name: "Propose" }));
    expect((await screen.findByRole("alert")).textContent).toContain("each model may be given once");
    expect((await form()).getByLabelText<HTMLInputElement>("Exact name").value).toBe(ONE.name);
  });

  it("are put into use and revoked on their own route, and a pause says what it means", async () => {
    const calls = await open({ versions: [{ ...MODELS, status: "approved", state: "approved" }] },
      { [`POST ${MODEL_ADMIN}/versions/1/activate`]: ok(MODELS), [`POST ${MODEL_ADMIN}/versions/1/revoke`]: ok(MODELS) });
    fireEvent.click((await shown()).getByRole("button", { name: "Put into use" }));
    await screen.findByText("Put into use: accepted by the server for model version 1.");
    fireEvent.click((await shown()).getByRole("button", { name: "Revoke" }));
    await screen.findByText("Revoke: accepted by the server for model version 1.");
    expect(posts(calls).map((c) => c.path)).toEqual(["activate", "revoke"].map((a) => `${MODEL_ADMIN}/versions/1/${a}`));
    expect(unlisted(calls)).toEqual([]);
    cleanup();
    await open({ versions: [{ ...MODELS, state: "paused" }] });
    expect((await shown()).getByRole("heading").textContent).toContain("paused: no model may be used");
  });

  it("are shown in full to the person who approves them", async () => {
    const path = `${MINE}/model/versions/1/approve`;
    const calls = mine({ decide: [MODELS] }, { [`POST ${path}`]: ok(MODELS) });
    render(<WaitingForMe />);
    const c = await shown();
    expect(rows(c)).toEqual([ONE, TWO].map((m) => [m.name, m.digest, m.max_data_class]));
    fireEvent.click(c.getByRole("button", { name: "Approve" }));
    await screen.findByText("Approve: accepted by the server for model version 1.");
    expect(posts(calls).map((p) => [p.path, p.body])).toEqual([[path, { digest: DIGEST }]]);
  });
});

describe("waiting for me", () => {
  it("says when nothing waits", async () => {
    mine();
    render(<WaitingForMe />);
    expect(await screen.findByText("Nothing is waiting for you.")).toBeTruthy();
  });

  it("approves or rejects exactly the digest shown, a rejection only with a reason", async () => {
    const path = `${MINE}/mail/versions/2`;
    const calls = mine({ decide: [VERSION] }, { [`POST ${path}/approve`]: refusal(403, "a turn has passed",
      "not_your_turn"), [`POST ${path}/reject`]: ok(VERSION) });
    render(<WaitingForMe />);
    const two = await card(2);
    const approve = within(two.getByRole("form", { name: "Approve version 2" }));
    expect(approve.getByText(DIGEST)).toBeTruthy();
    fireEvent.click(approve.getByRole("button", { name: "Approve" }));
    expect((await screen.findByRole("alert")).textContent)
      .toBe("Refused by the server (not_your_turn, 403): a turn has passed");
    const reject = within((await card(2)).getByRole("form", { name: "Reject version 2" }));
    const send = reject.getByRole("button", { name: "Reject" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    type(reject.getByLabelText("Reason"), "Another host, please (fixture)");
    fireEvent.click(send);
    await waitFor(() => expect(posts(calls)).toHaveLength(2));
    expect(posts(calls).map((c) => [c.path, c.body])).toEqual([[`${path}/approve`, { digest: DIGEST }],
      [`${path}/reject`, { digest: DIGEST, reason: "Another host, please (fixture)" }]]);
    expect(unlisted(calls)).toEqual([]);
  });

  it("warns before a deputy's term ends and confirms the approval", async () => {
    const calls = mine({ confirm: [{ ...APPROVED, state: "active", term_ends_at: "2026-04-09T22:00:00Z" }] },
      { [`POST ${MINE}/mail/versions/1/confirm`]: ok(APPROVED) });
    render(<WaitingForMe />);
    const f = within((await card(1)).getByRole("form", { name: "Confirm version 1" }));
    expect(f.getByText(/^Your deputy approved this\. It pauses when the deputy's term ends, Fri,? 10 Apr 2026, 00:00/))
      .toBeTruthy();
    fireEvent.click(f.getByRole("button", { name: "Confirm" }));
    await screen.findByText("Confirm: accepted by the server for mail version 1.");
    expect(posts(calls).map((c) => c.body)).toEqual([{ digest: DIGEST }]);
  });

  it("approves a paused connection again and revokes one in force", async () => {
    const calls = mine({ resume: [{ ...APPROVED, state: "paused", paused_at: "2026-03-29T09:00:00Z",
      pause_reason: "account_inactive" }], in_force: [{ ...APPROVED, id: 5, version: 3, state: "active" }] },
    { [`POST ${MINE}/mail/versions/1/resume`]: ok(APPROVED), [`POST ${MINE}/mail/versions/3/revoke`]: ok(APPROVED) });
    render(<WaitingForMe />);
    const one = await card(1);
    expect(one.getByText(/^Paused since Sun,? 29 Mar 2026, 11:00 \(Europe\/Paris\): account inactive\.$/)).toBeTruthy();
    fireEvent.click(one.getByRole("button", { name: "Approve again" }));
    await screen.findByText("Approve again: accepted by the server for mail version 1.");
    const three = await card(3);
    expect(three.getAllByRole("button").map((b) => b.textContent)).toEqual(["Revoke"]);
    fireEvent.click(three.getByRole("button", { name: "Revoke" }));
    await screen.findByText("Revoke: accepted by the server for mail version 3.");
    expect(posts(calls).map((c) => c.body)).toEqual([{ digest: DIGEST }, {}]);
    expect(unlisted(calls)).toEqual([]);
  });
});
