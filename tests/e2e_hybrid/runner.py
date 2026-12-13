#!/usr/bin/env python3
"""Sequential 4-tier runner CLI for `tests/e2e_hybrid/`."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SUITE_ROOT: Path = Path(__file__).resolve().parent
REPO_ROOT: Path = SUITE_ROOT.parents[1]

TIER_DIRS: dict[str, tuple[str, Path]] = {
    "1": ("Tier 1 — Happy-Path Feature", SUITE_ROOT / "tier1_feature"),
    "2": ("Tier 2 — Boundary & Negative", SUITE_ROOT / "tier2_boundary"),
    "3": ("Tier 3 — Pairwise Integration", SUITE_ROOT / "tier3_pairwise"),
    "4": ("Tier 4 — Application Scenarios", SUITE_ROOT / "tier4_scenarios"),
}

_SELECTED_OF_RE = re.compile(r"(\d+)/(\d+)\s+tests?\s+collected")
_COLLECTED_RE = re.compile(r"(\d+)\s+tests?\s+collected")


def _count_collected(tier_path: Path, *, smoke: bool = False) -> tuple[int, int]:
    """Run pytest --collect-only on `tier_path` and return (exit_code, selected_count)."""
    if not tier_path.is_dir():
        return 0, 0
    test_files = list(tier_path.glob("test_*.py"))
    if not test_files:
        return 0, 0

    cmd = [sys.executable, "-m", "pytest", str(tier_path), "--collect-only", "-q"]
    if smoke:
        cmd.extend(["-m", "baseline_smoke"])
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    output = f"{proc.stdout}\n{proc.stderr}"
    sel_match = _SELECTED_OF_RE.search(output)
    if sel_match:
        return proc.returncode, int(sel_match.group(1))
    match = _COLLECTED_RE.search(output)
    if match:
        return proc.returncode, int(match.group(1))
    node_count = sum(1 for line in proc.stdout.splitlines() if "::test_" in line)
    return proc.returncode, node_count


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the opaque-box Hybrid Rust E2E suite sequentially by tier."
    )
    parser.add_argument(
        "--tier",
        choices=("1", "2", "3", "4", "all"),
        default="all",
        help="Tier to execute (default: all, run strictly sequentially 1 -> 2 -> 3 -> 4).",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Filter execution/collection to `-m baseline_smoke`.",
    )
    parser.add_argument(
        "--collect-summary",
        action="store_true",
        help="Collect and print per-tier test counts without executing tests.",
    )
    parser.add_argument(
        "--pytest-args",
        nargs=argparse.REMAINDER,
        default=[],
        help="Additional arguments forwarded verbatim to pytest.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    selected_keys = ["1", "2", "3", "4"] if args.tier == "all" else [args.tier]

    if args.collect_summary:
        total = 0
        exit_status = 0
        for key in selected_keys:
            label, path = TIER_DIRS[key]
            exists = path.is_dir() and any(path.glob("test_*.py"))
            if not exists:
                print(f"[{key}] {label}: 0 collected (directory absent or empty)")
                continue
            rc, count = _count_collected(path, smoke=args.smoke)
            total += count
            status = "OK" if rc in (0, 5) else f"ERR(rc={rc})"
            print(f"[{key}] {label}: {count} collected [{status}]")
            if rc not in (0, 5):
                exit_status = rc
        print(f"TOTAL collected: {total}")
        return exit_status

    summary: list[tuple[str, str, int, int]] = []
    overall_rc = 0
    for key in selected_keys:
        label, path = TIER_DIRS[key]
        if not path.is_dir() or not any(path.glob("test_*.py")):
            print(f"=== Skipping [{key}] {label}: no test files in {path} ===")
            summary.append((key, label, 0, 0))
            continue

        collect_rc, collected = _count_collected(path, smoke=args.smoke)
        if args.smoke and collect_rc in (0, 5) and collected == 0:
            print(f"=== Skipping [{key}] {label} (0 baseline_smoke tests) ===", flush=True)
            summary.append((key, label, 0, 0))
            continue

        cmd = [sys.executable, "-m", "pytest", str(path)]
        if args.smoke:
            cmd.extend(["-m", "baseline_smoke"])
        if args.pytest_args:
            cmd.extend(args.pytest_args)

        print(f"=== Running [{key}] {label} ({collected} collected) ===", flush=True)
        proc = subprocess.run(cmd, cwd=REPO_ROOT, check=False)
        rc = proc.returncode
        summary.append((key, label, collected, rc))
        if rc != 0:
            overall_rc = rc

    print("\n--- E2E Hybrid Tier Summary ---")
    for key, label, collected, rc in summary:
        print(f"  Tier {key} ({label}): collected={collected}, exit_code={rc}")
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
