import { useEffect, useMemo, useState } from "react";
import { previewCsvSample, readCsvFile, suggestCsvOptions, type CsvImportOptions, type CsvSample } from "../data-utils";
import { useDialogFocus } from "../hooks/useDialogFocus";
import "./CsvImportDialog.css";

const SAMPLE_BYTES = 256 * 1024;
type Props = {
  file: File;
  onClose: () => void;
  onConfirm: (options: CsvImportOptions) => void;
};

export function CsvImportDialog({ file, onClose, onConfirm }: Props) {
  const dialog = useDialogFocus(true, onClose);
  const [sample, setSample] = useState<CsvSample | null>(null);
  const [readError, setReadError] = useState("");
  const [options, setOptions] = useState<CsvImportOptions>({ delimiter: ",", decimal: ".", text_columns: [] });

  useEffect(() => {
    let active = true;
    void readCsvFile(file, SAMPLE_BYTES).then((nextSample) => {
      if (!active) return;
      setOptions(suggestCsvOptions(nextSample));
      setSample(nextSample);
    }).catch((error) => {
      if (active) setReadError(error instanceof Error ? error.message : "Could not read this file. Select it again to retry.");
    });
    return () => { active = false; };
  }, [file]);

  const preview = useMemo(() => {
    if (!sample) return null;
    try {
      return { ...previewCsvSample(sample, options), error: "" };
    } catch (error) {
      return { columns: [], rows: [], error: error instanceof Error ? error.message : "Cannot preview this CSV." };
    }
  }, [sample, options]);

  function toggleText(column: string) {
    setOptions((current) => ({
      ...current,
      infer_columns: current.text_columns.includes(column)
        ? [...(current.infer_columns ?? []), column]
        : current.infer_columns?.filter((item) => item !== column),
      text_columns: current.text_columns.includes(column)
        ? current.text_columns.filter((item) => item !== column)
        : [...current.text_columns, column],
    }));
  }

  return <div className="dialog-backdrop">
    <section ref={dialog} tabIndex={-1} className="connection-dialog csv-dialog" role="dialog" aria-modal="true" aria-labelledby="csv-title">
      <div className="dialog-heading">
        <div><h2 id="csv-title">Preview CSV import</h2><p>{file.name}</p></div>
        <button className="icon-button" aria-label="Close CSV preview" onClick={onClose}>×</button>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); if (preview && !preview.error) onConfirm(options); }}>
        <div className="csv-settings">
          <label>Column separator
            <select data-dialog-initial-focus="true" value={options.delimiter} onChange={(event) => setOptions({ ...options, delimiter: event.target.value as CsvImportOptions["delimiter"], text_columns: [], infer_columns: [] })}>
              <option value=",">Comma (,)</option><option value=";">Semicolon (;)</option><option value={"\t"}>Tab</option>
            </select>
          </label>
          <label>Decimal mark
            <select value={options.decimal} onChange={(event) => setOptions({ ...options, decimal: event.target.value as CsvImportOptions["decimal"] })}>
              <option value=".">Point (19.90)</option><option value=",">Comma (19,90)</option>
            </select>
          </label>
        </div>
        {preview && !preview.error ? <>
          <fieldset className="csv-text-columns">
            <legend>Keep columns as text</legend>
            <p>Preserve codes such as 0012 and literal text such as NA. Numbers outside the safe integer range always stay as text.</p>
            <div>{preview.columns.map((column) => <label key={column}>
              <input type="checkbox" checked={options.text_columns.includes(column)} onChange={() => toggleText(column)} />{column}
            </label>)}</div>
          </fieldset>
          <div className="csv-preview" role="region" aria-label="CSV preview table" tabIndex={0}>
            <table><caption>Sample preview · {preview.rows.length} {preview.rows.length === 1 ? "row" : "rows"}. Types are estimated from the sample.</caption>
              <thead><tr>{preview.columns.map((column) => <th scope="col" key={column}>{column}</th>)}</tr></thead>
              <tbody>{preview.rows.map((row, index) => <tr key={index}>{preview.columns.map((column) => <td key={column}>{row[column] === null ? <span aria-label="Missing value">—</span> : String(row[column])}</td>)}</tr>)}</tbody>
            </table>
          </div>
          {!preview.rows.length ? <p>{sample?.truncated ? "The first record exceeds the preview size. The full file will be checked during import." : "This file contains a header with no data rows."}</p> : null}
        </> : null}
        {readError || preview?.error ? <p role="alert">{readError || preview?.error}</p> : null}
        {!sample && !readError ? <p role="status">Reading sample…</p> : null}
        <div className="dialog-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button type="submit" className="primary" disabled={!preview || Boolean(preview.error)}>Import CSV</button></div>
      </form>
    </section>
  </div>;
}
