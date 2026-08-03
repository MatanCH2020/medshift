"""Each hard constraint gets a case proving it is enforced and a case proving
a violation is actually blocked."""

from __future__ import annotations

from datetime import timedelta

from scheduler.domain import (
    LockedAssignment,
    Preference,
    Problem,
    Seniority,
    ShiftType,
    SolverConfig,
    Unavailability,
)
from scheduler.solver import solve

from .helpers import d, daily, doctor, doctors, longest_run, shift, worked_dates


def test_full_staffing_when_supply_is_sufficient():
    p = Problem(doctors=doctors(4), shifts=daily([1, 2, 3], required=2))
    sol = solve(p)

    assert sol.ok
    assert sol.gaps == []
    assert len(sol.assignments) == 6


def test_unavailability_is_respected():
    """Regression — bug #2. The prototype compared a plain string against a
    Firestore DocumentReference, so the match never fired and vacations were
    silently ignored: a doctor could be scheduled while abroad."""
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1)],
        unavailability=[Unavailability("d1", d(1), "חופשה")],
    )
    sol = solve(p)

    assert sol.ok
    assert sol.assignments == []
    assert sol.total_missing_doctors == 1


def test_unavailable_doctor_is_skipped_in_favour_of_an_available_one():
    p = Problem(
        doctors=doctors(2),
        shifts=[shift(1)],
        unavailability=[Unavailability("d1", d(1))],
    )
    sol = solve(p)

    assert [a.doctor_id for a in sol.assignments] == ["d2"]
    assert sol.gaps == []


def test_at_most_one_shift_per_day():
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.MORNING), shift(1, ShiftType.EVENING)],
    )
    sol = solve(p)

    assert len(sol.assignments) == 1
    assert sol.total_missing_doctors == 1


def test_no_morning_after_a_night():
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(2, ShiftType.MORNING)],
    )
    sol = solve(p)

    assert len(sol.assignments) == 1
    assert sol.total_missing_doctors == 1


def test_rest_rule_does_not_apply_across_a_day_with_no_shifts():
    """Regression — bug #4. The prototype walked adjacent entries of a sorted
    list of dates, so a day without shifts made it treat the 3rd and the 1st as
    consecutive and forbid a perfectly legal pairing."""
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(3, ShiftType.MORNING)],
    )
    sol = solve(p)

    assert sol.gaps == []
    assert len(sol.assignments) == 2


def test_consecutive_nights_are_blocked_by_default():
    """The prototype only forbade night -> morning, leaving night -> evening
    and back-to-back nights wide open."""
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(2, ShiftType.NIGHT)],
    )
    sol = solve(p)

    assert len(sol.assignments) == 1


def test_no_evening_after_a_night():
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(2, ShiftType.EVENING)],
    )
    sol = solve(p)

    assert len(sol.assignments) == 1


def test_consecutive_nights_can_be_allowed_by_configuration():
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1, ShiftType.NIGHT), shift(2, ShiftType.NIGHT)],
        config=SolverConfig(forbid_consecutive_nights=False),
    )
    sol = solve(p)

    assert len(sol.assignments) == 2


def test_quota_scales_with_employment_percentage():
    p = Problem(
        doctors=[doctor(1, pct=0.5)],
        shifts=daily(list(range(1, 11))),
        config=SolverConfig(base_shifts_per_month=8),
    )
    sol = solve(p)

    assert len(sol.assignments) == 4  # round(8 * 0.5)
    assert sol.total_missing_doctors == 6


def test_max_nights_per_month_is_enforced():
    """Regression — bug #7. `max_night_shifts_per_month` existed in the schema
    and was never referenced by the solver."""
    p = Problem(
        doctors=[doctor(1, max_nights=2)],
        shifts=daily([1, 3, 5, 7, 9], ShiftType.NIGHT),
    )
    sol = solve(p)

    assert len(sol.assignments) == 2
    assert sol.total_missing_doctors == 3


def test_senior_coverage_is_enforced():
    """A rule every real rota has and the original spec omitted entirely."""
    p = Problem(
        doctors=[
            doctor(1, seniority=Seniority.SENIOR),
            doctor(2),
            doctor(3),
        ],
        shifts=[shift(1, required=2, seniors=1)],
    )
    sol = solve(p)

    assert sol.gaps == []
    assert "d1" in [a.doctor_id for a in sol.assignments]


