import { existsSync, readFileSync } from "node:fs";
import { expect, type Page } from "@playwright/test";

export async function signUp(page: Page, name = "Asha") {
  await page.goto("/sign-up");
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(`e2e-${Date.now()}-${Math.random().toString(36).slice(2, 7)}@example.com`);
  await page.getByLabel("Password").fill("correct horse battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/dashboard/);
}

/** A new number each time: codes and invitations are limited per number. */
export const randomPhone = () => `+9198${String(Math.floor(Math.random() * 1e8)).padStart(8, "0")}`;

// Without Twilio the API writes each text to its log, which is the only place a link or a code can be read.
const LOG = process.env.API_LOG ?? "../web-service/api.log";
export const canReadTexts = existsSync(LOG);

/** Reads the texts sent from now on, in order. */
export function inbox() {
  let position = readFileSync(LOG, "utf8").length;
  return async (pattern: RegExp): Promise<string> => {
    let found: RegExpExecArray | null = null;
    await expect
      .poll(() => (found = pattern.exec(readFileSync(LOG, "utf8").slice(position))) !== null, { timeout: 15_000, message: `a text like ${pattern}` })
      .toBe(true);
    position += found!.index + found![0].length;
    return found![1];
  };
}
