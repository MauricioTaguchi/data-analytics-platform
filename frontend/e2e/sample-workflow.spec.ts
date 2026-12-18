import { expect, test, type Page } from "@playwright/test";

async function openSection(page: Page, name: string) {
  const mobileMenu = page.getByRole("button", { name: "Open menu" });
  if (await mobileMenu.isVisible()) await mobileMenu.click();
  await page.getByRole("navigation", { name: "Workspace", exact: true }).getByRole("button", { name, exact: true }).click();
}

test("guided tour leads into a reversible sample transformation", async ({ page }) => {
  await page.goto("/");

  const tour = page.getByRole("dialog");
  await expect(tour.getByRole("heading", { name: "Start with trustworthy data" })).toBeVisible();
  const next = tour.getByRole("button", { name: "Next", exact: true });
  await next.focus();
  await page.keyboard.press("Tab");
  await expect(tour.getByRole("button", { name: "Skip tour", exact: true })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(next).toBeFocused();
  await next.click();
  await next.click();
  await tour.getByRole("button", { name: "Explore DataFlow", exact: true }).click();

  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: "Export preview CSV (up to 100 rows)" })).toBeVisible();

  await openSection(page, "Transformations");
  await page.getByRole("button", { name: "Preview impact" }).click();
  await expect(page.locator(".comparison")).toContainText("6 rows");
  await expect(page.locator(".comparison")).toContainText("5 rows");

  await page.getByRole("button", { name: "Apply transformation" }).click();
  await expect(page.getByText("The transformation was applied to the local demo.")).toBeVisible();
  await page.getByRole("button", { name: "Undo latest transformation" }).click();
  await expect(page.getByText("The latest completed transformation was reversed.")).toBeVisible();
});

test("dashboard navigation builds an interactive chart", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Skip tour" }).click();
  await openSection(page, "Dashboards");
  await page.getByRole("button", { name: "Build chart" }).click();
  await expect(page.getByRole("img", { name: "Generated data chart" })).toBeVisible();
});

test("catalog forms preserve explicit text replacements and reversible column removal", async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", { name: "Skip tour" }).click();
  await openSection(page, "Transformations");
  await page.getByRole("button", { name: "Fill missing values", exact: true }).click();
  await page.getByLabel("Column", { exact: true }).selectOption("total");
  await page.getByLabel("Value type", { exact: true }).selectOption("text");
  await page.getByLabel("Parameter", { exact: true }).fill("001");
  await page.getByRole("button", { name: "Apply transformation" }).click();
  await openSection(page, "Datasets");
  await expect(page.getByRole("cell", { name: "001", exact: true })).toBeVisible();
  await openSection(page, "Transformations");
  await page.getByRole("button", { name: "Undo latest transformation" }).click();
  await page.getByRole("button", { name: "Remove columns", exact: true }).click();
  await page.getByRole("checkbox", { name: "customer", exact: true }).check();
  await page.getByRole("button", { name: "Preview impact" }).click();
  await expect(page.locator(".comparison")).toContainText("7 columns");
  await page.getByRole("button", { name: "Apply transformation" }).click();
  await expect(page.locator(".workspace-footer")).toContainText("7 columns");
  await page.getByRole("button", { name: "Undo latest transformation" }).click();
  await expect(page.locator(".workspace-footer")).toContainText("8 columns");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("catalog-column-removal.png"), fullPage: true });
});

test("sales case measures the same five orders before removal, after removal and after undo", async ({ page }) => {
  await page.goto("/?case=sales-replay");
  const salesCase = page.getByRole("region", { name: "Which sales channel leads?" });
  const table = salesCase.getByRole("table", { name: "Recorded order value by channel" });
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(table.getByRole("row", { name: /Known total/ })).toHaveText(/3\.197,80.*3\.197,80/);
  await expect(salesCase).toContainText(/Retail leads Online by R\$\s*401,80/);
  await expect(salesCase).toContainText("5 rows · 4 recorded amounts · 1 missing");
  await salesCase.getByRole("button", { name: "Remove duplicate sale" }).click();
  await expect(salesCase).toContainText(/Online leads Retail by R\$\s*498,10/);
  await expect(table.getByRole("row", { name: /Known total/ })).toHaveText(/3\.197,80.*2\.297,90/);
  await expect(salesCase).toContainText("4 rows · 3 recorded amounts · 1 missing");
  await expect(salesCase.getByRole("button", { name: "Remove duplicate sale" })).toBeDisabled();

  await openSection(page, "Transformations");
  await expect(page.locator(".timeline")).toContainText("drop duplicates");
  await expect(page.locator(".timeline")).toContainText("5 → 4 rows");
  await openSection(page, "Overview");
  await salesCase.getByRole("button", { name: "Undo last change" }).click();
  await expect(salesCase).toContainText(/Retail leads Online by R\$\s*401,80/);
  await expect(salesCase.getByRole("button", { name: "Undo last change" })).toBeDisabled();

  await page.getByRole("button", { name: "Use sample" }).click();
  await expect(page.locator(".workspace-footer")).toContainText("6 preview rows");
  await expect(salesCase).toHaveCount(0);
  await page.getByRole("button", { name: "Replay sales case" }).click();
  await expect(salesCase.getByRole("heading")).toBeFocused();
  await expect(salesCase).toContainText("5 rows · 4 recorded amounts · 1 missing");
});

