import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const liveTest = process.env.E2E_LIVE_API === "true" ? test : test.skip;

async function openMenu(page: Page) {
  const menu = page.getByRole("button", { name: "Open menu" });
  if (await menu.isVisible() && await page.locator(".sidebar.open").count() === 0) await menu.click();
}

async function openSection(page: Page, name: string) {
  await openMenu(page);
  await page.getByRole("navigation", { name: "Workspace", exact: true }).getByRole("button", { name, exact: true }).click();
}

liveTest("authenticated workflow persists transformations and undo before reports and confirmed deletion", async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  page.setDefaultTimeout(15_000);
  const email = `reviewer-${Date.now()}-${test.info().retry}@example.com`;
  await page.goto("/");
  await page.getByRole("button", { name: "Skip tour" }).click();
  await openMenu(page);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("group", { name: "Account access" }).getByRole("button", { name: "Create account", exact: true }).click();
  await page.getByLabel("Name").fill("Portfolio Reviewer");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("New password", { exact: true }).fill("portfolio12345");
  await page.getByLabel("Confirm new password", { exact: true }).fill("portfolio12345");

  const registrationResponsePromise = page.waitForResponse(
    (response) => response.url().endsWith("/auth/register") && response.request().method() === "POST",
  );
  await page.locator(".connection-dialog form").getByRole("button", { name: "Create account", exact: true }).click();
  const registrationResponse = await registrationResponsePromise;
  expect(registrationResponse.status(), await registrationResponse.text()).toBe(201);
  const { access_token: accessToken } = await registrationResponse.json();
  const apiUrl = registrationResponse.url().replace(/\/auth\/register$/, "");
  const headers = { Authorization: `Bearer ${accessToken}` };
  await expect(page.getByRole("dialog", { name: "Create your account" })).toBeHidden();
  await expect(page.locator(".dataset-heading").getByText("Signed in", { exact: true })).toBeVisible();
  const uploadInput = page.locator('input[type="file"]');
  await expect(uploadInput).toBeEnabled();

  const uploadResponsePromise = page.waitForResponse(
    (response) => /\/datasets\/project\/\d+$/.test(response.url()) && response.request().method() === "POST",
  );
  await uploadInput.setInputFiles(path.resolve("../docs/sample-data/sales.csv"));
  await page.getByRole("button", { name: "Import CSV", exact: true }).click();
  const uploadResponse = await uploadResponsePromise;
  expect(uploadResponse.status(), await uploadResponse.text()).toBe(202);
  const { dataset_id: datasetId } = await uploadResponse.json();
  const datasetUrl = `${apiUrl}/datasets/${datasetId}`;
  await expect(page.getByText("Your dataset is saved and ready to explore.")).toBeVisible({ timeout: 30_000 });

  const initialResponse = await page.request.get(datasetUrl, { headers });
  expect(initialResponse.ok()).toBe(true);
  const initialDataset = await initialResponse.json();
  const initialPreviewResponse = await page.request.get(`${datasetUrl}/preview`, { headers });
  expect(initialPreviewResponse.ok()).toBe(true);
  const initialPreview = await initialPreviewResponse.json();

  await page.getByLabel("Contract name", { exact: true }).fill("Sales integrity rules");
  await page.getByLabel("Rule column 1", { exact: true }).selectOption("customer");
  await page.getByRole("button", { name: "Save contract version", exact: true }).click();
  await expect(page.getByText(/Contract version 1 saved/)).toBeVisible();
  await page.getByRole("button", { name: "Evaluate saved contract", exact: true }).click();
  const evidence = page.getByRole("region", { name: "Quality evaluation evidence", exact: true });
  await expect(evidence).toContainText("1 of 1 rules passed", { timeout: 30_000 });
  const qualityScreenshot = testInfo.outputPath("live-quality-evidence.png");
  await page.screenshot({ path: qualityScreenshot, fullPage: true });
  await testInfo.attach("Live quality evaluation evidence", { path: qualityScreenshot, contentType: "image/png" });

  await openSection(page, "Transformations");
  await expect(page.getByRole("button", { name: "Remove columns", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Rename column", exact: true }).click();
  await page.getByLabel("Column", { exact: true }).selectOption("customer");
  await page.getByLabel("Parameter", { exact: true }).fill("customer_name");
  await page.getByRole("button", { name: "Apply transformation" }).click();
  await expect(page.getByText("The version-controlled transformation completed successfully.")).toBeVisible({ timeout: 30_000 });
  const transformedResponse = await page.request.get(`${datasetUrl}/preview`, { headers });
  expect(transformedResponse.ok()).toBe(true);
  const transformedPreview = await transformedResponse.json();
  expect(transformedPreview.columns).toContain("customer_name");
  expect(transformedPreview.columns).not.toContain("customer");

  const snapshots = page.locator(".snapshot-card");
  await expect(snapshots).toContainText("SHA-256 recorded");
  await snapshots.locator("li").filter({ hasText: "Undo target" }).getByRole("button", { name: "Pin snapshot", exact: true }).click();
  await expect(snapshots.getByRole("button", { name: "Unpin snapshot", exact: true })).toBeVisible();
  const snapshotScreenshot = testInfo.outputPath("live-snapshot-history.png");
  await page.screenshot({ path: snapshotScreenshot, fullPage: true });
  await testInfo.attach("Live snapshot retention evidence", { path: snapshotScreenshot, contentType: "image/png" });

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export current version" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("processed-sales.parquet");
  expect(await download.failure()).toBeNull();

  // Reload removes in-memory credentials. Reconnect, choose the original project,
  // and recover the transformed revision without uploading the file again.
  const archiveResponse = await page.request.post(`${apiUrl}/projects`, { headers, data: { name: "Empty archive" } });
  expect(archiveResponse.status()).toBe(201);
  let uploadsAfterReload = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/datasets\/project\/\d+$/.test(request.url())) uploadsAfterReload += 1;
  });
  await page.reload();
  await page.getByRole("button", { name: "Skip tour" }).click();
  await expect(page.locator(".dataset-heading").getByText("Demo mode", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => [...Object.values(localStorage), ...Object.values(sessionStorage)].join(" "))).not.toContain(accessToken);
  await openMenu(page);
  await page.getByRole("button", { name: "Sign in" }).click();
  const connection = page.getByRole("dialog", { name: "Sign in to DataFlow" });
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("portfolio12345");
  await connection.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(connection).toBeHidden();
  await expect(page.getByText("This project has no saved datasets yet. Upload a file to get started.")).toBeVisible();
  await page.getByLabel("Project", { exact: true }).selectOption(String(initialDataset.project_id));
  const savedDataset = page.getByLabel("Saved dataset", { exact: true });
  await expect(savedDataset).toBeEnabled();
  await savedDataset.selectOption(String(datasetId));
  await expect(page.locator(".dataset-strip")).toContainText(`Revision ${initialDataset.version + 1}`);
  await expect(page.getByRole("columnheader", { name: /customer_name/ })).toBeVisible();
  await openSection(page, "Transformations");
  await expect(page.locator(".timeline")).toContainText("rename column");
  await expect(page.getByRole("button", { name: "Undo latest transformation" })).toBeEnabled();
  expect(uploadsAfterReload).toBe(0);

  const undoResponsePromise = page.waitForResponse(
    (response) => response.url() === `${datasetUrl}/transformations/undo` && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Undo latest transformation" }).click();
  const undoResponse = await undoResponsePromise;
  expect(undoResponse.status(), await undoResponse.text()).toBe(200);
  const receipt = await undoResponse.json();
  const undoKey = undoResponse.request().headers()["idempotency-key"];
  expect(undoKey).toBeTruthy();
  expect(receipt.previous_version).toBe(initialDataset.version + 1);
  expect(receipt.result_version).toBe(initialDataset.version + 2);
  await expect(page.getByText("The latest completed transformation was reversed.")).toBeVisible();
  await expect(page.locator(".timeline")).toContainText("undone");

  const replayResponse = await page.request.post(`${datasetUrl}/transformations/undo`, {
    headers: { ...headers, "Idempotency-Key": undoKey },
    data: { expected_version: receipt.previous_version },
  });
  expect(replayResponse.status(), await replayResponse.text()).toBe(200);
  expect(await replayResponse.json()).toEqual(receipt);
  const restoredResponse = await page.request.get(datasetUrl, { headers });
  expect(restoredResponse.ok()).toBe(true);
  expect((await restoredResponse.json()).version).toBe(receipt.result_version);
  const restoredPreviewResponse = await page.request.get(`${datasetUrl}/preview`, { headers });
  expect(restoredPreviewResponse.ok()).toBe(true);
  expect(await restoredPreviewResponse.json()).toEqual(initialPreview);

  await openSection(page, "Datasets");
  await expect(page.getByRole("region", { name: "Quality evaluation evidence", exact: true })).toContainText("Historical evidence");
  await openSection(page, "Dashboards");
  await page.getByRole("button", { name: "Build chart" }).click();
  await expect(page.getByRole("img", { name: "Generated data chart" })).toBeVisible();

  await expect(page.locator(".chart-config .status-pill")).toHaveText("Persisted");
  await openSection(page, "Reports");
  await page.getByRole("button", { name: "Generate PDF" }).click();
  await expect(page.getByText("The PDF report is ready to download.")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Download" }).first()).toBeEnabled();
  await page.locator(".report-list").getByRole("button", { name: "Delete", exact: true }).click();
  const reportDeletion = page.getByRole("dialog", { name: /Delete report #/ });
  await expect(reportDeletion).toContainText("sales.csv");
  await reportDeletion.getByRole("button", { name: "Delete report", exact: true }).click();
  await expect(page.locator(".report-list")).toContainText("No generated reports");

  await page.getByRole("button", { name: "Delete dataset", exact: true }).click();
  const datasetDeletion = page.getByRole("dialog", { name: "Delete dataset?", exact: true });
  await datasetDeletion.getByLabel("Type DELETE to confirm", { exact: true }).fill("DELETE");
  await datasetDeletion.getByRole("button", { name: "Delete dataset", exact: true }).click();
  await expect(datasetDeletion).toBeHidden();
  expect((await page.request.get(datasetUrl, { headers })).status()).toBe(404);
  expect((await page.request.get(`${datasetUrl}/preview`, { headers })).status()).toBe(404);
  await expect(page.locator(".dataset-strip")).toContainText("sales_sample.csv");

  const nested = [{ code: "001", meta: { id: "012", flags: [true, false] }, total: 42 }];
  await uploadInput.setInputFiles({
    name: "nested.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(nested)),
  });
  await expect(page.getByText("Your dataset is saved and ready to explore.")).toBeVisible({ timeout: 30_000 });
  const previewTable = page.getByRole("table", { name: "Loaded dataset preview" });
  await expect(previewTable).toContainText('"id":"012"');
  await expect(previewTable).toContainText('"flags":[true,false]');

  await page.getByLabel("Rule 1", { exact: true }).selectOption("range");
  await page.getByLabel("Rule column 1", { exact: true }).selectOption("total");
  await page.getByLabel("Minimum", { exact: true }).fill("9007199254740993");
  await page.getByRole("button", { name: "Save contract version", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("cannot be represented safely");
  await page.getByLabel("Minimum", { exact: true }).fill("0.001");
  await page.getByRole("button", { name: "Save contract version", exact: true }).click();
  await expect(page.getByText(/Contract version 1 saved/)).toBeVisible();

  await page.getByRole("button", { name: "Delete project", exact: true }).click();
  const projectDeletion = page.getByRole("dialog", { name: "Delete project?", exact: true });
  await projectDeletion.getByLabel("Type DELETE to confirm", { exact: true }).fill("DELETE");
  await projectDeletion.getByRole("button", { name: "Delete project", exact: true }).click();
  await expect(projectDeletion).toBeHidden();
  expect((await page.request.get(`${apiUrl}/datasets/project/${initialDataset.project_id}`, { headers })).status()).toBe(404);

  await page.getByRole("button", { name: "Account", exact: true }).click();
  await page.getByRole("dialog", { name: "Your account", exact: true }).getByRole("button", { name: "Delete account", exact: true }).click();
  const accountDeletion = page.getByRole("dialog", { name: "Delete account?", exact: true });
  await accountDeletion.getByLabel("Current password", { exact: true }).fill("portfolio12345");
  await accountDeletion.getByLabel("Type DELETE to confirm", { exact: true }).fill("DELETE");
  await accountDeletion.getByRole("button", { name: "Delete account", exact: true }).click();
  await expect(accountDeletion).toBeHidden();
  await expect(page.locator(".notice")).toContainText("Your account is closed");
  await expect(page.locator(".dataset-heading")).toContainText("Demo mode");
  expect((await page.request.get(`${apiUrl}/auth/me`, { headers })).status()).toBe(401);
  expect((await page.request.post(`${apiUrl}/auth/login`, { data: { email, password: "portfolio12345" } })).status()).toBe(401);
  const deletionScreenshot = testInfo.outputPath("live-deletion-completed.png");
  await page.screenshot({ path: deletionScreenshot, fullPage: true });
  await testInfo.attach("Closed disposable account after dataset and project deletion", { path: deletionScreenshot, contentType: "image/png" });
});
