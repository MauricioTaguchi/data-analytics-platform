import axios, { type InternalAxiosRequestConfig } from "axios";

import type { CsvImportOptions, DataRow } from "./data-utils";


const LOCAL_API_URL = "http://localhost:8000/api/v1";
const PRODUCTION_API_URL = "https://data-analytics-api.onrender.com/api/v1";
const PRODUCTION_WEB_HOST = "data-analytics-web.onrender.com";

export function defaultApiUrlForHostname(hostname: string): string {
  const normalizedHostname = hostname.trim().toLowerCase().replace(/\.$/, "");
  return normalizedHostname === PRODUCTION_WEB_HOST ? PRODUCTION_API_URL : LOCAL_API_URL;
}

const hostname = typeof window === "undefined" ? "" : window.location.hostname;
const deployedApi = defaultApiUrlForHostname(hostname);

export const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_URL || deployedApi,
  timeout: 20_000,
});

let accessToken: string | null = null;
let refreshToken: string | null = null;
let sessionGeneration = 0;
let refreshState: { token: string; promise: Promise<string> } | null = null;
const sessionExpiredListeners = new Set<() => void>();

type RetryableRequest = InternalAxiosRequestConfig & { _retry?: boolean };

export type AuthenticationInput = {
  intent: "login" | "register";
  name: string;
  email: string;
  password: string;
};

export type AccountProfile = { id: number; name: string; email: string; created_at: string };

export async function fetchAccountProfile(signal?: AbortSignal) {
  return (await apiClient.get<AccountProfile>("/auth/me", { signal })).data;
}

export async function requestPasswordReset(email: string, signal?: AbortSignal) {
  await apiClient.post("/auth/password-reset/request", { email }, { signal });
}

export async function confirmPasswordReset(token: string, newPassword: string, signal?: AbortSignal) {
  await apiClient.post("/auth/password-reset/confirm", { token, new_password: newPassword }, { signal });
}

type TokenResponse = {
  access_token: string;
  refresh_token: string;
};

export type Project = {
  id: number;
  name: string;
};

export type Dataset = {
  id: number;
  project_id?: number;
  original_filename: string;
  status: string;
  row_count: number | null;
  column_count: number | null;
  version: number;
};

export type DatasetPreview = {
  columns: string[];
  rows: DataRow[];
  total_rows: number;
  total_columns: number;
  columns_truncated: number;
};

export type JobStatus = {
  task_id: string;
  status: string;
  progress: number;
  stage?: string | null;
  error_message?: string | null;
  result?: Record<string, unknown> | null;
};

export type TransformationResult = {
  id: number;
  operation: string;
  operation_version?: string;
  parameters: Record<string, unknown>;
  before_rows: number;
  after_rows: number;
  before_columns: number;
  after_columns: number;
  status: string;
  task_id: string | null;
  expected_version: number;
  undone_at: string | null;
  created_at: string;
};

export type UndoReceipt = TransformationResult & {
  event_id: string;
  previous_version: number;
  result_version: number;
};

export type TransformationPreview = {
  before: { rows: number; columns: number; missing_cells: number };
  after: { rows: number; columns: number; missing_cells: number };
  rows: DataRow[];
};

export type Dashboard = {
  id: number;
  project_id: number;
  name: string;
  description: string | null;
  layout_json: Record<string, unknown>;
  created_at: string;
};

export type ChartType = "bar" | "line" | "pie" | "histogram" | "scatter" | "table" | "kpi";
export type Aggregation = "sum" | "mean" | "count" | "min" | "max";

export type Chart = {
  id: number;
  dashboard_id: number;
  dataset_id: number;
  title: string;
  chart_type: ChartType;
  x_column: string | null;
  y_column: string | null;
  aggregation: Aggregation | null;
  filters_json: Record<string, unknown>;
  created_at: string;
};

export type ChartData = {
  labels: Array<string | number>;
  values: Array<string | number | null>;
  rows: DataRow[];
  total_count?: number | null;
  returned_count?: number | null;
  omitted_count?: number;
  grouped_count?: number;
  aggregation?: Aggregation | null;
  value_column?: string | null;
  group_column?: string | null;
  source_row_count?: number | null;
  valid_value_count?: number | null;
  truncated?: boolean;
};

