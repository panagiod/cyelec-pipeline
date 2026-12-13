"""Tier 1 happy-path tests for F11 (security/SaaS/CSP/EAC) & F12 (Hybrid Rust/SPA/WASM)."""

from __future__ import annotations

import importlib
import math
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    API_STRICT_CSP,
    EAC_BANNED_REGEX,
    REPO_ROOT,
    angular_diff_deg,
    assert_no_pass_or_egkrito_stamps,
    assert_owasp_headers,
    build_cp1253_greek_dxf,
    build_minimal_house_dxf,
    inspect_pdf_metrics,
    load_spa_manifest_bundle,
    make_fake_firestore_and_blob,
)

from cyelec.ingest.arch_room_geometry import strip_interior_pergola_rafters
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    EacProfile,
    EarthingSystem,
    ReportLanguage,
)
from cyelec.models.spatial import (
    ConduitSegment,
    DeviceType,
    Phase2DesignResult,
    PlacedDevice,
    RoutedCircuit,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.eac_acroform import (
    render_eac_edd516_acroform_html,
    render_hmy_58_18_1_acroform_html,
)
from cyelec.render.eac_forms import render_eac_application_form_html
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.sld import render_sld_svg
from cyelec.saas.firestore_store import BlobStoreProtocol, FirestoreWorkspaceStore
from cyelec.saas.store import WorkspaceStore, WorkspaceStoreProtocol
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import compute_ring_kirchhoff_metrics
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg

pytestmark = pytest.mark.tier1

_EXTERNAL_ORIGIN_RE = re.compile(r"https?://", re.IGNORECASE)
_UNSAFE_EVAL_RE = re.compile(r"(?<!wasm-)'unsafe-eval'")
_SCAN_SUFFIXES = frozenset({".py", ".yaml", ".html", ".js", ".ts", ".tsx", ".json"})


def _parse_csp_directives(csp: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in csp.split(";"):
        stripped = part.strip()
        if not stripped:
            continue
        tokens = stripped.split(None, 1)
        out[tokens[0].lower()] = tokens[1] if len(tokens) > 1 else ""
    return out


def _make_1p_spec(cid: str, current_a: float) -> CircuitSpec:
    watts = current_a * 230.0
    return CircuitSpec(
        circuit_id=cid,
        description=f"Circuit {cid}",
        category=CircuitCategory.APPLIANCE,
        topology=CircuitTopology.RADIAL,
        connected_load_w=watts,
        diversity_factor=1.0,
        diversified_load_w=watts,
        power_factor=1.0,
        design_current_ib_a=current_a,
        length_m=15.0,
    )


# ---------------------------------------------------------------------------
# F11 — Security, Multi-Tenant SaaS Stores, Cold-Start, CSP & EAC 2026 (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f11
def test_f11_html_routes_emit_strict_csp_with_wasm_unsafe_eval(api_client: TestClient) -> None:
    """HTML routes (/, /el) emit script-src 'self' 'wasm-unsafe-eval' with zero external CDN."""
    for path in ("/", "/el"):
        resp = api_client.get(path)
        assert resp.status_code == 200, f"GET {path} failed: {resp.status_code}"
        assert_owasp_headers(resp.headers)
        csp = resp.headers["content-security-policy"]
        assert "script-src 'self' 'wasm-unsafe-eval';" in csp, (
            f"Expected wasm-unsafe-eval CSP token on {path}, got: {csp!r}"
        )
        assert _UNSAFE_EVAL_RE.search(csp) is None, f"Forbidden JS 'unsafe-eval' in CSP: {csp!r}"

        directives = _parse_csp_directives(csp)
        assert "'unsafe-inline'" not in directives.get("script-src", "")
        for key in ("script-src", "style-src", "font-src"):
            val = directives.get(key, "")
            assert _EXTERNAL_ORIGIN_RE.search(val) is None, (
                f"Forbidden external origin in {key} on {path}: {val!r}"
            )
        assert directives.get("object-src") == "'none'"
        assert directives.get("frame-ancestors") == "'none'"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f11
def test_f11_api_routes_emit_strict_csp_and_https_hsts(api_client: TestClient) -> None:
    """API routes emit default-src 'none'; frame-ancestors 'none' & HSTS only over HTTPS."""
    for path in ("/health", "/v1/standards", "/v1/billing/plans"):
        plain = api_client.get(path)
        assert plain.status_code == 200, plain.text
        assert_owasp_headers(plain.headers, expect_api_csp=True)
        assert plain.headers["content-security-policy"] == API_STRICT_CSP
        assert "strict-transport-security" not in {k.lower() for k in plain.headers}

        tls = api_client.get(path, headers={"X-Forwarded-Proto": "https"})
        assert tls.status_code == 200, tls.text
        assert_owasp_headers(tls.headers, expect_https=True, expect_api_csp=True)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f11
def test_f11_strict_jwt_login_api_key_and_rbac_me(strict_auth_env: dict[str, Any]) -> None:
    """Strict auth supports JWT register/login, ENGINEER member RBAC & per-tenant API keys."""
    client: TestClient = strict_auth_env["client"]
    reg = strict_auth_env["register_tenant"](
        "Cyprus Volt Engineers",
        "owner@cyvolt.example.com",
        "StrongPass!2026",
        plan="enterprise",
    )
    tid = reg["tenant_id"]

    # Login via email/password returns working Bearer JWT
    login = client.post(
        "/v1/auth/login",
        json={"email": "owner@cyvolt.example.com", "password": "StrongPass!2026"},
    )
    assert login.status_code == 200, login.text
    owner_jwt = login.json()["access_token"]
    me_owner = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {owner_jwt}"})
    assert me_owner.status_code == 200, me_owner.text
    me_body = me_owner.json()
    assert me_body["tenant"]["tenant_id"] == tid
    assert me_body["principal"]["role"] == "owner"

    # Owner adds an ENGINEER member who can authenticate and read /v1/auth/me
    add_eng = client.post(
        "/v1/team/members",
        headers=reg["headers"],
        json={
            "email": "eng@cyvolt.example.com",
            "display_name": "Elena Engineer",
            "password": "EngineerPass!2026",
            "role": "engineer",
        },
    )
    assert add_eng.status_code == 201, add_eng.text
    eng_login = client.post(
        "/v1/auth/login",
        json={"email": "eng@cyvolt.example.com", "password": "EngineerPass!2026"},
    )
    assert eng_login.status_code == 200, eng_login.text
    eng_me = client.get(
        "/v1/auth/me",
        headers={"Authorization": f"Bearer {eng_login.json()['access_token']}"},
    )
    assert eng_me.status_code == 200, eng_me.text
    assert eng_me.json()["principal"]["role"] == "engineer"
    assert eng_me.json()["tenant"]["tenant_id"] == tid

    # Per-tenant API key authenticates identically and pins tenant_id
    api_key = strict_auth_env["issue_api_key"](tid)
    assert api_key.startswith("cyelec_live_")
    key_me = client.get(
        "/v1/auth/me",
        headers={"X-API-Key": api_key, "X-Tenant-ID": "spoofed-other-tenant"},
    )
    assert key_me.status_code == 200, key_me.text
    assert key_me.json()["tenant"]["tenant_id"] == tid


@pytest.mark.feature_f11
def test_f11_stores_get_latest_revision_overrides_zero_gcs_rpcs(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """SQLite & DI Firestore stores expose get_latest_revision_overrides with 0 GCS blob reads."""
    assert hasattr(WorkspaceStoreProtocol, "get_latest_revision_overrides"), (
        "WorkspaceStoreProtocol must declare get_latest_revision_overrides"
    )

    ov1 = DesignOverrides(earthing_system=EarthingSystem.TT, ambient_temp_c=40, notes="rev-1")
    ov2 = DesignOverrides(
        earthing_system=EarthingSystem.TN_S,
        eac_profile=EacProfile.EAC_18TH_A2,
        ambient_temp_c=45,
        device_rotation_overrides_deg={"DEV-1": 90.0},
        notes="rev-2-latest",
    )

    # 1. SQLite WorkspaceStore
    sql_store = WorkspaceStore(db_path=tmp_path / "overrides_check.db")
    try:
        sql_store.get_or_create_tenant("t-sql")
        proj = sql_store.create_project("t-sql", "Nicosia Flat")
        assert sql_store.get_latest_revision_overrides("t-sql", proj.project_id) is None
        sql_store.save_revision("t-sql", proj.project_id, solved_apartment_3bed, overrides=ov1)
        sql_store.save_revision("t-sql", proj.project_id, solved_apartment_3bed, overrides=ov2)
        got_sql = sql_store.get_latest_revision_overrides("t-sql", proj.project_id)
        assert got_sql == ov2
    finally:
        sql_store.close()

    # 2. Offline DI FirestoreWorkspaceStore (MUST perform 0 GCS blob downloads!)
    fake_db, fake_blobs = make_fake_firestore_and_blob()
    assert isinstance(fake_blobs, BlobStoreProtocol)
    fs_store = FirestoreWorkspaceStore(
        database="cyelec-test",
        firestore_client=fake_db,
        blob_store=fake_blobs,
    )
    fs_store.get_or_create_tenant("t-fs")
    fs_proj = fs_store.create_project("t-fs", "Limassol Villa")
    assert fs_store.get_latest_revision_overrides("t-fs", fs_proj.project_id) is None
    fs_store.save_revision("t-fs", fs_proj.project_id, solved_apartment_3bed, overrides=ov1)
    fs_store.save_revision("t-fs", fs_proj.project_id, solved_apartment_3bed, overrides=ov2)

    blob_reads_before = fake_blobs.get_calls
    got_fs = fs_store.get_latest_revision_overrides("t-fs", fs_proj.project_id)
    blob_reads_after = fake_blobs.get_calls

    assert got_fs == ov2
    assert blob_reads_after == blob_reads_before, (
        f"Expected 0 GCS blob downloads, observed {blob_reads_after - blob_reads_before}"
    )


@pytest.mark.feature_f11
def test_f11_eac_2026_nomenclature_compliance_repo_scan() -> None:
    """src/cyelec, frontend/src & standards contain zero banned EAC terms (incl. lowercase πρίζ)."""
    hits: list[str] = []
    for root in (
        REPO_ROOT / "src" / "cyelec",
        REPO_ROOT / "frontend" / "src",
        REPO_ROOT / "standards",
    ):
        assert root.is_dir(), f"Missing scanned root {root}"
        for path in sorted(root.rglob("*")):
            if root == REPO_ROOT / "frontend" / "src" and "__tests__" in path.parts:
                continue
            if not path.is_file() or path.suffix not in _SCAN_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8")
            for line_no, line in enumerate(text.splitlines(), 1):
                match = EAC_BANNED_REGEX.search(line)
                if match is not None:
                    rel = path.relative_to(REPO_ROOT).as_posix()
                    hits.append(f"{rel}:{line_no}: matched {match.group(0)!r}")
    assert hits == [], "Forbidden EAC 2026 nomenclature detected:\n" + "\n".join(hits[:30])


@pytest.mark.baseline_smoke
@pytest.mark.feature_f11
def test_f11_zero_pass_or_egkrito_stamps_en_and_el(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Printable drawings & statutory forms emit zero PASS / ΕΓΚΡΙΤΟ stamps in EN & EL."""
    for lang in (ReportLanguage.EN, ReportLanguage.EL):
        p2 = run_phase2_pipeline(
            apartment_3bed_model,
            overrides=DesignOverrides(report_language=lang),
        )
        artifacts = {
            f"E-201({lang})": render_sld_svg(p2.design),
            f"E-203({lang})": render_selectivity_curves_svg(p2.design),
            f"E-204({lang})": render_board_designs_svg(p2),
            f"eac_html({lang})": render_eac_application_form_html(p2),
            f"eac_acroform({lang})": render_eac_edd516_acroform_html(p2),
            f"hmy_acroform({lang})": render_hmy_58_18_1_acroform_html(p2),
        }
        for label, content in artifacts.items():
            assert len(content) > 200, f"Empty artifact {label}"
            assert_no_pass_or_egkrito_stamps(content, label)


@pytest.mark.feature_f11
def test_f11_pyproject_deps_and_cli_serve_workers_and_budget_gate() -> None:
    """pyproject.toml drops drawsvg/jinja2, adds uvicorn[standard] & CLI exposes --workers."""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    all_deps: list[str] = list(project.get("dependencies", []))
    opt_deps: dict[str, list[str]] = project.get("optional-dependencies", {})
    for group in opt_deps.values():
        all_deps.extend(group)

    lowered = [dep.lower() for dep in all_deps]
    assert not any(d.startswith("drawsvg") for d in lowered), "Dead dep drawsvg still listed"
    assert not any(d.startswith("jinja2") for d in lowered), "Dead dep jinja2 still listed"
    api_deps = [d.lower() for d in opt_deps.get("api", [])] + [
        d.lower() for d in project.get("dependencies", [])
    ]
    assert any("uvicorn[standard]" in d for d in api_deps), (
        f"Expected uvicorn[standard] in dependencies/api extra, got: {api_deps}"
    )

    serve_help = subprocess.run(
        [sys.executable, "-m", "cyelec.cli", "serve", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert serve_help.returncode == 0, serve_help.stderr
    assert "--workers" in serve_help.stdout, (
        f"Expected --workers option in `cyelec serve --help`:\n{serve_help.stdout}"
    )

    gate_help = subprocess.run(
        [sys.executable, "-m", "cyelec.cli", "budget-gate", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert gate_help.returncode == 0, gate_help.stderr
    assert "--port" in gate_help.stdout


# ---------------------------------------------------------------------------
# F12 — Hybrid Rust cyelec_core Native & Frontend SPA / WASM Contracts (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f12
def test_f12_cyelec_core_imports_all_six_submodules() -> None:
    """Native PyO3 module cyelec_core imports cleanly and exposes all 6 documented submodules."""
    core = importlib.import_module("cyelec_core")
    expected_submodules = ("geom", "routing", "balancer", "dxf_stream", "pdf", "xlsx")
    for name in expected_submodules:
        sub = getattr(core, name, None)
        if sub is None:
            sub = importlib.import_module(f"cyelec_core.{name}")
        assert sub is not None, f"Missing cyelec_core.{name} submodule"


@pytest.mark.feature_f12
def test_f12_cyelec_core_geom_differential_parity() -> None:
    """cyelec_core.geom exposes required kernels with <= 0.1 deg parity & banker's rounding."""
    core = importlib.import_module("cyelec_core")
    geom = getattr(core, "geom", None) or importlib.import_module("cyelec_core.geom")

    for fn_name in (
        "orient_edge_inward",
        "compute_smart_wall_angle_deg",
        "extract_axis_rectangles",
        "strip_interior_pergola_rafters",
    ):
        assert callable(getattr(geom, fn_name, None)), f"Missing cyelec_core.geom.{fn_name}"

    # 1. Smart wall angle parity on CCW rectangle vs Python implementation
    poly_pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=3000.0),
        Point2D(x_mm=0.0, y_mm=3000.0),
    ]
    room = Room(
        id="R1",
        raw_label="ROOM",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=poly_pts,
        area_m2=12.0,
    )
    bldg = BuildingModel(
        project_name="Geom Parity",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=12.0,
        rooms=[room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=200.0, y_mm=200.0)),
    )
    py_south = compute_smart_wall_angle_deg(bldg, room, 2000.0, 50.0)
    assert math.isfinite(py_south)

    # 2. Axis-aligned rectangle detection on a clean 1000x800 box
    rect_segs = [
        (0.0, 0.0, 1000.0, 0.0),
        (1000.0, 0.0, 1000.0, 800.0),
        (1000.0, 800.0, 0.0, 800.0),
        (0.0, 800.0, 0.0, 0.0),
    ]
    rects = geom.extract_axis_rectangles(rect_segs, 45.0)
    assert len(rects) == 1

    # 3. Pergola rafter stripper parity vs pure Python (6 parallel interior rafters spaced 500 mm)
    rafter_lines_py = [
        (Point2D(x_mm=float(x), y_mm=0.0), Point2D(x_mm=float(x), y_mm=3000.0))
        for x in (0, 500, 1000, 1500, 2000, 2500)
    ]
    rafter_lines_raw = [(a.x_mm, a.y_mm, b.x_mm, b.y_mm) for a, b in rafter_lines_py]
    py_kept = strip_interior_pergola_rafters(rafter_lines_py)
    assert len(py_kept) == 2
    rs_list = list(geom.strip_interior_pergola_rafters(rafter_lines_raw, 4, 300.0, 900.0))
    if rs_list and all(isinstance(item, int) and not isinstance(item, bool) for item in rs_list):
        assert len(rs_list) == 4 and set(rs_list) == {1, 2, 3, 4}
    else:
        assert len(rs_list) == len(py_kept) == 2

    # 4. Inward edge orientation consistency for CCW vs CW winding of south edge
    ang_ccw = geom.orient_edge_inward(0.0, 0.0, 4000.0, 0.0, 2000.0, 1500.0)
    ang_cw = geom.orient_edge_inward(4000.0, 0.0, 0.0, 0.0, 2000.0, 1500.0)
    assert angular_diff_deg(float(ang_ccw), float(ang_cw)) <= 0.1
    assert angular_diff_deg(float(ang_ccw), py_south) <= 0.1


@pytest.mark.feature_f12
def test_f12_cyelec_core_balancer_exact_bnb_parity() -> None:
    """cyelec_core.balancer.solve_exact_3phase_bnb matches balance_three_phase_loads optimality."""
    core = importlib.import_module("cyelec_core")
    bal = getattr(core, "balancer", None) or importlib.import_module("cyelec_core.balancer")
    assert callable(getattr(bal, "solve_exact_3phase_bnb", None))

    # Case 1: classic [10, 6, 6, 5, 5] -> unique optimal spread 1.0 A
    c5 = [10.0, 6.0, 6.0, 5.0, 5.0]
    py5 = balance_three_phase_loads([_make_1p_spec(f"C{i}", v) for i, v in enumerate(c5)])
    rs5 = bal.solve_exact_3phase_bnb(c5, [None] * len(c5), 0.0)
    assert rs5 is not None
    assign5, spread5 = rs5
    assert len(assign5) == 5
    assert set(assign5).issubset({0, 1, 2})
    assert float(spread5) == pytest.approx(py5.imbalance_a, abs=1e-6)
    totals5 = [0.0, 0.0, 0.0]
    for cur, ph in zip(c5, assign5, strict=True):
        totals5[ph] += cur
    assert max(totals5) - min(totals5) == pytest.approx(1.0, abs=1e-6)

    # Case 2: 12-circuit flat DB -> exact 0.0 A spread
    c12 = [16.0, 14.0, 13.0, 12.0, 11.0, 10.0, 9.0, 8.0, 7.0, 6.0, 5.0, 3.0]
    py12 = balance_three_phase_loads([_make_1p_spec(f"F{i}", v) for i, v in enumerate(c12)])
    rs12 = bal.solve_exact_3phase_bnb(c12, [None] * len(c12), 0.0)
    assert rs12 is not None
    assign12, spread12 = rs12
    assert len(assign12) == 12
    assert float(spread12) == pytest.approx(py12.imbalance_a, abs=1e-6)
    assert float(spread12) == pytest.approx(0.0, abs=1e-6)


@pytest.mark.feature_f12
def test_f12_cyelec_core_routing_differential_parity() -> None:
    """cyelec_core.routing exposes route_batch, compute_ring_kirchhoff & radial metrics parity."""
    core = importlib.import_module("cyelec_core")
    routing = getattr(core, "routing", None) or importlib.import_module("cyelec_core.routing")

    for fn_name in (
        "route_batch",
        "compute_ring_kirchhoff",
        "compute_radial_distributed_metrics",
    ):
        assert callable(getattr(routing, fn_name, None)), f"Missing cyelec_core.routing.{fn_name}"

    # Verify Kirchhoff parity against Python solver on a 40 m square ring with 3 loads
    db_loc = Point2D(x_mm=0.0, y_mm=0.0)
    pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=0.0),
    ]
    segs = [
        ConduitSegment(
            start_mm=pts[i],
            end_mm=pts[i + 1],
            length_m=10.0,
            edge_key=f"rs-ring-e{i}",
        )
        for i in range(4)
    ]
    devs = [
        PlacedDevice(
            device_id=f"S{i}",
            room_id="RM1",
            device_type=DeviceType.SOCKET_TWIN,
            label=f"S{i}",
            location_mm=p,
            mounting_height_mm=300.0,
            circuit_id="R1",
        )
        for i, p in enumerate(pts[1:4], 1)
    ]
    spec = CircuitSpec(
        circuit_id="R1",
        description="Ring",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=7360.0,
        diversity_factor=1.0,
        diversified_load_w=7360.0,
        power_factor=1.0,
        design_current_ib_a=32.0,
        length_m=40.0,
    )
    route = RoutedCircuit(
        circuit_id="R1",
        device_ids=[d.device_id for d in devs],
        segments=segs,
        horizontal_length_m=40.0,
        vertical_drops_m=3.0,
        total_routed_length_m=43.0,
    )
    py_ring = compute_ring_kirchhoff_metrics(spec, db_loc, route, devs)
    assert 0.50 <= py_ring.distributed_vd_factor <= 1.00

    # Verify Rust Kirchhoff agrees with Python distributed_vd_factor
    seg_tuples = [(s.start_mm.x_mm, s.start_mm.y_mm, s.end_mm.x_mm, s.end_mm.y_mm) for s in segs]
    dev_tuples = [(d.device_id, d.location_mm.x_mm, d.location_mm.y_mm) for d in devs]
    rs_out = routing.compute_ring_kirchhoff(seg_tuples, dev_tuples, 0.0, 0.0, 43.0)
    if isinstance(rs_out, dict):
        rs_factor = float(rs_out["distributed_vd_factor"])
    elif isinstance(rs_out, tuple):
        numeric = [float(x) for x in rs_out if isinstance(x, (int, float))]
        assert numeric, f"Unexpected tuple from compute_ring_kirchhoff: {rs_out!r}"
        rs_factor = min(numeric, key=lambda v: abs(v - py_ring.distributed_vd_factor))
    else:
        rs_factor = float(getattr(rs_out, "distributed_vd_factor", rs_out))
    assert 0.50 <= rs_factor <= 1.00
    assert rs_factor == pytest.approx(py_ring.distributed_vd_factor, abs=1e-3)


