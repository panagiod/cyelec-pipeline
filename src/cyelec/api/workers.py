"""Bounded upload handling, sync CAD/BIM pipeline workers, preview rendering & HTTP sanitizers."""

from __future__ import annotations

import functools
import gc
import importlib.util
import json
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import anyio
from fastapi import HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, TypeAdapter, ValidationError

from cyelec.api.preview_sheets import PreviewOptions, SheetCache, active_envelope_fields
from cyelec.api.schemas import SolvePreviewEnvelope
from cyelec.ingest import dwg_bridge, dxf_ingest
from cyelec.ingest.dxf_ingest import ingest_multi_floor_dxf, inspect_dxf_layers
from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DxfLayerInfo,
    DxfLayerMapping,
)
from cyelec.models.electrical import DesignOverrides
from cyelec.models.spatial import Phase2DesignResult
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.eac_pack import build_submission_zip
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.pdf_export import is_weasyprint_available
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.site_plan_dxf import render_site_plan_svg
from cyelec.render.sld import render_sld_svg
from cyelec.session_cache import get_or_convert_dwg_to_dxf, get_or_ingest_multifloor_dxf
from cyelec.synth.benchmarks import generate_benchmark_dxf
from cyelec.text_clean import sanitize_model_utf8

_ORIG_INGEST_MULTI_FLOOR_DXF = ingest_multi_floor_dxf
_ORIG_INGEST_DXF = dxf_ingest.ingest_dxf

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB hard cap per DXF/DWG/IFC upload
MAX_MULTIFLOOR_FILES = 12
MAX_MULTIFLOOR_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MB aggregate cap across floor uploads
_CHUNK_BYTES = 256 * 1024

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
_SAFE_FLOOR_RE = re.compile(r"[^A-Z0-9_-]")
_TMP_PATH_RE = re.compile(r"(?:/tmp/|/var/folders/|C:\\\\?Users\\\\?)[^\s'\"]+")

_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self' https://storage.googleapis.com; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
_API_CSP = "default-src 'none'; frame-ancestors 'none'"
_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=()"

SUPPORTED_CAD_SUFFIXES = (".dxf", ".dwg", ".ifc", ".pdf")
_SKIP_RESULT_FIELD: frozenset[str] = frozenset({"result"})


@functools.lru_cache(maxsize=16)
def _json_type_adapter(model_cls: type[BaseModel], _schema_id: int) -> TypeAdapter[Any]:
    return TypeAdapter(model_cls)


def serialize_model_json_bytes(model: BaseModel) -> bytes:
    """Serialize a validated Pydantic model directly to UTF-8 JSON bytes via pydantic-core.

    Uses a cached ``TypeAdapter(type(model)).dump_json(model, by_alias=True)`` instead of
    ``model.model_dump_json().encode("utf-8")``: both invoke the exact same Rust
    ``pydantic_core.SchemaSerializer.to_json()`` and emit 100% byte-identical UTF-8 JSON,
    while ``TypeAdapter.dump_json()`` skips the redundant 1.2-8.0 MB UTF-8 ``str`` decode
    and re-encode round-trip (1.94x-2.12x faster, avoiding a +5.5-10.4 ms HTTP regression
    on FastAPI 0.163.2).
    """
    model_cls = type(model)
    adapter = _json_type_adapter(
        model_cls, id(getattr(model_cls, "__pydantic_core_schema__", None))
    )
    return adapter.dump_json(model, by_alias=True)


def json_model_response(model: BaseModel, *, status_code: int = 200) -> Response:
    """Return a direct ``application/json`` Response from a validated Pydantic model."""
    return Response(
        content=serialize_model_json_bytes(model),
        status_code=status_code,
        media_type="application/json",
    )


def request_payload_bytes(request: Request, fallback: int) -> int:
    """Return parsed non-negative ASCII Content-Length header if valid, else ``fallback``."""
    raw = request.headers.get("content-length", "").strip()
    return int(raw) if raw.isascii() and raw.isdigit() else fallback


