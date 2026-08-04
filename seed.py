"""Load a realistic department so the app has something to show on first run.

    python seed.py
"""

from __future__ import annotations

from datetime import date

from app import store

NAMES = [
    ("כהן", "senior", 1.0), ("לוי", "junior", 1.0), ("ישראלי", "junior", 1.0),
    ("אברהם", "senior", 1.0), ("מזרחי", "junior", 1.0), ("פרץ", "junior", 1.0),
    ("ביטון", "senior", 0.5), ("דהן", "junior", 1.0), ("אזולאי", "junior", 1.0),
    ("גבאי", "senior", 1.0), ("שרון", "junior", 1.0), ("אדרי", "junior", 1.0),
    ("חדד", "senior", 1.0), ("בן דוד", "junior", 0.5), ("נחום", "junior", 1.0),
    ("אוחיון", "senior", 1.0), ("טל", "junior", 1.0), ("רוזן", "junior", 1.0),
    ("שפירא", "senior", 1.0), ("וייס", "junior", 1.0),
]

TEMPLATE = {
    "weekday": {
        "morning": {"required_doctors": 3, "required_seniors": 0},
        "evening": {"required_doctors": 2, "required_seniors": 0},
        "night": {"required_doctors": 2, "required_seniors": 1},
    },
    "weekend": {
        "morning": {"required_doctors": 2, "required_seniors": 1},
        "evening": {"required_doctors": 2, "required_seniors": 1},
        "night": {"required_doctors": 2, "required_seniors": 1},
    },
}

MONTH = "2026-08"


def main() -> None:
    store.init()
    if store.list_doctors():
        print("כבר קיימים רופאים — לא בוצע שינוי.")
        return

    ids = []
    for i, (name, seniority, pct) in enumerate(NAMES, start=1):
        ids.append(
            store.upsert_doctor(
                {
                    "name": f'ד"ר {name}',
                    "seniority": seniority,
                    "employment_pct": pct,
                    "specialty": "ילדים",
                    "phone": f"+9725012345{i:02d}",
                    "max_nights_per_month": 5,
                    "is_active": True,
                }
            )
        )

    store.add_unavailability(ids[2], "2026-08-10", "2026-08-16", "חופשה שנתית", False)
    store.add_unavailability(ids[10], "2026-08-20", "2026-08-24", "כנס", False)
    for idx, day in [(4, 4), (7, 18), (15, 9), (1, 27)]:
        store.add_unavailability(ids[idx], f"2026-08-{day:02d}", "", "אישי", False)
    store.add_unavailability(ids[5], "2026-08-15", "", "בקשה אישית", True)

    result = store.build_month(MONTH, TEMPLATE)
    print(f"נוצרו {len(ids)} רופאים ו-{result['created']} משמרות לחודש {MONTH}.")
    print("הרץ: python run.py")


if __name__ == "__main__":
    main()
