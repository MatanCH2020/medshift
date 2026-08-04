"""FastAPI backend. Serves the dashboard and the JSON it runs on."""

from __future__ import annotations

import calendar
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import store
from scheduler.solver import solve

STATIC = Path(__file__).parent / "static"

app = FastAPI(title="MedShift")


@app.on_event("startup")
def _startup() -> None:
    store.init()
    store.backup()


@app.middleware("http")
async def always_revalidate(request, call_next):
    """Never let the browser serve a stale page or stylesheet.

    Everything is on the same machine, so caching buys nothing, while a cached
    asset after an update means the user installs a new version and sees the
    old interface — which reads as "the update did nothing". The ETag still
    prevents re-sending bytes that have not changed.
    """
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


# --------------------------------------------------------------------------
# Payloads
# --------------------------------------------------------------------------


class DoctorIn(BaseModel):
    id: str | None = None
    name: str
    phone: str = ""
    email: str = ""
    specialty: str = ""
    seniority: str = "junior"
    employment_pct: float = 1.0
    max_nights_per_month: int | None = None
    is_active: bool = True


class UnavailIn(BaseModel):
    doctor_id: str
    start: str
    end: str = ""
    reason: str = ""
    soft: bool = False


class BuildIn(BaseModel):
    template: dict


class MoveIn(BaseModel):
    assignment_id: str
    shift_id: str
    doctor_id: str


class AddIn(BaseModel):
    shift_id: str
    doctor_id: str


class LockIn(BaseModel):
    locked: bool


class RequirementIn(BaseModel):
    required_doctors: int
    required_seniors: int = 0


class ShiftIn(BaseModel):
    date_key: str
    shift_type: str
    required_doctors: int = 1
    required_seniors: int = 0


class ShiftTimesIn(BaseModel):
    #: Both empty clears the override and the shift goes back to its type's hours.
    start_time: str | None = None
    end_time: str | None = None


class SettingsIn(BaseModel):
    base_shifts_per_month: int
    max_consecutive_days: int
    forbid_consecutive_nights: bool
    standard_workday_hours: float = 8.6


class ShiftTypeIn(BaseModel):
    key: str
    label: str
    start_time: str
    end_time: str


class ShiftTypesIn(BaseModel):
    types: list[ShiftTypeIn]


# --------------------------------------------------------------------------
# Doctors
# --------------------------------------------------------------------------


@app.get("/api/doctors")
def get_doctors():
    return store.list_doctors()


@app.post("/api/doctors")
def post_doctor(payload: DoctorIn):
    if not payload.name.strip():
        raise HTTPException(400, "חובה להזין שם רופא")
    return {"id": store.upsert_doctor(payload.model_dump())}


@app.delete("/api/doctors/{doctor_id}")
def remove_doctor(doctor_id: str):
    store.delete_doctor(doctor_id)
    return {"ok": True}


# --------------------------------------------------------------------------
# Unavailability
# --------------------------------------------------------------------------


@app.get("/api/unavailability/{month_key}")
def get_unavailability(month_key: str):
    return store.list_unavailability(month_key)


@app.post("/api/unavailability")
def post_unavailability(payload: UnavailIn):
    added = store.add_unavailability(
        payload.doctor_id, payload.start, payload.end, payload.reason, payload.soft
    )
    return {"added": added}


@app.delete("/api/unavailability/{row_id}")
def remove_unavailability(row_id: str):
    store.delete_unavailability(row_id)
    return {"ok": True}


# --------------------------------------------------------------------------
# Month
# --------------------------------------------------------------------------


