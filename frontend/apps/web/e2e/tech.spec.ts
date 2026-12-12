import { expect, test } from "@playwright/test";
import { demo, login } from "./helpers";

// Runs after owner.spec (workers: 1, alphabetical by project order): the job is assigned to Dave by then.
test("technician sees the assigned job on /tech and completes it", async ({ page }) => {
  const d = demo();
  await login(page, "Acme Garage Doors", "Dave Miller");
  await expect(page).toHaveURL(/\/tech/);
  const card = page.getByTestId("tech-job").filter({ hasText: d.customer });
  await expect(card).toBeVisible();
  await card.click();
  await expect(page.getByText("Side gate code 4321")).toBeVisible();
  await page.getByRole("button", { name: "On my way" }).click();
  await expect(page.getByText("dispatched")).toBeVisible();
  await page.getByRole("button", { name: "Start job" }).click();
  await expect(page.getByText("in progress")).toBeVisible();
  await page.getByLabel("Invoice amount ($)").fill("320");
  await page.getByRole("button", { name: "Complete" }).click();
  await expect(page.getByText("completed")).toBeVisible();
  await expect(page.getByText("Invoiced $320")).toBeVisible();
});
