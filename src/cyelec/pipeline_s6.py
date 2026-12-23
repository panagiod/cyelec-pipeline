"""Pure S1-S6 cache key sanitization, ambient patch, and S6 presentation replay helpers.

Import DAG invariant: sits strictly below ``cyelec.pipeline``.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from cyelec.models.building import BuildingModel, RoomType
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    DesignOverrides,
    EacProjectMetadata,
    ElectricalDesignResult,
    ReportLanguage,
    ReviewFlag,
    ReviewSeverity,
    RoomLumenCheck,
)
from cyelec.models.spatial import (
    Phase2DesignResult,
    PlacedDevice,
    RoomWetZones,
    SpatialLayoutResult,
)
from cyelec.session_cache import (
    ALL_KNOWN_EAC_METADATA_FIELDS,
    S6_EAC_METADATA_FIELDS,
    deep_clone,
)
from cyelec.text_clean import clean_utf8_text, sanitize_model_utf8


def _compute_input_sha256(building: BuildingModel) -> str:
    if building.source_sha256:
        return building.source_sha256
    clean_building = sanitize_model_utf8(building)
    canonical = clean_building.model_dump_json(exclude_none=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


_PRE_ROTATION_DEV_FLAG_CODES: frozenset[str] = frozenset(
    {
        "DEVICE_DELETED_BY_ENGINEER",
        "DEVICE_MOVED_BY_ENGINEER",
        "CUSTOM_DEVICE_TYPE_INVALID",
    }
)
_AUTO_SPLIT_MAX_LIGHTING_M = 95.0
_AUTO_SPLIT_MAX_RING_M = 120.0


_EPHEMERAL_BLDG_FIELDS_SET: frozenset[str] = frozenset(
    {"source_file", "source_sha256", "floor_underlays", "arch_underlay_lines"}
)
_DEFAULT_EAC_METADATA = EacProjectMetadata()


def _strip_ephemeral_building_fields(building: BuildingModel) -> BuildingModel:
    stripped = building.model_copy(
        update={
            "source_file": None,
            "source_sha256": None,
            "floor_underlays": [],
            "arch_underlay_lines": [],
        }
    )
    object.__setattr__(
        stripped,
        "__pydantic_fields_set__",
        building.__pydantic_fields_set__ - _EPHEMERAL_BLDG_FIELDS_SET,
    )
    return stripped


def _wet_room_missing_fixture_flags(
    building: BuildingModel,
    wet_zones: list[RoomWetZones],
) -> list[ReviewFlag]:
    wz_room_ids = {w.room_id for w in wet_zones}
    return [
        ReviewFlag(
            code="WET_ROOM_NO_FIXTURE_GEOMETRY",
            severity=ReviewSeverity.WARNING,
            category="bs7671",
            regulation_ref="BS 7671 Section 701",
            message=(
                f"Wet room {room.id} ('{room.raw_label}') has no bathtub/shower fixture "
                "polygon in the source CAD; Section 701 Zone 0/1/2 boundaries could not "
                "be verified automatically — confirm fixture & IP44/socket clearances."
            ),
        )
        for room in building.rooms
        if room.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE)
        and room.id not in wz_room_ids
    ]


def _oversized_split_candidates(
    building: BuildingModel,
    specs: list[CircuitSpec],
    routed_lengths_m: dict[str, float],
    overrides: DesignOverrides | None,
) -> frozenset[str]:
    """Identify circuits eligible for auto-split ignoring ``circuit_overrides`` protection."""
    base_protected: set[str] = set()
    if overrides is not None:
        base_protected.update(c.circuit_id.strip() for c in overrides.custom_circuits)
        base_protected.update(cid.strip() for cid in overrides.deleted_circuit_ids)
    room_ids = {r.id for r in building.rooms}
    candidates: set[str] = set()
    for spec in specs:
        if spec.circuit_id in base_protected:
            continue
        actual_len = routed_lengths_m.get(spec.circuit_id, spec.length_m)
        if sum(1 for rid in spec.room_ids if rid in room_ids) < 2:
            continue
        if (
            spec.category == CircuitCategory.LIGHTING and actual_len > _AUTO_SPLIT_MAX_LIGHTING_M
        ) or (spec.category == CircuitCategory.SOCKET_RING and actual_len > _AUTO_SPLIT_MAX_RING_M):
            candidates.add(spec.circuit_id)
    return frozenset(candidates)


def _count_pre_rotation_dev_flags(dev_ov_flags: list[ReviewFlag]) -> int:
    count = 0
    for flag in dev_ov_flags:
        if flag.code in _PRE_ROTATION_DEV_FLAG_CODES:
            count += 1
        else:
            break
    return count


def _strip_s6_eac_metadata(meta: EacProjectMetadata | None) -> EacProjectMetadata | None:
    if meta is None:
        return None
    unknown_fields = set(type(meta).model_fields.keys()) - ALL_KNOWN_EAC_METADATA_FIELDS
    if not unknown_fields and not meta.model_extra:
        return (
            EacProjectMetadata(supply_connection_type="overhead")
            if meta.supply_connection_type == "overhead"
            else None
        )
    blank_s6 = {f: getattr(_DEFAULT_EAC_METADATA, f) for f in S6_EAC_METADATA_FIELDS}
    return meta.model_copy(update=blank_s6)


def _strip_s6_fields_for_cache(overrides: DesignOverrides | None) -> DesignOverrides | None:
    """Strip tenant branding/PII and display-only S6 fields before caching S4/S5 checkpoints."""
    if overrides is None:
        return None
    min_meta = _strip_s6_eac_metadata(overrides.eac_metadata)
    return overrides.model_copy(
        update={
            "room_label_overrides": {},
            "device_label_overrides": {},
            "device_rotation_overrides_deg": {},
            "report_language": ReportLanguage.EN,
            "paper_size": "auto",
            "drawing_scale": "auto",
            "branding": None,
            "cad_layers": None,
            "notes": None,
            "eac_metadata": min_meta,
        }
    )


def _apply_s4_ambient_patch(
    specs: tuple[CircuitSpec, ...],
    overrides: DesignOverrides | None,
    *,
    defer_ambient: bool,
) -> list[CircuitSpec]:
    if not defer_ambient or overrides is None or overrides.ambient_temp_c is None:
        return list(specs)
    amb = overrides.ambient_temp_c
    return [
        sp.model_copy(update={"ambient_temp_c": amb}) if sp.ambient_temp_c != amb else sp
        for sp in specs
    ]


def _apply_s6_rotations(
    devices: list[PlacedDevice],
    rotation_map: dict[str, float],
    *,
    raw_device_ids: tuple[str, ...] | None = None,
) -> tuple[list[PlacedDevice], ReviewFlag | None]:
    if not rotation_map:
        return devices, None
    out_devices: list[PlacedDevice] = []
    rotated_ids: list[str] = []
    for idx, dev in enumerate(devices):
        match_id = raw_device_ids[idx] if raw_device_ids is not None else dev.device_id
        if match_id in rotation_map:
            new_ang = round(float(rotation_map[match_id]) % 360.0, 1)
            out_devices.append(
                dev.model_copy(update={"wall_angle_deg": new_ang, "rotation_is_manual": True})
            )
            rotated_ids.append(match_id)
        else:
            out_devices.append(dev)
    if not rotated_ids:
        return out_devices, None
    rot_flag = ReviewFlag(
        code="DEVICE_ROTATED_BY_ENGINEER",
        severity=ReviewSeverity.INFO,
        category="geometry",
        message=(
            f"Engineer manually oriented {len(rotated_ids)} symbol(s) on plan "
            f"({', '.join(rotated_ids[:8])}{'…' if len(rotated_ids) > 8 else ''})."
        ),
    )
    return out_devices, rot_flag


def _apply_s6_device_labels(
    devices: list[PlacedDevice],
    label_map: dict[str, str],
    *,
    raw_device_ids: tuple[str, ...] | None = None,
) -> list[PlacedDevice]:
    if not label_map:
        return devices
    out_devices: list[PlacedDevice] = []
    for idx, dev in enumerate(devices):
        match_id = raw_device_ids[idx] if raw_device_ids is not None else dev.device_id
        raw_lbl = label_map.get(match_id) or label_map.get(dev.device_id)
        clean_lbl = clean_utf8_text(raw_lbl).strip()[:48] if raw_lbl else ""
        if clean_lbl:
            out_devices.append(dev.model_copy(update={"label": clean_lbl, "label_is_custom": True}))
        else:
            out_devices.append(dev)
    return out_devices


def _apply_s6_room_labels(
    building: BuildingModel,
    lumen_checks: list[RoomLumenCheck],
    room_label_map: dict[str, str],
) -> tuple[BuildingModel, list[RoomLumenCheck]]:
    if not room_label_map:
        return building, lumen_checks
    clean_map: dict[str, str] = {}
    for rid, raw_lbl in room_label_map.items():
        cleaned = clean_utf8_text(raw_lbl).strip()[:64]
        if cleaned:
            clean_map[rid] = cleaned
    if not clean_map:
        return building, lumen_checks

    new_rooms = [
        r.model_copy(update={"raw_label": clean_map[r.id], "label_is_custom": True})
        if r.id in clean_map
        else r
        for r in building.rooms
    ]
    new_bldg = building.model_copy(update={"rooms": new_rooms})
    new_lumen = [
        lc.model_copy(update={"room_label": clean_map[lc.room_id]})
        if lc.room_id in clean_map
        else lc
        for lc in lumen_checks
    ]
    return new_bldg, new_lumen


def _splice_s6_flags(
    base_spatial_flags: list[ReviewFlag],
    base_review_flags: list[ReviewFlag],
    *,
    prefix_flags: list[ReviewFlag],
    rot_flag: ReviewFlag | None,
    rot_idx: int,
) -> tuple[list[ReviewFlag], list[ReviewFlag]]:
    sp_prefix = [sanitize_model_utf8(f.model_copy()) for f in prefix_flags]
    rv_prefix = [f.model_copy() for f in sp_prefix]
    if rot_flag is not None:
        clean_rot = sanitize_model_utf8(rot_flag)
        spliced_spatial = [
            *sp_prefix,
            *base_spatial_flags[:rot_idx],
            clean_rot,
            *base_spatial_flags[rot_idx:],
        ]
        spliced_review = [
            base_review_flags[0],
            *rv_prefix,
            *base_review_flags[1 : 1 + rot_idx],
            clean_rot.model_copy(),
            *base_review_flags[1 + rot_idx :],
        ]
    else:
        spliced_spatial = [*sp_prefix, *base_spatial_flags]
        spliced_review = [base_review_flags[0], *rv_prefix, *base_review_flags[1:]]
    return spliced_spatial, spliced_review


def _restore_s6_building_and_sha(
    cached_building: BuildingModel,
    cached_input_sha256: str,
    caller_building: BuildingModel,
) -> tuple[BuildingModel, str]:
    raw_src_file = caller_building.source_file
    raw_src_sha = caller_building.source_sha256
    has_underlays = bool(caller_building.floor_underlays)
    has_arch_lines = bool(caller_building.arch_underlay_lines)

    restored = cached_building.model_copy(
        update={
            "source_file": raw_src_file,
            "source_sha256": raw_src_sha,
            "floor_underlays": deep_clone(caller_building.floor_underlays),
            "arch_underlay_lines": list(caller_building.arch_underlay_lines),
        }
    )
    restored_fields = (cached_building.__pydantic_fields_set__ - _EPHEMERAL_BLDG_FIELDS_SET) | (
        caller_building.__pydantic_fields_set__ & _EPHEMERAL_BLDG_FIELDS_SET
    )
    object.__setattr__(restored, "__pydantic_fields_set__", restored_fields)
    if raw_src_sha:
        input_sha = raw_src_sha
    elif raw_src_sha is None and raw_src_file is None and not has_underlays and not has_arch_lines:
        input_sha = cached_input_sha256
    else:
        input_sha = _compute_input_sha256(restored)

    if raw_src_file is not None or raw_src_sha is not None or has_underlays:
        restored = sanitize_model_utf8(restored)
    return restored, input_sha


def _replay_s6_stage(
    design_base: ElectricalDesignResult,
    spatial_base: SpatialLayoutResult,
    *,
    rot_flag_index: int,
    caller_building: BuildingModel,
    overrides: DesignOverrides | None,
    prefix_flags: list[ReviewFlag],
    raw_device_ids: tuple[str, ...] | None = None,
) -> Phase2DesignResult:
    design = deep_clone(design_base)
    spatial = deep_clone(spatial_base)

    rotation_map = overrides.device_rotation_overrides_deg if overrides is not None else {}
    updated_devices, rot_flag = _apply_s6_rotations(
        spatial.devices, rotation_map, raw_device_ids=raw_device_ids
    )
    dev_label_map = overrides.device_label_overrides if overrides is not None else {}
    updated_devices = _apply_s6_device_labels(
        updated_devices, dev_label_map, raw_device_ids=raw_device_ids
    )
    spliced_spatial_flags, spliced_review_flags = _splice_s6_flags(
        spatial.flags,
        design.review_flags,
        prefix_flags=prefix_flags,
        rot_flag=rot_flag,
        rot_idx=rot_flag_index,
    )
    spatial = spatial.model_copy(
        update={"devices": updated_devices, "flags": spliced_spatial_flags}
    )

    restored_bldg, raw_input_sha = _restore_s6_building_and_sha(
        design.building, design.provenance.input_sha256, caller_building
    )
    room_label_map = overrides.room_label_overrides if overrides is not None else {}
    restored_bldg, updated_lumen = _apply_s6_room_labels(
        restored_bldg, list(design.lumen_checks), room_label_map
    )
    provenance = sanitize_model_utf8(
        design.provenance.model_copy(
            update={
                "input_sha256": raw_input_sha,
                "overrides_applied": overrides is not None,
                "timestamp_utc": datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
    )
    branding = (
        sanitize_model_utf8(deep_clone(overrides.branding))
        if (overrides is not None and overrides.branding is not None)
        else None
    )
    cad_layers = (
        sanitize_model_utf8(deep_clone(overrides.cad_layers))
        if (overrides is not None and overrides.cad_layers is not None)
        else None
    )
    eac_metadata = (
        sanitize_model_utf8(deep_clone(overrides.eac_metadata))
        if (overrides is not None and overrides.eac_metadata is not None)
        else None
    )
    design = design.model_copy(
        update={
            "building": restored_bldg,
            "lumen_checks": updated_lumen,
            "provenance": provenance,
            "report_language": (
                overrides.report_language if overrides is not None else ReportLanguage.EN
            ),
            "paper_size": overrides.paper_size if overrides is not None else "auto",
            "drawing_scale": overrides.drawing_scale if overrides is not None else "auto",
            "branding": branding,
            "cad_layers": cad_layers,
            "eac_metadata": eac_metadata,
            "review_flags": spliced_review_flags,
            "has_blockers": any(f.severity == ReviewSeverity.BLOCKER for f in spliced_review_flags),
        }
    )
    return Phase2DesignResult(design=design, spatial=spatial)
