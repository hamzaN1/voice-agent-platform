import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

test("dashboard, recording settings, QA scorecard and webhooks", async ({ page }) => {
  await signUp(page, "Noor", uniqueEmail("noor"));
  const slug = await createWorkspace(page, "Harbor Plumbing");

  // Overview dashboard, empty but complete; the chart has a table view.
  await expect(page.getByRole("heading", { name: "Activity" })).toBeVisible();
  await expect(page.getByText("Conversations per day")).toBeVisible();
  await page.getByRole("button", { name: "Show as table" }).click();
  await expect(page.getByRole("columnheader", { name: "Booked" })).toBeVisible();

  await goto(page, `/w/${slug}/settings`);

  // Recording: on, with the announcement.
  await page.getByRole("tab", { name: "Calls" }).click();
  await page.getByRole("switch", { name: "Record calls" }).click();
  await expect(page.getByRole("switch", { name: "Record calls" })).toBeChecked();
  await expect(page.getByRole("switch", { name: "Tell callers" })).toBeEnabled();

  // QA scorecard: add a criterion and save.
  await page.getByRole("button", { name: "Add criterion" }).click();
  const last = page.getByRole("textbox", { name: /Criterion \d+/ }).last();
  await last.fill("Offered the earliest emergency slot");
  await page.getByRole("button", { name: "Save scorecard" }).click();
  await expect(page.getByText("Scorecard saved")).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Calls" }).click();
  await expect(page.getByRole("textbox", { name: /Criterion \d+/ }).last()).toHaveValue(
    "Offered the earliest emergency slot",
  );
  await expect(page.getByRole("button", { name: "Reset to defaults" })).toBeVisible();

  // Webhooks: private addresses are refused.
  await page.getByRole("tab", { name: "Webhooks" }).click();
  await page.getByRole("button", { name: "Add endpoint" }).first().click();
  await page.getByRole("textbox", { name: "URL" }).fill("https://127.0.0.1/hook");
  await page.getByRole("dialog").getByRole("button", { name: "Add endpoint" }).click();
  await expect(page.getByText(/private or reserved address/)).toBeVisible();
  await page.keyboard.press("Escape");

  // Usage.
  await page.getByRole("tab", { name: "Usage" }).click();
  await expect(page.getByText("This month")).toBeVisible();
  await expect(page.getByText("Phone calls")).toBeVisible();
});
