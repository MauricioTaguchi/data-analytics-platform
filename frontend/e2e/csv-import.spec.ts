import { expect, test } from "@playwright/test";

test("review a Brazilian CSV and confirm the interpreted values before changing the workspace", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Skip tour" }).click();
  const file = { name: "vendas.csv", mimeType: "text/csv", buffer: Buffer.from("loja;valor\n0012;19,90\n12;10,25\n") };
  const upload = page.getByLabel("Upload dataset file");
  await upload.setInputFiles(file);
  const dialog = page.getByRole("dialog", { name: "Preview CSV import" });
  await expect(dialog.getByLabel("Column separator")).toHaveValue(";");
  await expect(dialog.getByLabel("Decimal mark")).toHaveValue(",");
  await expect(dialog.getByLabel("loja", { exact: true })).toBeChecked();
  await expect(dialog.getByRole("cell", { name: "0012", exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(page.locator(".dataset-strip")).not.toContainText("vendas.csv");

  await upload.setInputFiles(file);
  await dialog.getByLabel("loja", { exact: true }).uncheck();
  await expect(dialog.getByRole("cell", { name: "0012", exact: true })).toHaveCount(0);
  await dialog.getByLabel("loja", { exact: true }).check();
  await dialog.getByRole("button", { name: "Import CSV", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dataset workspace" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "0012", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "10.25", exact: true })).toBeVisible();
});
