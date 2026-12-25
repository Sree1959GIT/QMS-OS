// The read-only record screens (MVP-3 slice 7; ADR 0010 (h); R-112 A, R-122): documents and their revisions, skill
// versions with review flags, and role profiles. The lists and details show statuses, dates, classification and the
// full digest exactly as the server sent them; a record the person may not read is shown generically (R-72); the
// screens make GET requests to the record routes only (each one the person could make directly), never a write and
// never another route; they are offered to every signed-in person; nothing is written to web storage.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetCsrfToken } from "./api";
import { App } from "./App";
import { Documents, PROFILES, RECORD_ROUTES, RoleProfiles, SKILLS, SkillVersions } from "./Records";

type Reply = { status: number; body: unknown };
type Call = { method: string; path: string };
const DOCS = "/api/v1/documents";
const ok = (body: unknown): Reply[] => [{ status: 200, body }];
const NOT_FOUND: Reply[] = [{ status: 404, body: { detail: "skill version not found" } }];

const D_B = "b".repeat(64);
const D_A = "a".repeat(63) + "1";
const SHA = (c: string) => c.repeat(64);
const DOC = { id: 1, doc_ref: "FXD-01", title: "Document control procedure", owning_department_id: 1,
  classification: "internal", status: "active", created_by_id: 3, created_at: "2026-11-30T09:00:00+00:00",
  obsoleted_at: null, in_effect_on: "2026-12-01", in_effect_revision_id: 11 };
const OBSOLETE = { ...DOC, id: 7, doc_ref: "FXD-07", title: "Calibration register guideline", status: "obsolete",
  obsoleted_at: "2026-10-01T00:00:00+00:00", in_effect_revision_id: null };
const revision = (id: number, label: string, status: string, digest: string | null, effective: string) => ({ id,
  document_id: 1, revision_label: label, status, submitted: false, effective_date: effective, expiry_date: null,
  classification: "internal", evidence_sha256: SHA(String(id % 10)), mime_type: "text/markdown", digest,
  submitted_by_id: digest ? 3 : null, submitted_at: digest ? "2026-11-30T09:00:00+00:00" : null,
  superseded_by_revision_id: status === "superseded" ? 11 : null, created_by_id: 3,
  created_at: "2026-11-30T09:00:00+00:00" });
const DETAIL = { ...DOC, revisions: [revision(10, "A", "superseded", D_A, "2025-01-01"),
  revision(11, "B", "approved", D_B, "2026-03-01"), revision(12, "C", "draft", null, "2027-03-01")],
obsoletion: null };
const OBSOLETE_DETAIL = { ...OBSOLETE, revisions: [], obsoletion: { id: 1, document_id: 7, revision_id: 70,
  reason: "Replaced (fixture).", proposed_by_id: 3, proposed_at: "2026-10-01T00:00:00+00:00", digest: SHA("e"),
  approver_id: 1, approved_at: "2026-10-01T00:00:00+00:00", status: "approved" } };

const MANIFEST = { purpose: "Remind a document owner (fixture).", triggers: ["a review is due"],
  process_owner: { person_id: 3 }, source_document: { document_id: 1, doc_ref: "FXD-01" },
  source_revision: { revision_id: 11, revision_label: "B", digest: D_B }, prohibited_actions: ["approve anything"],
  approval_points: ["the owner approves"], tests: [{ question: "How often?", expected: "FXD-01 rev B" }],
  allowed_data_class: "internal", review_due: "2027-06-01" };
const SKILL = { id: 4, skill_id: 1, skill_key: "document-review-reminder", title: "Document review reminder",
  version_no: 1, status: "approved", manifest: MANIFEST, digest: SHA("c"), created_by_id: 1,
  created_at: "2026-12-01T08:00:00+00:00", reviewed_by_id: 3, reviewed_at: "2026-12-01T08:30:00+00:00",
  approved_by_id: 3, approved_at: "2026-12-01T09:00:00+00:00", retired_at: null, superseded_by_version_id: null,
  review_flags: [{ reason: "source_superseded", source_revision_id: 11, flagged_at: "2026-12-01T10:00:00+00:00" }] };