export type Report = {
  id: number;
  source_filename?: string | null;
  dataset_version?: number | null;
  project_id: number;
  dataset_id: number;
  status: string;
  task_id: string | null;
  error_message: string | null;
  created_at: string;
};


function storeTokens(tokens: TokenResponse) {
  accessToken = tokens.access_token;
  refreshToken = tokens.refresh_token;
}

function clearTokens() {
  accessToken = null;
  refreshToken = null;
}

function expireSession() {
  sessionGeneration += 1;
  clearTokens();
  sessionExpiredListeners.forEach((listener) => listener());
}

function isDefinitiveRefreshFailure(error: unknown) {
  return axios.isAxiosError(error) && [400, 401, 403].includes(error.response?.status || 0);
}

async function rotateSession() {
  if (!refreshToken) throw new Error("The session cannot be renewed.");
  if (!refreshState || refreshState.token !== refreshToken) {
    const tokenBeingRotated = refreshToken;
    let promise!: Promise<string>;
    promise = apiClient
      .post<TokenResponse>("/auth/refresh", { refresh_token: tokenBeingRotated })
      .then(async (response) => {
        if (refreshToken !== tokenBeingRotated) {
          try {
            await apiClient.post("/auth/logout", { refresh_token: response.data.refresh_token });
          } catch {
            // The local session remains closed even if best-effort revocation is unavailable.
          }
          throw new Error("The session was closed while it was being renewed.");
        }
        storeTokens(response.data);
        return response.data.access_token;
      })
      .catch((error) => {
        if (refreshToken === tokenBeingRotated && isDefinitiveRefreshFailure(error)) expireSession();
        throw error;
      })
      .finally(() => {
        if (refreshState?.promise === promise) refreshState = null;
      });
    refreshState = { token: tokenBeingRotated, promise };
  }
  return refreshState.promise;
}

apiClient.interceptors.request.use((config) => {
  if (accessToken) config.headers.Authorization = `Bearer ${accessToken}`;
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const request = error.config as RetryableRequest | undefined;
    const isAuthenticationRequest = /\/auth\/(?:login|register|refresh|logout|password-reset)(?:\/|$|\?)/.test(String(request?.url || ""));
    if (error.response?.status === 401 && request && !request._retry && refreshToken && !isAuthenticationRequest) {
      request._retry = true;
      const renewedAccessToken = await rotateSession();
      request.headers.Authorization = `Bearer ${renewedAccessToken}`;
      return apiClient.request(request);
    }
    throw error;
  },
);


export function apiBaseUrl() {
  return String(apiClient.defaults.baseURL || "");
}

export function hasActiveSession() {
  return Boolean(accessToken && refreshToken);
}

export function onSessionExpired(listener: () => void) {
  sessionExpiredListeners.add(listener);
  return () => { sessionExpiredListeners.delete(listener); };
}

export async function checkApiHealth() {
  const healthUrl = apiBaseUrl().replace(/\/api\/v1\/?$/, "/health/ready");
  const response = await axios.get<{ status: string }>(healthUrl, { timeout: 5_000 });
  return response.data.status;
}

export async function authenticate(input: AuthenticationInput, signal?: AbortSignal) {
  const generation = ++sessionGeneration;
  const payload = input.intent === "register"
    ? { name: input.name, email: input.email, password: input.password }
    : { email: input.email, password: input.password };
  const response = await apiClient.post<TokenResponse>(`/auth/${input.intent}`, payload, { signal });
  if (signal?.aborted || generation !== sessionGeneration) {
    await apiClient.post("/auth/logout", { refresh_token: response.data.refresh_token }).catch(() => undefined);
    throw new DOMException("Authentication was superseded.", "AbortError");
  }
  storeTokens(response.data);
  return response.data;
}

