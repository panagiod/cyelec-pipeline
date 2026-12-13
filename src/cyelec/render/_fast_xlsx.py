"""Lightweight OpenPyXL-compatible workbook accumulator backed by Rust ``cyelec_core.xlsx``.

Records cells, styles, dimensions, freeze panes, and print setup in flat Python primitives
with zero OpenPyXL ``Cell`` / ``StyleProxy`` / XML allocations, then flushes the entire
workbook in one GIL-released ``rust_xlsxwriter`` call.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openpyxl.utils import column_index_from_string

from cyelec.rust_accel import get_xlsx

_CELL_REF_RE = re.compile(r"^([A-Za-z]+)([0-9]+)$")
_UNSET: Any = object()


def _parse_rgb_hex(color_obj: Any) -> int | None:
    if color_obj is None:
        return None
    rgb = getattr(color_obj, "rgb", None)
    if not isinstance(rgb, str) or not rgb:
        return None
    cleaned = rgb.strip().lstrip("#")
    if len(cleaned) == 8:
        cleaned = cleaned[2:]
    if len(cleaned) != 6:
        return None
    try:
        return int(cleaned, 16)
    except ValueError:
        return None


def _parse_a1(ref: str) -> tuple[int, int]:
    """Convert 1-indexed A1 reference (e.g. 'C9') to (row_1based, col_1based)."""
    m = _CELL_REF_RE.match(ref.strip())
    if m is None:
        raise ValueError(f"Invalid A1 cell reference: {ref!r}")
    col = int(column_index_from_string(m.group(1).upper()))
    row = int(m.group(2))
    return row, col


class _FastCell:
    __slots__ = ("alignment", "border", "fill", "font", "number_format", "value")

    def __init__(self, value: Any = None) -> None:
        self.value: Any = value
        self.font: Any = None
        self.fill: Any = None
        self.border: Any = None
        self.alignment: Any = None
        self.number_format: str = "General"


class _SheetViewStub:
    __slots__ = ("showGridLines",)

    def __init__(self) -> None:
        self.showGridLines: bool = True


class _ViewsStub:
    __slots__ = ("sheetView",)

    def __init__(self) -> None:
        self.sheetView: list[_SheetViewStub] = [_SheetViewStub()]


class _PageSetupStub:
    __slots__ = ("fitToHeight", "fitToWidth", "orientation", "paperSize")

    def __init__(self) -> None:
        self.orientation: str = "portrait"
        self.paperSize: int = 9
        self.fitToWidth: int = 1
        self.fitToHeight: int = 0


class _PageSetupPrStub:
    __slots__ = ("fitToPage",)

    def __init__(self) -> None:
        self.fitToPage: bool = False


class _SheetPropsStub:
    __slots__ = ("pageSetUpPr",)

    def __init__(self) -> None:
        self.pageSetUpPr: _PageSetupPrStub = _PageSetupPrStub()


class _DimEntry:
    __slots__ = ("height", "width")

    def __init__(self) -> None:
        self.width: float | None = None
        self.height: float | None = None


class _DimMap(dict[Any, _DimEntry]):
    def __missing__(self, key: Any) -> _DimEntry:
        entry = _DimEntry()
        self[key] = entry
        return entry


class _FastWorksheet:
    ORIENTATION_LANDSCAPE = "landscape"
    ORIENTATION_PORTRAIT = "portrait"
    PAPERSIZE_A4 = 9

    def __init__(self, title: str = "Sheet") -> None:
        self.title: str = title
        self.views = _ViewsStub()
        self.page_setup = _PageSetupStub()
        self.sheet_properties = _SheetPropsStub()
        self.column_dimensions: _DimMap = _DimMap()
        self.row_dimensions: _DimMap = _DimMap()
        self.freeze_panes: str | None = None
        self._cells: dict[tuple[int, int], _FastCell] = {}
        self._max_row: int = 0
        self._max_col: int = 0

    @property
    def max_row(self) -> int:
        return self._max_row

    @property
    def max_column(self) -> int:
        return self._max_col

    def cell(self, row: int, column: int, value: Any = _UNSET) -> _FastCell:
        key = (row, column)
        c = self._cells.get(key)
        if c is None:
            c = _FastCell(None if value is _UNSET else value)
            self._cells[key] = c
            if row > self._max_row:
                self._max_row = row
            if column > self._max_col:
                self._max_col = column
        elif value is not _UNSET:
            c.value = value
        return c

    def __getitem__(self, ref: str) -> _FastCell:
        r, c = _parse_a1(ref)
        return self.cell(row=r, column=c)

    def __setitem__(self, ref: str, value: Any) -> None:
        r, c = _parse_a1(ref)
        self.cell(row=r, column=c, value=value)


class _FastWorkbook:
    """Drop-in subset of ``openpyxl.Workbook`` backed by Rust ``rust_xlsxwriter``."""

    def __init__(self) -> None:
        first = _FastWorksheet("Sheet")
        self._sheets: list[_FastWorksheet] = [first]

    @property
    def active(self) -> _FastWorksheet:
        return self._sheets[0]

    @property
    def worksheets(self) -> list[_FastWorksheet]:
        return self._sheets

    def create_sheet(self, title: str = "Sheet") -> _FastWorksheet:
        ws = _FastWorksheet(title)
        self._sheets.append(ws)
        return ws

    def save(self, filename: str | Path) -> None:
        xlsx_mod = get_xlsx()
        if xlsx_mod is None:
            raise RuntimeError("cyelec_core.xlsx extension unavailable")

        style_map: dict[tuple[Any, ...], int] = {}
        styles_list: list[dict[str, Any]] = []

        def _intern_style(cell: _FastCell) -> int | None:
            font = cell.font
            fill = cell.fill
            border = cell.border
            align = cell.alignment
            nf = cell.number_format
            if (
                font is None
                and fill is None
                and border is None
                and align is None
                and (not nf or nf == "General")
            ):
                return None

            font_name = getattr(font, "name", None) if font is not None else None
            font_size = getattr(font, "size", None) if font is not None else None
            bold = bool(getattr(font, "bold", False)) if font is not None else False
            font_color = (
                _parse_rgb_hex(getattr(font, "color", None)) if font is not None else None
            )

            fill_color: int | None = None
            if fill is not None and getattr(fill, "fill_type", None) == "solid":
                fill_color = _parse_rgb_hex(getattr(fill, "start_color", None))

            border_color: int | None = None
            if border is not None:
                left = getattr(border, "left", None)
                if left is not None and getattr(left, "style", None) == "thin":
                    border_color = _parse_rgb_hex(getattr(left, "color", None)) or 0xBFBFBF

            align_h = getattr(align, "horizontal", None) if align is not None else None
            align_v = getattr(align, "vertical", None) if align is not None else None
            wrap_text = bool(getattr(align, "wrap_text", False)) if align is not None else False
            nf_norm = None if (not nf or nf == "General") else str(nf)

            key = (
                font_name,
                float(font_size) if font_size is not None else None,
                bold,
                font_color,
                fill_color,
                border_color,
                align_h,
                align_v,
                wrap_text,
                nf_norm,
            )
            idx = style_map.get(key)
            if idx is None:
                idx = len(styles_list)
                style_map[key] = idx
                styles_list.append(
                    {
                        "font_name": font_name,
                        "font_size": float(font_size) if font_size is not None else None,
                        "bold": bold,
                        "font_color": font_color,
                        "fill_color": fill_color,
                        "border_thin_color": border_color,
                        "align_h": align_h,
                        "align_v": align_v,
                        "wrap_text": wrap_text,
                        "num_format": nf_norm,
                    }
                )
            return idx

        sheets_payload: list[dict[str, Any]] = []
        for ws in self._sheets:
            freeze_row = 0
            freeze_col = 0
            if ws.freeze_panes:
                fr, fc = _parse_a1(ws.freeze_panes)
                freeze_row = max(0, fr - 1)
                freeze_col = max(0, fc - 1)

            col_widths: list[tuple[int, float]] = []
            for letter, dim in ws.column_dimensions.items():
                if dim.width is not None:
                    c_idx = int(column_index_from_string(str(letter).upper())) - 1
                    col_widths.append((c_idx, float(dim.width)))

            row_heights: list[tuple[int, float]] = []
            for r_num, dim in ws.row_dimensions.items():
                if dim.height is not None:
                    row_heights.append((max(0, int(r_num) - 1), float(dim.height)))

            cells_payload: list[tuple[int, int, Any, int | None]] = []
            for (r1, c1), c_obj in ws._cells.items():
                s_idx = _intern_style(c_obj)
                if c_obj.value is None and s_idx is None:
                    continue
                cells_payload.append((r1 - 1, c1 - 1, c_obj.value, s_idx))

            sheets_payload.append(
                {
                    "title": ws.title,
                    "show_gridlines": bool(ws.views.sheetView[0].showGridLines),
                    "landscape": ws.page_setup.orientation == _FastWorksheet.ORIENTATION_LANDSCAPE,
                    "paper_size": int(ws.page_setup.paperSize),
                    "fit_to_page": bool(ws.sheet_properties.pageSetUpPr.fitToPage),
                    "fit_to_width": int(ws.page_setup.fitToWidth),
                    "fit_to_height": int(ws.page_setup.fitToHeight),
                    "freeze_row": freeze_row,
                    "freeze_col": freeze_col,
                    "col_widths": col_widths,
                    "row_heights": row_heights,
                    "merges": [],
                    "cells": cells_payload,
                }
            )

        xlsx_mod.write_workbook_xlsx(str(filename), styles_list, sheets_payload)


def create_workbook() -> Any:
    """Return Rust-backed ``_FastWorkbook`` when ``cyelec_core.xlsx`` is enabled, else OpenPyXL."""
    if get_xlsx() is not None:
        return _FastWorkbook()
    from openpyxl import Workbook

    return Workbook()
