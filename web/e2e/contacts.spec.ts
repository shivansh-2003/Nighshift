import { expect, test, type Page } from "@playwright/test";
import { canReadTexts, inbox, randomPhone, signUp } from "./helpers";

test.skip(!canReadTexts, "needs the API's log: run it with > api.log, or set API_LOG");
test.setTimeout(60_000); // a whole evening, and `next dev` compiles each page on its first visit
test.use({ actionTimeout: 10_000 });

const CODE = /(\d{6}) is your NightShift code/;

async function verifyPhone(page: Page, text: ReturnType<typeof inbox>, phone: string) {
  await page.goto("/settings");
  await page.getByLabel("Phone").fill(phone);
  await page.getByRole("button", { name: "Save profile" }).click();
  await page.getByRole("button", { name: "Text me a code" }).click();
  await page.getByRole("textbox", { name: /^Code/ }).fill(await text(CODE));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText("Your phone is verified.")).toBeVisible();
}

async function addPriya(page: Page) {
  await page.goto("/contacts");
  await page.getByLabel("Name", { exact: true }).fill("Priya");
  await page.getByLabel("Phone").fill(randomPhone());
  await page.getByRole("button", { name: "Add contact" }).click();
  await expect(page.getByText("Not invited")).toBeVisible();
}

async function startJourney(page: Page) {
  await page.goto("/journeys/new");
  await page.getByLabel("From", { exact: true }).fill("Office");
  await page.getByLabel("To", { exact: true }).fill("Home");
  await page.getByPlaceholder("45").fill("60");
  await page.getByLabel("If I don't answer, contact").selectOption({ label: "Priya" });
  await page.getByLabel(/Share my last known location/).check();
  await page.getByRole("button", { name: "Review journey" }).click();
  await page.getByRole("button", { name: "Start journey" }).click();
  await expect(page).toHaveURL(/\/journeys\/[0-9a-f-]+$/);
}

