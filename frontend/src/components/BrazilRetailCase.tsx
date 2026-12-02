import { useState } from "react";
import type { DataRow } from "../data-utils";
import "./SalesReplayCase.css";
import "./BrazilRetailCase.css";

const release = "https://ftp.ibge.gov.br/Comercio_e_Servicos/Pesquisa_Mensal_de_Comercio/Fasciculo_Indicadores_IBGE/2025/pmc_202512caderno.pdf";
const required = ["activity_pt", "nominal_revenue_change_pct", "sales_volume_change_pct"];
const signed = new Intl.NumberFormat("en-US", { signDisplay: "exceptZero", minimumFractionDigits: 1, maximumFractionDigits: 1 });

function rate(value: DataRow[string]) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function display(value: number | null, unit: string) {
  return value === null ? "—" : signed.format(value).replace("-", "−") + unit;
}

export function BrazilRetailCase({ rows, columns }: { rows: DataRow[]; columns: string[] }) {
  const [onlyMatches, setOnlyMatches] = useState(false);
  const missing = required.filter((field) => !columns.includes(field));
  const sectors = rows.map((row) => {
    const revenue = rate(row.nominal_revenue_change_pct);
    const volume = rate(row.sales_volume_change_pct);
    const name = typeof row.activity_pt === "string" && row.activity_pt.trim() ? row.activity_pt : null;
    const comparable = name !== null && revenue !== null && volume !== null;
    return { name, revenue, volume, gap: revenue !== null && volume !== null ? revenue - volume : null,
      comparable, matches: comparable && revenue > 0 && volume < 0 };
  });
  const matches = sectors.filter((sector) => sector.matches);
  const comparable = sectors.filter((sector) => sector.comparable).length;
  const displayed = onlyMatches ? matches : sectors;

  return <section className="panel sales-case retail-case" aria-labelledby="retail-case-title">
    <h2 id="retail-case-title" tabIndex={-1}>Where did revenue rise as sales volume fell?</h2>
    <p>IBGE’s December 2025 release compares January–December 2025 with January–December 2024 across Brazil’s eight main retail activities. Volume measures sales adjusted for price changes.</p>
    {missing.length ? <p role="status">The comparison needs {missing.join(", ")}. Undo the change in Transformations to restore the source columns.</p> : <>
      <label className="retail-filter"><input type="checkbox" checked={onlyMatches} onChange={(event) => setOnlyMatches(event.target.checked)} />
        Show only sectors with rising revenue and falling volume</label>
      <p className="retail-count" role="status">{comparable
        ? `${matches.length} of ${comparable} comparable sectors meet both conditions.`
        : "No comparable sectors in the current preview."}
        {sectors.length > comparable ? ` ${sectors.length - comparable} rows lack an activity name or a numeric rate.` : ""}</p>
      <table>
        <caption>Annual change by retail activity</caption>
        <thead><tr><th scope="col">Activity</th><th scope="col">Nominal revenue</th><th scope="col">Sales volume</th><th scope="col">Gap (pp)</th></tr></thead>
        <tbody>{displayed.map((sector, index) => <tr key={index} className={sector.matches ? "retail-match" : undefined}>
          <th scope="row" lang="pt-BR">{sector.name ?? "—"}</th><td>{display(sector.revenue, "%")}</td>
          <td>{display(sector.volume, "%")}</td><td>{display(sector.gap, " pp")}</td>
        </tr>)}</tbody>
      </table>
      <p>Gap is nominal growth minus volume growth, in percentage points. The filter changes this table only. The dataset and CSV export keep the full current preview.</p>
    </>}
    <p>IBGE source tables · <a href={release + "#page=29"}>Sales volume</a> · <a href={release + "#page=46"}>Nominal revenue</a></p>
  </section>;
}
