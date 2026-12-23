"""PEP 561 type stubs for the native Rust `cyelec_core` PyO3 extension module."""

from typing import Any

__version__: str

class geom:
    class PointHashGrid2D:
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

    @staticmethod
    def orient_edge_inward(
        ax: float,
        ay: float,
        bx: float,
        by: float,
        arg5: list[float] | float,
        arg6: float,
        ref_y: float | None = None,
        face_inward: bool = True,
    ) -> float: ...
    @staticmethod
    def compute_smart_wall_angle_deg(
        x_mm: float,
        y_mm: float,
        host_poly_xy: list[float] | None,
        rooms_xy: list[float],
        room_offsets: list[int],
    ) -> float: ...
    @staticmethod
    def extract_axis_rectangles(
        segs: list[tuple[float, float, float, float]],
        tol_mm: float = 45.0,
    ) -> list[tuple[float, float, float, float]]: ...
    @staticmethod
    def strip_interior_pergola_rafters(
        lines: list[tuple[float, float, float, float]],
        min_rafters: int = 4,
        min_spacing_mm: float = 300.0,
        max_spacing_mm: float = 900.0,
    ) -> list[int]: ...
    @staticmethod
    def extract_wall_cavities_multi(
        segs: list[tuple[float, float, float, float]],
        buffer_mms: list[float],
        subtract_thin_mm: float = 65.0,
        min_hole_area_mm2: float = 150000.0,
        min_area_m2: float = 1.2,
        max_area_m2: float = 650.0,
        min_compactness: float = 0.12,
        simplify_mm: float = 35.0,
    ) -> list[list[list[tuple[float, float]]]] | None: ...

class routing:
    @staticmethod
    def route_batch(
        num_nodes: int,
        indptr: list[int],
        indices: list[int],
        weights: list[float],
        queries: list[tuple[int, list[int]]],
    ) -> list[tuple[int | None, float, list[int]]]: ...
    @staticmethod
    def route_batch_checked(
        num_nodes: int,
        indptr: list[int],
        indices: list[int],
        weights: list[float],
        queries: list[tuple[int, list[int]]],
    ) -> list[tuple[int | None, float, list[int], bool]]: ...
    @staticmethod
    def compute_ring_kirchhoff(
        arg1: Any,
        arg2: Any,
        arg3: float,
        arg4: float,
        total_l_override: float | None = None,
        ib_a_override: float | None = None,
    ) -> tuple[float, float, int | None]: ...
    @staticmethod
    def compute_radial_distributed_metrics(
        segments: list[tuple[float, float, float, float]],
        db_xy: tuple[float, float],
        dev_xys: list[tuple[float, float]],
        dev_weights: list[float],
        dev_drop_m: list[float],
        total_m_raw: float,
        ib_a: float,
        db_riser_m: float,
    ) -> tuple[float, float, int | None]: ...

class balancer:
    @staticmethod
    def solve_exact_3phase_bnb(
        currents_a: list[float],
        fixed_phases: list[int | None],
        base_current_a: float,
    ) -> tuple[list[int], float] | None: ...

class dxf_stream:
    @staticmethod
    def preflight_scan_dxf(path: str, compute_sha256: bool = True) -> dict[str, Any]: ...
    @staticmethod
    def sanitize_dxf_file(src_path: str, dst_path: str) -> bool: ...
    @staticmethod
    def stream_extract_entities(
        path: str,
    ) -> tuple[int | None, list[tuple[str, list[tuple[str, str]]]]]: ...

class pdf:
    @staticmethod
    def svg_to_pdf_bytes(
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
    @staticmethod
    def svg_pages_to_pdf_bytes(
        pages: list[tuple[str, float, float, float, float, float, float, bool]],
        font_dirs: list[str] | None = None,
    ) -> bytes: ...

class xlsx:
    @staticmethod
    def write_workbook_xlsx(
        path: str,
        styles_or_spec: list[dict[str, Any]] | dict[str, Any] | str,
        sheets_py: list[dict[str, Any]] | None = None,
    ) -> None: ...
