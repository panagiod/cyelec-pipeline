"""Root pytest fixtures isolating local DB, sheet cache, and staged uploads per worker."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

_STATE: dict[str, Any] = {"tmp_dir": None}
_PREVIOUS_ENV: dict[str, str | None] = {}


def pytest_configure(config: Any) -> None:
    """Isolate runtime DB/cache paths before test modules import the singleton FastAPI app."""
    del config
    tmp_dir = tempfile.TemporaryDirectory(prefix="cyelec_pytest_")
    _STATE["tmp_dir"] = tmp_dir
    root = Path(tmp_dir.name)
    defaults = {
        "CYELEC_DB_PATH": str(root / "workspace.db"),
        "CYELEC_SHEET_CACHE_DIR": str(root / "sheet_cache"),
        "CYELEC_UPLOAD_STAGE_DIR": str(root / "staged_uploads"),
    }
    for key, val in defaults.items():
        _PREVIOUS_ENV[key] = os.environ.get(key)
        if not _PREVIOUS_ENV[key]:
            os.environ[key] = val


def pytest_unconfigure(config: Any) -> None:
    """Restore original environment and clean up the worker-scoped runtime directory."""
    del config
    for key, old in _PREVIOUS_ENV.items():
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old
    _PREVIOUS_ENV.clear()
    tmp_dir = _STATE.pop("tmp_dir", None)
    if tmp_dir is not None:
        tmp_dir.cleanup()
