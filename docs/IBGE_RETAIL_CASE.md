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

## Did the annual pattern persist through 2025?

For books, newspapers, magazines and stationery, nominal revenue rose while sales volume fell in **six of 12 months** against the same month a year earlier. The qualifying months were January, February, April, June, September and December. January–February was the longest uninterrupted stretch. In five months both measures rose, and in March both fell (revenue −2.2%, volume −7.9%). March illustrates why a positive gap alone would misclassify a month. [Explore the monthly comparison](https://mauriciotaguchi.com.br/case-studies/brazil-retail.html#retail-monthly-title)

| Same-month change vs 2024 | October 2025 | November 2025 | December 2025 |
| --- | ---: | ---: | ---: |
| Nominal revenue | +6.1% | +11.3% | +3.0% |
| Sales volume | +1.0% | +6.0% | −1.6% |

A buyer considering a general stock cut based on the annual volume decline would have missed five months of volume growth. Check units, realized prices and stockouts for comparable titles and stores during the six qualifying months before setting the next order. The national rates describe the sector as a whole. Store-level evidence can guide order quantities for individual products.

**Source and release dates.** The monthly rates use one IBGE SIDRA snapshot retrieved on 2 December 2026. Table 8882, variable 11709 compares the month with the same month in the preceding year. The selection uses Brazil (N1), activity 103156, and index types 56733 (nominal revenue) and 56734 (sales volume). The fixed annual release above and the newer SIDRA snapshot can differ at monthly precision. For the annual cross-check, the December year-to-date value (variable 11710) in the snapshot agrees with the original release on both measures, +4.8% and −0.9%. Using the published year-to-date rates preserves the different weight each month carries in the annual result. [SIDRA table 8882](https://sidra.ibge.gov.br/tabela/8882) · [Official API query](https://servicodados.ibge.gov.br/api/v3/agregados/8882/periodos/202501-202512/variaveis/11709%7C11710?localidades=N1%5Ball%5D&classificacao=11046%5B56733,56734%5D%7C85%5B103156%5D) · [Frozen API response](sample-data/ibge-sidra-8882-books-2025.json) · [All 12 monthly observations](sample-data/ibge-books-monthly-2025.csv)

**Reproduction.** From the repository root, run the standard-library script to check the source checksum, verify year-end values against the annual extract, and rebuild the monthly CSV. Add `--check-live` to compare the reviewed series with the current IBGE API. A subsequent revision will be reported before any output is written.

```sh
python docs/sample-data/reproduce_ibge_books.py > /tmp/ibge-books-monthly-2025.csv
diff -u docs/sample-data/ibge-books-monthly-2025.csv /tmp/ibge-books-monthly-2025.csv
```

## Verify the published evidence in one command

From the repository root, with Python 3.12 and no third-party packages or network access:

```sh
python docs/sample-data/verify_ibge_evidence.py
# Optional machine-readable evidence file:
python docs/sample-data/verify_ibge_evidence.py --output ibge-evidence.json
```

The command checks the frozen SIDRA response's SHA256, all 12 published monthly observations, the eight annual activity IDs and comparison periods, the arithmetic gaps, and the books sector's December year-to-date agreement. It calculates the qualifying months, longest uninterrupted stretch (first in a tie), months with both measures rising or falling, and qualifying annual activities using strict revenue-positive/volume-negative conditions. A positive gap alone is insufficient: March has a positive gap while both measures fall.

The JSON includes the source URL, snapshot retrieval date, file fingerprints, calculated results and verification limits. Any mismatch exits with a nonzero status before emitting a report. The `analytical-evidence` CI job runs this command and regression tests on pull requests targeting main and on main/develop pushes, then retains `ibge-analytical-evidence` for 30 days. The evidence belongs to that workflow's checked-out commit; the frozen source date remains 2 December 2026.

**Scope:** monthly rates are checked against the preserved official response. Annual checks establish internal CSV consistency and independently cross-check only the books sector's two rates against SIDRA. Reproducing all eight annual observations from the original workbooks still requires the annual reproduction command above. These checks establish analytical reproducibility, not store-level decisions, realized savings, or current unrevised figures.

To run the regression checks locally:

```sh
python -m unittest discover -s docs/sample-data -p 'test_verify_ibge_evidence.py' -v
```
