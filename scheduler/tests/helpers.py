"""Small builders so each test reads as a scenario, not as setup code."""

from __future__ import annotations

from datetime import date, timedelta

from scheduler.domain import Doctor, Seniority, Shift, ShiftType

AUG = 2026, 8


def doctor(
    idx: int,
    pct: float = 1.0,
    seniority: Seniority = Seniority.JUNIOR,
    max_nights: int | None = None,
    active: bool = True,
) -> Doctor:
    return Doctor(
        id=f"d{idx}",
        name=f'ד"ר {idx}',
        seniority=seniority,
        employment_pct=pct,
        max_nights_per_month=max_nights,
        is_active=active,
    )


def doctors(n: int, **kw) -> list[Doctor]:
    return [doctor(i, **kw) for i in range(1, n + 1)]


def d(day: int) -> date:
    """A day in the reference month (August 2026)."""
    return date(AUG[0], AUG[1], day)


def shift(
    day: int,
    shift_type: ShiftType = ShiftType.MORNING,
    required: int = 1,
    seniors: int = 0,
    holiday: bool = False,
) -> Shift:
    return Shift(
        id=f"s{day}_{shift_type.value}",
        date=d(day),
        shift_type=shift_type,
        required_doctors=required,
        required_seniors=seniors,
        is_holiday=holiday,
    )


def daily(days: list[int], shift_type=ShiftType.MORNING, required: int = 1) -> list[Shift]:
    return [shift(day, shift_type, required) for day in days]


def weekend_days_of_august() -> list[int]:
    """Fridays and Saturdays in August 2026, derived rather than hard-coded."""
    out = []
    day = date(AUG[0], AUG[1], 1)
    while day.month == AUG[1]:
        if day.weekday() in (4, 5):
            out.append(day.day)
        day += timedelta(days=1)
    return out


def worked_dates(solution, doctor_id: str) -> list[date]:
    return sorted(a.date for a in solution.assignments if a.doctor_id == doctor_id)


def longest_run(dates: list[date]) -> int:
    """Longest streak of consecutive calendar days."""
    if not dates:
        return 0
    best = run = 1
    for prev, cur in zip(dates, dates[1:]):
        run = run + 1 if cur - prev == timedelta(days=1) else 1
        best = max(best, run)
    return best


def counts_by_doctor(solution, predicate=lambda a: True) -> dict[str, int]:
    out = {s.doctor_id: 0 for s in solution.stats}
    for a in solution.assignments:
        if predicate(a):
            out[a.doctor_id] = out.get(a.doctor_id, 0) + 1
    return out
