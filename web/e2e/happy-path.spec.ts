import { expect, test, type Page } from "@playwright/test";

async function signUp(page: Page) {
  await page.goto("/sign-up");
  await page.getByLabel("Your name").fill("Asha");
  await page.getByLabel("Email").fill(`e2e-${Date.now()}-${Math.random().toString(36).slice(2, 7)}@example.com`);
  await page.getByLabel("Password").fill("correct horse battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/dashboard/);
}

test("protected pages redirect to sign-in", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/sign-in\?next=%2Fdashboard/);
});

test("invalid phone is rejected with a clear message", async ({ page }) => {
  await signUp(page);
  await page.goto("/settings");
  await page.getByLabel("Phone").fill("12345");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByText(/with its country code/)).toBeVisible();
});

test("sign up → contact → form journey → active on dashboard → extend → cancel", async ({ page }) => {
  page.on("dialog", (dialog) => dialog.accept());
  await signUp(page);

  await page.goto("/contacts");
  await page.getByLabel("Name", { exact: true }).fill("Priya Sharma");
  await page.getByLabel("Phone").fill("+91 98765 43210");
  await page.getByLabel("Relationship").fill("sister");
  await page.getByRole("button", { name: "Add contact" }).click();
  await expect(page.getByText("Priya Sharma")).toBeVisible();

  await page.goto("/journeys/new");
  await page.getByLabel("From", { exact: true }).fill("Office");
  await page.getByLabel("To", { exact: true }).fill("Home");
  await page.getByPlaceholder("45").fill("60");
  await page.getByLabel("If I don't answer, contact").selectOption({ label: "Priya Sharma (sister)" });
  await page.getByRole("button", { name: "Review journey" }).click();
  await expect(page.getByText("NightShift calls you at")).toBeVisible();
  await page.getByRole("button", { name: "Start journey" }).click();

  await expect(page).toHaveURL(/\/journeys\/[0-9a-f-]+$/);
  await expect(page.getByText("active", { exact: true })).toBeVisible();

  await page.goto("/dashboard");
  await expect(page.getByText("On the way to Home")).toBeVisible();
  const arrival = page.locator("dt", { hasText: "Expected arrival" }).locator("+ dd");
  const before = await arrival.textContent();
  await page.getByRole("button", { name: "+20 min" }).click();
  await expect(page.getByText("Added 20 minutes.")).toBeVisible();
  await expect(arrival).not.toHaveText(before ?? "");

  await page.getByRole("button", { name: "Cancel journey" }).click();
  await expect(page.getByText("No journey in progress.")).toBeVisible();
  await expect(page.getByText("cancelled", { exact: true })).toBeVisible();
});

test("dashboard updates live when the journey changes elsewhere", async ({ page, context }) => {
  await signUp(page);
  const csrf = (await context.cookies()).find((c) => c.name === "ns_csrf")!.value;
  const headers = { "x-csrf-token": csrf };
  const contact = await (await page.request.post("/api/v1/contacts", { headers, data: { name: "Priya", phone_e164: "+919876543210" } })).json();
  const draft = await (
    await page.request.post("/api/v1/journeys/drafts", {
      headers,
      data: { origin_label: "Office", destination_label: "Home", expected_duration_min: 60, escalation_contact_id: contact.id },
    })
  ).json();
  const id = draft.journey.id;
  await page.request.post(`/api/v1/journeys/${id}/confirm`, { headers });

  await page.goto("/dashboard");
  const arrival = page.locator("dt", { hasText: "Expected arrival" }).locator("+ dd");
  const before = await arrival.textContent();
  await page.request.post(`/api/v1/journeys/${id}/changes`, { headers, data: { changes: [{ type: "extend_eta", params: { minutes: 30 } }] } });
  await expect(arrival).not.toHaveText(before ?? "", { timeout: 2_000 });

  // Only the calling service can escalate; the dashboard shows it distinctly.
  await page.request.post(`${process.env.API_ORIGIN ?? "http://localhost:8000"}/internal/v1/journeys/${id}/escalate`, {
    headers: { authorization: "Bearer dev-token-1" },
    data: { reason: "missed_checkins" },
  });
  await expect(page.getByText("escalated", { exact: true })).toBeVisible({ timeout: 2_000 });
});
