import { expect, test, type Page, type Route } from "@playwright/test";

const dataset = (id: number, projectId: number, name: string) => ({ id, project_id: projectId, original_filename: name, status: "ready", version: 3, row_count: 1, column_count: 1 });
async function json(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}
async function connect(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "Skip tour" }).click();
  const menu = page.getByRole("button", { name: "Open menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("group", { name: "Account access" }).getByRole("button", { name: "Create account", exact: true }).click();
  await page.getByLabel("Name", { exact: true }).fill("Workspace Tester");
  await page.getByLabel("Email", { exact: true }).fill("workspace@example.com");
  await page.getByLabel("New password", { exact: true }).fill("workspace12345");
  await page.getByLabel("Confirm new password", { exact: true }).fill("workspace12345");
  await page.locator(".connection-dialog form").getByRole("button", { name: "Create account", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Create your account" })).toBeHidden();
}
async function commonApi(route: Route) {
  const path = new URL(route.request().url()).pathname;
  if (path.endsWith("/auth/register")) return json(route, { access_token: "memory-access", refresh_token: "memory-refresh" });
  if (path.endsWith("/projects")) return json(route, [{ id: 1, name: "Original project" }, { id: 2, name: "Second project" }]);
  return json(route, []);
}

test("project switching ignores a late dataset catalogue response", async ({ page }) => {
  let releaseFirst!: () => void;
  let firstStarted = false;
  let firstFinished = false;
  const firstWait = new Promise<void>((resolve) => { releaseFirst = resolve; });
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/datasets/project/1")) {
      firstStarted = true;
      await firstWait;
      await json(route, [dataset(11, 1, "old-project.csv")]).catch(() => undefined);
      firstFinished = true;
      return;
    }
    if (path.endsWith("/datasets/project/2")) return json(route, [dataset(22, 2, "saved-orders.csv")]);
    if (path.endsWith("/datasets/22")) return json(route, dataset(22, 2, "saved-orders.csv"));
    if (path.endsWith("/datasets/22/preview")) return json(route, { columns: ["amount"], rows: [{ amount: 25 }], total_rows: 1, total_columns: 1, columns_truncated: 0 });
    return commonApi(route);
  });
  await connect(page);
  await expect.poll(() => firstStarted).toBe(true);
  await expect(page.getByRole("region", { name: "Saved workspace", exact: true })).toBeVisible();
  await page.getByLabel("Project", { exact: true }).selectOption("2");
  const picker = page.getByLabel("Saved dataset", { exact: true });
  await expect(picker).toBeEnabled();
  await expect(picker).toContainText("saved-orders.csv");
  releaseFirst();
  await expect.poll(() => firstFinished).toBe(true);
  await expect(picker).not.toContainText("old-project.csv");
  await picker.selectOption("22");
  await expect(page.locator(".dataset-strip")).toContainText("saved-orders.csv");
  await expect(page.locator(".dataset-strip")).toContainText("Revision 3");
  await expect(page.getByRole("cell", { name: "25", exact: true })).toBeVisible();
  const stored = await page.evaluate(() => [...Object.values(localStorage), ...Object.values(sessionStorage)].join(" "));
  expect(stored).not.toContain("memory-access");
  expect(stored).not.toContain("memory-refresh");
});

for (const [status, label] of [["FAILURE", "Failed"], ["CANCELLED", "Cancelled"], ["MONITORING_ERROR", "Monitoring unavailable"]]) {
  test(`processing card preserves ${status} without showing completion`, async ({ page }) => {
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/datasets/project/1") && route.request().method() === "POST") return json(route, { dataset_id: 11, task_id: "test-job", status: "PENDING" }, 202);
      if (path.endsWith("/datasets/jobs/test-job")) return status === "MONITORING_ERROR" ? json(route, { detail: "Monitoring unavailable" }, 403) : json(route, { task_id: "test-job", status, progress: 100, error_message: "Import did not complete." });
      return commonApi(route);
    });
    await connect(page);
    await page.getByLabel("Upload dataset file").setInputFiles({ name: "orders.csv", mimeType: "text/csv", buffer: Buffer.from("amount\n25\n") });
    await page.getByRole("button", { name: "Import CSV", exact: true }).click();
    const card = page.getByRole("article", { name: "Processing status" });
    await expect(card.locator(".processing-badge")).toHaveText(label);
    await expect(card).not.toContainText("100%");
    await expect(card.getByText("Complete", { exact: true })).toHaveCount(0);
    await expect(card.getByRole("progressbar")).toHaveCount(0);
  });
}

