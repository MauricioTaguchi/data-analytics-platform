# Where did Brazilian retail revenue rise while sales volume fell?

**Books, newspapers, magazines and stationery was the only one of eight retail activities that met both conditions.** Its nominal sales revenue rose **4.8%** in 2025 while sales volume fell **0.9%** against 2024. National retail as a whole grew on both measures, with revenue up 6.4% and volume up 1.6%.

A buyer planning the next stock order could read the 4.8% as a reason to order more. The volume series gives a reason to check that interpretation first. Compare units sold, realized prices and product mix for the same stores and items before increasing quantities. The national survey cannot identify which titles sold fewer copies or explain changes at an individual store.

[Open the eight activity records in DataFlow](https://mauriciotaguchi.com.br/demos/dataflow/?case=brazil-retail) · [View the chart and all eight activities](https://mauriciotaguchi.com.br/case-studies/brazil-retail.html) · [Download the activity-level data](sample-data/ibge-retail-2025.csv)

## How the comparison works

The source is IBGE's December 2025 *Pesquisa Mensal de Comércio* release. Each observation covers one Brazilian retail activity over January–December 2025 compared with January–December 2024. Both rates come directly from the annual cumulative column J (`Acumulado no ano` → `JAN-DEZ`). The row for books and stationery is J16 in each workbook. The national comparator is J7 in each workbook. [Sales volume, Table 1](https://ftp.ibge.gov.br/Comercio_e_Servicos/Pesquisa_Mensal_de_Comercio/Tabelas/2025/pmc_202512_01.xlsx) · [Nominal revenue, Table 6](https://ftp.ibge.gov.br/Comercio_e_Servicos/Pesquisa_Mensal_de_Comercio/Tabelas/2025/pmc_202512_06.xlsx)

The extract joins activities 1 through 8 across the tables. It omits overlapping subgroups such as furniture within furniture and appliances, and activities counted only in broader measures of retail. The national comparison uses IBGE's published aggregate. The CSV preserves the source's activity names in Portuguese.

Nominal revenue measures sales at current prices. IBGE calculates sales volume by deflating revenue with activity-specific price indices. The difference of **5.7 percentage points** is the arithmetic gap between the two published growth rates, with prices and product mix worth investigating separately. These are the figures from the December release, which may differ from later revised series. [IBGE release and methodology](https://ftp.ibge.gov.br/Comercio_e_Servicos/Pesquisa_Mensal_de_Comercio/Fasciculo_Indicadores_IBGE/2025/pmc_202512caderno.pdf)

## Reproduce the finding

From the repository root with Python and `openpyxl` installed, rebuild the CSV directly from the two IBGE workbooks and compare it with the committed extract. Use `--source-dir DIRECTORY` to read downloaded copies of the same workbooks offline.

```sh
python docs/sample-data/reproduce_ibge_retail.py > /tmp/ibge-retail-2025.csv
diff -u docs/sample-data/ibge-retail-2025.csv /tmp/ibge-retail-2025.csv
```

To check the result, import the CSV into a local DataFlow workspace or query it in DuckDB from the repository root. The strict inequalities select just activity 6.

```sql
SELECT activity_id, activity_pt, nominal_revenue_change_pct, sales_volume_change_pct, gap_pp
FROM read_csv_auto('docs/sample-data/ibge-retail-2025.csv')
WHERE nominal_revenue_change_pct > 0 AND sales_volume_change_pct < 0;
```