const PROPOSED_SKILL = { ...SKILL, id: 5, skill_key: "policy-reminder", status: "proposed", digest: SHA("f"),
  manifest: { ...MANIFEST, allowed_data_class: "public" }, reviewed_by_id: null, reviewed_at: null,
  approved_by_id: null, approved_at: null, review_flags: [] };
const PROFILE = { id: 2, profile_key: "quality", version_no: 1, status: "approved", purpose: "Assist MA (fixture).",
  max_classification: "internal", skill_version_ids: [4], digest: SHA("9"), created_by_id: 12,
  created_at: "2026-12-01T09:10:00+00:00", reviewed_by_id: 1, reviewed_at: "2026-12-01T09:20:00+00:00",
  approved_by_id: 1, approved_at: "2026-12-01T09:30:00+00:00", retired_at: null, superseded_by_profile_id: null };

const SESSION = { user: { id: 9, name: "Fixture Viewer", email: "viewer@fixture-org.example", role: "VIEWER" },
  step_up_fresh: false, hints: { org_admin: false, account_admin: false, workflow_author: false,
  position_holder: false, connection_approver: false },
  csrf_token: "token-from-the-session" };

/** A fetch stub keyed by "METHOD path" (the last reply repeats); records every call. */
function route(replies: Record<string, Reply[]>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ method, path });
    const queue = replies[`${method} ${path}`];
    if (!queue || queue.length === 0) {
      return new Response(JSON.stringify({ detail: "unexpected" }), { status: 500 });
    }
    const reply = (queue.length > 1 ? queue.shift() : queue[0]) as Reply;
    return new Response(JSON.stringify(reply.body), { status: reply.status });
  }));
  return calls;
}

/** Whether a request is one of the record routes, as a GET: the lists and the single reads, nothing else. */
function isRecordRead(c: Call): boolean {
  const pattern = new RegExp(`^(${RECORD_ROUTES.map((r) => r.replace("{id}", "[0-9]+")).join("|")})$`);
  return c.method === "GET" && pattern.test(c.path);
}

const cells = (row: HTMLElement) => within(row).getAllByRole("cell").map((c) => c.textContent);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  forgetCsrfToken();
  expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
});