test("a contact agrees, sees an alert with the location, and can stop", async ({ page, context, browser }) => {
  page.on("dialog", (dialog) => dialog.accept());
  await context.grantPermissions(["geolocation"]);
  await context.setGeolocation({ latitude: 12.9756, longitude: 77.6067, accuracy: 20 });
  const text = inbox();
  const phone = randomPhone();
  await signUp(page, "Nila");
  await verifyPhone(page, text, phone);
  await expect(page.getByText("Notify me by")).toHaveCount(0);

  await addPriya(page);
  await page.getByRole("button", { name: "Edit" }).click();
  await expect(page.getByLabel(/Last known location/)).not.toBeChecked(); // sharing a location is a choice
  await page.getByLabel(/Last known location/).check();
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: "Invite" }).click();
  await expect(page.getByText("Waiting for Priya")).toBeVisible();
  await page.getByRole("button", { name: "Remind" }).click();
  await expect(page.getByRole("button", { name: "Remind" })).toHaveCount(0); // once only

  // Priya has no account: another browser, and only the link.
  const priyaContext = await browser.newContext();
  const priya = await priyaContext.newPage();
  priya.on("dialog", (dialog) => dialog.accept());
  const invite = await text(/Nila has asked you[^"]*?(http\S+\/invite#[\w-]+)/);
  await priya.goto(invite);
  await expect(priya.getByRole("heading", { name: /Nila/ })).toBeVisible();
  await expect(priya.getByText(phone.slice(-4))).toBeVisible();
  await expect(priya.locator('meta[name="referrer"]')).toHaveAttribute("content", "no-referrer");
  await priya.getByRole("button", { name: "Accept" }).click();
  await priya.getByRole("textbox", { name: /^Code/ }).fill("000000");
  await priya.getByRole("button", { name: "Confirm" }).click();
  await expect(priya.getByText(/code isn't right/)).toBeVisible();
  await priya.getByRole("textbox", { name: /^Code/ }).fill(await text(CODE));
  await priya.getByRole("button", { name: "Confirm" }).click();
  await expect(priya.getByText("You're an emergency contact for Nila")).toBeVisible();

  await page.reload();
  await expect(page.getByText("Priya is your trusted contact")).toBeVisible();
  await page.getByText("Texts we sent").click();
  await expect(page.getByText("Invitation", { exact: true })).toBeVisible();

  await startJourney(page);
  await expect(page.getByText(/Location on, updated/)).toBeVisible();
  await expect(page.getByText("Only you can see it")).toBeVisible();
  await expect(page.getByText(/Keep this page open/)).toBeVisible();

  await page.getByRole("button", { name: "Hold for SOS" }).press("Enter");
  await page.getByRole("button", { name: "Send SOS" }).click();
  await expect(page.getByText(/alerting Priya/)).toBeVisible();
  await expect(page.getByText("Priya can see your last known location")).toBeVisible();

  const alert = await priyaContext.newPage();
  await alert.goto(await text(/Nila asked for help[^"]*?(http\S+\/alert#[\w-]+)/));
  await expect(alert.getByText(/Nila asked for help/)).toBeVisible();
  await expect(alert.getByText("Home")).toBeVisible();
  await expect(alert.getByRole("link", { name: "Open in Maps" })).toHaveAttribute("href", /12\.9756,77\.6067/);
  await expect(alert.getByText(/just now|minute/)).toBeVisible();
  await expect(alert.getByRole("link", { name: "Call Nila" })).toHaveAttribute("href", `tel:${phone}`);
  await expect(alert.getByRole("link", { name: "Call 112" }).first()).toBeVisible();

  await page.getByRole("button", { name: "Stop sharing" }).click();
  await expect(page.getByText("Location isn't shared for this journey")).toBeVisible();
  await alert.reload();
  await expect(alert.getByText("Location isn't shared for this journey")).toBeVisible();

  await priya.getByRole("button", { name: /Stop being/ }).click();
  await expect(priya.getByText(/has ended/)).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: "Priya can no longer be alerted" })).toBeVisible(); // live, without a reload
  await alert.reload();
  await expect(alert.getByText("This alert has ended")).toBeVisible();
  await expect(alert.getByRole("link", { name: "Call Nila" })).toHaveCount(0);
});

test("an invited contact can't be chosen until they accept, and can say they don't know you", async ({ page, browser }) => {
  page.on("dialog", (dialog) => dialog.accept());
  const text = inbox();
  await signUp(page, "Tara");
  await addPriya(page);
  await page.getByRole("button", { name: "Invite" }).click();
  await expect(page.getByText(/Verify your own phone number first/)).toBeVisible();
  await verifyPhone(page, text, randomPhone());
  await page.goto("/contacts");
  await page.getByRole("button", { name: "Invite" }).click();
  await expect(page.getByText("Waiting for Priya")).toBeVisible();

  await page.goto("/settings");
  await expect(page.locator("option", { hasText: "Priya" })).toBeDisabled();
  await page.goto("/journeys/new");
  await expect(page.getByText(/None of your contacts can be alerted/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Review journey" })).toBeDisabled();

  const priya = await (await browser.newContext()).newPage();
  priya.on("dialog", (dialog) => dialog.accept());
  await priya.goto(await text(/Tara has asked you[^"]*?(http\S+\/invite#[\w-]+)/));
  await priya.getByRole("button", { name: "I don't know this person" }).click();
  await expect(priya.getByText(/You said no/)).toBeVisible();
  await page.goto("/contacts");
  await expect(page.getByText("Priya said no")).toBeVisible();
});

test("a journey works without location permission, and says so", async ({ page }) => {
  await signUp(page);
  await addPriya(page);
  await startJourney(page);
  await expect(page.getByText(/Location is off/)).toBeVisible();
});

test("a broken link says so instead of asking for a sign-in", async ({ page }) => {
  for (const path of ["/invite#nonsense", "/alert#nonsense", "/invite", "/alert"]) {
    await page.goto("about:blank");
    await page.goto(path);
    await expect(page.getByText(/This link (doesn't work|is incomplete)/)).toBeVisible();
  }
});

test("a second link opened in the same tab replaces the first", async ({ page }) => {
  await page.route("**/api/v1/invites/view", (route) => {
    const first = route.request().postDataJSON().token === "first";
    const invite = { state: "open", traveller_name: "Nila", traveller_phone_last4: "1234", contact_name: "Priya", terms_version: 1, expires_at: "2030-01-01T00:00:00Z", offered: { calls: true, journey: true, location: false }, agreed: null };
    return first ? route.fulfill({ json: invite }) : route.fulfill({ status: 404, json: { detail: "This link doesn't work any more." } });
  });
  await page.goto("/invite#first");
  await expect(page.getByRole("heading", { name: /Nila/ })).toBeVisible();
  await page.goto("/invite#second");
  await expect(page.getByText("This link doesn't work any more.")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Nila/ })).toHaveCount(0);
});
