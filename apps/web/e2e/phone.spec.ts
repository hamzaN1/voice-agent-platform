import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

test("phone numbers and trunk settings", async ({ page }) => {
  await signUp(page, "Noor", uniqueEmail("noor"));
  const slug = await createWorkspace(page, "Harbor Plumbing");
  await goto(page, `/w/${slug}/settings`);
  await page.getByRole("tab", { name: "Phone" }).click();

  // A carrier number, not answered by anyone yet.
  const n = String(Date.now()).slice(-7);
  await page.getByRole("textbox", { name: "Number" }).fill(`+1 555 ${n}`);
  await page.getByRole("button", { name: "Add number" }).click();
  await expect(page.getByText("Number added")).toBeVisible();
  const row = page.getByRole("listitem").filter({ hasText: "Phone number" });
  await expect(row.getByRole("combobox")).toHaveValue("");

  // Trunks must be on public addresses; the password is required the first time.
  await page.getByRole("textbox", { name: "Host" }).fill("192.168.1.20");
  await page.getByRole("textbox", { name: "Username" }).fill("harbor-01");
  await expect(page.getByRole("button", { name: "Save trunk" })).toBeDisabled();
  await page.getByLabel("Password").fill("not-a-real-password");
  await page.getByRole("button", { name: "Save trunk" }).click();
  await expect(page.getByText("The trunk host must be a public address")).toBeVisible();

  await row.getByRole("button", { name: /Remove/ }).click();
  await expect(page.getByText("No numbers yet.")).toBeVisible();
});