def test_senior_shortage_is_reported_when_no_senior_exists():
    p = Problem(doctors=doctors(2), shifts=[shift(1, required=2, seniors=1)])
    sol = solve(p)

    assert sol.ok
    assert len(sol.assignments) == 2
    assert sol.gaps[0].missing_seniors == 1


def test_max_consecutive_days():
    p = Problem(
        doctors=[doctor(1)],
        shifts=daily([1, 2, 3, 4, 5]),
        config=SolverConfig(max_consecutive_days=2),
    )
    sol = solve(p)

    assert longest_run(worked_dates(sol, "d1")) <= 2


def test_locked_assignments_survive_a_rerun():
    """Regression — bug #9. Nothing pinned already-confirmed shifts, so
    re-running mid-month silently overwrote doctors' approved assignments."""
    p = Problem(
        doctors=doctors(3),
        shifts=daily([1, 2, 3]),
        locked=[LockedAssignment("s1_morning", "d3")],
    )
    sol = solve(p)

    pinned = [a for a in sol.assignments if a.shift_id == "s1_morning"]
    assert [a.doctor_id for a in pinned] == ["d3"]
    assert pinned[0].by_algorithm is False


def test_lock_overrides_unavailability_but_warns():
    p = Problem(
        doctors=doctors(2),
        shifts=[shift(1)],
        unavailability=[Unavailability("d1", d(1))],
        locked=[LockedAssignment("s1_morning", "d1")],
    )
    sol = solve(p)

    assert [a.doctor_id for a in sol.assignments] == ["d1"]
    assert any("אי-זמינות" in w for w in sol.warnings)


def test_inactive_doctors_are_never_scheduled():
    p = Problem(doctors=[doctor(1, active=False), doctor(2)], shifts=[shift(1)])
    sol = solve(p)

    assert [a.doctor_id for a in sol.assignments] == ["d2"]


def test_standing_rule_blocks_a_shift_type():
    """A rule like "never nights" targets a shift type, which a date-based
    unavailability cannot express at all."""
    nights = daily([1, 3, 5], ShiftType.NIGHT)
    p = Problem(
        doctors=doctors(2),
        shifts=nights,
        blocked={("d1", s.id) for s in nights},
    )
    sol = solve(p)

    assert sol.ok
    assert all(a.doctor_id != "d1" for a in sol.assignments)


def test_discouraged_pairs_are_avoided_when_the_roster_allows():
    nights = daily([1, 3], ShiftType.NIGHT)
    p = Problem(doctors=doctors(3), shifts=nights,
                discouraged={("d1", s.id) for s in nights})
    sol = solve(p)

    assert sol.ok
    assert all(a.doctor_id != "d1" for a in sol.assignments)


def test_a_soft_rule_does_not_outweigh_equal_night_sharing():
    """Two doctors and two nights: honouring the preference would hand both
    nights to one of them. Fairness is weighted above preference on purpose,
    so the split wins — a soft rule is a wish, not a veto."""
    nights = daily([1, 3], ShiftType.NIGHT)
    p = Problem(doctors=doctors(2), shifts=nights,
                discouraged={("d1", s.id) for s in nights})
    sol = solve(p)

    per_doctor = {d: 0 for d in ("d1", "d2")}
    for a in sol.assignments:
        per_doctor[a.doctor_id] += 1
    assert per_doctor == {"d1": 1, "d2": 1}


def test_discouraged_doctor_still_covers_a_shift_nobody_else_can():
    nights = daily([1, 3], ShiftType.NIGHT)
    p = Problem(doctors=[doctor(1)], shifts=nights,
                discouraged={("d1", s.id) for s in nights})
    sol = solve(p)

    assert len(sol.assignments) == 2
    assert sol.gaps == []


def test_preferences_are_soft_and_honoured_when_possible():
    p = Problem(
        doctors=doctors(2),
        shifts=[shift(1)],
        preferences=[Preference("d1", d(1))],
    )
    sol = solve(p)

    assert [a.doctor_id for a in sol.assignments] == ["d2"]
    assert sol.unmet_preferences == []


def test_preference_yields_rather_than_leaving_a_shift_empty():
    p = Problem(
        doctors=[doctor(1)],
        shifts=[shift(1)],
        preferences=[Preference("d1", d(1))],
    )
    sol = solve(p)

    assert len(sol.assignments) == 1
    assert len(sol.unmet_preferences) == 1
