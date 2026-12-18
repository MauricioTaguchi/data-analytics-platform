import { useEffect, useRef, useState } from "react";
import { createReport, deleteReport, describeApiError, downloadReport, fetchReportStatus, isAmbiguousJobCreationError, isRequestCancelled, listReports, reconcileCreatedJob, type JobStatus, type Report } from "../api-client";
import { useDialogFocus } from "../hooks/useDialogFocus";
import "./DeleteResourceDialog.css";

type Props = { projectName: string; live: boolean; projectId: number | null; datasetId: number | null; datasetName: string; rows: number; columns: number; externalBusy: boolean; onNotice: (message: string) => void; onTrack: (taskId: string, label: string) => Promise<JobStatus>; onBusyChange: (busy: boolean) => void };

function saveBlob(blob: Blob, filename: string) { const url = URL.createObjectURL(blob); const link = document.createElement("a"); link.href = url; link.download = filename; link.click(); URL.revokeObjectURL(url); }

function reportIdentifier(result: Record<string, unknown> | null | undefined) {
  const value = Number(result?.report_id);
  return Number.isInteger(value) && value > 0 ? value : null;
}

export function ReportsWorkspace({ projectName, live, projectId, datasetId, datasetName, rows, columns, externalBusy, onNotice, onTrack, onBusyChange }: Props) {
  const [reports, setReports] = useState<Report[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<Report | null>(null);
  const deleting = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const selected = target && target.project_id === projectId && reports?.includes(target) ? target : null;
  const dialog = useDialogFocus(Boolean(selected), () => { if (!deleting.current) setTarget(null); });
  const loading = Boolean(projectId && !reports && !loadError);
  const disabled = busy || externalBusy || loading;

  function reloadReports() {
    setLoadError("");
    setReports(null);
    setAttempt((value) => value + 1);
  }

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    void listReports(projectId, controller.signal)
      .then((items) => { if (!controller.signal.aborted) setReports(items); })
      .catch((error) => {
        if (!controller.signal.aborted && !isRequestCancelled(error)) setLoadError(describeApiError(error));
      });
    return () => controller.abort();
  }, [projectId, attempt]);

  async function generate() {
    if (!live || !projectId || !datasetId) { onNotice("Connect the API and upload a dataset to generate a data-quality PDF report."); return; }
    setBusy(true);
    onBusyChange(true);
    try {
      const taskId = crypto.randomUUID();
      let trackingId: string = taskId;
      let reportId: number | null = null;
      try {
        const queued = await createReport(projectId, datasetId, taskId);
        trackingId = queued.task_id;
        reportId = queued.report_id;
      } catch (error) {
        if (!isAmbiguousJobCreationError(error)) throw error;
        const recovered = await reconcileCreatedJob(taskId);
        if (!recovered) throw error;
      }
      const completed = await onTrack(trackingId, "PDF report");
      reportId ??= reportIdentifier(completed.result);
      if (!reportId) throw new Error("The completed report job did not identify its report.");
      const result = await fetchReportStatus(reportId);
      if (result.status !== "completed") throw new Error("PDF generation did not complete.");
      reloadReports();
      onNotice("The PDF report is ready to download.");
    } catch (error) { onNotice(describeApiError(error)); }
    finally { setBusy(false); onBusyChange(false); }
  }

  async function download(id: number) { try { saveBlob(await downloadReport(id), `dataflow-report-${id}.pdf`); } catch (error) { onNotice(describeApiError(error)); } }

  async function remove() {
    if (!selected || !projectId || disabled || deleting.current) return;
    deleting.current = true;
    setBusy(true);
    onBusyChange(true);
    try {
      await deleteReport(selected.id, projectId);
      onNotice(`Report #${selected.id} was deleted from “${projectName}”.`);
    } catch (error) {
      onNotice(describeApiError(error));
    } finally {
      // The server may have accepted a deletion even if its response was lost.
      setTarget(null);
      reloadReports();
      deleting.current = false;
      setBusy(false);
      onBusyChange(false);
      heading.current?.focus();
    }
  }

  function source(report: Report) {
    const name = report.source_filename || `Dataset #${report.dataset_id}`;
    return report.dataset_version == null ? name : `${name} · Revision ${report.dataset_version}`;
  }

  return <section className="reports-layout"><article className="panel report-preview"><div className="report-cover"><span>DATAFLOW / ANALYTICS REPORT</span><h2>{datasetName}</h2><p>Automated profiling summary and data-quality evidence</p><div className="report-kpis"><div><strong>{rows}</strong><span>Rows</span></div><div><strong>{columns}</strong><span>Columns</span></div><div><strong>{new Date().toLocaleDateString("en-US")}</strong><span>Generated</span></div></div></div></article>
    <article className="panel">
      <div className="panel-header">
        <div><h2 ref={heading} tabIndex={-1}>PDF reports</h2><p>{projectName || "Choose a project to see saved reports."}</p></div>
        <button className="primary" disabled={disabled || !live || !datasetId || Boolean(loadError)} onClick={generate}>
          {busy && !selected ? "Generating…" : "Generate PDF"}
        </button>
      </div>
      <div className="report-list" aria-busy={loading}>
        {loading ? <p role="status">Loading reports…</p>
          : loadError ? <div className="empty-state">
            <p role="alert">Could not load reports. {loadError}</p>
            <button className="secondary" disabled={disabled} onClick={reloadReports}>Retry reports</button>
          </div>
          : reports?.length ? reports.map((report) => (
            <div key={report.id}>
              <div>
                <strong>Report #{report.id}</strong>
                <span>{source(report)}</span>
                <span>{new Date(report.created_at).toLocaleString("en-US")}</span>
              </div>
              <span className={`status-pill ${report.status === "completed" ? "success" : ""}`}>{report.status}</span>
              <div className="report-actions">
                <button className="secondary" disabled={disabled || report.status !== "completed"}
                  onClick={() => download(report.id)}>Download</button>
                <button className="secondary" disabled={disabled || report.status === "queued" || report.status === "processing"}
                  onClick={() => setTarget(report)}>Delete</button>
              </div>
            </div>
          )) : <div className="empty-state"><strong>No generated reports</strong><span>Choose a saved dataset to generate your first PDF.</span></div>}
      </div>
    </article>
    {selected && <div className="dialog-backdrop" role="presentation">
      <section ref={dialog} tabIndex={-1} className="connection-dialog deletion-dialog" role="dialog"
        aria-modal="true" aria-labelledby="delete-report-title" aria-describedby="delete-report-summary" aria-busy={busy}>
        <div className="dialog-heading"><h2 id="delete-report-title">Delete report #{selected.id}?</h2></div>
        <div className="deletion-body">
          <p id="delete-report-summary">This removes the PDF for {source(selected)} from “{projectName}” (project #{projectId}). You cannot undo this action.</p>
          <div className="dialog-actions">
            <button className="secondary" disabled={busy} data-dialog-initial-focus="true" onClick={() => setTarget(null)}>Keep report</button>
            <button className="danger-button" disabled={disabled} onClick={remove}>{busy ? "Deleting…" : "Delete report"}</button>
          </div>
        </div>
      </section>
    </div>}
  </section>;
}