export async function disconnectApi() {
  sessionGeneration += 1;
  const tokenToRevoke = refreshToken;
  clearTokens();
  if (!tokenToRevoke) return;
  try {
    await apiClient.post("/auth/logout", { refresh_token: tokenToRevoke });
  } catch {
    // Local credentials are cleared even when the remote service is unavailable.
  }
}

export function requirePositiveId(value: number, name = "Identifier") {
  if (!Number.isSafeInteger(value) || value <= 0) throw new Error(`${name} must be a positive safe integer.`);
  return value;
}

export async function listProjects(signal?: AbortSignal) {
  const response = await apiClient.get<Project[]>("/projects", { signal });
  for (const project of response.data) requirePositiveId(project.id, "Project ID");
  return response.data;
}

export async function createProject(name: string, signal?: AbortSignal) {
  const response = await apiClient.post<Project>("/projects", { name, description: "Workspace created from the DataFlow web application." }, { signal });
  requirePositiveId(response.data.id, "Project ID");
  return response.data;
}

export async function getOrCreatePortfolioProjects(signal?: AbortSignal) {
  const projects = await listProjects(signal);
  if (projects.length > 0) return projects;
  const created = await apiClient.post<Project>("/projects", {
    name: "Portfolio workspace",
    description: "Workspace created from the DataFlow web application.",
  }, { signal });
  requirePositiveId(created.data.id, "Project ID");
  return [created.data];
}

export async function listDatasets(projectId: number, signal?: AbortSignal) {
  requirePositiveId(projectId, "Project ID");
  const response = await apiClient.get<Dataset[]>(`/datasets/project/${projectId}`, { signal });
  for (const dataset of response.data) {
    requirePositiveId(dataset.id, "Dataset ID");
    if (dataset.project_id !== undefined && dataset.project_id !== projectId) throw new Error("The API returned a dataset from another project.");
  }
  return response.data;
}

type UploadOptions = {
  taskId: string;
  csvOptions?: CsvImportOptions;
  signal?: AbortSignal;
  onProgress?: (progress: number) => void;
};

export async function uploadDataset(projectId: number, file: File, options: UploadOptions) {
  requirePositiveId(projectId, "Project ID");
  const form = new FormData();
  form.append("file", file);
  if (options.csvOptions) form.append("csv_options", JSON.stringify(options.csvOptions));
  const response = await apiClient.post<{ dataset_id: number; task_id: string; status: string }>(
    `/datasets/project/${projectId}`,
    form,
    {
      headers: { "X-Task-ID": options.taskId },
      signal: options.signal,
      timeout: 120_000,
      onUploadProgress: (event) => {
        const total = event.total || file.size;
        if (total > 0) options.onProgress?.(Math.min(99, Math.round((event.loaded / total) * 100)));
      },
    },
  );
  options.onProgress?.(100);
  return response.data;
}

export async function fetchDataset(datasetId: number, signal?: AbortSignal) {
  requirePositiveId(datasetId, "Dataset ID");
  const response = await apiClient.get<Dataset>(`/datasets/${datasetId}`, { signal });
  if (response.data.id !== datasetId) throw new Error("The API returned a different dataset than requested.");
  return response.data;
}

export async function fetchDatasetPreview(datasetId: number, signal?: AbortSignal) {
  requirePositiveId(datasetId, "Dataset ID");
  const response = await apiClient.get<DatasetPreview>(`/datasets/${datasetId}/preview`, {
    params: { page: 1, page_size: 100 },
    signal,
  });
  return response.data;
}

export async function startDatasetProfile(datasetId: number, taskId: string, signal?: AbortSignal) {
  requirePositiveId(datasetId, "Dataset ID");
  const response = await apiClient.post<JobStatus>(`/datasets/${datasetId}/profile`, undefined, {
    headers: { "X-Task-ID": taskId },
    signal,
  });
  return response.data;
}

export async function fetchJobStatus(taskId: string, signal?: AbortSignal) {
  const response = await apiClient.get<JobStatus>(`/datasets/jobs/${taskId}`, { signal });
  return response.data;
}

export type CancelJobOptions = { retryNotFound?: boolean };

