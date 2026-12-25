// Review and approve actions on the record screens (MVP-3 slice 8; ADR 0010 (h); R-112 B, R-123). On an opened record
// the screen offers the action its status allows, shows the full digest the person confirms, and sends exactly that
// digest (and nothing else) to the existing step-up route; the server's refusals (`self`, `not_qualified`,
// `delegation`, `digest_mismatch`, ...) are shown as refused with their code, any other 403 and every 404 stay generic
// (R-72); a stale step-up opens the dialog once and the request is retried once with the same digest; the action is
// offered whatever the person's hints; the screens send no other request; nothing is written to web storage.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { ACTION_ROUTES, Documents, PROFILES, RECORD_ROUTES, RoleProfiles, SKILLS, SkillVersions } from "./Records";

type Reply = { status: number; body: unknown };
type Call = { method: string; path: string; body: unknown; csrf: string | null };
const DOCS = "/api/v1/documents";
const ok = (body: unknown): Reply[] => [{ status: 200, body }];
const SHA = (c: string) => c.repeat(64);
const D_C = "c".repeat(60) + "0123";

const DOC = { id: 1, doc_ref: "FXD-01", title: "Document control procedure", owning_department_id: 1,
  classification: "internal", status: "active", created_by_id: 3, created_at: "2026-11-30T09:00:00+00:00",
  obsoleted_at: null, in_effect_on: "2026-12-01", in_effect_revision_id: 11 };
const revision = (id: number, label: string, status: string, digest: string | null, submitted: boolean) => ({ id,
  document_id: 1, revision_label: label, status, submitted, effective_date: "2027-03-01", expiry_date: null,
  classification: "internal", evidence_sha256: SHA("1"), mime_type: "text/markdown", digest,
  submitted_by_id: submitted ? 3 : null, submitted_at: submitted ? "2026-11-30T09:00:00+00:00" : null,
  superseded_by_revision_id: null, created_by_id: 3, created_at: "2026-11-30T09:00:00+00:00" });
const SUBMITTED = { ...DOC, revisions: [revision(11, "B", "approved", SHA("b"), true),
  revision(12, "C", "draft", D_C, true), revision(13, "D", "draft", null, false)], obsoletion: null };
const APPROVED = { ...SUBMITTED, revisions: [revision(11, "B", "superseded", SHA("b"), true),
  revision(12, "C", "approved", D_C, true), revision(13, "D", "draft", null, false)] };
const obsoletion = (approved: boolean) => ({ id: 1, document_id: 1, revision_id: 11, reason: "Withdrawn (fixture).",
  proposed_by_id: 3, proposed_at: "2026-11-30T09:00:00+00:00", digest: SHA("e"), approver_id: approved ? 1 : null,
  approved_at: approved ? "2026-12-01T09:00:00+00:00" : null, status: approved ? "approved" : "proposed" });

const MANIFEST = { purpose: "Remind a document owner (fixture).", triggers: ["a review is due"],
  process_owner: { person_id: 3 }, source_document: { document_id: 1, doc_ref: "FXD-01" },
  source_revision: { revision_id: 11, revision_label: "B", digest: SHA("b") }, prohibited_actions: ["approve"],
  approval_points: ["the owner approves"], tests: [{ question: "How often?", expected: "FXD-01 rev B" }],
  allowed_data_class: "internal", review_due: "2027-06-01" };
const skill = (status: string) => ({ id: 5, skill_id: 1, skill_key: "policy-reminder", title: "Policy reminder",
  version_no: 1, status, manifest: MANIFEST, digest: SHA("f"), created_by_id: 1,
  created_at: "2026-12-01T08:00:00+00:00", reviewed_by_id: status === "proposed" ? null : 3,
  reviewed_at: status === "proposed" ? null : "2026-12-01T08:30:00+00:00",
  approved_by_id: status === "approved" ? 3 : null,
  approved_at: status === "approved" ? "2026-12-01T09:00:00+00:00" : null, retired_at: null,
  superseded_by_version_id: null, review_flags: [] });