test("IBGE sectors use real workspace data, a reversible comparison filter and a meaningful default chart", async ({ page }) => {
  await page.goto("/?case=brazil-retail");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const study = page.getByRole("region", { name: "Where did revenue rise as sales volume fell?" });
  const table = study.getByRole("table", { name: "Annual change by retail activity" });
  await expect(table.locator("tbody tr")).toHaveCount(8);
  await study.getByRole("checkbox").check();
  const books = table.locator("tbody tr");
  await expect(books).toHaveCount(1);
  await expect(books.getByRole("rowheader")).toHaveText("Livros, jornais, revistas e papelaria");
  await expect(books.getByRole("cell")).toHaveText(["+4.8%", "−0.9%", "+5.7 pp"]);
  await expect(study.getByRole("status")).toHaveText("1 of 8 comparable sectors meet both conditions.");
  await study.getByRole("checkbox").uncheck();
  await expect(table.locator("tbody tr")).toHaveCount(8);

  await openSection(page, "Dashboards");
  await expect(page.getByLabel("Dimension", { exact: true })).toHaveValue("activity_pt");
  await expect(page.getByLabel("Measure", { exact: true })).toHaveValue("sales_volume_change_pct");
  await expect(page.getByLabel("Aggregation", { exact: true })).toHaveValue("mean");
  await page.getByRole("button", { name: "Build chart" }).click();
  await page.getByText("View chart values", { exact: true }).click();
  await expect(page.getByRole("row").filter({ hasText: "Livros, jornais, revistas e papelaria" })).toContainText("-0.9");

  await openSection(page, "Transformations");
  await page.getByRole("button", { name: "Remove columns", exact: true }).click();
  await page.getByRole("checkbox", { name: "sales_volume_change_pct", exact: true }).check();
  await page.getByRole("button", { name: "Apply transformation" }).click();
  await openSection(page, "Overview");
  await expect(study).toContainText("The comparison needs sales_volume_change_pct");
  await expect(table).toHaveCount(0);
  await openSection(page, "Transformations");
  await page.getByRole("button", { name: "Undo latest transformation" }).click();
  await openSection(page, "Overview");
  await expect(table.locator("tbody tr")).toHaveCount(8);
  await page.getByRole("button", { name: "Use sample" }).click();
  await expect(study).toHaveCount(0);
  await page.getByRole("button", { name: "Explore Brazilian retail" }).click();
  await expect(study.getByRole("heading")).toBeFocused();
  await expect(table.locator("tbody tr")).toHaveCount(8);
});

test("an invalid CSV beyond the preview does not erase the previous undo stack", async ({ page }) => {
  await page.goto("/?case=sales-replay");
  await page.getByRole("button", { name: "Remove duplicate sale", exact: true }).click();
  await expect(page.locator(".workspace-footer")).toContainText("4 preview rows");
  await page.getByLabel("Upload dataset file").setInputFiles({
    name: "invalid.csv", mimeType: "text/csv",
    buffer: Buffer.from("price,tax\n" + "20,5\n".repeat(8) + "20,5,100\n"),
  });
  await page.getByRole("button", { name: "Import CSV", exact: true }).click();
  await expect(page.locator(".notice")).toContainText("CSV row 10 has 3 fields");
  await expect(page.locator(".dataset-strip")).toContainText("sales-replay.csv");
  await expect(page.locator(".workspace-footer")).toContainText("4 preview rows");
  await page.getByRole("button", { name: "Undo last change", exact: true }).click();
  await expect(page.locator(".workspace-footer")).toContainText("5 preview rows");
});

test("restoring a different source removes the chart until it is rebuilt", async ({ page }) => {
  await page.goto("/?case=sales-replay");
  await openSection(page, "Dashboards");
  const build = page.getByRole("button", { name: "Build chart", exact: true });
  const canvas = page.locator(".chart-canvas");
  await build.click();
  await expect(canvas).toContainText("5 source rows");
  await page.getByRole("button", { name: "Use sample", exact: true }).click();
  await expect(page.locator(".workspace-footer")).toContainText("6 preview rows");
  await expect(canvas).toContainText("No chart yet");
  await expect(canvas.getByRole("img")).toHaveCount(0);
  await build.click();
  await expect(canvas).toContainText("6 source rows");
  await canvas.locator(".chart-values summary").click();
  await expect(canvas.getByRole("row", { name: "Computers 5998", exact: true })).toBeVisible();
});
