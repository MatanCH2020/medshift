"""Render a solved month as an HTML rota.

Not the product UI — a way to look at what the solver actually produced and
judge whether it reads like a schedule a department would accept.

    python preview.py   ->   preview.html
"""

from __future__ import annotations

import html
from collections import defaultdict
from datetime import date, timedelta

from demo import DAYS, MONTH, YEAR, build_doctors, build_shifts, build_vacations
from scheduler import Preference, Problem, Seniority, ShiftType, SolverConfig, solve

HEB_DAYS = ["ב׳", "ג׳", "ד׳", "ה׳", "ו׳", "ש׳", "א׳"]
COLUMNS = [
    (ShiftType.MORNING, "בוקר", "morning"),
    (ShiftType.EVENING, "ערב", "evening"),
    (ShiftType.NIGHT, "לילה", "night"),
]

CSS = """
:root {
  --bg:#f4f6f8; --card:#ffffff; --sunk:#eef1f5;
  --ink:#111a22; --muted:#5c6b7a; --faint:#93a1af;
  --line:#dde3ea; --rule:#c9d3dd;
  --weekend:#f2f4f0;
  --morning:#c8860d; --evening:#2264c4; --night:#5b3cc4;
  --ok:#0f7040; --alert:#b02418; --alert-bg:#fbeae8;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg:#0e1317; --card:#151d24; --sunk:#111920;
    --ink:#e7eef5; --muted:#93a3b2; --faint:#66768a;
    --line:#232f3a; --rule:#31404e;
    --weekend:#181d19;
    --morning:#e0a52b; --evening:#5b9bf0; --night:#9d7ef0;
    --ok:#4ec98a; --alert:#f08a80; --alert-bg:#2a1815;
  }
}
:root[data-theme="dark"] {
  --bg:#0e1317; --card:#151d24; --sunk:#111920;
  --ink:#e7eef5; --muted:#93a3b2; --faint:#66768a;
  --line:#232f3a; --rule:#31404e;
  --weekend:#181d19;
  --morning:#e0a52b; --evening:#5b9bf0; --night:#9d7ef0;
  --ok:#4ec98a; --alert:#f08a80; --alert-bg:#2a1815;
}
:root[data-theme="light"] {
  --bg:#f4f6f8; --card:#ffffff; --sunk:#eef1f5;
  --ink:#111a22; --muted:#5c6b7a; --faint:#93a1af;
  --line:#dde3ea; --rule:#c9d3dd;
  --weekend:#f2f4f0;
  --morning:#c8860d; --evening:#2264c4; --night:#5b3cc4;
  --ok:#0f7040; --alert:#b02418; --alert-bg:#fbeae8;
}

* { box-sizing:border-box; }
body {
  margin:0; padding:32px 20px 64px; background:var(--bg); color:var(--ink);
  font-family:"Segoe UI","Noto Sans Hebrew",Arial,sans-serif; direction:rtl;
  font-size:14px; line-height:1.5;
  -webkit-font-smoothing:antialiased;
}
.wrap { max-width:1120px; margin:0 auto; display:flex; flex-direction:column; gap:28px; }
.eyebrow {
  font-size:11px; letter-spacing:.14em; color:var(--faint);
  margin:0 0 8px;
}
h1 { font-size:27px; font-weight:650; margin:0 0 6px; letter-spacing:-.01em; text-wrap:balance; }
h2 { font-size:17px; font-weight:650; margin:0 0 4px; letter-spacing:-.005em; }
.sub { color:var(--muted); font-size:13px; margin:0; }
section { display:flex; flex-direction:column; gap:12px; }

.strip { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:1px;
         background:var(--line); border:1px solid var(--line); border-radius:12px; overflow:hidden; }
.stat { background:var(--card); padding:14px 18px; }
.stat .n { font-size:25px; font-weight:650; font-variant-numeric:tabular-nums; letter-spacing:-.02em; }
.stat .l { font-size:11.5px; color:var(--muted); margin-top:2px; }
.n.ok { color:var(--ok); } .n.bad { color:var(--alert); }

.scroll { overflow-x:auto; border:1px solid var(--line); border-radius:12px; background:var(--card); }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { padding:9px 12px; text-align:right; border-bottom:1px solid var(--line); vertical-align:top; }
tbody tr:last-child td { border-bottom:0; }
thead th {
  background:var(--sunk); font-size:11px; font-weight:600; color:var(--muted);
  letter-spacing:.05em; border-bottom:1px solid var(--rule); white-space:nowrap;
  position:sticky; top:0;
}
tr.we { background:var(--weekend); }
td.day { white-space:nowrap; font-variant-numeric:tabular-nums; width:104px; color:var(--muted); }
td.day b { color:var(--ink); font-weight:600; }
.docs { line-height:1.65; }
.docs.empty { color:var(--faint); }
.sr { font-weight:650; }
.sr::after { content:"★"; color:var(--morning); font-size:10px; margin-right:3px; vertical-align:2px; }
.away { color:var(--muted); font-size:12.5px; }

td.shift { border-right:3px solid transparent; }
td.s-morning { border-right-color:var(--morning); }
td.s-evening { border-right-color:var(--evening); }
td.s-night   { border-right-color:var(--night); }

.tag { display:inline-block; width:9px; height:9px; border-radius:2px; margin-left:7px; vertical-align:0; }
.t-morning{background:var(--morning);} .t-evening{background:var(--evening);} .t-night{background:var(--night);}

.hole { display:inline-block; background:var(--alert-bg); color:var(--alert);
        border-radius:5px; padding:1px 8px; font-size:11.5px; font-weight:600; }
.num { font-variant-numeric:tabular-nums; text-align:center; white-space:nowrap; }
.target { color:var(--faint); font-weight:400; }
.chip { display:inline-block; min-width:34px; padding:1px 7px; border-radius:20px;
        font-size:11px; font-weight:600; font-variant-numeric:tabular-nums; }
.chip.on { color:var(--ok); background:color-mix(in srgb, var(--ok) 12%, transparent); }
.chip.off { color:var(--alert); background:var(--alert-bg); }

.note { background:var(--alert-bg); color:var(--alert); border-radius:10px;
        padding:12px 16px; font-size:13px; line-height:1.6; }
.legend { display:flex; flex-wrap:wrap; gap:18px; font-size:12px; color:var(--muted); }
"""