const profile = (status: string) => ({ id: 2, profile_key: "quality", version_no: 1, status,
  purpose: "Assist MA (fixture).", max_classification: "internal", skill_version_ids: [], digest: SHA("9"),
  created_by_id: 12, created_at: "2026-12-01T09:10:00+00:00", reviewed_by_id: status === "proposed" ? null : 1,
  reviewed_at: status === "proposed" ? null : "2026-12-01T09:20:00+00:00",
  approved_by_id: status === "approved" ? 1 : null,
  approved_at: status === "approved" ? "2026-12-01T09:30:00+00:00" : null, retired_at: null,
  superseded_by_profile_id: null });

const SESSION = { user: { id: 9, name: "Fixture Viewer", email: "viewer@fixture-org.example", role: "VIEWER" },
  step_up_fresh: false, hints: { org_admin: false, account_admin: false, workflow_author: false,
  position_holder: false, connection_approver: false },
  csrf_token: "token-from-the-session" };

/** A fetch stub keyed by "METHOD path" (the last reply repeats); records every call with its body and CSRF header. */
function route(replies: Record<string, Reply[]>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    calls.push({ method, path, body: init.body === undefined ? undefined : JSON.parse(init.body as string) as unknown,
      csrf: headers["X-QMS-CSRF"] ?? null });
    const queue = replies[`${method} ${path}`];
    if (!queue || queue.length === 0) {
      return new Response(JSON.stringify({ detail: "unexpected" }), { status: 500 });
    }
    const reply = (queue.length > 1 ? queue.shift() : queue[0]) as Reply;
    return new Response(JSON.stringify(reply.body), { status: reply.status });
  }));
  return calls;
}

const pattern = (routes: string[]) => new RegExp(`^(${routes.map((r) => r.replace("{id}", "[0-9]+")).join("|")})$`);
/** A request the record screens may make: a GET to a record route, or a POST of `{ digest }` to an action route. */
function isAllowed(c: Call): boolean {
  if (c.method === "GET") return pattern(RECORD_ROUTES).test(c.path);
  return c.method === "POST" && pattern(ACTION_ROUTES).test(c.path) && typeof c.body === "object" && c.body !== null
    && Object.keys(c.body).join() === "digest";
}
const posts = (calls: Call[]) => calls.filter((c) => c.method === "POST");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

async function openDocument() {
  render(<Documents />);
  fireEvent.click(await screen.findByRole("button", { name: "Open document FXD-01" }));
  return screen.findByRole("article", { name: "Document 1" });
}

describe("approving a revision", () => {
  it("shows the full digest of each submitted revision and sends exactly it; then reloads record and list",
    async () => {
      const calls = route({ [`GET ${DOCS}`]: ok([DOC]), [`GET ${DOCS}/1`]: [{ status: 200, body: SUBMITTED },
        { status: 200, body: APPROVED }], [`POST ${DOCS}/revisions/12/approve`]: ok({ id: 12, status: "approved" }) });
      const article = await openDocument();
      const form = await within(article).findByRole("form", { name: "Approve revision C (id 12)" });
      // only the submitted draft is offered: not the approved revision, not the draft that was never submitted
      expect(within(article).getAllByRole("form").map((f) => f.getAttribute("aria-label")))
        .toEqual(["Approve revision C (id 12)"]);
      expect(within(form).getByLabelText("Digest to confirm (Approve revision C (id 12))").textContent).toBe(D_C);
      expect(within(article).getByLabelText("Digest of revision C").textContent).toBe(D_C);
      fireEvent.click(within(form).getByRole("button", { name: "Approve this digest" }));
      const status = await within(article).findByRole("status");
      expect(status.textContent).toBe(`Approve revision C (id 12): accepted by the server with digest ${D_C}.`);
      expect(posts(calls)).toEqual([{ method: "POST", path: `${DOCS}/revisions/12/approve`, body: { digest: D_C },
        csrf: null }]);
      await waitFor(() => expect(within(article).queryByRole("form")).toBeNull());     // reloaded: approved now
      expect(calls.filter((c) => c.path === `${DOCS}/1`)).toHaveLength(2);
      expect(calls.filter((c) => c.path === DOCS)).toHaveLength(2);
    });
});

