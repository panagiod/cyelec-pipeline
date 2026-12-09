"""Shared lightweight SVG escaping and Phase-2 result unwrapping utilities for renderers."""

from __future__ import annotations

import html
import re

from cyelec.models.electrical import ElectricalDesignResult
from cyelec.models.spatial import Phase2DesignResult

_SVG_OPEN_TAG_RE = re.compile(
    r"^(?P<lead>\s*<(?:polygon|rect|line|path|circle|text|g|polyline)\b(?P<body>[^>]*?))(?P<close>\s*/?>)"
)


def esc(val: object) -> str:
    """XML/SVG-escape any value with double quotes escaped for safe attribute interpolation."""
    return html.escape(str(val), quote=True)


def unwrap_design(result: Phase2DesignResult | ElectricalDesignResult) -> ElectricalDesignResult:
    """Extract the underlying ElectricalDesignResult from either a Phase-1 or Phase-2 payload."""
    return result.design if isinstance(result, Phase2DesignResult) else result


def tag_svg_lines(parts: list[str], start_idx: int, attrs: dict[str, str]) -> None:
    """Inject semantic `data-*` attributes onto SVG elements in `parts[start_idx:]`.

    Inserts attributes immediately before the opening tag's `>` or `/>`, preserving
    `<rect class="txt-mask" .../>` and `<text ...>...</text>` hoisting compatibility.
    """
    clean_items = [(k, f' {k}="{esc(v)}"', f"{k}=") for k, v in attrs.items() if v]
    if not clean_items or start_idx >= len(parts):
        return
    match = _SVG_OPEN_TAG_RE.match
    for i in range(start_idx, len(parts)):
        chunk = parts[i]
        if "<" not in chunk[:64]:
            continue
        m = match(chunk)
        if not m:
            continue
        body = m.group("body")
        to_add = "".join(frag for _k, frag, probe in clean_items if probe not in body)
        if not to_add:
            continue
        parts[i] = f"{m.group('lead')}{to_add}{m.group('close')}{chunk[m.end() :]}"
