'use strict';

const HEB_DOW = ['א׳', 'ב׳', 'ג׳', 'ד׳', 'ה׳', 'ו׳', 'ש׳'];
const HEB_DOW_FULL = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת'];
const HEB_MONTHS = ['ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני',
  'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר', 'דצמבר'];
// Replaced from the server on load — shift hours are configurable, so nothing
// in the interface may hard-code them.
let TYPES = [
  { key: 'morning', label: 'בוקר', start_time: '08:00', end_time: '16:00', hours: 8 },
  { key: 'evening', label: 'ערב', start_time: '16:00', end_time: '23:00', hours: 7 },
  { key: 'night', label: 'לילה', start_time: '23:00', end_time: '08:00', hours: 9 },
];
const span = (t) => `${t.start_time}–${t.end_time}`;

/* `<input type="time">` renders in the browser's UI locale, so an English
   Chrome shows 1:00 PM no matter what the page language says and there is no
   attribute to override it. A plain text field with strict validation is the
   only way to guarantee a 24-hour clock on every machine. */
function timeField(prop, key, value) {
  return `<input type="text" class="tfield" dir="ltr" inputmode="numeric" maxlength="5"
    pattern="([01][0-9]|2[0-3]):[0-5][0-9]" placeholder="HH:MM"
    data-tp="${prop}" data-key="${key}" value="${value}"
    title="שעה בפורמט 24 שעות, למשל 23:00">`;
}

function normalizeTime(raw) {
  const digits = String(raw).replace(/\D/g, '').slice(0, 4);
  if (digits.length < 3) return null;
  const h = Number(digits.length === 3 ? digits.slice(0, 1) : digits.slice(0, 2));
  const m = Number(digits.slice(-2));
  if (h > 23 || m > 59) return null;
  return `${pad(h)}:${pad(m)}`;
}

// Typing "2300" or "23.00" settles into 23:00 on blur.
document.addEventListener('blur', (e) => {
  if (!e.target.classList?.contains('tfield')) return;
  const fixed = normalizeTime(e.target.value);
  if (fixed) e.target.value = fixed;
  e.target.setCustomValidity(fixed ? '' : 'שעה לא תקינה');
}, true);
const VIEW_TITLES = {
  rota: 'לוח תורנויות', doctors: 'סגל רופאים', absence: 'היעדרויות',
  rules: 'כללים קבועים', fair: 'חלוקת עומסים', settings: 'הגדרות',
};
const RULE_KIND_HE = { weekday: 'יום בשבוע', shift_type: 'סוג משמרת', holiday: 'חגים' };

/** The month the app opens on.
 *
 * This was pinned to a literal, so the app kept opening on the same month
 * forever — correct only for as long as that month lasted. A rota manager
 * opens the tool to work on a month, and it should be the one they are in. */
function currentMonthKey() {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
}

const state = {
  month: null, data: null, doctors: [], absence: [],
  dragging: null, scope: 'week', week: 0, filter: '',
};

const $ = (s) => document.querySelector(s);
const pad = (n) => String(n).padStart(2, '0');
const dateKey = (day) => `${state.month}-${pad(day)}`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = (name, extra = '') => `<svg class="icon ${extra}" aria-hidden="true"><use href="#ic-${name}"/></svg>`;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = 'הפעולה נכשלה';
    try { const j = await res.json(); msg = j.detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(msg, bad = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'on' + (bad ? ' bad' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ''; }, bad ? 7000 : 3400);
}

// ---------------------------------------------------------------- loading

async function loadAll() {
  const [doctors, data, absence] = await Promise.all([
    api('/api/doctors'),
    api(`/api/month/${state.month}`),
    api(`/api/unavailability/${state.month}`),
  ]);
  state.doctors = doctors;
  state.data = data;
  state.absence = absence;
  if (data.shift_types?.length) TYPES = data.shift_types;
  state.week = Math.min(state.week, monthWeeks().length - 1);
  renderAll();
}

function renderAll() {
  renderHeader();
  renderKpis();
  renderAttention();
  renderNotes();
  renderRota();
  renderDoctors();
  renderAbsence();
  renderRules();
  renderFair();
  renderSettings();

  const undo = state.data.undo;
  $('#btnUndo').disabled = !undo;
  $('#btnUndo').title = undo ? `בטל: ${undo.action} (${undo.at.replace('T', ' ')})` : 'אין פעולה לביטול';
  $('#btnHoursCsv').href = `/api/month/${state.month}/hours.csv`;
}

const activeDoctors = () => state.doctors.filter((d) => d.is_active);

function shiftsByDate() {
  const map = {};
  for (const s of state.data.shifts) (map[s.date_key] ||= {})[s.shift_type] = s;
  return map;
}

function unavailableSet() {
  const map = {};
  for (const [day, ids] of Object.entries(state.data.unavailable || {})) map[day] = new Set(ids);
  return map;
}

/** Calendar weeks of the month, Sunday-start, clipped to the month.
 *
 * Strictly Sunday to Saturday, so a week is never longer than seven days.
 * Short stubs at either end used to be folded into the neighbouring week to
 * avoid opening on a one-row screen — but that produced an eight-day "week",
 * and a week that is not a week is worse than a short one. A month simply does
 * not always start on a Sunday; the first and last rows are partial, the way
 * they are on any wall calendar. */
function monthWeeks() {
  const [y, m] = state.month.split('-').map(Number);
  const weeks = [];
  let current = [];
  for (let day = 1; day <= state.data.days; day++) {
    if (new Date(y, m - 1, day).getDay() === 0 && current.length) {
      weeks.push(current);
      current = [];
    }
    current.push(day);
  }
  if (current.length) weeks.push(current);
  return weeks;
}

/** Hebrew has no "1 items" — a bare count in front of a plural reads wrong. */
function count(n, one, many) {
  return n === 1 ? one : `${n} ${many}`;
}

function visibleDays() {
  if (state.scope === 'month') return Array.from({ length: state.data.days }, (_, i) => i + 1);
  const weeks = monthWeeks();
  return weeks[Math.min(state.week, weeks.length - 1)] || [];
}

// ---------------------------------------------------------------- header

function renderHeader() {
  const [y, m] = state.month.split('-').map(Number);
  $('#monthLabel').textContent = `${HEB_MONTHS[m - 1]} ${y}`;
  $('#view-rota').dataset.printTitle = `${HEB_MONTHS[m - 1]} ${y}`;

  const weeks = monthWeeks();
  const days = visibleDays();
  // Spelling out how many days each option covers is what tells the manager
  // the two options differ at all — the grid itself only ever shows the first
  // few rows, so the difference is otherwise below the fold.
  const weekDays = weeks[Math.min(state.week, weeks.length - 1)] || [];
  $('#segWeekN').textContent = `· ${count(weekDays.length, 'יום אחד', 'ימים')}`;
  $('#segMonthN').textContent = `· ${count(state.data.days, 'יום אחד', 'ימים')}`;
  document.querySelectorAll('#scopeSeg button').forEach((b) =>
    b.setAttribute('aria-pressed', String(b.dataset.scope === state.scope)));

  $('#weekNav').style.display = state.scope === 'week' ? 'flex' : 'none';
  if (days.length) {
    // A month rarely starts on a Sunday, so the first and last rows are partial.
    // "01–01/08" for a single day reads as a mistake; show the one date.
    const range = days.length === 1
      ? `${pad(days[0])}/${pad(m)}`
      : `${pad(days[0])}–${pad(days[days.length - 1])}/${pad(m)}`;
    $('#weekLabel').innerHTML =
      `שבוע ${state.week + 1} מתוך ${weeks.length} · <span class="ltr">${range}</span>`;
  }
  $('#btnPrevWeek').disabled = state.week === 0;
  $('#btnNextWeek').disabled = state.week >= weeks.length - 1;

  const sel = $('#docFilter');
  const keep = state.filter;
  sel.innerHTML = '<option value="">כל הרופאים</option>' +
    activeDoctors().map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join('');
  sel.value = keep;
}

