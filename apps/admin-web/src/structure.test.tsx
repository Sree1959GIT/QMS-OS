// The structure screens (MVP-4 slice 13b; ADR 0012 (1), OC-2 A, OC-5 A; R-154, R-158): the indented list, one position
// with its history, the change form, the review with the full digest, and the limits. Refusals are shown with the server's
// code; nobody who may not propose or decide is offered it; every request is on the screens' list.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { Structure } from "./Structure";
import { fieldLines, StructureChanges } from "./StructureChanges";
import { StructureLimits } from "./StructureLimits";
import { type Call, ok, posts, refusal, type Reply, session, STALE, stubApi, unlisted } from "./testApi";

const BASE = "/api/v1/org/structure";
const DIGEST = "a".repeat(64);
const position = (id: number, title: string, above: number | null, depth: number, holder: string | null) => ({ id, title,
  department: null, department_id: null, above_id: above, depth, topmost: above === null, step_limit_days: null,
  vacant: holder === null, holding_open: holder !== null, holder: holder === null ? null : { id: id + 10, name: holder }, deputies: [], powers: [] });
const POSITIONS = [position(1, "Position T", null, 0, "Fixture One"),
  { ...position(2, "Position B", 1, 1, "Fixture Two"), powers: ["approve technical_connection"], step_limit_days: 4,
    deputies: [{ id: 15, name: "Fixture Five", ends_at: "2026-03-11T00:00:00Z" }] },
  position(3, "Position C", 2, 2, null)];
const OVERVIEW = { version: 5, all: true, may_propose: true, may_decide: false, positions: POSITIONS, limits: null,
  suggested: { step_limit_days: 3, use_limit_days: 7 }, holidays: [{ day: "2026-03-10", name: "Fixture day" }] };
const term = (id: number, extra: object, state = "current") => ({ id, starts_at: "2026-03-01T00:00:00Z",
  ends_at: state === "ended" ? "2026-03-02T00:00:00Z" : null, state, ...extra });
const DETAIL = { id: 2, title: "Position B", topmost: false, step_limit_days: 4, created_at: "2026-03-01T00:00:00Z",
  closed_at: null, lines: [term(1, { above_id: 9, title: null }, "ended"), term(2, { above_id: 1, title: "Position T" })],
  holders: [term(1, { person_id: 11, name: "Fixture Old" }, "ended"), term(2, { person_id: 12, name: "Fixture Two" })],
  deputies: [term(7, { person_id: 15, name: "Fixture Five" })],
  powers: [term(4, { action: "approve", kind: "technical_connection" })] };
const CHANGE = { id: 6, kind: "add_holder", fields: { position_id: 3, person_id: 12, starts_on: null, ends_on: null,
  replaces_current: false }, digest: DIGEST, base_version: 5, status: "proposed", proposed_by_id: 9,
  proposed_at: "2026-03-02T00:00:00Z", decided_by_id: null, decided_at: null, reason: null, position_id: 3 };
const CHANGES = { version: 5, changes: [CHANGE], people: { "9": "Fixture Admin", "12": "Fixture Two",
  "15": "Fixture Five" }, departments: { "4": "Quality (fixture)" }, positions: { "1": "Position T", "2": "Position B",
  "3": "Position C" }, deputies: { "7": 15 } };
const PEOPLE = [{ id: 12, name: "Fixture Two", active: true, role: "AUDITEE" },
  { id: 13, name: "Fixture Gone", active: false, role: "MD" }, { id: 14, name: "Fixture Left", active: false, role: "VIEWER" },
  { id: 15, name: "Fixture Five", active: false, role: "AUDITEE" }];
const DEPARTMENTS = [{ id: 4, name: "Quality (fixture)", active: true, head_user_id: 15 },
  { id: 5, name: "Sales (fixture)", active: false, head_user_id: 12 },
  { id: 6, name: "Old (fixture)", active: false, head_user_id: null }];