describe("approving an obsoletion", () => {
  it("is offered for a proposed obsoletion only, with its full digest", async () => {
    const calls = route({ [`GET ${DOCS}`]: ok([DOC]),
      [`GET ${DOCS}/1`]: [{ status: 200, body: { ...APPROVED, obsoletion: obsoletion(false) } },
        { status: 200, body: { ...APPROVED, obsoletion: obsoletion(true) } }],
      [`POST ${DOCS}/1/obsoletion/approve`]: ok(obsoletion(true)) });
    const article = await openDocument();
    const form = await within(article).findByRole("form", { name: "Approve the obsoletion of FXD-01" });
    expect(within(form).getByLabelText("Digest to confirm (Approve the obsoletion of FXD-01)").textContent)
      .toBe(SHA("e"));
    fireEvent.click(within(form).getByRole("button", { name: "Approve this digest" }));
    await within(article).findByRole("status");
    expect(posts(calls)).toEqual([{ method: "POST", path: `${DOCS}/1/obsoletion/approve`, body: { digest: SHA("e") },
      csrf: null }]);
    await waitFor(() => expect(within(article).queryByRole("form")).toBeNull());
  });
});

describe("reviewing and approving skill versions and role profiles", () => {
  const cases: [string, string, () => unknown, () => unknown, string, string][] = [
    ["skill version", SKILLS, () => skill("proposed"), () => skill("reviewed"), "Open skill version 5", "5"],
    ["role profile", PROFILES, () => profile("proposed"), () => profile("reviewed"), "Open role profile 2", "2"],
  ];
  for (const [kind, base, proposed, reviewed, open, id] of cases) {
    const View = base === SKILLS ? SkillVersions : RoleProfiles;
    const digest = base === SKILLS ? SHA("f") : SHA("9");
    it(`offers review on a proposed ${kind}, then approve once it is reviewed, each with the full digest`,
      async () => {
        const approved = base === SKILLS ? skill("approved") : profile("approved");
        const calls = route({ [`GET ${base}`]: ok([proposed()]),
          [`GET ${base}/${id}`]: [{ status: 200, body: proposed() }, { status: 200, body: reviewed() },
            { status: 200, body: approved }],
          [`POST ${base}/${id}/review`]: ok(reviewed()), [`POST ${base}/${id}/approve`]: ok(approved) });
        render(<View />);
        fireEvent.click(await screen.findByRole("button", { name: open }));
        const article = await screen.findByRole("article", { name: new RegExp(`${id}$`) });
        const review = await within(article).findByRole("form", { name: `Review ${kind} ${id}` });
        expect(within(review).getByLabelText(`Digest to confirm (Review ${kind} ${id})`).textContent).toBe(digest);
        expect(within(article).getByLabelText("Digest").textContent).toBe(digest);
        fireEvent.click(within(review).getByRole("button", { name: "Review this digest" }));
        const approve = await within(article).findByRole("form", { name: `Approve ${kind} ${id}` });
        expect(within(article).getByRole("status").textContent)
          .toBe(`Review ${kind} ${id}: accepted by the server with digest ${digest}.`);
        fireEvent.click(within(approve).getByRole("button", { name: "Approve this digest" }));
        await waitFor(() => expect(within(article).queryByRole("form")).toBeNull());
        expect(posts(calls).map((c) => [c.path, c.body])).toEqual([[`${base}/${id}/review`, { digest }],
          [`${base}/${id}/approve`, { digest }]]);
      });
  }

  it("offers nothing on an approved or retired record", async () => {
    route({ [`GET ${SKILLS}`]: ok([skill("approved")]), [`GET ${SKILLS}/5`]: ok(skill("retired")) });
    render(<SkillVersions />);
    fireEvent.click(await screen.findByRole("button", { name: "Open skill version 5" }));
    const article = await screen.findByRole("article", { name: "Skill version 5" });
    await within(article).findByLabelText("Digest");
    expect(within(article).queryByRole("form")).toBeNull();
  });
});

