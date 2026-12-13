"""Cyprus EAC plan-approval submission cover pack (HTML + SHA-256 manifest + ZIP archive)."""

from __future__ import annotations

import errno
import hashlib
import html
import json
import os
import stat
import zipfile
from pathlib import Path
from typing import NamedTuple

from cyelec.assets import get_logo_svg_data_uri
from cyelec.models.electrical import ReviewSeverity
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.i18n import format_branding_line, t
from cyelec.render.templates import load_indented_css, render_template

_STORED_ZIP_SUFFIXES: frozenset[str] = frozenset({".pdf", ".xlsx"})
_DEFLATE_COMPRESS_LEVEL: int = 2
_IGNORED_STAT_ERRNOS: frozenset[int] = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP}
)


class FileDigestEntry(NamedTuple):
    """Cached file stat fingerprint and hex SHA-256 digest for stale-safe reuse.

    Upgraded beyond bare ``(size, sha256)`` to include ``(size, mtime_ns, ctime_ns, ino, dev)``
    keyed by ``path.resolve()`` so size changes, equal-size overwrites, ``os.utime()`` backdating
    (caught via ``ctime_ns`` on POSIX), atomic ``os.replace()`` swaps (caught via ``ino``/``dev``),
    and symlink retargets all invalidate stale entries cleanly without orphaned keys.

    POSIX caveat: on older kernels/filesystems lacking multigrain timestamps (e.g. coarse jiffy
    timers, FAT, or NFS), two back-to-back in-place equal-size writes to the same inode within a
    single timer tick can share ``(size, mtime_ns, ctime_ns, ino, dev)``. Callers should share a
    cache only within a single export pass where previously hashed artifacts are not mutated in
    place.
    """

    size: int
    mtime_ns: int
    ctime_ns: int
    ino: int
    dev: int
    sha256: str


FileDigestCache = dict[Path, FileDigestEntry]


def compute_file_sha256(path: Path) -> str:
    """Compute hex SHA-256 checksum of a file on disk via streaming I/O."""
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _stat_regular_file(path: Path) -> os.stat_result | None:
    """Return stat_result for a regular file (following symlinks), or None if absent."""
    try:
        st = path.stat()
    except OSError as exc:
        if exc.errno in _IGNORED_STAT_ERRNOS:
            return None
        raise
    except ValueError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def _get_file_size_and_sha256(
    path: Path,
    digest_cache: FileDigestCache | None,
) -> tuple[int, str] | None:
    """Return ``(size_bytes, sha256_hex)`` for a regular file, reusing a validated cache."""
    st = _stat_regular_file(path)
    if st is None:
        return None
    if digest_cache is None:
        return st.st_size, compute_file_sha256(path)
    cache_key = path.resolve()
    cached = digest_cache.get(cache_key)
    if (
        cached is not None
        and cached.size == st.st_size
        and cached.mtime_ns == st.st_mtime_ns
        and cached.ctime_ns == st.st_ctime_ns
        and cached.ino == st.st_ino
        and cached.dev == st.st_dev
    ):
        return cached.size, cached.sha256
    sha = compute_file_sha256(path)
    digest_cache[cache_key] = FileDigestEntry(
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        ctime_ns=st.st_ctime_ns,
        ino=st.st_ino,
        dev=st.st_dev,
        sha256=sha,
    )
    return st.st_size, sha