function api(overview: object = {}, more: Record<string, Reply[]> = {}): Call[] {
  return stubApi({ [`GET ${BASE}`]: ok({ ...OVERVIEW, ...overview }), [`GET ${BASE}/changes`]: ok(CHANGES),
    [`GET ${BASE}/positions/2`]: ok(DETAIL), "GET /api/v1/org/people": ok(PEOPLE),
    "GET /api/v1/org/departments": ok(DEPARTMENTS), ...more });
}
const type = (e: HTMLElement, value: string) => fireEvent.change(e, { target: { value } });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
});

describe("the structure", () => {
  it("is an indented list with holders, deputies, powers and what is vacant", async () => {
    const calls = api();
    render(<Structure />);
    const top = await screen.findByRole("listitem", { name: "Position T" });
    const b = within(top).getByRole("listitem", { name: "Position B" });
    expect(b.textContent).toContain("held by Fixture Two");
    expect(b.textContent).toContain("deputy Fixture Five until 2026-03-11T00:00:00Z");
    expect(b.textContent).toContain("may approve technical connection");
    expect(b.textContent).toContain("own time limit 4 working days");
    expect(within(b).getByRole("listitem", { name: "Position C" }).textContent).toContain("vacant");
    expect(screen.getByText("Vacant: Position C.")).toBeTruthy();
    expect(unlisted(calls)).toEqual([]);
  });

  it("shows a position's history and ends a current holding or power at once", async () => {
    const calls = api({}, { [`POST ${BASE}/holdings/2/end`]: ok(DETAIL), [`POST ${BASE}/powers/4/end`]: ok(DETAIL) });
    render(<Structure />);
    fireEvent.click(await screen.findByRole("button", { name: "Open position Position B" }));
    const view = await screen.findByRole("article", { name: "Position" });
    const holders = await within(view).findByRole("table", { name: "Holders" });
    expect(within(holders).getAllByRole("row")).toHaveLength(3);
    expect(within(holders).queryByRole("button", { name: /Fixture Old/ })).toBeNull();
    expect(within(view).getByText("position 9, not in your line")).toBeTruthy();
    fireEvent.click(within(holders).getByRole("button", { name: "End the holding of Fixture Two now" }));
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    const button = within(view).getByRole("button", { name: "End the power to approve technical connection now" });
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(button);
    await waitFor(() => expect(posts(calls).map((c) => c.path)).toEqual([`${BASE}/holdings/2/end`,
      `${BASE}/powers/4/end`]));
    expect(unlisted(calls)).toEqual([]);
  });

  it("offers no ending to a holder or for the topmost position, and says when only one's own line is shown", async () => {
    api({ all: false, may_propose: false });
    const first = render(<Structure />);
    fireEvent.click(await screen.findByRole("button", { name: "Open position Position B" }));
    await screen.findByRole("table", { name: "Holders" });
    expect(screen.queryByRole("button", { name: /^End / })).toBeNull();
    expect(screen.getByText(/You see your own line only/)).toBeTruthy();
    first.unmount();
    api({}, { [`GET ${BASE}/positions/2`]: ok({ ...DETAIL, topmost: true }) });
    render(<Structure />);
    fireEvent.click(await screen.findByRole("button", { name: "Open position Position B" }));
    expect(await screen.findByText(/changed only by the operator/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^End / })).toBeNull();
  });

  it("says when there is no structure", async () => {
    api({ version: 0, positions: [] });
    render(<Structure />);
    expect(await screen.findByText(/No structure yet/)).toBeTruthy();
  });
});

