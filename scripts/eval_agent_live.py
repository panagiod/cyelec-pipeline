#!/usr/bin/env python3
"""Live EU Vertex AI / Gemini CLI Benchmark for CyElec Hybrid Neuro-Symbolic Plan-to-CAD Agent.

Usage:
  CYELEC_AGENT_INGEST=force CYELEC_GCP_PROJECT=<project> python3 scripts/eval_agent_live.py \\
      --plans path/to/plan1.pdf path/to/plan2.dxf --out-dir /tmp/cyelec_agent_eval

  Or with a local developer API key:
  CYELEC_AGENT_INGEST=force GEMINI_API_KEY=<key> python3 scripts/eval_agent_live.py \\
      --plans path/to/folder/ --out-dir /tmp/cyelec_agent_eval
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from cyelec.ingest.agent import (
    AgentIngestConfig,
    is_agent_ingest_available,
    load_agent_config_from_env,
    reconstruct_plan_agentic,
)
from cyelec.pipeline import run_phase2_pipeline

_SUPPORTED = {".pdf", ".dxf", ".dwg", ".png", ".jpg", ".jpeg", ".webp"}


def _collect_inputs(raw_paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in raw_paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in _SUPPORTED:
                    files.append(child)
        elif p.is_file():
            files.append(p)
        else:
            print(f"[WARN] Skipping missing path: {p}", file=sys.stderr)
    return files


def _save_data_url(data_url: str, target: Path) -> None:
    if "," not in data_url:
        return
    _, b64 = data_url.split(",", 1)
    target.write_bytes(base64.b64decode(b64))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Live benchmark runner for CyElec Hybrid Neuro-Symbolic Plan-to-CAD Agent."
    )
    parser.add_argument(
        "--plans",
        nargs="+",
        required=True,
        help="One or more PDF/DXF/DWG/PNG/JPG files or directories.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("/tmp/cyelec_agent_live_eval"),
        help="Output directory for clean DXFs, overlay JPGs, and JSON summary.",
    )
    parser.add_argument("--model", default="", help="Optional primary Gemini model override.")
    parser.add_argument(
        "--escalation-model",
        default="",
        help="Optional escalation Gemini model override.",
    )
    parser.add_argument("--max-critic-rounds", type=int, default=2)
    args = parser.parse_args()

    base_cfg = load_agent_config_from_env()
    updates: dict[str, object] = {"mode": "force", "max_critic_rounds": args.max_critic_rounds}
    if args.model:
        updates["triage_model"] = args.model
        updates["extract_model"] = args.model
        updates["critic_model"] = args.model
    if args.escalation_model:
        updates["escalation_model"] = args.escalation_model
    cfg: AgentIngestConfig = base_cfg.model_copy(update=updates)

    if not is_agent_ingest_available(config=cfg):
        print(
            "ERROR: Agentic plan ingest is not configured.\n"
            "Install `pip install '.[agent]'` and set CYELEC_GCP_PROJECT (Vertex AI ADC) "
            "or GEMINI_API_KEY.",
            file=sys.stderr,
        )
        return 2

    inputs = _collect_inputs(args.plans)
    if not inputs:
        print("ERROR: No supported plan files found.", file=sys.stderr)
        return 2

    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary_rows: list[dict[str, object]] = []
    header = (
        f"{'Plan':<28} {'Flrs':>4} {'Rooms':>5} {'Area m2':>8} "
        f"{'Fixt':>4} {'Align%':>6} {'Ckts':>5} {'USD':>8} {'Time s':>7}"
    )
    print(header)
    print("-" * len(header))

    for plan_path in inputs:
        res = reconstruct_plan_agentic(plan_path, config=cfg)
        p2 = run_phase2_pipeline(res.building)
        plan_out = args.out_dir / plan_path.stem
        plan_out.mkdir(parents=True, exist_ok=True)
        (plan_out / res.recreated_dxf_filename).write_text(res.recreated_dxf_text, encoding="utf-8")
        for ov in res.overlays:
            _save_data_url(ov.overlay_data_url, plan_out / f"{ov.floor}_overlay.jpg")
            if ov.clean_cad_data_url:
                _save_data_url(ov.clean_cad_data_url, plan_out / f"{ov.floor}_clean_cad.jpg")

        fixtures = sum(len(r.fixtures) for r in res.building.rooms)
        row: dict[str, object] = {
            "plan": plan_path.name,
            "floors": len(res.overlays),
            "rooms": len(res.building.rooms),
            "area_m2": res.building.total_floor_area_m2,
            "fixtures": fixtures,
            "wall_alignment_pct": res.provenance.mean_wall_alignment_pct,
            "circuits": len(p2.design.circuits),
            "devices": len(p2.spatial.devices),
            "escalated": res.provenance.escalated,
            "est_cost_usd": res.provenance.est_cost_usd,
            "elapsed_ms": res.provenance.elapsed_ms,
        }
        summary_rows.append(row)
        print(
            f"{plan_path.name[:28]:<28} {len(res.overlays):>4} {len(res.building.rooms):>5} "
            f"{res.building.total_floor_area_m2:>8.1f} {fixtures:>4} "
            f"{res.provenance.mean_wall_alignment_pct:>6.1f} {len(p2.design.circuits):>5} "
            f"${res.provenance.est_cost_usd:>7.4f} {res.provenance.elapsed_ms / 1000.0:>7.1f}"
        )

    report_path = args.out_dir / "eval_summary.json"
    report_path.write_text(json.dumps(summary_rows, indent=2), encoding="utf-8")
    print(f"\nSaved live evaluation report and overlays to: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
