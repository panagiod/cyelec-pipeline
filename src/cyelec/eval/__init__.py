"""Real-world architectural workflow testing & engineer reference-plan evaluation engine."""

from cyelec.eval.evaluator import (
    CategoryComparison,
    EvaluationReport,
    ReferenceCircuitSpec,
    ReferenceElectricalPlan,
    evaluate_against_reference,
    export_evaluation_reports,
    load_reference_plan,
    render_evaluation_html,
    render_evaluation_md,
)
from cyelec.eval.plan_fidelity import (
    ArchitecturalFidelityReport,
    ElectricalCompletenessReport,
    PlanFidelityReport,
    evaluate_plan_fidelity,
)

__all__ = [
    "ArchitecturalFidelityReport",
    "CategoryComparison",
    "ElectricalCompletenessReport",
    "EvaluationReport",
    "PlanFidelityReport",
    "ReferenceCircuitSpec",
    "ReferenceElectricalPlan",
    "evaluate_against_reference",
    "evaluate_plan_fidelity",
    "export_evaluation_reports",
    "load_reference_plan",
    "render_evaluation_html",
    "render_evaluation_md",
]
