// Signed-in people for the browser tests of the MVP-4 screens (slice 12): each a fresh synthetic account from the
// test-only bootstrap in a browser context of its own, with every API request its screens make recorded. Set-up no
// screen offers (writing a draft, registering a complaint) goes through the same API from the signed-in page (`setUp`)
// and is kept out of the record, so that `done` can check the screens' own requests against mvp4Screens.json.
import { type APIRequestContext, type Browser, expect, type Locator, type Page, type Request } from "@playwright/test";

import screens from "../src/mvp4Screens.json" with { type: "json" };
import { type Account, bootstrap, signIn } from "./account";
import { watchCsp } from "./csp";
import { call, type Reply, stepUpIfAsked } from "./workflow";

export const STEP_UP_WINDOW_MS = 35_000;          // apps/api/tests/e2e_server.py
export const HEX64 = /^[0-9a-f]{64}$/;
const ROUTES = new RegExp(`^(${screens.routes.map((r) => r.replaceAll("{id}", "\\d+").replaceAll("{name}", "[a-z]+"))
  .join("|")})$`);
/** The one query any of these screens sends: the page of a scope's proposals (R-172). */
const PAGED = /^\/api\/v1\/mailbox-scopes\/\d+\/proposals\?before=[1-9]\d*$/;

export type Person = { account: Account; id: number; page: Page; signedInAt: number; lastFresh: number;
  requests: Request[]; stepUps: number; recording: boolean; violations: () => Promise<string[]>;
  close: () => Promise<void> };

export async function person(browser: Browser, request: APIRequestContext, role: string,
  topmost = false, accountAdmin = false): Promise<Person> {
  const account = await bootstrap(request, role, false, topmost, accountAdmin);
  const context = await browser.newContext();
  const page = await context.newPage();
  const violations = await watchCsp(page);
  const p: Person = { account, id: 0, page, signedInAt: 0, lastFresh: 0, requests: [], stepUps: 0, recording: false,
    violations, close: () => context.close() };
  page.on("request", (r) => {
    const path = new URL(r.url()).pathname;
    if (!path.startsWith("/api/")) return;
    if (path === "/api/v1/auth/step-up") p.stepUps += 1;
    else if (p.recording) p.requests.push(r);
  });
  page.on("response", (r) => {
    if (new URL(r.url()).pathname === "/api/v1/auth/step-up" && r.ok()) p.lastFresh = Date.now();
  });
  await signIn(page, account);
  p.signedInAt = p.lastFresh = Date.now();
  const session = await call(page, "GET", "/api/v1/auth/session");
  p.id = (session.body.user as { id: number }).id;
  p.recording = true;
  return p;
}

/** Loads the page again, so that the shell asks what this person is offered now; its session request is the shell's. */
export async function reload(p: Person): Promise<void> {
  p.recording = false;
  await p.page.reload();
  await expect(p.page.getByText(/^Signed in as E2E Admin /)).toBeVisible();
  p.recording = true;
}

/** A request made from the signed-in page that is not the screens' own. */
export async function setUp(p: Person, method: string, path: string, body?: unknown): Promise<Reply> {
  p.recording = false;
  try {
    return await call(p.page, method, path, body);
  } finally {
    p.recording = true;
  }
}

export async function setUpOk<T>(p: Person, method: string, path: string, body?: unknown): Promise<T> {
  const r = await setUp(p, method, path, body);
  expect(r.status, `${method} ${path}`).toBe(200);
  return r.body as T;
}

export function open(p: Person, nav: string, title: string): Promise<void> {
  return p.page.getByRole("navigation", { name: nav }).getByRole("button", { name: title, exact: true }).click();
}

export const refused = (within: Locator, reason: string, status: number) => within.getByRole("alert")
  .filter({ hasText: new RegExp(`^Refused by the server \\(${reason}, ${String(status)}\\): .+`) });

/** Presses a button, confirms a step-up if the server asked for one, waits for `outcome`; returns what the screens
 * sent other than reads, each with its JSON body. */
export async function press(p: Person, button: Locator, outcome: Locator): Promise<{ path: string; body: unknown }[]> {
  const before = p.requests.length;
  await button.click();
  await stepUpIfAsked(p.page, p.account, p.signedInAt, outcome);
  return writes(p, before);
}

export function writes(p: Person, from = 0): { path: string; body: unknown }[] {
  return p.requests.slice(from).filter((r) => r.method() !== "GET")
    .map((r) => ({ path: new URL(r.url()).pathname, body: r.postDataJSON() as unknown }));
}

/** Every request the screens made is on their list; nothing in web storage; no CSP violation. */
export async function done(...people: Person[]): Promise<void> {
  for (const p of people) {
    expect(p.requests.length).toBeGreaterThan(0);
    expect(p.requests.map((r) => `${r.method()} ${new URL(r.url()).pathname}`).filter((r) => !ROUTES.test(r)))
      .toEqual([]);
    expect(p.requests.map((r) => new URL(r.url())).filter((u) => u.search !== "" && !PAGED.test(u.pathname + u.search)))
      .toEqual([]);
    expect(await p.page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
    expect(await p.violations()).toEqual([]);
    await p.close();
  }
}