/** The numbers describe whatever the grid is currently showing.
 *
 * Month-wide figures under a week-scoped grid were the single most misleading
 * thing on the screen: the manager read "43/93 staffed" while looking at seven
 * days, and switching the scope changed nothing on screen — the grid grew
 * below the fold and every number stayed put. Scoping them means the switch
 * visibly reports on a different set of days, which is what it actually does. */
function renderKpis() {
  const days = new Set(visibleDays().map((day) => dateKey(day)));
  const inScope = state.scope === 'month'
    ? state.data.shifts
    : state.data.shifts.filter((s) => days.has(s.date_key));
  const absence = state.scope === 'month'
    ? state.absence
    : state.absence.filter((a) => days.has(a.date_key));

  // Counted per shift, not as a grand total: summing assignments against
  // summed requirements nets an under-staffed shift against an over-staffed
  // one and reports a perfect score while both are wrong.
  const exact = inScope.filter((s) => !s.missing_doctors && !s.extra_doctors).length;
  const off = inScope.length - exact;
  const locked = inScope.reduce((a, s) => a + s.assignments.filter((x) => x.locked).length, 0);
  const scopeWord = state.scope === 'month' ? 'בחודש' : 'בשבוע זה';

  const cards = [
    [`${exact}/${inScope.length}`, `משמרות מאוישות כנדרש ${scopeWord}`, off ? 'bad' : 'good'],
    [activeDoctors().length, 'רופאים פעילים', ''],
    [locked, `שיבוצים נעולים ${scopeWord}`, ''],
    [absence.length, `ימי היעדרות ${scopeWord}`, ''],
  ];
  $('#kpis').innerHTML = cards
    .map(([n, l, cls]) => `<div class="kpi"><div class="n ${cls}">${n}</div><div class="l">${l}</div></div>`)
    .join('');
}

/** What needs attention right now, each item jumping to the offending cell. */
function renderAttention() {
  const un = unavailableSet();
  const gaps = [], noSenior = [], conflicts = [], over = [];
  let changed = 0;

  for (const s of state.data.shifts) {
    if (s.missing_doctors) gaps.push(s);
    if (s.extra_doctors) over.push(s);
    if (s.missing_seniors) noSenior.push(s);
    const blocked = un[s.date_key];
    for (const a of s.assignments) {
      if (a.is_new) changed++;
      if (blocked && blocked.has(a.doctor_id)) conflicts.push(s);
    }
  }

  const flags = [];
  if (gaps.length) flags.push(['bad', 'alert',
    count(gaps.length, 'משמרת אחת ללא איוש מלא', 'משמרות ללא איוש מלא'), gaps[0]]);
  if (over.length) flags.push(['warn', 'alert',
    count(over.length, 'משמרת אחת עם עודף רופאים', 'משמרות עם עודף רופאים'), over[0]]);
  if (conflicts.length) flags.push(['bad', 'alert',
    count(conflicts.length, 'התנגשות אחת עם היעדרות', 'התנגשויות עם היעדרות'), conflicts[0]]);
  if (noSenior.length) flags.push(['warn', 'alert',
    count(noSenior.length, 'משמרת אחת ללא בכיר', 'משמרות ללא בכיר'), noSenior[0]]);
  if (changed) flags.push(['info', 'zap',
    count(changed, 'שיבוץ אחד השתנה בהרצה האחרונה', 'שיבוצים השתנו בהרצה האחרונה'), null]);

  const box = $('#attention');
  if (!flags.length) {
    box.innerHTML = state.data.shifts.length
      ? `<span class="flag ok">${icon('check', 'icon-sm')} הלוח מלא ותקין — אין פריטים שדורשים טיפול</span>`
      : '';
    return;
  }
  box.innerHTML = '<span class="lead">דורש טיפול:</span>' + flags.map(([kind, ic, text, shift], i) =>
    `<button class="flag ${kind}" data-jump="${shift ? shift.id : ''}" data-i="${i}">
       ${icon(ic, 'icon-sm')} ${text}</button>`).join('');
}

$('#attention').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-jump]');
  if (!btn || !btn.dataset.jump) return;
  jumpToShift(btn.dataset.jump);
});

function jumpToShift(shiftId) {
  const shift = state.data.shifts.find((s) => s.id === shiftId);
  if (!shift) return;
  const day = Number(shift.date_key.slice(-2));
  if (state.scope === 'week') {
    const idx = monthWeeks().findIndex((w) => w.includes(day));
    if (idx >= 0 && idx !== state.week) { state.week = idx; renderHeader(); renderKpis(); renderRota(); }
  }
  const cell = document.querySelector(`[data-drop="${shiftId}"]`);
  if (!cell) return;
  cell.scrollIntoView({ block: 'center', behavior: 'smooth' });
  cell.classList.remove('jump');
  void cell.offsetWidth;
  cell.classList.add('jump');
}

function renderNotes() {
  const notes = [];
  if (!state.data.shifts.length) {
    notes.push(['warn', 'עדיין לא הוגדרו משמרות לחודש זה. לחץ «בנה חודש» כדי ליצור אותן מתבנית שבועית.']);
  }
  if (!activeDoctors().length) {
    notes.push(['bad', 'אין רופאים פעילים. הוסף את הסגל במסך «רופאים».']);
  }
  $('#notes').innerHTML = notes.map(([k, t]) => `<div class="note ${k}">${t}</div>`).join('');
}

// ---------------------------------------------------------------- rota

