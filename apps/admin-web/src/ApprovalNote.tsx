// What one org admin does not do alone (MVP-4 slice 13c; ADR 0012, OC-3 A; R-159): shown on People and Departments, with
// the reason while there is no structure and so nobody who could approve. The server refuses these on its own routes.
import { get } from "./api";
import { type Overview, STRUCTURE } from "./Structure";

/** The structure's version; 0 while there is none. */
export const structureVersion = async () => (await get<Overview>(STRUCTURE)).version;

export function ApprovalNote({ version }: { version: number }) {
  return (
    <p role="note">
      The holder of the topmost position approves who becomes Quality Manager (MA), top management (MD) or the head of a
      department, and every reactivation that would bring one of these back.{" "}
      {version > 0 ? "Propose it on Structure changes. " : "There is no structure yet, so nobody can approve and the "
        + "server refuses it: the operator makes the first structure on the host, and can set the first Quality Manager "
        + "and top management there. "}
      Taking them away is done here, by one org admin.
    </p>
  );
}
