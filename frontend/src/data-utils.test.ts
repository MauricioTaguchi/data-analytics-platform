import { describe, expect, it } from "vitest";
import { applyLocalOperation, buildApiParameters, calculateQuality, exportCsvText, parseCsvText, parseCsvImport, previewCsvSample, readCsvFile, suggestCsvOptions } from "./data-utils";

const rows = [
  { order_id: 1, total: 10 },
  { order_id: 1, total: 10 },
  { order_id: 2, total: null },
];

describe("data workspace utilities", () => {
  it("removes duplicate rows without mutating the input", () => {
    const result = applyLocalOperation(rows, "drop_duplicates");
    expect(result).toHaveLength(2);
    expect(rows).toHaveLength(3);
  });

  it("fills null values in the selected column and recalculates quality", () => {
    const result = applyLocalOperation(rows, "fill_nulls", { column: "total", value: "25" });
    expect(result[2].total).toBe(25);
    expect(calculateQuality(result).missingCount).toBe(0);
  });

  it("creates backend-compatible transformation parameters", () => {
    expect(buildApiParameters("rename_columns", { column: "total", value: "revenue" })).toEqual({
      mapping: { total: "revenue" },
    });
    expect(buildApiParameters("fill_nulls", { column: "total", value: "12" })).toEqual({
      values: { total: 12 },
    });
    expect(buildApiParameters("cast_types", { column: "total", value: "number" })).toEqual({
      mapping: { total: "float64" },
    });
    expect(buildApiParameters("drop_duplicates", {})).toEqual({});
  });

  it("renames columns and casts values without changing nulls", () => {
    const renamed = applyLocalOperation(rows, "rename_columns", { column: "total", value: "revenue" });
    expect(renamed[0]).toEqual({ order_id: 1, revenue: 10 });

    const castToText = applyLocalOperation(rows, "cast_types", { column: "order_id", value: "text" });
    expect(castToText[0].order_id).toBe("1");
    expect(applyLocalOperation(rows, "cast_types", { column: "total", value: "number" })[2].total).toBeNull();
  });

  it("parses quoted CSV fields without splitting embedded commas", () => {
    const result = parseCsvText('customer,product,total\n"Silva, Ana","24-inch Monitor",699');
    expect(result[0]).toEqual({ customer: "Silva, Ana", product: "24-inch Monitor", total: 699 });

    const escapedQuote = parseCsvText('customer,note\nAna,"Said ""hello"""');
    expect(escapedQuote[0]).toEqual({ customer: "Ana", note: 'Said "hello"' });
  });

  it("rejects empty CSV files with an actionable error", () => {
    expect(() => parseCsvText("customer,total\n")).toThrow("does not contain any data rows");
  });

  it("exports RFC-style escaped headers and fields with CRLF records", () => {
    const columns = ['nome,"cliente"', "nota\ncom quebra", "total", "ativo"];
    const source = [{ [columns[0]]: 'José, "Mário"', [columns[1]]: "  linha 1\nlinha 2\rfinal  ", total: 12.5, ativo: true }];
    const csv = exportCsvText(source, columns);

    expect(csv).toBe('"nome,""cliente""","nota\ncom quebra","total","ativo"\r\n"José, ""Mário""","  linha 1\nlinha 2\rfinal  ",12.5,true\r\n');
    expect(csv).not.toContain('\\"');
    expect(parseCsvText(csv)).toEqual(source);
  });

  it("round-trips empty strings, nulls, numeric-looking strings and booleans", () => {
    const source = [
      { id: "001", text: "", optional: null, enabled: false },
      { id: "false", text: "\r\n", optional: "  preserved  ", enabled: true },
    ];
    expect(parseCsvText(exportCsvText(source, ["id", "text", "optional", "enabled"]))).toEqual(source);
    expect(parseCsvText(exportCsvText([{ value: null }, { value: "" }, { value: null }], ["value"]))).toEqual([{ value: null }, { value: "" }, { value: null }]);
  });

  it("preserves requested column order and empty cells", () => {
    const csv = exportCsvText([{ a: 4, b: null, c: "☕" }, { a: null, b: null, c: null }], ["c", "b", "a"]);
    expect(csv).toBe('"c","b","a"\r\n"☕",,4\r\n,,\r\n');
    expect(parseCsvText(csv)).toEqual([{ c: "☕", b: null, a: 4 }, { c: null, b: null, a: null }]);
  });

  it("accepts a UTF-8 BOM and CRLF CSV input", () => {
    expect(parseCsvText('\uFEFFcustomer,total\r\n"Ana",12\r\n')).toEqual([{ customer: "Ana", total: 12 }]);
  });

  it.each([
    ['a,b\n"unfinished,1', "not closed"],
    ['a,b\n"closed"extra,1', "Invalid CSV quoting"],
    ['a,b\nunquoted"quote,1', "Invalid CSV quoting"],
    ["a,a\n1,2", "nonempty and unique"],
    ["a,\n1,2", "nonempty and unique"],
    ["a,b\n1,2,3", "3 fields; expected 2"],
    ["a,b\n1", "1 fields; expected 2"],
  ])("rejects malformed input instead of silently losing cells: %s", (csv, message) => {
    expect(() => parseCsvText(csv)).toThrow(message);
  });

  it("keeps the local preview bounded while validating every imported row", () => {
    const csv = `value\n${Array.from({ length: 105 }, (_, index) => index).join("\n")}`;
    expect(parseCsvText(csv)).toHaveLength(100);
    expect(() => parseCsvText(`${csv}\n1,2`)).toThrow("expected 1");
  });

  it("refuses to export invalid numeric results as plausible values", () => {
    expect(() => exportCsvText([{ total: Number.NaN }], ["total"])).toThrow("finite numbers");
    expect(() => exportCsvText([{ total: Number.POSITIVE_INFINITY }], ["total"])).toThrow("finite numbers");
  });
});