function renderRota() {
  const table = $('#rota');
  const [y, m] = state.month.split('-').map(Number);
  const byDate = shiftsByDate();
  const un = unavailableSet();
  const docName = Object.fromEntries(state.doctors.map((d) => [d.id, d.name]));
  const days = visibleDays();

  const counts = {};
  for (const t of TYPES) {
    const pool = state.data.shifts.filter((s) => s.shift_type === t.key);
    counts[t.key] = pool.length ? Math.max(...pool.map((s) => s.required_doctors)) : 0;
  }

  // A department that does not run a shift should not be looking at a column of
  // dashes all month. The type still exists in settings — it just has nothing
  // scheduled here. Before any month is built, show them all so the empty grid
  // still explains its own shape.
  const shown = state.data.shifts.length
    ? TYPES.filter((t) => state.data.shifts.some((s) => s.shift_type === t.key))
    : TYPES;

  let html = '<thead><tr><th class="corner">יום</th>';
  for (const t of shown) {
    html += `<th><span class="th-main">${esc(t.label)}</span>
      עד ${counts[t.key]} רופאים · <span class="ltr">${span(t)}</span> · ${t.hours} ש׳</th>`;
  }
  html += '<th><span class="th-main">נעדרים</span>חסימות ובקשות</th></tr></thead><tbody>';

  for (const day of days) {
    const key = dateKey(day);
    const dow = new Date(y, m - 1, day).getDay();
    const we = dow === 5 || dow === 6;
    const hol = (state.data.holidays || {})[key];
    html += `<tr class="${we || hol ? 'we' : ''}">`;
    html += `<td class="daycell"><span class="dnum ltr">${pad(day)}/${pad(m)}</span>
             <div class="dow">יום ${HEB_DOW_FULL[dow]}</div>
             ${hol ? `<div class="hol">${esc(hol.name)}</div>` : ''}</td>`;

    for (const t of shown) {
      // data-label carries the column heading down into each cell, so the
      // narrow-width stacked layout can show it without a second render path.
      const label = `${t.label} · ${span(t)}`;
      const s = (byDate[key] || {})[t.key];
      if (!s) {
        // A day without this shift used to be a dash, which left a cancelled
        // shift with no way back except rebuilding the whole month.
        html += `<td class="slotcell s-${t.key}" data-label="${label}">
          <button class="slot-empty add-shift" data-act="shift-add"
                  data-date="${key}" data-type="${t.key}"
                  title="הוסף משמרת ${esc(t.label)} ב-${pad(day)}/${pad(m)}">
            ${icon('plus', 'icon-sm')} הוסף משמרת</button></td>`;
        continue;
      }
      const blocked = un[key] || new Set();
      let slots = '';
      for (const a of s.assignments) {
        const bad = blocked.has(a.doctor_id);
        const dim = state.filter && a.doctor_id !== state.filter;
        const senior = a.seniority === 'senior';
        slots += `<span class="chip ${senior ? 'sr' : ''} ${a.locked ? 'locked' : ''} ${bad ? 'conflict' : ''} ${dim ? 'dimmed' : ''}"
            data-aid="${a.id}" data-sid="${s.id}" data-did="${a.doctor_id}">
          ${a.is_new ? '<i class="newdot" title="השתנה בהרצה האחרונה"></i>' : ''}
          ${senior ? icon('star', 'icon-sm star') : ''}
          ${a.locked ? icon('lock', 'icon-sm lockmark') : ''}
          <span class="nm" draggable="true" title="${bad ? 'מתנגש עם היעדרות — גרור כדי להעביר' : 'גרור כדי להעביר'}">${esc(docName[a.doctor_id] || '—')}</span>
          <span class="acts">
            <button class="lk" data-act="lock" data-aid="${a.id}" data-locked="${a.locked}"
              title="${a.locked ? 'שחרר נעילה' : 'נעל שיבוץ'}" aria-label="${a.locked ? 'שחרר נעילה' : 'נעל שיבוץ'}">
              ${icon(a.locked ? 'lock' : 'unlock', 'icon-sm')}</button>
            <button class="rm" data-act="del" data-aid="${a.id}"
              title="הסר מהמשמרת" aria-label="הסר מהמשמרת">${icon('x', 'icon-sm')}</button>
          </span></span>`;
      }
      for (let i = 0; i < s.missing_doctors; i++) {
        slots += `<button class="slot-empty need" data-act="add" data-sid="${s.id}" data-date="${key}">
          ${icon('alert', 'icon-sm')} חסר רופא</button>`;
      }
      if (!s.missing_doctors) {
        slots += `<button class="slot-empty" data-act="add" data-sid="${s.id}" data-date="${key}">
          ${icon('plus', 'icon-sm')} הוסף</button>`;
      }
      const notes = [];
      if (s.missing_seniors > 0) notes.push('חסר רופא בכיר');
      if (s.extra_doctors > 0) notes.push(`עודף ${s.extra_doctors} מעל התקן`);
      const note = notes.length ? `<div class="cell-note">${notes.join(' · ')}</div>` : '';
      // Cancelling one shift on one day — the template only speaks in weekdays
      // and weekends, so a single closed slot had no way to be expressed.
      const when = `${esc(t.label)} ב-${pad(day)}/${pad(m)}`;
      const acts = `<div class="cell-acts">
        <button class="cell-x" data-act="shift-edit" data-sid="${s.id}"
          title="שעות ואיוש — ${when}" aria-label="ערוך שעות ואיוש — ${when}">${icon('edit', 'icon-sm')}</button>
        <button class="cell-x" data-act="shift-del" data-sid="${s.id}"
          title="בטל את משמרת ${when}" aria-label="בטל את משמרת ${when}">${icon('x', 'icon-sm')}</button>
      </div>`;
      // Only shown when this day differs from the type, so the column heading
      // stays the rule and the cell states the exception.
      const timeBadge = s.custom_time
        ? `<div class="cell-time" title="שעות מיוחדות ליום זה"><span class="ltr">${span(s)}</span> · ${s.hours} ש׳</div>`
        : '';
      html += `<td class="slotcell s-${t.key}" data-label="${label}" data-drop="${s.id}">${timeBadge}<div class="slots">${slots}</div>${note}${acts}</td>`;
    }

    const away = state.absence.filter((a) => a.date_key === key)
      .map((a) => `<span class="pill ${a.soft ? 'inactive' : 'off'}">${esc(a.doctor_name)}</span>`)
      .join(' ');
    html += `<td class="slotcell away-cell" data-label="נעדרים" style="min-width:160px">${away || '<span style="color:var(--faint)">—</span>'}</td></tr>`;
  }

  // A week is a working surface — roomy names you drag between shifts. The
  // whole month is an overview, and at a comfortable row height only three of
  // its days fit on a laptop, which is why switching to it used to look like
  // nothing happened. Compact trades the elbow room for the overview.
  table.className = state.scope === 'month' ? 'rota compact' : 'rota';
  table.innerHTML = html + '</tbody>';
  wireRota();
}

function wireRota() {
  const table = $('#rota');

  table.querySelectorAll('.chip .nm').forEach((handle) => {
    const chip = handle.closest('.chip');
    handle.addEventListener('dragstart', (e) => {
      state.dragging = { aid: chip.dataset.aid, sid: chip.dataset.sid, did: chip.dataset.did };
      chip.classList.add('dragging');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', chip.dataset.aid);
    });
    handle.addEventListener('dragend', () => {
      chip.classList.remove('dragging');
      state.dragging = null;
      table.querySelectorAll('.over').forEach((c) => c.classList.remove('over'));
    });
  });

  table.querySelectorAll('[data-drop]').forEach((cell) => {
    cell.addEventListener('dragover', (e) => {
      if (!state.dragging || state.dragging.sid === cell.dataset.drop) return;
      e.preventDefault();
      cell.classList.add('over');
    });
    cell.addEventListener('dragleave', () => cell.classList.remove('over'));
    cell.addEventListener('drop', async (e) => {
      e.preventDefault();
      cell.classList.remove('over');
      const drag = state.dragging;
      if (!drag || drag.sid === cell.dataset.drop) return;
      try {
        await api('/api/assignments/move', {
          method: 'POST',
          body: { assignment_id: drag.aid, shift_id: cell.dataset.drop, doctor_id: drag.did },
        });
        toast('המשמרת הועברה ונעלה');
        await loadAll();
      } catch (err) { toast(err.message, true); }
    });
  });

  // Delegated once for the life of the table — re-attaching per render would
  // stack a listener on every redraw.
  if (!table.dataset.wired) {
    table.addEventListener('click', onRotaClick);
    table.dataset.wired = '1';
  }
}

