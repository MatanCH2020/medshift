"""
MedShift — Domain model.

Pure data structures with no I/O and no third-party dependencies.
The solver consumes and produces only these types, which is what makes it
testable without a database.

Dates are real `datetime.date` objects everywhere. The original prototype
mixed Firestore `Timestamp` with an ad-hoc `date_str` field that existed in
neither the schema nor the data, so vacations silently failed to match.
Converting to/from strings happens only in the repository layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class ShiftType(str, Enum):
    MORNING = "morning"
    EVENING = "evening"
    NIGHT = "night"


class Seniority(str, Enum):
    SENIOR = "senior"
    JUNIOR = "junior"


class SolveStatus(str, Enum):
    OPTIMAL = "optimal"
    FEASIBLE = "feasible"
    FAILED = "failed"


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Doctor:
    id: str
    name: str
    seniority: Seniority = Seniority.JUNIOR
    employment_pct: float = 1.0
    max_nights_per_month: int | None = None
    is_active: bool = True


@dataclass(frozen=True)
class Shift:
    id: str
    date: date
    shift_type: ShiftType
    required_doctors: int = 1
    required_seniors: int = 0
    is_holiday: bool = False

    @property
    def is_weekend(self) -> bool:
        """Israeli weekend: Friday (4) and Saturday (5) in Python's weekday()."""
        return self.date.weekday() in (4, 5)

    @property
    def counts_as_weekend(self) -> bool:
        """Weekend and holiday shifts share one fairness pool — both are the
        shifts people actually resent being handed unevenly."""
        return self.is_weekend or self.is_holiday


@dataclass(frozen=True)
class Unavailability:
    """A hard block. The doctor cannot be scheduled on this date."""

    doctor_id: str
    date: date
    reason: str = ""


@dataclass(frozen=True)
class Preference:
    """A soft wish. Violating it costs objective points but is allowed."""

    doctor_id: str
    date: date
    wants_off: bool = True


@dataclass(frozen=True)
class LockedAssignment:
    """A shift the manager has pinned. Re-running the algorithm must not move
    it. This replaces the prototype's missing handling of already-confirmed
    assignments, which would silently overwrite a doctor's approved shifts."""

    shift_id: str
    doctor_id: str


@dataclass
class SolverConfig:
    base_shifts_per_month: int = 8
    max_consecutive_days: int = 6
    forbid_consecutive_nights: bool = True

    # Interactive budget. A structurally impossible month can take minutes to
    # prove its exact minimum shortfall; the capacity warnings explain that
    # case in words, so waiting for the proof buys the user nothing.
    max_time_seconds: float = 20.0
    relative_gap: float = 0.01
    random_seed: int = 42
    # One worker by default. Identical input must produce an identical
    # schedule, or a manager re-running the month reads the difference as a
    # bug. Raising this trades that guarantee for speed.
    num_workers: int = 1

    # Objective weights, in units of one whole shift of imbalance.
    w_shortage: int = 1000
    w_senior_shortage: int = 800
    w_nights: int = 10
    w_weekend: int = 8
    w_total: int = 5
    w_preference: int = 3
    # Cost of moving an assignment that already existed. Deliberately small: it
    # breaks ties toward leaving the schedule alone without letting a stale
    # rota outrank fairness. Without it, one added vacation day rebuilds the
    # month from scratch and every doctor gets a different set of shifts.
    w_stability: int = 2


@dataclass
class Problem:
    doctors: list[Doctor] = field(default_factory=list)
    shifts: list[Shift] = field(default_factory=list)
    unavailability: list[Unavailability] = field(default_factory=list)
    preferences: list[Preference] = field(default_factory=list)
    locked: list[LockedAssignment] = field(default_factory=list)
    # (shift_id, doctor_id) pairs from the schedule currently on screen. The
    # solver prefers to leave these in place, so a small input change produces
    # a small output change instead of a brand-new month.
    previous: set[tuple[str, str]] = field(default_factory=set)
    # (doctor_id, shift_id) pairs produced by standing rules. `blocked` is
    # absolute; `discouraged` costs objective points but stays possible.
    # A rule like "never nights" targets a shift type, which a date-based
    # unavailability cannot express.
    blocked: set[tuple[str, str]] = field(default_factory=set)
    discouraged: set[tuple[str, str]] = field(default_factory=set)
    config: SolverConfig = field(default_factory=SolverConfig)


# --------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Assignment:
    shift_id: str
    doctor_id: str
    date: date
    shift_type: ShiftType
    by_algorithm: bool = True


@dataclass(frozen=True)
class Gap:
    """An under-staffed shift. The solver reports these instead of failing,
    so the manager sees a usable schedule plus an explicit list of holes."""

    shift_id: str
    date: date
    shift_type: ShiftType
    missing_doctors: int = 0
    missing_seniors: int = 0


@dataclass(frozen=True)
class DoctorStats:
    doctor_id: str
    name: str
    total_shifts: int
    nights: int
    weekends: int
    quota: int
    target_nights: float
    target_weekends: float
    target_total: float


@dataclass
class Solution:
    status: SolveStatus
    assignments: list[Assignment] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    stats: list[DoctorStats] = field(default_factory=list)
    unmet_preferences: list[Preference] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    objective: int = 0
    solve_seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)

    @property
    def total_missing_doctors(self) -> int:
        return sum(g.missing_doctors for g in self.gaps)
