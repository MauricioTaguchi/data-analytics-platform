"""Keep source identifiers intact through import, previews and analysis."""
from __future__ import annotations

import json
import math
from typing import Any
from numbers import Integral
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq


def _restore_types(frame: pd.DataFrame) -> pd.DataFrame:
    """Infer native values only after reading text and nulls without coercion."""
    for name, series in frame.items():
        kind = pd.api.types.infer_dtype(series, skipna=True)
        if kind == "integer":
            values = series.dropna()
            minimum, maximum = int(values.min()), int(values.max())
            if minimum < -(2**63) or maximum >= 2**64 or (minimum < 0 and maximum >= 2**63):
                raise ValueError("Integer outside the supported range. Supply identifiers as text.")
            signed = maximum < 2**63
            if len(values) < len(series):
                frame[name] = series.astype("Int64" if signed else "UInt64")
            else:
                frame[name] = series.astype("int64" if signed else "uint64")
        elif kind == "mixed-integer-float":
            # A single fractional value would otherwise round a large integer.
            if any(isinstance(v, Integral) and abs(int(v)) >= 2**53 for v in series):
                raise ValueError("Cannot combine exact large integers with decimals. Supply identifiers as text.")
            frame[name] = series.astype("float64")
        elif kind in {"floating", "boolean", "datetime", "datetime64"}:
            frame[name] = series.infer_objects()
    return frame


def read_workbook(workbook: pd.ExcelFile, row_limit: int) -> pd.DataFrame:
    # Excel's cell type distinguishes "0012" from 12. Only empty cells are null.
    frame = pd.read_excel(workbook, nrows=row_limit + 1, dtype=object, keep_default_na=False, na_values=[""])
    return _restore_types(frame)


def _json_decimal(token: str) -> float:
    value = float(token)
    if not math.isfinite(value) or abs(value) >= 2**53:
        raise ValueError("Unsafe JSON decimal or exponent. Use an integer literal or text for exact identifiers.")
    return value


def _check_nested_values(series: pd.Series) -> None:
    # Parquet has one field set per struct. Unifying a missing field and a
    # field explicitly set to null would change which rows compare equal.
    fields: dict[tuple, frozenset] = {}
    decimals: set[tuple] = set()
    large_integers: set[tuple] = set()

    def visit(value: Any, path: tuple) -> None:
        if isinstance(value, dict):
            keys = frozenset(value)
            if fields.setdefault(path, keys) != keys:
                raise ValueError("Nested JSON objects at the same position must have identical fields.")
            for key, item in value.items():
                visit(item, (*path, key))
        elif isinstance(value, list):
            for item in value:
                visit(item, (*path, None))
        elif isinstance(value, int) and abs(value) >= 2**53:
            large_integers.add(path)
        elif isinstance(value, float) and math.isfinite(value):
            decimals.add(path)

    for item in series:
        visit(item, ())
    if decimals & large_integers:
        raise ValueError("Cannot combine exact large integers with decimals. Supply identifiers as text.")


def read_json(path: Path) -> pd.DataFrame:
    with path.open(encoding="utf-8-sig") as stream:
        records = json.load(stream, parse_float=_json_decimal, parse_constant=_json_decimal)
    if isinstance(records, dict):
        # Construct indexed columns explicitly. Building a frame directly from
        # nested mappings can promote integer values to float before dtype=object.
        records = {key: pd.Series(value, dtype=object) if isinstance(value, dict) else value
                   for key, value in records.items()}
    frame = _restore_types(pd.DataFrame(records, dtype=object))
    for _, series in frame.select_dtypes(include="object").items():
        if pd.api.types.infer_dtype(series, skipna=True) in {"mixed", "mixed-integer"}:
            _check_nested_values(series)
    return frame


def arrow_frame(table: pa.Table) -> pd.DataFrame:
    """Restore nullable integers from their original buffers, without float64."""
    frame = table.to_pandas()
    for name, column in zip(table.column_names, table.columns, strict=True):
        if name not in frame:
            continue
        if pa.types.is_nested(column.type):
            # A non-null list or struct can contain nullable integers. Pandas
            # otherwise converts children to float before the parent is read.
            frame[name] = pd.Series(column.to_pylist(), index=frame.index, dtype=object)
        elif column.null_count and pa.types.is_integer(column.type) and pd.api.types.is_float_dtype(frame[name]):
            prefix = "UInt" if pa.types.is_unsigned_integer(column.type) else "Int"
            dtype = pd.api.types.pandas_dtype(f"{prefix}{column.type.bit_width}")
            frame[name] = dtype.__from_arrow__(column)
    return frame


def read_parquet(path: Path, columns: list[str] | None = None) -> pd.DataFrame:
    with pq.ParquetFile(path) as parquet:
        return arrow_frame(parquet.read(columns=columns))
