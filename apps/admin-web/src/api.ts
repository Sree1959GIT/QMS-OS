// The only place the UI talks to the API (docs/adr/0007-admin-web-frontend.md, R-67, R-68, R-72).
// Same origin only; the session cookie is HttpOnly and never visible here. The CSRF token is held in this module's
// memory only (never localStorage or sessionStorage) and recovered from GET /api/v1/auth/session after a reload.
// Hints decide nothing: every action is checked again by the server.
// Step-up (R-67): a 401 `step_up_required` asks the registered handler (the TOTP dialog) once and retries the
// request once; a second refusal is returned as an error. Nothing about the code is kept here.
// Refusals (MVP-3 slice 8, R-123): a 403 is generic ("Not available.", R-72) unless the server names one of the review
// and approval refusals in REFUSALS; those routes read the record first, so the code reveals nothing the person could
// not read. A 404 is always generic. The complaint, CAPA and message draft routes (MVP-4; R-146, R-147) name their
// refusals the same way, so their codes are listed too (slice 12, R-152).

export type Hints = { org_admin: boolean; account_admin: boolean; workflow_author: boolean;
  position_holder: boolean; connection_approver: boolean };

export type SessionInfo = {
  user: { id: number; name: string; email: string; role: string };
  step_up_fresh: boolean;
  hints: Hints;
  csrf_token: string | null;
};

export type ApiError = { status: number; detail: string; reason?: string };

/** The refusals the server decides and names (R-86, R-101, R-123; complaints, CAPAs and drafts: R-146, R-147). */
export const REFUSALS = ["self", "not_qualified", "delegation", "digest_mismatch", "source_not_approved",
  "skill_not_approved", "stale_version", "wrong_state", "not_verified", "capa_open",
  // changes to the organisation's structure (MVP-4 slice 13b, R-158)
  "own_line", "names_self", "not_topmost_holder", "it_admin", "topmost", "loop", "overlap", "conflict",
  "position_closed", "expired", "proposer_not_allowed",
  // who gets a role or heads a department (MVP-4 slice 13c, R-159)
  "needs_approval", "no_structure", "separate_roles", "not_under_topmost",
  // approval of technical connections up the reporting line (MVP-4 slice 14a, R-160)
  "quality_role", "no_right_to_propose", "no_approver", "limits_not_set", "not_your_turn", "reports_to_proposer",
  "lapsed", "void", "paused"];

export function isRefusal(error: ApiError | null): boolean {
  return Boolean(error?.reason && REFUSALS.includes(error.reason));
}

/** Shows the step-up dialog; resolves true once the server accepted a code, false if the person cancelled. */
export type StepUpHandler = () => Promise<boolean>;

let csrfToken: string | null = null;
let stepUpHandler: StepUpHandler | null = null;

/** Only for tests: forget the in-memory token, as a page reload would. */
export function forgetCsrfToken(): void {
  csrfToken = null;
}

export function setStepUpHandler(handler: StepUpHandler | null): void {
  stepUpHandler = handler;
}

async function errorOf(r: Response): Promise<ApiError> {
  // R-72: show the server's status and detail only; 404 and 403 are generic and reveal nothing more, except a 403 that
  // names a review or approval refusal (R-123), shown with its code and the server's detail.
  const generic = { status: r.status, detail: "Not available." };
  if (r.status === 404) {
    return generic;
  }
  try {
    const body = (await r.json()) as { detail?: unknown; reason?: unknown };
    const reason = typeof body.reason === "string" ? body.reason : undefined;
    if (r.status === 403) {
      return reason && REFUSALS.includes(reason) && typeof body.detail === "string"
        ? { status: r.status, detail: body.detail, reason } : generic;
    }
    const detail = typeof body.detail === "string" ? body.detail : "The request was not accepted.";
    return reason ? { status: r.status, detail, reason } : { status: r.status, detail };
  } catch {
    return r.status === 403 ? generic : { status: r.status, detail: "The request was not accepted." };
  }
}

type Method = "GET" | "POST" | "PATCH";

function send(method: Method, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (csrfToken) {
      headers["X-QMS-CSRF"] = csrfToken;
    }
  }
  return fetch(path, { method, credentials: "same-origin", headers,
    body: method === "GET" ? undefined : JSON.stringify(body ?? {}) });
}

async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
  let r = await send(method, path, body);
  if (r.status === 401) {
    const error = await errorOf(r);
    if (error.reason !== "step_up_required" || !stepUpHandler || !(await stepUpHandler())) {
      throw error;
    }
    r = await send(method, path, body);              // the one retry
  }
  if (!r.ok) {
    throw await errorOf(r);
  }
  return (await r.json()) as T;
}

/** The signed-in person, or null when nobody is signed in. Refreshes the in-memory CSRF token. */
export async function loadSession(): Promise<SessionInfo | null> {
  const r = await fetch("/api/v1/auth/session", { credentials: "same-origin" });
  if (r.status === 401) {
    csrfToken = null;
    return null;
  }
  if (!r.ok) {
    throw await errorOf(r);
  }
  const info = (await r.json()) as SessionInfo;
  csrfToken = info.csrf_token;
  return info;
}

/** Sign in with email, password and a current authenticator code (R-3). Keeps the CSRF token in memory. */
export async function signIn(email: string, password: string, code: string): Promise<void> {
  const r = await send("POST", "/api/v1/auth/login", { email, password, code });
  if (!r.ok) {
    throw await errorOf(r);
  }
  csrfToken = ((await r.json()) as { csrf_token: string }).csrf_token;
}

/** End the session on the server and forget the in-memory token, whatever the server answered. */
export async function signOut(): Promise<void> {
  try {
    const r = await send("POST", "/api/v1/auth/logout");
    if (!r.ok && r.status !== 401) {
      throw await errorOf(r);
    }
  } finally {
    csrfToken = null;
  }
}

/** Confirm with a current authenticator code; the code is sent once and not kept. */
export async function stepUp(code: string): Promise<void> {
  const r = await send("POST", "/api/v1/auth/step-up", { code });
  if (!r.ok) {
    throw await errorOf(r);
  }
}

export function get<T>(path: string): Promise<T> {
  return request<T>("GET", path);
}

/** An unsafe request with the in-memory CSRF token. */
export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>("POST", path, body);
}

/** A partial update with the in-memory CSRF token; only the fields in `body` change. */
export function patch<T>(path: string, body: unknown): Promise<T> {
  return request<T>("PATCH", path, body);
}