async function onRotaClick(e) {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  try {
    if (btn.dataset.act === 'del') {
      await api(`/api/assignments/${btn.dataset.aid}`, { method: 'DELETE' });
      await loadAll();
    } else if (btn.dataset.act === 'lock') {
      const now = btn.dataset.locked === '1' || btn.dataset.locked === 'true';
      await api(`/api/assignments/${btn.dataset.aid}/lock`, { method: 'POST', body: { locked: !now } });
      await loadAll();
    } else if (btn.dataset.act === 'add') {
      openPicker(btn, btn.dataset.sid, btn.dataset.date);
    } else if (btn.dataset.act === 'shift-edit') {
      openShiftDialog(btn.dataset.sid);
    } else if (btn.dataset.act === 'shift-add') {
      const [y, m] = state.month.split('-').map(Number);
      const dow = new Date(y, m - 1, Number(btn.dataset.date.slice(-2))).getDay();
      const cat = dow === 5 || dow === 6 ? 'weekend' : 'weekday';
      // Match what the rest of the month asks for on days like this one.
      const [docs, seniors] = (state.data.shifts.length && currentTemplate()[cat][btn.dataset.type])
        || (DEFAULT_TEMPLATE[cat] || {})[btn.dataset.type] || [1, 0];
      await api('/api/shifts', {
        method: 'POST',
        body: { date_key: btn.dataset.date, shift_type: btn.dataset.type,
                required_doctors: docs || 1, required_seniors: seniors || 0 },
      });
      toast('המשמרת נוספה');
      await loadAll();
    } else if (btn.dataset.act === 'shift-del') {
      const s = state.data.shifts.find((x) => x.id === btn.dataset.sid);
      if (!s) return;
      const type = TYPES.find((t) => t.key === s.shift_type);
      const when = s.date_key.split('-').reverse().join('/');
      const staffed = s.assignments.length
        ? `\n\n${count(s.assignments.length, 'שיבוץ אחד יימחק', 'שיבוצים יימחקו')} יחד איתה.`
        : '';
      if (!confirm(`לבטל את משמרת ${type ? type.label : s.shift_type} בתאריך ${when}?${staffed}\n\nאפשר להחזיר בכפתור «בטל».`)) return;
      await api(`/api/shifts/${btn.dataset.sid}`, { method: 'DELETE' });
      toast('המשמרת בוטלה');
      await loadAll();
    }
  } catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------- one shift

let editingShift = null;

/** Hours and staffing for a single day's shift.
 *
 * Everything here was previously fixed for the whole month by the build
 * template: a Friday that closes at 14:00, or a day that needs one extra pair
 * of hands, had nowhere to be said. */
function openShiftDialog(shiftId) {
  const s = state.data.shifts.find((x) => x.id === shiftId);
  if (!s) return;
  editingShift = shiftId;
  const type = TYPES.find((t) => t.key === s.shift_type);
  const when = s.date_key.split('-').reverse().join('/');

  $('#shHeader').textContent = `${type ? type.label : s.shift_type} · ${when}`;
  $('#shStartWrap').innerHTML = timeField('shift_start', 'one', s.start_time);
  $('#shEndWrap').innerHTML = timeField('shift_end', 'one', s.end_time);
  $('#shDocs').value = s.required_doctors;
  $('#shSeniors').value = s.required_seniors;
  $('#shDefaultNote').textContent = type
    ? `ברירת המחדל היא ${type.start_time}–${type.end_time}.`
    : '';
  $('#shReset').style.display = s.custom_time ? '' : 'none';
  updateShiftLength();
  $('#dlgShift').showModal();
}

/** Show the resulting length as it is typed — 08:00–14:00 being six hours is
 *  the whole point of the change, so it should not need working out. */
function updateShiftLength() {
  const start = normalizeTime($('[data-tp="shift_start"]').value);
  const end = normalizeTime($('[data-tp="shift_end"]').value);
  if (!start || !end || start === end) { $('#shLen').textContent = ''; return; }
  const [sh, sm] = start.split(':').map(Number);
  const [eh, em] = end.split(':').map(Number);
  let mins = (eh * 60 + em) - (sh * 60 + sm);
  if (mins <= 0) mins += 24 * 60;               // a shift that crosses midnight
  const hours = Math.round((mins / 60) * 100) / 100;
  $('#shLen').textContent = `אורך המשמרת: ${hours} שעות`;
}

$('#dlgShift').addEventListener('input', updateShiftLength);

$('#dlgShift').addEventListener('close', async () => {
  const how = $('#dlgShift').returnValue;
  const shiftId = editingShift;
  if (!shiftId || how === 'cancel') return;
  try {
    if (how === 'reset') {
      await api(`/api/shifts/${shiftId}/times`, { method: 'POST', body: { start_time: null, end_time: null } });
      toast('השעות הוחזרו לברירת המחדל');
    } else if (how === 'save') {
      const start = normalizeTime($('[data-tp="shift_start"]').value);
      const end = normalizeTime($('[data-tp="shift_end"]').value);
      if (!start || !end) { toast('שעה לא תקינה. הפורמט הוא 24 שעות, למשל 14:00', true); return; }
      const type = TYPES.find((t) => t.key === state.data.shifts.find((x) => x.id === shiftId).shift_type);
      // Matching the type exactly is not an override — storing it as one would
      // leave the badge showing on a shift that is not actually special.
      const same = type && start === type.start_time && end === type.end_time;
      await api(`/api/shifts/${shiftId}/times`, {
        method: 'POST',
        body: same ? { start_time: null, end_time: null } : { start_time: start, end_time: end },
      });
      await api(`/api/shifts/${shiftId}/requirement`, {
        method: 'POST',
        body: {
          required_doctors: parseInt($('#shDocs').value, 10) || 0,
          required_seniors: parseInt($('#shSeniors').value, 10) || 0,
        },
      });
      toast('המשמרת עודכנה');
    }
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- picker

function openPicker(anchor, shiftId, dayKey) {
  const box = $('#picker');
  const shift = state.data.shifts.find((s) => s.id === shiftId);
  const taken = new Set(shift.assignments.map((a) => a.doctor_id));
  const blocked = new Set((state.data.unavailable || {})[dayKey] || []);

  const free = activeDoctors().filter((d) => !taken.has(d.id) && !blocked.has(d.id));
  const away = activeDoctors().filter((d) => !taken.has(d.id) && blocked.has(d.id));

  let html = '<div class="hd">זמינים</div>';
  html += free.length
    ? free.map((d) => `<button data-pick="${d.id}">${esc(d.name)}
        ${d.seniority === 'senior' ? icon('star', 'icon-sm star') : ''}</button>`).join('')
    : '<div class="hd">אין רופא זמין ליום זה</div>';
  if (away.length) {
    html += '<div class="hd">בהיעדרות — שיבוץ ייצור התנגשות</div>';
    html += away.map((d) => `<button class="blocked" data-pick="${d.id}">
      ${icon('alert', 'icon-sm')} ${esc(d.name)}</button>`).join('');
  }
  box.innerHTML = html;
  box.style.display = 'block';

  const r = anchor.getBoundingClientRect();
  box.style.top = `${Math.min(r.bottom + 6, window.innerHeight - box.offsetHeight - 12)}px`;
  box.style.left = `${Math.max(12, r.right - box.offsetWidth)}px`;

  box.onclick = async (e) => {
    const pick = e.target.closest('[data-pick]');
    if (!pick) return;
    closePicker();
    try {
      await api('/api/assignments', { method: 'POST', body: { shift_id: shiftId, doctor_id: pick.dataset.pick } });
      toast('שובץ ידנית ונעל');
      await loadAll();
    } catch (err) { toast(err.message, true); }
  };
}

const closePicker = () => { $('#picker').style.display = 'none'; };
document.addEventListener('click', (e) => {
  if (!e.target.closest('#picker') && !e.target.closest('[data-act="add"]')) closePicker();
});

// ---------------------------------------------------------------- doctors

/** Accept an Israeli number written any of the ways people actually type it,
 *  and store one canonical form.
 *
 *  Typed freely, the same doctor ends up as 054-1234567, +972 54 123 4567 and
 *  0541234567 in three different rows — and the WhatsApp link works for some of
 *  them and not others. Normalising on the way in means everything downstream,
 *  the wa.me link included, has exactly one shape to handle.
 *  Returns null when the number is not a valid Israeli one. */
function normalizeIsraeliPhone(raw) {
  let d = String(raw ?? '').replace(/\D/g, '');
  if (!d) return '';                          // optional field — blank is fine
  if (d.startsWith('00972')) d = d.slice(5);
  else if (d.startsWith('972')) d = d.slice(3);
  if (!d.startsWith('0')) d = '0' + d;
  // 05x/07x mobile and VoIP: 10 digits. Landline area codes 2,3,4,8,9: 9 digits.
  return /^0(?:[57]\d{8}|[23489]\d{7})$/.test(d) ? d : null;
}

/** Israeli numbers are usually stored as 05x…; wa.me needs the country code
 *  and digits only. */
function waNumber(phone) {
  const digits = String(phone || '').replace(/\D/g, '');
  if (!digits) return '';
  if (digits.startsWith('972')) return digits;
  if (digits.startsWith('0')) return '972' + digits.slice(1);
  return digits;
}

function contactLinks(d) {
  const out = [];
  const wa = waNumber(d.phone);
  if (wa) {
    out.push(`<a class="btn ghost sm wa" href="https://wa.me/${wa}" target="_blank" rel="noopener"
      title="פתח שיחת וואטסאפ עם ${esc(d.name)}" aria-label="וואטסאפ">${icon('whatsapp', 'icon-sm')}</a>`);
    out.push(`<a class="btn ghost sm" href="tel:${esc(d.phone)}" title="חייג" aria-label="חייג">${icon('phone', 'icon-sm')}</a>`);
  }
  if (d.email) {
    out.push(`<a class="btn ghost sm" href="mailto:${esc(d.email)}" title="שלח מייל" aria-label="מייל">${icon('mail', 'icon-sm')}</a>`);
  }
  return out.join('') || '<span style="color:var(--faint)">—</span>';
}

function renderDoctors() {
  const rows = state.doctors.map((d) => `
    <tr>
      <td>${esc(d.name)}</td>
      <td>${esc(d.specialty) || '<span style="color:var(--faint)">—</span>'}</td>
      <td><span class="pill ${d.seniority === 'senior' ? 'sr' : 'inactive'}">${d.seniority === 'senior' ? 'בכיר' : 'זוטר'}</span></td>
      <td class="num">${Math.round(d.employment_pct * 100)}%</td>
      <td class="num">${d.max_nights_per_month ?? '—'}</td>
      <td><span class="ltr">${esc(d.phone) || '—'}</span></td>
      <td style="white-space:nowrap">${contactLinks(d)}</td>
      <td>${d.is_active ? '<span class="pill ok">פעיל</span>' : '<span class="pill inactive">לא פעיל</span>'}</td>
      <td style="text-align:end;white-space:nowrap">
        <button class="btn ghost sm" data-edit="${d.id}">${icon('edit', 'icon-sm')} ערוך</button>
        <button class="btn ghost sm danger" data-delete="${d.id}">${icon('trash', 'icon-sm')}</button></td>
    </tr>`).join('');

  $('#docTable').innerHTML = `
    <thead><tr><th>שם</th><th>התמחות</th><th>דרגה</th><th class="num">משרה</th>
    <th class="num">תקרת לילות</th><th>טלפון</th><th>קשר מהיר</th><th>סטטוס</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="9" class="empty">אין רופאים. לחץ «הוסף רופא».</td></tr>'}</tbody>`;

  $('#abDoctor').innerHTML = activeDoctors().map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join('');
}

$('#docTable').addEventListener('click', async (e) => {
  const edit = e.target.closest('[data-edit]');
  const del = e.target.closest('[data-delete]');
  if (edit) openDoctorDialog(state.doctors.find((d) => d.id === edit.dataset.edit));
  if (del) {
    const doc = state.doctors.find((d) => d.id === del.dataset.delete);
    if (!confirm(`למחוק את ${doc.name}? כל השיבוצים וההיעדרויות שלו יימחקו.`)) return;
    try { await api(`/api/doctors/${doc.id}`, { method: 'DELETE' }); toast('נמחק'); await loadAll(); }
    catch (err) { toast(err.message, true); }
  }
});

let editingId = null;
function openDoctorDialog(doc) {
  editingId = doc ? doc.id : null;
  $('#dName').value = doc?.name || '';
  $('#dSpec').value = doc?.specialty || '';
  $('#dPhone').value = doc?.phone || '';
  $('#dEmail').value = doc?.email || '';
  $('#dSeniority').value = doc?.seniority || 'junior';
  $('#dPct').value = String(doc?.employment_pct ?? 1);
  $('#dNights').value = doc?.max_nights_per_month ?? '';
  $('#dActive').value = doc ? (doc.is_active ? '1' : '0') : '1';
  $('#dlgDoctor').showModal();
}

$('#btnAddDoctor').addEventListener('click', () => openDoctorDialog(null));

$('#dlgDoctor').addEventListener('close', async () => {
  if ($('#dlgDoctor').returnValue !== 'save') return;
  const name = $('#dName').value.trim();
  if (!name) { toast('חובה להזין שם', true); return; }
  // The field carries a pattern, so an invalid number stops the dialog closing
  // and never reaches here. This only canonicalises what the browser passed.
  const phone = normalizeIsraeliPhone($('#dPhone').value) || '';
  const nights = $('#dNights').value;
  try {
    await api('/api/doctors', {
      method: 'POST',
      body: {
        id: editingId, name,
        specialty: $('#dSpec').value, phone, email: $('#dEmail').value,
        seniority: $('#dSeniority').value,
        employment_pct: parseFloat($('#dPct').value),
        max_nights_per_month: nights === '' ? null : parseInt(nights, 10),
        is_active: $('#dActive').value === '1',
      },
    });
    toast('נשמר');
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- absence

function renderAbsence() {
  const rows = state.absence.map((a) => `
    <tr>
      <td>${esc(a.doctor_name)}</td>
      <td class="num"><span class="ltr">${a.date_key.split('-').reverse().join('/')}</span></td>
      <td>${esc(a.reason) || '<span style="color:var(--faint)">—</span>'}</td>
      <td><span class="pill ${a.soft ? 'inactive' : 'off'}">${a.soft ? 'בקשה' : 'חסימה'}</span></td>
      <td style="text-align:end"><button class="btn ghost sm danger" data-rm="${a.id}">${icon('trash', 'icon-sm')}</button></td>
    </tr>`).join('');
  $('#abTable').innerHTML = `
    <thead><tr><th>רופא</th><th class="num">תאריך</th><th>סיבה</th><th>סוג</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="empty">אין היעדרויות בחודש זה.</td></tr>'}</tbody>`;
}

$('#abTable').addEventListener('click', async (e) => {
  const rm = e.target.closest('[data-rm]');
  if (!rm) return;
  try { await api(`/api/unavailability/${rm.dataset.rm}`, { method: 'DELETE' }); await loadAll(); }
  catch (err) { toast(err.message, true); }
});

$('#btnAddAbsence').addEventListener('click', async () => {
  const doctorId = $('#abDoctor').value;
  const start = $('#abStart').value;
  if (!doctorId || !start) { toast('בחר רופא ותאריך התחלה', true); return; }
  // The list below only ever shows the month on screen. Saving a date outside
  // it and reporting success leaves the user looking at an empty table.
  const end = $('#abEnd').value || start;
  if (!start.startsWith(state.month) || !end.startsWith(state.month)) {
    toast(`התאריכים חייבים להיות בתוך ${$('#monthLabel').textContent}. החלף חודש למעלה כדי להזין היעדרות בחודש אחר.`, true);
    return;
  }
  if (end < start) { toast('תאריך הסיום מוקדם מתאריך ההתחלה', true); return; }
  try {
    const r = await api('/api/unavailability', {
      method: 'POST',
      body: {
        doctor_id: doctorId, start, end,
        reason: $('#abReason').value, soft: $('#abSoft').value === '1',
      },
    });
    toast(`נוספו ${r.added} ימי היעדרות`);
    $('#abReason').value = '';
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- rules

function ruleLabel(r) {
  if (r.kind === 'weekday') return `יום ${HEB_DOW_FULL[Number(r.value)]}`;
  if (r.kind === 'shift_type') return (TYPES.find((t) => t.key === r.value) || {}).label || r.value;
  return 'חגים וערבי חג';
}

function renderRules() {
  $('#ruDoctor').innerHTML = activeDoctors()
    .map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join('');
  syncRuleValueField();

  const rows = (state.data.rules || []).map((r) => `
    <tr>
      <td>${esc(r.doctor_name)}</td>
      <td>${RULE_KIND_HE[r.kind] || r.kind}</td>
      <td><b>${esc(ruleLabel(r))}</b></td>
      <td><span class="pill ${r.hard ? 'off' : 'inactive'}">${r.hard ? 'חסימה' : 'העדפה'}</span></td>
      <td style="text-align:end"><button class="btn ghost sm danger" data-rule-rm="${r.id}">${icon('trash', 'icon-sm')}</button></td>
    </tr>`).join('');
  $('#ruTable').innerHTML = `
    <thead><tr><th>רופא</th><th>סוג</th><th>ערך</th><th>חוזק</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="empty">אין כללים קבועים. הוסף כלל למעלה.</td></tr>'}</tbody>`;
}

function syncRuleValueField() {
  const kind = $('#ruKind').value;
  const wrap = $('#ruValueWrap');
  const sel = $('#ruValue');
  if (kind === 'holiday') { wrap.style.display = 'none'; sel.innerHTML = '<option value="all"></option>'; return; }
  wrap.style.display = '';
  sel.innerHTML = kind === 'weekday'
    ? HEB_DOW_FULL.map((n, i) => `<option value="${i}">יום ${n}</option>`).join('')
    : TYPES.map((t) => `<option value="${t.key}">${esc(t.label)}</option>`).join('');
}

$('#ruKind').addEventListener('change', syncRuleValueField);

$('#btnAddRule').addEventListener('click', async () => {
  const kind = $('#ruKind').value;
  try {
    await api('/api/rules', {
      method: 'POST',
      body: { doctor_id: $('#ruDoctor').value, kind,
              value: kind === 'holiday' ? 'all' : $('#ruValue').value,
              hard: $('#ruHard').value === '1' },
    });
    toast('הכלל נשמר ויחול על כל חודש');
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

$('#ruTable').addEventListener('click', async (e) => {
  const rm = e.target.closest('[data-rule-rm]');
  if (!rm) return;
  try { await api(`/api/rules/${rm.dataset.ruleRm}`, { method: 'DELETE' }); await loadAll(); }
  catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- fairness

function band(actual, target) {
  const lo = Math.floor(target), hi = Math.ceil(target);
  if (actual < lo) return ['off', `חסר ${lo - actual}`];
  if (actual > hi) return ['off', `עודף ${actual - hi}`];
  return ['ok', 'תקין'];
}

function renderFair() {
  const rows = (state.data.stats || []).map((s) => {
    const [tc, tt] = band(s.total, s.target_total);
    const [nc, nt] = band(s.nights, s.target_nights);
    const [wc, wt] = band(s.weekends, s.target_weekends);
    const fill = s.quota ? Math.min(100, (s.total / s.quota) * 100) : 0;
    return `<tr>
      <td>${esc(s.name)}${s.seniority === 'senior' ? ' <span class="pill sr">בכיר</span>' : ''}</td>
      <td class="num">${Math.round(s.employment_pct * 100)}%</td>
      <td class="num"><b>${s.total}</b> <span class="target">/ ${s.target_total}</span></td>
      <td class="num"><span class="pill ${tc}">${tt}</span></td>
      <td class="num"><b>${s.nights}</b> <span class="target">/ ${s.target_nights}</span></td>
      <td class="num"><span class="pill ${nc}">${nt}</span></td>
      <td class="num"><b>${s.weekends}</b> <span class="target">/ ${s.target_weekends}</span></td>
      <td class="num"><span class="pill ${wc}">${wt}</span></td>
      <td class="num"><b>${s.hours ?? 0}</b> <span class="target">ש׳</span></td>
      <td class="num target">${s.workdays ?? 0}</td>
      <td><div class="bar"><i class="${s.total > s.quota ? 'over' : ''}" style="width:${fill}%"></i></div></td>
      <td class="num target">${s.total}/${s.quota}</td>
    </tr>`;
  }).join('');

  $('#fairTable').innerHTML = `
    <thead><tr><th>רופא</th><th class="num">משרה</th><th class="num">סה״כ / יעד</th><th class="num">מצב</th>
    <th class="num">לילות / יעד</th><th class="num">מצב</th><th class="num">סופ״ש / יעד</th><th class="num">מצב</th>
    <th class="num">שעות</th><th class="num">ימי עבודה</th>
    <th>ניצול מכסה</th><th class="num">מכסה</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="12" class="empty">אין נתונים.</td></tr>'}</tbody>`;
}

// ---------------------------------------------------------------- settings

function renderSettings() {
  const s = state.data.settings;
  $('#stBase').value = s.base_shifts_per_month;
  $('#stConsec').value = s.max_consecutive_days;
  $('#stNights').value = s.forbid_consecutive_nights ? '1' : '0';
  $('#stWorkday').value = s.standard_workday_hours;

  $('#stTypes').innerHTML = `
    <thead><tr><th>משמרת</th><th>שם לתצוגה</th><th class="num">התחלה</th>
    <th class="num">סיום</th><th class="num">אורך</th></tr></thead>
    <tbody>${TYPES.map((t) => `
      <tr>
        <td><span class="dot" style="background:var(--${t.key})"></span>${esc(t.key)}</td>
        <td><input type="text" data-tp="label" data-key="${t.key}" value="${esc(t.label)}" style="width:150px"></td>
        <td class="num">${timeField('start_time', t.key, t.start_time)}</td>
        <td class="num">${timeField('end_time', t.key, t.end_time)}</td>
        <td class="num"><b>${t.hours}</b> ש׳</td>
      </tr>`).join('')}</tbody>`;
}

$('#btnSaveTypes').addEventListener('click', async () => {
  const types = TYPES.map((t) => ({
    key: t.key,
    label: $(`[data-tp="label"][data-key="${t.key}"]`).value,
    start_time: normalizeTime($(`[data-tp="start_time"][data-key="${t.key}"]`).value),
    end_time: normalizeTime($(`[data-tp="end_time"][data-key="${t.key}"]`).value),
  }));
  if (types.some((t) => !t.start_time || !t.end_time)) {
    toast('שעה לא תקינה. הפורמט הוא 24 שעות, למשל 23:00', true);
    return;
  }
  try {
    await api('/api/shift-types', { method: 'POST', body: { types } });
    toast('שעות המשמרות נשמרו');
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

$('#btnSaveSettings').addEventListener('click', async () => {
  try {
    await api('/api/settings', {
      method: 'POST',
      body: {
        base_shifts_per_month: parseInt($('#stBase').value, 10),
        max_consecutive_days: parseInt($('#stConsec').value, 10),
        forbid_consecutive_nights: $('#stNights').value === '1',
        standard_workday_hours: parseFloat($('#stWorkday').value) || 8.6,
      },
    });
    toast('ההגדרות נשמרו');
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

$('#btnBackup').addEventListener('click', async () => {
  try {
    const r = await api('/api/backup', { method: 'POST' });
    $('#backupMsg').textContent = 'נשמר: ' + r.path;
    toast('גיבוי נוצר');
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- sharing

/** One doctor's shifts this month, in date order. */
function doctorShifts(doctorId) {
  const [y, m] = state.month.split('-').map(Number);
  return state.data.shifts
    .filter((s) => s.assignments.some((a) => a.doctor_id === doctorId))
    .map((s) => {
      const day = Number(s.date_key.slice(-2));
      const type = TYPES.find((t) => t.key === s.shift_type);
      return {
        day,
        dow: HEB_DOW[new Date(y, m - 1, day).getDay()],
        date: `${pad(day)}/${pad(m)}`,
        label: type ? type.label : s.shift_type,
        span: span(s),
        hours: s.hours ?? (type ? type.hours : 0),
        holiday: (state.data.holidays || {})[s.date_key],
      };
    })
    .sort((a, b) => a.day - b.day);
}

const monthTitle = () => $('#monthLabel').textContent;

/** A message the doctor can read on a phone without opening anything.
 *
 * Plain lines, no table: WhatsApp collapses runs of spaces, so anything that
 * relies on alignment arrives as a jumble. */
function personalMessage(doc) {
  const rows = doctorShifts(doc.id);
  if (!rows.length) return `שלום ${doc.name},\nאין לך משמרות משובצות ב${monthTitle()}.`;
  const hours = Math.round(rows.reduce((a, r) => a + r.hours, 0) * 10) / 10;
  const lines = rows.map((r) =>
    `${r.dow} ${r.date} · ${r.label} ${r.span}${r.holiday ? ` (${r.holiday.name})` : ''}`);
  return [
    `שלום ${doc.name},`,
    `להלן סידור העבודה שלך — ${monthTitle()}:`,
    '',
    ...lines,
    '',
    `סה״כ ${count(rows.length, 'משמרת אחת', 'משמרות')} · ${hours} שעות`,
  ].join('\n');
}

/** The whole month, grouped by day, for a team group chat. */
function fullRotaMessage() {
  const [y, m] = state.month.split('-').map(Number);
  const docName = Object.fromEntries(state.doctors.map((d) => [d.id, d.name]));
  const byDate = shiftsByDate();
  const out = [`לוח תורנויות · ${monthTitle()}`, ''];

  for (let day = 1; day <= state.data.days; day++) {
    const key = dateKey(day);
    const onDay = byDate[key];
    if (!onDay) continue;
    const hol = (state.data.holidays || {})[key];
    const head = `${HEB_DOW[new Date(y, m - 1, day).getDay()]} ${pad(day)}/${pad(m)}`;
    const lines = [];
    for (const t of TYPES) {
      const s = onDay[t.key];
      if (!s) continue;
      const names = s.assignments.map((a) => docName[a.doctor_id] || '—');
      const gap = s.missing_doctors ? ` (חסרים ${s.missing_doctors})` : '';
      lines.push(`${t.label}: ${names.length ? names.join(', ') : '—'}${gap}`);
    }
    if (!lines.length) continue;
    out.push(`*${head}*${hol ? ` — ${hol.name}` : ''}`, ...lines, '');
  }
  return out.join('\n').trim();
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    // Clipboard access can be refused; a selected textarea still lets the user
    // press Ctrl+C rather than being told to retype the month by hand.
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.cssText = 'position:fixed;inset-block-start:-1000px';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_) {}
    ta.remove();
    return ok;
  }
}

const waLink = (number, text) =>
  `https://wa.me/${number || ''}?text=${encodeURIComponent(text)}`;

/** Hand a message to WhatsApp, or fall back to the clipboard.
 *
 * The text rides in the URL, and Hebrew costs six characters per letter once
 * percent-encoded — a full month reaches five figures and WhatsApp silently
 * truncates it. A rota that arrives cut in half is worse than one the manager
 * pastes in themselves, so past a safe size this copies instead and says so. */
const WA_URL_LIMIT = 4000;

async function sendToWhatsApp(number, text, what) {
  const url = waLink(number, text);
  if (url.length <= WA_URL_LIMIT) {
    window.open(url, '_blank', 'noopener');
    return;
  }
  const ok = await copyText(text);
  toast(ok
    ? `${what} ארוך מדי לשליחה ישירה — הועתק. פתח את וואטסאפ והדבק.`
    : `${what} ארוך מדי לשליחה, וההעתקה נכשלה. נסה «העתק» ידנית.`, !ok);
}

function renderShare() {
  $('#shareHeader').textContent = `שיתוף הסידור · ${monthTitle()}`;
  const rows = activeDoctors().map((d) => {
    const shifts = doctorShifts(d.id);
    const wa = waNumber(d.phone);
    const action = !shifts.length
      ? '<span style="color:var(--faint)">אין משמרות</span>'
      : wa
        ? `<button type="button" class="btn sm" data-wa="${d.id}">
             ${icon('whatsapp', 'icon-sm')} שלח</button>`
        : '<span style="color:var(--faint)" title="הוסף טלפון במסך «רופאים»">חסר טלפון</span>';
    return `<tr>
      <td>${esc(d.name)}</td>
      <td class="num">${shifts.length}</td>
      <td style="text-align:end;white-space:nowrap">
        ${shifts.length ? `<button type="button" class="btn ghost sm" data-copy="${d.id}">העתק</button>` : ''}
        ${action}</td>
    </tr>`;
  }).join('');
  $('#shareTable').innerHTML = `
    <thead><tr><th>רופא</th><th class="num">משמרות</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="3" class="empty">אין רופאים פעילים.</td></tr>'}</tbody>`;
}

$('#btnShare').addEventListener('click', () => { renderShare(); $('#dlgShare').showModal(); });

$('#shareTable').addEventListener('click', async (e) => {
  const send = e.target.closest('[data-wa]');
  const copy = e.target.closest('[data-copy]');
  const id = send?.dataset.wa || copy?.dataset.copy;
  const doc = id && state.doctors.find((d) => d.id === id);
  if (!doc) return;
  if (send) {
    await sendToWhatsApp(waNumber(doc.phone), personalMessage(doc), `הסידור של ${doc.name}`);
  } else {
    const ok = await copyText(personalMessage(doc));
    toast(ok ? `הסידור של ${doc.name} הועתק` : 'ההעתקה נכשלה', !ok);
  }
});

$('#btnCopyAll').addEventListener('click', async () => {
  const ok = await copyText(fullRotaMessage());
  toast(ok ? 'הסידור המלא הועתק — הדבק בקבוצה' : 'ההעתקה נכשלה', !ok);
});

$('#btnWaAll').addEventListener('click', async () => {
  // No number: WhatsApp opens its own picker so the manager chooses the group.
  // A whole month usually exceeds the URL budget, so this normally copies.
  await sendToWhatsApp('', fullRotaMessage(), 'הסידור המלא');
});

// ---------------------------------------------------------------- month ops

const DEFAULT_TEMPLATE = {
  weekday: { morning: [3, 0], evening: [2, 0], night: [2, 1] },
  weekend: { morning: [2, 1], evening: [2, 1], night: [2, 1] },
};

/** What the month currently asks for, per day category and shift type.
 *
 * The dialog used to open on the built-in defaults every time, so a manager who
 * had tuned the month and came back to change one number silently reset all the
 * others the moment they pressed the button. Reading the existing shifts back
 * means the form opens showing the truth, and zero means "we do not run this". */
function currentTemplate() {
  const [y, m] = state.month.split('-').map(Number);
  const out = { weekday: {}, weekend: {} };
  for (const s of state.data.shifts) {
    const dow = new Date(y, m - 1, Number(s.date_key.slice(-2))).getDay();
    const cat = dow === 5 || dow === 6 ? 'weekend' : 'weekday';
    const cur = out[cat][s.shift_type];
    if (!cur || s.required_doctors > cur[0]) {
      out[cat][s.shift_type] = [s.required_doctors, s.required_seniors];
    }
  }
  return out;
}

function renderTemplateTable() {
  const built = state.data.shifts.length ? currentTemplate() : null;
  const valueFor = (cat, key) =>
    (built && built[cat][key]) || (DEFAULT_TEMPLATE[cat] || {})[key] || [0, 0];

  const rows = [['weekday', 'ימי חול (א׳–ה׳)'], ['weekend', 'סוף שבוע (ו׳–ש׳)']].map(([key, label]) =>
    TYPES.map((t, i) => {
      const [docs, seniors] = valueFor(key, t.key);
      return `<tr>
        ${i === 0 ? `<td rowspan="${TYPES.length}" style="vertical-align:middle;font-weight:650">${label}</td>` : ''}
        <td>${esc(t.label)}</td>
        <td class="num"><input type="number" min="0" max="12" style="width:78px"
            id="tpl-${key}-${t.key}-d" value="${docs}"></td>
        <td class="num"><input type="number" min="0" max="12" style="width:78px"
            id="tpl-${key}-${t.key}-s" value="${seniors}"></td>
      </tr>`;
    }).join('')).join('');
  $('#tplTable').innerHTML = `
    <thead><tr><th></th><th>משמרת</th><th class="num">רופאים</th><th class="num">מתוכם בכירים</th></tr></thead>
    <tbody>${rows}</tbody>`;
}

$('#btnBuild').addEventListener('click', () => { renderTemplateTable(); $('#dlgBuild').showModal(); });

$('#dlgBuild').addEventListener('close', async () => {
  if ($('#dlgBuild').returnValue !== 'build') return;
  const template = { weekday: {}, weekend: {} };
  for (const key of ['weekday', 'weekend']) {
    for (const t of TYPES) {
      template[key][t.key] = {
        required_doctors: parseInt($(`#tpl-${key}-${t.key}-d`).value, 10) || 0,
        required_seniors: parseInt($(`#tpl-${key}-${t.key}-s`).value, 10) || 0,
      };
    }
  }
  // Zero now deletes, and deleting a shift takes its assignments with it.
  // The count is stated before it happens, not reported afterwards.
  const doomed = state.data.shifts.filter((s) => {
    const [y, m] = state.month.split('-').map(Number);
    const dow = new Date(y, m - 1, Number(s.date_key.slice(-2))).getDay();
    const cat = dow === 5 || dow === 6 ? 'weekend' : 'weekday';
    return (template[cat][s.shift_type]?.required_doctors ?? 0) <= 0;
  });
  if (doomed.length) {
    const staffed = doomed.reduce((a, s) => a + s.assignments.length, 0);
    const detail = staffed
      ? `\n\n${staffed} שיבוצים קיימים יימחקו יחד איתן. אפשר לבטל אחר כך בכפתור «בטל».`
      : '';
    if (!confirm(`${doomed.length} משמרות קיימות יוסרו מהחודש כי הוגדרו 0 רופאים.${detail}`)) return;
  }
  try {
    const r = await api(`/api/month/${state.month}/build`, { method: 'POST', body: { template } });
    toast(r.removed ? `נוצרו ${r.created} משמרות · הוסרו ${r.removed}` : `נוצרו ${r.created} משמרות`);
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

$('#btnSolve').addEventListener('click', async () => {
  const btn = $('#btnSolve');
  const original = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span> מחשב…';
  try {
    const r = await api(`/api/month/${state.month}/solve`, { method: 'POST' });
    await loadAll();
    toast(`שובצו ${r.assigned} תקנים ב-${r.seconds} שניות`, Boolean(r.missing || r.missing_seniors));
    if (r.warnings?.length) {
      $('#notes').innerHTML = r.warnings.map((w) => `<div class="note warn">${esc(w)}</div>`).join('');
    }
  } catch (err) { toast(err.message, true); }
  finally { btn.disabled = false; btn.innerHTML = original; }
});

$('#btnUndo').addEventListener('click', async () => {
  try {
    const r = await api(`/api/month/${state.month}/undo`, { method: 'POST' });
    toast(`בוטל: ${r.undone}`);
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

$('#btnPrint').addEventListener('click', () => {
  // Always print the whole month — a wall chart of one week is not useful.
  const restore = state.scope;
  state.scope = 'month';
  renderRota();
  window.addEventListener('afterprint', function once() {
    window.removeEventListener('afterprint', once);
    state.scope = restore;
    renderHeader();
    renderRota();
  });
  setTimeout(() => window.print(), 120);
});

$('#btnClear').addEventListener('click', async () => {
  if (!confirm('לנקות את כל השיבוצים שאינם נעולים בחודש זה?')) return;
  try {
    await api(`/api/month/${state.month}/clear?keep_locked=true`, { method: 'POST' });
    toast('נוקה');
    await loadAll();
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- view controls

/** Redraw everything the visible range feeds, and put the grid back at the top.
 *  Leaving it mid-scroll after a range change strands the user on a day that
 *  may no longer be in view. */
function rerenderScope() {
  renderHeader();
  renderKpis();
  renderRota();
  const wrap = document.querySelector('#view-rota .grid-wrap');
  if (wrap) wrap.scrollTop = 0;
}

$('#scopeSeg').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-scope]');
  if (!btn || btn.dataset.scope === state.scope) return;
  state.scope = btn.dataset.scope;
  document.querySelectorAll('#scopeSeg button').forEach((b) => b.classList.toggle('on', b === btn));
  rerenderScope();
});

$('#btnPrevWeek').addEventListener('click', () => {
  if (state.week > 0) { state.week--; rerenderScope(); }
});
$('#btnNextWeek').addEventListener('click', () => {
  if (state.week < monthWeeks().length - 1) { state.week++; rerenderScope(); }
});
$('#docFilter').addEventListener('change', (e) => { state.filter = e.target.value; renderRota(); });

/** Absence is entered against the month on screen, so the date fields are
 *  bounded by it. Previously only `min` was set, and only when the month
 *  changed — so on first load the fields were unbounded and a date outside the
 *  month was accepted, acknowledged with a success toast, and then never shown
 *  anywhere, because the list only renders the current month. */
function syncAbsenceBounds() {
  const [y, m] = state.month.split('-').map(Number);
  const last = new Date(y, m, 0).getDate();
  $('#abStart').min = $('#abEnd').min = `${state.month}-01`;
  $('#abStart').max = $('#abEnd').max = `${state.month}-${pad(last)}`;
}

async function goToMonth(monthKey) {
  state.month = monthKey;
  state.week = 0;
  $('#month').value = monthKey;
  syncAbsenceBounds();
  try { await loadAll(); } catch (err) { toast(err.message, true); }
}

/** Step a whole month, letting Date carry the year over at the boundaries. */
function stepMonth(delta) {
  const [y, m] = state.month.split('-').map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return goToMonth(`${d.getFullYear()}-${pad(d.getMonth() + 1)}`);
}

$('#btnPrevMonth').addEventListener('click', () => stepMonth(-1));
$('#btnNextMonth').addEventListener('click', () => stepMonth(1));
$('#month').addEventListener('change', (e) => goToMonth(e.target.value));

$('#nav').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-view]');
  if (!btn) return;
  document.querySelectorAll('#nav button').forEach((b) => b.classList.toggle('on', b === btn));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('on', v.id === 'view-' + btn.dataset.view));
  $('#viewTitle').textContent = VIEW_TITLES[btn.dataset.view];
  const showMonthTools = btn.dataset.view === 'rota' || btn.dataset.view === 'fair';
  ['#btnBuild', '#btnSolve', '#btnClear', '#btnShare', '#monthNav'].forEach((s) => {
    $(s).style.display = showMonthTools ? '' : 'none';
  });
  // Only the rota hands its vertical scrolling to the grid; the other views
  // are ordinary documents that scroll as a whole.
  document.querySelector('.body').classList.toggle('grid-mode', btn.dataset.view === 'rota');
});

// ---------------------------------------------------------------- boot

(async function boot() {
  state.month = currentMonthKey();
  $('#month').value = state.month;
  syncAbsenceBounds();
  document.querySelector('.body').classList.add('grid-mode');
  try {
    const info = await api('/api/info');
    // The version is what answers "did the update land?" — on a support call
    // there is otherwise nothing to ask the user to read out.
    $('#dbinfo').innerHTML =
      `<div class="ver">MedShift <span class="ltr">${esc(info.version || '—')}</span></div>` +
      `<div>${esc(info.data_dir)}</div>`;
    await loadAll();
  } catch (err) {
    toast('שגיאה בטעינה: ' + err.message, true);
  }
})();
