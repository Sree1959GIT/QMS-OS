// The organisation's structure (MVP-4 slice 13b; ADR 0012 (1); R-154, R-158): the positions as an indented list, and one
// position with its holders, deputies, powers and history. A holder of a position sees their own line only; the server
// decides what is shown. An org admin may end a holding or a power here at once; every other change is proposed on
// "Structure changes" and approved by the holder of the topmost position. A position gives no read access and no
// quality approval. The titles are the organisation's own data: none is known here.
import { useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import { show } from "./Records";
import { ErrorMessage, useRows } from "./ui";

export const STRUCTURE = "/api/v1/org/structure";

export type Position = { id: number; title: string; department: string | null; department_id: number | null;
  above_id: number | null; depth: number; topmost: boolean; step_limit_days: number | null; vacant: boolean;
  holding_open: boolean; holder: { id: number; name: string } | null; deputies: { id: number; name: string; ends_at: string }[];
  powers: string[] };
export type Overview = { version: number; all: boolean; may_propose: boolean; may_decide: boolean;
  positions: Position[]; limits: { step_limit_days: number; use_limit_days: number; working_week: string;
    time_zone: string | null } | null;
  suggested: { step_limit_days: number; use_limit_days: number }; holidays: { day: string; name: string }[] };

type Dated = { id: number; starts_at: string; ends_at: string | null; state: "current" | "later" | "ended" };
export type Detail = { id: number; title: string; topmost: boolean; step_limit_days: number | null; created_at: string;
  closed_at: string | null; lines: (Dated & { above_id: number; title: string | null })[];
  holders: (Dated & { person_id: number; name: string })[]; deputies: (Dated & { person_id: number; name: string })[];
  powers: (Dated & { action: string; kind: string })[] };

export const words = (value: string) => value.replaceAll("_", " ");

function Branch({ positions, above, onOpen }: { positions: Position[]; above: number | null;
  onOpen: (id: number) => void }) {
  const here = positions.filter((p) => p.above_id === above);
  return here.length === 0 ? null : (
    <ul>
      {here.map((p) => (
        <li key={p.id} aria-label={p.title}>
          <strong>{p.title}</strong>{p.department && <> ({p.department})</>}:{" "}
          {p.holder ? <>held by {p.holder.name}</> : <em>vacant</em>}
          {p.deputies.map((d) => <span key={`${String(d.id)} ${d.ends_at}`}>; deputy {d.name} until {d.ends_at}</span>)}
          {p.powers.map((w) => <span key={w}>; may {words(w)}</span>)}
          {p.step_limit_days !== null && <>; own time limit {p.step_limit_days} working days</>}{" "}
          <button type="button" aria-label={`Open position ${p.title}`} onClick={() => onOpen(p.id)}>Open</button>
          <Branch positions={positions} above={p.id} onOpen={onOpen} />
        </li>
      ))}
    </ul>
  );
}

function History<T extends Dated>({ name, rows, what, action }: { name: string; rows: T[]; what: (row: T) => string;
  action?: (row: T) => React.ReactNode }) {
  return (
    <>
      <h4>{name}</h4>
      {rows.length === 0 ? <p>None.</p> : (
        <table aria-label={name}>
          <thead><tr><th>{name}</th><th>From</th><th>Until</th><th>State</th>{action && <th />}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}><td>{what(r)}</td><td>{r.starts_at}</td><td>{show(r.ends_at)}</td><td>{r.state}</td>
                {action && <td>{r.state !== "ended" && action(r)}</td>}</tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function PositionView({ id, mayEnd, onChanged }: { id: number; mayEnd: boolean; onChanged: () => void }) {
  const load = useCallback(() => get<Detail>(`${STRUCTURE}/positions/${String(id)}`), [id]);
  const { rows: p, error, busy, reload, act } = useRows(load);
  useEffect(() => { void reload(); }, [reload]);

  async function end(what: "holdings" | "powers", rowId: number) {
    if (await act(() => post(`${STRUCTURE}/${what}/${String(rowId)}/end`, {}))) onChanged();
  }
  const may = mayEnd && p !== null && !p.topmost;
  return (
    <article aria-label="Position">
      <ErrorMessage error={error} />
      {p && (
        <>
          <h3>{p.title}</h3>
          <p>Position {p.id}{p.topmost && ", the topmost position"}; since {p.created_at}
            {p.closed_at && <>; closed {p.closed_at}</>}. Own time limit: {p.step_limit_days === null
              ? "none, the organisation's applies" : `${String(p.step_limit_days)} working days`}.</p>
          {p.topmost && <p>The topmost position itself is changed only by the operator on the host.</p>}
          <History name="Holders" rows={p.holders} what={(h) => h.name} action={may ? (h) => (
            <button type="button" disabled={busy} aria-label={`End the holding of ${h.name} now`}
              onClick={() => void end("holdings", h.id)}>End now (final)</button>) : undefined} />
          <History name="Deputies" rows={p.deputies} what={(d) => d.name} />
          <History name="Powers" rows={p.powers} what={(w) => `may ${w.action} ${words(w.kind)}`} action={may ? (w) => (
            <button type="button" disabled={busy} aria-label={`End the power to ${w.action} ${words(w.kind)} now`}
              onClick={() => void end("powers", w.id)}>End now (final)</button>) : undefined} />
          <History name="Reports to" rows={p.lines}
            what={(ln) => ln.title ?? `position ${String(ln.above_id)}, not in your line`} />
        </>
      )}
    </article>
  );
}

export function Structure() {
  const load = useCallback(() => get<Overview>(STRUCTURE), []);
  const { rows, error, reload } = useRows(load);
  const [openId, setOpenId] = useState<number | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  const vacant = rows?.positions.filter((p) => p.vacant) ?? [];
  return (
    <section aria-label="Structure">
      <h2>Structure</h2>
      <p>Who holds which position and who reports to whom. A position gives no read access and no quality approval.</p>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.version === 0 && <p>No structure yet: the operator makes the first one on the host.</p>}
      {rows && rows.version > 0 && (
        <>
          <p>Version {rows.version}.{!rows.all && " You see your own line only."}</p>
          {vacant.length > 0 && <p>Vacant: {vacant.map((p) => p.title).join("; ")}.</p>}
          <Branch positions={rows.positions} above={null} onOpen={setOpenId} />
          {openId !== null && <PositionView key={openId} id={openId} mayEnd={rows.may_propose}
            onChanged={() => void reload()} />}
        </>
      )}
    </section>
  );
}
