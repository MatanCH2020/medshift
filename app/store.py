"""SQLite persistence.

One file on disk, plain sqlite3, no ORM — it has to survive being packaged
into a single .exe and being debugged by someone who is not the author.

The data file lives under %APPDATA%\\MedShift and never next to the
executable, so shipping a new build can never put the schedule at risk.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Every timestamp the user ever sees is Israel local time, stated explicitly
# rather than inherited from whatever the machine clock happens to be set to.
ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")


def now_il() -> datetime:
    return datetime.now(ISRAEL_TZ)


def today_il() -> date:
    return now_il().date()

from scheduler.domain import (
    Doctor,
    LockedAssignment,
    Preference,
    Problem,
    Seniority,
    Shift,
    ShiftType,
    SolverConfig,
    Unavailability,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS doctors (
    id                   TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    phone                TEXT DEFAULT '',
    email                TEXT DEFAULT '',
    specialty            TEXT DEFAULT '',
    seniority            TEXT NOT NULL DEFAULT 'junior',
    employment_pct       REAL NOT NULL DEFAULT 1.0,
    max_nights_per_month INTEGER,
    is_active            INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS shifts (
    id               TEXT PRIMARY KEY,
    date_key         TEXT NOT NULL,
    month_key        TEXT NOT NULL,
    shift_type       TEXT NOT NULL,
    required_doctors INTEGER NOT NULL DEFAULT 1,
    required_seniors INTEGER NOT NULL DEFAULT 0,
    is_holiday       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (date_key, shift_type)
);
CREATE INDEX IF NOT EXISTS idx_shifts_month ON shifts (month_key);

CREATE TABLE IF NOT EXISTS assignments (
    id        TEXT PRIMARY KEY,
    shift_id  TEXT NOT NULL REFERENCES shifts (id) ON DELETE CASCADE,
    doctor_id TEXT NOT NULL REFERENCES doctors (id) ON DELETE CASCADE,
    month_key TEXT NOT NULL,
    locked    INTEGER NOT NULL DEFAULT 0,
    by_algo   INTEGER NOT NULL DEFAULT 1,
    UNIQUE (shift_id, doctor_id)
);
CREATE INDEX IF NOT EXISTS idx_assign_month ON assignments (month_key);

CREATE TABLE IF NOT EXISTS unavailability (
    id        TEXT PRIMARY KEY,
    doctor_id TEXT NOT NULL REFERENCES doctors (id) ON DELETE CASCADE,
    date_key  TEXT NOT NULL,
    reason    TEXT DEFAULT '',
    soft      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (doctor_id, date_key)
);
CREATE INDEX IF NOT EXISTS idx_unavail_date ON unavailability (date_key);

-- The assignment set as it stood immediately before the last solve, so the
-- manager can see what the algorithm actually moved instead of comparing
-- against memory.
CREATE TABLE IF NOT EXISTS snapshots (
    month_key TEXT NOT NULL,
    shift_id  TEXT NOT NULL,
    doctor_id TEXT NOT NULL,
    PRIMARY KEY (month_key, shift_id, doctor_id)
);

-- Shift times live here, not hard-coded in the interface. Departments differ,
-- and the hours drive the workload report, so they have to be editable.
CREATE TABLE IF NOT EXISTS shift_types (
    key        TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- Israeli holidays and their eves, derived from the Hebrew calendar.
CREATE TABLE IF NOT EXISTS holidays (
    date_key TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    is_eve   INTEGER NOT NULL DEFAULT 0
);

-- Standing rules per doctor, so "never on Fridays" is stated once instead of
-- re-entered as absences every single month. This is where a scheduler either
-- saves the secretary's time or quietly wastes it.
CREATE TABLE IF NOT EXISTS doctor_rules (
    id         TEXT PRIMARY KEY,
    doctor_id  TEXT NOT NULL REFERENCES doctors (id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,          -- 'weekday' | 'shift_type'
    value      TEXT NOT NULL,          -- '5' (Friday) | 'night'
    hard       INTEGER NOT NULL DEFAULT 1,
    UNIQUE (doctor_id, kind, value)
);

-- A single-step undo. Restoring from a backup file is not a usable answer to a
-- misclick made one second ago.
CREATE TABLE IF NOT EXISTS restore_points (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    month_key TEXT NOT NULL,
    action    TEXT NOT NULL,
    payload   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT DEFAULT ''
);
"""

