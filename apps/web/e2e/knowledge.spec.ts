import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

test("add notes and a file, then ask the knowledge base", async ({ page }) => {
  await signUp(page, "Kim", uniqueEmail("kim"));
  const slug = await createWorkspace(page, "Harbor Plumbing");
  await goto(page, `/w/${slug}/knowledge`);
  await expect(page.getByText("No knowledge yet")).toBeVisible();

  // Text source.
  await page.getByRole("button", { name: "Add knowledge" }).click();
  await page.getByRole("tab", { name: "Text" }).click();
  await page.getByRole("textbox", { name: "Title" }).fill("Pricing notes");
  await page.getByRole("textbox", { name: "Text" }).fill("A gas line inspection costs $95 and takes about 45 minutes.");
  await page.getByRole("button", { name: "Add text" }).click();
  await expect(page.getByText("Pricing notes")).toBeVisible();
  await expect(page.getByText("Ready")).toBeVisible();

  // File source.
  await page.getByRole("button", { name: "Add knowledge" }).click();
  await page.getByRole("tab", { name: "File" }).click();
  await page.locator("input[type=file]").setInputFiles({
    name: "offers.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Winter offers\n\nBoiler tune-up special: $159 until the end of November."),
  });
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByText("offers.md", { exact: true })).toBeVisible();
  await expect(page.getByText("Ready")).toHaveCount(2);

  // A private address is refused up front.
  await page.getByRole("button", { name: "Add knowledge" }).click();
  await page.getByRole("textbox", { name: "Website address" }).fill("http://127.0.0.1:8700");
  await page.getByRole("button", { name: "Add website" }).click();
  await expect(page.getByText(/private or reserved address/)).toBeVisible();
  await page.keyboard.press("Escape");

  // Ask.
  await page.getByRole("textbox", { name: "Question" }).fill("boiler tune-up special price");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "$159" }).first()).toBeVisible();

  // Documents dialog.
  await page.getByRole("button", { name: /1 document/ }).first().click();
  await expect(page.getByRole("dialog")).toContainText(/\d+ passages?/);
});