function wait(delayMs: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Request cancelled", "AbortError"));
      return;
    }
    const onAbort = () => {
      globalThis.clearTimeout(timeoutId);
      reject(new DOMException("Request cancelled", "AbortError"));
    };
    const timeoutId = globalThis.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, delayMs);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export async function cancelJob(taskId: string, options: CancelJobOptions = {}) {
  const delays = options.retryNotFound ? [0, 150, 350, 750, 1_250] : [0];
  let lastError: unknown;
  for (const delayMs of delays) {
    if (delayMs) await wait(delayMs);
    try {
      await apiClient.delete(`/datasets/jobs/${taskId}`);
      return;
    } catch (error) {
      lastError = error;
      if (!axios.isAxiosError(error) || error.response?.status !== 404) throw error;
    }
  }
  throw lastError;
}

export function isAmbiguousJobCreationError(error: unknown) {
  if (!axios.isAxiosError(error) || isRequestCancelled(error)) return false;
  const status = error.response?.status;
  return !status || [408, 425, 429].includes(status) || status >= 500;
}

export async function reconcileCreatedJob(taskId: string, signal?: AbortSignal) {
  const delays = [0, 200, 500, 1_000];
  for (const delayMs of delays) {
    if (delayMs) await wait(delayMs, signal);
    try {
      return await fetchJobStatus(taskId, signal);
    } catch (error) {
      if (isRequestCancelled(error)) throw error;
      if (!axios.isAxiosError(error)) return null;
      const status = error.response?.status;
      const retryable = !status || status === 404 || [408, 425, 429].includes(status) || status >= 500;
      if (!retryable) return null;
    }
  }
  return null;
}

export async function previewDatasetTransformation(
  datasetId: number,
  operation: string,
  parameters: object,
  expectedVersion: number,
  taskId: string,
  engine?: string,
) {
  requirePositiveId(datasetId, "Dataset ID");
  requirePositiveId(expectedVersion, "Dataset revision");
  const response = await apiClient.post<JobStatus>(`/datasets/${datasetId}/transform/preview`, {
    engine,
    operation,
    parameters,
    expected_version: expectedVersion,
  }, { headers: { "X-Task-ID": taskId } });
  return response.data;
}

export async function applyDatasetTransformation(
  datasetId: number,
  operation: string,
  parameters: object,
  expectedVersion: number,
  taskId: string,
  engine?: string,
) {
  requirePositiveId(datasetId, "Dataset ID");
  requirePositiveId(expectedVersion, "Dataset revision");
  const response = await apiClient.post<{
    transformation_id: number;
    task_id: string;
    status: string;
    reused: boolean;
  }>(
    `/datasets/${datasetId}/transform`,
    { operation, parameters, expected_version: expectedVersion, engine },
    { headers: { "Idempotency-Key": taskId, "X-Task-ID": taskId } },
  );
  return response.data;
}

export async function fetchTransformationHistory(datasetId: number, signal?: AbortSignal) {
  requirePositiveId(datasetId, "Dataset ID");
  const response = await apiClient.get<TransformationResult[]>(`/datasets/${datasetId}/transformations`, { signal });
  return response.data;
}

export async function undoDatasetTransformation(datasetId: number, expectedVersion: number, idempotencyKey: string) {
  requirePositiveId(datasetId, "Dataset ID");
  requirePositiveId(expectedVersion, "Dataset revision");
  const delays = [0, 250, 750];
  let lastError: unknown;
  for (const delayMs of delays) {
    if (delayMs) await wait(delayMs);
    try {
      const response = await apiClient.post<UndoReceipt>(
        `/datasets/${datasetId}/transformations/undo`,
        { expected_version: expectedVersion },
        { headers: { "Idempotency-Key": idempotencyKey } },
      );
      return response.data;
    } catch (error) {
      lastError = error;
      if (!isAmbiguousJobCreationError(error)) throw error;
    }
  }
  throw lastError;
}

function safeDownloadFilename(value: string) {
  const basename = value.replace(/\\/g, "/").split("/").pop()?.trim() || "";
  const filename = Array.from(basename, (character) => (
    character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127 || '<>:"|?*'.includes(character) ? "_" : character
  )).join("").replace(/[. ]+$/, "");
  return filename || null;
}

