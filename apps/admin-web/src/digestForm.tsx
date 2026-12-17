// The confirmation form of the MVP-4 screens (slice 12; ADR 0011 (m); R-138 A, R-123, R-152): it shows, in full, the
// digest of the record as the screen loaded it, and sends exactly that digest with the version it belongs to, plus the
// action's own fields if it has any. It decides nothing: the server checks the digest, the version, the state and who
// is asking, and the view shows its refusal. A stale step-up opens the dialog once and the same request is sent once
// more (api.ts).
import type { FormEvent, ReactNode } from "react";

import { post } from "./api";

export type Act = (action: () => Promise<unknown>) => Promise<boolean>;

export function DigestForm({ name, button, digest, version, path, fields, busy, act, onDone, children }: {
  name: string; button: string; digest: string; version: number; path: string;
  fields?: Record<string, string | number>; busy: boolean; act: Act; onDone: (message: string) => void;
  children?: ReactNode }) {
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(path, { ...fields, expected_version: version, digest }))) {
      onDone(`${name}: accepted by the server for version ${String(version)} with digest ${digest}.`);
    }
  }
  return (
    <form aria-label={name} onSubmit={(e) => void submit(e)}>
      <h4>{name}</h4>
      <p>Digest you confirm (version {version}): <code aria-label={`Digest to confirm (${name})`}>{digest}</code></p>
      {children}
      <button type="submit" disabled={busy}>{button}</button>
    </form>
  );
}
