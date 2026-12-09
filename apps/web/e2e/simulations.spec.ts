import { expect, test } from "@playwright/test";
import { createWorkspace, goto, signUp, uniqueEmail } from "./helpers";

const H = { "X-Requested-With": "vap" };

test("starter suite, edit a scenario, gate publishing, run without keys", async ({ page }) => {
  await signUp(page, "Lee", uniqueEmail("lee"));
  const slug = await createWorkspace(page, "Maple Grove Dental");

  // Set up through the API (the UI for this is covered by employees.spec).
  const presets = await (await page.request.get("/api/presets", { headers: H })).json();
  expect((await page.request.put(`/api/w/${slug}/profile`, { headers: H, data: presets.dental })).ok()).toBeTruthy();
  const emp = await (
    await page.request.post(`/api/w/${slug}/employees`, { headers: H, data: { role: "appointment_setter", name: "Sam" } })
  ).json();

  await goto(page, `/w/${slug}/employees/${emp.id}?tab=simulations`);
  await page.getByRole("button", { name: "Create starter suite" }).click();
  await expect(page.getByText("Books a Cleaning")).toBeVisible();

  // Edit a scenario: add a phrase it must say.
  await page.getByRole("button", { name: "Edit Books a Cleaning" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("textbox", { name: "Name" }).fill("Books a cleaning on a weekday");
  await dialog.getByRole("checkbox", { name: "Must use check_availability" }).check();
  await dialog.getByRole("button", { name: "Save scenario" }).click();
  await expect(page.getByText("Books a cleaning on a weekday")).toBeVisible();
  await expect(page.getByText("uses check_availability")).toBeVisible();

  // Gate publishing on this suite: publishing is now refused.
  await page.getByRole("switch", { name: "Required to publish" }).click();
  await expect(page.getByRole("switch", { name: "Required to publish" })).toBeChecked();
  const pub = await page.request.post(`/api/w/${slug}/employees/${emp.id}/publish`, { headers: H, data: {} });
  expect(pub.status()).toBe(409);
  expect((await pub.json()).detail).toContain("Starter suite");

  // Run: without an Anthropic key it fails with a clear reason.
  await page.getByRole("button", { name: "Run suite" }).click();
  await expect(page.getByText(/Simulations need ANTHROPIC_API_KEY/).first()).toBeVisible();
});