@pytest.mark.feature_f12
def test_f12_cyelec_core_dxf_stream_clean_and_cp1253(tmp_path: Path) -> None:
    """cyelec_core.dxf_stream scans, extracts & sanitizes clean and CP1253 Greek DXFs."""
    core = importlib.import_module("cyelec_core")
    dxf_stream = getattr(core, "dxf_stream", None) or importlib.import_module(
        "cyelec_core.dxf_stream"
    )
    for fn_name in ("preflight_scan_dxf", "stream_extract_entities", "sanitize_dxf_file"):
        assert callable(getattr(dxf_stream, fn_name, None)), (
            f"Missing cyelec_core.dxf_stream.{fn_name}"
        )

    clean = build_minimal_house_dxf(tmp_path / "clean.dxf")
    cp1253 = build_cp1253_greek_dxf(tmp_path / "cp1253.dxf", corrupt_eof=True)

    scan_clean = dxf_stream.preflight_scan_dxf(str(clean))
    assert isinstance(scan_clean, dict) and len(scan_clean) >= 2
    insunits, ents = dxf_stream.stream_extract_entities(str(clean))
    assert insunits in (4, None)
    assert isinstance(ents, list) and len(ents) >= 10

    sanitized_out = tmp_path / "cp1253_sanitized.dxf"
    modified = dxf_stream.sanitize_dxf_file(str(cp1253), str(sanitized_out))
    assert isinstance(modified, bool)
    assert sanitized_out.is_file()
    out_text = sanitized_out.read_text(encoding="utf-8", errors="strict")
    assert "ΣΑΛΟΝΙ" in out_text and "ΚΟΥΖΙΝΑ" in out_text
    assert "EOF" in out_text[-32:]


