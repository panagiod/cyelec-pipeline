"""BS EN ISO 216 & BS EN ISO 5457 metric paper sheet definitions and true-scale selector.

Single source of truth shared by SVG/PDF floorplans, schematics (E-201..E-301),
and AutoCAD DXF Paper Space layouts so physical paper dimensions, 20 mm left
filing margins, 10 mm outer borders, and metric scales (1:50 / 1:100 / 1:200)
match 1:1 across PDF prints and CAD plots.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PaperSizeChoice = Literal["auto", "A3", "A2", "A1"]
DrawingScaleChoice = Literal["auto", "1:50", "1:100", "1:200"]

# Fixed SVG user-units per physical paper millimeter so 1:50 / 1:100 / 1:200
# print at 100.00% exact scale on paper while keeping ISO 3098 legible text sizes
# (6.6 px = 2.2 mm device tags, 8.2 px = 2.7 mm legend, 13.5 px = 4.5 mm sheet titles).
PX_PER_MM: float = 3.0

# BS EN ISO 5457:1999+A1:2010 standard technical drawing sheet margins (mm)
ISO_MARGIN_LEFT_MM: float = 20.0  # Left filing border for binder punching
ISO_MARGIN_TOP_MM: float = 10.0
ISO_MARGIN_RIGHT_MM: float = 10.0
ISO_MARGIN_BOTTOM_MM: float = 10.0


@dataclass(frozen=True)
class IsoPaperFormat:
    """ISO 216 landscape paper sheet dimensions and ISO 5457 sidebar geometry (mm)."""

    code: Literal["A3", "A2", "A1"]
    label: str
    width_mm: float
    height_mm: float
    sidebar_w_mm: float
    header_h_mm: float
    dxf_strip_w_mm: float

    @property
    def frame_x0_mm(self) -> float:
        return ISO_MARGIN_LEFT_MM

    @property
    def frame_y0_mm(self) -> float:
        return ISO_MARGIN_TOP_MM

    @property
    def frame_x1_mm(self) -> float:
        return self.width_mm - ISO_MARGIN_RIGHT_MM

    @property
    def frame_y1_mm(self) -> float:
        return self.height_mm - ISO_MARGIN_BOTTOM_MM

    @property
    def usable_w_mm(self) -> float:
        return self.frame_x1_mm - self.frame_x0_mm

    @property
    def usable_h_mm(self) -> float:
        return self.frame_y1_mm - self.frame_y0_mm

    @property
    def viewport_w_mm(self) -> float:
        """Usable horizontal floorplan viewport inside frame left of sidebar (mm)."""
        return self.usable_w_mm - self.sidebar_w_mm - 6.0

    @property
    def viewport_h_mm(self) -> float:
        """Usable vertical floorplan viewport inside frame below title band (mm)."""
        return self.usable_h_mm - self.header_h_mm - 6.0

    @property
    def svg_w(self) -> int:
        return round(self.width_mm * PX_PER_MM)

    @property
    def svg_h(self) -> int:
        return round(self.height_mm * PX_PER_MM)


ISO_PAPERS: dict[Literal["A3", "A2", "A1"], IsoPaperFormat] = {
    "A3": IsoPaperFormat(
        code="A3",
        label="ISO A3",
        width_mm=420.0,
        height_mm=297.0,
        sidebar_w_mm=84.0,
        header_h_mm=20.0,
        dxf_strip_w_mm=90.0,
    ),
    "A2": IsoPaperFormat(
        code="A2",
        label="ISO A2",
        width_mm=594.0,
        height_mm=420.0,
        sidebar_w_mm=94.0,
        header_h_mm=22.0,
        dxf_strip_w_mm=106.0,
    ),
    "A1": IsoPaperFormat(
        code="A1",
        label="ISO A1",
        width_mm=841.0,
        height_mm=594.0,
        sidebar_w_mm=106.0,
        header_h_mm=24.0,
        dxf_strip_w_mm=126.0,
    ),
}

_STANDARD_SCALES: tuple[int, ...] = (50, 100, 200, 250, 500)


@dataclass(frozen=True)
class FloorplanPaperSpec:
    """Resolved ISO paper sheet + exact metric scale denominator for a floorplan."""

    paper: IsoPaperFormat
    scale_denom: int

    @property
    def svg_scale(self) -> float:
        """Exact SVG user units per architectural millimeter (exact true paper scale)."""
        return PX_PER_MM / float(self.scale_denom)

    @property
    def scale_label(self) -> str:
        return f"1:{self.scale_denom}"


def _parse_scale_choice(choice: DrawingScaleChoice) -> int | None:
    if choice == "1:50":
        return 50
    if choice == "1:100":
        return 100
    if choice == "1:200":
        return 200
    return None


def _fits_viewport(
    span_x_mm: float,
    span_y_mm: float,
    paper: IsoPaperFormat,
    scale_denom: int,
    *,
    clearance: float = 1.03,
    for_dxf: bool = False,
) -> bool:
    if for_dxf:
        vp_w = paper.usable_w_mm - paper.dxf_strip_w_mm - 6.0
        vp_h = paper.usable_h_mm - 8.0
    else:
        vp_w = paper.viewport_w_mm
        vp_h = paper.viewport_h_mm
    return (
        span_x_mm * clearance <= vp_w * float(scale_denom)
        and span_y_mm * clearance <= vp_h * float(scale_denom)
    )


def select_floorplan_sheet(
    span_x_mm: float,
    span_y_mm: float,
    *,
    preferred_paper: PaperSizeChoice = "auto",
    preferred_scale: DrawingScaleChoice = "auto",
    for_dxf: bool = False,
) -> FloorplanPaperSpec:
    """Select exact ISO A3/A2/A1 sheet and true metric scale (1:50 / 1:100 / 1:200).

    Cyprus EAC & ΕΤΕΚ everyday convention prefers ISO A3 (420×297 mm) at 1:50
    (apartments & individual house floors) or 1:100 (larger villas & offices),
    automatically escalating to A2 (594×420 mm) or A1 (841×594 mm) only when a
    building exceeds A3 at 1:100 — or strictly obeying explicit engineer locks.
    """
    locked_scale = _parse_scale_choice(preferred_scale)

    # Case 1: Engineer locked BOTH paper size and scale
    if preferred_paper != "auto" and locked_scale is not None:
        paper = ISO_PAPERS[preferred_paper]
        if _fits_viewport(span_x_mm, span_y_mm, paper, locked_scale, for_dxf=for_dxf):
            return FloorplanPaperSpec(paper=paper, scale_denom=locked_scale)
        # If locked scale overflows locked paper, pick tightest standard scale fitting that paper
        for denom in _STANDARD_SCALES:
            if _fits_viewport(span_x_mm, span_y_mm, paper, denom, for_dxf=for_dxf):
                return FloorplanPaperSpec(paper=paper, scale_denom=denom)
        return FloorplanPaperSpec(paper=paper, scale_denom=500)

    # Case 2: Engineer locked paper size (e.g. strict A3 for office A3 printer)
    if preferred_paper != "auto":
        paper = ISO_PAPERS[preferred_paper]
        for denom in _STANDARD_SCALES:
            if _fits_viewport(span_x_mm, span_y_mm, paper, denom, for_dxf=for_dxf):
                return FloorplanPaperSpec(paper=paper, scale_denom=denom)
        return FloorplanPaperSpec(paper=paper, scale_denom=500)

    # Case 3: Engineer locked scale (e.g. strict 1:50) -> smallest ISO paper fitting it
    if locked_scale is not None:
        for code in ("A3", "A2", "A1"):
            paper = ISO_PAPERS[code]
            if _fits_viewport(span_x_mm, span_y_mm, paper, locked_scale, for_dxf=for_dxf):
                return FloorplanPaperSpec(paper=paper, scale_denom=locked_scale)
        # Fallback to A1 with tightest scale that fits
        a1 = ISO_PAPERS["A1"]
        for denom in _STANDARD_SCALES:
            if _fits_viewport(span_x_mm, span_y_mm, a1, denom, for_dxf=for_dxf):
                return FloorplanPaperSpec(paper=a1, scale_denom=denom)
        return FloorplanPaperSpec(paper=a1, scale_denom=500)

    # Case 4: Full auto ladder (A3@1:50 -> A3@1:100 -> A2@1:50/100 -> A1@1:50/100/200)
    auto_ladder: tuple[tuple[Literal["A3", "A2", "A1"], int], ...] = (
        ("A3", 50),
        ("A3", 100),
        ("A2", 50),
        ("A2", 100),
        ("A1", 50),
        ("A1", 100),
        ("A1", 200),
        ("A1", 250),
        ("A1", 500),
    )
    for code, denom in auto_ladder:
        paper = ISO_PAPERS[code]
        if _fits_viewport(span_x_mm, span_y_mm, paper, denom, for_dxf=for_dxf):
            return FloorplanPaperSpec(paper=paper, scale_denom=denom)
    return FloorplanPaperSpec(paper=ISO_PAPERS["A1"], scale_denom=500)


def select_schematic_paper(
    *,
    preferred_paper: PaperSizeChoice = "auto",
    circuit_count: int = 0,
    board_count: int = 1,
    sheet_kind: Literal["sld", "riser", "boards", "site", "selectivity", "details"] = "sld",
) -> IsoPaperFormat:
    """Resolve ISO paper sheet for schematic/detail drawings (E-104, E-201..E-301)."""
    if preferred_paper != "auto":
        return ISO_PAPERS[preferred_paper]
    if sheet_kind == "sld":
        if circuit_count > 36:
            return ISO_PAPERS["A1"]
        if circuit_count > 22:
            return ISO_PAPERS["A2"]
        return ISO_PAPERS["A3"]
    if sheet_kind == "riser" and board_count >= 5:
        return ISO_PAPERS["A2"]
    return ISO_PAPERS["A3"]
