"""Optional native Rust (`cyelec_core`) acceleration loader with pure-Python fallback.

Set ``CYELEC_DISABLE_RUST=1`` to force pure-Python fallbacks for differential testing.
"""

from __future__ import annotations

import importlib
import os
from typing import Any

_MODULE_CACHE: dict[str, Any] = {}


def is_rust_disabled() -> bool:
    """Return True when the operator or test harness explicitly disables native Rust kernels."""
    return os.environ.get("CYELEC_DISABLE_RUST", "").strip().lower() in ("1", "true", "yes")


def _load_core() -> Any:
    if is_rust_disabled():
        return None
    if "core" not in _MODULE_CACHE:
        try:
            _MODULE_CACHE["core"] = importlib.import_module("cyelec_core")
        except ImportError:
            _MODULE_CACHE["core"] = None
    return _MODULE_CACHE["core"]


def is_rust_available() -> bool:
    """Return True if the compiled ``cyelec_core`` PyO3 extension is importable and enabled."""
    return _load_core() is not None


def get_geom() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "geom", None)


def get_routing() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "routing", None)


def get_balancer() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "balancer", None)


def get_dxf_stream() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "dxf_stream", None)


def get_pdf() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "pdf", None)


def get_xlsx() -> Any:
    core = _load_core()
    return None if core is None else getattr(core, "xlsx", None)