@app.get("/api/month/{month_key}")
def get_month(month_key: str):
    year, month = (int(p) for p in month_key.split("-"))
    days = calendar.monthrange(year, month)[1]

    # Holidays were only filled in by "build month", so simply looking at a
    # month showed none of them — September 2026 came up blank despite holding
    # Rosh Hashana, Yom Kippur and Sukkot. They are a property of the calendar,
    # not of having pressed a button, so they are refreshed on read. It is a
    # handful of rows against a local file.
    store.refresh_holidays(month_key)

    shifts = store.list_shifts(month_key)
    assignments = store.list_assignments(month_key)

    # Empty on a month that has never been solved — everything reads as
    # unchanged rather than the whole board lighting up as new.
    previous = store.get_snapshot(month_key)

    by_shift: dict[str, list] = {s["id"]: [] for s in shifts}
    for a in assignments:
        a["is_new"] = bool(previous) and (a["shift_id"], a["doctor_id"]) not in previous
        by_shift.setdefault(a["shift_id"], []).append(a)

    grid = []
    for s in shifts:
        placed = by_shift.get(s["id"], [])
        seniors = sum(1 for a in placed if a["seniority"] == "senior")
        s = dict(s)
        s["assignments"] = placed
        s["missing_doctors"] = max(0, s["required_doctors"] - len(placed))
        s["extra_doctors"] = max(0, len(placed) - s["required_doctors"])
        s["missing_seniors"] = max(0, s["required_seniors"] - seniors)
        grid.append(s)

    unavailable: dict[str, list[str]] = {}
    for u in store.list_unavailability(month_key):
        unavailable.setdefault(u["date_key"], []).append(u["doctor_id"])

    return {
        "month_key": month_key,
        "days": days,
        "first_weekday": date(year, month, 1).weekday(),
        "shifts": grid,
        "unavailable": unavailable,
        "stats": _stats(month_key, assignments),
        "settings": store.get_settings(),
        "shift_types": store.list_shift_types(),
        "holidays": {h["date_key"]: h for h in store.list_holidays(month_key)},
        "rules": store.list_rules(),
        "undo": store.peek_restore_point(month_key),
    }


def _stats(month_key: str, assignments: list[dict]) -> list[dict]:
    """Per-doctor load next to the fair-share target, so the manager can see
    why the algorithm placed people the way it did."""
    problem = store.load_problem(month_key)
    active = [d for d in problem.doctors if d.is_active]
    if not active:
        return []

    from scheduler.solver import _fair_share

    nights = [s for s in problem.shifts if s.shift_type.value == "night"]
    weekends = [s for s in problem.shifts if s.counts_as_weekend]

    def ineligible_for(pool):
        return {
            d.id
            for d in active
            if pool and all((d.id, s.id) in problem.blocked for s in pool)
        }

    t_total = _fair_share(problem.shifts, active, False, ineligible_for(problem.shifts))
    t_nights = _fair_share(nights, active, True, ineligible_for(nights))
    t_weekend = _fair_share(weekends, active, True, ineligible_for(weekends))

    shift_meta = {s.id: s for s in problem.shifts}
    # Per shift, not per type: a shift that was shortened for one day pays the
    # shortened hours. Reading it off the type would quietly bill the full one.
    hours_by_shift = {s["id"]: s["hours"] for s in store.list_shifts(month_key)}
    hours_by_type = {t["key"]: t["hours"] for t in store.list_shift_types()}
    counts: dict[str, dict] = {
        d.id: {"total": 0, "nights": 0, "weekends": 0, "hours": 0.0} for d in active
    }
    for a in assignments:
        bucket = counts.get(a["doctor_id"])
        if bucket is None:
            continue
        bucket["total"] += 1
        bucket["hours"] += hours_by_shift.get(
            a["shift_id"], hours_by_type.get(a["shift_type"], 0.0)
        )
        if a["shift_type"] == "night":
            bucket["nights"] += 1
        meta = shift_meta.get(a["shift_id"])
        if meta is not None and meta.counts_as_weekend:
            bucket["weekends"] += 1

    settings = store.get_settings()
    workday = settings["standard_workday_hours"] or 8.6
    out = []
    for d in active:
        c = counts[d.id]
        out.append(
            {
                "doctor_id": d.id,
                "name": d.name,
                "seniority": d.seniority.value,
                "employment_pct": d.employment_pct,
                "quota": round(settings["base_shifts_per_month"] * d.employment_pct),
                "total": c["total"],
                "target_total": round(t_total[d.id], 1),
                "nights": c["nights"],
                "target_nights": round(t_nights[d.id], 1),
                "weekends": c["weekends"],
                "target_weekends": round(t_weekend[d.id], 1),
                "hours": round(c["hours"], 1),
                "workdays": round(c["hours"] / workday, 1),
            }
        )
    out.sort(key=lambda r: r["name"])
    return out


