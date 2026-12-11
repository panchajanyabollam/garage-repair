import { expect, test } from "@playwright/test";
import { demo, login } from "./helpers";

test("owner sees the call with audio, transcript and summary, then edits and assigns the job", async ({ page }) => {
  const d = demo();
  await login(page, "Acme Garage Doors", "Alice Acme");
  await expect(page.getByText("Calls today")).toBeVisible();

  await page.getByRole("link", { name: "Calls", exact: true }).click();
  await page.goto(`/app/calls/${d.call_id}`);
  await expect(page.getByTestId("call-summary")).toContainText(d.customer);
  await expect(page.getByTestId("call-transcript")).toContainText("opener stopped working");
  const audio = page.getByTestId("call-audio");
  await expect(audio).toBeVisible();
  const src = await audio.getAttribute("src");
  expect(src).toBeTruthy();
  const res = await page.request.get(src!);
  expect(res.status()).toBe(200);
  expect(res.headers()["content-type"]).toContain("audio");
  // the browser can load it (duration known once metadata loads)
  await expect
    .poll(() => audio.evaluate((el: HTMLAudioElement) => el.duration), { timeout: 10_000 })
    .toBeGreaterThan(0.5);

  await page.getByRole("link", { name: "Job sheet" }).click();
  const row = page.getByTestId("job-row").filter({ hasText: d.customer });
  await row.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Technician").selectOption({ label: "Dave Miller" });
  await page.getByLabel("Notes").fill("Side gate code 4321");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(row.getByTestId("job-tech")).toHaveText("Dave Miller");

  await page.getByRole("link", { name: "Billing" }).click();
  await expect(page.getByText("Minutes used")).toBeVisible();
});
