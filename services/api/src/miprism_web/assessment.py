import math
from decimal import Decimal, localcontext

from miprism_web.settings import ASSESSMENT

TARGET = "0.0001"


def extended(value: Decimal | None) -> dict:
    if value is None:
        return {"kind": "unknown"}
    real = float(value)
    if math.isinf(real):
        return {"kind": "pos_inf"}
    return {"kind": "finite", "value": real}


def assess(
    run, *, relative_target: Decimal | None = Decimal(TARGET),
    absolute_target: Decimal | None = None,
) -> dict:
    result = run.result
    model = run.model_observation
    sense = model.objective_sense if model else "unknown"
    relative = absolute = None
    flags = []
    if (
        result is not None and result.has_incumbent
        and result.primal_bound.kind == result.dual_bound.kind == "finite"
        and sense in {"minimize", "maximize"}
    ):
        primal = Decimal.from_float(result.primal_bound.value)
        dual = Decimal.from_float(result.dual_bound.value)
        if (sense == "minimize" and dual > primal) or (sense == "maximize" and primal > dual):
            flags.append("crossed_bounds")
        else:
            with localcontext() as context:
                context.prec = 80
                absolute = abs(primal - dual)
                if primal:
                    relative = absolute / abs(primal)
                else:
                    relative = Decimal(0) if not absolute else Decimal("Infinity")
    else:
        flags.append("bounds_unavailable")
    target_met = None
    targets = [(relative, relative_target), (absolute, absolute_target)]
    checks = [value <= threshold for value, threshold in targets if value is not None
              and threshold is not None]
    if run.execution.outcome == "returned" and checks:
        target_met = any(checks)
    research_exclusions = []
    if run.execution.outcome != "returned":
        research_exclusions.append("external_outcome")
    if target_met is not True:
        research_exclusions.append("target_unconfirmed_or_unmet")
    if not run.measurement.wall_time_s:
        research_exclusions.append("wall_time_unavailable")
    return {
        "version": ASSESSMENT,
        "target": {
            "relative": str(relative_target) if relative_target is not None else None,
            "absolute": str(absolute_target) if absolute_target is not None else None,
        },
        "gap": extended(relative),
        "absolute_gap": extended(absolute),
        "reported_target_met": target_met,
        "evidence": result.evidence if result is not None else None,
        "flags": flags,
        "research_exclusions": research_exclusions,
    }
