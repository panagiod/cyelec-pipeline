"""Active-sheet preview streaming & tenant-scoped lazy sheet cache (P2-R1).

``?sheets=active`` previews render only the requested sheet(s) and persist the solved
``Phase2DesignResult`` under an unguessable ``preview_token`` in a bounded, cross-worker
disk cache (``$TMPDIR/cyelec_sheet_cache``, <= 64 MiB). ``GET /v1/preview/{token}/sheets/{id}``
re-renders any other sheet on demand with exactly the same renderer calls as the full
``sheets=all`` envelope, so lazily fetched SVGs are byte-identical to the eager ones.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import logging
import os
import re
import secrets
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from cyelec.floors import ordered_building_floors
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.cyprus_sheets import (
    build_board_sld_svgs,
    render_paired_lighting_power_svg,
    render_roof_solar_tanks_svg,
    should_render_roof_solar_sheet,
)
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.floorplan.symbols import SvgDiscipline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.site_plan_dxf import render_site_plan_svg
from cyelec.render.sld import render_board_sld_svg, render_sld_svg
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)

SheetsMode = Literal["all", "active"]

#: Sheet ids accepted by ``active_sheet`` and the lazy endpoint, mapped to envelope fields.
SHEET_FIELDS: dict[str, str] = {
    "combined": "floorplan_svg",
    "floorplan": "floorplan_svg",
    "lighting": "lighting_svg",
    "heatmap": "lighting_heatmap_svg",
    "power": "power_svg",
    "elv": "elv_svg",
    "paired_lp": "paired_lp_svg",
    "roof_solar": "roof_solar_svg",
    "site": "site_svg",
    "sld": "sld_svg",
    "riser": "riser_svg",
    "selectivity": "selectivity_svg",
    "boards": "boards_svg",
    "details": "details_svg",
}
FLOOR_SHEETS: frozenset[str] = frozenset({"combined", "lighting", "heatmap", "power", "elv"})
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_SHEET_ID_RE = re.compile(r"^[a-z_]{2,16}$")
_BOARD_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_CACHE_MAX_BYTES = 64 * 1024 * 1024
_MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024


class SheetNotFoundError(LookupError):
    """Unknown token/sheet/floor/board (always mapped to HTTP 404, never leaking existence)."""


def _safe_gzip_decompress(data: bytes, max_bytes: int = _MAX_DECOMPRESSED_BYTES) -> bytes:
    """Decompress gzip bytes with a hard streaming ceiling to defeat gzip-bomb OOM attacks."""
    with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
        out = gz.read(max_bytes + 1)
    if len(out) > max_bytes:
        raise ValueError(f"Gzip payload exceeded {max_bytes} byte ceiling.")
    return out


@dataclass(frozen=True)
class PreviewOptions:
    """Parsed ``sheets`` / ``active_sheet`` / ``active_floor`` / ``split_sld`` query options."""

    sheets: SheetsMode = "all"
    active_sheet: str = "combined"
    active_floor: str | None = None
    split_sld: bool = False

    @property
    def is_active(self) -> bool:
        return self.sheets == "active"


def available_sheet_ids(p2: Phase2DesignResult) -> list[str]:
    """Sheet ids that the lazy endpoint can serve for this result."""
    ids = [s for s in SHEET_FIELDS if s != "roof_solar"]
    if should_render_roof_solar_sheet(p2):
        ids.append("roof_solar")
    return ids


def available_board_ids(p2: Phase2DesignResult) -> list[str]:
    """Board ids that would appear as keys in ``board_sld_svgs`` (without rendering them)."""
    design = p2.design
    if not design.sub_mains:
        return []
    main_id = design.building.db_anchor.id
    out: list[str] = []
    if any((c.spec.board_id or main_id) == main_id for c in design.circuits):
        out.append(main_id)
    out.extend(
        sm.board_id
        for sm in design.sub_mains
        if any(c.spec.board_id == sm.board_id for c in design.circuits)
    )
    return out


def _floorplan(
    discipline: SvgDiscipline, *, heatmap: bool = False
) -> Callable[[Phase2DesignResult, str | None], str]:
    def _render(p2: Phase2DesignResult, floor: str | None) -> str:
        return render_floorplan_svg(
            p2, discipline=discipline, show_lux_heatmap=heatmap, floor=floor
        )

    return _render


_FLOOR_RENDERERS: dict[str, Callable[[Phase2DesignResult, str | None], str]] = {
    "combined": _floorplan("combined"),
    "floorplan": _floorplan("combined"),
    "lighting": _floorplan("lighting"),
    "heatmap": _floorplan("lighting", heatmap=True),
    "power": _floorplan("power"),
    "elv": _floorplan("elv"),
}


def render_sheet_svg(
    p2: Phase2DesignResult,
    sheet_id: str,
    *,
    floor: str | None = None,
    board: str | None = None,
    overlay: str | None = None,
) -> str:
    """Render one preview sheet exactly as ``render_preview_envelope_sync`` would."""
    if sheet_id not in SHEET_FIELDS:
        raise SheetNotFoundError(sheet_id)
    if overlay == "heatmap" and sheet_id == "lighting":
        sheet_id = "heatmap"
    if floor is not None:
        floors = ordered_building_floors(p2.design.building)
        if sheet_id not in FLOOR_SHEETS or len(floors) < 2 or floor not in floors:
            raise SheetNotFoundError(floor)
    if board is not None:
        if sheet_id != "sld" or board not in available_board_ids(p2):
            raise SheetNotFoundError(board)
        return clean_utf8_text(render_board_sld_svg(p2.design, board))
    if sheet_id in _FLOOR_RENDERERS:
        svg = _FLOOR_RENDERERS[sheet_id](p2, floor)
    elif sheet_id == "paired_lp":
        svg = render_paired_lighting_power_svg(
            p2,
            lighting_svg=render_floorplan_svg(p2, discipline="lighting"),
            power_svg=render_floorplan_svg(p2, discipline="power"),
        )
    elif sheet_id == "roof_solar":
        if not should_render_roof_solar_sheet(p2):
            raise SheetNotFoundError(sheet_id)
        svg = render_roof_solar_tanks_svg(p2)
    else:
        svg = _render_static_sheet(p2, sheet_id)
    return clean_utf8_text(svg)


def _render_static_sheet(p2: Phase2DesignResult, sheet_id: str) -> str:
    if sheet_id == "sld":
        return render_sld_svg(p2.design)
    if sheet_id == "site":
        return render_site_plan_svg(p2)
    if sheet_id == "riser":
        return render_riser_and_db_svg(p2)
    if sheet_id == "selectivity":
        return render_selectivity_curves_svg(p2.design)
    if sheet_id == "boards":
        return render_board_designs_svg(p2)
    return render_details_notes_svg(p2)


def active_envelope_fields(p2: Phase2DesignResult, opts: PreviewOptions) -> dict[str, object]:
    """Envelope SVG fields for ``sheets=active``: only the requested sheet(s) are rendered."""
    sheet = opts.active_sheet if opts.active_sheet in SHEET_FIELDS else "combined"
    floors = ordered_building_floors(p2.design.building)
    fields: dict[str, object] = {"floorplan_svg": "", "sld_svg": "", "floors": floors}
    fields[SHEET_FIELDS[sheet]] = render_sheet_svg(p2, sheet)
    if opts.split_sld and sheet != "sld":
        fields["sld_svg"] = render_sheet_svg(p2, "sld")
    if len(floors) >= 2 and sheet in FLOOR_SHEETS:
        flr = opts.active_floor if opts.active_floor in floors else floors[0]
        fields["floor_sheets"] = {flr: {sheet: render_sheet_svg(p2, sheet, floor=flr)}}
    if sheet == "sld" and not opts.split_sld:
        fields["board_sld_svgs"] = build_board_sld_svgs(p2.design)
    fields["available_sheets"] = available_sheet_ids(p2)
    fields["available_board_slds"] = available_board_ids(p2)
    return fields


class SheetCache:
    """Bounded tenant-scoped disk cache with optional GCS write-through for Cloud Run."""

    def __init__(
        self,
        root: Path | None = None,
        max_bytes: int = _CACHE_MAX_BYTES,
        *,
        gcs_bucket: str | None = None,
        gcs_project: str | None = None,
        gcs_client: Any | None = None,
    ) -> None:
        default_dir = Path(tempfile.gettempdir()) / "cyelec_sheet_cache"
        self.root = root or Path(os.environ.get("CYELEC_SHEET_CACHE_DIR") or default_dir)
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._gcs_lock = threading.Lock()
        self._gcs_bucket_name = (gcs_bucket or "").strip() or None
        self._gcs_project = (gcs_project or "").strip() or None
        self._gcs_client = gcs_client
        self._gcs_bucket_obj: Any | None = None
        self._gcs_unavailable = False

    @classmethod
    def from_env(cls) -> SheetCache:
        """Create a SheetCache with GCS write-through enabled automatically on Firestore."""
        backend = os.environ.get("CYELEC_STORE_BACKEND", "").strip().lower()
        bucket = os.environ.get("CYELEC_GCS_BUCKET", "").strip() if backend == "firestore" else ""
        project = (
            os.environ.get("CYELEC_GCP_PROJECT", "").strip()
            or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        )
        return cls(gcs_bucket=bucket or None, gcs_project=project or None)

    def _get_gcs_bucket(self) -> Any | None:
        if not self._gcs_bucket_name or self._gcs_unavailable:
            return None
        if self._gcs_bucket_obj is not None:
            return self._gcs_bucket_obj
        with self._gcs_lock:
            if self._gcs_bucket_obj is not None or self._gcs_unavailable:
                return self._gcs_bucket_obj
            client = self._gcs_client
            if client is None:
                try:
                    import google.cloud.storage as gcs_storage
                except ImportError as exc:
                    self._gcs_unavailable = True
                    _logger.warning("SheetCache GCS library unavailable (%s).", exc)
                    return None
                try:
                    kwargs: dict[str, Any] = {}
                    if self._gcs_project:
                        kwargs["project"] = self._gcs_project
                    client = gcs_storage.Client(**kwargs)
                    self._gcs_client = client
                except Exception as exc:
                    _logger.warning("SheetCache GCS initialization failed (%s).", exc)
                    return None
            try:
                self._gcs_bucket_obj = client.bucket(self._gcs_bucket_name)
            except Exception as exc:
                _logger.warning("SheetCache GCS bucket lookup failed (%s).", exc)
                return None
            return self._gcs_bucket_obj

    @staticmethod
    def _tenant_dir_name(tenant_id: str) -> str:
        return hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:24]

    def _gcs_result_key(self, tenant_id: str, token: str) -> str:
        return f"sheet_cache/{self._tenant_dir_name(tenant_id)}/{token}/result.json.gz"

    def _token_dir(self, tenant_id: str, token: str) -> Path:
        if not _TOKEN_RE.fullmatch(token):
            raise SheetNotFoundError(token)
        return self.root / self._tenant_dir_name(tenant_id) / token

    def put_result(self, tenant_id: str, p2: Phase2DesignResult) -> str:
        """Persist the solved result (gzip JSON) locally and to GCS (if configured)."""
        token = secrets.token_urlsafe(18)
        tdir = self._token_dir(tenant_id, token)
        tdir.mkdir(parents=True, exist_ok=True)
        blob = gzip.compress(p2.model_dump_json().encode("utf-8"), compresslevel=3)
        self._atomic_write(tdir / "result.json.gz", blob)
        self._evict()
        bucket = self._get_gcs_bucket()
        if bucket is not None:
            try:
                bucket.blob(self._gcs_result_key(tenant_id, token)).upload_from_string(
                    blob, content_type="application/gzip"
                )
            except Exception as exc:
                _logger.warning("SheetCache GCS write-through failed for %s: %s", token[:8], exc)
        return token

    def get_result(self, tenant_id: str, token: str) -> Phase2DesignResult:
        tdir = self._token_dir(tenant_id, token)
        path = tdir / "result.json.gz"
        gz_bytes: bytes | None = None
        try:
            gz_bytes = path.read_bytes()
        except OSError:
            bucket = self._get_gcs_bucket()
            if bucket is not None:
                try:
                    gcs_blob = bucket.blob(self._gcs_result_key(tenant_id, token))
                    if gcs_blob.exists():
                        gz_bytes = bytes(gcs_blob.download_as_bytes())
                        tdir.mkdir(parents=True, exist_ok=True)
                        self._atomic_write(path, gz_bytes)
                        self._evict()
                except Exception as exc:
                    _logger.warning("SheetCache GCS hydration failed for %s: %s", token[:8], exc)
        if gz_bytes is None:
            raise SheetNotFoundError(token)
        try:
            raw = _safe_gzip_decompress(gz_bytes)
        except (OSError, EOFError, ValueError) as exc:
            raise SheetNotFoundError(token) from exc
        return Phase2DesignResult.model_validate_json(raw)

    def get_sheet(self, tenant_id: str, token: str, key: str) -> str | None:
        path = self._token_dir(tenant_id, token) / f"{key}.svg"
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None

    def put_sheet(self, tenant_id: str, token: str, key: str, svg: str) -> None:
        tdir = self._token_dir(tenant_id, token)
        if not tdir.is_dir():
            return
        self._atomic_write(tdir / f"{key}.svg", svg.encode("utf-8"))
        self._evict()

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def _evict(self) -> None:
        """Drop least-recently-modified token dirs until the cache is within ``max_bytes``."""
        with self._lock:
            entries: list[tuple[float, int, Path]] = []
            total = 0
            for tdir in self.root.glob("*/*"):
                try:
                    files = [f for f in tdir.iterdir() if f.is_file()]
                    size = sum(f.stat().st_size for f in files)
                    mtime = max((f.stat().st_mtime for f in files), default=0.0)
                except OSError:
                    continue
                total += size
                entries.append((mtime, size, tdir))
            if total <= self.max_bytes:
                return
            for _mtime, size, tdir in sorted(entries):
                for f in tdir.iterdir():
                    f.unlink(missing_ok=True)
                tdir.rmdir()
                total -= size
                if total <= self.max_bytes:
                    break


def sheet_cache_key(
    sheet_id: str, floor: str | None, board: str | None, overlay: str | None
) -> str:
    """Filesystem-safe cache key; inputs are validated before use."""
    if not _SHEET_ID_RE.fullmatch(sheet_id):
        raise SheetNotFoundError(sheet_id)
    parts = [sheet_id]
    for label, val in (("f", floor), ("b", board), ("o", overlay)):
        if val is not None:
            if not _BOARD_RE.fullmatch(val):
                raise SheetNotFoundError(val)
            parts.append(f"{label}-{val}")
    return "__".join(parts)


def svg_etag(svg: str) -> str:
    return '"' + hashlib.sha256(svg.encode("utf-8")).hexdigest()[:32] + '"'