def write_deliverables_manifest(
    result: Phase2DesignResult,
    deliverables: dict[str, Path],
    manifest_path: Path,
    *,
    digest_cache: FileDigestCache | None = None,
) -> Path:
    """Write deterministic SHA-256 manifest.json covering every generated submission artifact."""
    files_meta: dict[str, dict[str, object]] = {}
    for key, path in sorted(deliverables.items()):
        info = _get_file_size_and_sha256(path, digest_cache)
        if info is not None:
            size_bytes, sha = info
            files_meta[key] = {
                "filename": path.name,
                "bytes": size_bytes,
                "sha256": sha,
            }

    payload = {
        "project_name": result.design.building.project_name,
        "pipeline_version": result.design.provenance.pipeline_version,
        "timestamp_utc": result.design.provenance.timestamp_utc,
        "input_sha256": result.design.provenance.input_sha256,
        "standards_versions": result.design.provenance.standards_versions,
        "eac_profile": result.design.eac_compliance.eac_profile.value,
        "earthing_system": result.design.earthing_system.value,
        "supply_tier": result.design.eac_compliance.recommended_supply_tier,
        "has_blockers": result.design.has_blockers,
        "etek_signoff_required": result.design.etek_signoff_required,
        "files": files_meta,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest_path


def render_eac_submission_pack_html(
    result: Phase2DesignResult,
    *,
    sld_svg: str,
    deliverables: dict[str, Path],
    floorplan_svg: str | None = None,
    digest_cache: FileDigestCache | None = None,
    include_inline_svgs: bool = True,
) -> str:
    """Render print-ready A4-landscape EAC Submission Pack Cover & Index HTML with inline SVGs."""
    design = result.design
    eac = design.eac_compliance
    prov = design.provenance
    sp = result.spatial
    lang = design.report_language
    branding_line = format_branding_line(design.branding)
    eng_name = (design.branding.engineer_name or "") if design.branding else ""
    etek_no = (design.branding.etek_reg_no or "") if design.branding else ""
    boq_txt = f"€{design.boq.grand_total_eur:,.2f} (incl. VAT)" if design.boq is not None else "N/A"

    def esc(val: object) -> str:
        return html.escape(str(val))

    blockers = sum(1 for f in design.review_flags if f.severity == ReviewSeverity.BLOCKER)
    warnings = sum(1 for f in design.review_flags if f.severity == ReviewSeverity.WARNING)
    infos = sum(1 for f in design.review_flags if f.severity == ReviewSeverity.INFO)

    file_rows: list[str] = []
    for key, path in sorted(deliverables.items()):
        info = _get_file_size_and_sha256(path, digest_cache)
        if info is None:
            continue
        size_bytes, sha = info
        file_rows.append(
            "<tr>"
            f"<td><code>{esc(key)}</code></td>"
            f"<td><strong>{esc(path.name)}</strong></td>"
            f"<td class='r'>{size_bytes:,} B</td>"
            f"<td><code class='sha'>{esc(sha)}</code></td>"
            "</tr>"
        )

    bal_summary = (
        f"L1={design.phase_balance.phase_currents_a['L1']:.2f} A | "
        f"L2={design.phase_balance.phase_currents_a['L2']:.2f} A | "
        f"L3={design.phase_balance.phase_currents_a['L3']:.2f} A "
        f"(Imbalance {design.phase_balance.imbalance_pct:.2f}%)"
        if design.phase_balance is not None
        else f"Single-Phase ({eac.max_phase_demand_a:.2f} A)"
    )

    if include_inline_svgs and floorplan_svg:
        floorplan_section = f"""
  <section>
    <h2>1. Electrical Floorplan Overlay (Section 701 Wet Zones, Devices &amp; Conduits)</h2>
    <div class="sld-frame">
      {floorplan_svg}
    </div>
  </section>
"""
    elif not include_inline_svgs:
        floorplan_section = (
            "  <section>"
            "<h2>1. Electrical Floorplan Overlay (E-100)</h2>"
            "<p>Attached on the following full-scale drawing sheet (E-100 Combined Layout).</p>"
            "</section>\n"
        )
    else:
        floorplan_section = ""

    rendered_sld_svg = (
        sld_svg
        if include_inline_svgs
        else "<p>Attached on the following drawing sheet (E-201 Single-Line Diagram).</p>"
    )

    branding_banner = f'<div class="brand-bar">{esc(branding_line)}</div>' if branding_line else ""
    default_logo_uri = get_logo_svg_data_uri()
    header_logo_uri = (
        design.branding.logo_data_uri
        if (design.branding is not None and design.branding.logo_data_uri)
        else default_logo_uri
    )

    return render_template(
        "eac_submission_pack.html",
        {
            "__HTML_LANG__": esc(lang.value if lang.value != "bilingual" else "en"),
            "__DEFAULT_LOGO_URI__": default_logo_uri,
            "__PACK_TITLE__": esc(t("eac_pack_title", lang)),
            "__PROJECT_NAME__": esc(design.building.project_name),
            "__EAC_PACK_CSS__": load_indented_css("eac_submission_pack.css"),
            "__HEADER_LOGO_URI__": esc(header_logo_uri),
            "__PIPELINE_VERSION__": esc(prov.pipeline_version),
            "__TIMESTAMP_UTC__": esc(prov.timestamp_utc),
            "__BRANDING_BANNER__": branding_banner,
            "__SUPPLY_TIER__": esc(eac.recommended_supply_tier),
            "__EARTHING_PROFILE__": (
                f"{esc(design.earthing_system.value)} | {esc(eac.eac_profile.value)}"
            ),
            "__SPATIAL_LAYOUT__": f"{len(sp.devices)} Devices | {sp.total_conduit_m:.1f} m Conduit",
            "__BOQ_TOTAL__": esc(boq_txt),
            "__REVIEW_STATUS__": f"{blockers} Blockers / {warnings} Warn / {infos} Info",
            "__FLOOR_AREA_M2__": f"{design.building.total_floor_area_m2:.2f}",
            "__CIRCUIT_COUNT__": str(len(design.circuits)),
            "__DIVERSIFIED_KVA__": f"{eac.total_diversified_kva:.2f}",
            "__CONNECTED_KVA__": f"{eac.total_connected_kva:.2f}",
            "__BAL_SUMMARY__": esc(bal_summary),
            "__INPUT_SHA16__": esc(prov.input_sha256[:16]),
            "__FLOORPLAN_SECTION__": floorplan_section,
            "__SLD_TITLE__": esc(t("sld_title", lang)),
            "__DB_ANCHOR_ID__": esc(design.building.db_anchor.id),
            "__SLD_SVG__": rendered_sld_svg,
            "__FILE_ROWS__": "".join(file_rows),
            "__ETEK_SIGNOFF_TITLE__": esc(t("etek_signoff", lang)),
            "__ENG_NAME__": esc(eng_name or "ETEK Electrical Engineer Name"),
            "__ETEK_NO__": esc(etek_no or "ETEK Registration Number"),
        },
    )


def build_submission_zip(files: dict[str, Path], out_zip: Path) -> Path:
    """Package all generated EAC submission deliverables into a deterministic ZIP archive."""
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for _key, path in sorted(files.items()):
            if path.is_file():
                if path.suffix.lower() in _STORED_ZIP_SUFFIXES:
                    zf.write(path, arcname=path.name, compress_type=zipfile.ZIP_STORED)
                else:
                    zf.write(
                        path,
                        arcname=path.name,
                        compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=_DEFLATE_COMPRESS_LEVEL,
                    )
    return out_zip
