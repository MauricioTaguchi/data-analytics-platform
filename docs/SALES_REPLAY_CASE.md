# Which sales channel led after a duplicate was removed?

Retail leads by BRL 401.80 in the raw export. I checked the order numbers before using that result because the same order can appear twice in a combined export.

The [example CSV](../frontend/src/samples/sales-replay.csv) is a **synthetic extract**. It starts with orders `100002` through `100004` from [sales.csv](sample-data/sales.csv), repeats `100002`, and adds a second monitor purchase (`100005`). The notebook order `100001` is outside this batch. Amounts in this exercise are in BRL.

## Decide which records to keep

| Orders | Evidence in the batch | Decision |
| --- | --- | --- |
| `100002` twice | Same order ID and identical values in every column. This is the known replay in this extract. | Count the BRL 899.90 chair sale once. |
| `100003` and `100005` | Same customer, date, product and BRL 699.00 total. The example records two distinct purchases with separate order IDs. | Count both monitor sales. |
| `100004` | The keyboard order has no recorded amount. | Keep the order, exclude it from the sum and report one missing amount. |

Here, one source record represents one order. For a source with multiple line items per order, check its line identifier first. If the same order ID arrives with conflicting totals, reconcile the records with the source before choosing either amount.

## What changes in the report?

| Recorded order value (BRL) | Before cleanup | After removing the replay |
| --- | ---: | ---: |
| Retail | 1,799.80 | 899.90 |
| Online | 1,398.00 | 1,398.00 |
| All known amounts | 3,197.80 | 2,297.90 |

After the correction, **Online leads by BRL 498.10** on the recorded amounts. The keyboard order still needs a price. Matching on customer, date and total alone would also discard the second monitor purchase, cut Online to BRL 699.00, and incorrectly put Retail back in first place.

## Reproduce in DataFlow

[Replay the sales case in the public demo](https://mauriciotaguchi.com.br/demos/dataflow/?case=sales-replay), or select **Replay sales case** on the demo overview. Compare the original and current channel totals, remove the duplicate sale, and undo the change. All changes stay in browser memory.

To reproduce the case with a saved dataset:

1. [Run the complete platform](../README.md#run-the-complete-platform) and upload the [example CSV](../frontend/src/samples/sales-replay.csv) in **Datasets**.
2. In **Dashboards**, group by `channel`, choose `total` as the measure and `sum` as the aggregation. Compare the chart with the **Before cleanup** column.
3. In **Transformations**, choose **Remove duplicates**, preview the impact, then apply. The operation compares all columns. Five rows become four.
4. Rebuild the chart on the updated dataset to confirm Online leads. Undo the transformation and rebuild to recover the original totals.

## Execute the correctness replay

With the backend dependencies and development environment configured, run from `backend/`:

```sh
python -m app.operations.sales_case
python -m pytest tests/test_sales_case.py tests/test_chart_integrity.py -q
```

The replay uses the same CSV reader as the application. It checks the column names and record widths, then compares Pandas and DuckDB on the original and cleaned rows. It checks every documented order against the synthetic purchase details, including the customer, date, category and state. It also verifies that the missing keyboard price remains missing and the two monitor purchases remain separate. The output includes the totals and a SHA-256 digest of the input.

One [regression test](../backend/tests/test_sales_case.py) changes the monitor prices from BRL 699 each to BRL 698 and BRL 700. The two totals still agree, but the file no longer illustrates two purchases at the same price. The replay rejects that change.

After cleanup, the mean recorded order is **BRL 765.97**, using three known amounts (`2,297.90 / 3`). The missing fourth amount remains unresolved. Averaging the two channel means would give BRL 799.45 and weight unequal groups incorrectly. See [metric definitions](CHART_METRICS.md).

## Proposed pilot, not completed validation

The [session guide](VALIDATION_SESSIONS.md) describes a follow-up with an analyst and an engineer. The test is whether someone can reproduce the totals, identify the duplicate and explain why the missing price stays out of the average without help. I have no results from those sessions yet.
