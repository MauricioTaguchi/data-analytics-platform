import { useEffect, useRef, useState } from "react";
import axios from "axios";
import { checkApiHealth, describeApiError, downloadDataset, type AuthenticationInput } from "./api-client";
import { exportCsvText, type CsvImportOptions } from "./data-utils";
import { processingState } from "./processing-state";
import { deleteSavedResource, type DeletionTarget } from "./lifecycle-api";
import { CsvImportDialog } from "./components/CsvImportDialog";
import { DeleteResourceDialog } from "./components/DeleteResourceDialog";
import { WorkspacePicker } from "./components/WorkspacePicker";
import type { AccountMode } from "./account-utils";
import { AccountPanel } from "./components/AccountPanel";
import { ConnectionPanel } from "./components/ConnectionPanel";
import { DashboardWorkspace } from "./components/DashboardWorkspace";
import { BrazilRetailCase } from "./components/BrazilRetailCase";
import { SalesReplayCase } from "./components/SalesReplayCase";
import { DatasetWorkspace } from "./components/DatasetWorkspace";
import { LineageTimeline } from "./components/LineageTimeline";
import { OperationsMonitor } from "./components/OperationsMonitor";
import { ReportsWorkspace } from "./components/ReportsWorkspace";
import { QualityContracts } from "./components/QualityContracts";
import { SnapshotHistory } from "./components/SnapshotHistory";
import { TransformationBuilder } from "./components/TransformationBuilder";
import { WorkspaceSidebar, type WorkspaceSection } from "./components/WorkspaceSidebar";
import { WorkspaceIcon, type WorkspaceIconName } from "./components/WorkspaceIcon";
import { useAuthentication } from "./hooks/useAuthentication";
import { useDatasetUpload, type DemoSample } from "./hooks/useDatasetUpload";
import { useDialogFocus } from "./hooks/useDialogFocus";
import { isTerminalJobStatus, useProfilingJob } from "./hooks/useProfilingJob";
import { useTransformations } from "./hooks/useTransformations";
import { useTheme } from "./hooks/useTheme";

const TOUR_STEPS = [
  { title: "Start with trustworthy data", body: "Explore the sample, or sign in to save your datasets and return to your work later." },
  { title: "Measure before changing", body: "Quality, missing values, and duplicates remain visible before every transformation." },
  { title: "Deliver decisions, not files", body: "Build charts, export governed datasets, and generate auditable PDF reports." },
];

const SECTION_COPY: Record<WorkspaceSection, { title: string; subtitle: string }> = {
  overview: { title: "Analytics overview", subtitle: "Explore, transform, and trace your data." },
  datasets: { title: "Dataset workspace", subtitle: "Inspect schema, quality, completeness, and processing state." },
  transformations: { title: "Transformation pipeline", subtitle: "Preview, version, apply, and reverse governed data changes." },
  dashboards: { title: "Interactive dashboards", subtitle: "Create reusable charts backed by transformed datasets." },
  reports: { title: "Executive reports", subtitle: "Create PDF summaries of your saved data." },
  monitoring: { title: "Operations monitoring", subtitle: "Track background jobs, failures, progress, and cancellation." },
};

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob); const link = document.createElement("a");
  link.href = url; link.download = filename; link.click(); URL.revokeObjectURL(url);
}

const caseNotices = {
  "sales-replay": "Loaded the five-order sales case.",
  "brazil-retail": "Loaded eight retail activities from IBGE’s December 2025 release.",
};

