"""License-isolated subprocess .dwg -> .dxf bridge (ODAFileConverter / dwg2dxf)."""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
import tempfile
import time
from pathlib import Path

from cyelec.ingest.dxf_sanitize import has_dxf_entities_section, sanitize_dxf_text_file
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.subprocess_sandbox import make_rlimit_preexec, sanitized_subprocess_env

_MAX_DWG_TOTAL_BUDGET_S = 45.0
_MAX_CONVERTED_DXF_BYTES = 100 * 1024 * 1024


def find_dwg_converter() -> tuple[str, str] | None:
    """Locate an installed external DWG-to-DXF CLI converter without linking GPL libraries."""
    for tool in ("ODAFileConverter", "dwg2dxf"):
        exe = shutil.which(tool)
        if exe:
            return tool, exe
    return None


def is_dwg_converter_available() -> bool:
    """Return True if an isolated external DWG-to-DXF CLI converter is available on PATH."""
    return find_dwg_converter() is not None


def _run_converter_cmd(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
    bounded = max(1.0, float(timeout_s))
    try:
        return subprocess.run(  # nosec B603
            cmd,
            shell=False,
            capture_output=True,
            text=False,
            env=sanitized_subprocess_env(),
            preexec_fn=make_rlimit_preexec(
                max_as_mb=512,
                max_cpu_s=int(bounded) + 5,
                max_fsize_mb=100,
                max_nofile=128,
            ),
            timeout=bounded,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        tool_name = Path(cmd[0]).name if cmd else "dwg converter"
        raise ValueError(
            f"DWG-to-DXF conversion via '{tool_name}' timed out after {int(bounded)}s. "
            "Export the drawing as AutoCAD R2018 ASCII .dxf (or purge unused blocks/hatches) "
            "and retry."
        ) from exc


def convert_dwg_to_dxf(
    dwg_path: Path,
    out_dir: Path,
    *,
    timeout_s: float = 45.0,
) -> tuple[Path, ReviewFlag]:
    """Convert a binary AutoCAD .dwg file to ASCII R2018 .dxf via an isolated subprocess.

    Supports ODAFileConverter (preferred) or LibreDWG's dwg2dxf CLI strictly over process
    boundaries (zero GPLv3 library linking, shell=False, stripped env, POSIX rlimits, and
    bounded <=45s total wall-clock budget).
    """
    if not dwg_path.is_file():
        raise ValueError(f"DWG file not found: '{dwg_path}'.")

    found = find_dwg_converter()
    if found is None:
        raise ValueError(
            "Native .dwg conversion requires an external converter CLI ('ODAFileConverter' or "
            "'dwg2dxf') on PATH. Export as AutoCAD R2018 ASCII .dxf (or .ifc) or install "
            "ODAFileConverter on the worker host."
        )

    tool, exe = found
    out_dir.mkdir(parents=True, exist_ok=True)
    target_dxf = out_dir / f"{dwg_path.stem}.dxf"
    total_budget = min(max(1.0, float(timeout_s)), _MAX_DWG_TOTAL_BUDGET_S)
    deadline = time.monotonic() + total_budget

    def _remaining_s() -> float:
        rem = deadline - time.monotonic()
        if rem <= 0.5:
            raise ValueError(
                f"DWG-to-DXF conversion via '{tool}' exceeded total {int(total_budget)}s budget. "
                "Export the drawing as AutoCAD R2018 ASCII .dxf (or purge unused blocks/hatches) "
                "and retry."
            )
        return rem

    if tool == "ODAFileConverter":
        with tempfile.TemporaryDirectory(prefix="cyelec_oda_in_") as in_tmp:
            in_dir = Path(in_tmp)
            staged = in_dir / dwg_path.name
            shutil.copy2(dwg_path, staged)
            cmd = [
                exe,
                str(in_dir),
                str(out_dir),
                "ACAD2018",
                "DXF",
                "0",
                "1",
                dwg_path.name,
            ]
            proc = _run_converter_cmd(cmd, _remaining_s())
    else:
        cmd = [exe, "-y", "-o", str(target_dxf), str(dwg_path)]
        proc = _run_converter_cmd(cmd, min(_remaining_s(), 20.0))

    converted_ver = "R2018"
    if tool == "dwg2dxf" and (
        not target_dxf.is_file()
        or target_dxf.stat().st_size == 0
        or not has_dxf_entities_section(target_dxf)
    ):
        for ver_tag in ("r2000", "r2013", "r2010"):
            rem = deadline - time.monotonic()
            if rem <= 1.0:
                break
            fallback_dxf = out_dir / f"{dwg_path.stem}_{ver_tag}.dxf"
            try:
                _run_converter_cmd(
                    [exe, "--as", ver_tag, "-y", "-o", str(fallback_dxf), str(dwg_path)],
                    min(rem, 12.0),
                )
            except ValueError:
                break
            if (
                fallback_dxf.is_file()
                and fallback_dxf.stat().st_size > 0
                and has_dxf_entities_section(fallback_dxf)
            ):
                target_dxf = fallback_dxf
                converted_ver = ver_tag.upper()
                break

    if not target_dxf.is_file() or target_dxf.stat().st_size == 0:
        # Check if ODA wrote uppercase .DXF or alternative casing
        candidates = [p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() == ".dxf"]
        if candidates:
            target_dxf = candidates[0]
        else:
            raw_err = proc.stderr or proc.stdout or b""
            err_tail = raw_err.decode("utf-8", errors="replace").strip()[-240:]
            raise ValueError(
                f"DWG-to-DXF conversion via '{tool}' failed (exit {proc.returncode})"
                + (f": {err_tail}" if err_tail else ".")
                + " If the drawing contains Revit/ArchiCAD AEC Proxy Objects or encrypted DWG "
                "blocks, run EXPORTTOAUTOCAD in AutoCAD or export directly as IFC4 (.ifc)."
            )

    if target_dxf.stat().st_size > _MAX_CONVERTED_DXF_BYTES:
        raise ValueError(
            "Converted DXF exceeds the 100 MB safety ceiling. Purge unused blocks/hatches "
            "and export a clean floorplan DXF."
        )

    if not has_dxf_entities_section(target_dxf):
        raise ValueError(
            f"DWG-to-DXF conversion via '{tool}' produced a DXF without a valid ENTITIES "
            "section. Export the drawing as AutoCAD R2018 ASCII .dxf or IFC4 (.ifc)."
        )

    sanitize_dxf_text_file(target_dxf)

    flag = ReviewFlag(
        code="DWG_CONVERTED_VIA_SUBPROCESS",
        severity=ReviewSeverity.INFO,
        category="geometry",
        message=(
            f"Converted native AutoCAD '{dwg_path.name}' to {converted_ver} DXF via isolated "
            f"subprocess '{tool}'. Verify converted layers and scale on floorplan overlay."
        ),
        requires_etek_signoff=False,
    )
    return target_dxf, flag