def sanitize_untrusted_building(building: BuildingModel) -> BuildingModel:
    """Strip server-filesystem underlay paths from API-submitted BuildingModel payloads."""
    if building.source_file is None and not building.floor_underlays:
        return building
    return building.model_copy(update={"source_file": None, "floor_underlays": []})


def env_flag(name: str, *, default: bool = False) -> bool:
    """Parse boolean environment flags dynamically (supports runtime monkeypatching in tests)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    clean = raw.strip().lower()
    if default:
        return clean not in ("0", "false", "no")
    return clean in ("1", "true", "yes")


def is_auth_required_env() -> bool:
    """Return True when global API key or strict tenant auth is active."""
    return env_flag("CYELEC_AUTH_REQUIRED") or bool(os.environ.get("CYELEC_API_KEY", "").strip())


def is_ifc_available() -> bool:
    """Return True when the optional LGPLv3 ifcopenshell BIM dependency is installed."""
    return importlib.util.find_spec("ifcopenshell") is not None


_CAD_CLIENT_EXC_NAMES: frozenset[str] = frozenset(
    {
        "DXFError",
        "GEOSException",
        "TopologicalError",
        "PdfiumError",
        "UnidentifiedImageError",
        "DecompressionBombError",
        "TimeoutExpired",
        "ValidationError",
    }
)


def _is_cad_client_error(exc: Exception) -> bool:
    """Return True if an exception represents an invalid or unprocessable uploaded CAD/BIM file."""
    if isinstance(exc, (ValueError, ImportError, OSError, MemoryError)):
        return True
    return any(cls.__name__ in _CAD_CLIENT_EXC_NAMES for cls in type(exc).__mro__)


def sanitize_client_error(exc: Exception) -> str:
    """Strip temporary filesystem paths before returning validation errors to HTTP callers."""
    if isinstance(exc, MemoryError):
        return (
            "Uploaded CAD/BIM file exceeded available processing memory. "
            "Check drawing scale/units ($INSUNITS) or purge unused blocks/hatches and retry."
        )
    if isinstance(exc, OSError):
        return "Failed to read or parse uploaded CAD file."
    msg = _TMP_PATH_RE.sub("<uploaded_file>", str(exc))
    return msg[:500]


async def run_cad_sync[T](fn: Callable[..., T], *args: object) -> T:
    """Run a blocking CAD/BIM worker in a thread and map malformed-input errors to HTTP 422."""
    try:
        return await anyio.to_thread.run_sync(fn, *args)
    except Exception as exc:
        if not _is_cad_client_error(exc):
            raise
        raise HTTPException(status_code=422, detail=sanitize_client_error(exc)) from exc


def validate_safe_id(value: str, field_name: str) -> str:
    """Strictly validate tenant/project identifiers to prevent path or document traversal."""
    clean = value.strip()
    if not clean or ".." in clean or not SAFE_ID_RE.match(clean):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid {field_name}: must be 1-64 characters of [A-Za-z0-9._-] without '..'."
            ),
        )
    return clean


def safe_base_url(request: Request) -> str:
    """Build a strictly validated origin URL without host-header poisoning.

    Prefers explicit ``CYELEC_APP_BASE_URL`` when configured. Otherwise reads
    ``X-Forwarded-Host`` / ``Host`` and validates against ``CYELEC_ALLOWED_HOSTS``
    (if configured) as well as strict host syntax.
    """
    configured = os.environ.get("CYELEC_APP_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured

    raw_proto = (
        request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip().lower()
    )
    proto = raw_proto if raw_proto in ("http", "https") else "https"
    raw_host = (
        request.headers.get("x-forwarded-host", request.headers.get("host", ""))
        .split(",")[0]
        .strip()
    )
    if not raw_host or not _SAFE_HOST_RE.match(raw_host):
        return ""
    allowed_raw = os.environ.get("CYELEC_ALLOWED_HOSTS", "").strip()
    if allowed_raw:
        allowed_hosts = {
            h.strip().lower() for h in allowed_raw.split(",") if h.strip()
        }
        host_only = raw_host.split(":", 1)[0].lower()
        if raw_host.lower() not in allowed_hosts and host_only not in allowed_hosts:
            return ""
    return f"{proto}://{raw_host}"


def slugify_tenant(name: str) -> str:
    """Generate a URL-safe tenant slug with a random 6-hex suffix."""
    raw = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:32]
    base = raw or "firm"
    return f"{base}-{uuid.uuid4().hex[:6]}"


def safe_redirect_url(candidate: str, fallback: str) -> str:
    """Validate checkout/portal redirect URLs via strict URL parsing and origin enforcement."""
    from urllib.parse import urlsplit

    clean = candidate.strip()
    if not clean:
        return fallback
    parsed = urlsplit(clean)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host or parsed.username is not None or parsed.password is not None:
        raise HTTPException(
            status_code=422, detail="Redirect URL must use https:// (or http://localhost)."
        )
    is_local = host in ("localhost", "127.0.0.1")
    if not (scheme == "https" or (scheme == "http" and is_local)):
        raise HTTPException(
            status_code=422, detail="Redirect URL must use https:// (or http://localhost)."
        )

    configured_base = os.environ.get("CYELEC_APP_BASE_URL", "").strip().rstrip("/")
    if configured_base and not is_local:
        base_parsed = urlsplit(configured_base)
        base_host = (base_parsed.hostname or "").lower()
        base_port = base_parsed.port or (443 if base_parsed.scheme.lower() == "https" else 80)
        cand_port = parsed.port or (443 if scheme == "https" else 80)
        if scheme != base_parsed.scheme.lower() or host != base_host or cand_port != base_port:
            raise HTTPException(
                status_code=422,
                detail="Redirect URL must match the configured application origin.",
            )
    return clean


def security_headers(
    req_id: str,
    *,
    is_html: bool = False,
    is_https: bool = False,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Assemble strict security and observability HTTP headers."""
    headers: dict[str, str] = {
        "X-Request-ID": req_id,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": _PERMISSIONS_POLICY,
        "Content-Security-Policy": _HTML_CSP if is_html else _API_CSP,
    }
    if is_https:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if extra:
        headers.update(extra)
    return headers