async function openDelivery(page: Page, section: "Reports" | "Dashboards") {
  const menu = page.getByRole("button", { name: "Open menu", exact: true });
  if (await menu.isVisible() && !await page.locator(".sidebar.open").count()) await menu.click();
  await page.getByRole("navigation", { name: "Workspace", exact: true }).getByRole("button", { name: section }).click();
}

test("switching projects hides old reports and scopes confirmed deletion to the new project", async ({ page }) => {
  const deletions: string[] = [];
  const report = (project: number) => ({
    id: 86 + project, project_id: project, dataset_id: 10 + project, dataset_version: 6,
    source_filename: `sales-${project}.csv`, status: "completed", created_at: "2026-01-01T10:00:00Z",
  });
  let release!: () => void;
  const wait = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "DELETE") {
      deletions.push(url.pathname + url.search);
      return route.fulfill({ status: 204 });
    }
    if (url.pathname.endsWith("/reports/project/1")) return json(route, [report(1)]);
    if (url.pathname.endsWith("/reports/project/2")) {
      await wait;
      return json(route, deletions.length ? [] : [report(2)]);
    }
    return commonApi(route);
  });
  await connect(page);
  await openDelivery(page, "Reports");
  const list = page.locator(".report-list");
  const remove = list.getByRole("button", { name: "Delete", exact: true });
  await expect(list).toContainText("Report #87");
  await page.getByLabel("Project", { exact: true }).selectOption("2");
  await expect(list).toContainText("Loading reports");
  await expect(list).not.toContainText("Report #87");
  await expect(remove).toHaveCount(0);
  await expect(list.getByRole("button", { name: "Download" })).toHaveCount(0);
  release();
  await expect(list).toContainText("sales-2.csv · Revision 6");
  await remove.click();
  const confirmation = page.getByRole("dialog", { name: "Delete report #88?" });
  await expect(confirmation).toContainText("Second project");
  await expect(confirmation).toContainText("sales-2.csv");
  await expect(confirmation.getByRole("button", { name: "Keep report" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(confirmation).toBeHidden();
  expect(deletions).toEqual([]);
  await remove.click();
  await confirmation.getByRole("button", { name: "Delete report" }).click();
  await expect(list).toContainText("No generated reports");
  expect(deletions).toEqual(["/api/v1/reports/88?project_id=2"]);
});

test("a late report response cannot replace the new project list", async ({ page }) => {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => { release = resolve; });
  let started = false;
  let finished = false;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/reports/project/1")) {
      started = true;
      await wait;
      await json(route, [{ id: 87, project_id: 1, status: "completed" }]).catch(() => undefined);
      finished = true;
      return;
    }
    if (path.endsWith("/reports/project/2")) return json(route, []);
    return commonApi(route);
  });
  await connect(page);
  await openDelivery(page, "Reports");
  await expect.poll(() => started).toBe(true);
  await page.getByLabel("Project", { exact: true }).selectOption("2");
  await expect(page.locator(".report-list")).toContainText("No generated reports");
  release();
  await expect.poll(() => finished).toBe(true);
  await expect(page.locator(".report-list")).toContainText("No generated reports");
  await expect(page.locator(".report-actions")).toHaveCount(0);
});

test("signing in without a selected dataset keeps sample charts local", async ({ page }) => {
  await page.route("**/api/v1/**", commonApi);
  await connect(page);
  await openDelivery(page, "Dashboards");
  await page.getByRole("button", { name: "Build chart", exact: true }).click();
  await expect(page.locator(".chart-canvas")).toContainText("from the local preview");
  await expect(page.locator(".chart-config .status-pill")).toHaveText("Local preview");
});
