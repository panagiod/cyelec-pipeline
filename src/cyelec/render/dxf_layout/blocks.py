"""IEC 60617 DXF block library definitions and conduit layer mapping."""

from __future__ import annotations

import math

from ezdxf.document import Drawing

from cyelec.models.electrical import CircuitCategory


def _ensure_iec_blocks(doc: Drawing, inv_scale: float) -> None:
    """Define reusable named IEC 60617 AutoCAD BLOCK symbols scaled to modelspace units."""

    def _s(v_mm: float) -> float:
        return v_mm * inv_scale

    # 1. Ceiling Luminaire (circle + 45-deg cross)
    if "CYELEC_LUMINAIRE" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_LUMINAIRE")
        r, d = _s(120.0), _s(85.0)
        blk.add_circle((0.0, 0.0), radius=r, dxfattribs={"layer": "0"})
        blk.add_line((-d, -d), (d, d), dxfattribs={"layer": "0"})
        blk.add_line((-d, d), (d, -d), dxfattribs={"layer": "0"})

    # 2. Light Switch (IEC 60617 circle + angled lever + terminal tick)
    if "CYELEC_SWITCH" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SWITCH")
        blk.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        blk.add_line((0.0, 0.0), (_s(120.0), _s(120.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(120.0), _s(120.0)), (_s(155.0), _s(85.0)), dxfattribs={"layer": "0"})

    # 3. Twin 13A BS 1363 Socket (wall-aligned semicircle + base bar + twin ticks)
    if "CYELEC_SOCKET_13A" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SOCKET_13A")
        sr = _s(90.0)
        blk.add_arc(
            (0.0, 0.0), radius=sr, start_angle=0.0, end_angle=180.0, dxfattribs={"layer": "0"}
        )
        blk.add_line((-sr, 0.0), (sr, 0.0), dxfattribs={"layer": "0"})
        blk.add_line((0.0, sr), (0.0, sr + _s(60.0)), dxfattribs={"layer": "0"})
        blk.add_line(
            (-_s(35.0), sr + _s(35.0)), (_s(35.0), sr + _s(35.0)), dxfattribs={"layer": "0"}
        )

    # 4. Split A/C Isolator (wall-aligned box + diagonal + AC mark)
    if "CYELEC_AC_ISOL" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_AC_ISOL")
        rx, ry = _s(150.0), _s(75.0)
        blk.add_lwpolyline(
            [(-rx, -ry), (rx, -ry), (rx, ry), (-rx, ry)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_line((-rx, -ry), (rx, ry), dxfattribs={"layer": "0"})

    # 5. Dedicated Appliance Isolator / FCU (square + inner diamond)
    if "CYELEC_APPL" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_APPL")
        rr = _s(95.0)
        blk.add_lwpolyline(
            [(-rr, -rr), (rr, -rr), (rr, rr), (-rr, rr)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_lwpolyline(
            [(0.0, -rr), (rr, 0.0), (0.0, rr), (-rr, 0.0)],
            close=True,
            dxfattribs={"layer": "0"},
        )

    # 6. Distribution Board IEC 60617 half-filled rectangle
    if "CYELEC_DB" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_DB")
        w, h = _s(220.0), _s(110.0)
        blk.add_lwpolyline(
            [(-w, -h), (w, -h), (w, h), (-w, h)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_line((-w, -h), (w, h), dxfattribs={"layer": "0"})
        blk.add_line((-w, 0.0), (0.0, h), dxfattribs={"layer": "0"})

    # 7. 2-Gang Switch (IEC circle + dual-prong lever)
    if "CYELEC_SWITCH_2G" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SWITCH_2G")
        blk.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        blk.add_line((0.0, 0.0), (_s(135.0), _s(135.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(100.0), _s(100.0)), (_s(135.0), _s(65.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(135.0), _s(135.0)), (_s(170.0), _s(100.0)), dxfattribs={"layer": "0"})

    # 8. 2-Way Switch (IEC circle + opposing levers)
    if "CYELEC_SWITCH_2W" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SWITCH_2W")
        blk.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (_s(110.0), _s(110.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(110.0), _s(110.0)), (_s(145.0), _s(75.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (-_s(145.0), -_s(75.0)), dxfattribs={"layer": "0"})

    # 8b. 2-Gang 2-Way Switch (IEC circle + opposing levers + twin ticks)
    if "CYELEC_SWITCH_2G2W" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SWITCH_2G2W")
        blk.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (_s(135.0), _s(135.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(100.0), _s(100.0)), (_s(135.0), _s(65.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(135.0), _s(135.0)), (_s(170.0), _s(100.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (-_s(145.0), -_s(75.0)), dxfattribs={"layer": "0"})

    # 8c. Intermediate Switch (IEC 60617 1G-INT cross switch: 4 opposing stems + ticks)
    if "CYELEC_SWITCH_INT" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_SWITCH_INT")
        blk.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (_s(110.0), _s(110.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), _s(110.0)), (_s(110.0), -_s(110.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(110.0), _s(110.0)), (_s(145.0), _s(75.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), -_s(110.0)), (-_s(145.0), -_s(75.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(110.0), _s(110.0)), (-_s(75.0), _s(145.0)), dxfattribs={"layer": "0"})
        blk.add_line((_s(110.0), -_s(110.0)), (_s(75.0), -_s(145.0)), dxfattribs={"layer": "0"})

    # 9. IP44 Vanity Mirror Light (wall bar + centered luminaire)
    if "CYELEC_MIRROR_LIGHT" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_MIRROR_LIGHT")
        blk.add_line((-_s(130.0), 0.0), (_s(130.0), 0.0), dxfattribs={"layer": "0"})
        blk.add_circle((0.0, _s(65.0)), radius=_s(55.0), dxfattribs={"layer": "0"})
        blk.add_line((-_s(40.0), _s(25.0)), (_s(40.0), _s(105.0)), dxfattribs={"layer": "0"})

    # 10. Bathroom Exhaust Fan (circle + 3 rotor blades)
    if "CYELEC_EXHAUST_FAN" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_EXHAUST_FAN")
        r = _s(110.0)
        blk.add_circle((0.0, 0.0), radius=r, dxfattribs={"layer": "0"})
        for deg in (0.0, 120.0, 240.0):
            rad = math.radians(deg)
            blk.add_line(
                (0.0, 0.0),
                (r * math.cos(rad), r * math.sin(rad)),
                dxfattribs={"layer": "0"},
            )

    # 11. 3-Pole Fan Isolator (square + triple slash)
    if "CYELEC_FAN_ISOL" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_FAN_ISOL")
        rr = _s(85.0)
        blk.add_lwpolyline(
            [(-rr, -rr), (rr, -rr), (rr, rr), (-rr, rr)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_line((-rr, -rr), (rr, rr), dxfattribs={"layer": "0"})
        blk.add_line((-rr, 0.0), (0.0, rr), dxfattribs={"layer": "0"})
        blk.add_line((0.0, -rr), (rr, 0.0), dxfattribs={"layer": "0"})

    # 12. 45A DP Cooker Control Unit (double-frame box + neon indicator circle)
    if "CYELEC_CCU_45A" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_CCU_45A")
        rx, ry = _s(120.0), _s(85.0)
        blk.add_lwpolyline(
            [(-rx, -ry), (rx, -ry), (rx, ry), (-rx, ry)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_circle((-_s(45.0), 0.0), radius=_s(30.0), dxfattribs={"layer": "0"})
        blk.add_line((_s(15.0), -ry), (_s(15.0), ry), dxfattribs={"layer": "0"})

    # 13. 20A DP Water Heater Switch + Neon (square + inner neon circle + slash)
    if "CYELEC_DP_20A" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_DP_20A")
        rr = _s(90.0)
        blk.add_lwpolyline(
            [(-rr, -rr), (rr, -rr), (rr, rr), (-rr, rr)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_circle((0.0, 0.0), radius=_s(42.0), dxfattribs={"layer": "0"})
        blk.add_line((-rr, -rr), (rr, rr), dxfattribs={"layer": "0"})

    # 14. EAC Meter Cabinet (Ερμάριο Μετρητή ΑΗΚ — EAC-MC)
    if "CYELEC_METER_BOX" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_METER_BOX")
        rx, ry = _s(210.0), _s(130.0)
        blk.add_lwpolyline(
            [(-rx, -ry), (rx, -ry), (rx, ry), (-rx, ry)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        blk.add_lwpolyline(
            [
                (-_s(90.0), -_s(60.0)),
                (-_s(90.0), _s(60.0)),
                (0.0, 0.0),
                (_s(90.0), _s(60.0)),
                (_s(90.0), -_s(60.0)),
            ],
            dxfattribs={"layer": "0"},
        )

    # 15. TT Earth Inspection Pit (circle + IEC 60617 earth symbol)
    if "CYELEC_EARTH_PIT" not in doc.blocks:
        blk = doc.blocks.new(name="CYELEC_EARTH_PIT")
        r = _s(145.0)
        blk.add_circle((0.0, 0.0), radius=r, dxfattribs={"layer": "0"})
        blk.add_line((0.0, _s(85.0)), (0.0, -_s(15.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(75.0), -_s(15.0)), (_s(75.0), -_s(15.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(50.0), -_s(48.0)), (_s(50.0), -_s(48.0)), dxfattribs={"layer": "0"})
        blk.add_line((-_s(25.0), -_s(80.0)), (_s(25.0), -_s(80.0)), dxfattribs={"layer": "0"})

    # 16. Stage 5 Blocks (Pendant, Dimmer, Outdoor PIR, Shutter, Plant, EV, ELV, Smoke & KNX)
    def _box_block(name: str, w: float, h: float, diag: bool = False) -> None:
        if name in doc.blocks:
            return
        b = doc.blocks.new(name=name)
        hw, hh = _s(w), _s(h)
        b.add_lwpolyline(
            [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)], close=True, dxfattribs={"layer": "0"}
        )
        if diag:
            b.add_line((-hw, -hh), (hw, hh), dxfattribs={"layer": "0"})

    if "CYELEC_PENDANT" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_PENDANT")
        b.add_circle((0.0, 0.0), radius=_s(130.0), dxfattribs={"layer": "0"})
        b.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
    if "CYELEC_OUTDOOR_PIR" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_OUTDOOR_PIR")
        b.add_circle((0.0, 0.0), radius=_s(110.0), dxfattribs={"layer": "0"})
        b.add_arc(
            (0.0, 0.0),
            radius=_s(165.0),
            start_angle=210.0,
            end_angle=330.0,
            dxfattribs={"layer": "0"},
        )
    if "CYELEC_EXT_FACADE" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_EXT_FACADE")
        b.add_circle((0.0, 0.0), radius=_s(105.0), dxfattribs={"layer": "0"})
        b.add_line((-_s(105.0), 0.0), (_s(105.0), 0.0), dxfattribs={"layer": "0"})
        b.add_line((0.0, -_s(105.0)), (0.0, _s(105.0)), dxfattribs={"layer": "0"})
    if "CYELEC_SOCK_IP65" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_SOCK_IP65")
        r = _s(95.0)
        b.add_lwpolyline(
            [(-r, -r), (r, -r), (r, r), (-r, r)],
            close=True,
            dxfattribs={"layer": "0"},
        )
        b.add_arc(
            (0.0, 0.0),
            radius=_s(70.0),
            start_angle=0.0,
            end_angle=180.0,
            dxfattribs={"layer": "0"},
        )
    if "CYELEC_DIMMER" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_DIMMER")
        b.add_circle((0.0, 0.0), radius=_s(65.0), dxfattribs={"layer": "0"})
        b.add_line((0.0, 0.0), (_s(130.0), _s(130.0)), dxfattribs={"layer": "0"})
        b.add_line((-_s(90.0), -_s(90.0)), (_s(90.0), _s(90.0)), dxfattribs={"layer": "0"})
    if "CYELEC_SHUTTER" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_SHUTTER")
        r = _s(90.0)
        b.add_lwpolyline(
            [(-r, -r), (r, -r), (r, r), (-r, r)], close=True, dxfattribs={"layer": "0"}
        )
        b.add_line((0.0, -_s(55.0)), (0.0, _s(55.0)), dxfattribs={"layer": "0"})
        b.add_line((-_s(35.0), _s(25.0)), (0.0, _s(55.0)), dxfattribs={"layer": "0"})
        b.add_line((_s(35.0), _s(25.0)), (0.0, _s(55.0)), dxfattribs={"layer": "0"})
    if "CYELEC_THERMOSTAT" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_THERMOSTAT")
        b.add_circle((0.0, 0.0), radius=_s(95.0), dxfattribs={"layer": "0"})
        b.add_line((-_s(45.0), _s(40.0)), (_s(45.0), _s(40.0)), dxfattribs={"layer": "0"})
        b.add_line((0.0, _s(40.0)), (0.0, -_s(50.0)), dxfattribs={"layer": "0"})
    _box_block("CYELEC_PLANT_BOX", 180.0, 120.0, diag=True)
    _box_block("CYELEC_EV_BOX", 150.0, 110.0, diag=False)
    _box_block("CYELEC_RACK", 190.0, 115.0, diag=True)
    if "CYELEC_DATA" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_DATA")
        r = _s(100.0)
        b.add_lwpolyline([(0.0, r), (-r, -r), (r, -r)], close=True, dxfattribs={"layer": "0"})
    if "CYELEC_TV" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_TV")
        r = _s(95.0)
        b.add_lwpolyline(
            [(-r, -r), (r, -r), (r, r), (-r, r)], close=True, dxfattribs={"layer": "0"}
        )
        b.add_line((-_s(50.0), _s(40.0)), (_s(50.0), _s(40.0)), dxfattribs={"layer": "0"})
    if "CYELEC_WIFI" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_WIFI")
        b.add_circle((0.0, 0.0), radius=_s(45.0), dxfattribs={"layer": "0"})
        b.add_circle((0.0, 0.0), radius=_s(105.0), dxfattribs={"layer": "0"})
        b.add_circle((0.0, 0.0), radius=_s(160.0), dxfattribs={"layer": "0"})
    _box_block("CYELEC_INTERCOM", 105.0, 85.0, diag=False)
    if "CYELEC_PIR" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_PIR")
        b.add_arc(
            (0.0, 0.0), radius=_s(120.0), start_angle=0.0, end_angle=90.0, dxfattribs={"layer": "0"}
        )
        b.add_line((0.0, 0.0), (_s(120.0), 0.0), dxfattribs={"layer": "0"})
        b.add_line((0.0, 0.0), (0.0, _s(120.0)), dxfattribs={"layer": "0"})
    if "CYELEC_SIREN" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_SIREN")
        r = _s(110.0)
        b.add_lwpolyline([(-r, -r), (r, -r), (0.0, r)], close=True, dxfattribs={"layer": "0"})
    if "CYELEC_CCTV" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_CCTV")
        b.add_lwpolyline(
            [
                (-_s(120.0), -_s(60.0)),
                (_s(70.0), -_s(60.0)),
                (_s(70.0), _s(60.0)),
                (-_s(120.0), _s(60.0)),
            ],
            close=True,
            dxfattribs={"layer": "0"},
        )
        b.add_lwpolyline(
            [
                (_s(70.0), -_s(30.0)),
                (_s(140.0), -_s(65.0)),
                (_s(140.0), _s(65.0)),
                (_s(70.0), _s(30.0)),
            ],
            close=True,
            dxfattribs={"layer": "0"},
        )
    if "CYELEC_SMOKE" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_SMOKE")
        b.add_circle((0.0, 0.0), radius=_s(100.0), dxfattribs={"layer": "0"})
        b.add_circle((0.0, 0.0), radius=_s(50.0), dxfattribs={"layer": "0"})
    if "CYELEC_EMERG_LIGHT" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_EMERG_LIGHT")
        r = _s(120.0)
        b.add_circle((0.0, 0.0), radius=r, dxfattribs={"layer": "0"})
        b.add_line((-r, 0.0), (r, 0.0), dxfattribs={"layer": "0"})
        b.add_line((0.0, -r), (0.0, r), dxfattribs={"layer": "0"})
        b.add_circle((0.0, 0.0), radius=_s(48.0), dxfattribs={"layer": "0"})
    _box_block("CYELEC_EXIT_SIGN", 160.0, 80.0, diag=False)
    _box_block("CYELEC_FACP", 180.0, 115.0, diag=True)
    if "CYELEC_MCP" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_MCP")
        r = _s(90.0)
        b.add_lwpolyline(
            [(-r, -r), (r, -r), (r, r), (-r, r)], close=True, dxfattribs={"layer": "0"}
        )
        b.add_circle((0.0, 0.0), radius=_s(36.0), dxfattribs={"layer": "0"})
    if "CYELEC_FIRE_SOUNDER" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_FIRE_SOUNDER")
        r = _s(100.0)
        b.add_circle((0.0, 0.0), radius=r, dxfattribs={"layer": "0"})
        b.add_lwpolyline(
            [(-_s(55.0), -_s(45.0)), (_s(55.0), -_s(45.0)), (0.0, _s(60.0))],
            close=True,
            dxfattribs={"layer": "0"},
        )
    if "CYELEC_SHAVER" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_SHAVER")
        b.add_circle((-_s(40.0), 0.0), radius=_s(55.0), dxfattribs={"layer": "0"})
        b.add_circle((_s(40.0), 0.0), radius=_s(55.0), dxfattribs={"layer": "0"})
    if "CYELEC_OCC_PIR" not in doc.blocks:
        b = doc.blocks.new(name="CYELEC_OCC_PIR")
        b.add_circle((0.0, 0.0), radius=_s(95.0), dxfattribs={"layer": "0"})
        b.add_line((-_s(60.0), 0.0), (_s(60.0), 0.0), dxfattribs={"layer": "0"})
    _box_block("CYELEC_KNX", 95.0, 95.0, diag=True)


def _conduit_layer_for_category(cat: CircuitCategory | None) -> str:
    if cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING):
        return "E-COND-LITE"
    if cat in (
        CircuitCategory.SOCKET_RING,
        CircuitCategory.SOCKET_RADIAL,
        CircuitCategory.UPS_SERVER,
    ):
        return "E-COND-PWR"
    return "E-COND-DED"
