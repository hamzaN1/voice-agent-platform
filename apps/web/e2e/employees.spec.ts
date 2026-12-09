import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

test("build an employee: profile, wizard, publish, versions, test call", async ({ page }) => {
  await signUp(page, "Dana", uniqueEmail("dana"));
  const slug = await createWorkspace(page, "Maple Grove Dental");

  // The overview's checklist points at the first step.
  await expect(page.getByText("Get your first employee answering calls")).toBeVisible();
  await page.getByRole("link", { name: /Describe your business/ }).click();

  // Business profile from sample data.
  await expect(page.getByRole("heading", { name: "Business profile" })).toBeVisible();
  await page.getByRole("button", { name: "Load sample data" }).click();
  await page.getByRole("menuitem", { name: "Dental clinic" }).click();
  await expect(page.getByRole("textbox", { name: "Name" }).first()).not.toHaveValue("");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByText("Business profile saved")).toBeVisible();

  // Wizard: role -> persona -> skills -> rules -> review -> create.
  await goto(page, `/w/${slug}/employees`);
  await page.getByRole("link", { name: "New employee" }).first().click();
  await page.getByRole("button", { name: /Appointment Setter/ }).click();
  await page.getByRole("textbox", { name: "Name", exact: true }).fill("Sam");
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("switch", { name: "Book appointments" })).toBeChecked();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Guardrails" })).toBeVisible();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByText("Sam · Appointment Setter")).toBeVisible();
  await page.getByRole("button", { name: "Create Sam" }).click();

  // Lands on the test tab of a draft on extension 7xxx.
  await expect(page).toHaveURL(/\/employees\/[\w-]+\?tab=test$/);
  await expect(page.getByRole("heading", { name: /Sam/ })).toBeVisible();
  await expect(page.getByText(/Extension 7\d{3}/)).toBeVisible();

  // A browser test call reaches the voice runtime (no provider keys here).
  await page.getByRole("button", { name: "Start call" }).click();
  await expect(page.getByRole("tabpanel").getByRole("alert")).toContainText("Voice providers not configured");

  // Publish v1.
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page.getByRole("textbox", { name: /What changed/ }).fill("First version");
  await page.getByRole("dialog").getByRole("button", { name: "Publish", exact: true }).click();
  await expect(page.getByText(/Sam version 1 is live on extension 7\d{3}/)).toBeVisible();
  await expect(page.getByText("Live", { exact: true }).first()).toBeVisible();

  // Edit the greeting, save the draft, check the prompt preview and publish v2.
  await page.getByRole("tab", { name: "Persona" }).click();
  await page.getByRole("textbox", { name: "Greeting" }).fill("Hi, you've reached {business}. Sam speaking.");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByText("Draft saved")).toBeVisible();
  await page.getByRole("tab", { name: "Prompt" }).click();
  await expect(page.getByText("Hi, you've reached Maple Grove Dental. Sam speaking.")).toBeVisible();
  await expect(page.getByText("book_appointment", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Publish", exact: true }).click();
  await expect(page.getByText(/Sam version 2 is live/)).toBeVisible();

  // Versions: both listed, v1 restorable.
  await page.getByRole("tab", { name: "Versions" }).click();
  await expect(page.getByText("First version")).toBeVisible();
  await page.getByRole("button", { name: "Restore to draft" }).last().click();
  await expect(page.getByText(/Version 1 copied to the draft/)).toBeVisible();

  // The list shows it live with unpublished changes.
  await page.getByRole("link", { name: "Employees", exact: true }).first().click();
  await expect(page.getByText("Unpublished changes")).toBeVisible();

  // Without provider keys the call never started, so nothing was recorded.
  await page.getByRole("link", { name: "Conversations", exact: true }).first().click();
  await expect(page.getByText("No conversations yet")).toBeVisible();
});