describe("proposing a change", () => {
  async function form(kind: string, more: Record<string, Reply[]> = {}) {
    const calls = api({}, { [`POST ${BASE}/changes`]: ok(CHANGE), ...more });
    render(<StructureChanges />);
    const f = within(await screen.findByRole("form", { name: "Propose a change" }));
    await f.findByRole("option", { name: "Give a position a holder" });
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/org/departments")).toBe(true));
    type(f.getByLabelText("Change"), kind);
    const send = async () => {
      fireEvent.click(f.getByRole("button", { name: "Propose" }));
      await waitFor(() => expect(posts(calls)).toHaveLength(1));
      expect(unlisted(calls)).toEqual([]);
      return posts(calls)[0]?.body;
    };
    return { f, send, calls };
  }

  it("gives a position a new holder in place of the current one", async () => {
    const { f, send } = await form("add_holder");
    expect(f.queryByRole("option", { name: "Position T" })).toBeNull();        // the topmost is the operator's
    type(f.getByLabelText("Position"), "2");
    await f.findByRole("option", { name: "Fixture Two" });
    expect(f.queryByRole("option", { name: "Fixture Gone" })).toBeNull();
    type(f.getByLabelText("Person"), "12");
    type(f.getByLabelText("First day (empty: when approved)"), "2026-04-01");
    fireEvent.click(f.getByLabelText("Replace Fixture Two when this is approved"));
    expect(await send()).toEqual({ kind: "add_holder", fields: { position_id: 2, person_id: 12, starts_on: null,
      ends_on: null, replaces_current: true } });
    expect((await screen.findByRole("status")).textContent).toContain("Proposed: Give a position a holder.");
  });

  it("offers to replace a holder who was deactivated, and nobody on an empty position", async () => {
    api({ positions: [...POSITIONS, { ...position(4, "Position D", 1, 1, null), holding_open: true }] });
    render(<StructureChanges />);
    const f = within(await screen.findByRole("form", { name: "Propose a change" }));
    type(f.getByLabelText("Position"), "3");
    expect(f.queryByRole("checkbox")).toBeNull();
    type(f.getByLabelText("Position"), "4");
    expect(f.getByLabelText("Replace the deactivated holder when this is approved")).toBeTruthy();
  });

  it("adds a deputy between two days", async () => {
    const { f, send } = await form("add_deputy");
    type(f.getByLabelText("Position"), "3");
    await f.findByRole("option", { name: "Fixture Two" });
    type(f.getByLabelText("Person"), "12");
    type(f.getByLabelText("First day (empty: when approved)"), "2026-04-01");
    type(f.getByLabelText("Last day"), "2026-04-05");
    expect(await send()).toEqual({ kind: "add_deputy", fields: { position_id: 3, person_id: 12, starts_on: "2026-04-01",
      ends_on: "2026-04-05" } });
  });

  it("ends a deputy's term", async () => {
    const { f, send } = await form("end_deputy");
    type(f.getByLabelText("Position"), "2");
    await f.findByRole("option", { name: /^Fixture Five, until/ });
    type(f.getByLabelText("Deputy"), "7");
    expect(await send()).toEqual({ kind: "end_deputy", fields: { position_id: 2, deputy_id: 7 } });
  });

  it("adds, changes, moves and closes a position, and gives it a power", async () => {
    let { f, send } = await form("add_position");
    expect((f.getByRole("button", { name: "Propose" }) as HTMLButtonElement).disabled).toBe(true);
    type(f.getByLabelText("Reports to"), "1");
    type(f.getByLabelText("Title"), "Position N");
    type(f.getByLabelText(/^Own time limit/), "5");
    expect(await send()).toEqual({ kind: "add_position", fields: { title: "Position N", department_id: null,
      above_id: 1, step_limit_days: 5 } });
    cleanup();
    ({ f, send } = await form("update_position"));
    type(f.getByLabelText("Position"), "2");
    await f.findByRole("option", { name: "Quality (fixture)" });
    type(f.getByLabelText("Department"), "4");
    type(f.getByLabelText(/^Own time limit/), "");
    expect(await send()).toEqual({ kind: "update_position", fields: { position_id: 2, title: "Position B",
      department_id: 4, step_limit_days: null } });
    cleanup();
    ({ f, send } = await form("move_position"));
    type(f.getByLabelText("Position"), "3");
    type(f.getByLabelText("Reports to"), "1");
    expect(await send()).toEqual({ kind: "move_position", fields: { position_id: 3, above_id: 1 } });
    cleanup();
    ({ f, send } = await form("close_position"));
    type(f.getByLabelText("Position"), "3");
    expect(await send()).toEqual({ kind: "close_position", fields: { position_id: 3 } });
    cleanup();
    ({ f, send } = await form("add_power"));
    type(f.getByLabelText("Position"), "3");
    type(f.getByLabelText("May"), "propose");
    expect(await send()).toEqual({ kind: "add_power", fields: { position_id: 3, action: "propose",
      subject: "technical_connection" } });
  });

  it("gives a role, saying which one it replaces and what the position must be", async () => {
    const { f, send } = await form("give_role");
    expect(f.queryByLabelText("Position")).toBeNull();
    await f.findByRole("option", { name: "Fixture Two" });
    expect(f.queryByRole("option", { name: "Fixture Gone" })).toBeNull();
    expect(f.getByText(/position reports directly to the topmost one/)).toBeTruthy();
    expect((f.getByRole("button", { name: "Propose" }) as HTMLButtonElement).disabled).toBe(true);
    type(f.getByLabelText("Person"), "12");
    type(f.getByLabelText("Role"), "MD");
    expect(f.queryByText(/position reports directly to the topmost one/)).toBeNull();
    expect(f.getByText("Role now: AUDITEE.")).toBeTruthy();
    expect(await send()).toEqual({ kind: "give_role", fields: { person_id: 12, role: "MD", current_role: "AUDITEE" } });
  });

  it("names the head of a department, saying who it is now", async () => {
    const { f, send } = await form("name_head");
    await f.findByRole("option", { name: "Quality (fixture)" });
    expect(f.queryByRole("option", { name: "Sales (fixture)" })).toBeNull();
    type(f.getByLabelText("Person"), "12");
    expect((f.getByRole("button", { name: "Propose" }) as HTMLButtonElement).disabled).toBe(true);
    type(f.getByLabelText("Department"), "4");
    expect(f.getByText("Head now: Fixture Five.")).toBeTruthy();
    expect(await send()).toEqual({ kind: "name_head", fields: { department_id: 4, person_id: 12, current_head_id: 15 } });
  });

  it("reactivates only what would bring a role or a department back, and says what", async () => {
    let { f, send } = await form("reactivate_person");
    await f.findByRole("option", { name: "Fixture Gone" });
    expect(within(f.getByLabelText("Person")).getAllByRole("option").map((o) => o.textContent))
      .toEqual(["(choose)", "Fixture Gone", "Fixture Five"]);
    type(f.getByLabelText("Person"), "13");
    expect(f.getByText("Comes back with: top management (MD).")).toBeTruthy();
    type(f.getByLabelText("Person"), "15");
    expect(f.getByText("Comes back with: AUDITEE, head of Quality (fixture).")).toBeTruthy();
    expect(await send()).toEqual({ kind: "reactivate_person", fields: { person_id: 15, role: "AUDITEE",
      department_ids: [4] } });
    cleanup();
    ({ f, send } = await form("reactivate_department"));
    await f.findByRole("option", { name: "Sales (fixture)" });
    expect(within(f.getByLabelText("Department")).getAllByRole("option")).toHaveLength(2);
    type(f.getByLabelText("Department"), "5");
    expect(await send()).toEqual({ kind: "reactivate_department", fields: { department_id: 5, person_id: 12 } });
  });

  it("says why nobody can be given a role while there is no structure", async () => {
    api({ version: 0, positions: [] }, { [`GET ${BASE}/changes`]: ok({ ...CHANGES, version: 0, changes: [] }) });
    render(<StructureChanges />);
    expect((await screen.findByText(/No structure yet/)).textContent)
      .toMatch(/nobody can approve who becomes Quality Manager, top management or head of a department/);
    expect(screen.queryByRole("form")).toBeNull();
  });

  it.each([["loop", 409], ["own_line", 403], ["names_self", 403], ["not_under_topmost", 409],
    ["separate_roles", 409]])("shows the refusal %s", async (reason, status) => {
    const { f, send } = await form("close_position", {
      [`POST ${BASE}/changes`]: refusal(status, "the server's own words", reason) });
    type(f.getByLabelText("Position"), "3");
    await send();
    expect((await screen.findByRole("alert")).textContent).toBe(
      `Refused by the server (${reason}, ${String(status)}): the server's own words`);
  });
});

