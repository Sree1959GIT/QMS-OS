// Read-only record screens (MVP-3 slice 7; ADR 0010 (h); R-112 A, R-122): controlled documents and their revisions,
// skill versions with their review flags, and Hermes role profiles. Each screen calls only GET routes that the
// signed-in person can call directly, with the same session and the same server checks (RECORD_ROUTES below); the
// server leaves out every row the person may not read, and a record the person may not (or no longer) read is a 404,
// shown generically (R-72). People and departments are shown by id and dates as the server sends them (ISO dates, UTC
// times): no other route is called to name them. Every digest is shown in full, never shortened. There is no action,
// form or write request here: review and approve on these screens are slice 8 (R-112 B). Nothing is kept: every list
// and every opened record is loaded again from the server.
import { useCallback, useEffect, useState } from "react";

import { get } from "./api";
import { ErrorMessage, useRows } from "./ui";

export const DOCS = "/api/v1/documents";
export const SKILLS = "/api/v1/skills/versions";
export const PROFILES = "/api/v1/agent-role-profiles";
/** The only requests these screens make: the lists and the single reads, all GET (tested). */
export const RECORD_ROUTES = [DOCS, `${DOCS}/{id}`, SKILLS, `${SKILLS}/{id}`, PROFILES, `${PROFILES}/{id}`];

type Id = number;
type When = string | null;

export type DocumentRow = { id: Id; doc_ref: string; title: string; owning_department_id: Id;
  classification: string; status: string; created_by_id: Id; created_at: string; obsoleted_at: When;
  in_effect_on: string; in_effect_revision_id: Id | null };
export type RevisionRow = { id: Id; document_id: Id; revision_label: string; status: string; submitted: boolean;
  effective_date: When; expiry_date: When; classification: string; evidence_sha256: string; mime_type: string;
  digest: string | null; submitted_by_id: Id | null; submitted_at: When; superseded_by_revision_id: Id | null;
  created_by_id: Id; created_at: string };
export type Obsoletion = { id: Id; document_id: Id; revision_id: Id; reason: string; proposed_by_id: Id;
  proposed_at: string; digest: string; approver_id: Id | null; approved_at: When; status: string };
export type DocumentDetail = DocumentRow & { revisions: RevisionRow[]; obsoletion: Obsoletion | null };

export type Manifest = { purpose: string; triggers: string[]; process_owner: { person_id: Id };
  source_document: { document_id: Id; doc_ref: string };
  source_revision: { revision_id: Id; revision_label: string; digest: string }; prohibited_actions: string[];
  approval_points: string[]; tests: { question: string; expected: string }[]; allowed_data_class: string;
  review_due: string };
export type SkillVersion = { id: Id; skill_id: Id; skill_key: string; title: string; version_no: number;
  status: string; manifest: Manifest; digest: string; created_by_id: Id; created_at: string;
  reviewed_by_id: Id | null; reviewed_at: When; approved_by_id: Id | null; approved_at: When; retired_at: When;
  superseded_by_version_id: Id | null;
  review_flags: { reason: string; source_revision_id: Id; flagged_at: string }[] };

export type RoleProfile = { id: Id; profile_key: string; version_no: number; status: string; purpose: string;
  max_classification: string; skill_version_ids: Id[]; digest: string; created_by_id: Id; created_at: string;
  reviewed_by_id: Id | null; reviewed_at: When; approved_by_id: Id | null; approved_at: When; retired_at: When;
  superseded_by_profile_id: Id | null };

/** A value as the server sent it; a missing one as a dash. */
const show = (v: string | number | null | undefined): string => (v === null || v === undefined ? "—" : String(v));
const listOf = (items: (string | number)[]) => (items.length === 0 ? "none" : items.join("; "));

/** The full digest (64 hexadecimal characters), or that there is none yet (a draft revision not submitted). */
function Digest({ value, label }: { value: string | null; label: string }) {
  return value ? <code aria-label={label}>{value}</code> : <span aria-label={label}>none (not submitted)</span>;
}

function useOpen() {
  const [open, setOpen] = useState<Id | null>(null);
  return { open, setOpen };
}

// ---------- documents and revisions ----------

function revisionStatus(r: RevisionRow): string {
  return r.status === "draft" && r.submitted ? "draft (submitted)" : r.status;
}

