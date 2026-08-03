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

const state = {
  month: '2026-08', data: null, doctors: [], absence: [],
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
 * A month starting on a Saturday would otherwise open on a one-row "week",
 * which reads as a broken screen. Stubs shorter than three days are folded
 * into the neighbouring week instead. */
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

  if (weeks.length > 1 && weeks[0].length < 3) {
    weeks[1] = weeks[0].concat(weeks[1]);
    weeks.shift();
  }
  if (weeks.length > 1 && weeks[weeks.length - 1].length < 3) {
    const tail = weeks.pop();
    weeks[weeks.length - 1] = weeks[weeks.length - 1].concat(tail);
  }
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
  $('#weekNav').style.display = state.scope === 'week' ? 'flex' : 'none';
  if (days.length) {
    $('#weekLabel').innerHTML =
      `שבוע ${state.week + 1} מתוך ${weeks.length} · ` +
      `<span class="ltr">${pad(days[0])}–${pad(days[days.length - 1])}/${pad(m)}</span>`;
  }
  $('#btnPrevWeek').disabled = state.week === 0;
  $('#btnNextWeek').disabled = state.week >= weeks.length - 1;

  const sel = $('#docFilter');
  const keep = state.filter;
  sel.innerHTML = '<option value="">כל הרופאים</option>' +
    activeDoctors().map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join('');
  sel.value = keep;
}

function renderKpis() {
  const d = state.data;
  // Counted per shift, not as a grand total: summing assignments against
  // summed requirements nets an under-staffed shift against an over-staffed
  // one and reports a perfect score while both are wrong.
  const exact = d.shifts.filter((s) => !s.missing_doctors && !s.extra_doctors).length;
  const off = d.shifts.length - exact;
  const locked = d.shifts.reduce((a, s) => a + s.assignments.filter((x) => x.locked).length, 0);

  const cards = [
    [`${exact}/${d.shifts.length}`, 'משמרות מאוישות כנדרש', off ? 'bad' : 'good'],
    [activeDoctors().length, 'רופאים פעילים', ''],
    [locked, 'שיבוצים נעולים', ''],
    [state.absence.length, 'ימי היעדרות', ''],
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
    if (idx >= 0 && idx !== state.week) { state.week = idx; renderHeader(); renderRota(); }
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

  let html = '<thead><tr><th class="corner">יום</th>';
  for (const t of TYPES) {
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

    for (const t of TYPES) {
      // data-label carries the column heading down into each cell, so the
      // narrow-width stacked layout can show it without a second render path.
      const label = `${t.label} · ${span(t)}`;
      const s = (byDate[key] || {})[t.key];
      if (!s) {
        html += `<td class="slotcell s-${t.key}" data-label="${label}"><span style="color:var(--faint)">—</span></td>`;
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
      html += `<td class="slotcell s-${t.key}" data-label="${label}" data-drop="${s.id}"><div class="slots">${slots}</div>${note}</td>`;
    }

    const away = state.absence.filter((a) => a.date_key === key)
      .map((a) => `<span class="pill ${a.soft ? 'inactive' : 'off'}">${esc(a.doctor_name)}</span>`)
      .join(' ');
    html += `<td class="slotcell away-cell" data-label="נעדרים" style="min-width:160px">${away || '<span style="color:var(--faint)">—</span>'}</td></tr>`;
  }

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
    }
  } catch (err) { toast(err.message, true); }
}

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
  const nights = $('#dNights').value;
  try {
    await api('/api/doctors', {
      method: 'POST',
      body: {
        id: editingId, name,
        specialty: $('#dSpec').value, phone: $('#dPhone').value, email: $('#dEmail').value,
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
  try {
    const r = await api('/api/unavailability', {
      method: 'POST',
      body: {
        doctor_id: doctorId, start, end: $('#abEnd').value || start,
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

// ---------------------------------------------------------------- month ops

const DEFAULT_TEMPLATE = {
  weekday: { morning: [3, 0], evening: [2, 0], night: [2, 1] },
  weekend: { morning: [2, 1], evening: [2, 1], night: [2, 1] },
};

function renderTemplateTable() {
  const rows = [['weekday', 'ימי חול (א׳–ה׳)'], ['weekend', 'סוף שבוע (ו׳–ש׳)']].map(([key, label]) =>
    TYPES.map((t, i) => `<tr>
        ${i === 0 ? `<td rowspan="3" style="vertical-align:middle;font-weight:650">${label}</td>` : ''}
        <td>${t.label}</td>
        <td class="num"><input type="number" min="0" max="12" style="width:78px"
            id="tpl-${key}-${t.key}-d" value="${DEFAULT_TEMPLATE[key][t.key][0]}"></td>
        <td class="num"><input type="number" min="0" max="12" style="width:78px"
            id="tpl-${key}-${t.key}-s" value="${DEFAULT_TEMPLATE[key][t.key][1]}"></td>
      </tr>`).join('')).join('');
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
  try {
    const r = await api(`/api/month/${state.month}/build`, { method: 'POST', body: { template } });
    toast(`נוצרו ${r.created} משמרות`);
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

$('#scopeSeg').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-scope]');
  if (!btn) return;
  state.scope = btn.dataset.scope;
  document.querySelectorAll('#scopeSeg button').forEach((b) => b.classList.toggle('on', b === btn));
  renderHeader();
  renderRota();
});

$('#btnPrevWeek').addEventListener('click', () => {
  if (state.week > 0) { state.week--; renderHeader(); renderRota(); }
});
$('#btnNextWeek').addEventListener('click', () => {
  if (state.week < monthWeeks().length - 1) { state.week++; renderHeader(); renderRota(); }
});
$('#docFilter').addEventListener('change', (e) => { state.filter = e.target.value; renderRota(); });

$('#month').addEventListener('change', async (e) => {
  state.month = e.target.value;
  state.week = 0;
  const [y, m] = state.month.split('-');
  $('#abStart').min = $('#abEnd').min = `${y}-${m}-01`;
  try { await loadAll(); } catch (err) { toast(err.message, true); }
});

$('#nav').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-view]');
  if (!btn) return;
  document.querySelectorAll('#nav button').forEach((b) => b.classList.toggle('on', b === btn));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('on', v.id === 'view-' + btn.dataset.view));
  $('#viewTitle').textContent = VIEW_TITLES[btn.dataset.view];
  const showMonthTools = btn.dataset.view === 'rota' || btn.dataset.view === 'fair';
  ['#btnBuild', '#btnSolve', '#btnClear', '#month'].forEach((s) => {
    $(s).style.display = showMonthTools ? '' : 'none';
  });
  // Only the rota hands its vertical scrolling to the grid; the other views
  // are ordinary documents that scroll as a whole.
  document.querySelector('.body').classList.toggle('grid-mode', btn.dataset.view === 'rota');
});

// ---------------------------------------------------------------- boot

(async function boot() {
  $('#month').value = state.month;
  document.querySelector('.body').classList.add('grid-mode');
  try {
    const info = await api('/api/info');
    $('#dbinfo').textContent = info.data_dir;
    await loadAll();
  } catch (err) {
    toast('שגיאה בטעינה: ' + err.message, true);
  }
})();