DEFAULT_SETTINGS = {
    "base_shifts_per_month": "11",
    "max_consecutive_days": "6",
    "forbid_consecutive_nights": "1",
    "standard_workday_hours": "8.6",
}

DEFAULT_SHIFT_TYPES = [
    ("morning", "בוקר", "08:00", "16:00", 1),
    ("evening", "ערב", "16:00", "23:00", 2),
    ("night", "לילה", "23:00", "08:00", 3),
]


def data_dir() -> Path:
    override = os.environ.get("MEDSHIFT_DIR")
    if override:
        path = Path(override)
    else:
        base = os.environ.get("APPDATA") or Path.home()
        path = Path(base) / "MedShift"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "medshift.db"


@contextmanager
def connect():
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


#: Columns added after the first release. CREATE TABLE IF NOT EXISTS does
#: nothing to a table that already exists, so an installed copy would keep the
#: old shape and every query naming a new column would fail. Each entry is
#: applied only when the column is genuinely absent, so this is safe to re-run.
_ADDED_COLUMNS = [
    # A single day's shift can run shorter than its type says — a Friday
    # morning that stops at 14:00. NULL means "inherit from the shift type".
    ("shifts", "start_time", "TEXT"),
    ("shifts", "end_time", "TEXT"),
]


def _migrate(conn) -> None:
    for table, column, decl in _ADDED_COLUMNS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )
        for row in DEFAULT_SHIFT_TYPES:
            conn.execute(
                """INSERT OR IGNORE INTO shift_types
                   (key, label, start_time, end_time, sort_order) VALUES (?,?,?,?,?)""",
                row,
            )


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def log(conn, action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log (at, action, detail) VALUES (?, ?, ?)",
        (now_il().isoformat(timespec="seconds"), action, detail),
    )


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Israeli holidays
# --------------------------------------------------------------------------

# Holidays that carry a real rota burden. Eves matter as much as the day
# itself — nobody wants to be handed erev Yom Kippur two years running.
#: Names exactly as pyluach spells them. "Chanukah" was spelled with a trailing
#: h here while pyluach returns "Chanuka", so eight days a year were silently
#: dropped — the lookup missed and the day was skipped without complaint.
_TRACKED = {
    "Rosh Hashana": "ראש השנה",
    "Yom Kippur": "יום כיפור",
    "Succos": "סוכות",
    "Shmini Atzeres": "שמיני עצרת",
    "Simchas Torah": "שמחת תורה",
    "Pesach": "פסח",
    "Shavuos": "שבועות",
    "Chanuka": "חנוכה",
    "Purim": "פורים",
}


def _national_days(year: int) -> dict[str, str]:
    """Yom HaShoah, Yom HaZikaron and Yom HaAtzmaut for a Gregorian year.

    pyluach does not know these — they are modern civil days, not festivals of
    the Hebrew calendar — so the previous lookup table for them never matched
    anything and they simply never appeared. For an Israeli rota they are among
    the most important days of the year, so they are derived here.

    They also move, to avoid a memorial day running into Shabbat, and the
    postponement is the whole reason this cannot be a fixed date.
    """
    from pyluach import dates as _hd

    out: dict[str, str] = {}
    # A Gregorian year spans two Hebrew years; both can contribute.
    for heb_year in (year + 3760, year + 3761):
        try:
            # 5 Iyar, and Yom HaZikaron the day before it.
            atzmaut = _hd.HebrewDate(heb_year, 2, 5)
            # weekday(): 1 = Sunday … 7 = Shabbat
            dow = atzmaut.weekday()
            if dow == 6:      # Friday   -> brought back to Thursday
                atzmaut -= 1
            elif dow == 7:    # Shabbat  -> brought back to Thursday
                atzmaut -= 2
            elif dow == 2:    # Monday   -> pushed to Tuesday
                atzmaut += 1
            zikaron = atzmaut - 1

            # 27 Nisan, moved off Friday and off Sunday.
            shoah = _hd.HebrewDate(heb_year, 1, 27)
            dow = shoah.weekday()
            if dow == 6:      # Friday   -> Thursday
                shoah -= 1
            elif dow == 1:    # Sunday   -> Monday
                shoah += 1

            jerusalem = _hd.HebrewDate(heb_year, 2, 28)
        except ValueError:
            continue

        for heb_date, label in (
            (shoah, "יום השואה"),
            (zikaron, "יום הזיכרון"),
            (atzmaut, "יום העצמאות"),
            (jerusalem, "יום ירושלים"),
        ):
            greg = heb_date.to_pydate()
            if greg.year == year:
                out[greg.isoformat()] = label
    return out


