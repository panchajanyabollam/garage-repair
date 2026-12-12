import { expect, type Page } from "@playwright/test";

export type Demo = { call_id: string; job_id: string; customer: string; tenant_id: string };

export function demo(): Demo {
  const raw = process.env.E2E_DEMO;
  if (!raw) throw new Error("set E2E_DEMO to the JSON from `python -m app.cli demo-data --tenant acme`");
  return JSON.parse(raw) as Demo;
}

/** Dev login through the UI: pick the named user in the named company. */
export async function login(page: Page, company: string, user: string) {
  await page.goto("/login");
  const card = page.locator("section", { hasText: company });
  await card.getByRole("button", { name: new RegExp(`^${user}`) }).click();
  await page.waitForURL(/\/(app|tech)/);
  await expect(page.getByText(user).first()).toBeVisible();
}