describe("reviewing a change", () => {
  const decide = { may_propose: false, may_decide: true };

  async function review(overview: object, more: Record<string, Reply[]> = {}) {
    const calls = api(overview, more);
    render(<StructureChanges />);
    fireEvent.click(await screen.findByRole("button", { name: "Open change 6" }));
    return { calls, view: within(screen.getByRole("article", { name: "Change 6" })) };
  }

  it("shows every field and the full digest, and approves exactly that digest and version", async () => {
    const { calls, view } = await review(decide, { [`POST ${BASE}/changes/6/approve`]: ok(CHANGE) });
    for (const words of ["Position C (3)", "Fixture Two (12)", "when approved", "no end"]) {
      expect(view.getByText(words)).toBeTruthy();
    }
    expect(view.getAllByText(DIGEST)).toHaveLength(2);
    fireEvent.click(view.getByRole("button", { name: "Approve" }));
    await screen.findByRole("status");
    expect(posts(calls)).toMatchObject([{ path: `${BASE}/changes/6/approve`,
      body: { digest: DIGEST, expected_version: 5 } }]);
    expect(screen.queryByRole("form", { name: "Propose a change" })).toBeNull();
    expect(unlisted(calls)).toEqual([]);
  });

  it("rejects with a reason", async () => {
    const { calls, view } = await review(decide, { [`POST ${BASE}/changes/6/reject`]: ok(CHANGE) });
    type(view.getByLabelText("Reason"), "Not now");
    fireEvent.click(view.getByRole("button", { name: "Reject (final)" }));
    await screen.findByRole("status");
    expect(posts(calls)[0]?.body).toEqual({ digest: DIGEST, reason: "Not now" });
  });

  it("offers no decision to somebody who may not decide, or on a decided change", async () => {
    let { view } = await review({});
    expect(view.queryByRole("button")).toBeNull();
    cleanup();
    ({ view } = await review(decide, { [`GET ${BASE}/changes`]: ok({ ...CHANGES, changes: [{ ...CHANGE,
      status: "rejected", decided_by_id: 12, decided_at: "2026-03-03T00:00:00Z", reason: "Not now" }] }) }));
    expect(view.queryByRole("button")).toBeNull();
    expect(view.getByText(/by Fixture Two: Not now/)).toBeTruthy();
  });

  it("does not ask for the changes when only one's own line is visible", async () => {
    const calls = api({ all: false, may_propose: false });
    render(<StructureChanges />);
    expect(await screen.findByText(/Only an org admin and the holder/)).toBeTruthy();
    expect(calls.map((c) => c.path)).toEqual([BASE]);
  });

  it("says in the list whom or which department a change is about", async () => {
    const other = (id: number, fields: object) => ({ ...CHANGE, id, kind: "name_head", position_id: null, fields });
    api({}, { [`GET ${BASE}/changes`]: ok({ ...CHANGES, changes: [CHANGE, other(7, { department_id: 4, person_id: 12 }),
      other(8, { person_id: 12, role: "MA" })] }) });
    render(<StructureChanges />);
    const rows = within(await screen.findByRole("table", { name: "Changes" })).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[2]?.textContent))
      .toEqual(["Position C", "Quality (fixture)", "Fixture Two"]);
  });

  it("names every kind of field", () => {
    const line = (fields: Record<string, unknown>) => fieldLines({ fields }, CHANGES).map((l) => l.join(": "));
    expect(line({ working_week: "1111001", step_limit_days: 3 })).toEqual([
      "working week: Monday, Tuesday, Wednesday, Thursday, Sunday", "step limit days: 3"]);
    expect(line({ add: [{ day: "2026-04-01", name: "Fixture" }], remove: [] })).toEqual([
      "holidays to add: 2026-04-01 Fixture", "holidays to remove: none"]);
    expect(line({ deputy_id: 7, department_id: 4, step_limit_days: null, subject: "technical_connection" })).toEqual([
      "deputy: Fixture Five (15)", "department: Quality (fixture) (4)", "step limit days: the organisation's",
      "subject: technical connection"]);
    expect(line({ role: "MA", current_role: "AUDITEE", current_head_id: 12, department_ids: [4] })).toEqual([
      "role: Quality Manager (MA)", "role until then: AUDITEE", "head until then: Fixture Two (12)",
      "head again of: Quality (fixture) (4)"]);
    expect(line({ current_head_id: null, department_ids: [] })).toEqual([
      "head until then: none", "head again of: no department"]);
  });
});