describe("CSV import settings", () => {
  it("preserves independent store codes and parses the Brazilian total in preview and local import", () => {
    const sample = { text: "\uFEFFloja;valor\r\n0012;19,90\r\n12;10,25\r\n", truncated: false };
    const options = suggestCsvOptions(sample);
    expect(options).toEqual({ delimiter: ";", decimal: ",", text_columns: ["loja"] });
    const result = parseCsvText(sample.text, options);
    expect(result).toEqual([{ loja: "0012", valor: 19.9 }, { loja: "12", valor: 10.25 }]);
    expect(result.reduce((sum, row) => sum + Number(row.valor), 0)).toBeCloseTo(30.15);
    expect(previewCsvSample(sample, options).rows).toEqual(result);
  });

  it("uses explicit choices with tab, escaped delimiters, literal NA and quoted numerics", () => {
    const sample = { text: 'id\tvalue\tnote\n"001"\t"1,20"\t"a\t""b"""\nNA\t2,00\t"two\nlines"\n\t\tlast', truncated: false };
    const options = suggestCsvOptions(sample);
    expect(options.delimiter).toBe("\t");
    expect(parseCsvText(sample.text, options)).toEqual([
      { id: "001", value: 1.2, note: 'a\t"b"' },
      { id: "NA", value: 2, note: "two\nlines" },
      { id: null, value: null, note: "last" },
    ]);
  });

  it("lets users change the numeric interpretation or explicitly preserve text", () => {
    const sample = { text: "id,amount,ok\n12,1.25,true\n0008,10,FALSE", truncated: false };
    const options = suggestCsvOptions(sample);
    expect(options.text_columns).toEqual(["id"]);
    const result = previewCsvSample(sample, { ...options, text_columns: ["amount"] });
    expect(result.rows).toEqual([{ id: 12, amount: "1.25", ok: true }, { id: 8, amount: "10", ok: false }]);
  });

  it("limits preview to complete records, tolerating a byte boundary inside a quoted field", () => {
    const sample = { text: 'id;note\n1;"two\nlines"\n2;"partial', truncated: true };
    expect(previewCsvSample(sample, suggestCsvOptions(sample)).rows).toEqual([{ id: 1, note: "two\nlines" }]);
    const header = { text: "id;note\n1;very long text", truncated: true };
    expect(previewCsvSample(header, suggestCsvOptions(header))).toEqual({ columns: ["id", "note"], rows: [] });
    const many = { text: "id\n" + Array.from({ length: 12 }, (_, n) => n + 1).join("\n"), truncated: false };
    expect(previewCsvSample(many, suggestCsvOptions(many)).rows).toHaveLength(8);
  });

  it("keeps literal NA identifiers while omitting pandas missing values from numeric inference", () => {
    const sample = { text: "loja;valor\n001;1,25\nNA;NA\nNULL;2,50\n003;N/A\nN/A;NaN", truncated: false };
    const options = suggestCsvOptions(sample);
    const expected = [
      { loja: "001", valor: 1.25 }, { loja: "NA", valor: null }, { loja: "NULL", valor: 2.5 },
      { loja: "003", valor: null }, { loja: "N/A", valor: null },
    ];
    expect(previewCsvSample(sample, options).rows).toEqual(expected);
    expect(parseCsvImport(sample.text, options).rows).toEqual(expected);
  });

  it("preserves the schema of an empty dataset", () => {
    const sample = { text: "loja;valor\n", truncated: false };
    const options = suggestCsvOptions(sample);
    expect(previewCsvSample(sample, options)).toEqual({ columns: ["loja", "valor"], rows: [] });
    expect(parseCsvImport(sample.text, options)).toEqual({ columns: ["loja", "valor"], rows: [] });
  });

  it("preserves distinct long IDs first seen after the eight-row preview", () => {
    const text = ["id,total", ...Array.from({ length: 8 }, (_, i) => `${i + 1},10`),
      "9007199254740992,25", "9007199254740993,25"].join("\n");
    const options = suggestCsvOptions({ text, truncated: false });
    expect(options.text_columns).toEqual([]);
    const { rows } = parseCsvImport(text, options);
    expect(rows[0]).toEqual({ id: "1", total: 10 });
    expect(rows.slice(-2)).toEqual([
      { id: "9007199254740992", total: 25 }, { id: "9007199254740993", total: 25 },
    ]);
    expect(calculateQuality(rows).duplicateCount).toBe(0);
    expect(parseCsvText(text).slice(-2)).toEqual(rows.slice(-2));
  });

  it("flags malformed rows and protects identifiers outside JavaScript's safe integer range", () => {
    const sample = { text: "id,note\n9007199254740993,ok", truncated: false };
    expect(suggestCsvOptions(sample).text_columns).toEqual(["id"]);
    expect(() => previewCsvSample({ ...sample, text: sample.text + "\n1,2,3" }, suggestCsvOptions(sample))).toThrow("3 fields; expected 2");
  });
});

