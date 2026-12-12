import { expect, test } from "@playwright/test";
import { demo, login } from "./helpers";

test("office user cannot see billing", async ({ page }) => {
  await login(page, "Acme Garage Doors", "Olivia Office");
  await expect(page.getByRole("link", { name: "Billing" })).toHaveCount(0);
  await page.goto("/app/billing");
  await expect(page.getByTestId("billing-denied")).toBeVisible();
});

test("another company sees nothing of Acme", async ({ page }) => {
  const d = demo();
  await login(page, "Solo Sam's Doors", "Sam Solo");
  await page.goto("/app/calls");
  await expect(page.getByText("Calls", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(d.customer)).toHaveCount(0);
  await page.goto(`/app/calls/${d.call_id}`);
  await expect(page.getByText("Not found")).toBeVisible();
  await page.goto("/app/jobs");
  await expect(page.getByText(d.customer)).toHaveCount(0);
});
