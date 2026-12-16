"""Unit & integration tests for the AutoCAD-style CAD Layer Engine & SVG/PDF/DXF exports."""

from __future__ import annotations

from pathlib import Path

from cyelec.models.electrical import (
    CadLayerConfig,
    CadLayerStyleOverride,
    CustomCadLayerSpec,
    DesignOverrides,
)
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.layers import (
    BUILTIN_CAD_LAYERS,
    BUILTIN_LAYER_BY_ID,
    build_svg_export_layer_css,
    resolve_device_cad_layer,
)
from cyelec.render.layout_dxf import render_electrical_layout_dxf
from cyelec.session_cache import classify_dirty_stage
from cyelec.synth.sample_plan import build_cyprus_3bed_model


def test_builtin_cad_layers_registry_and_s6_classification() -> None:
    ids = [lyr.id for lyr in BUILTIN_CAD_LAYERS]
    assert len(ids) == 21
    assert len(set(ids)) == 21
    assert "e_lighting" in BUILTIN_LAYER_BY_ID
    assert "e_switches" in BUILTIN_LAYER_BY_ID
    assert "e_sockets" in BUILTIN_LAYER_BY_ID
    assert "e_cond_lighting" in BUILTIN_LAYER_BY_ID
    assert "labels_rooms" in BUILTIN_LAYER_BY_ID
    assert "labels_circuits" in BUILTIN_LAYER_BY_ID

    cfg = CadLayerConfig(
        active_layer_id="e_lighting",
        layers={"walls": CadLayerStyleOverride(opacity=0.35, locked=True)},
    )
    assert classify_dirty_stage(DesignOverrides(), DesignOverrides(cad_layers=cfg)) == "S6"


def test_granular_data_cad_layer_attributes_and_backward_compat() -> None:
    bldg = build_cyprus_3bed_model()
    p2 = run_phase2_pipeline(bldg)

    svg_combined = render_floorplan_svg(p2, discipline="combined")
    svg_heatmap = render_floorplan_svg(p2, discipline="lighting", show_lux_heatmap=True)
    svg_elv = render_floorplan_svg(p2, discipline="elv")

    # Backward-compatible legacy data-layer attributes MUST remain intact
    for legacy in (
        "rooms",
        "walls",
        "openings",
        "conduits",
        "lighting",
        "power",
        "labels",
        "legend",
    ):
        assert f'data-layer="{legacy}"' in svg_combined

    # New granular data-cad-layer attributes MUST be emitted
    for granular in (
        "rooms",
        "walls",
        "openings",
        "e_lighting",
        "e_switches",
        "e_sockets",
        "e_boards",
        "e_cond_lighting",
        "labels_rooms",
        "labels_circuits",
        "legend",
    ):
        assert f'data-cad-layer="{granular}"' in svg_combined

    assert 'data-layer="heatmap"' in svg_heatmap
    assert 'data-cad-layer="heatmap"' in svg_heatmap
    assert 'data-cad-layer="e_elv"' in svg_elv