describe("CSV byte decoding", () => {
  it("preserves accents across preview boundaries and strips the UTF-8 BOM", async () => {
    const file = new Blob(["\uFEFFSão"]);
    await expect(readCsvFile(file, 5)).resolves.toEqual({ text: "S", truncated: true });
    await expect(readCsvFile(file)).resolves.toEqual({ text: "São", truncated: false });
  });

  it("rejects null bytes and invalid or incomplete UTF-8, including after the sample", async () => {
    const badId = new Blob(["loja\nCentro\u0000A\nCentro\u0000B"]);
    await expect(readCsvFile(badId)).rejects.toThrow("null bytes");
    const file = new Blob(["loja\nSão Paulo\n", new Uint8Array([0xc3])]);
    await expect(readCsvFile(file, 5)).resolves.toEqual({ text: "loja\n", truncated: true });
    await expect(readCsvFile(file)).rejects.toThrow("UTF-8");
    await expect(readCsvFile(new Blob([new Uint8Array([0xff, 0xfe])]))).rejects.toThrow("UTF-8");
  });
});

describe("CSV integrity across import, export and reimport", () => {
  it("keeps blank one-column rows in the dialog import path", () => {
    const original = 'id\nA\n""\nB\n';
    const { columns, rows } = parseCsvImport(original, suggestCsvOptions({ text: original, truncated: false }));
    expect(rows).toEqual([{ id: "A" }, { id: null }, { id: "B" }]);
    const text = exportCsvText(rows, columns);
    const sample = { text, truncated: false };
    const options = suggestCsvOptions(sample);
    expect(previewCsvSample(sample, options).rows).toEqual(rows);
    expect(parseCsvImport(text, options).rows).toEqual(rows);
  });

  it("keeps quoted identifiers and literal missing markers distinct from missing cells", () => {
    const rows = [{ id: "NA", code: "true", cost: "19.90" }, { id: null, code: "TRUE", cost: "20.00" }];
    const text = exportCsvText(rows, ["id", "code", "cost"]);
    const options = suggestCsvOptions({ text, truncated: false });
    expect(parseCsvImport(text, options).rows).toEqual(rows);
  });

  it.each([
    ["1", "0001"],
    ["9007199254740992.0", "9007199254740993.0"],
    ["9.007199254740992e15", "9.007199254740993e15"],
  ])("protects late codes %s and %s from numeric coercion", (first, second) => {
    const text = ["id,total", ...Array.from({ length: 8 }, (_, i) => `${i + 2},10`),
      `${first},25`, `${second},25`, "NA,5", ",5"].join("\n");
    const options = suggestCsvOptions({ text, truncated: false });
    const { rows } = parseCsvImport(text, options);
    expect(rows.slice(-4).map((row) => row.id)).toEqual([first, second, "NA", null]);
    expect(calculateQuality(rows).duplicateCount).toBe(0);
  });

  it("lets a user explicitly infer a padded number but protects large IDs", () => {
    const text = "id,code\n9007199254740993,0001";
    const options = { ...suggestCsvOptions({ text, truncated: false }), text_columns: [], infer_columns: ["id", "code"] };
    expect(parseCsvImport(text, options).rows).toEqual([{ id: "9007199254740993", code: 1 }]);
  });
});