describe("refusals", () => {
  const refusal = (status: number, reason: string, detail: string): Reply[] => [{ status, body: { detail, reason } }];
  const codes: [number, string, string][] = [
    [403, "self", "self-approval is refused: you contributed to this revision"],
    [403, "not_qualified", "only the quality representative (MA) or the head of the owning department may approve"],
    [403, "delegation", "a person with a delegation cannot approve in MVP-2"],
    [409, "digest_mismatch", "the digest does not match the submitted revision"],
  ];
  for (const [status, reason, detail] of codes) {
    it(`shows the server's ${reason} refusal as refused, with its code, and keeps the record`, async () => {
      const calls = route({ [`GET ${DOCS}`]: ok([DOC]), [`GET ${DOCS}/1`]: ok(SUBMITTED),
        [`POST ${DOCS}/revisions/12/approve`]: refusal(status, reason, detail) });
      const article = await openDocument();
      fireEvent.click(within(await within(article).findByRole("form", { name: "Approve revision C (id 12)" }))
        .getByRole("button", { name: "Approve this digest" }));
      expect((await within(article).findByRole("alert")).textContent)
        .toBe(`Refused by the server (${reason}, ${String(status)}): ${detail}`);
      expect(within(article).queryByRole("status")).toBeNull();
      expect(within(article).getByLabelText("Digest of revision C").textContent).toBe(D_C);
      expect(calls.filter((c) => c.path === `${DOCS}/1`)).toHaveLength(1);           // no reload after a refusal
    });
  }

  for (const [label, reply] of [
    ["a 403 without a reason", { status: 403, body: { detail: "requires an author" } }],
    ["a 403 with another reason", { status: 403, body: { detail: "no", reason: "not_speaker" } }],
    ["a 404, even with a refusal code", { status: 404, body: { detail: "revision not found", reason: "self" } }],
  ] as [string, Reply][]) {
    it(`keeps ${label} generic (R-72)`, async () => {
      route({ [`GET ${DOCS}`]: ok([DOC]), [`GET ${DOCS}/1`]: ok(SUBMITTED),
        [`POST ${DOCS}/revisions/12/approve`]: [reply] });
      const article = await openDocument();
      fireEvent.click(within(await within(article).findByRole("form", { name: "Approve revision C (id 12)" }))
        .getByRole("button", { name: "Approve this digest" }));
      expect((await within(article).findByRole("alert")).textContent)
        .toBe(`Error ${String(reply.status)}: Not available.`);
    });
  }
});

