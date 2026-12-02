import { expect, it } from "vitest";
import canonicalCsv from "../../docs/sample-data/ibge-retail-2025.csv?raw";
import bundledCsv from "./samples/ibge-retail-2025.csv?raw";

it("ships the same IBGE observations as the reproducible public extract", () => {
  expect(bundledCsv).toBe(canonicalCsv);
});