def test_custom_layer_reassignment_and_export_baking_svg_pdf_dxf(tmp_path: Path) -> None:
    bldg = build_cyprus_3bed_model()
    base = run_phase2_pipeline(bldg)
    target_dev = base.spatial.devices[0]

    cad_cfg = CadLayerConfig(
        active_layer_id="custom_cctv",
        apply_to_exports=True,
        custom_layers=[
            CustomCadLayerSpec(
                id="custom_cctv",
                code="E-CCTV",
                name="CCTV Cameras",
                color="#e11d48",
                visible=True,
                locked=False,
                opacity=0.85,
                printable=True,
            ),
            CustomCadLayerSpec(
                id="custom_notes",
                code="E-NOTES",
                name="Non-Printable Notes",
                color="#64748b",
                visible=True,
                locked=True,
                opacity=1.0,
                printable=False,
            ),
        ],
        layers={
            "e_switches": CadLayerStyleOverride(visible=False, locked=True, printable=True),
            "walls": CadLayerStyleOverride(visible=True, locked=True, opacity=0.35, printable=True),
            "e_sockets": CadLayerStyleOverride(
                visible=True, locked=False, opacity=1.0, color="#059669", printable=True
            ),
            "wet_zones": CadLayerStyleOverride(visible=True, locked=False, printable=False),
        },
        device_layer_overrides={target_dev.device_id: "custom_cctv"},
    )

    assert (
        resolve_device_cad_layer(
            target_dev.device_type,
            device_id=target_dev.device_id,
            cad_layers=cad_cfg,
        )
        == "custom_cctv"
    )

    p2 = run_phase2_pipeline(bldg, overrides=DesignOverrides(cad_layers=cad_cfg))
    assert p2.design.cad_layers is not None

    # 1. Interactive preview SVG MUST tag device with custom_cctv without baking export hiding CSS
    interactive_svg = render_floorplan_svg(p2, discipline="combined", apply_export_layers=False)
    assert 'data-cad-layer="custom_cctv"' in interactive_svg
    assert "CyElec CAD Layer Export State" not in interactive_svg

    # 2. Exported SVG MUST bake visibility, non-printable, opacity, and custom colors
    export_svg = render_floorplan_svg(p2, discipline="combined", apply_export_layers=True)
    assert "CyElec CAD Layer Export State" in export_svg
    assert '[data-cad-layer="e_switches"] { display: none !important; }' in export_svg
    assert '[data-cad-layer="wet_zones"] { display: none !important; }' in export_svg
    assert '[data-cad-layer="custom_notes"] { display: none !important; }' in export_svg
    assert '[data-cad-layer="walls"] { opacity: 0.35 !important; }' in export_svg
    assert '[data-cad-layer="custom_cctv"] { opacity: 0.85 !important; }' in export_svg
    assert "stroke: #059669 !important;" in export_svg
    assert "stroke: #e11d48 !important;" in export_svg

    # When apply_to_exports is False, export CSS is empty
    disabled_cfg = cad_cfg.model_copy(update={"apply_to_exports": False})
    assert build_svg_export_layer_css(disabled_cfg) == ""

    # 3. AutoCAD R2018 DXF MUST reflect custom layers, device reassignment, ON/OFF, lock, plot, RGB
    doc = render_electrical_layout_dxf(p2, discipline="combined")
    assert "E-CCTV" in doc.layers
    assert "E-NOTES" in doc.layers

    cctv_lyr = doc.layers.get("E-CCTV")
    assert cctv_lyr.is_on()
    assert not cctv_lyr.is_locked()
    assert cctv_lyr.rgb == (0xE1, 0x1D, 0x48)

    notes_lyr = doc.layers.get("E-NOTES")
    assert notes_lyr.is_locked()
    assert notes_lyr.dxf.plot == 0

    sw_lyr = doc.layers.get("E-SWIT")
    assert not sw_lyr.is_on()
    assert sw_lyr.is_locked()

    sock_lyr = doc.layers.get("E-SOCK")
    assert sock_lyr.is_on()
    assert sock_lyr.rgb == (0x05, 0x96, 0x69)

    wet_lyr = doc.layers.get("E-WETZONE-Z0")
    assert wet_lyr.dxf.plot == 0

    # At least one INSERT block was reassigned to the custom E-CCTV layer
    cctv_inserts = [ent for ent in doc.modelspace().query("INSERT") if ent.dxf.layer == "E-CCTV"]
    assert len(cctv_inserts) >= 1

    # 4. Full Phase 3 deliverable export (SVG + PDF + DXF) succeeds with baked layer state
    outputs = export_phase3_deliverables(p2, tmp_path, export_pdf=True)
    exported_e100 = outputs["floorplan_svg"].read_text(encoding="utf-8")
    assert "CyElec CAD Layer Export State" in exported_e100
    assert '[data-cad-layer="e_switches"] { display: none !important; }' in exported_e100
    assert outputs["e101_lighting_pdf"].is_file()
    assert outputs["e101_lighting_pdf"].stat().st_size > 1000
    assert outputs["layout_dxf"].is_file()
