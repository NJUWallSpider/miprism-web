from decimal import Decimal

from fixtures import public_snapshots
from miprism.protocol.models import Number, SpecialNumber

from miprism_web.assessment import assess


def test_gap_boundaries():
    _, snapshot = public_snapshots()
    baseline = next(item for item in snapshot.runs if item.result is not None)

    def gap(primal, dual, sense="minimize"):
        result = baseline.result.model_copy(update={
            "has_incumbent": True,
            "primal_bound": Number(kind="finite", value=primal),
            "dual_bound": Number(kind="finite", value=dual),
        })
        model = baseline.model_observation.model_copy(update={"objective_sense": sense})
        return assess(baseline.model_copy(update={"result": result, "model_observation": model}))

    assert gap(0, 0)["gap"] == {"kind": "finite", "value": 0.0}
    assert gap(0, -1)["gap"]["kind"] == "pos_inf"
    assert gap(1, 2)["flags"] == ["crossed_bounds"]
    assert gap(1, 2, "maximize")["gap"]["value"] == 1.0
    assert gap(1.7e308, -1.7e308)["absolute_gap"]["kind"] == "pos_inf"
    assert gap(1.7e308, -1.7e308)["gap"]["value"] == 2.0

    result = baseline.result.model_copy(update={
        "primal_bound": Number(kind="finite", value=1.0),
        "dual_bound": Number(kind="finite", value=0.99),
    })
    run = baseline.model_copy(update={"result": result})
    assert assess(run)["reported_target_met"] is False
    assert assess(run, absolute_target=Decimal("0.02"))["reported_target_met"] is True
    missing = baseline.result.model_copy(update={"primal_bound": SpecialNumber(kind="unknown")})
    assert assess(baseline.model_copy(update={"result": missing}))["reported_target_met"] is None
    assert assess(snapshot.runs[0])["reported_target_met"] is None
