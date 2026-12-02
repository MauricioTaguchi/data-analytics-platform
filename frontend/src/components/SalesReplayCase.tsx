import { useEffect, useRef } from "react";
import { calculateQuality, type DataRow } from "../data-utils";
import { SALES_REPLAY_ROWS } from "../sales-replay";
import { buildLocalChartData } from "./DashboardWorkspace";
import "./SalesReplayCase.css";

const brl = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

function channelTotals(rows: DataRow[]) {
  const chart = buildLocalChartData(rows, "channel", "total", "sum");
  const totals = new Map<string, number>();
  for (const [index, label] of chart.labels.entries()) {
    totals.set(String(label), Number(chart.values[index]));
  }
  return { totals, sum: [...totals.values()].reduce((sum, amount) => sum + amount, 0),
    missing: chart.omitted_count ?? 0, recorded: chart.valid_value_count ?? 0 };
}

const original = channelTotals(SALES_REPLAY_ROWS);
const formatted = (value: number | undefined) => value === undefined ? "—" : brl.format(value);

function leader(totals: Map<string, number>, recorded: number) {
  if (!recorded || totals.size < 2) return "There are too few recorded channel totals to compare.";
  const ranked = [...totals.entries()].sort((left, right) => right[1] - left[1]);
  const [[firstChannel, firstTotal], [secondChannel, secondTotal]] = ranked;
  if (firstTotal === secondTotal) return `${firstChannel} and ${secondChannel} are tied on recorded amounts.`;
  return `${firstChannel} leads ${secondChannel} by ${brl.format(firstTotal - secondTotal)} on recorded amounts.`;
}

type Props = {
  rows: DataRow[];
  busy: boolean;
  canUndo: boolean;
  onRemove: () => void;
  onUndo: () => Promise<void>;
};

export function SalesReplayCase({ rows, busy, canUndo, onRemove, onUndo }: Props) {
  const removeButton = useRef<HTMLButtonElement>(null);
  const undoButton = useRef<HTMLButtonElement>(null);
  const focusAfterChange = useRef<"remove" | "undo" | null>(null);
  const comparable = rows.length > 0 && "total" in rows[0] && "channel" in rows[0];
  const current = comparable ? channelTotals(rows) : null;
  const channels = [...new Set([...original.totals.keys(), ...(current?.totals.keys() ?? [])])];
  const { duplicateCount } = calculateQuality(rows);
  useEffect(() => {
    if (busy || !focusAfterChange.current) return;
    const target = focusAfterChange.current === "remove" ? removeButton.current : undoButton.current;
    if (!target) return;
    const frame = requestAnimationFrame(() => {
      const active = document.activeElement;
      if (!active || active === document.body || active === document.documentElement
        || active === removeButton.current || active === undoButton.current) {
        if (!target.disabled) target.focus();
        else if (!undoButton.current?.disabled) undoButton.current?.focus();
      }
      focusAfterChange.current = null;
    });
    return () => cancelAnimationFrame(frame);
  }, [busy, canUndo, comparable, duplicateCount]);

  return <section className="panel sales-case" aria-labelledby="sales-case-title">
    <h2 id="sales-case-title" tabIndex={-1}>Which sales channel leads?</h2>
    <p>Each row represents an order. Inspect the order IDs and recorded amounts below to decide which sales to count.</p>
    {current ? <>
      <table>
        <caption>Recorded order value by channel</caption>
        <thead><tr><th scope="col">Channel</th><th scope="col">Original</th><th scope="col">Current</th></tr></thead>
        <tbody>{channels.map((channel) => <tr key={channel}><th scope="row">{channel}</th>
          <td>{formatted(original.totals.get(channel))}</td><td>{formatted(current.totals.get(channel))}</td></tr>)}</tbody>
        <tfoot><tr><th scope="row">Known total</th><td>{brl.format(original.sum)}</td><td>{brl.format(current.sum)}</td></tr></tfoot>
      </table>
      <p className="sales-case-result" aria-live="polite">{leader(current.totals, current.recorded)}</p>
      <p>{rows.length} rows · {current.recorded} recorded amounts · {current.missing} missing or unusable {current.missing === 1 ? "amount" : "amounts"}.</p>
    </> : <p>Undo your last change to restore the channel and total columns for this comparison.</p>}
    <div className="sales-case-actions">
      <button ref={removeButton} className="primary" disabled={busy || !comparable || !duplicateCount} onClick={() => {
        focusAfterChange.current = "undo";
        onRemove();
      }}>Remove duplicate {duplicateCount > 1 ? "sales" : "sale"}</button>
      <button ref={undoButton} className="secondary" disabled={busy || !canUndo} onClick={async () => {
        focusAfterChange.current = "remove";
        await onUndo();
      }}>Undo last change</button>
    </div>
  </section>;
}