export function App({ initialResetToken = null }: { initialResetToken?: string | null }) {
  const [initialSample] = useState<DemoSample>(() => {
    const requested = new URLSearchParams(window.location.search).get("case");
    return initialResetToken === null && (requested === "sales-replay" || requested === "brazil-retail") ? requested : "sample";
  });
  const { theme, toggleTheme } = useTheme();
  const auth = useAuthentication();
  const jobs = useProfilingJob();
  const workspace = useDatasetUpload(auth.project?.id ?? null, initialSample);
  const transformations = useTransformations(workspace.dataset, workspace.rows, workspace.setRows, workspace.refresh, jobs.track, workspace.columns, auth.live);
  const [activeSection, setActiveSection] = useState<WorkspaceSection>("overview");
  const [notice, setNotice] = useState(initialSample !== "sample" ? caseNotices[initialSample] : "Explore the sample, or sign in to save and reopen your own work.");
  const [busy, setBusy] = useState(false);
  const [lifecycleBusy, setLifecycleBusy] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);
  const [connectionOpen, setConnectionOpen] = useState(initialResetToken !== null);
  const [accountOpen, setAccountOpen] = useState(false);
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [deletionTarget, setDeletionTarget] = useState<DeletionTarget | null>(null);
  const [connectionOptions, setConnectionOptions] = useState<{ mode: AccountMode; email?: string; token?: string }>({ mode: initialResetToken !== null ? "reset" : "login", token: initialResetToken ?? undefined });
  const [tourStep, setTourStep] = useState<number | null>(initialResetToken !== null || initialSample !== "sample" ? null : 0);
  const tourDialog = useDialogFocus(tourStep !== null, () => setTourStep(null));
  const [apiStatus, setApiStatus] = useState("not checked");
  const lifecycleOperation = useRef(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);
  const workspaceHeading = useRef<HTMLHeadingElement>(null);
  const combinedBusy = busy || lifecycleBusy || auth.busy;
  const uploadDisabled = combinedBusy || (auth.live && !auth.project);
  const processing = processingState(jobs.jobs, workspace.uploadPhase, workspace.uploadProgress, workspace.workflowStatus);
  const uploadLabel = workspace.uploadPhase === "uploading"
    ? `Uploading ${workspace.uploadProgress}%`
    : combinedBusy ? "Processing…" : "Upload dataset";
  const rowCount = workspace.dataset?.row_count ?? workspace.rows.length;
  const columnCount = workspace.dataset?.column_count ?? workspace.columns.length;
  const sectionLabel = activeSection.charAt(0).toUpperCase() + activeSection.slice(1);
  const metrics: { label: string; value: number; caption: string; icon: WorkspaceIconName }[] = [
    { label: workspace.dataset ? "Dataset rows" : "Preview rows", value: rowCount, caption: workspace.dataset ? "Current dataset version" : "Rows in the local preview", icon: "rows" },
    { label: "Columns", value: columnCount, caption: "Attributes in this dataset", icon: "columns" },
    { label: "Transformations", value: transformations.history.length, caption: "Recorded history events", icon: "transformations" },
    { label: "Background tasks", value: jobs.jobs.length, caption: "Recent processing requests", icon: "monitoring" },
  ];

  function closeMobileNav() {
    setMobileNav(false);
    menuButton.current?.focus();
  }

  useEffect(() => {
    if (!mobileNav) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMobileNav(false);
        menuButton.current?.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [mobileNav]);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 761px)");
    const closeOnDesktop = () => { if (desktop.matches) setMobileNav(false); };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, []);

  useEffect(() => {
    if (auth.sessionExpiredAt === null) return;
    jobs.reset();
    workspace.reset();
    transformations.reset();
    setBusy(false);
    setAccountOpen(false);
    setDeletionTarget(null);
    setNotice("Your session expired. Sign in again to reopen your saved work.");
  }, [auth.sessionExpiredAt, jobs.reset, transformations.reset, workspace.reset]);

  async function connect(input: AuthenticationInput) {
    const project = await auth.connect(input);
    jobs.reset(); workspace.reset(); transformations.reset();
    setConnectionOpen(false); setNotice(project
      ? `Signed in to “${project.name}”. Choose a saved dataset to resume, or upload a new file.`
      : "You are signed in with no saved projects. Create a project before uploading a dataset.");
  }

  function openSignIn(mode: AccountMode = "login", email?: string) {
    setAccountOpen(false);
    setTourStep(null);
    setConnectionOptions({ mode, email });
    setConnectionOpen(true);
  }

  async function passwordResetComplete() {
    await auth.disconnect();
    jobs.reset(); workspace.reset(); transformations.reset();
    setAccountOpen(false);
    setConnectionOptions({ mode: "login" });
    setNotice("Your password was updated. Sign in again to reopen your saved work.");
  }

  async function runLifecycleOperation(operation: () => Promise<void>) {
    if (lifecycleOperation.current) return;
    lifecycleOperation.current = true;
    setLifecycleBusy(true);
    try {
      await operation();
    } finally {
      lifecycleOperation.current = false;
      setLifecycleBusy(false);
    }
  }

  async function cancelActiveWorkflows() {
    const uploadTaskId = await workspace.cancelUpload((taskId, options) => jobs.cancel(taskId, options));
    await Promise.allSettled(jobs.jobs
      .filter((job) => job.task_id !== uploadTaskId && !isTerminalJobStatus(job.status))
      .map((job) => jobs.cancel(job.task_id)));
  }

  async function disconnect() {
    await runLifecycleOperation(async () => {
      await cancelActiveWorkflows();
      jobs.reset();
      workspace.reset();
      transformations.reset();
      await auth.disconnect();
      setAccountOpen(false);
      setNotice("You're signed out. Your saved projects are safe, and the sample is ready to explore.");
    });
  }

  async function restoreSample() {
    await runLifecycleOperation(async () => {
      await cancelActiveWorkflows();
      jobs.reset();
      workspace.reset();
      transformations.reset();
      setNotice("The portfolio sample was restored.");
    });
  }

  function openCase(sample: keyof typeof caseNotices) {
    if (auth.live || combinedBusy) return;
    jobs.reset();
    workspace.reset(sample);
    transformations.reset();
    transformations.setOperation("drop_duplicates");
    setActiveSection("overview");
    setNotice(caseNotices[sample]);
    requestAnimationFrame(() => document.getElementById(sample === "brazil-retail" ? "retail-case-title" : "sales-case-title")?.focus());
  }

  function selectProject(projectId: number) {
    try {
      auth.selectProject(projectId);
      jobs.reset(); workspace.reset(); transformations.reset();
      setNotice("Project selected. Choose a saved dataset to continue its history.");
    } catch (error) { setNotice(describeApiError(error)); }
  }

  async function createWorkspace() {
    await runLifecycleOperation(async () => {
      try {
        const created = await auth.createWorkspace();
        jobs.reset(); workspace.reset(); transformations.reset();
        setNotice(`Created “${created.name}”. You can now upload a dataset.`);
      } catch (error) { setNotice(describeApiError(error)); }
    });
  }

  async function refreshWorkspace() {
    await runLifecycleOperation(async () => {
      try {
        const available = await auth.reloadProjects();
        if (!available.some((item) => item.id === auth.project?.id)) {
          jobs.reset(); workspace.reset(); transformations.reset();
        } else {
          try { await workspace.refresh(); }
          catch (error) {
            if (!axios.isAxiosError(error) || error.response?.status !== 404) throw error;
            jobs.reset(); workspace.reset(); transformations.reset();
          }
        }
        workspace.reloadCatalog();
        setNotice("Your saved workspace was refreshed. Choose an available dataset or create a project to continue.");
      } catch (error) { setNotice(describeApiError(error)); }
    });
  }

  function closeDeletion() {
    setDeletionTarget(null);
    requestAnimationFrame(() => {
      const active = document.activeElement;
      if (!active || active === document.body || active.closest('[role="dialog"]') || active.matches(":disabled")) {
        (auth.live && accountButton.current ? accountButton.current : workspaceHeading.current)?.focus();
      }
    });
  }

  async function deleteResource(confirmation: string, password: string) {
    if (!deletionTarget) return;
    const target = deletionTarget;
    await runLifecycleOperation(async () => {
      await deleteSavedResource(target, confirmation, password);
      jobs.reset(); workspace.reset(); transformations.reset();
      if (target.scope === "account") await auth.disconnect();
      else if (target.scope === "project") auth.forgetProject(target.id);
      else workspace.reloadCatalog();
      setAccountOpen(false);
      setActiveSection("overview");
      setNotice(target.scope === "account"
        ? "Your account is closed and you are signed out. File cleanup is pending; audit records and existing backups follow the operator's retention policy."
        : `The ${target.scope} was removed from your workspace. File cleanup is pending; audit records and existing backups follow the operator's retention policy.`);
      setDeletionTarget(null);
      requestAnimationFrame(() => workspaceHeading.current?.focus());
    });
  }

  async function openSavedDataset(datasetId: number) {
    setBusy(true);
    jobs.reset();
    setNotice("Opening the saved dataset and its current revision…");
    try {
      const dataset = await workspace.openDataset(datasetId);
      transformations.reset();
      setActiveSection("datasets");
      setNotice(`Opened “${dataset.original_filename}” at revision ${dataset.version}. Its transformation history is available without reuploading.`);
    } catch (error) { setNotice(describeApiError(error)); } finally { setBusy(false); }
  }

  async function upload(file?: File, options?: CsvImportOptions) {
    if (!file) return;
    if (!options && file.name.toLowerCase().endsWith(".csv")) { setCsvFile(file); return; }
    setCsvFile(null);
    if (auth.live && !auth.project) { setNotice("Create a project before uploading a dataset."); return; }
    setBusy(true); jobs.reset(); setNotice("Uploading and validating the dataset…");
    try {
      const result = await workspace.upload(file, auth.project?.id || null, jobs.track, transformations.reset, options);
      setNotice(result.mode === "live" ? "Your dataset is saved and ready to explore." : "CSV preview loaded. Sign in to save and process the full dataset.");
      setActiveSection("datasets");
    } catch (error) { setNotice(describeApiError(error)); } finally { setBusy(false); }
  }

  async function previewTransformation() {
    setBusy(true); try { await transformations.previewOperation(); setNotice("Transformation preview is ready for review."); }
    catch (error) { setNotice(describeApiError(error)); } finally { setBusy(false); }
  }

  async function applyTransformation() {
    setBusy(true); try { await transformations.applyOperation(); setNotice(auth.live ? "The version-controlled transformation completed successfully." : "The transformation was applied to the local demo."); }
    catch (error) { setNotice(describeApiError(error)); } finally { setBusy(false); }
  }

  async function undoTransformation() {
    setBusy(true); try { await transformations.undo(); setNotice("The latest completed transformation was reversed."); }
    catch (error) { setNotice(describeApiError(error)); } finally { setBusy(false); }
  }

  async function checkHealth() {
    setBusy(true); try { const status = await checkApiHealth(); setApiStatus(status); setNotice(`Service status: ${status}.`); }
    catch { setApiStatus("unavailable"); setNotice("The service is unavailable right now. You can keep exploring the sample."); } finally { setBusy(false); }
  }

  async function exportDataset() {
    try {
      if (workspace.dataset) {
        const download = await downloadDataset(workspace.dataset.id);
        saveBlob(download.blob, download.filename);
      } else {
        const csv = exportCsvText(workspace.rows, workspace.columns);
        saveBlob(new Blob([csv], { type: "text/csv;charset=utf-8" }), `preview-${workspace.datasetName}`);
      }
      setNotice(workspace.dataset ? "The current dataset version is ready for download." : `Exported ${workspace.rows.length} loaded preview rows. Local CSV previews include at most 100 source rows.`);
    } catch (error) { setNotice(describeApiError(error)); }
  }

  const content = activeSection === "datasets" ? <><DatasetWorkspace rows={workspace.rows} columns={workspace.columns} live={auth.live} processing={processing} /><QualityContracts key={workspace.dataset?.id || "demo"} datasetId={workspace.dataset?.id || null} version={workspace.dataset?.version || 0} columns={workspace.columns} busy={combinedBusy} onTrack={jobs.track} /></>
    : activeSection === "transformations" ? <div className="work-grid"><TransformationBuilder live={auth.live} busy={combinedBusy || transformations.undoNeedsRecovery || (auth.live && !workspace.dataset)} columns={workspace.columns} operation={transformations.operation} draft={transformations.draft} engine={transformations.engine} catalog={transformations.catalog} catalogError={transformations.catalogError} preview={transformations.preview} onOperation={transformations.setOperation} onDraft={transformations.setDraft} onEngine={transformations.setEngine} onRetryCatalog={transformations.retryCatalog} onPreview={previewTransformation} onApply={applyTransformation} /><div className="side-stack"><LineageTimeline history={transformations.history} sourceName={workspace.datasetName} live={auth.live} canUndo={auth.live ? transformations.history.some((item) => item.status === "completed" && !item.undone_at) : transformations.localSnapshots.length > 0} busy={combinedBusy || transformations.historyLoading} undoNeedsRecovery={transformations.undoNeedsRecovery} onUndo={undoTransformation} />{transformations.historyError ? <div className="notice" role="alert">History could not be loaded: {transformations.historyError}<button className="secondary" disabled={combinedBusy || transformations.historyLoading} onClick={() => void transformations.loadHistory().catch(() => undefined)}>Retry history</button></div> : null}{workspace.dataset ? <SnapshotHistory key={workspace.dataset.id} datasetId={workspace.dataset.id} version={workspace.dataset.version} busy={combinedBusy} /> : null}</div></div>
    : activeSection === "dashboards" ? <DashboardWorkspace key={`${auth.project?.id ?? "local"}:${workspace.dataset?.id ?? workspace.sample}:${workspace.dataset?.version ?? 0}`}
        defaults={!auth.live && workspace.sample === "brazil-retail" ? { dimension: "activity_pt", measure: "sales_volume_change_pct", aggregation: "mean" } : undefined}
        live={auth.live} projectId={auth.project?.id || null} datasetId={workspace.dataset?.id || null} rows={workspace.rows} columns={workspace.columns} externalBusy={combinedBusy} onNotice={setNotice} onBusyChange={setBusy} />
    : activeSection === "reports" ? <ReportsWorkspace key={auth.project?.id ?? "local"} projectName={auth.project?.name ?? ""} live={auth.live} projectId={auth.project?.id || null} datasetId={workspace.dataset?.id || null} datasetName={workspace.datasetName} rows={workspace.dataset?.row_count || workspace.rows.length} columns={workspace.dataset?.column_count || workspace.columns.length} externalBusy={combinedBusy} onNotice={setNotice} onTrack={jobs.track} onBusyChange={setBusy} />
    : activeSection === "monitoring" ? <OperationsMonitor jobs={jobs.jobs} live={auth.live} apiStatus={apiStatus} onResume={(taskId) => void jobs.resume(taskId).then(() => setNotice("Monitoring resumed and the job completed."), (error) => setNotice(describeApiError(error)))} onCancel={(taskId) => void jobs.cancel(taskId).then(() => setNotice("Cancellation requested. The worker will stop at the next safe checkpoint."), (error) => setNotice(describeApiError(error)))} />
    : <><section className="metric-grid hero-metrics" aria-label="Dataset summary">{metrics.map((metric) => <div className="metric-card" key={metric.label}><span className="metric-icon"><WorkspaceIcon name={metric.icon} size={21} /></span><span className="metric-label">{metric.label}</span><strong>{metric.value.toLocaleString("en-US")}</strong><small>{metric.caption}</small></div>)}</section><DatasetWorkspace rows={workspace.rows} columns={workspace.columns} live={auth.live} processing={processing} /></>;

  return <div className="app-shell">
    <WorkspaceSidebar activeSection={activeSection} mobileOpen={mobileNav} live={auth.live} busy={combinedBusy} onNavigate={setActiveSection} onCloseMobile={closeMobileNav} onCheckApi={checkHealth} onConnect={() => openSignIn()} onDisconnect={() => void disconnect()} />
    <main className="workspace" id="workspace-content"><header className="topbar">
      <button ref={menuButton} className="menu-button icon-button" onClick={() => setMobileNav((value) => !value)} aria-label="Open menu" aria-expanded={mobileNav} aria-controls="workspace-navigation"><WorkspaceIcon name="menu" /></button>
      <div className="breadcrumbs">Workspace <span>/</span> <strong>{sectionLabel}</strong></div>
      <div className="topbar-tools">{auth.live ? <button ref={accountButton} className="text-button" disabled={combinedBusy} onClick={() => setAccountOpen(true)}>Account</button> : null}<button className="text-button tour-trigger" onClick={() => setTourStep(0)}>Guided tour</button><button className="icon-button theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}><WorkspaceIcon name={theme === "dark" ? "sun" : "moon"} /></button></div>
    </header>
      <section className="dataset-heading"><div><div className="title-line"><h1 ref={workspaceHeading} tabIndex={-1}>{SECTION_COPY[activeSection].title}</h1><span className={auth.live ? "connected" : "connected demo"}><span className="status-dot" />{auth.live ? "Signed in" : "Demo mode"}</span></div><p>{SECTION_COPY[activeSection].subtitle}</p></div>
        <div className="top-actions"><button className="secondary" disabled={combinedBusy} onClick={() => void restoreSample()}>Use sample</button>{workspace.uploadPhase !== "idle" ? <button className="secondary" onClick={() => void workspace.cancelUpload((taskId, options) => jobs.cancel(taskId, options)).then((cancelled) => { if (cancelled) setNotice("Cancelling the active workflow…"); })}>Cancel workflow</button> : null}<label className={`primary file-button${uploadDisabled ? " disabled" : ""}`} aria-disabled={uploadDisabled}><WorkspaceIcon name="upload" size={17} />{uploadLabel}<input aria-label="Upload dataset file" type="file" accept=".csv,.xlsx,.xls,.json,.parquet" disabled={uploadDisabled} onChange={(event) => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; void upload(file); }} /></label></div>
      </section>
      <div className="notice" role="status" aria-live="polite"><span aria-hidden="true">i</span>{notice}</div>
      {auth.live ? <WorkspacePicker projects={auth.projects} projectId={auth.project?.id ?? null} datasets={workspace.datasets} datasetId={workspace.dataset?.id ?? null} loading={workspace.catalogLoading} error={workspace.catalogError} busy={combinedBusy} onProject={selectProject} onDataset={(datasetId) => void openSavedDataset(datasetId)} onRefresh={() => void refreshWorkspace()} onCreateProject={() => void createWorkspace()} onDeleteProject={() => { if (auth.project) setDeletionTarget({ scope: "project", id: auth.project.id, name: auth.project.name }); }} onDeleteDataset={() => { if (workspace.dataset) setDeletionTarget({ scope: "dataset", id: workspace.dataset.id, name: workspace.dataset.original_filename }); }} /> : null}
      <section className="dataset-strip" aria-label="Current dataset"><div className="dataset-identity"><span className="dataset-icon"><WorkspaceIcon name="datasets" size={18} /></span><strong title={workspace.datasetName}>{workspace.datasetName}</strong><span className="status-pill">{workspace.dataset ? `Revision ${workspace.dataset.version}` : "Local preview"}</span></div><button className="text-button" onClick={() => setActiveSection(activeSection === "transformations" ? "datasets" : "transformations")}>{activeSection === "transformations" ? "Inspect dataset" : "View transformations"}<WorkspaceIcon name="chevron" size={15} /></button></section>
      {!auth.live && activeSection === "overview" && <>
        {workspace.sample === "sales-replay" && <SalesReplayCase rows={workspace.rows} busy={combinedBusy} canUndo={transformations.localSnapshots.length > 0}
          onRemove={() => { transformations.applyDemoOperation("drop_duplicates", {}); setNotice("Removed duplicate rows from the sales case."); }}
          onUndo={undoTransformation} />}
        {workspace.sample === "brazil-retail" && <BrazilRetailCase rows={workspace.rows} columns={workspace.columns} />}
        {workspace.sample !== "sales-replay" && workspace.sample !== "brazil-retail" && <section className="sales-case-entry" aria-label="Case studies">
          <p>Explore a dataset</p>
          <div className="sales-case-actions">
            <button className="secondary" disabled={combinedBusy} onClick={() => openCase("sales-replay")}>Replay sales case</button>
            <button className="secondary" disabled={combinedBusy} onClick={() => openCase("brazil-retail")}>Explore Brazilian retail</button>
          </div>
        </section>}
      </>}
      {content}
      <footer className="workspace-footer"><div className="footer-summary"><WorkspaceIcon name="datasets" size={20} /><div><strong>{rowCount.toLocaleString("en-US")} {workspace.dataset ? "rows" : "preview rows"} <span>·</span> {columnCount} columns</strong><span>{workspace.dataset ? "Saved in your account" : "Local preview · up to 100 rows · local changes only"}</span></div></div><button className="primary" disabled={combinedBusy || transformations.undoNeedsRecovery} onClick={exportDataset}><WorkspaceIcon name="download" size={17} />{workspace.dataset ? "Export current version" : "Export preview CSV (up to 100 rows)"}</button></footer>
    </main>
    {connectionOpen ? <ConnectionPanel busy={auth.busy} initialMode={connectionOptions.mode} initialEmail={connectionOptions.email} resetToken={connectionOptions.token} onClose={() => { setConnectionOpen(false); setConnectionOptions({ mode: "login" }); if (auth.live) accountButton.current?.focus(); }} onSubmit={connect} onPasswordReset={passwordResetComplete} /> : null}
    {accountOpen && auth.live ? <AccountPanel busy={combinedBusy} onClose={() => setAccountOpen(false)} onSignOut={disconnect} onResetPassword={(email) => openSignIn("forgot", email)} onDeleteAccount={(profile) => { setAccountOpen(false); setDeletionTarget({ scope: "account", name: profile.email }); }} /> : null}
    {csvFile ? <CsvImportDialog file={csvFile} onClose={() => setCsvFile(null)} onConfirm={(options) => void upload(csvFile, options)} /> : null}
    {deletionTarget ? <DeleteResourceDialog target={deletionTarget} onClose={closeDeletion} onDelete={deleteResource} /> : null}
    {tourStep !== null ? <div className="tour-backdrop" role="presentation"><section ref={tourDialog} tabIndex={-1} className="tour-dialog" role="dialog" aria-modal="true" aria-labelledby="tour-title"><span className="tour-progress">{tourStep + 1} of {TOUR_STEPS.length}</span><h2 id="tour-title">{TOUR_STEPS[tourStep].title}</h2><p>{TOUR_STEPS[tourStep].body}</p><div className="tour-dots" aria-hidden="true">{TOUR_STEPS.map((_, index) => <span key={index} className={index === tourStep ? "active" : ""} />)}</div><div className="button-row"><button className="secondary" onClick={() => setTourStep(null)}>Skip tour</button><button className="primary" data-dialog-initial-focus="true" onClick={() => setTourStep(tourStep === TOUR_STEPS.length - 1 ? null : tourStep + 1)}>{tourStep === TOUR_STEPS.length - 1 ? "Explore DataFlow" : "Next"}</button></div></section></div> : null}
  </div>;
}
