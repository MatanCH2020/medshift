"""Fairness, determinism, and the promise that the solver never simply fails."""

from __future__ import annotations

from scheduler.domain import Problem, ShiftType, SolverConfig
from scheduler.solver import solve

from .helpers import (
    counts_by_doctor,
    d,
    daily,
    doctor,
    doctors,
    shift,
    weekend_days_of_august,
)


def test_nights_are_spread_evenly():
    """Regression — bug #6. The prototype penalised only working *more* than
    the target, so a doctor with zero nights cost nothing and there was no
    pressure to distribute at all."""
    p = Problem(
        doctors=doctors(4),
        shifts=daily([1, 3, 5, 7, 9, 11, 13, 15], ShiftType.NIGHT),
    )
    sol = solve(p)

    nights = counts_by_doctor(sol, lambda a: a.shift_type == ShiftType.NIGHT)
    assert sol.gaps == []
    assert min(nights.values()) == 2, nights
    assert max(nights.values()) == 2, nights


def test_no_doctor_is_left_with_zero_nights_while_another_is_loaded():
    p = Problem(doctors=doctors(3), shifts=daily([1, 3, 5, 7, 9, 11], ShiftType.NIGHT))
    sol = solve(p)

    nights = counts_by_doctor(sol, lambda a: a.shift_type == ShiftType.NIGHT)
    assert min(nights.values()) > 0, nights
    assert max(nights.values()) - min(nights.values()) <= 1, nights


def test_weekend_shifts_are_spread_evenly():
    """Regression — bug #7 (second half). `is_weekend` was in the schema and
    the spec promised weekend balance; the solver never looked at either."""
    days = weekend_days_of_august()
    p = Problem(doctors=doctors(4), shifts=daily(days))
    sol = solve(p)

    weekends = counts_by_doctor(sol)
    spread = max(weekends.values()) - min(weekends.values())
    assert sol.gaps == []
    assert spread <= 1, weekends


def test_part_time_doctors_get_proportionally_fewer_nights():
    p = Problem(
        doctors=[doctor(1), doctor(2), doctor(3, pct=0.5), doctor(4)],
        shifts=daily([1, 3, 5, 7, 9, 11, 13], ShiftType.NIGHT),
    )
    sol = solve(p)

    nights = counts_by_doctor(sol, lambda a: a.shift_type == ShiftType.NIGHT)
    assert nights["d3"] < max(nights["d1"], nights["d2"], nights["d4"]), nights


def test_load_is_not_dumped_on_a_few_doctors():
    """The ceiling alone never forced spreading; two-sided deviation on total
    shifts is what keeps one doctor from absorbing the month."""
    p = Problem(doctors=doctors(4), shifts=daily(list(range(1, 9))))
    sol = solve(p)

    totals = counts_by_doctor(sol)
    assert max(totals.values()) - min(totals.values()) <= 1, totals


# --------------------------------------------------------------------------
# Robustness
# --------------------------------------------------------------------------


def test_shortage_is_reported_instead_of_failing():
    """Regression — bug #3. The prototype demanded exact staffing, so one
    missing doctor made the whole month INFEASIBLE and it raised a generic
    ValueError instead of returning a usable schedule."""
    p = Problem(doctors=[doctor(1)], shifts=daily([1, 2, 3], required=3))
    sol = solve(p)

    assert sol.ok
    assert len(sol.assignments) == 3
    assert sol.total_missing_doctors == 6
    assert len(sol.gaps) == 3


def test_impossible_month_still_returns_a_partial_schedule():
    p = Problem(
        doctors=doctors(2),
        shifts=daily(list(range(1, 29)), ShiftType.NIGHT, required=2),
    )
    sol = solve(p)

    assert sol.ok
    assert sol.assignments
    assert sol.gaps


def test_no_doctors_yields_gaps_not_a_crash():
    p = Problem(doctors=[], shifts=daily([1, 2]))
    sol = solve(p)

    assert sol.ok
    assert len(sol.gaps) == 2
    assert sol.assignments == []


def test_no_shifts_is_a_valid_empty_schedule():
    sol = solve(Problem(doctors=doctors(3), shifts=[]))

    assert sol.ok
    assert sol.assignments == []


def test_contradictory_locks_release_rather_than_fail():
    from scheduler.domain import LockedAssignment

    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(2, ShiftType.MORNING)],
        locked=[
            LockedAssignment("s1_night", "d1"),
            LockedAssignment("s2_morning", "d1"),
        ],
    )
    sol = solve(p)

    assert sol.ok
    assert any("שוחררו" in w for w in sol.warnings)


def test_identical_input_produces_an_identical_schedule():
    """Regression — bug #10. No seed was set, so a manager re-running the same
    month got a different rota and read it as a bug."""

    def run():
        p = Problem(
            doctors=doctors(6),
            shifts=daily(list(range(1, 15)), ShiftType.NIGHT)
            + daily(list(range(1, 15)), ShiftType.MORNING, required=2),
        )
        return solve(p)

    a, b = run(), run()
    key = lambda s: [(x.shift_id, x.doctor_id) for x in s.assignments]

    assert key(a) == key(b)
    assert a.objective == b.objective


def _pairs(sol):
    return {(a.shift_id, a.doctor_id) for a in sol.assignments}


def test_a_small_input_change_causes_a_small_output_change():
    """Without a stability term the solver rebuilds the month from scratch, so
    adding one vacation day reshuffles almost every doctor — and a rota that
    has already been announced cannot move like that."""
    from scheduler.domain import Unavailability

    build = lambda **kw: Problem(
        doctors=doctors(8),
        shifts=daily(list(range(1, 22)), ShiftType.MORNING, required=2)
        + daily(list(range(1, 22)), ShiftType.NIGHT),
        **kw,
    )

    first = solve(build())
    assert first.ok

    second = solve(
        build(
            unavailability=[Unavailability("d1", d(5)), Unavailability("d1", d(6))],
            previous=_pairs(first),
        )
    )
    assert second.ok

    moved = len(_pairs(first) - _pairs(second))
    assert moved <= 6, f"{moved} assignments moved for a two-day absence"


def test_stability_never_overrides_a_hard_constraint():
    from scheduler.domain import Unavailability

    shifts = daily([1, 2, 3])
    first = solve(Problem(doctors=doctors(3), shifts=shifts))
    blocked = [Unavailability(a.doctor_id, a.date) for a in first.assignments]

    second = solve(
        Problem(doctors=doctors(3), shifts=shifts, unavailability=blocked,
                previous=_pairs(first))
    )
    assert _pairs(first).isdisjoint(_pairs(second))


def test_stats_expose_targets_for_explainability():
    p = Problem(doctors=doctors(4), shifts=daily([1, 3, 5, 7], ShiftType.NIGHT))
    sol = solve(p)

    assert len(sol.stats) == 4
    for s in sol.stats:
        assert s.target_nights == 1.0
        assert s.quota == 8


def test_realistic_month_solves_quickly():
    """30 doctors over a full month of three shift types."""
    days = list(range(1, 29))
    p = Problem(
        doctors=doctors(30),
        shifts=(
            daily(days, ShiftType.MORNING, required=3)
            + daily(days, ShiftType.EVENING, required=2)
            + daily(days, ShiftType.NIGHT, required=2)
        ),
        config=SolverConfig(base_shifts_per_month=8, max_time_seconds=60),
    )
    sol = solve(p)

    assert sol.ok
    assert sol.solve_seconds < 60
