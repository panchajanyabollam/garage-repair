import { expect, test } from "@playwright/test";

// Phase 7 acceptance (local/CI part): a brand-new company signs up, picks a plan (stand-in Stripe), gets a
// number from the provisioner worker (stand-in Retell), sees forwarding codes and the go-live checklist.
// Going live after the test call is covered by backend tests (tests/integration/test_onboarding_billing.py).
test("new company: signup -> plan -> number -> forwarding codes", async ({ page }) => {
  test.setTimeout(90_000);
  const company = `E2E Doors ${Date.now().toString(36)}`;
  await page.goto("/signup");
  await page.getByLabel("Company name").fill(company);
  await page.getByLabel(/Business phone/).fill("(312) 555-0142");
  await page.getByLabel("Your name").fill("Erin Owner");
  await page.getByLabel("Your email").fill("erin@example.com");
  await page.getByRole("button", { name: "Create my receptionist" }).click();

  const checklist = page.getByRole("list", { name: "Go-live checklist" });
  await expect(checklist).toBeVisible();
  await expect(checklist.locator('[data-step="account"]')).toContainText("done");
  await expect(checklist.locator('[data-step="voice_agents"]')).toContainText("done", { timeout: 30_000 });

  await page.getByRole("button", { name: "Start free trial" }).first().click();
  await expect(page.getByText("Free trial active")).toBeVisible();

  const number = page.getByTestId("dd-number");
  await expect(number).toHaveText(/^\(\d{3}\) \d{3}-\d{4}$/, { timeout: 30_000 });
  await expect(checklist.locator('[data-step="phone_number"]')).toContainText("done");
  await expect(checklist.locator('[data-step="welcome_email"]')).toContainText("done", { timeout: 30_000 });
  await expect(checklist.locator('[data-step="test_call"]')).toContainText("waiting");

  await page.getByLabel("Phone provider").selectOption("att");
  const digits = (await number.textContent())!.replace(/\D/g, "");
  await expect(page.getByTestId("forwarding")).toContainText(`*21*${digits}#`);

  // the new owner lands in the normal dashboard too
  await page.goto("/app");
  await expect(page.getByText("Erin Owner").first()).toBeVisible();
});