@app.post("/api/month/{month_key}/build")
def build_month(month_key: str, payload: BuildIn):
    # Rebuilding can now delete shifts — a shift set to 0 is removed — and
    # deleting a shift takes its assignments with it. That is destructive, so it
    # gets the same safety net as a solve rather than being the one operation
    # the user cannot undo.
    store.backup()
    store.save_restore_point(month_key, "בניית חודש")
    result = store.build_month(month_key, payload.template)
    # Holidays are what make a rota feel fair or unfair, so they are filled in
    # automatically rather than left as an optional step someone forgets.
    holidays = store.refresh_holidays(month_key)
    return {**result, "holidays": holidays}


@app.post("/api/month/{month_key}/solve")
def solve_month(month_key: str):
    store.backup()
    store.save_restore_point(month_key, "שיבוץ אוטומטי")
    store.save_snapshot(month_key)
    problem = store.load_problem(month_key)
    if not problem.shifts:
        raise HTTPException(400, "לא הוגדרו משמרות לחודש זה. בנה את החודש קודם.")
    if not [d for d in problem.doctors if d.is_active]:
        raise HTTPException(400, "אין רופאים פעילים.")

    solution = solve(problem)
    if not solution.ok:
        raise HTTPException(400, "; ".join(solution.warnings) or "לא נמצא פתרון.")

    store.clear_month(month_key, keep_locked=True)
    locked_pairs = {(a["shift_id"], a["doctor_id"]) for a in store.list_assignments(month_key)}
    store.save_assignments(
        month_key,
        [
            (a.shift_id, a.doctor_id, a.by_algorithm)
            for a in solution.assignments
            if (a.shift_id, a.doctor_id) not in locked_pairs
        ],
    )

    return {
        "status": solution.status.value,
        "seconds": solution.solve_seconds,
        "assigned": len(solution.assignments),
        "missing": solution.total_missing_doctors,
        "missing_seniors": sum(g.missing_seniors for g in solution.gaps),
        "warnings": solution.warnings,
    }


@app.post("/api/month/{month_key}/clear")
def clear_month(month_key: str, keep_locked: bool = True):
    store.backup()
    store.save_restore_point(month_key, "ניקוי שיבוצים")
    store.clear_month(month_key, keep_locked=keep_locked)
    return {"ok": True}


# --------------------------------------------------------------------------
# Manual editing
# --------------------------------------------------------------------------


@app.post("/api/assignments/move")
def move(payload: MoveIn):
    try:
        store.move_assignment(payload.assignment_id, payload.shift_id, payload.doctor_id)
    except store.ShiftFull:
        raise HTTPException(
            400, "המשמרת כבר מאוישת במלואה. הסר רופא ממנה קודם, או הגדל את התקן."
        )
    return {"ok": True}


@app.post("/api/assignments")
def add(payload: AddIn):
    return {"id": store.add_assignment(payload.shift_id, payload.doctor_id)}


@app.delete("/api/assignments/{assignment_id}")
def remove(assignment_id: str):
    store.delete_assignment(assignment_id)
    return {"ok": True}


@app.delete("/api/shifts/{shift_id}")
def remove_shift(shift_id: str):
    """Cancel one shift on one day, with whoever was on it."""
    shift = store.get_shift(shift_id)
    if shift is None:
        raise HTTPException(status_code=404, detail="המשמרת לא נמצאה")
    store.save_restore_point(shift["month_key"], "ביטול משמרת")
    store.delete_shift(shift_id)
    return {"ok": True}


