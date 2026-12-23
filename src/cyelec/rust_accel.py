"""Optional native Rust (`cyelec_core`) acceleration loader with pure-Python fallback.

Set ``CYELEC_DISABLE_RUST=1`` to force pure-Python fallbacks for differential testing.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Sequence
from typing import Any, Protocol, cast

_MODULE_CACHE: dict[str, Any] = {}


class PointHashGrid2DProto(Protocol):
    def __init__(self, cell_mm: float = 500.0) -> None: ...
    def __bool__(self) -> bool: ...
    def __len__(self) -> int: ...
    def insert(self, x: float, y: float, tag: int = 0) -> None: ...
    def has_within_fixed(self, x: float, y: float, sep: float, sep_sq: float) -> bool: ...
    def all_ge_fixed(self, x: float, y: float, sep: float, sep_sq: float) -> bool: ...
    def min_dist_exact(self, x: float, y: float) -> float: ...
    def has_within_tagged(
        self,
        x: float,
        y: float,
        tag: int,
        default_sep: float,
        default_sep_sq: float,
        max_sep: float,
        pair_seps: list[tuple[int, float, float]],
    ) -> bool: ...
    def all_ge_tagged(
        self,
        x: float,
        y: float,
        tag: int,
        default_sep: float,
        default_sep_sq: float,
        max_sep: float,
        pair_seps: list[tuple[int, float, float]],
    ) -> bool: ...


class GeomModuleProto(Protocol):
    PointHashGrid2D: type[PointHashGrid2DProto]

    def orient_edge_inward(
        self,
        ax: float,
        ay: float,
        bx: float,
        by: float,
        arg5: list[float] | float,
        arg6: float,
        ref_y: float | None = None,
        face_inward: bool = True,
    ) -> float: ...
    def compute_smart_wall_angle_deg(
        self,
        x_mm: float,
        y_mm: float,
        host_poly_xy: list[float] | None,
        rooms_xy: list[float],
        room_offsets: list[int],
    ) -> float: ...
    def extract_axis_rectangles(
        self,
        segs: list[tuple[float, float, float, float]],
        tol_mm: float = 45.0,
    ) -> list[tuple[float, float, float, float]]: ...
    def strip_interior_pergola_rafters(
        self,
        lines: list[tuple[float, float, float, float]],
        min_rafters: int = 4,
        min_spacing_mm: float = 300.0,
        max_spacing_mm: float = 900.0,
    ) -> list[int]: ...
    def extract_wall_cavities_multi(
        self,
        segs: list[tuple[float, float, float, float]],
        buffer_mms: list[float],
        subtract_thin_mm: float = 65.0,
        min_hole_area_mm2: float = 150000.0,
        min_area_m2: float = 1.2,
        max_area_m2: float = 650.0,
        min_compactness: float = 0.12,
        simplify_mm: float = 35.0,
    ) -> list[list[list[tuple[float, float]]]] | None: ...


class RoutingModuleProto(Protocol):
    def route_batch(
        self,
        num_nodes: int,
        indptr: list[int],
        indices: list[int],
        weights: list[float],
        queries: list[tuple[int, list[int]]],
    ) -> list[tuple[int | None, float, list[int]]]: ...
    def route_batch_checked(
        self,
        num_nodes: int,
        indptr: list[int],
        indices: list[int],
        weights: list[float],
        queries: list[tuple[int, list[int]]],
    ) -> list[tuple[int | None, float, list[int], bool]]: ...
    def compute_ring_kirchhoff(
        self,
        arg1: Any,
        arg2: Any,
        arg3: float,
        arg4: float,
        total_l_override: float | None = None,
        ib_a_override: float | None = None,
    ) -> tuple[float, float, int | None]: ...
    def compute_radial_distributed_metrics(
        self,
        segments: list[tuple[float, float, float, float]],
        db_xy: tuple[float, float],
        dev_xys: list[tuple[float, float]],
        dev_weights: list[float],
        dev_drop_m: list[float],
        total_m_raw: float,
        ib_a: float,
        db_riser_m: float,
    ) -> tuple[float, float, int | None]: ...


class BalancerModuleProto(Protocol):
    def solve_exact_3phase_bnb(
        self,
        currents_a: Sequence[float],
        fixed_phases: Sequence[int | None],
        base_current_a: float,
    ) -> tuple[list[int], float] | None: ...


class DxfStreamModuleProto(Protocol):
    def preflight_scan_dxf(self, path: str, compute_sha256: bool = True) -> dict[str, Any]: ...
    def sanitize_dxf_file(self, src_path: str, dst_path: str) -> bool: ...
    def stream_extract_entities(
        self,
        path: str,
    ) -> tuple[int | None, list[tuple[str, list[tuple[str, str]]]]]: ...


class PdfModuleProto(Protocol):
    def svg_to_pdf_bytes(
        self,
        svg_str: str,
        width_mm: float,
        height_mm: float,
        margin_left_mm: float = 0.0,
        margin_top_mm: float = 0.0,
        margin_right_mm: float = 0.0,
        margin_bottom_mm: float = 0.0,
        add_text_halos: bool = True,
        font_dirs: list[str] | None = None,
    ) -> bytes: ...
    def svg_pages_to_pdf_bytes(
        self,
        pages: list[tuple[str, float, float, float, float, float, float, bool]],
        font_dirs: list[str] | None = None,
    ) -> bytes: ...


class XlsxModuleProto(Protocol):
    def write_workbook_xlsx(
        self,
        path: str,
        styles_or_spec: list[dict[str, Any]] | dict[str, Any] | str,
        sheets_py: list[dict[str, Any]] | None = None,
    ) -> None: ...


def is_rust_disabled() -> bool:
    """Return True when the operator or test harness explicitly disables native Rust kernels."""
    return os.environ.get("CYELEC_DISABLE_RUST", "").strip().lower() in ("1", "true", "yes")


def _load_core() -> Any:
    if is_rust_disabled():
        return None
    if "core" not in _MODULE_CACHE:
        try:
            _MODULE_CACHE["core"] = importlib.import_module("cyelec_core")
        except ImportError:
            _MODULE_CACHE["core"] = None
    return _MODULE_CACHE["core"]


def is_rust_available() -> bool:
    """Return True if the compiled ``cyelec_core`` PyO3 extension is importable and enabled."""
    return _load_core() is not None


def get_geom() -> GeomModuleProto | None:
    core = _load_core()
    return None if core is None else cast(GeomModuleProto | None, getattr(core, "geom", None))


def get_routing() -> RoutingModuleProto | None:
    core = _load_core()
    return None if core is None else cast(RoutingModuleProto | None, getattr(core, "routing", None))


def get_balancer() -> BalancerModuleProto | None:
    core = _load_core()
    return (
        None if core is None else cast(BalancerModuleProto | None, getattr(core, "balancer", None))
    )


def get_dxf_stream() -> DxfStreamModuleProto | None:
    core = _load_core()
    return (
        None
        if core is None
        else cast(DxfStreamModuleProto | None, getattr(core, "dxf_stream", None))
    )


def get_pdf() -> PdfModuleProto | None:
    core = _load_core()
    return None if core is None else cast(PdfModuleProto | None, getattr(core, "pdf", None))


def get_xlsx() -> XlsxModuleProto | None:
    core = _load_core()
    return None if core is None else cast(XlsxModuleProto | None, getattr(core, "xlsx", None))