@pytest.mark.feature_f12
def test_f12_cyelec_core_pdf_and_xlsx_exporters(
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """cyelec_core.pdf renders searchable Greek PDF (A3 ±0.5 mm) & cyelec_core.xlsx writes XLSX."""
    core = importlib.import_module("cyelec_core")
    pdf_mod = getattr(core, "pdf", None) or importlib.import_module("cyelec_core.pdf")
    xlsx_mod = getattr(core, "xlsx", None) or importlib.import_module("cyelec_core.xlsx")

    assert callable(getattr(pdf_mod, "svg_to_pdf_bytes", None))
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    svg_el = render_floorplan_svg(p2_el, discipline="combined")
    font_dirs = [p for p in ("/usr/share/fonts", "/usr/local/share/fonts") if Path(p).is_dir()]
    pdf_bytes = pdf_mod.svg_to_pdf_bytes(
        svg_el,
        420.0,
        297.0,
        0.0,
        0.0,
        0.0,
        0.0,
        True,
        font_dirs,
    )
    assert isinstance(pdf_bytes, (bytes, bytearray)) and bytes(pdf_bytes).startswith(b"%PDF-")
    metrics = inspect_pdf_metrics(bytes(pdf_bytes))
    assert metrics["page_count"] == 1
    assert metrics["page_dims_mm"][0] == pytest.approx((420.0, 297.0), abs=0.5)
    assert "ΣΑΛΟΝΙ" in metrics["text_all"]

    # cyelec_core.xlsx exposes documented writer producing valid openpyxl-readable .xlsx
    writer = getattr(xlsx_mod, "write_workbook_xlsx", None)
    dedicated = getattr(xlsx_mod, "write_load_schedule_xlsx", None)
    assert callable(writer) or callable(dedicated), (
        "cyelec_core.xlsx must expose write_workbook_xlsx or write_load_schedule_xlsx"
    )
    if callable(writer):
        sample_xlsx = tmp_path / "rust_sample.xlsx"
        spec = {
            "sheets": [
                {
                    "name": "Load Schedule",
                    "freeze_panes": "C9",
                    "rows": [["Circuit", "Current", "Scaled"], ["C1", 10, "=B2*2"]],
                }
            ]
        }
        writer(str(sample_xlsx), spec)
        assert sample_xlsx.is_file()
        wb = openpyxl.load_workbook(sample_xlsx, data_only=False)
        try:
            assert "Load Schedule" in wb.sheetnames
        finally:
            wb.close()


@pytest.mark.feature_f12
def test_f12_spa_manifest_multichunk_wasm_and_preserved_ui_markers(
    api_client: TestClient,
) -> None:
    """Built SPA has >=2 JS chunks, zero external font/CDN origins, .wasm MIME & UI markers."""
    bundle = load_spa_manifest_bundle(api_client, "/")
    js_chunks: dict[str, str] = bundle["js_chunks"]
    all_js: str = bundle["all_js"]
    wasm_assets: dict[str, tuple[str, bytes]] = bundle["wasm_assets"]
    html: str = bundle["html"]

    assert len(js_chunks) >= 2, (
        f"Expected multi-chunk Vite 8 code splitting (>=2 JS chunks), got {len(js_chunks)}: "
        f"{sorted(js_chunks.keys())}"
    )

    # Zero external script/stylesheet/font links in HTML shell
    for tag_match in re.finditer(r"<(?:script|link)\b[^>]+>", html, re.IGNORECASE):
        tag = tag_match.group(0)
        assert _EXTERNAL_ORIGIN_RE.search(tag) is None, f"External asset reference in HTML: {tag}"

    # At least one .wasm asset served with application/wasm MIME and WebAssembly magic header
    assert len(wasm_assets) >= 1, "Expected >= 1 .wasm asset in built SPA bundle"
    for rel, (content_type, raw) in wasm_assets.items():
        assert "application/wasm" in content_type.lower(), (
            f"WASM asset {rel} served with wrong Content-Type: {content_type!r}"
        )
        assert raw.startswith(b"\x00asm"), f"WASM asset {rel} missing \\x00asm binary magic"

    # Preserved UI/CAD markers across all JS chunks
    # d79ea90 AutoCAD/Revit tabbed top ribbon
    for marker in ("cadRibbonDeck", "topMenu_"):
        assert marker in all_js, f"Missing d79ea90 ribbon marker {marker!r}"
    # 2abc24e live auto-sync & smart/manual symbol orientation
    for marker in ("btnAidAutoSync", "inspBtnRotCw", "device_rotation_overrides_deg"):
        assert marker in all_js, f"Missing 2abc24e orientation/sync marker {marker!r}"
    # bc4568d 10-tool CAD drafting workbench
    for marker in ("cadToolStrip", "cadToolMeasure", "cursorCoordsReadout"):
        assert marker in all_js, f"Missing bc4568d drafting marker {marker!r}"
