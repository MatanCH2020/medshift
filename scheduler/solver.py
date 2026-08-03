"""
MedShift — Auto-scheduler core.

`solve(problem) -> Solution` is a pure function: dataclasses in, dataclasses
out, no database and no network. That separation is what makes it possible to
run hundreds of scenarios per second in the test suite.

Design decisions that differ from the original prototype:

* Staffing is enforced with slack variables, so the model is never INFEASIBLE
  just because a shift is short-handed. The manager gets a usable schedule
  plus an explicit list of holes, which is the thing they actually need.
* Fairness penalties are two-sided (`AddAbsEquality`). The prototype only
  penalised working *more* than the target, so a doctor with zero night shifts
  cost nothing and there was no pressure to spread the load at all.
* The rest rule uses real date arithmetic. The prototype compared adjacent
  entries of a sorted list of dates, so any day without shifts made it apply
  the rule between two non-consecutive days.
* Locked assignments are pinned, so re-running mid-month cannot overwrite
  shifts a doctor already approved.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from datetime import date, timedelta

from ortools.sat.python import cp_model

from .domain import (
    Assignment,
    Doctor,
    DoctorStats,
    Gap,
    Preference,
    Problem,
    Seniority,
    ShiftType,
    Solution,
    SolveStatus,
)



def solve(problem: Problem) -> Solution:
    """Build and solve the schedule. Never raises on unsatisfiable input."""
    warnings: list[str] = []
    result = _build_and_solve(problem, honor_locks=True, warnings=warnings)

    if result is None and problem.locked:
        # The only realistic way to be infeasible despite slack everywhere is a
        # contradictory set of locks. Drop them rather than returning nothing.
        warnings.append(
            "לא ניתן היה לכבד את כל השיבוצים הנעולים — הם שוחררו והלוח חושב מחדש."
        )
        result = _build_and_solve(problem, honor_locks=False, warnings=warnings)

    if result is None:
        return Solution(
            status=SolveStatus.FAILED,
            warnings=warnings
            + ["לא נמצא פתרון. בדוק את הגדרות המשמרות ואת רשימת הרופאים."],
        )

    result.warnings = warnings + result.warnings
    return result


# --------------------------------------------------------------------------


def _build_and_solve(
    problem: Problem, honor_locks: bool, warnings: list[str]
) -> Solution | None:
    cfg = problem.config
    doctors = [d for d in problem.doctors if d.is_active]
    shifts = list(problem.shifts)

    if not shifts:
        return Solution(status=SolveStatus.OPTIMAL)

    shift_by_id = {s.id: s for s in shifts}
    doctor_by_id = {d.id: d for d in doctors}

    if not doctors:
        warnings.append("אין רופאים פעילים — כל המשמרות נותרו ללא איוש.")
        return Solution(
            status=SolveStatus.OPTIMAL,
            gaps=[
                Gap(s.id, s.date, s.shift_type, s.required_doctors, s.required_seniors)
                for s in shifts
            ],
        )

    locks = _validate_locks(problem, shift_by_id, doctor_by_id, honor_locks, warnings)
    locked_by_shift: dict[str, set[str]] = defaultdict(set)
    locked_by_doctor: dict[str, set[str]] = defaultdict(set)
    for shift_id, doctor_id in locks:
        locked_by_shift[shift_id].add(doctor_id)
        locked_by_doctor[doctor_id].add(shift_id)

    model = cp_model.CpModel()
    x = {
        (d.id, s.id): model.NewBoolVar(f"x_{d.id}_{s.id}")
        for d in doctors
        for s in shifts
    }

    shifts_by_date: dict[date, list] = defaultdict(list)
    for s in shifts:
        shifts_by_date[s.date].append(s)

    # The variables representing "this doctor works on this day". Returned as a
    # list rather than a summed expression so callers can test for emptiness —
    # comparing a CP-SAT expression to 0 builds a constraint, it does not ask a
    # question.
    def works_terms(doctor_id: str, day: date) -> list:
        return [x[(doctor_id, s.id)] for s in shifts_by_date.get(day, [])]

    # ---- Hard: locked assignments are pinned -----------------------------
    for shift_id, doctor_id in locks:
        model.Add(x[(doctor_id, shift_id)] == 1)

    # ---- Hard: unavailability -------------------------------------------
    blocked = {(u.doctor_id, u.date) for u in problem.unavailability}
    for d in doctors:
        for s in shifts:
            if (d.id, s.date) in blocked and s.id not in locked_by_doctor[d.id]:
                model.Add(x[(d.id, s.id)] == 0)

    for d in doctors:
        for shift_id in locked_by_doctor[d.id]:
            if (d.id, shift_by_id[shift_id].date) in blocked:
                warnings.append(
                    f"{doctor_by_id[d.id].name} נעול למשמרת בתאריך "
                    f"{shift_by_id[shift_id].date:%d/%m/%Y} למרות חסימת אי-זמינות. "
                    "הנעילה גברה — כדאי לבדוק."
                )

    # ---- Hard: standing rules ("never Fridays", "no nights") --------------
    for doctor_id, shift_id in problem.blocked:
        key = (doctor_id, shift_id)
        if key in x and shift_id not in locked_by_doctor[doctor_id]:
            model.Add(x[key] == 0)

    # ---- Hard: staffing, with slack so the model never becomes infeasible -
    shortage = {}
    senior_shortage = {}
    for s in shifts:
        required = max(s.required_doctors, len(locked_by_shift[s.id]))
        if required != s.required_doctors:
            warnings.append(
                f"משמרת {s.date:%d/%m/%Y} ({_type_he(s.shift_type)}): נעולים "
                f"{required} רופאים למרות שהתקן הוא {s.required_doctors}. "
                "התקן הותאם כלפי מעלה."
            )

        shortage[s.id] = model.NewIntVar(0, required, f"short_{s.id}")
        model.Add(sum(x[(d.id, s.id)] for d in doctors) + shortage[s.id] == required)

        req_seniors = min(s.required_seniors, required)
        if req_seniors != s.required_seniors:
            warnings.append(
                f"משמרת {s.date:%d/%m/%Y}: נדרשו {s.required_seniors} בכירים "
                f"מתוך תקן של {required} — צומצם ל-{req_seniors}."
            )
        if req_seniors > 0:
            senior_shortage[s.id] = model.NewIntVar(0, req_seniors, f"sshort_{s.id}")
            seniors = [d for d in doctors if d.seniority == Seniority.SENIOR]
            model.Add(
                sum(x[(d.id, s.id)] for d in seniors) + senior_shortage[s.id]
                >= req_seniors
            )

    # ---- Hard: at most one shift per doctor per day ----------------------
    for d in doctors:
        for day, todays in shifts_by_date.items():
            if len(todays) > 1:
                model.Add(sum(x[(d.id, s.id)] for s in todays) <= 1)

    # ---- Hard: rest after a night shift ----------------------------------
    # Real date arithmetic, not adjacency in a sorted list.
    forbidden_after_night = {ShiftType.MORNING, ShiftType.EVENING}
    if cfg.forbid_consecutive_nights:
        forbidden_after_night.add(ShiftType.NIGHT)

    for s in shifts:
        if s.shift_type != ShiftType.NIGHT:
            continue
        tomorrow = [
            nxt
            for nxt in shifts_by_date.get(s.date + timedelta(days=1), [])
            if nxt.shift_type in forbidden_after_night
        ]
        if not tomorrow:
            continue
        for d in doctors:
            # One aggregate constraint per (doctor, night) rather than a pair
            # per following shift: fewer constraints and far stronger
            # propagation, since taking the night zeroes the whole next day at
            # once instead of one shift at a time.
            model.Add(
                x[(d.id, s.id)] * len(tomorrow)
                + sum(x[(d.id, nxt.id)] for nxt in tomorrow)
                <= len(tomorrow)
            )

    # ---- Hard: monthly quota from employment percentage ------------------
    night_shifts = [s for s in shifts if s.shift_type == ShiftType.NIGHT]
    quotas: dict[str, int] = {}
    for d in doctors:
        quota = int(round(cfg.base_shifts_per_month * d.employment_pct))
        n_locked = len(locked_by_doctor[d.id])
        if n_locked > quota:
            warnings.append(
                f"{d.name}: {n_locked} משמרות נעולות מול מכסה של {quota}. "
                "המכסה הותאמה כלפי מעלה."
            )
            quota = n_locked
        quotas[d.id] = quota
        model.Add(sum(x[(d.id, s.id)] for s in shifts) <= quota)

        if d.max_nights_per_month is not None:
            locked_nights = sum(
                1
                for sid in locked_by_doctor[d.id]
                if shift_by_id[sid].shift_type == ShiftType.NIGHT
            )
            cap = max(d.max_nights_per_month, locked_nights)
            model.Add(sum(x[(d.id, s.id)] for s in night_shifts) <= cap)

    _warn_on_capacity(doctors, shifts, quotas, problem.blocked, warnings)

    # ---- Hard: maximum consecutive working days --------------------------
    if cfg.max_consecutive_days > 0 and shifts_by_date:
        first, last = min(shifts_by_date), max(shifts_by_date)
        window = cfg.max_consecutive_days + 1
        span = (last - first).days + 1
        for d in doctors:
            for offset in range(max(0, span - window + 1)):
                days = [first + timedelta(days=offset + i) for i in range(window)]
                per_day = [works_terms(d.id, day) for day in days]
                # Only worth posting if the window even has enough working days
                # to breach the limit.
                if sum(1 for terms in per_day if terms) > cfg.max_consecutive_days:
                    model.Add(
                        sum(v for terms in per_day for v in terms)
                        <= cfg.max_consecutive_days
                    )

    # ---- Soft: two-sided fairness on three pools -------------------------
    total_pct = sum(d.employment_pct for d in doctors) or 1.0
    weekend_shifts = [s for s in shifts if s.counts_as_weekend]

    # The senior reservation reshapes *which* shifts a senior works, not how
    # many. So it applies to the night and weekend pools, where it genuinely
    # partitions the seats, but not to total workload — that stays equal for
    # everyone at the same employment percentage.
    pools = [
        (night_shifts, cfg.w_nights, "nights", True),
        (weekend_shifts, cfg.w_weekend, "weekend", True),
        (shifts, cfg.w_total, "total", False),
    ]

    penalties = []
    targets: dict[tuple[str, str], float] = {}

    for pool, weight, label, reserve_seniors in pools:
        slots = sum(s.required_doctors for s in pool)
        if slots == 0 or weight == 0:
            for d in doctors:
                targets[(d.id, label)] = 0.0
            continue

        # Anyone who cannot take a single shift in this pool is left out of
        # the share entirely rather than carrying an unreachable target.
        ineligible = {
            d.id
            for d in doctors
            if all(
                (d.id, s.id) in problem.blocked or (d.id, s.date) in blocked
                for s in pool
            )
        }
        pool_targets = _fair_share(pool, doctors, reserve_seniors, ineligible)
        for d in doctors:
            target = pool_targets[d.id]
            targets[(d.id, label)] = target
            actual = sum(x[(d.id, s.id)] for s in pool)

            # Fair share is a fraction — 3.3 nights cannot be worked. Anything
            # inside [floor, ceil] is fair and costs nothing; only leaving the
            # band is penalised, in both directions.
            #
            # Penalising the distance to the fraction itself (the obvious first
            # attempt) leaves an irreducible non-zero floor in the objective,
            # which CP-SAT then has to work hard to prove is the bound. With a
            # band the optimum is usually exactly zero and it is proved fast.
            lo, hi = math.floor(target), math.ceil(target)
            under = model.NewIntVar(0, lo, f"under_{label}_{d.id}")
            over = model.NewIntVar(0, slots, f"over_{label}_{d.id}")
            model.Add(under >= lo - actual)
            model.Add(over >= actual - hi)
            penalties.append(weight * (under + over))

    # ---- Soft: personal preferences --------------------------------------
    pref_terms = []
    for p in problem.preferences:
        if not p.wants_off or p.doctor_id not in doctor_by_id:
            continue
        pref_terms.extend(works_terms(p.doctor_id, p.date))
    pref_terms.extend(x[k] for k in problem.discouraged if k in x)
    if pref_terms:
        penalties.append(cfg.w_preference * sum(pref_terms))

    # ---- Soft: stay close to the schedule already published ---------------
    kept = [
        x[(doctor_id, shift_id)]
        for shift_id, doctor_id in problem.previous
        if (doctor_id, shift_id) in x
    ]
    if kept and cfg.w_stability:
        # Rewarding retention is the same argmin as penalising moves, minus a
        # constant. Small weight on purpose: it settles ties between equally
        # fair schedules rather than defending a stale one.
        penalties.append(cfg.w_stability * (len(kept) - sum(kept)))

    # ---- Objective --------------------------------------------------------
    if shortage:
        penalties.append(cfg.w_shortage * sum(shortage.values()))
    if senior_shortage:
        penalties.append(cfg.w_senior_shortage * sum(senior_shortage.values()))

    if penalties:
        model.Minimize(sum(penalties))

    # ---- Solve ------------------------------------------------------------
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = cfg.max_time_seconds
    solver.parameters.random_seed = cfg.random_seed
    # Stop once provably within this much of the bound. Chasing the last
    # fraction of a percent can take longer than the whole rest of the solve
    # and never changes the rota a human would accept.
    solver.parameters.relative_gap_limit = cfg.relative_gap
    # Single worker by default: identical input must produce an identical
    # schedule, or the manager reads the difference as a bug. Raising this
    # trades that guarantee for speed.
    solver.parameters.num_search_workers = cfg.num_workers

    started = time.perf_counter()
    status = solver.Solve(model)
    elapsed = time.perf_counter() - started

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None

    return _extract(
        problem,
        doctors,
        shifts,
        x,
        shortage,
        senior_shortage,
        quotas,
        targets,
        locked_by_shift,
        solver,
        status,
        elapsed,
    )


# --------------------------------------------------------------------------


def _extract(
    problem,
    doctors,
    shifts,
    x,
    shortage,
    senior_shortage,
    quotas,
    targets,
    locked_by_shift,
    solver,
    status,
    elapsed,
) -> Solution:
    assignments: list[Assignment] = []
    worked: dict[tuple[str, date], bool] = {}

    for s in shifts:
        for d in doctors:
            if solver.Value(x[(d.id, s.id)]) != 1:
                continue
            assignments.append(
                Assignment(
                    shift_id=s.id,
                    doctor_id=d.id,
                    date=s.date,
                    shift_type=s.shift_type,
                    by_algorithm=d.id not in locked_by_shift[s.id],
                )
            )
            worked[(d.id, s.date)] = True

    gaps = []
    for s in shifts:
        missing = solver.Value(shortage[s.id]) if s.id in shortage else 0
        missing_sr = (
            solver.Value(senior_shortage[s.id]) if s.id in senior_shortage else 0
        )
        if missing or missing_sr:
            gaps.append(Gap(s.id, s.date, s.shift_type, missing, missing_sr))

    by_doctor: dict[str, list[Assignment]] = defaultdict(list)
    for a in assignments:
        by_doctor[a.doctor_id].append(a)

    shift_by_id = {s.id: s for s in shifts}
    stats = []
    for d in doctors:
        mine = by_doctor[d.id]
        stats.append(
            DoctorStats(
                doctor_id=d.id,
                name=d.name,
                total_shifts=len(mine),
                nights=sum(1 for a in mine if a.shift_type == ShiftType.NIGHT),
                weekends=sum(1 for a in mine if shift_by_id[a.shift_id].counts_as_weekend),
                quota=quotas.get(d.id, 0),
                target_nights=round(targets.get((d.id, "nights"), 0.0), 2),
                target_weekends=round(targets.get((d.id, "weekend"), 0.0), 2),
                target_total=round(targets.get((d.id, "total"), 0.0), 2),
            )
        )
    stats.sort(key=lambda s: s.name)

    unmet = [
        p
        for p in problem.preferences
        if p.wants_off and worked.get((p.doctor_id, p.date), False)
    ]

    return Solution(
        status=SolveStatus.OPTIMAL if status == cp_model.OPTIMAL else SolveStatus.FEASIBLE,
        assignments=sorted(assignments, key=lambda a: (a.date, a.shift_type.value, a.doctor_id)),
        gaps=sorted(gaps, key=lambda g: (g.date, g.shift_type.value)),
        stats=stats,
        unmet_preferences=unmet,
        objective=int(solver.ObjectiveValue()),
        solve_seconds=round(elapsed, 3),
    )


def _fair_share(
    pool, doctors, reserve_seniors: bool, ineligible=frozenset()
) -> dict[str, float]:
    """Each doctor's fair number of shifts from this pool.

    Two adjustments, both for the same reason — a target nobody can reach is
    not just wrong, it is slow, because the solver has to prove that the
    resulting penalty floor really is the minimum:

    * Seats reserved for seniors are shared among seniors only. A department
      requiring a senior every night makes senior night work structurally
      higher, so measuring seniors against the department average would report
      them as over-worked and chase an impossible optimum.
    * A doctor barred from the whole pool — "never nights" — gets a target of
      zero and drops out of the denominator, so their share passes to the
      people who can actually take it.
    """
    available = [d for d in doctors if d.id not in ineligible]
    total_pct = sum(d.employment_pct for d in available) or 1.0

    seniors = [d for d in available if d.seniority == Seniority.SENIOR]
    senior_pct = sum(d.employment_pct for d in seniors)

    reserved = (
        sum(min(s.required_seniors, s.required_doctors) for s in pool)
        if reserve_seniors
        else 0
    )
    if not seniors or senior_pct == 0:
        reserved = 0
    open_slots = sum(s.required_doctors for s in pool) - reserved

    out = {d.id: 0.0 for d in doctors}
    for d in available:
        share = open_slots * d.employment_pct / total_pct
        if d.seniority == Seniority.SENIOR and reserved:
            share += reserved * d.employment_pct / senior_pct
        out[d.id] = share
    return out


def _count(n: int, one: str, many: str) -> str:
    """Hebrew has no "1 shifts" — a bare numeral before a plural reads wrong."""
    return one if n == 1 else f"{n} {many}"


def _warn_on_capacity(doctors, shifts, quotas, blocked_pairs, warnings) -> None:
    """Say plainly when the month cannot be staffed no matter how clever the
    solver is. Without this the manager sees a schedule full of holes and
    blames the algorithm, when the real answer is that the roster is too small
    or the senior requirement is set too high.

    It also saves real time: proving the exact minimum shortage on an
    over-constrained month is far harder than solving a well-posed one.
    """
    demand = sum(s.required_doctors for s in shifts)
    capacity = sum(quotas.values())
    if demand > capacity:
        warnings.append(
            f"החודש דורש {demand} שיבוצים אך מכסות הצוות מאפשרות {capacity} בלבד. "
            f"חסרים לפחות {demand - capacity} שיבוצים — יש להוסיף כוח אדם, "
            "להעלות את תקן המשמרות החודשי או להוריד תקן במשמרות."
        )

    seniors = [d for d in doctors if d.seniority == Seniority.SENIOR]
    if not seniors:
        return

    def eligible(doctor, pool):
        return any((doctor.id, s.id) not in blocked_pairs for s in pool)

    # Night senior cover is checked on its own. It is the binding constraint in
    # practice, because a nightly senior requirement collides with both the
    # per-doctor night ceiling and any "never nights" rule — and when the
    # shortfall is one or two shifts the solver can spend a minute proving the
    # exact minimum. Saying so up front is both faster and more useful.
    nights = [s for s in shifts if s.shift_type == ShiftType.NIGHT]
    night_demand = sum(min(s.required_seniors, s.required_doctors) for s in nights)
    if night_demand:
        able = [d for d in seniors if eligible(d, nights)]
        night_capacity = sum(
            min(d.max_nights_per_month if d.max_nights_per_month is not None else 31,
                quotas[d.id])
            for d in able
        )
        if night_demand > night_capacity:
            short = night_demand - night_capacity
            warnings.append(
                f"נדרשים {night_demand} שיבוצי בכיר בלילות, אך {len(able)} הבכירים "
                f"שיכולים לעבוד לילות מוגבלים ל-{night_capacity} בסך הכל. "
                f"לפחות {_count(short, 'משמרת לילה אחת', 'משמרות לילה')} "
                "יישארו ללא בכיר. אפשר להעלות את תקרת הלילות, לצרף בכיר נוסף, "
                "או להסיר כלל קבוע שחוסם בכיר מלילות."
            )

    senior_demand = sum(min(s.required_seniors, s.required_doctors) for s in shifts)
    able_any = [d for d in seniors if eligible(d, shifts)]
    senior_capacity = sum(quotas[d.id] for d in able_any)
    if senior_demand > senior_capacity:
        warnings.append(
            f"נדרשים {senior_demand} שיבוצי בכיר אך {len(able_any)} הבכירים הזמינים "
            f"יכולים לכסות {senior_capacity} בלבד. לפחות "
            f"{_count(senior_demand - senior_capacity, 'משמרת אחת', 'משמרות')} "
            "יישארו ללא בכיר. כדאי לדרוש בכיר רק במשמרות לילה וסופ״ש."
        )


def _validate_locks(
    problem, shift_by_id, doctor_by_id, honor_locks, warnings
) -> list[tuple[str, str]]:
    if not honor_locks:
        return []
    seen = set()
    out = []
    for lock in problem.locked:
        if lock.shift_id not in shift_by_id:
            warnings.append(f"שיבוץ נעול מתייחס למשמרת שאינה קיימת ({lock.shift_id}).")
            continue
        if lock.doctor_id not in doctor_by_id:
            warnings.append(
                f"שיבוץ נעול מתייחס לרופא שאינו פעיל ({lock.doctor_id}) — הושמט."
            )
            continue
        key = (lock.shift_id, lock.doctor_id)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _type_he(t: ShiftType) -> str:
    return {ShiftType.MORNING: "בוקר", ShiftType.EVENING: "ערב", ShiftType.NIGHT: "לילה"}[t]