@app.post("/api/assignments/{assignment_id}/lock")
def lock(assignment_id: str, payload: LockIn):
    store.set_lock(assignment_id, payload.locked)
    return {"ok": True}


@app.post("/api/shifts/{shift_id}/requirement")
def requirement(shift_id: str, payload: RequirementIn):
    store.set_shift_requirement(
        shift_id, payload.required_doctors, payload.required_seniors
    )
    return {"ok": True}


@app.post("/api/shifts")
def add_shift(payload: ShiftIn):
    """Create a shift on a day — including putting back one that was cancelled."""
    shift_id = store.create_shift(
        payload.date_key, payload.shift_type,
        payload.required_doctors, payload.required_seniors,
    )
    return {"id": shift_id}


@app.post("/api/shifts/{shift_id}/times")
def shift_times(shift_id: str, payload: ShiftTimesIn):
    """Shorten or shift this one day's hours. Empty values restore the default."""
    if store.get_shift(shift_id) is None:
        raise HTTPException(status_code=404, detail="המשמרת לא נמצאה")
    start, end = payload.start_time, payload.end_time
    if bool(start) != bool(end):
        raise HTTPException(status_code=400, detail="צריך למלא גם שעת התחלה וגם שעת סיום")
    if start and start == end:
        raise HTTPException(status_code=400, detail="שעת ההתחלה והסיום זהות")
    store.set_shift_times(shift_id, start, end)
    return {"ok": True}


# --------------------------------------------------------------------------
# Settings & backup
# --------------------------------------------------------------------------


@app.get("/api/settings")
def read_settings():
    return store.get_settings()


@app.post("/api/settings")
def write_settings(payload: SettingsIn):
    store.save_settings(payload.model_dump())
    return {"ok": True}


class RuleIn(BaseModel):
    doctor_id: str
    kind: str
    value: str
    hard: bool = True


@app.get("/api/rules")
def read_rules():
    return store.list_rules()


@app.post("/api/rules")
def write_rule(payload: RuleIn):
    if payload.kind not in ("weekday", "shift_type", "holiday"):
        raise HTTPException(400, "סוג כלל לא מוכר")
    return {"id": store.add_rule(payload.doctor_id, payload.kind, payload.value, payload.hard)}


@app.delete("/api/rules/{rule_id}")
def remove_rule(rule_id: str):
    store.delete_rule(rule_id)
    return {"ok": True}


@app.post("/api/month/{month_key}/holidays")
def refresh_holidays(month_key: str):
    return {"found": store.refresh_holidays(month_key)}


@app.post("/api/month/{month_key}/undo")
def undo(month_key: str):
    action = store.undo_last(month_key)
    if action is None:
        raise HTTPException(400, "אין פעולה לביטול")
    return {"undone": action}


@app.get("/api/month/{month_key}/hours.csv")
def hours_csv(month_key: str):
    """Payroll export. UTF-8 BOM so Excel opens Hebrew correctly."""
    import csv
    import io

    from fastapi.responses import Response

    stats = _stats(month_key, store.list_assignments(month_key))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["רופא", "אחוז משרה", "משמרות", "לילות", "סופ\"ש וחג", "שעות", "ימי עבודה"])
    for s in stats:
        writer.writerow([
            s["name"], f'{round(s["employment_pct"] * 100)}%', s["total"],
            s["nights"], s["weekends"], s["hours"], s["workdays"],
        ])
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="medshift-{month_key}.csv"'},
    )


@app.get("/api/shift-types")
def read_shift_types():
    return store.list_shift_types()


@app.post("/api/shift-types")
def write_shift_types(payload: ShiftTypesIn):
    store.save_shift_types([t.model_dump() for t in payload.types])
    return {"ok": True}


@app.post("/api/backup")
def make_backup():
    return {"path": str(store.backup())}


@app.get("/api/info")
def info():
    from app import version

    return {
        "data_dir": str(store.data_dir()),
        "db": str(store.db_path()),
        "version": version(),
    }


# --------------------------------------------------------------------------


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
