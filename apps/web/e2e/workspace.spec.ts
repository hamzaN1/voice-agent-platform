import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

test("sign up, create a workspace, rename it, invite a teammate", async ({ page }) => {
  await page.goto("/w/anything");
  await expect(page).toHaveURL(/\/login\?next=%2Fw%2Fanything/);

  await signUp(page, "Erin", uniqueEmail("erin"));
  await expect(page.getByText("Welcome, Erin")).toBeVisible();
  const slug = await createWorkspace(page, "Harbor Plumbing");
  expect(slug).toMatch(/^harbor-plumbing/);

  await page.getByRole("link", { name: "Settings" }).first().click();
  const name = page.getByRole("textbox", { name: "Business name" });
  await name.fill("Harbor Plumbing & Heating");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Saved")).toBeVisible();
  await expect(page.getByRole("complementary").getByText("Harbor Plumbing & Heating")).toBeVisible();

  await page.getByRole("tab", { name: "Members" }).click();
  await page.getByRole("button", { name: "Invite" }).click();
  await page.getByRole("textbox", { name: "Email", exact: true }).fill(uniqueEmail("bob"));
  await page.getByRole("button", { name: "Create invitation link" }).click();
  const link = await page.getByRole("textbox", { name: "Invitation link", exact: true }).inputValue();
  expect(link).toMatch(/\/invite\/[\w-]+$/);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText("Pending invitations")).toBeVisible();

  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(page.getByText("created the workspace")).toBeVisible();
});

test("an invited teammate joins with the link", async ({ browser }) => {
  const owner = await (await browser.newContext()).newPage();
  await signUp(owner, "Olive", uniqueEmail("olive"));
  await createWorkspace(owner, "Sunset Salon");
  await goto(owner, owner.url() + "/settings");
  await owner.getByRole("tab", { name: "Members" }).click();
  await owner.getByRole("button", { name: "Invite" }).click();
  const email = uniqueEmail("pat");
  await owner.getByRole("textbox", { name: "Email", exact: true }).fill(email);
  await owner.getByRole("combobox", { name: "Role", exact: true }).selectOption("viewer");
  await owner.getByRole("button", { name: "Create invitation link" }).click();
  const link = new URL(await owner.getByRole("textbox", { name: "Invitation link", exact: true }).inputValue());

  const guest = await (await browser.newContext()).newPage();
  await goto(guest, link.pathname);
  await expect(guest.getByText("Join Sunset Salon")).toBeVisible();
  await guest.getByRole("link", { name: "Create an account to join" }).click();
  await guest.getByRole("textbox", { name: "Your name", exact: true }).fill("Pat");
  await guest.getByRole("textbox", { name: "Password", exact: true }).fill("e2e-password-123");
  await guest.getByRole("button", { name: "Create account" }).click();
  await guest.getByRole("button", { name: "Accept invitation" }).click();
  await expect(guest).toHaveURL(/\/w\/sunset-salon/);
  await guest.getByRole("link", { name: "Settings" }).first().click();
  // Viewers can't edit settings.
  await expect(guest.getByRole("textbox", { name: "Business name" })).toBeDisabled();
});
