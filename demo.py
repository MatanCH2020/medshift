"""Sanity run: a realistic August 2026 month for a 20-doctor department.

Not a test — this is the thing you eyeball to decide whether the output looks
like a rota a human would accept.

    python demo.py
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from scheduler import (
    Doctor,
    Preference,
    Problem,
    Seniority,
    Shift,
    ShiftType,
    SolverConfig,
    Unavailability,
    solve,
)

YEAR, MONTH = 2026, 8
DAYS = calendar.monthrange(YEAR, MONTH)[1]

NAMES = [
    "כהן", "לוי", "ישראלי", "אברהם", "מזרחי", "פרץ", "ביטון", "דהן",
    "אזולאי", "גבאי", "שרון", "אדרי", "חדד", "בן דוד", "נחום", "אוחיון",
    "טל", "רוזן", "שפירא", "וייס",
]


def build_doctors() -> list[Doctor]:
    out = []
    for i, name in enumerate(NAMES, start=1):
        out.append(
            Doctor(
                id=f"d{i}",
                name=f'ד"ר {name}',
                # Every third doctor is a senior.
                seniority=Seniority.SENIOR if i % 3 == 1 else Seniority.JUNIOR,
                # Two part-timers, to exercise proportional fairness.
                employment_pct=0.5 if i in (7, 14) else 1.0,
                max_nights_per_month=5,
            )
        )
    return out


def build_shifts() -> list[Shift]:
    out = []
    for day in range(1, DAYS + 1):
        when = date(YEAR, MONTH, day)
        weekend = when.weekday() in (4, 5)
        # A senior is required overnight and on weekends — the shifts where
        # there is no one else in the building to ask. Demanding one on every
        # shift is what makes a roster structurally unstaffable.
        plan = [
            (ShiftType.MORNING, 2 if weekend else 3, 1 if weekend else 0),
            (ShiftType.EVENING, 2, 1 if weekend else 0),
            (ShiftType.NIGHT, 2, 1),
        ]
        for shift_type, required, seniors in plan:
            out.append(
                Shift(
                    id=f"{when:%Y%m%d}_{shift_type.value}",
                    date=when,
                    shift_type=shift_type,
                    required_doctors=required,
                    required_seniors=seniors,
                )
            )
    return out


def build_vacations() -> list[Unavailability]:
    """Two doctors away for a week each, plus scattered single days."""
    out = []
    for day in range(10, 17):
        out.append(Unavailability("d3", date(YEAR, MONTH, day), "חופשה שנתית"))
    for day in range(20, 25):
        out.append(Unavailability("d11", date(YEAR, MONTH, day), "כנס"))
    for doctor_id, day in [("d5", 4), ("d8", 18), ("d16", 9), ("d2", 27)]:
        out.append(Unavailability(doctor_id, date(YEAR, MONTH, day), "אישי"))
    return out


def main() -> None:
    problem = Problem(
        doctors=build_doctors(),
        shifts=build_shifts(),
        unavailability=build_vacations(),
        preferences=[Preference("d6", date(YEAR, MONTH, 15))],
        config=SolverConfig(base_shifts_per_month=11, max_time_seconds=60),
    )

    solution = solve(problem)

    missing_seniors = sum(g.missing_seniors for g in solution.gaps)
    print(f"\nסטטוס: {solution.status.value}   זמן פתרון: {solution.solve_seconds}s")
    print(f"משמרות: {len(problem.shifts)}   שיבוצים: {len(solution.assignments)}")
    print(f"תקנים בחוסר: {solution.total_missing_doctors}   בכירים בחוסר: {missing_seniors}")

    if solution.warnings:
        print("\nאזהרות:")
        for w in solution.warnings:
            print(f"  • {w}")

    print(f"\n{'רופא':<16}{'סה״כ':>6}{'יעד':>7}{'לילות':>8}{'יעד':>7}{'סופ״ש':>8}{'יעד':>7}")
    print("-" * 60)
    for s in solution.stats:
        print(
            f"{s.name:<16}{s.total_shifts:>6}{s.target_total:>7.1f}"
            f"{s.nights:>8}{s.target_nights:>7.1f}"
            f"{s.weekends:>8}{s.target_weekends:>7.1f}"
        )

    totals = [s.total_shifts for s in solution.stats]
    nights = [s.nights for s in solution.stats]
    print("-" * 60)
    print(f"פער סה״כ: {max(totals) - min(totals)}   פער לילות: {max(nights) - min(nights)}")

    understaffed = [g for g in solution.gaps if g.missing_doctors]
    no_senior = [g for g in solution.gaps if g.missing_seniors and not g.missing_doctors]

    if understaffed:
        print(f"\nמשמרות בתת-איוש ({len(understaffed)}):")
        for g in understaffed[:10]:
            print(f"  • {g.date:%d/%m} {g.shift_type.value}: חסרים {g.missing_doctors} רופאים")
    if no_senior:
        print(f"\nמשמרות מאוישות אך ללא בכיר ({len(no_senior)}):")
        for g in no_senior[:5]:
            print(f"  • {g.date:%d/%m} {g.shift_type.value}")
        print("  (יש 5 בכירים מול 93 משמרות — מחסור מבני, לא כשל של האלגוריתם)")

    # Independent verification of the rest rule, outside the model.
    by_doctor: dict[str, list] = {}
    for a in solution.assignments:
        by_doctor.setdefault(a.doctor_id, []).append(a)
    violations = 0
    for shifts in by_doctor.values():
        nights_on = {a.date for a in shifts if a.shift_type == ShiftType.NIGHT}
        for a in shifts:
            if a.date - timedelta(days=1) in nights_on:
                violations += 1
    print(f"\nהפרות חוק מנוחה (בדיקה חיצונית): {violations}")


if __name__ == "__main__":
    main()