describe("time limits and holidays", () => {
  it("assumes nothing, offers the suggestions and needs a working day and a time zone", async () => {
    const calls = api({}, { [`POST ${BASE}/changes`]: ok(CHANGE) });
    render(<StructureLimits />);
    expect(await screen.findByText(/Nothing is assumed in their place/)).toBeTruthy();
    const f = within(screen.getByRole("form", { name: "Propose time limits" }));
    const send = f.getByRole("button", { name: "Propose limits" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    for (const d of ["Sunday", "Monday"]) fireEvent.click(f.getByLabelText(d));
    expect(send.disabled).toBe(true);
    expect((f.getByLabelText("Time zone") as HTMLSelectElement).value).toBe("");
    type(f.getByLabelText("Time zone"), "Europe/Paris");
    fireEvent.click(send);
    await screen.findByRole("status");
    expect(posts(calls)[0]?.body).toEqual({ kind: "set_limits", fields: { step_limit_days: 3, use_limit_days: 7,
      working_week: "1000001", time_zone: "Europe/Paris" } });
    expect(unlisted(calls)).toEqual([]);
  });

  it("proposes holidays to add and to remove together", async () => {
    const calls = api({}, { [`POST ${BASE}/changes`]: ok(CHANGE) });
    render(<StructureLimits />);
    const f = within(await screen.findByRole("form", { name: "Propose holidays" }));
    fireEvent.click(f.getByLabelText("2026-03-10 Fixture day"));
    for (const day of ["2026-05-01", "2026-05-02"]) {
      type(f.getByLabelText("Day"), day);
      type(f.getByLabelText("Name"), "Fixture");
      fireEvent.click(f.getByRole("button", { name: "Add to the proposal" }));
    }
    fireEvent.click(f.getByRole("button", { name: "Leave out 2026-05-02" }));
    fireEvent.click(f.getByRole("button", { name: "Propose holidays" }));
    await screen.findByRole("status");
    expect(posts(calls)[0]?.body).toEqual({ kind: "set_holidays", fields: {
      add: [{ day: "2026-05-01", name: "Fixture" }], remove: ["2026-03-10"] } });
  });

  it("shows the saved limits to a holder without a form", async () => {
    api({ all: false, may_propose: false, limits: { step_limit_days: 2, use_limit_days: 9, working_week: "1111100",
      time_zone: null } });
    render(<StructureLimits />);
    expect(await screen.findByText(/2 working days.*9 calendar days.*Monday, Tuesday, Wednesday, Thursday, Friday/))
      .toBeTruthy();
    expect(screen.getByText(/Time zone: not set: no date can be given/)).toBeTruthy();
    expect(screen.queryByRole("form")).toBeNull();
  });
});

describe("in the shell", () => {
  const menu = () => screen.queryByRole("navigation", { name: "Structure" });

  it.each([[true, false, true], [false, true, true], [false, false, false]])(
    "org admin %s, holder %s: the menu is offered %s", async (orgAdmin, holder, offered) => {
      stubApi({ "GET /api/v1/auth/session": ok(session(orgAdmin, holder)) });
      render(<App />);
      await screen.findByText("Signed in as Fixture Person.");
      expect(menu() !== null).toBe(offered);
    });

  it("asks for a fresh code once and repeats the same request", async () => {
    const calls = api({ may_propose: false, may_decide: true }, {
      "GET /api/v1/auth/session": ok(session(false, true)), "POST /api/v1/auth/step-up": ok({ ok: true }),
      [`POST ${BASE}/changes/6/approve`]: [STALE, { status: 200, body: CHANGE }] });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Structure changes" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open change 6" }));
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    const dialog = await screen.findByRole("dialog");
    type(within(dialog).getByRole("textbox"), "123456");
    fireEvent.click(within(dialog).getByRole("button", { name: /confirm/i }));
    await screen.findByRole("status");
    const sent = calls.filter((c) => c.path.endsWith("/approve"));
    expect(sent).toHaveLength(2);
    expect(sent[0]).toEqual(sent[1]);
    expect(sent[0]?.csrf).toBe("token-from-the-session");
  });
});
