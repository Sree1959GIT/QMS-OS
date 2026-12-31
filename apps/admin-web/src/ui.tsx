// Shared pieces of the screens (MVP-1 slice 10). Errors show the status and the server's detail only (R-72; api.ts
// already makes 403 and 404 generic); a review or approval refusal the server names (R-123) is shown as refused, with
// its code. The select lists only offer values; the server validates every one of them.
import { useCallback, useState } from "react";

import { type ApiError, isRefusal } from "./api";

export const ROLES = ["MA", "AUDITOR", "AUDITEE", "MD", "VIEWER"];
export const LEVELS = ["public", "internal", "confidential"];
export const KINDS = ["department", "person", "project"];
export const SCOPES = ["all", "member"];
/** Mode `live` in words (R-170, R-171): there is one live test mailbox, and it holds invented messages only. */
export const LIVE_MODE = "live test mailbox (invented messages only)";

export function ErrorMessage({ error }: { error: ApiError | null }) {
  if (error && isRefusal(error)) {
    return <p role="alert">Refused by the server ({error.reason}, {error.status}): {error.detail}</p>;
  }
  return error ? <p role="alert">Error {error.status}: {error.detail}</p> : null;
}

/**
 * The screens' data: `rows` holds what the last response contained and nothing else; every successful action is
 * followed by a fresh load, so no data or permission is kept between requests.
 */
export function useRows<T>(load: () => Promise<T>) {
  const [rows, setRows] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    try {
      setRows(await load());
      setError(null);
    } catch (err) {
      setRows(null);
      setError(err as ApiError);
    }
  }, [load]);

  const act = useCallback(async (action: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await reload();
      return true;
    } catch (err) {
      setError(err as ApiError);          // no reload: a cancelled step-up must not open the dialog again
      return false;
    } finally {
      setBusy(false);
    }
  }, [reload]);

  return { rows, error, setError, busy, reload, act };
}

export function Select({ label, value, options, onChange, allowNone }: { label: string; value: string;
  options: { value: string; text: string }[]; onChange: (v: string) => void; allowNone?: string }) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {allowNone !== undefined && <option value="">{allowNone}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
      </select>
    </label>
  );
}

/** One value per line, exactly as typed; empty lines are left out. The server checks every value. */
export function typedLines(raw: string): string[] {
  return raw.split("\n").filter((line) => line !== "");
}

export const plain = (values: string[]) => values.map((v) => ({ value: v, text: v }));