def refresh_holidays(month_key: str) -> int:
    """Populate the month's holidays from the Hebrew calendar."""
    from pyluach import dates as _hd

    year, month = (int(p) for p in month_key.split("-"))
    days = calendar_days(year, month)

    national = _national_days(year)

    found: dict[str, tuple[str, int]] = {}
    for day in range(1, days + 1):
        greg = date(year, month, day)
        heb = _hd.HebrewDate.from_pydate(greg)
        # israel=True, or the diaspora-only days land on the board: the eighth
        # day of Pesach and the second day of Shavuot are ordinary working days
        # here, and marking them closed the department for nothing.
        raw = heb.holiday(israel=True, hebrew=False, prefix_day=False)
        label = _TRACKED.get(raw) if raw else None
        if not label:
            continue
        found[greg.isoformat()] = (label, 0)
        eve = greg - timedelta(days=1)
        if eve.month == month and eve.isoformat() not in found:
            found[eve.isoformat()] = (f"ערב {label}", 1)

    # The civil memorial and independence days, which the Hebrew calendar
    # library does not carry. They do not take an eve.
    for date_key, label in national.items():
        if date_key[:7] == month_key:
            found[date_key] = (label, 0)

    with connect() as conn:
        conn.execute(
            "DELETE FROM holidays WHERE substr(date_key, 1, 7) = ?", (month_key,)
        )
        for date_key, (name, is_eve) in found.items():
            conn.execute(
                "INSERT OR REPLACE INTO holidays (date_key, name, is_eve) VALUES (?,?,?)",
                (date_key, name, is_eve),
            )
        conn.execute(
            """UPDATE shifts SET is_holiday =
                 (SELECT COUNT(*) FROM holidays h WHERE h.date_key = shifts.date_key) > 0
               WHERE month_key = ?""",
            (month_key,),
        )
        log(conn, "holidays.refresh", f"{month_key}: {len(found)}")
    return len(found)


def calendar_days(year: int, month: int) -> int:
    import calendar as _cal

    return _cal.monthrange(year, month)[1]


