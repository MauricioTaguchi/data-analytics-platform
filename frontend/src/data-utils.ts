type DataCell = string | number | boolean | null | DataCell[] | { [key: string]: DataCell };
export type DataRow = Record<string, DataCell>;

// The preview API preserves nested JSON and Parquet cells.
export function cellText(value: DataCell) {
  return value !== null && typeof value === "object" ? JSON.stringify(value) : String(value);
}

export type DataOperation = "drop_duplicates" | "fill_nulls" | "rename_columns" | "cast_types" | "drop_columns";

export type OperationOptions = { column?: string; value?: string };

function unsafeInteger(value: string) {
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value)
    && Math.abs(Number(value)) > Number.MAX_SAFE_INTEGER;
}

function coerceValue(value: string) {
  if (unsafeInteger(value.trim())) return value;
  const numericValue = Number(value);
  return value.trim() !== "" && Number.isFinite(numericValue) ? numericValue : value;
}

export function applyLocalOperation(rows: DataRow[], operation: DataOperation, options: OperationOptions = {}): DataRow[] {
  const copy = rows.map((row) => ({ ...row }));
  if (operation === "drop_duplicates") {
    return Array.from(new Map(copy.map((row) => [JSON.stringify(row), row])).values());
  }
  const column = options.column || Object.keys(copy[0] || {})[0];
  if (!column) return copy;
  if (operation === "fill_nulls") {
    const replacement = coerceValue(options.value || "0");
    return copy.map((row) => ({ ...row, [column]: row[column] ?? replacement }));
  }
  if (operation === "rename_columns") {
    const nextName = options.value?.trim() || `${column}_renamed`;
    return copy.map((row) => Object.fromEntries(
      Object.entries(row).map(([key, value]) => [key === column ? nextName : key, value]),
    ));
  }
  const targetType = options.value || "text";
  return copy.map((row) => {
    const value = row[column];
    if (value === null) return row;
    return { ...row, [column]: targetType === "number" ? Number(value) : String(value) };
  });
}

export function buildApiParameters(operation: DataOperation, options: OperationOptions) {
  const column = options.column || "";
  const value = options.value || "";
  if (operation === "fill_nulls") return { values: { [column]: coerceValue(value || "0") } };
  if (operation === "rename_columns") return { mapping: { [column]: value.trim() || `${column}_renamed` } };
  if (operation === "cast_types") return { mapping: { [column]: value === "number" ? "float64" : "string" } };
  return {};
}

export function calculateQuality(rows: DataRow[]) {
  const duplicateCount = rows.length - new Set(rows.map((row) => JSON.stringify(row))).size;
  const missingCount = rows.flatMap(Object.values).filter((value) => value === null || value === "").length;
  return { duplicateCount, missingCount, score: Math.max(0, Math.round(100 - duplicateCount * 5 - missingCount * 3)) };
}

export function exportCsvText(rows: DataRow[], columns: string[]): string {
  const quote = (value: string) => `"${value.replace(/"/g, '""')}"`;
  const encode = (value: DataRow[string] | undefined): string => {
    if (value === null || value === undefined) return "";
    if (typeof value === "string" || typeof value === "object") return quote(cellText(value));
    if (typeof value === "number" && !Number.isFinite(value)) {
      throw new Error("CSV export requires finite numbers. Correct invalid numeric values first.");
    }
    return String(value);
  };
  return `${[columns.map(quote).join(","), ...rows.map((row) => columns.map((column) => encode(row[column])).join(","))].join("\r\n")}\r\n`;
}

export type CsvImportOptions = { delimiter: "," | ";" | "\t"; decimal: "." | ","; text_columns: string[]; infer_columns?: string[] };
export type CsvSample = { text: string; truncated: boolean };
type CsvField = { text: string; quoted: boolean };

export async function readCsvFile(file: Blob, maxBytes = file.size): Promise<CsvSample> {
  const truncated = file.size > maxBytes;
  const bytes = await file.slice(0, maxBytes).arrayBuffer();
  let text: string;
  try {
    // A sample can end mid-character. The full-file read must validate its final bytes.
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes, { stream: truncated });
  } catch {
    throw new Error("Invalid CSV encoding. Save the file as UTF-8 and try again.");
  }
  if (text.includes("\u0000")) {
    throw new Error("CSV files cannot contain null bytes. Save the file as UTF-8 and remove any NUL characters.");
  }
  return { text, truncated };
}