function datasetDownloadFilename(disposition: unknown) {
  if (typeof disposition !== "string") return "processed-dataset.bin";
  let regular: string | null = null;
  let extended: string | null = null;
  const parameters = /(?:^|;)\s*(filename\*?)\s*=\s*(?:"((?:\\.|[^"\\])*)"|([^;]*))/gi;
  for (const match of disposition.matchAll(parameters)) {
    const value = match[2] === undefined ? match[3].trim() : match[2].replace(/\\(.)/g, "$1");
    if (match[1].toLowerCase() === "filename") {
      regular = safeDownloadFilename(value);
      continue;
    }
    const encoded = /^([^']*)'[^']*'(.*)$/.exec(value);
    if (!encoded || /%(?![\da-f]{2})/i.test(encoded[2])) continue;
    try {
      const charset = encoded[1].toLowerCase();
      if (charset === "utf-8") extended = safeDownloadFilename(decodeURIComponent(encoded[2]));
      else if (charset === "iso-8859-1") {
        extended = safeDownloadFilename(encoded[2].replace(/%([\da-f]{2})/gi, (_, hex: string) => String.fromCharCode(parseInt(hex, 16))));
      }
    } catch {
      // An invalid extended value may still have a usable regular filename.
    }
  }
  return extended || regular || "processed-dataset.bin";
}

export async function downloadDataset(datasetId: number) {
  requirePositiveId(datasetId, "Dataset ID");
  const response = await apiClient.get<Blob>(`/datasets/${datasetId}/export`, { responseType: "blob" });
  return { blob: response.data, filename: datasetDownloadFilename(response.headers["content-disposition"]) };
}

export async function listDashboards(projectId: number, signal?: AbortSignal) {
  const response = await apiClient.get<Dashboard[]>(`/dashboards/project/${projectId}`, { signal });
  return response.data;
}

export async function createDashboard(projectId: number, name: string, signal?: AbortSignal) {
  const response = await apiClient.post<Dashboard>("/dashboards", {
    project_id: projectId,
    name,
    description: "Interactive dashboard created in DataFlow.",
    layout_json: {},
  }, { signal });
  return response.data;
}

export async function listCharts(dashboardId: number, signal?: AbortSignal) {
  const response = await apiClient.get<Chart[]>(`/dashboards/${dashboardId}/charts`, { signal });
  return response.data;
}

export async function createChart(
  dashboardId: number,
  input: Omit<Chart, "id" | "dashboard_id" | "created_at" | "filters_json">,
  signal?: AbortSignal,
) {
  const response = await apiClient.post<Chart>(`/dashboards/${dashboardId}/charts`, {
    ...input,
    filters_json: {},
  }, { signal });
  return response.data;
}

export async function fetchChartData(chartId: number, signal?: AbortSignal) {
  const response = await apiClient.get<ChartData>(`/dashboards/charts/${chartId}/data`, { signal });
  return response.data;
}

export async function listReports(projectId: number, signal?: AbortSignal) {
  requirePositiveId(projectId, "Project ID");
  const response = await apiClient.get<Report[]>(`/reports/project/${projectId}`, { signal });
  for (const report of response.data) {
    requirePositiveId(report.id, "Report ID");
    if (report.project_id !== projectId) throw new Error("The report list does not match the selected project.");
  }
  return response.data;
}

export async function createReport(projectId: number, datasetId: number, taskId: string) {
  const response = await apiClient.post<{ report_id: number; task_id: string; status: string }>(
    `/reports/project/${projectId}/dataset/${datasetId}`,
    undefined,
    { headers: { "X-Task-ID": taskId } },
  );
  return response.data;
}

export async function fetchReportStatus(reportId: number) {
  const response = await apiClient.get<{ report_id: number; status: string; download_url: string | null }>(
    `/reports/${reportId}`,
  );
  return response.data;
}

export async function downloadReport(reportId: number) {
  const response = await apiClient.get<Blob>(`/reports/${reportId}/download`, { responseType: "blob" });
  return response.data;
}

export async function deleteReport(reportId: number, projectId: number) {
  requirePositiveId(reportId, "Report ID");
  requirePositiveId(projectId, "Project ID");
  await apiClient.delete(`/reports/${reportId}`, { params: { project_id: projectId } });
}

export function describeApiError(error: unknown) {
  if (isRequestCancelled(error)) return "The operation was cancelled.";
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (error.code === "ECONNABORTED") return "The API took too long to respond.";
  }
  return error instanceof Error ? error.message : "The operation could not be completed.";
}

export function isRequestCancelled(error: unknown) {
  return axios.isCancel(error)
    || (axios.isAxiosError(error) && error.code === "ERR_CANCELED")
    || (error instanceof DOMException && error.name === "AbortError");
}

export async function fetchOperationCatalog(signal?: AbortSignal) {
  const response = await apiClient.get<import("./operation-contracts").OperationDefinition[]>("/datasets/operations", { signal });
  if (!Array.isArray(response.data) || !response.data.length || response.data.some((item) => !item.operation || !item.semantic_version || !item.parameters_schema || !item.engines || !Object.keys(item.engines).length)) throw new Error("The API returned an invalid operation catalog.");
  return response.data;
}

export type DatasetSnapshot = { id: string | null; version: number | null; sha256: string | null; size_bytes: number | null; integrity: "verified" | "unverified"; availability: "AVAILABLE" | "EXPIRED"; pinned: boolean; active: boolean; restorable: boolean; created_at: string | null; expired_at: string | null };

export async function fetchDatasetSnapshots(datasetId: number, signal?: AbortSignal) {
  return (await apiClient.get<DatasetSnapshot[]>(`/datasets/${datasetId}/snapshots`, { signal })).data;
}

export async function pinDatasetSnapshot(datasetId: number, snapshotId: string, pinned: boolean) {
  return (await apiClient.patch<DatasetSnapshot>(`/datasets/${datasetId}/snapshots/${snapshotId}`, { pinned })).data;
}

export type QualityRule = { id: string; kind: "not_null" | "unique" | "range" | "accepted_values" | "schema"; column?: string; min?: number | null; max?: number | null; values?: Array<string | number | boolean | null>; expected_schema?: Record<string, string>; allow_extra_columns?: boolean };
export type QualityContract = { id: number; dataset_id: number; version: number; name: string; rules: QualityRule[]; created_at: string };
export type QualityEvaluation = { id: number; contract_id: number; contract_version: number; dataset_version: number; snapshot_sha256: string | null; status: string; passed: boolean | null; task_id?: string; error_message?: string | null; created_at: string; completed_at: string | null; stale: boolean; result: { row_count: number; rule_count: number; passed_count: number; failed_count: number; rules: Array<{ rule_id: string; kind: string; column?: string; passed: boolean; checked_count: number; violation_count: number; message: string }> } | null };

export async function fetchQualityContracts(datasetId: number, signal?: AbortSignal) {
  return (await apiClient.get<QualityContract[]>(`/datasets/${datasetId}/quality/contracts`, { signal })).data;
}
export async function saveQualityContract(datasetId: number, name: string, rules: QualityRule[], expectedContractVersion: number, signal?: AbortSignal) {
  return (await apiClient.post<QualityContract>(`/datasets/${datasetId}/quality/contracts`, { name, rules, expected_contract_version: expectedContractVersion }, { signal })).data;
}
export async function fetchQualityEvaluations(datasetId: number, signal?: AbortSignal) {
  return (await apiClient.get<QualityEvaluation[]>(`/datasets/${datasetId}/quality/evaluations`, { signal })).data;
}
export async function startQualityEvaluation(datasetId: number, contractId: number, expectedVersion: number, taskId: string, signal?: AbortSignal) {
  return (await apiClient.post<{ evaluation_id: number; task_id: string; status: string; reused: boolean }>(`/datasets/${datasetId}/quality/evaluations`, { contract_id: contractId, expected_version: expectedVersion }, { headers: { "Idempotency-Key": taskId, "X-Task-ID": taskId }, signal })).data;
}