function DocumentView({ id }: { id: Id }) {
  const load = useCallback(() => get<DocumentDetail>(`${DOCS}/${id}`), [id]);
  const { rows: d, error, reload } = useRows(load);
  useEffect(() => { void reload(); }, [reload]);
  return (
    <article aria-label={`Document ${id}`}>
      <h3>Document {d ? d.doc_ref : id}</h3>
      <ErrorMessage error={error} />
      {d && (
        <>
          <dl aria-label="Document details">
            <dt>Title</dt><dd>{d.title}</dd>
            <dt>Status</dt><dd>{d.status}</dd>
            <dt>Classification</dt><dd>{d.classification}</dd>
            <dt>Owning department</dt><dd>{d.owning_department_id}</dd>
            <dt>Created</dt><dd>{d.created_at} by person {d.created_by_id}</dd>
            <dt>Obsoleted</dt><dd>{show(d.obsoleted_at)}</dd>
            <dt>In effect on {d.in_effect_on}</dt><dd>{d.in_effect_revision_id === null ? "no revision"
              : `revision id ${String(d.in_effect_revision_id)}`}</dd>
          </dl>
          {d.revisions.length === 0 ? <p>No revision you may read.</p> : (
            <table aria-label="Revisions">
              <thead><tr><th>Revision</th><th>Status</th><th>Effective</th><th>Expiry</th><th>Classification</th>
                <th>Submitted</th><th>Superseded by</th><th>Digest</th><th>Original (SHA-256)</th></tr></thead>
              <tbody>
                {d.revisions.map((r) => (
                  <tr key={r.id}>
                    <td>{r.revision_label} (id {r.id})</td><td>{revisionStatus(r)}</td><td>{show(r.effective_date)}</td>
                    <td>{show(r.expiry_date)}</td><td>{r.classification}</td><td>{show(r.submitted_at)}</td>
                    <td>{show(r.superseded_by_revision_id)}</td>
                    <td><Digest value={r.digest} label={`Digest of revision ${r.revision_label}`} /></td>
                    <td><code aria-label={`Original of revision ${r.revision_label}`}>{r.evidence_sha256}</code></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {d.obsoletion && (
            <dl aria-label="Obsoletion">
              <dt>Obsoletion</dt><dd>{d.obsoletion.status}, revision id {d.obsoletion.revision_id}</dd>
              <dt>Reason</dt><dd>{d.obsoletion.reason}</dd>
              <dt>Proposed</dt><dd>{d.obsoletion.proposed_at} by person {d.obsoletion.proposed_by_id}</dd>
              <dt>Approved</dt><dd>{show(d.obsoletion.approved_at)} by person {show(d.obsoletion.approver_id)}</dd>
              <dt>Digest</dt><dd><Digest value={d.obsoletion.digest} label="Digest of the obsoletion" /></dd>
            </dl>
          )}
        </>
      )}
    </article>
  );
}

export function Documents() {
  const load = useCallback(() => get<DocumentRow[]>(DOCS), []);
  const { rows, error, reload } = useRows(load);
  const { open, setOpen } = useOpen();
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label="Documents">
      <h2>Documents</h2>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>No document you may read.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="Document list">
          <thead><tr><th>Reference</th><th>Title</th><th>Status</th><th>Classification</th><th>Department</th>
            <th>Created</th><th>Obsoleted</th><th>In effect</th><th /></tr></thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d.id}>
                <td>{d.doc_ref}</td><td>{d.title}</td><td>{d.status}</td><td>{d.classification}</td>
                <td>{d.owning_department_id}</td><td>{d.created_at}</td><td>{show(d.obsoleted_at)}</td>
                <td>{d.in_effect_revision_id === null ? `none on ${d.in_effect_on}`
                  : `revision id ${String(d.in_effect_revision_id)} on ${d.in_effect_on}`}</td>
                <td><button type="button" aria-label={`Open document ${d.doc_ref}`} onClick={() => setOpen(d.id)}>
                  Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open !== null && <DocumentView key={open} id={open} />}
    </section>
  );
}

// ---------- skill versions ----------

function SkillVersionView({ id }: { id: Id }) {
  const load = useCallback(() => get<SkillVersion>(`${SKILLS}/${id}`), [id]);
  const { rows: v, error, reload } = useRows(load);
  useEffect(() => { void reload(); }, [reload]);
  const m = v?.manifest;
  return (
    <article aria-label={`Skill version ${id}`}>
      <h3>Skill version {id}</h3>
      <ErrorMessage error={error} />
      {v && m && (
        <dl aria-label="Skill version details">
          <dt>Skill</dt><dd>{v.skill_key}: {v.title}, version {v.version_no}</dd>
          <dt>Status</dt><dd>{v.status}</dd>
          <dt>Digest</dt><dd><Digest value={v.digest} label="Digest" /></dd>
          <dt>Allowed data class</dt><dd>{m.allowed_data_class}</dd>
          <dt>Review due</dt><dd>{m.review_due}</dd>
          <dt>Purpose</dt><dd>{m.purpose}</dd>
          <dt>Triggers</dt><dd>{listOf(m.triggers)}</dd>
          <dt>Process owner</dt><dd>person {m.process_owner.person_id}</dd>
          <dt>Source</dt><dd>{m.source_document.doc_ref} revision {m.source_revision.revision_label} (id
            {" "}{m.source_revision.revision_id}), digest <code aria-label="Source revision digest">
            {m.source_revision.digest}</code></dd>
          <dt>Prohibited actions</dt><dd>{listOf(m.prohibited_actions)}</dd>
          <dt>Approval points</dt><dd>{listOf(m.approval_points)}</dd>
          <dt>Tests</dt><dd>{listOf(m.tests.map((t) => `${t.question} → ${t.expected}`))}</dd>
          <dt>Proposed</dt><dd>{v.created_at} by person {v.created_by_id}</dd>
          <dt>Reviewed</dt><dd>{show(v.reviewed_at)} by person {show(v.reviewed_by_id)}</dd>
          <dt>Approved</dt><dd>{show(v.approved_at)} by person {show(v.approved_by_id)}</dd>
          <dt>Retired</dt><dd>{show(v.retired_at)}, superseded by {show(v.superseded_by_version_id)}</dd>
          <dt>Review flags</dt><dd>{listOf(v.review_flags.map((f) =>
            `${f.reason} (source revision id ${String(f.source_revision_id)}, ${f.flagged_at})`))}</dd>
        </dl>
      )}
    </article>
  );
}

export function SkillVersions() {
  const load = useCallback(() => get<SkillVersion[]>(SKILLS), []);
  const { rows, error, reload } = useRows(load);
  const { open, setOpen } = useOpen();
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label="Skill versions">
      <h2>Skill versions</h2>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>No skill version you may read.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="Skill version list">
          <thead><tr><th>Id</th><th>Skill</th><th>Version</th><th>Status</th><th>Allowed data class</th>
            <th>Review due</th><th>Proposed</th><th>Approved</th><th>Review flags</th><th>Digest</th><th /></tr></thead>
          <tbody>
            {rows.map((v) => (
              <tr key={v.id}>
                <td>{v.id}</td><td>{v.skill_key}</td><td>{v.version_no}</td><td>{v.status}</td>
                <td>{v.manifest.allowed_data_class}</td><td>{v.manifest.review_due}</td><td>{v.created_at}</td>
                <td>{show(v.approved_at)}</td><td>{listOf(v.review_flags.map((f) => f.reason))}</td>
                <td><Digest value={v.digest} label={`Digest of skill version ${String(v.id)}`} /></td>
                <td><button type="button" aria-label={`Open skill version ${String(v.id)}`}
                  onClick={() => setOpen(v.id)}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open !== null && <SkillVersionView key={open} id={open} />}
    </section>
  );
}

// ---------- role profiles ----------

function RoleProfileView({ id }: { id: Id }) {
  const load = useCallback(() => get<RoleProfile>(`${PROFILES}/${id}`), [id]);
  const { rows: p, error, reload } = useRows(load);
  useEffect(() => { void reload(); }, [reload]);
  return (
    <article aria-label={`Role profile ${id}`}>
      <h3>Role profile {id}</h3>
      <ErrorMessage error={error} />
      {p && (
        <dl aria-label="Role profile details">
          <dt>Profile</dt><dd>{p.profile_key}, version {p.version_no}</dd>
          <dt>Status</dt><dd>{p.status}</dd>
          <dt>Digest</dt><dd><Digest value={p.digest} label="Digest" /></dd>
          <dt>Ceiling (classification)</dt><dd>{p.max_classification}</dd>
          <dt>Purpose</dt><dd>{p.purpose}</dd>
          <dt>Skill versions</dt><dd>{listOf(p.skill_version_ids)}</dd>
          <dt>Proposed</dt><dd>{p.created_at} by person {p.created_by_id}</dd>
          <dt>Reviewed</dt><dd>{show(p.reviewed_at)} by person {show(p.reviewed_by_id)}</dd>
          <dt>Approved</dt><dd>{show(p.approved_at)} by person {show(p.approved_by_id)}</dd>
          <dt>Retired</dt><dd>{show(p.retired_at)}, superseded by {show(p.superseded_by_profile_id)}</dd>
        </dl>
      )}
    </article>
  );
}

export function RoleProfiles() {
  const load = useCallback(() => get<RoleProfile[]>(PROFILES), []);
  const { rows, error, reload } = useRows(load);
  const { open, setOpen } = useOpen();
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label="Role profiles">
      <h2>Role profiles</h2>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>No role profile you may read.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="Role profile list">
          <thead><tr><th>Id</th><th>Profile</th><th>Version</th><th>Status</th><th>Ceiling</th><th>Skill versions</th>
            <th>Proposed</th><th>Approved</th><th>Digest</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td>{p.id}</td><td>{p.profile_key}</td><td>{p.version_no}</td><td>{p.status}</td>
                <td>{p.max_classification}</td><td>{listOf(p.skill_version_ids)}</td><td>{p.created_at}</td>
                <td>{show(p.approved_at)}</td>
                <td><Digest value={p.digest} label={`Digest of role profile ${String(p.id)}`} /></td>
                <td><button type="button" aria-label={`Open role profile ${String(p.id)}`}
                  onClick={() => setOpen(p.id)}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open !== null && <RoleProfileView key={open} id={open} />}
    </section>
  );
}