function csvRecords(text: string, delimiter: string, preview: boolean, truncated: boolean, preserveSpaces: boolean) {
  const source = text.replace(/^\uFEFF/, "");
  const records: CsvField[][] = [];
  let record: CsvField[] = [];
  let field = "";
  let quoted = false;
  let wasQuoted = false;
  let closedQuote = false;
  const finishField = () => {
    record.push({ text: wasQuoted || preserveSpaces ? field : field.trim(), quoted: wasQuoted });
    field = "";
    wasQuoted = false;
    closedQuote = false;
  };
  const finishRecord = (lineBreak = false) => {
    const hasContent = record.length > 0 || field.trim() !== "" || wasQuoted
      || (lineBreak && records[0]?.length === 1);
    finishField();
    if (hasContent) records.push(record);
    record = [];
  };
  for (let index = 0; index < source.length; index += 1) {
    const character = source[index];
    const nextCharacter = source[index + 1];
    if (character === '"' && quoted && nextCharacter === '"') {
      field += '"'; index += 1;
    } else if (character === '"' && quoted) {
      quoted = false;
      closedQuote = true;
    } else if (character === '"' && field === "" && !closedQuote) {
      quoted = true;
      wasQuoted = true;
    } else if (character === delimiter && !quoted) finishField();
    else if ((character === "\n" || character === "\r") && !quoted) {
      if (character === "\r" && nextCharacter === "\n") index += 1;
      finishRecord(true);
      if (preview && records.length >= 9) break;
    } else {
      if (closedQuote || (character === '"' && !quoted)) {
        throw new Error("Invalid CSV quoting. Use double quotes around fields and double any quotes inside them.");
      }
      field += character;
    }
  }
  // A bounded sample can end inside a field. Only complete records count.
  if (!truncated && !(preview && records.length >= 9)) {
    if (quoted) throw new Error("Invalid CSV quoting. A quoted field was not closed.");
    finishRecord();
  }
  const [header, ...rows] = records;
  if (!header?.length || (!rows.length && !preserveSpaces)) throw new Error("The CSV file does not contain any data rows.");
  const columns = header.map((cell) => cell.text);
  if (columns.some((column) => column.trim() === "") || new Set(columns).size !== columns.length) {
    throw new Error("CSV column names must be nonempty and unique.");
  }
  for (const [index, values] of rows.entries()) {
    if (values.length !== columns.length) throw new Error(`CSV row ${index + 2} has ${values.length} fields; expected ${columns.length}.`);
  }
  return { columns, rows, quotedHeader: header.every((field) => field.quoted) };
}

export function parseCsvText(text: string, options?: CsvImportOptions): DataRow[] {
  if (options) return parseCsvImport(text, options).rows;
  const { columns, rows } = csvRecords(text, ",", false, false, false);
  return rows.slice(0, 100).map((values) => Object.fromEntries(columns.map((column, index) => {
    const cell = values[index];
    const value = cell.quoted ? cell.text : cell.text === "" ? null
      : cell.text === "true" ? true : cell.text === "false" ? false : coerceValue(cell.text);
    return [column, value];
  })));
}

const decimalPatterns = {
  ".": /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/,
  ",": /^[+-]?(?:\d+(?:,\d*)?|,\d+)(?:[eE][+-]?\d+)?$/,
};

// Standard pandas CSV missing markers. A text-column override preserves all nonempty literals.
const csvMissingValues = new Set(["", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan",
  "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null"]);

function interpretedRows(columns: string[], rows: CsvField[][], options: CsvImportOptions, preview = false): DataRow[] {
  const asText = new Set(options.text_columns);
  const infer = new Set(options.infer_columns);
  const types = columns.map((column, index) => {
    if (asText.has(column)) return "text";
    const populated = rows.map((row) => row[index].text).filter((value) => !csvMissingValues.has(value)).map((value) => value.trim());
    // The first long ID may occur after the eight-row sample. Keep the column consistent.
    if (populated.some((value) => unsafeInteger(value.replace(options.decimal, "."))
      || (!preview && !infer.has(column) && /^[+-]?0\d+$/.test(value)))) {
      asText.add(column);
      return "text";
    }
    if (populated.length && populated.every((value) => /^(true|false)$/i.test(value))) return "boolean";
    if (populated.every((value) => decimalPatterns[options.decimal].test(value)
      && Number.isFinite(Number(value.replace(options.decimal, "."))))) return "number";
    return "text";
  });
  return rows.slice(0, 100).map((row) => Object.fromEntries(columns.map((column, index) => {
    const value = row[index].text;
    if (value === "" || (!asText.has(column) && csvMissingValues.has(value))) return [column, null];
    if (types[index] === "boolean") return [column, value.trim().toLowerCase() === "true"];
    if (types[index] === "number" && value.trim()) return [column, Number(value.trim().replace(options.decimal, "."))];
    return [column, value];
  })));
}

export function suggestCsvOptions(sample: CsvSample): CsvImportOptions {
  let best: ReturnType<typeof csvRecords> | undefined;
  let delimiter: CsvImportOptions["delimiter"] = ",";
  for (const candidate of [",", ";", "\t"] as const) {
    try {
      const parsed = csvRecords(sample.text, candidate, true, sample.truncated, true);
      if (!best || parsed.columns.length > best.columns.length) {
        best = parsed;
        delimiter = candidate;
      }
    } catch {
      // Another delimiter may produce a consistent header and rows.
    }
  }
  const { columns, rows } = best ?? { columns: [], rows: [] };
  const cells = rows.flat().map((cell) => cell.text.trim());
  const commaDecimals = cells.some((value) => value.includes(",") && decimalPatterns[","].test(value));
  const pointDecimals = cells.some((value) => value.includes(".") && decimalPatterns["."].test(value));
  const decimal = commaDecimals && !pointDecimals ? "," : ".";
  const text_columns = columns.filter((_, index) => {
    const values = rows.map((row) => row[index]);
    // Local exports quote all headers and strings, and leave numbers unquoted.
    // Suggest text for quoted codes such as "NA", "true" and "19.90".
    if (best?.quotedHeader && values.some((cell) => cell.quoted)
      && values.every((cell) => cell.quoted || cell.text === "")) return true;
    return values.some((cell) => {
      const value = cell.text.trim();
      return /^[+-]?0\d+$/.test(value) || unsafeInteger(value.replace(decimal, "."));
    });
  });
  return { delimiter, decimal, text_columns };
}

export function parseCsvImport(text: string, options: CsvImportOptions) {
  const { columns, rows } = csvRecords(text, options.delimiter, false, false, true);
  return { columns, rows: interpretedRows(columns, rows, options) };
}

export function previewCsvSample(sample: CsvSample, options: CsvImportOptions) {
  const { columns, rows } = csvRecords(sample.text, options.delimiter, true, sample.truncated, true);
  return { columns, rows: interpretedRows(columns, rows, options, true) };
}