def list_holidays(month_key: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM holidays WHERE substr(date_key,1,7) = ? ORDER BY date_key",
            (month_key,),
        ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------
# Standing rules
# --------------------------------------------------------------------------


def list_rules() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT r.*, d.name AS doctor_name FROM doctor_rules r
               JOIN doctors d ON d.id = r.doctor_id
               ORDER BY d.name COLLATE NOCASE, r.kind, r.value"""
        ).fetchall()
    return [dict(r) for r in rows]


def add_rule(doctor_id: str, kind: str, value: str, hard: bool) -> str:
    rule_id = new_id()
    with connect() as conn:
        conn.execute(
            """INSERT INTO doctor_rules (id, doctor_id, kind, value, hard)
               VALUES (?,?,?,?,?)
               ON CONFLICT (doctor_id, kind, value) DO UPDATE SET hard = excluded.hard""",
            (rule_id, doctor_id, kind, value, 1 if hard else 0),
        )
        log(conn, "rule.add", f"{doctor_id} {kind}={value}")
    return rule_id


def delete_rule(rule_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM doctor_rules WHERE id = ?", (rule_id,))


def shift_duration_hours(start: str, end: str) -> float:
    """Length of a shift in hours, wrapping past midnight.

    A night shift runs 23:00 to 08:00 — subtracting naively gives minus fifteen
    hours, which would silently corrupt every workload figure downstream.
    """
    try:
        sh, sm = (int(p) for p in start.split(":"))
        eh, em = (int(p) for p in end.split(":"))
    except (ValueError, AttributeError):
        return 0.0
    minutes = (eh * 60 + em) - (sh * 60 + sm)
    if minutes <= 0:
        minutes += 24 * 60
    return round(minutes / 60, 2)


def list_shift_types() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM shift_types ORDER BY sort_order, key"
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["hours"] = shift_duration_hours(r["start_time"], r["end_time"])
        out.append(item)
    return out


def save_shift_types(items: list[dict]) -> None:
    with connect() as conn:
        for item in items:
            conn.execute(
                """UPDATE shift_types
                   SET label = ?, start_time = ?, end_time = ?
                   WHERE key = ?""",
                (
                    (item.get("label") or "").strip() or item["key"],
                    item.get("start_time", "08:00"),
                    item.get("end_time", "16:00"),
                    item["key"],
                ),
            )
        log(conn, "shift_types.save", ", ".join(i["key"] for i in items))


def get_settings() -> dict:
    with connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    out = {r["key"]: r["value"] for r in rows}
    return {
        "base_shifts_per_month": int(out.get("base_shifts_per_month", 11)),
        "max_consecutive_days": int(out.get("max_consecutive_days", 6)),
        "forbid_consecutive_nights": out.get("forbid_consecutive_nights", "1") == "1",
        "standard_workday_hours": float(out.get("standard_workday_hours", 8.6)),
    }


def save_settings(values: dict) -> None:
    with connect() as conn:
        for key, value in values.items():
            raw = "1" if value is True else "0" if value is False else str(value)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, raw),
            )
        log(conn, "settings.save", str(values))


# --------------------------------------------------------------------------
# Doctors
# --------------------------------------------------------------------------


def list_doctors(include_inactive: bool = True) -> list[dict]:
    sql = "SELECT * FROM doctors"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY is_active DESC, name COLLATE NOCASE"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql).fetchall()]


def upsert_doctor(payload: dict) -> str:
    doctor_id = payload.get("id") or new_id()
    fields = (
        doctor_id,
        (payload.get("name") or "").strip(),
        payload.get("phone", ""),
        payload.get("email", ""),
        payload.get("specialty", ""),
        payload.get("seniority", "junior"),
        float(payload.get("employment_pct", 1.0)),
        payload.get("max_nights_per_month") or None,
        1 if payload.get("is_active", True) else 0,
    )
    with connect() as conn:
        conn.execute(
            """INSERT INTO doctors
               (id, name, phone, email, specialty, seniority,
                employment_pct, max_nights_per_month, is_active)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT (id) DO UPDATE SET
                 name=excluded.name, phone=excluded.phone, email=excluded.email,
                 specialty=excluded.specialty, seniority=excluded.seniority,
                 employment_pct=excluded.employment_pct,
                 max_nights_per_month=excluded.max_nights_per_month,
                 is_active=excluded.is_active""",
            fields,
        )
        log(conn, "doctor.save", fields[1])
    return doctor_id


def delete_doctor(doctor_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM doctors WHERE id = ?", (doctor_id,))
        log(conn, "doctor.delete", doctor_id)


# --------------------------------------------------------------------------
# Unavailability
# --------------------------------------------------------------------------


def list_unavailability(month_key: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT u.*, d.name AS doctor_name FROM unavailability u
               JOIN doctors d ON d.id = u.doctor_id
               WHERE substr(u.date_key, 1, 7) = ?
               ORDER BY u.date_key, d.name COLLATE NOCASE""",
            (month_key,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_unavailability(doctor_id: str, start: str, end: str, reason: str, soft: bool) -> int:
    first = date.fromisoformat(start)
    last = date.fromisoformat(end or start)
    if last < first:
        first, last = last, first
    added = 0
    with connect() as conn:
        day = first
        while day <= last:
            conn.execute(
                """INSERT INTO unavailability (id, doctor_id, date_key, reason, soft)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT (doctor_id, date_key) DO UPDATE SET
                     reason = excluded.reason, soft = excluded.soft""",
                (new_id(), doctor_id, day.isoformat(), reason, 1 if soft else 0),
            )
            added += 1
            day += timedelta(days=1)
        log(conn, "unavailability.add", f"{doctor_id} {start}..{end}")
    return added


def delete_unavailability(row_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM unavailability WHERE id = ?", (row_id,))


# --------------------------------------------------------------------------
# Shifts & assignments
# --------------------------------------------------------------------------


def list_shifts(month_key: str) -> list[dict]:
    """Shifts with their effective hours already resolved.

    A shift may override its type's times for one day, so everything that reads
    a shift — the grid, the payroll hours, the CSV — has to agree on which times
    apply. Resolving it here means no caller has to remember the fallback.
    """
    types = {t["key"]: t for t in list_shift_types()}
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM shifts WHERE month_key = ? ORDER BY date_key, shift_type",
            (month_key,),
        ).fetchall()

    out = []
    for r in rows:
        s = dict(r)
        base = types.get(s["shift_type"], {})
        s["custom_time"] = bool(s.get("start_time") and s.get("end_time"))
        s["start_time"] = s.get("start_time") or base.get("start_time", "08:00")
        s["end_time"] = s.get("end_time") or base.get("end_time", "16:00")
        s["hours"] = shift_duration_hours(s["start_time"], s["end_time"])
        out.append(s)
    return out


def create_shift(date_key: str, shift_type: str, required: int, seniors: int) -> str:
    """Put a shift back on a day, or add one the template never created."""
    month_key = date_key[:7]
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM shifts WHERE date_key = ? AND shift_type = ?",
            (date_key, shift_type),
        ).fetchone()
        if row:
            return row["id"]
        shift_id = new_id()
        conn.execute(
            """INSERT INTO shifts
               (id, date_key, month_key, shift_type, required_doctors,
                required_seniors, is_holiday)
               VALUES (?,?,?,?,?,?,
                       (SELECT COUNT(*) FROM holidays h WHERE h.date_key = ?) > 0)""",
            (shift_id, date_key, month_key, shift_type,
             max(0, required), max(0, seniors), date_key),
        )
        log(conn, "shift.create", f"{date_key} {shift_type}")
    return shift_id


def set_shift_times(shift_id: str, start: str | None, end: str | None) -> None:
    """Override this one shift's hours, or clear back to the type's default."""
    with connect() as conn:
        conn.execute(
            "UPDATE shifts SET start_time = ?, end_time = ? WHERE id = ?",
            (start or None, end or None, shift_id),
        )
        log(conn, "shift.times", f"{shift_id}: {start or '-'}–{end or '-'}")


def list_assignments(month_key: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT a.*, s.date_key, s.shift_type, d.name AS doctor_name,
                      d.seniority
               FROM assignments a
               JOIN shifts s ON s.id = a.shift_id
               JOIN doctors d ON d.id = a.doctor_id
               WHERE a.month_key = ?""",
            (month_key,),
        ).fetchall()
    return [dict(r) for r in rows]


def build_month(month_key: str, template: dict) -> dict:
    """Create the month's shifts from a weekly pattern.

    Typing 90 shifts by hand is how a scheduling tool loses its user on day one.

    Zero in the template means "this department does not run that shift", so the
    shift is removed rather than skipped. Skipping it — which is what this did
    before — made turning a shift off impossible once the month had been built:
    the row was already there, nothing deleted it, and the night shift the user
    had just set to 0 stayed on the board. Assignments cascade with the shift,
    which is why the caller takes a restore point first.
    """
    year, month = (int(p) for p in month_key.split("-"))
    known = [t["key"] for t in list_shift_types()]
    day = date(year, month, 1)
    created = 0
    removed = 0
    with connect() as conn:
        while day.month == month:
            weekend = day.weekday() in (4, 5)
            spec_for_day = template.get("weekend" if weekend else "weekday", {})
            for shift_type in known:
                spec = spec_for_day.get(shift_type) or {}
                required = int(spec.get("required_doctors", 0))
                if required <= 0:
                    cur = conn.execute(
                        "DELETE FROM shifts WHERE date_key = ? AND shift_type = ?",
                        (day.isoformat(), shift_type),
                    )
                    removed += cur.rowcount
                    continue
                conn.execute(
                    """INSERT INTO shifts
                       (id, date_key, month_key, shift_type,
                        required_doctors, required_seniors, is_holiday)
                       VALUES (?,?,?,?,?,?,0)
                       ON CONFLICT (date_key, shift_type) DO UPDATE SET
                         required_doctors = excluded.required_doctors,
                         required_seniors = excluded.required_seniors""",
                    (
                        new_id(),
                        day.isoformat(),
                        month_key,
                        shift_type,
                        required,
                        int(spec.get("required_seniors", 0)),
                    ),
                )
                created += 1
            day += timedelta(days=1)
        log(conn, "month.build", f"{month_key}: +{created} -{removed}")
    return {"created": created, "removed": removed}


def save_restore_point(month_key: str, action: str) -> None:
    """Freeze the month so the next click can be taken back.

    The shifts are captured alongside the assignments because rebuilding a month
    can now delete a shift — and an assignment restored on its own would point
    at a shift that no longer exists, which the foreign key rejects outright.
    Undo has to put the board back, not just the names on it.
    """
    import json

    with connect() as conn:
        shifts = conn.execute(
            """SELECT id, date_key, shift_type, required_doctors, required_seniors,
                      is_holiday FROM shifts WHERE month_key = ?""",
            (month_key,),
        ).fetchall()
        rows = conn.execute(
            "SELECT shift_id, doctor_id, locked, by_algo FROM assignments WHERE month_key = ?",
            (month_key,),
        ).fetchall()
        payload = {
            "shifts": [dict(s) for s in shifts],
            "assignments": [dict(r) for r in rows],
        }
        conn.execute(
            "INSERT INTO restore_points (at, month_key, action, payload) VALUES (?,?,?,?)",
            (now_il().isoformat(timespec="seconds"), month_key, action,
             json.dumps(payload)),
        )
        conn.execute(
            """DELETE FROM restore_points WHERE month_key = ? AND id NOT IN
               (SELECT id FROM restore_points WHERE month_key = ?
                ORDER BY id DESC LIMIT 5)""",
            (month_key, month_key),
        )


def peek_restore_point(month_key: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, at, action FROM restore_points WHERE month_key = ? ORDER BY id DESC LIMIT 1",
            (month_key,),
        ).fetchone()
    return dict(row) if row else None


def undo_last(month_key: str) -> str | None:
    import json

    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM restore_points WHERE month_key = ? ORDER BY id DESC LIMIT 1",
            (month_key,),
        ).fetchone()
        if row is None:
            return None
        data = json.loads(row["payload"])
        # Restore points written before a rebuild could delete shifts are a bare
        # list of assignments. Those still restore, they just cannot put shifts
        # back — there is nothing recorded to put back.
        if isinstance(data, list):
            data = {"shifts": None, "assignments": data}

        conn.execute("DELETE FROM assignments WHERE month_key = ?", (month_key,))
        if data.get("shifts") is not None:
            # Re-created with their original ids, so the assignments below still
            # point at the right rows.
            conn.execute("DELETE FROM shifts WHERE month_key = ?", (month_key,))
            for s in data["shifts"]:
                conn.execute(
                    """INSERT INTO shifts
                       (id, date_key, month_key, shift_type, required_doctors,
                        required_seniors, is_holiday)
                       VALUES (?,?,?,?,?,?,?)""",
                    (s["id"], s["date_key"], month_key, s["shift_type"],
                     s["required_doctors"], s["required_seniors"], s["is_holiday"]),
                )

        live = {r["id"] for r in conn.execute(
            "SELECT id FROM shifts WHERE month_key = ?", (month_key,))}
        for item in data["assignments"]:
            if item["shift_id"] not in live:
                continue          # legacy payload: the shift is simply gone
            conn.execute(
                """INSERT OR IGNORE INTO assignments
                   (id, shift_id, doctor_id, month_key, locked, by_algo)
                   VALUES (?,?,?,?,?,?)""",
                (new_id(), item["shift_id"], item["doctor_id"], month_key,
                 item["locked"], item["by_algo"]),
            )
        conn.execute("DELETE FROM restore_points WHERE id = ?", (row["id"],))
        log(conn, "undo", row["action"])
        return row["action"]


def save_snapshot(month_key: str) -> None:
    """Freeze the current assignments so the next render can mark what moved."""
    with connect() as conn:
        conn.execute("DELETE FROM snapshots WHERE month_key = ?", (month_key,))
        conn.execute(
            """INSERT OR IGNORE INTO snapshots (month_key, shift_id, doctor_id)
               SELECT month_key, shift_id, doctor_id FROM assignments
               WHERE month_key = ?""",
            (month_key,),
        )


def get_snapshot(month_key: str) -> set[tuple[str, str]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT shift_id, doctor_id FROM snapshots WHERE month_key = ?", (month_key,)
        ).fetchall()
    return {(r["shift_id"], r["doctor_id"]) for r in rows}


def clear_month(month_key: str, keep_locked: bool) -> None:
    with connect() as conn:
        if keep_locked:
            conn.execute(
                "DELETE FROM assignments WHERE month_key = ? AND locked = 0", (month_key,)
            )
        else:
            conn.execute("DELETE FROM assignments WHERE month_key = ?", (month_key,))


def save_assignments(month_key: str, rows: list[tuple[str, str, bool]]) -> None:
    """rows: (shift_id, doctor_id, by_algo)"""
    with connect() as conn:
        for shift_id, doctor_id, by_algo in rows:
            conn.execute(
                """INSERT INTO assignments (id, shift_id, doctor_id, month_key, locked, by_algo)
                   VALUES (?,?,?,?,0,?)
                   ON CONFLICT (shift_id, doctor_id) DO NOTHING""",
                (new_id(), shift_id, doctor_id, month_key, 1 if by_algo else 0),
            )
        log(conn, "schedule.save", f"{month_key}: {len(rows)} שיבוצים")


class ShiftFull(Exception):
    """Target shift already has its full complement."""


def _capacity_left(conn, shift_id: str, ignore_assignment: str | None = None) -> int:
    shift = conn.execute(
        "SELECT required_doctors FROM shifts WHERE id = ?", (shift_id,)
    ).fetchone()
    if shift is None:
        return 0
    placed = conn.execute(
        "SELECT COUNT(*) AS n FROM assignments WHERE shift_id = ? AND id != ?",
        (shift_id, ignore_assignment or ""),
    ).fetchone()["n"]
    return shift["required_doctors"] - placed


def move_assignment(assignment_id: str, shift_id: str, doctor_id: str) -> None:
    with connect() as conn:
        # Without this a stray drag silently over-staffs one shift and strands
        # another, and the totals still add up so nothing looks wrong.
        if _capacity_left(conn, shift_id, assignment_id) <= 0:
            raise ShiftFull()
        row = conn.execute(
            "SELECT month_key FROM shifts WHERE id = ?", (shift_id,)
        ).fetchone()
        conn.execute(
            """UPDATE assignments
               SET shift_id = ?, doctor_id = ?, month_key = ?, by_algo = 0, locked = 1
               WHERE id = ?""",
            (shift_id, doctor_id, row["month_key"], assignment_id),
        )
        log(conn, "assignment.move", assignment_id)


def add_assignment(shift_id: str, doctor_id: str) -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT month_key FROM shifts WHERE id = ?", (shift_id,)
        ).fetchone()
        assignment_id = new_id()
        conn.execute(
            """INSERT INTO assignments (id, shift_id, doctor_id, month_key, locked, by_algo)
               VALUES (?,?,?,?,1,0)
               ON CONFLICT (shift_id, doctor_id) DO NOTHING""",
            (assignment_id, shift_id, doctor_id, row["month_key"]),
        )
        log(conn, "assignment.add", f"{shift_id}/{doctor_id}")
    return assignment_id


def delete_assignment(assignment_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
        log(conn, "assignment.delete", assignment_id)


def set_lock(assignment_id: str, locked: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE assignments SET locked = ? WHERE id = ?",
            (1 if locked else 0, assignment_id),
        )


def get_shift(shift_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM shifts WHERE id = ?", (shift_id,)).fetchone()
    return dict(row) if row else None


def delete_shift(shift_id: str) -> None:
    """Drop a single shift — a department that is not running that slot today.

    The build template can only speak in weekdays and weekends, so one-off
    closures (a holiday, a maintenance day, a quiet Friday) had no expression at
    all. Assignments cascade, which is why the caller takes a restore point.
    """
    with connect() as conn:
        conn.execute("DELETE FROM shifts WHERE id = ?", (shift_id,))
        log(conn, "shift.delete", shift_id)


def set_shift_requirement(shift_id: str, required: int, seniors: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE shifts SET required_doctors = ?, required_seniors = ? WHERE id = ?",
            (max(0, required), max(0, seniors), shift_id),
        )


# --------------------------------------------------------------------------
# Domain mapping
# --------------------------------------------------------------------------


def load_problem(month_key: str) -> Problem:
    cfg = get_settings()
    doctors = [
        Doctor(
            id=r["id"],
            name=r["name"],
            seniority=Seniority(r["seniority"]),
            employment_pct=r["employment_pct"],
            max_nights_per_month=r["max_nights_per_month"],
            is_active=bool(r["is_active"]),
        )
        for r in list_doctors()
    ]
    shifts = [
        Shift(
            id=r["id"],
            date=date.fromisoformat(r["date_key"]),
            shift_type=ShiftType(r["shift_type"]),
            required_doctors=r["required_doctors"],
            required_seniors=r["required_seniors"],
            is_holiday=bool(r["is_holiday"]),
        )
        for r in list_shifts(month_key)
    ]

    hard, soft = [], []
    for r in list_unavailability(month_key):
        when = date.fromisoformat(r["date_key"])
        if r["soft"]:
            soft.append(Preference(r["doctor_id"], when))
        else:
            hard.append(Unavailability(r["doctor_id"], when, r["reason"] or ""))

    locked = [
        LockedAssignment(r["shift_id"], r["doctor_id"])
        for r in list_assignments(month_key)
        if r["locked"]
    ]

    # Standing rules expand into concrete (doctor, shift) pairs for this month.
    # Weekday values are 0=Sunday, matching how the interface presents the
    # Israeli week; Python's weekday() starts on Monday, hence the shift.
    blocked, discouraged = set(), set()
    holiday_days = {h["date_key"] for h in list_holidays(month_key)}
    for rule in list_rules():
        for s in shifts:
            hit = False
            if rule["kind"] == "weekday":
                hit = str((s.date.weekday() + 1) % 7) == rule["value"]
            elif rule["kind"] == "shift_type":
                hit = s.shift_type.value == rule["value"]
            elif rule["kind"] == "holiday":
                hit = s.date.isoformat() in holiday_days
            if hit:
                target = blocked if rule["hard"] else discouraged
                target.add((rule["doctor_id"], s.id))

    return Problem(
        doctors=doctors,
        shifts=shifts,
        unavailability=hard,
        preferences=soft,
        locked=locked,
        previous=get_snapshot(month_key),
        blocked=blocked,
        discouraged=discouraged,
        config=SolverConfig(
            base_shifts_per_month=cfg["base_shifts_per_month"],
            max_consecutive_days=cfg["max_consecutive_days"],
            forbid_consecutive_nights=cfg["forbid_consecutive_nights"],
            max_time_seconds=20.0,
        ),
    )


def backup() -> Path:
    """A single machine is a single point of failure. Copy before every risky
    operation and on startup, and keep the last 30."""
    folder = data_dir() / "backups"
    folder.mkdir(exist_ok=True)
    stamp = now_il().strftime("%Y%m%d-%H%M%S")
    target = folder / f"medshift-{stamp}.db"
    with connect() as conn:
        dest = sqlite3.connect(target)
        conn.backup(dest)
        dest.close()

    old = sorted(folder.glob("medshift-*.db"))[:-30]
    for path in old:
        path.unlink(missing_ok=True)
    return target