describe("Documents", () => {
  it("lists the documents the server returned with status, classification, dates and the revision in effect",
    async () => {
      route({ [`GET ${DOCS}`]: ok([DOC, OBSOLETE]) });
      render(<Documents />);
      const table = await screen.findByRole("table", { name: "Document list" });
      const rows = within(table).getAllByRole("row").slice(1);
      expect(rows.map(cells)).toEqual([
        ["FXD-01", "Document control procedure", "active", "internal", "1", "2026-11-30T09:00:00+00:00", "—",
          "revision id 11 on 2026-12-01", "Open"],
        ["FXD-07", "Calibration register guideline", "obsolete", "internal", "1", "2026-11-30T09:00:00+00:00",
          "2026-10-01T00:00:00+00:00", "none on 2026-12-01", "Open"]]);
    });

  it("shows a document's revisions with status, dates, classification and the full digest", async () => {
    route({ [`GET ${DOCS}`]: ok([DOC]), [`GET ${DOCS}/1`]: ok(DETAIL) });
    render(<Documents />);
    fireEvent.click(await screen.findByRole("button", { name: "Open document FXD-01" }));
    const article = await screen.findByRole("article", { name: "Document 1" });
    const revisions = await within(article).findByRole("table", { name: "Revisions" });
    expect(within(revisions).getAllByRole("row").slice(1).map(cells).map((c) => c.slice(0, 7))).toEqual([
      ["A (id 10)", "superseded", "2025-01-01", "—", "internal", "2026-11-30T09:00:00+00:00", "11"],
      ["B (id 11)", "approved", "2026-03-01", "—", "internal", "2026-11-30T09:00:00+00:00", "—"],
      ["C (id 12)", "draft", "2027-03-01", "—", "internal", "—", "—"]]);
    expect(within(article).getByLabelText("Digest of revision A").textContent).toBe(D_A);
    expect(within(article).getByLabelText("Digest of revision B").textContent).toBe(D_B);
    expect(within(article).getByLabelText("Digest of revision C").textContent).toBe("none (not submitted)");
    expect(within(article).getByLabelText("Original of revision B").textContent).toBe(SHA("1"));
    expect(article.textContent).toContain("revision id 11");
  });

  it("shows an obsoletion with its full digest", async () => {
    route({ [`GET ${DOCS}`]: ok([OBSOLETE]), [`GET ${DOCS}/7`]: ok(OBSOLETE_DETAIL) });
    render(<Documents />);
    fireEvent.click(await screen.findByRole("button", { name: "Open document FXD-07" }));
    const article = await screen.findByRole("article", { name: "Document 7" });
    expect((await within(article).findByLabelText("Digest of the obsoletion")).textContent).toBe(SHA("e"));
    expect(article.textContent).toContain("No revision you may read.");
    expect(article.textContent).toContain("Replaced (fixture).");
  });

  it("says so when there is nothing to read", async () => {
    route({ [`GET ${DOCS}`]: ok([]) });
    render(<Documents />);
    expect(await screen.findByText("No document you may read.")).toBeTruthy();
  });
});

describe("Skill versions", () => {
  it("lists status, data class, review due, dates, review flags and the full digest", async () => {
    route({ [`GET ${SKILLS}`]: ok([SKILL, PROPOSED_SKILL]) });
    render(<SkillVersions />);
    const table = await screen.findByRole("table", { name: "Skill version list" });
    expect(within(table).getAllByRole("row").slice(1).map(cells)).toEqual([
      ["4", "document-review-reminder", "1", "approved", "internal", "2027-06-01", "2026-12-01T08:00:00+00:00",
        "2026-12-01T09:00:00+00:00", "source_superseded", SHA("c"), "Open"],
      ["5", "policy-reminder", "1", "proposed", "public", "2027-06-01", "2026-12-01T08:00:00+00:00", "—", "none",
        SHA("f"), "Open"]]);
    expect(screen.getByLabelText("Digest of skill version 4").textContent).toBe(SHA("c"));
  });

  it("shows one version's manifest, review and approval, flags and the full digest", async () => {
    route({ [`GET ${SKILLS}`]: ok([SKILL]), [`GET ${SKILLS}/4`]: ok(SKILL) });
    render(<SkillVersions />);
    fireEvent.click(await screen.findByRole("button", { name: "Open skill version 4" }));
    const article = await screen.findByRole("article", { name: "Skill version 4" });
    expect((await within(article).findByLabelText("Digest")).textContent).toBe(SHA("c"));
    expect(within(article).getByLabelText("Source revision digest").textContent).toBe(D_B);
    for (const text of ["approved", "internal", "2027-06-01", "Remind a document owner (fixture).",
      "FXD-01 revision B", "2026-12-01T08:30:00+00:00 by person 3", "2026-12-01T09:00:00+00:00 by person 3",
      "source_superseded (source revision id 11, 2026-12-01T10:00:00+00:00)", "How often? → FXD-01 rev B"]) {
      expect(article.textContent).toContain(text);
    }
  });

  it("shows a version the person may not read generically and nothing of it", async () => {
    route({ [`GET ${SKILLS}`]: ok([SKILL]), [`GET ${SKILLS}/4`]: NOT_FOUND });
    render(<SkillVersions />);
    fireEvent.click(await screen.findByRole("button", { name: "Open skill version 4" }));
    const article = await screen.findByRole("article", { name: "Skill version 4" });
    expect((await within(article).findByRole("alert")).textContent).toBe("Error 404: Not available.");
    expect(within(article).queryByRole("definition")).toBeNull();
    expect(article.textContent).not.toContain("skill version not found");
  });
});