def esc(s: str) -> str:
    return html.escape(str(s))


def build() -> str:
    problem = Problem(
        doctors=build_doctors(),
        shifts=build_shifts(),
        unavailability=build_vacations(),
        preferences=[Preference("d6", date(YEAR, MONTH, 15))],
        config=SolverConfig(base_shifts_per_month=11, max_time_seconds=60),
    )
    sol = solve(problem)

    names = {d.id: d.name for d in problem.doctors}
    seniors = {d.id for d in problem.doctors if d.seniority == Seniority.SENIOR}
    shift_by_id = {s.id: s for s in problem.shifts}

    cell: dict[tuple[date, ShiftType], list[str]] = defaultdict(list)
    for a in sol.assignments:
        cell[(a.date, a.shift_type)].append(a.doctor_id)

    holes: dict[tuple[date, ShiftType], int] = {}
    for g in sol.gaps:
        if g.missing_doctors:
            holes[(g.date, g.shift_type)] = g.missing_doctors

    vac = defaultdict(list)
    for u in problem.unavailability:
        vac[u.date].append(names.get(u.doctor_id, u.doctor_id))

    out = [f"<style>{CSS}</style><div class='wrap'>"]
    out.append("<h1>MedShift — לוח תורנויות אוגוסט 2026</h1>")
    out.append(
        f"<div class='sub'>מחלקה לדוגמה · {len(problem.doctors)} רופאים · "
        f"נפתר ב-{sol.solve_seconds} שניות ({esc(sol.status.value)})</div>"
    )

    missing = sol.total_missing_doctors
    cards = [
        (len(problem.shifts), "משמרות בחודש", ""),
        (len(sol.assignments), "שיבוצים", ""),
        (missing, "תקנים בחוסר", "ok" if missing == 0 else "bad"),
        (len(problem.unavailability), "ימי היעדרות", ""),
        (f"{sol.solve_seconds}s", "זמן חישוב", ""),
    ]
    out.append("<div class='cards'>")
    for n, label, cls in cards:
        out.append(f"<div class='card'><div class='n {cls}'>{esc(n)}</div>"
                   f"<div class='l'>{esc(label)}</div></div>")
    out.append("</div>")

    for w in sol.warnings:
        out.append(f"<div class='warn'>⚠️ {esc(w)}</div>")

    out.append(
        "<div class='legend'>"
        "<span><i class='tag t-morning'></i> בוקר</span>"
        "<span><i class='tag t-evening'></i> ערב</span>"
        "<span><i class='tag t-night'></i> לילה</span>"
        "<span>★ = רופא בכיר</span>"
        "</div>"
    )

    # ---- the rota -------------------------------------------------------
    out.append("<div class='scroll'><table><thead><tr><th>תאריך</th>")
    for _, label, key in COLUMNS:
        out.append(f"<th><i class='tag t-{key}'></i>{esc(label)}</th>")
    out.append("<th>בחופשה</th></tr></thead><tbody>")

    for day in range(1, DAYS + 1):
        when = date(YEAR, MONTH, day)
        weekend = when.weekday() in (4, 5)
        out.append(f"<tr class='{'we' if weekend else ''}'>")
        out.append(f"<td class='day'>{day:02d}/{MONTH:02d} · {HEB_DAYS[when.weekday()]}</td>")
        for stype, _, key in COLUMNS:
            docs = cell.get((when, stype), [])
            parts = [
                f"<span class='{'sr' if i in seniors else ''}'>{esc(names[i])}</span>"
                for i in sorted(docs, key=lambda i: (i not in seniors, names[i]))
            ]
            n_missing = holes.get((when, stype), 0)
            if n_missing:
                parts.append(f"<span class='hole'>חסרים {n_missing}</span>")
            out.append(f"<td class='docs'>{'<br>'.join(parts) or '—'}</td>")
        out.append(f"<td class='docs' style='color:var(--muted)'>"
                   f"{'<br>'.join(esc(n) for n in vac.get(when, [])) or '—'}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")

    # ---- fairness -------------------------------------------------------
    out.append("<h1 style='font-size:18px'>חלוקת עומסים</h1>")
    out.append("<div class='sub'>היעד מחושב לפי אחוז משרה. מקומות שמורים לבכירים "
               "מתחלקים בין בכירים בלבד.</div>")
    out.append("<div class='scroll'><table><thead><tr>"
               "<th>רופא</th><th class='num'>משרה</th><th class='num'>סה״כ</th>"
               "<th class='num'>יעד</th><th class='num'>לילות</th><th class='num'>יעד</th>"
               "<th class='num'>סופ״ש</th><th class='num'>יעד</th>"
               "</tr></thead><tbody>")
    pct = {d.id: d.employment_pct for d in problem.doctors}
    for s in sol.stats:
        star = " ★" if s.doctor_id in seniors else ""
        out.append(
            f"<tr><td>{esc(s.name)}{star}</td>"
            f"<td class='num'>{int(pct[s.doctor_id] * 100)}%</td>"
            f"<td class='num'><b>{s.total_shifts}</b></td>"
            f"<td class='num' style='color:var(--muted)'>{s.target_total}</td>"
            f"<td class='num'><b>{s.nights}</b></td>"
            f"<td class='num' style='color:var(--muted)'>{s.target_nights}</td>"
            f"<td class='num'><b>{s.weekends}</b></td>"
            f"<td class='num' style='color:var(--muted)'>{s.target_weekends}</td></tr>"
        )
    out.append("</tbody></table></div></div>")
    return "".join(out)


if __name__ == "__main__":
    with open("preview.html", "w", encoding="utf-8") as fh:
        fh.write(build())
    print("wrote preview.html")