def parse_overrides_json(raw: str | None) -> DesignOverrides | None:
    """Parse optional JSON-encoded DesignOverrides form field."""
    if raw is None or not raw.strip():
        return None
    try:
        return DesignOverrides.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid DesignOverrides JSON: {exc}") from exc


def parse_layer_mapping_json(raw: str | None) -> DxfLayerMapping | None:
    """Parse optional JSON-encoded DxfLayerMapping form field."""
    if raw is None or not raw.strip():
        return None
    try:
        return DxfLayerMapping.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid DxfLayerMapping JSON: {exc}") from exc


async def read_upload_bounded(file: UploadFile, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
    """Stream-read an uploaded file with a hard RAM cap, returning HTTP 413 if exceeded."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return data


#: A floor already resolved from the tenant's staged-upload store: ``(filename, raw_bytes)``.
StagedFloorBlob = tuple[str, bytes]


async def parse_multifloor_uploads(
    files: Sequence[UploadFile | StagedFloorBlob],
    floors_json: str | None,
    submain_lengths_json: str | None,
    *,
    empty_detail: str = "At least one .dxf floor file is required.",
) -> tuple[list[tuple[str, bytes, str]], dict[str, float] | None, int]:
    """Validate and stream-read multi-floor DXF/DWG uploads with labels and aggregate RAM cap."""
    if not files:
        raise HTTPException(status_code=400, detail=empty_detail)
    if len(files) > MAX_MULTIFLOOR_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Multi-floor upload supports at most {MAX_MULTIFLOOR_FILES} floor files.",
        )

    default_labels = ["GF"] + [f"{i}F" for i in range(1, len(files))]
    labels: list[str] = default_labels[: len(files)]
    if floors_json and floors_json.strip():
        try:
            parsed_labels = json.loads(floors_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid floors_json: {exc}") from exc
        if not isinstance(parsed_labels, list) or len(parsed_labels) != len(files):
            raise HTTPException(
                status_code=422,
                detail="floors_json must be a JSON array matching uploaded files count.",
            )
        labels = [str(lbl).strip().upper() or f"F{i}" for i, lbl in enumerate(parsed_labels)]

    submain_lengths: dict[str, float] | None = None
    if submain_lengths_json and submain_lengths_json.strip():
        try:
            raw_sm = json.loads(submain_lengths_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid submain_lengths_json: {exc}"
            ) from exc
        if not isinstance(raw_sm, dict):
            raise HTTPException(
                status_code=422, detail="submain_lengths_json must be a JSON object."
            )
        submain_lengths = {str(k).strip().upper(): float(v) for k, v in raw_sm.items()}

    floor_blobs: list[tuple[str, bytes, str]] = []
    total_bytes = 0
    for label, src in zip(labels, files, strict=True):
        fname = src[0] if isinstance(src, tuple) else (src.filename or f"{label}.dxf")
        sfx = Path(fname).suffix.lower()
        if sfx not in (".dxf", ".dwg", ".pdf"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Multi-floor combiner supports .dxf, .dwg, or .pdf uploads (got '{fname}')."
                ),
            )
        blob = src[1] if isinstance(src, tuple) else await read_upload_bounded(src)
        total_bytes += len(blob)
        if total_bytes > MAX_MULTIFLOOR_TOTAL_BYTES:
            raise HTTPException(
                status_code=413,
                detail=(
                    "Combined multi-floor upload exceeds maximum allowed size of "
                    f"{MAX_MULTIFLOOR_TOTAL_BYTES // (1024 * 1024)} MB."
                ),
            )
        floor_blobs.append((label, blob, sfx))
    return floor_blobs, submain_lengths, total_bytes


def render_preview_envelope_sync(
    tenant_id: str,
    p2: Phase2DesignResult,
    *,
    result_already_sanitized: bool = False,
) -> SolvePreviewEnvelope:
    """Render all 11 vector preview SVGs (E-100..E-301) plus per-floor sheets on multi-storey."""
    from cyelec.floors import ordered_building_floors

    floors = ordered_building_floors(p2.design.building)
    floor_sheets: dict[str, dict[str, str]] = {}
    if len(floors) >= 2:
        for flr in floors:
            floor_sheets[flr] = {
                "combined": render_floorplan_svg(p2, discipline="combined", floor=flr),
                "lighting": render_floorplan_svg(p2, discipline="lighting", floor=flr),
                "heatmap": render_floorplan_svg(
                    p2, discipline="lighting", show_lux_heatmap=True, floor=flr
                ),
                "power": render_floorplan_svg(p2, discipline="power", floor=flr),
                "elv": render_floorplan_svg(p2, discipline="elv", floor=flr),
            }

    from cyelec.render.cyprus_sheets import (
        build_board_sld_svgs,
        render_paired_lighting_power_svg,
        render_roof_solar_tanks_svg,
        should_render_roof_solar_sheet,
    )

    lighting_svg = render_floorplan_svg(p2, discipline="lighting")
    power_svg = render_floorplan_svg(p2, discipline="power")
    paired_lp_svg = render_paired_lighting_power_svg(
        p2, lighting_svg=lighting_svg, power_svg=power_svg
    )
    roof_solar_svg = render_roof_solar_tanks_svg(p2) if should_render_roof_solar_sheet(p2) else ""
    board_sld_svgs = build_board_sld_svgs(p2.design)

    envelope = SolvePreviewEnvelope(
        tenant_id=tenant_id,
        result=p2,
        floorplan_svg=render_floorplan_svg(p2, discipline="combined"),
        sld_svg=render_sld_svg(p2.design),
        lighting_svg=lighting_svg,
        lighting_heatmap_svg=render_floorplan_svg(p2, discipline="lighting", show_lux_heatmap=True),
        power_svg=power_svg,
        elv_svg=render_floorplan_svg(p2, discipline="elv"),
        site_svg=render_site_plan_svg(p2),
        riser_svg=render_riser_and_db_svg(p2),
        selectivity_svg=render_selectivity_curves_svg(p2.design),
        boards_svg=render_board_designs_svg(p2),
        details_svg=render_details_notes_svg(p2),
        floors=floors,
        floor_sheets=floor_sheets,
        paired_lp_svg=paired_lp_svg,
        roof_solar_svg=roof_solar_svg,
        board_sld_svgs=board_sld_svgs,
    )
    return sanitize_model_utf8(
        envelope,
        skip_fields=_SKIP_RESULT_FIELD if result_already_sanitized else None,
    )


async def render_preview_envelope_async(
    tenant_id: str,
    p2: Phase2DesignResult,
    *,
    result_already_sanitized: bool = False,
) -> SolvePreviewEnvelope:
    """Offload preview SVG generation to a worker thread with clean CAD error mapping."""
    return await run_cad_sync(
        functools.partial(
            render_preview_envelope_sync,
            tenant_id,
            p2,
            result_already_sanitized=result_already_sanitized,
        )
    )


def render_active_preview_envelope_sync(
    tenant_id: str,
    p2: Phase2DesignResult,
    opts: PreviewOptions,
    cache: SheetCache,
    *,
    result_already_sanitized: bool = False,
) -> SolvePreviewEnvelope:
    """Render only the requested sheet(s) and persist the result for lazy sheet fetches."""
    payload: dict[str, object] = {"tenant_id": tenant_id, "result": p2}
    payload.update(active_envelope_fields(p2, opts))
    envelope = sanitize_model_utf8(
        SolvePreviewEnvelope.model_validate(payload),
        skip_fields=_SKIP_RESULT_FIELD if result_already_sanitized else None,
    )
    token = cache.put_result(tenant_id, envelope.result)
    return envelope.model_copy(update={"preview_token": token})


async def render_preview_for_options_async(
    tenant_id: str,
    p2: Phase2DesignResult,
    opts: PreviewOptions,
    cache: SheetCache,
    *,
    result_already_sanitized: bool = False,
) -> SolvePreviewEnvelope:
    """``sheets=all`` keeps the eager full envelope; ``sheets=active`` streams one sheet."""
    if not opts.is_active:
        return await render_preview_envelope_async(
            tenant_id, p2, result_already_sanitized=result_already_sanitized
        )
    return await run_cad_sync(
        functools.partial(
            render_active_preview_envelope_sync,
            tenant_id,
            p2,
            opts,
            cache,
            result_already_sanitized=result_already_sanitized,
        )
    )


def _resolve_bundle_concurrency_limit() -> int:
    raw = os.environ.get("CYELEC_MAX_CONCURRENT_BUNDLES", "2").strip()
    try:
        return max(1, min(8, int(raw)))
    except ValueError:
        return 2


# Bound concurrent heavy Phase 3 + WeasyPrint PDF + ZIP exports to match 2 vCPU / 2 GiB
# Cloud Run containers without OOM or GIL/Cairo thrashing under parallel downloads.
_BUNDLE_SEMAPHORE = threading.BoundedSemaphore(_resolve_bundle_concurrency_limit())


def inspect_dxf_layers_sync(data: bytes, suffix: str = ".dxf") -> list[DxfLayerInfo]:
    """Inspect architectural layers inside raw DXF or DWG bytes."""
    with tempfile.TemporaryDirectory(prefix="cyelec_layers_") as tmp_dir:
        tmp = Path(tmp_dir)
        in_path = tmp / f"plan{suffix}"
        in_path.write_bytes(data)
        if suffix == ".dwg":
            in_path, _ = get_or_convert_dwg_to_dxf(
                in_path,
                tmp / "dwg_conv",
                convert_fn=dwg_bridge.convert_dwg_to_dxf,
            )
        return inspect_dxf_layers(in_path)


def _safe_upload_stem(filename: str | None) -> str:
    """Sanitize an uploaded filename into a traversal-safe temp stem preserving project hints."""
    if not filename:
        return "plan"
    raw_stem = Path(filename.replace("\\", "/")).stem
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_stem).strip("._-")[:64]
    return clean if clean and ".." not in clean else "plan"


def solve_dxf_bytes_sync(
    data: bytes,
    suffix: str,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
    filename: str | None = None,
) -> Phase2DesignResult:
    """Run Phase 0-2 deterministic pipeline on an uploaded CAD/BIM/PDF byte buffer."""
    stem = _safe_upload_stem(filename)
    with tempfile.TemporaryDirectory(prefix="cyelec_req_") as tmp_dir:
        in_path = Path(tmp_dir) / f"{stem}{suffix}"
        in_path.write_bytes(data)
        return run_phase2_pipeline(
            in_path,
            overrides=overrides,
            building_type=building_type,
            layer_mapping=layer_mapping,
        )


def _cleanup_dir(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def solve_benchmark_bundle_file_sync(
    template: BenchmarkTemplate,
    overrides: DesignOverrides | None,
) -> tuple[Phase2DesignResult, Path, Path]:
    """Generate a benchmark DXF, solve Phase 0-3, and return ``(result, zip_path, tmp_dir)``."""
    tmp = Path(tempfile.mkdtemp(prefix="cyelec_bench_"))
    try:
        try:
            with _BUNDLE_SEMAPHORE:
                building = generate_benchmark_dxf(template, out_dxf=tmp / f"{template.value}.dxf")
                p2 = run_phase2_pipeline(building, overrides=overrides)
                outputs = export_phase3_deliverables(
                    p2,
                    tmp / "pack",
                    export_pdf=is_weasyprint_available(),
                    allowed_underlay_dir=tmp,
                )
                zip_path = build_submission_zip(outputs, tmp / "eac_submission_pack.zip")
                return p2, zip_path, tmp
        finally:
            gc.collect()
    except BaseException:
        _cleanup_dir(tmp)
        raise


def solve_benchmark_bundle_sync(
    template: BenchmarkTemplate,
    overrides: DesignOverrides | None,
) -> tuple[Phase2DesignResult, bytes]:
    """Generate a benchmark DXF, solve Phase 0-3, and return the ZIP submission pack."""
    p2, zip_path, tmp = solve_benchmark_bundle_file_sync(template, overrides)
    try:
        return p2, zip_path.read_bytes()
    finally:
        _cleanup_dir(tmp)


def export_result_bundle_file_sync(p2: Phase2DesignResult) -> tuple[Path, Path]:
    """Export an already-solved Phase2DesignResult to a temp ZIP file for streaming delivery."""
    tmp = Path(tempfile.mkdtemp(prefix="cyelec_resb_"))
    try:
        try:
            with _BUNDLE_SEMAPHORE:
                outputs = export_phase3_deliverables(
                    p2,
                    tmp / "pack",
                    export_pdf=is_weasyprint_available(),
                    allowed_underlay_dir=tmp,
                )
                zip_path = build_submission_zip(outputs, tmp / "eac_submission_pack.zip")
                return zip_path, tmp
        finally:
            gc.collect()
    except BaseException:
        _cleanup_dir(tmp)
        raise


def export_result_bundle_sync(p2: Phase2DesignResult) -> bytes:
    """Export an already-solved Phase2DesignResult (e.g., saved revision) into a full ZIP pack."""
    zip_path, tmp = export_result_bundle_file_sync(p2)
    try:
        return zip_path.read_bytes()
    finally:
        _cleanup_dir(tmp)


def solve_dxf_bundle_file_sync(
    data: bytes,
    suffix: str,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
    filename: str | None = None,
) -> tuple[Phase2DesignResult, Path, Path]:
    """Solve an uploaded CAD/BIM/PDF file through Phase 3 and build a streaming ZIP bundle."""
    stem = _safe_upload_stem(filename)
    tmp = Path(tempfile.mkdtemp(prefix="cyelec_bundle_"))
    try:
        try:
            with _BUNDLE_SEMAPHORE:
                in_path = tmp / f"{stem}{suffix}"
                in_path.write_bytes(data)
                extra_flags = []
                source_dxf: Path | None = None
                if suffix == ".dwg":
                    conv_dxf, dwg_flag = get_or_convert_dwg_to_dxf(
                        in_path,
                        tmp / "dwg_conv",
                        convert_fn=dwg_bridge.convert_dwg_to_dxf,
                    )
                    extra_flags.append(dwg_flag)
                    solve_path = conv_dxf
                    source_dxf = conv_dxf
                else:
                    solve_path = in_path
                    source_dxf = in_path if suffix == ".dxf" else None
                p2 = run_phase2_pipeline(
                    solve_path,
                    overrides=overrides,
                    building_type=building_type,
                    layer_mapping=layer_mapping,
                    extra_flags=extra_flags,
                )
                outputs = export_phase3_deliverables(
                    p2,
                    tmp / "pack",
                    export_pdf=is_weasyprint_available(),
                    source_dxf_path=source_dxf,
                    allowed_underlay_dir=tmp,
                )
                zip_path = build_submission_zip(outputs, tmp / "eac_submission_pack.zip")
                return p2, zip_path, tmp
        finally:
            gc.collect()
    except BaseException:
        _cleanup_dir(tmp)
        raise


def solve_dxf_bundle_sync(
    data: bytes,
    suffix: str,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
    filename: str | None = None,
) -> tuple[Phase2DesignResult, bytes]:
    """Solve an uploaded CAD/BIM/PDF file through Phase 3 and build the EAC ZIP bundle."""
    p2, zip_path, tmp = solve_dxf_bundle_file_sync(
        data, suffix, overrides, building_type, layer_mapping, filename
    )
    try:
        return p2, zip_path.read_bytes()
    finally:
        _cleanup_dir(tmp)


def _run_multifloor_in_dir(
    tmp: Path,
    floor_blobs: list[tuple[str, bytes, str]],
    submain_lengths_m: dict[str, float] | None,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
) -> Phase2DesignResult:
    floor_files: list[tuple[str, Path]] = []
    dwg_flags = []
    has_pdf = any(suffix == ".pdf" for _label, _data, suffix in floor_blobs)
    for idx, (label, data, suffix) in enumerate(floor_blobs):
        safe_label = _SAFE_FLOOR_RE.sub("", label.upper())[:16] or f"F{idx}"
        # Never interpolate user-supplied labels into filesystem paths
        raw_p = tmp / f"floor_{idx:02d}{suffix}"
        raw_p.write_bytes(data)
        if suffix == ".dwg":
            conv_p, dwg_flag = get_or_convert_dwg_to_dxf(
                raw_p,
                tmp / f"dwg_{idx:02d}",
                convert_fn=dwg_bridge.convert_dwg_to_dxf,
            )
            dwg_flags.append(dwg_flag)
            floor_files.append((safe_label, conv_p))
        else:
            floor_files.append((safe_label, raw_p))

    pv_kva = (
        overrides.pv_capacity_kva
        if (overrides is not None and overrides.pv_capacity_kva is not None)
        else 0.0
    )
    if has_pdf:
        from cyelec.ingest.floor_combiner import combine_floor_models
        from cyelec.ingest.pdf_vector_ingest import ingest_vector_pdf

        floor_entries = []
        for safe_label, fpath in floor_files:
            if fpath.suffix.lower() == ".pdf":
                f_model, f_flags = ingest_vector_pdf(
                    fpath,
                    building_type=building_type,
                    pv_capacity_kva=pv_kva,
                )
            else:
                f_model, f_flags = dxf_ingest.ingest_dxf(
                    fpath,
                    building_type=building_type,
                    layer_mapping=layer_mapping,
                    auto_split_multi_plan=False,
                )
            floor_entries.append((safe_label, f_model, f_flags, fpath))
        model, mf_flags = combine_floor_models(
            floor_entries,
            submain_lengths_m=submain_lengths_m,
            building_type=building_type,
            pv_capacity_kva=pv_kva,
            flag_code="MULTIFLOOR_PDF_COMBINED",
            source_kind_label="PDF/CAD",
        )
    else:
        model, mf_flags = get_or_ingest_multifloor_dxf(
            floor_files,
            ingest_fn=ingest_multi_floor_dxf,
            orig_ingest_fn=_ORIG_INGEST_MULTI_FLOOR_DXF,
            submain_lengths_m=submain_lengths_m,
            building_type=building_type,
            pv_capacity_kva=pv_kva,
            layer_mapping=layer_mapping,
            use_cache=dxf_ingest.ingest_dxf is _ORIG_INGEST_DXF,
        )
    return run_phase2_pipeline(model, overrides=overrides, extra_flags=[*dwg_flags, *mf_flags])


def solve_multifloor_dxf_sync(
    floor_blobs: list[tuple[str, bytes, str]],
    submain_lengths_m: dict[str, float] | None,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
) -> Phase2DesignResult:
    """Combine multiple floor DXF/DWG files and return a solved Phase-2 multi-floor design."""
    with tempfile.TemporaryDirectory(prefix="cyelec_mf_") as tmp_dir:
        return _run_multifloor_in_dir(
            Path(tmp_dir),
            floor_blobs,
            submain_lengths_m,
            overrides,
            building_type,
            layer_mapping,
        )


def solve_multifloor_bundle_file_sync(
    floor_blobs: list[tuple[str, bytes, str]],
    submain_lengths_m: dict[str, float] | None,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
) -> tuple[Phase2DesignResult, Path, Path]:
    """Combine multiple floor DXF/DWG files and build a streaming Phase-3 EAC ZIP bundle."""
    # Keep floor DXF files alive inside the SAME temp dir so layout_dxf preserves real underlays!
    tmp = Path(tempfile.mkdtemp(prefix="cyelec_mfb_"))
    try:
        try:
            with _BUNDLE_SEMAPHORE:
                p2 = _run_multifloor_in_dir(
                    tmp,
                    floor_blobs,
                    submain_lengths_m,
                    overrides,
                    building_type,
                    layer_mapping,
                )
                outputs = export_phase3_deliverables(
                    p2,
                    tmp / "pack",
                    export_pdf=is_weasyprint_available(),
                    allowed_underlay_dir=tmp,
                )
                zip_path = build_submission_zip(outputs, tmp / "eac_submission_pack.zip")
                return p2, zip_path, tmp
        finally:
            gc.collect()
    except BaseException:
        _cleanup_dir(tmp)
        raise


def solve_multifloor_bundle_sync(
    floor_blobs: list[tuple[str, bytes, str]],
    submain_lengths_m: dict[str, float] | None,
    overrides: DesignOverrides | None,
    building_type: BuildingType | None,
    layer_mapping: DxfLayerMapping | None = None,
) -> tuple[Phase2DesignResult, bytes]:
    """Combine multiple floor DXF/DWG files and build the full Phase-3 EAC ZIP bundle."""
    p2, zip_path, tmp = solve_multifloor_bundle_file_sync(
        floor_blobs, submain_lengths_m, overrides, building_type, layer_mapping
    )
    try:
        return p2, zip_path.read_bytes()
    finally:
        _cleanup_dir(tmp)