describe("Role profiles", () => {
  it("lists status, ceiling, skill versions, dates and the full digest, and shows one profile", async () => {
    route({ [`GET ${PROFILES}`]: ok([PROFILE]), [`GET ${PROFILES}/2`]: ok(PROFILE) });
    render(<RoleProfiles />);
    const table = await screen.findByRole("table", { name: "Role profile list" });
    expect(within(table).getAllByRole("row").slice(1).map(cells)).toEqual([
      ["2", "quality", "1", "approved", "internal", "4", "2026-12-01T09:10:00+00:00", "2026-12-01T09:30:00+00:00",
        SHA("9"), "Open"]]);
    fireEvent.click(screen.getByRole("button", { name: "Open role profile 2" }));
    const article = await screen.findByRole("article", { name: "Role profile 2" });
    expect((await within(article).findByLabelText("Digest")).textContent).toBe(SHA("9"));
    for (const text of ["quality, version 1", "Assist MA (fixture).", "2026-12-01T09:20:00+00:00 by person 1"]) {
      expect(article.textContent).toContain(text);
    }
  });

  it("says so when the server returns none (anyone but MA and org admins)", async () => {
    route({ [`GET ${PROFILES}`]: ok([]) });
    render(<RoleProfiles />);
    expect(await screen.findByText("No role profile you may read.")).toBeTruthy();
  });
});

describe("the record screens in the shell", () => {
  it("are offered to a person with no hints, and call only the record routes, by GET", async () => {
    const calls = route({ "GET /api/v1/auth/session": ok(SESSION), [`GET ${DOCS}`]: ok([DOC]),
      [`GET ${DOCS}/1`]: ok(DETAIL), [`GET ${SKILLS}`]: ok([SKILL]), [`GET ${SKILLS}/4`]: ok(SKILL),
      [`GET ${PROFILES}`]: ok([PROFILE]), [`GET ${PROFILES}/2`]: ok(PROFILE) });
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Records" });
    expect(within(nav).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["Documents", "Skill versions", "Role profiles"]);
    expect(screen.queryByRole("navigation", { name: "Organisation" })).toBeNull();
    fireEvent.click(within(nav).getByRole("button", { name: "Documents" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open document FXD-01" }));
    await screen.findByLabelText("Digest of revision B");
    fireEvent.click(within(nav).getByRole("button", { name: "Skill versions" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open skill version 4" }));
    await screen.findByLabelText("Source revision digest");
    fireEvent.click(within(nav).getByRole("button", { name: "Role profiles" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open role profile 2" }));
    await waitFor(() => expect(screen.getByRole("article", { name: "Role profile 2" }).textContent)
      .toContain("Assist MA (fixture)."));
    const screenCalls = calls.filter((c) => c.path !== "/api/v1/auth/session");
    expect(screenCalls.filter((c) => !isRecordRead(c))).toEqual([]);
    expect(new Set(screenCalls.map((c) => c.path))).toEqual(new Set([DOCS, `${DOCS}/1`, SKILLS, `${SKILLS}/4`,
      PROFILES, `${PROFILES}/2`]));
  });

  it("recognise only the record routes as record reads", () => {
    expect(isRecordRead({ method: "GET", path: `${SKILLS}/4` })).toBe(true);
    for (const c of [{ method: "POST", path: `${SKILLS}/4/approve` }, { method: "GET", path: `${SKILLS}/4/review` },
      { method: "GET", path: "/api/v1/org/departments" }, { method: "POST", path: SKILLS },
      { method: "GET", path: `${DOCS}/revisions/11` }, { method: "GET", path: `${PROFILES}?all=1` }]) {
      expect(isRecordRead(c)).toBe(false);
    }
  });
});
