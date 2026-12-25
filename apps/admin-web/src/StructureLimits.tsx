// The organisation's time limits, working week and holidays (MVP-4 slice 13b; ADR 0012, OC-5 A; R-154, R-158). Nothing is
// set until the organisation has saved it: the form offers the suggested 3 and 7 days, no working week and no time zone
// (slice 14a, R-160: one zone for the organisation, which every date, working day and holiday follows). A change is
// proposed here by an org admin and approved on "Structure changes" by the holder of the topmost position.
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Act } from "./digestForm";
import { type Overview, STRUCTURE } from "./Structure";
import { weekdays } from "./StructureChanges";
import { ErrorMessage, Select, plain, useRows } from "./ui";

const CHANGES = `${STRUCTURE}/changes`;
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SENT = "Proposed. The holder of the topmost position decides.";
type Props = { overview: Overview; busy: boolean; act: Act; onDone: (message: string) => void };

function LimitsForm({ overview, busy, act, onDone }: Props) {
  const now = overview.limits;
  const [step, setStep] = useState(String(now?.step_limit_days ?? overview.suggested.step_limit_days));
  const [use, setUse] = useState(String(now?.use_limit_days ?? overview.suggested.use_limit_days));
  const [week, setWeek] = useState(now?.working_week ?? "0000000");
  const [zone, setZone] = useState(now?.time_zone ?? "");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(CHANGES, { kind: "set_limits", fields: { step_limit_days: Number(step),
      use_limit_days: Number(use), working_week: week, time_zone: zone } }))) onDone(SENT);
  }
  return (
    <form aria-label="Propose time limits" onSubmit={(e) => void submit(e)}>
      <h3>Propose time limits and a working week</h3>
      <label>Working days for each approving step
        <input type="number" min={1} max={30} required value={step} onChange={(e) => setStep(e.target.value)} /></label>
      <label>Calendar days to use an approval
        <input type="number" min={1} max={30} required value={use} onChange={(e) => setUse(e.target.value)} /></label>
      <fieldset>
        <legend>Working week</legend>
        {DAYS.map((d, i) => (
          <label key={d}><input type="checkbox" checked={week[i] === "1"} onChange={(e) =>
            setWeek(week.slice(0, i) + (e.target.checked ? "1" : "0") + week.slice(i + 1))} />{d}</label>
        ))}
      </fieldset>
      <Select label="Time zone" value={zone} onChange={setZone} allowNone="Choose a time zone"
        options={plain([...new Set([...(zone === "" ? [] : [zone]), "UTC", ...Intl.supportedValuesOf("timeZone")])])} />
      <button type="submit" disabled={busy || !week.includes("1") || zone === ""}>Propose limits</button>
    </form>
  );
}

function HolidaysForm({ overview, busy, act, onDone }: Props) {
  const [add, setAdd] = useState<{ day: string; name: string }[]>([]);
  const [remove, setRemove] = useState<string[]>([]);
  const [day, setDay] = useState("");
  const [name, setName] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(CHANGES, { kind: "set_holidays", fields: { add, remove } }))) {
      setAdd([]);
      setRemove([]);
      onDone(SENT);
    }
  }
  return (
    <form aria-label="Propose holidays" onSubmit={(e) => void submit(e)}>
      <h3>Propose holidays</h3>
      <p>The audit planning counts these holidays too.</p>
      <fieldset>
        <legend>Remove</legend>
        {overview.holidays.length === 0 && "No holiday."}
        {overview.holidays.map((h) => (
          <label key={h.day}><input type="checkbox" checked={remove.includes(h.day)} onChange={(e) =>
            setRemove(e.target.checked ? [...remove, h.day] : remove.filter((d) => d !== h.day))} />
            {h.day} {h.name}</label>
        ))}
      </fieldset>
      <label>Day<input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
      <label>Name<input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></label>
      <button type="button" disabled={day === "" || name.trim() === ""} onClick={() => {
        setAdd([...add.filter((h) => h.day !== day), { day, name }]);
        setDay("");
        setName("");
      }}>Add to the proposal</button>
      {add.length > 0 && <ul aria-label="Holidays to add">{add.map((h) => <li key={h.day}>{h.day} {h.name}{" "}
        <button type="button" aria-label={`Leave out ${h.day}`} onClick={() => setAdd(add.filter((x) => x !== h))}>
          Leave out</button></li>)}</ul>}
      <button type="submit" disabled={busy || add.length + remove.length === 0}>Propose holidays</button>
    </form>
  );
}

export function StructureLimits() {
  const load = useCallback(() => get<Overview>(STRUCTURE), []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState("");
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label="Time limits and holidays">
      <h2>Time limits and holidays</h2>
      <button type="button" onClick={() => { setMessage(""); void reload(); }}>Refresh</button>
      <ErrorMessage error={error} />
      {message && <p role="status">{message}</p>}
      {rows && (
        <>
          {rows.limits ? (
            <p>Each approving step: {rows.limits.step_limit_days} working days. Using an approval:{" "}
              {rows.limits.use_limit_days} calendar days. Working week: {weekdays(rows.limits.working_week)}. Time
              zone: {rows.limits.time_zone ?? "not set: no date can be given and no connection proposed until it is"}.
            </p>
          ) : <p>No time limits, working week or time zone are set. Nothing is assumed in their place.</p>}
          <p>Holidays: {rows.holidays.length === 0 ? "none" : rows.holidays.map((h) => `${h.day} ${h.name}`).join("; ")}.
          </p>
          {rows.may_propose && rows.version > 0 && (
            <>
              <LimitsForm key={`${String(rows.limits?.working_week)} ${String(rows.limits?.time_zone)}`} overview={rows} busy={busy} act={act}
                onDone={setMessage} />
              <HolidaysForm overview={rows} busy={busy} act={act} onDone={setMessage} />
            </>
          )}
        </>
      )}
    </section>
  );
}
