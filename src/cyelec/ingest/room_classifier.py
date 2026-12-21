"""Tier-1 deterministic bilingual EN/EL room classifier with optional Tier-2 fallback hook."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from cyelec.models.building import RoomType
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import RoomTemplatesStandards, normalize_label

_MTEXT_CODE_RE = re.compile(r"\\P|\\[A-Za-z][^;]*;|[{}]")
_AUTOCAD_CTRL_RE = re.compile(r"%%[A-Za-z0-9]")
_AREA_PAREN_RE = re.compile(r"\((?:[^)]*m[²2][^)]*|inferred)\)", flags=re.IGNORECASE)
_INLINE_DIM_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:m[²2]|mp|sqm|sq\.?\s*m|sq\.?\s*ft|sf)\b|"
    r"\b\d+['′]-?\s*\d*(?:\s+\d+/\d+|\.\d+)?[\"″]?\s*"
    r"(?:[x×]\s*\d+['′]-?\s*\d*(?:\s+\d+/\d+|\.\d+)?[\"″]?|wide\b)|"
    r"\b\d{3,5}\s*[x×]\s*\d{3,5}(?:\s*mm)?\b|"
    r"\b\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?\s*(?:m|ft|cm)\b",
    flags=re.IGNORECASE,
)
_SEP_SPLIT_RE = re.compile(r"[/|\n+&]+|\bcum\b", flags=re.IGNORECASE)
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_ALPHA_DIGIT_RE = re.compile(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")
_TRAILING_CODE_RE = re.compile(
    r"[\s\-_#]+(?:\d+[a-z]?|[ivx]{1,4})(?:[\s\-_]+\d+[a-z]?)*$", flags=re.IGNORECASE
)
_KERNING_FIX_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\boff\s+ice(s)?\b", re.IGNORECASE), r"office\1"),
    (re.compile(r"\bf\s+loor\b", re.IGNORECASE), "floor"),
    (re.compile(r"\bconf\s+iguration\b", re.IGNORECASE), "configuration"),
    (re.compile(r"\bconf\s+erence\b", re.IGNORECASE), "conference"),
    (re.compile(r"\bkit\s+chen(ette)?\b", re.IGNORECASE), r"kitchen\1"),
    (re.compile(r"\bbed\s+rooms?\b", re.IGNORECASE), "bedroom"),
    (re.compile(r"\bbath\s+rooms?\b", re.IGNORECASE), "bathroom"),
    (re.compile(r"\bcor\s+ridor\b", re.IGNORECASE), "corridor"),
    (re.compile(r"\bstair\s+(?:case|well)\b", re.IGNORECASE), "stairwell"),
    (re.compile(r"\brecep\s+tion\b", re.IGNORECASE), "reception"),
    (re.compile(r"\bsur\s+gery\b", re.IGNORECASE), "surgery"),
    (re.compile(r"\bmeet\s+ing\b", re.IGNORECASE), "meeting"),
    (re.compile(r"\bstor\s+age\b", re.IGNORECASE), "storage"),
)

_EXACT_STAIR_DIRECTION_SIGNS: frozenset[str] = frozenset(
    {"up", "dn", "down", "up/dn", "up / dn", "dn/up", "αν", "κατ", "αν.", "κατ."}
)

_VOID_LABEL_RE = re.compile(
    r"^(?:open\s+to\s+below|open\s+down|open\s+above|open\s+to\s+sky|"
    r"o\.?\s*t\.?\s*s\.?|void|double\s+height\s+void|atrium\s+void|luftraum|"
    r"pipe\s+shaft|duct\s+shaft|air\s+shaft|service\s+shaft|plumbing\s+chase|"
    r"chase|plenum|crawl\s*space|parapet|roof(?:\s+slab|\s+terrace|\s+deck)?|"
    r"sump\s+pit|light\s*well|φωταγωγοσ|κενο|κενο\s+πλακασ|集水坑|风井|管井)"
    r"(?:$|[\s\-_/0-9][\s\-_/0-9a-z]*)$",
    flags=re.IGNORECASE,
)

_OPENING_CALLOUT_LABELS: frozenset[str] = frozenset(
    {
        "sliding door",
        "french door",
        "pocket door",
        "bi-fold door",
        "bifold door",
        "folding door",
        "double door",
        "glass door",
        "entry door",
        "main door",
        "patio door",
        "picture window",
        "fixed glass",
        "fixed window",
    }
)

_NOTE_OR_TITLEBLOCK_TOKENS: tuple[str, ...] = (
    "discrepancies",
    "reported back",
    "verify all dimensions",
    "work to figured dimensions",
    "do not scale",
    "commencing work",
    "workshop drawings",
    "read in conjunction",
    "supported on",
    "thick c.c",
    "c.c.concrete",
    "plastered smooth",
    "sand filling",
    "reinforced concrete",
    "scantling",
    "plank shelf",
    "plan shelf",
    "cad. designer",
    "cad designer",
    "project title",
    "sheet contents",
    "sheet no",
    "checked by",
    "drawn by",
    "college foundation",
    "exterior prospective",
    "teksto granda",
    "radiation protection",
    "guidance purposes",
    "disclaimer",
    "copyright",
    "all dimensions",
    "assumed overall size",
    "floor plan | units",
    "brickwork",
    "cement mortar",
    "superstructure",
    "plastering",
    "rcc slab",
    "plinth beam",
    "reinforcement",
    "reinstalled",
    "reinstall",
    "relocated",
    "match elevation",
    "provision for",
    "not in the part of contract",
    "existing to remain",
    "to be changed as per",
    "refer to door schedule",
    "refer to detail",
)

_CAD_TAG_CODE_RE = re.compile(
    r"^(?:[dwvkf]|md|fd|sd|gd|kw|rw|gl|cl|cw|dr|wd|el|st)?\d{1,4}[a-z]?$|"
    r"^[a-z]{1,2}\s*\d{1,3}$|^[a-z]$|^\d+(?:\.\d+)?$",
    flags=re.IGNORECASE,
)


def repair_split_kerning(text: str) -> str:
    """Repair PDF/CAD split-kerning word fragments such as 'Off ice' -> 'Office'."""
    out = text
    for pat, repl in _KERNING_FIX_RULES:
        out = pat.sub(repl, out)
    return out


def is_non_habitable_void_label(raw_label: str) -> bool:
    """Return True if a CAD/BIM/PDF label denotes a non-habitable void, shaft, O.T.S., or roof."""
    cleaned = clean_room_label(raw_label)
    if not cleaned:
        return False
    norm = normalize_label(cleaned)
    if not norm:
        return False
    if any(
        tok in norm
        for tok in (
            "open to below",
            "open down",
            "open to sky",
            "luftraum",
            "pipe shaft",
            "duct shaft",
            "集水坑",
            "φωταγωγοσ",
        )
    ):
        return True
    return bool(_VOID_LABEL_RE.match(norm))


def is_architectural_note_or_titleblock(raw_label: str) -> bool:
    """Return True if text is a spec note, disclaimer, titleblock field, or door/grid tag."""
    cleaned = clean_room_label(raw_label)
    if not cleaned:
        return True
    norm = normalize_label(cleaned)
    if not norm:
        return True
    if norm in _OPENING_CALLOUT_LABELS:
        return True
    if any(tok in norm for tok in _NOTE_OR_TITLEBLOCK_TOKENS):
        return True
    if len(cleaned) >= 52 and len(cleaned.split()) >= 7:
        return True
    if norm.startswith(("date:", "scale:", "scale 1:", "rev ", "drawing title", "project:")):
        return True
    if norm in ("md", "kw", "fd", "sd", "gd", "dr", "wd", "fm"):
        return True
    return bool(
        _CAD_TAG_CODE_RE.match(norm)
        and norm not in ("wc", "rr", "br1", "br2", "br3", "br4", "bd1", "bd2", "bd3")
    )


def _split_identifier_tokens(text: str) -> str:
    """Split camelCase, underscore, hyphen-digit and alpha-digit CAD/BIM room codes into words."""
    s = text.replace("_", " ").replace("'", " ")
    s = re.sub(r"\.(?=\s|$)", " ", s)
    s = _CAMEL_BOUNDARY_RE.sub(" ", s)
    s = _ALPHA_DIGIT_RE.sub(" ", s)
    # Replace hyphens separating numeric suffixes (e.g. 'FLUR-02-1' -> 'FLUR 02 1') while preserving
    # hyphenated words like 'en-suite' or 'walk-in'.
    s = re.sub(r"(?<=\w)-(?=\d)", " ", s)
    s = re.sub(r"(?<=\d)-(?=\w)", " ", s)
    return " ".join(s.split())


class RoomClassifierFallback(Protocol):
    """Optional Tier-2 fallback interface (reserved for future LLM disambiguation)."""

    def __call__(self, raw_label: str) -> RoomType | None:
        """Attempt to classify an ambiguous room label when Tier-1 deterministic lookup fails."""


@dataclass(frozen=True)
class RoomClassificationResult:
    """Result of classifying a raw architectural room label."""

    raw_label: str
    cleaned_label: str
    normalized_type: RoomType
    confidence: float
    matched_alias: str | None
    method: Literal[
        "tier1_exact",
        "tier1_substring",
        "tier2_fallback",
        "unclassified_default",
    ]
    flag: ReviewFlag | None = None


def clean_room_label(raw_label: str) -> str:
    """Strip DXF MTEXT/AutoCAD %%u codes, split-kerning, and area/dimension annotations."""
    text = _MTEXT_CODE_RE.sub(" ", raw_label)
    text = _AUTOCAD_CTRL_RE.sub("", text)
    text = _AREA_PAREN_RE.sub(" ", text)
    text = _INLINE_DIM_RE.sub(" ", text)
    text = repair_split_kerning(text)
    return " ".join(text.split()).strip(" -–—:/|")


def _extract_candidate_segments(cleaned: str) -> list[str]:
    """Split bilingual & coded labels like 'ΣΑΛΟΝΙ / Living Room' or 'FLUR-02-1' into segments."""
    segments: list[str] = []

    def _add(raw_part: str) -> None:
        norm = normalize_label(raw_part)
        if norm and norm not in segments:
            segments.append(norm)
        split_norm = normalize_label(_split_identifier_tokens(raw_part))
        if split_norm and split_norm not in segments:
            segments.append(split_norm)
        stripped = _TRAILING_CODE_RE.sub("", split_norm).strip()
        if stripped and len(stripped) >= 2 and stripped not in segments:
            segments.append(stripped)

    _add(cleaned)
    for part in _SEP_SPLIT_RE.split(cleaned):
        _add(part)
    # Also handle ' - ' separated bilingual labels without breaking hyphenated words like 'en-suite'
    for part in cleaned.split(" - "):
        _add(part)
    return segments


_COMPILED_ALIAS_PATTERNS: dict[str, re.Pattern[str]] = {}
_ALIAS_INDEX_CACHE: dict[
    int, tuple[RoomTemplatesStandards, dict[str, RoomType], tuple[tuple[str, RoomType, bool], ...]]
] = {}


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _boundary_pattern(alias: str) -> re.Pattern[str]:
    pat = _COMPILED_ALIAS_PATTERNS.get(alias)
    if pat is None:
        pat = re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)")
        _COMPILED_ALIAS_PATTERNS[alias] = pat
    return pat


def _get_alias_index(
    room_templates: RoomTemplatesStandards,
) -> tuple[dict[str, RoomType], tuple[tuple[str, RoomType, bool], ...]]:
    key = id(room_templates)
    cached = _ALIAS_INDEX_CACHE.get(key)
    if cached is not None and cached[0] is room_templates:
        return cached[1], cached[2]
    alias_lookup = room_templates.build_alias_lookup()
    sorted_aliases = tuple(
        (alias, rtype, _has_cjk(alias))
        for alias, rtype in sorted(alias_lookup.items(), key=lambda kv: len(kv[0]), reverse=True)
    )
    if len(_ALIAS_INDEX_CACHE) >= 16:
        _ALIAS_INDEX_CACHE.clear()
    _ALIAS_INDEX_CACHE[key] = (room_templates, alias_lookup, sorted_aliases)
    return alias_lookup, sorted_aliases


def classify_room_label(
    raw_label: str,
    room_templates: RoomTemplatesStandards,
    *,
    room_id: str | None = None,
    tier2_fallback: RoomClassifierFallback | None = None,
) -> RoomClassificationResult:
    """Classify an architectural room label deterministically (Tier-1) with optional Tier-2 hook."""
    cleaned = clean_room_label(raw_label)
    alias_lookup, sorted_aliases = _get_alias_index(room_templates)
    segments = _extract_candidate_segments(cleaned)

    # 0. Exact-only architectural stair directional arrows ('UP', 'DN', 'UP/DN', 'ΑΝ', 'ΚΑΤ')
    if segments and segments[0] in _EXACT_STAIR_DIRECTION_SIGNS:
        return RoomClassificationResult(
            raw_label=raw_label,
            cleaned_label=cleaned,
            normalized_type=RoomType.STAIRWELL,
            confidence=0.95,
            matched_alias=segments[0],
            method="tier1_exact",
        )

    # 1. Exact segment match (prefer longest matching alias across segments so
    #    'master bedroom' / 'κυριο υπνοδωματιο' beats generic 'bedroom')
    exact_matches: list[tuple[int, str, RoomType]] = []
    for seg in segments:
        if seg in alias_lookup:
            exact_matches.append((len(seg), seg, alias_lookup[seg]))
    if exact_matches:
        matched_types = {rt for _, _, rt in exact_matches}
        if RoomType.KITCHEN in matched_types and RoomType.LIVING_ROOM in matched_types:
            return RoomClassificationResult(
                raw_label=raw_label,
                cleaned_label=cleaned,
                normalized_type=RoomType.KITCHEN_LIVING,
                confidence=1.0,
                matched_alias="kitchen+living",
                method="tier1_exact",
            )
        _habitable_primary = {
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN,
            RoomType.KITCHEN_LIVING,
            RoomType.BEDROOM,
            RoomType.MASTER_BEDROOM,
        }
        if RoomType.CORRIDOR in matched_types and (matched_types & _habitable_primary):
            exact_matches = [item for item in exact_matches if item[2] != RoomType.CORRIDOR]
        exact_matches.sort(key=lambda item: item[0], reverse=True)
        _, alias, rtype = exact_matches[0]
        return RoomClassificationResult(
            raw_label=raw_label,
            cleaned_label=cleaned,
            normalized_type=rtype,
            confidence=1.0,
            matched_alias=alias,
            method="tier1_exact",
        )

    # 2. Word-boundary substring match sorted longest alias first (CJK matches without spaces)
    for seg in segments:
        for alias, rtype, is_cjk in sorted_aliases:
            if alias in seg and (is_cjk or _boundary_pattern(alias).search(seg)):
                return RoomClassificationResult(
                    raw_label=raw_label,
                    cleaned_label=cleaned,
                    normalized_type=rtype,
                    confidence=0.90,
                    matched_alias=alias,
                    method="tier1_substring",
                )

    # 3. Optional Tier-2 fallback hook (never invoked unless explicitly provided)
    if tier2_fallback is not None:
        fallback_type = tier2_fallback(cleaned)
        if fallback_type is not None:
            flag = ReviewFlag(
                code="ROOM_CLASSIFIED_VIA_TIER2",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Room {room_id or '?'} label '{cleaned}' resolved to "
                    f"'{fallback_type.value}' via Tier-2 fallback; verify assignment."
                ),
            )
            return RoomClassificationResult(
                raw_label=raw_label,
                cleaned_label=cleaned,
                normalized_type=fallback_type,
                confidence=0.75,
                matched_alias=None,
                method="tier2_fallback",
                flag=flag,
            )

    # 4. Safe conservative default (Storage: lighting only, no A/C or heavy appliances)
    warn_flag = ReviewFlag(
        code="AMBIGUOUS_ROOM_LABEL",
        severity=ReviewSeverity.WARNING,
        category="geometry",
        message=(
            f"Room {room_id or '?'} label '{cleaned or raw_label}' did not match any EN/EL "
            "template alias; defaulted conservatively to 'storage'. ETEK Engineer review required."
        ),
    )
    return RoomClassificationResult(
        raw_label=raw_label,
        cleaned_label=cleaned,
        normalized_type=RoomType.STORAGE,
        confidence=0.0,
        matched_alias=None,
        method="unclassified_default",
        flag=warn_flag,
    )
