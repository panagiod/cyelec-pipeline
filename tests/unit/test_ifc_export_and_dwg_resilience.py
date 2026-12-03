"""Tests for Issue #9: Two-way IFC4 Electrical BIM Export & DWG Proxy/XREF Resilience."""

from __future__ import annotations

import subprocess
from pathlib import Path

import ezdxf
import ifcopenshell
import ifcopenshell.util.element as ifc_elem
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.ingest import dwg_bridge
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.ifc_export import export_electrical_ifc, is_ifc_export_available
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_ifc4_electrical_bim_export_roundtrip_and_psets(tmp_path: Path) -> None:
    """Exported IFC4 model opens cleanly in ifcopenshell with full 3D storeys, devices & psets."""
    assert is_ifc_export_available()
    dxf_path = tmp_path / "villa_2storey.dxf"
    generate_benchmark_dxf("villa_2storey", dxf_path)
    p2 = run_phase2_pipeline(dxf_path)

    ifc_path = export_electrical_ifc(p2, tmp_path / "electrical_model.ifc")
    assert ifc_path is not None and ifc_path.is_file()

    ifc = ifcopenshell.open(str(ifc_path))
    assert ifc.schema == "IFC4"

    storeys = ifc.by_type("IfcBuildingStorey")
    assert len(storeys) >= 2
    storey_elevs = {s.Name: s.Elevation for s in storeys}
    assert storey_elevs.get("GF") == 0.0
    assert storey_elevs.get("1F", 0.0) > 2.5

    spaces = ifc.by_type("IfcSpace")
    assert len(spaces) == len(p2.design.building.rooms)
    sp_pset = ifc_elem.get_pset(spaces[0], "Pset_CyElecSpace")
    assert sp_pset is not None and "RoomId" in sp_pset and "AreaM2" in sp_pset

    boards = ifc.by_type("IfcElectricDistributionBoard")
    assert len(boards) >= 1 + len(p2.design.building.sub_boards)
    b_psets = [ifc_elem.get_pset(b, "Pset_CyElecBoard") for b in boards]
    assert any(ps is not None and ps.get("BoardRole") == "main_db" for ps in b_psets)

    lights = ifc.by_type("IfcLightFixture")
    switches = ifc.by_type("IfcSwitchingDevice")
    outlets = ifc.by_type("IfcOutlet")
    conduits = ifc.by_type("IfcCableCarrierSegment")
    circuits = ifc.by_type("IfcDistributionCircuit")

    assert len(lights) >= 4
    assert len(switches) >= 4
    assert len(outlets) >= 6
    assert len(conduits) >= 4
    assert len(circuits) == len(p2.design.circuits)

    dev_pset = ifc_elem.get_pset(lights[0], "Pset_CyElecDevice")
    assert dev_pset is not None and "DeviceId" in dev_pset and "MountingHeightMm" in dev_pset

    c_pset = ifc_elem.get_pset(circuits[0], "Pset_CyElecCircuit")
    assert c_pset is not None and "BreakerInA" in c_pset and "CableMm2" in c_pset
    assert "VoltageDropPct" in c_pset and "LoopImpedanceZsOhm" in c_pset


def test_phase3_export_and_api_emit_electrical_ifc(tmp_path: Path) -> None:
    """Phase 3 deliverables bundle and direct API endpoint both emit valid electrical_model.ifc."""
    dxf_path = tmp_path / "apartment_3bed.dxf"
    generate_benchmark_dxf("apartment_3bed", dxf_path)
    p2 = run_phase2_pipeline(dxf_path)

    outputs = export_phase3_deliverables(p2, tmp_path / "pack", export_pdf=False)
    assert "electrical_ifc" in outputs
    assert outputs["electrical_ifc"].name == "electrical_model.ifc"
    assert outputs["electrical_ifc"].stat().st_size > 10_000

    client = TestClient(create_app())
    resp = client.post("/v1/solve/benchmark/apartment_3bed/ifc")
    assert resp.status_code == 200, resp.text
    assert resp.content.startswith(b"ISO-10303-21;")
    assert b"FILE_SCHEMA(('IFC4'))" in resp.content[:1024]


def test_dxf_proxy_entity_and_xref_diagnostics_and_dwg_multiversion_retry(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    """ACAD_PROXY_ENTITY & XREFs emit actionable flags; dwg2dxf retries r2000 -> r2013 cleanly."""
    dxf_path = tmp_path / "proxy_and_xref.dxf"
    generate_benchmark_dxf("apartment_3bed", dxf_path)
    doc = ezdxf.readfile(str(dxf_path))
    xref_blk = doc.blocks.new(name="ARCH_SHELL_XREF")
    if xref_blk.block is not None:
        xref_blk.block.dxf.xref_path = "C:\\Cyprus\\Arch_Shell.dwg"
    doc.saveas(str(dxf_path))

    # Inject a synthetic ACAD_PROXY_ENTITY marker inside ENTITIES section (ASCII DXF)
    raw = dxf_path.read_text(encoding="utf-8")
    assert "ENTITIES" in raw
    raw = raw.replace("ENTITIES\n", "ENTITIES\n  0\nACAD_PROXY_ENTITY\n  8\nA-WALL\n", 1)
    assert "ACAD_PROXY_ENTITY" in raw
    dxf_path.write_text(raw, encoding="utf-8")

    building, flags = ingest_dxf(dxf_path)
    assert len(building.rooms) >= 4
    codes = {f.code for f in flags}
    assert "DXF_UNRESOLVED_XREFS" in codes
    assert "DWG_PROXY_ENTITIES_DETECTED" in codes
    proxy_flag = next(f for f in flags if f.code == "DWG_PROXY_ENTITIES_DETECTED")
    assert "EXPORTTOAUTOCAD" in proxy_flag.message

    # Verify dwg_bridge retries r2000 then r2013 when initial & r2000 outputs lack ENTITIES
    fake_dwg = tmp_path / "arch_plan.dwg"
    fake_dwg.write_bytes(b"AC1032FAKE")
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
        calls.append(cmd)
        out_idx = cmd.index("-o") + 1
        out_p = Path(cmd[out_idx])
        if "--as" in cmd and "r2013" in cmd:
            out_p.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        # Default and r2000 emit truncated DXF without ENTITIES
        out_p.write_text("0\nSECTION\n2\nBLOCKS\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    import pytest

    mp = monkeypatch
    assert isinstance(mp, pytest.MonkeyPatch)
    mp.setattr(dwg_bridge, "find_dwg_converter", lambda: ("dwg2dxf", "/usr/bin/dwg2dxf"))
    mp.setattr(dwg_bridge, "_run_converter_cmd", _fake_run)

    out_dxf, conv_flag = dwg_bridge.convert_dwg_to_dxf(fake_dwg, tmp_path / "dwg_out")
    assert out_dxf.name.endswith("_r2013.dxf")
    assert "R2013" in conv_flag.message
    assert len(calls) == 3  # default -> r2000 -> r2013
