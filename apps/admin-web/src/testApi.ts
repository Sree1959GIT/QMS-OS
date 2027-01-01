// Support for the component tests of the MVP-4 screens (slice 12): a fetch stub that records every request, and the
// check that each one is a request the screens may make (mvp4Screens.json, which apps/api/tests/test_mvp4_screens.py
// checks against the API's own routes). Not imported by the application.
import { vi } from "vitest";

import screens from "./mvp4Screens.json" with { type: "json" };

export type Reply = { status: number; body: unknown };
export type Call = { method: string; path: string; body: unknown; csrf: string | null };

export const ok = (body: unknown): Reply[] => [{ status: 200, body }];
export const refusal = (status: number, detail: string, reason?: string): Reply[] =>
  [{ status, body: reason === undefined ? { detail } : { detail, reason } }];
export const STALE: Reply = { status: 401, body: { detail: "confirm with a current authenticator code",
  reason: "step_up_required" } };

export const session = (orgAdmin: boolean, positionHolder = false) => ({ user: { id: 9, name: "Fixture Person",
  email: "person@fixture-org.example", role: "VIEWER" }, step_up_fresh: false,
  hints: { org_admin: orgAdmin, account_admin: false, workflow_author: false, position_holder: positionHolder,
    connection_approver: false },
  csrf_token: "token-from-the-session" });

/** A fetch stub keyed by "METHOD path" (the last reply repeats); records every call with its body and CSRF header. */
export function stubApi(replies: Record<string, Reply[]>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    calls.push({ method, path, body: init.body === undefined ? undefined : JSON.parse(init.body as string) as unknown,
      csrf: headers["X-QMS-CSRF"] ?? null });
    const queue = replies[`${method} ${path}`];
    if (!queue || queue.length === 0) {
      return new Response(JSON.stringify({ detail: `unexpected ${method} ${path}` }), { status: 500 });
    }
    const reply = (queue.length > 1 ? queue.shift() : queue[0]) as Reply;
    return new Response(JSON.stringify(reply.body), { status: reply.status });
  }));
  return calls;
}

const ROUTES = new RegExp(`^(${screens.routes.map((r) => r.replaceAll("{id}", "[0-9]+").replaceAll("{name}", "[a-z]+")).join("|")})$`);

/** The one query any of these screens sends: the page of a scope's proposals (R-172). */
const PAGED = /^(GET \/api\/v1\/mailbox-scopes\/[0-9]+\/proposals)\?before=[1-9][0-9]*$/;

/** The requests that are neither on the MVP-4 screens' list nor the shell's own sign-in and step-up requests. */
export function unlisted(calls: Call[]): string[] {
  return calls.map((c) => `${c.method} ${c.path}`.replace(PAGED, "$1"))
    .filter((r) => !ROUTES.test(r) && r !== "GET /api/v1/auth/session" && r !== "POST /api/v1/auth/step-up");
}

export const posts = (calls: Call[]) => calls.filter((c) => c.method !== "GET");
