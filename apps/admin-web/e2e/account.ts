// Signs in a fresh synthetic org admin from the test-only bootstrap (test mode only; MVP-1 slice 10b, R-71).
import { expect, type APIRequestContext, type Page } from "@playwright/test";

import { totpForSubmit } from "./totp";

export type Account = { email: string; password: string; totp_secret: string };

/** A fresh synthetic org admin; `role` gives it another QMS role than VIEWER (MA: an author and approver, 10f);
 * `delegation` also declares a delegation from it (MVP-3 slice 8, R-123), which the approval services refuse;
 * `topmost` makes it the holder of the topmost position of the structure, and no org admin (MVP-4 slice 13b, R-158);
 * `accountAdmin` makes it an account admin (IT admin), and no org admin (MVP-4 slice 14a, R-160). */
export async function bootstrap(request: APIRequestContext, role?: string, delegation?: boolean,
  topmost?: boolean, accountAdmin?: boolean): Promise<Account> {
  const data = { ...(role ? { role } : {}), ...(delegation ? { delegation } : {}), ...(topmost ? { topmost } : {}),
    ...(accountAdmin ? { account_admin: true } : {}) };
  const boot = await request.post("/api/v1/test/bootstrap", Object.keys(data).length > 0 ? { data } : {});
  expect(boot.status()).toBe(200);
  return (await boot.json()) as Account;
}

export async function signIn(page: Page, account: Account): Promise<void> {
  await page.goto("/");
  await expect(page.getByText("Not signed in.")).toBeVisible();
  await page.getByLabel("Email").fill(account.email);
  await page.getByLabel("Password").fill(account.password);
  await page.getByLabel("Authenticator code").fill(await totpForSubmit(account.totp_secret));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/^Signed in as E2E Admin /)).toBeVisible();
}
