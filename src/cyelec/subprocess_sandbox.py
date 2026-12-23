"""Least-privilege subprocess environment sanitization and OS resource limits.

Ensures untrusted native parsers (`dwg2dxf`, `tesseract`, `qelectrotech`) never inherit
production secrets (`CYELEC_JWT_SECRET`, `STRIPE_SECRET_KEY`, `CYELEC_ADMIN_KEY`, etc.)
and cannot exhaust Cloud Run container RAM, CPU, disk, or file descriptors.
"""

from __future__ import annotations

import os
from collections.abc import Callable

_ALLOWED_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "TESSDATA_PREFIX",
        "LD_LIBRARY_PATH",
        "XDG_RUNTIME_DIR",
        "FONTCONFIG_PATH",
        "FONTCONFIG_FILE",
    }
)


def sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment allowlist stripped of all API/JWT/Stripe/GCP secrets."""
    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if "PATH" not in env:
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    if extra:
        env.update(extra)
    return env


def make_rlimit_preexec(
    *,
    max_as_mb: int = 512,
    max_cpu_s: int = 45,
    max_fsize_mb: int = 100,
    max_nofile: int = 128,
) -> Callable[[], None] | None:
    """Build a POSIX ``preexec_fn`` enforcing RLIMIT_AS/CPU/FSIZE/NOFILE on child processes.

    Returns ``None`` on platforms without ``resource`` (e.g. Windows). Each limit clamps
    safely against the current hard limit so unprivileged containers never fail with EPERM.
    """
    try:
        import resource
    except ImportError:
        return None

    def _apply() -> None:
        caps: tuple[tuple[int, int], ...] = (
            (resource.RLIMIT_AS, max(64, max_as_mb) * 1024 * 1024),
            (resource.RLIMIT_CPU, max(5, max_cpu_s)),
            (resource.RLIMIT_FSIZE, max(10, max_fsize_mb) * 1024 * 1024),
            (resource.RLIMIT_NOFILE, max(32, max_nofile)),
        )
        for res_id, limit in caps:
            try:
                _soft, hard = resource.getrlimit(res_id)
                eff = limit if hard == resource.RLIM_INFINITY else min(limit, hard)
                resource.setrlimit(res_id, (eff, eff))
            except (OSError, ValueError):
                continue

    return _apply