describe("in the shell", () => {
  it("a stale step-up opens the dialog once and the action is sent once more with the same digest", async () => {
    const calls = route({ "GET /api/v1/auth/session": ok(SESSION), [`GET ${PROFILES}`]: ok([profile("reviewed")]),
      [`GET ${PROFILES}/2`]: [{ status: 200, body: profile("reviewed") }, { status: 200, body: profile("approved") }],
      [`POST ${PROFILES}/2/approve`]: [{ status: 401, body: { detail: "confirm", reason: "step_up_required" } },
        { status: 200, body: profile("approved") }],
      "POST /api/v1/auth/step-up": ok({ step_up_fresh: true }) });
    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Records" }))
      .getByRole("button", { name: "Role profiles" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open role profile 2" }));
    const form = await screen.findByRole("form", { name: "Approve role profile 2" });
    fireEvent.click(within(form).getByRole("button", { name: "Approve this digest" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await screen.findByRole("status");
    expect(screen.queryByRole("dialog")).toBeNull();
    const approvals = posts(calls).filter((c) => c.path === `${PROFILES}/2/approve`);
    expect(approvals).toEqual([1, 2].map(() => ({ method: "POST", path: `${PROFILES}/2/approve`,
      body: { digest: SHA("9") }, csrf: "token-from-the-session" })));
    expect(posts(calls).filter((c) => c.path === "/api/v1/auth/step-up")).toHaveLength(1);
  });

  it("a cancelled step-up sends nothing more and shows the server's answer", async () => {
    const calls = route({ "GET /api/v1/auth/session": ok(SESSION), [`GET ${SKILLS}`]: ok([skill("proposed")]),
      [`GET ${SKILLS}/5`]: ok(skill("proposed")),
      [`POST ${SKILLS}/5/review`]: [{ status: 401, body: { detail: "confirm with a current authenticator code",
        reason: "step_up_required" } }] });
    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Records" }))
      .getByRole("button", { name: "Skill versions" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open skill version 5" }));
    fireEvent.click(within(await screen.findByRole("form", { name: "Review skill version 5" }))
      .getByRole("button", { name: "Review this digest" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Error 401: confirm with a current authenticator code");
    expect(posts(calls).filter((c) => c.path === `${SKILLS}/5/review`)).toHaveLength(1);
  });

  it("offers the actions to a person with no hints and sends only record reads and digest-only actions",
    async () => {
      const calls = route({ "GET /api/v1/auth/session": ok(SESSION), [`GET ${DOCS}`]: ok([DOC]),
        [`GET ${DOCS}/1`]: ok({ ...SUBMITTED, obsoletion: obsoletion(false) }),
        [`POST ${DOCS}/revisions/12/approve`]: ok({ id: 12, status: "approved" }),
        [`POST ${DOCS}/1/obsoletion/approve`]: ok(obsoletion(true)),
        [`GET ${SKILLS}`]: ok([skill("proposed")]), [`GET ${SKILLS}/5`]: ok(skill("proposed")),
        [`POST ${SKILLS}/5/review`]: ok(skill("reviewed")), [`GET ${PROFILES}`]: ok([profile("proposed")]),
        [`GET ${PROFILES}/2`]: ok(profile("proposed")), [`POST ${PROFILES}/2/review`]: ok(profile("reviewed")) });
      render(<App />);
      const nav = await screen.findByRole("navigation", { name: "Records" });
      fireEvent.click(within(nav).getByRole("button", { name: "Documents" }));
      fireEvent.click(await screen.findByRole("button", { name: "Open document FXD-01" }));
      for (const name of ["Approve revision C (id 12)", "Approve the obsoletion of FXD-01"]) {
        fireEvent.click(within(await screen.findByRole("form", { name })).getByRole("button"));
        await screen.findByText(new RegExp(`^${name.replace(/[()]/g, "\\$&")}: accepted by the server`));
      }
      fireEvent.click(within(nav).getByRole("button", { name: "Skill versions" }));
      fireEvent.click(await screen.findByRole("button", { name: "Open skill version 5" }));
      fireEvent.click(within(await screen.findByRole("form", { name: "Review skill version 5" })).getByRole("button"));
      await screen.findByText(/^Review skill version 5: accepted by the server/);
      fireEvent.click(within(nav).getByRole("button", { name: "Role profiles" }));
      fireEvent.click(await screen.findByRole("button", { name: "Open role profile 2" }));
      fireEvent.click(within(await screen.findByRole("form", { name: "Review role profile 2" })).getByRole("button"));
      await screen.findByText(/^Review role profile 2: accepted by the server/);
      const screenCalls = calls.filter((c) => c.path !== "/api/v1/auth/session");
      expect(screenCalls.filter((c) => !isAllowed(c))).toEqual([]);
      expect(posts(screenCalls).map((c) => c.path)).toEqual([`${DOCS}/revisions/12/approve`,
        `${DOCS}/1/obsoletion/approve`, `${SKILLS}/5/review`, `${PROFILES}/2/review`]);
      expect(posts(screenCalls).every((c) => c.csrf === "token-from-the-session")).toBe(true);
    });

  it("recognise only record reads and digest-only actions", () => {
    expect(isAllowed({ method: "POST", path: `${SKILLS}/4/approve`, body: { digest: SHA("f") }, csrf: null }))
      .toBe(true);
    for (const c of [{ method: "POST", path: `${DOCS}/revisions/12/reject`, body: { digest: SHA("f") } },
      { method: "POST", path: `${DOCS}/revisions/12/submit`, body: { digest: SHA("f") } },
      { method: "POST", path: `${SKILLS}/4/approve`, body: { digest: SHA("f"), effective_date: "2027-01-01" } },
      { method: "PATCH", path: `${DOCS}/revisions/12`, body: { digest: SHA("f") } },
      { method: "POST", path: SKILLS, body: { digest: SHA("f") } },
      { method: "POST", path: "/api/v1/org/agents/1/role-profile", body: { digest: SHA("f") } }]) {
      expect(isAllowed({ ...c, csrf: null })).toBe(false);
    }
  });
});
