/* A1 Sales front end. Plain JS, no build step. All data is shown with textContent. */
(() => {
  const $ = (s) => document.querySelector(s);
  const fmtT = (v) => Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 1 });
  const fmtN = (v) => Number(v || 0).toLocaleString('en-IN');
  const inr = (v) => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
  const day = (s) => s ? new Date(s + 'T00:00:00').toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '—';
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const charts = {};
  let tab = 'dashboard';

  function el(tag, attrs = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'class') e.className = v;
      else if (k === 'on') for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
      else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v);
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined) e.append(kid instanceof Node ? kid : String(kid));
    return e;
  }
  function toast(msg) {
    const t = $('#toast'); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500);
  }
  async function api(path, opts = {}) {
    const r = await fetch(path, { credentials: 'same-origin', ...opts });
    if (r.status === 401) { showLogin(); throw new Error('login'); }
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (_) {} toast(m); throw new Error(m); }
    return r.json();
  }
  const range = () => ({ start: $('#from').value, end: $('#to').value });
  const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== '' && v != null)).toString();

  // ---------- login
  function showLogin() { $('#app').hidden = true; $('#login').hidden = false; }
  $('#login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const r = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: f.get('username'), password: f.get('password') }) });
    if (!r.ok) { $('#login-err').textContent = 'Wrong username or password'; return; }
    start((await r.json()).user);
  });
  $('#logout').addEventListener('click', async () => { await fetch('/api/logout', { method: 'POST' }); showLogin(); });

  // ---------- date range: defaults to the current month
  function setMonth(ym) {
    const [y, m] = ym.split('-').map(Number);
    const last = new Date(y, m, 0).getDate();
    $('#from').value = `${ym}-01`; $('#to').value = `${ym}-${String(last).padStart(2, '0')}`;
  }
  function fillMonths() {
    const sel = $('#month'); sel.replaceChildren();
    const now = new Date();
    for (let i = 0; i < 18; i++) {
      const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
      const ym = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
      sel.append(el('option', { value: ym }, d.toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })));
    }
    sel.append(el('option', { value: 'all' }, 'All time'), el('option', { value: 'custom' }, 'Custom dates'));
    const saved = sessionStorage.getItem('a1-month');
    sel.value = saved && [...sel.options].some((o) => o.value === saved) ? saved : sel.options[0].value;
    applyMonth();
  }
  function applyMonth() {
    const v = $('#month').value;
    sessionStorage.setItem('a1-month', v);
    if (v === 'all') { $('#from').value = ''; $('#to').value = ''; }
    else if (v !== 'custom') setMonth(v);
  }
  $('#month').addEventListener('change', () => { applyMonth(); refresh(); });
  for (const id of ['#from', '#to']) $(id).addEventListener('change', () => { $('#month').value = 'custom'; refresh(); });
  $('#export').addEventListener('click', (e) => { e.preventDefault(); location.href = '/api/export.xlsx?' + qs(range()); });

  // ---------- tabs
  $('#tabs').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-tab]'); if (!b) return;
    go(b.dataset.tab);
  });
  $('#k-issues-card').addEventListener('click', () => go('checking'));
  function go(name) {
    tab = name;
    for (const b of document.querySelectorAll('#tabs button')) b.classList.toggle('on', b.dataset.tab === name);
    for (const s of document.querySelectorAll('[data-page]')) s.hidden = s.dataset.page !== name;
    $('#range').hidden = name === 'uploads' || name === 'days';
    history.replaceState(null, '', '#' + name);
    refresh();
  }

  // ---------- charts
  function palette(n) {
    const base = ['--accent', '--accent-2'].map(css);
    const extra = ['#6366f1', '#ca8a04', '#db2777', '#0891b2', '#65a30d', '#9333ea', '#ea580c', '#475569'];
    return [...base, ...extra].slice(0, Math.max(1, n));
  }
  function chart(id, config) {
    if (charts[id]) charts[id].destroy();
    Chart.defaults.color = css('--muted');
    Chart.defaults.borderColor = css('--line');
    Chart.defaults.font.family = 'system-ui, sans-serif';
    charts[id] = new Chart(document.getElementById(id), config);
  }
  function hbar(id, items, max = 10) {
    const rows = items.slice(0, max);
    chart(id, {
      type: 'bar',
      data: { labels: rows.map((r) => (r.name.length > 24 ? r.name.slice(0, 23) + '…' : r.name)), datasets: [{ data: rows.map((r) => r.tonnes), backgroundColor: css('--accent'), borderRadius: 3 }] },
      options: {
        indexAxis: 'y', maintainAspectRatio: false, plugins: { legend: { display: false },
          tooltip: { callbacks: { title: (c) => rows[c[0].dataIndex].name, label: (c) => `${fmtT(c.raw)} t · ${rows[c.dataIndex].trips} trips` } } },
        scales: { x: { ticks: { callback: (v) => fmtN(v) } }, y: { ticks: { autoSkip: false } } },
      },
    });
  }

  // ---------- dashboard
  async function loadDashboard() {
    const d = await api('/api/dashboard?' + qs(range()));
    const t = d.totals;
    $('#k-tonnes').textContent = fmtT(t.tonnes) + ' t';
    $('#k-trips').textContent = fmtN(t.trips) + ' trips';
    $('#k-avg').textContent = fmtT(t.avg_per_day) + ' t';
    $('#k-days').textContent = `over ${t.days} days with sales`;
    $('#k-cash').textContent = inr(t.cash_amount);
    $('#k-cash-t').textContent = `${fmtT(t.cash_tonnes)} t · ${t.cash_trips} trips`;
    $('#k-credit').textContent = fmtT(t.credit_tonnes) + ' t';
    $('#k-int').textContent = fmtT(t.internal_tonnes) + ' t';
    $('#k-issues').textContent = fmtN(t.open_issues);
    const note = $('#est-note');
    note.hidden = !t.estimated_dates;
    note.textContent = t.estimated_dates
      ? `${t.estimated_dates} tickets come only from the monthly software report, so their day is estimated from the ticket number. Upload the missing daily reports (see Days) to fix this.` : '';

    chart('c-daily', {
      type: 'bar',
      data: { labels: d.daily.map((r) => (new Set(d.daily.map((x) => x.date.slice(0, 7))).size === 1 ? String(Number(r.date.slice(8))) : day(r.date))),
        datasets: [{ label: 'Tonnes', data: d.daily.map((r) => r.tonnes), backgroundColor: css('--accent'), borderRadius: 3 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false },
        tooltip: { callbacks: { title: (c) => day(d.daily[c[0].dataIndex].date), label: (c) => `${fmtT(c.raw)} t · ${d.daily[c.dataIndex].trips} trips` +
          (d.daily[c.dataIndex].cash ? ` · cash ${inr(d.daily[c.dataIndex].cash)}` : '') } } },
        scales: { y: { ticks: { callback: (v) => fmtN(v) } } } },
    });
    hbar('c-product', d.by_product);
    hbar('c-customer', d.by_customer);
    hbar('c-transporter', d.by_transporter);
    hbar('c-dest', d.by_destination);
    chart('c-shift', {
      type: 'doughnut',
      data: { labels: d.by_shift.map((r) => r.name), datasets: [{ data: d.by_shift.map((r) => r.tonnes), backgroundColor: palette(d.by_shift.length) }] },
      options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: (c) => `${c.label}: ${fmtT(c.raw)} t · ${d.by_shift[c.dataIndex].trips} trips` } } } },
    });
    $('#t-vehicles').replaceChildren(...d.by_vehicle.map((v) =>
      el('tr', {}, el('td', {}, v.name), el('td', { class: 'n' }, v.trips), el('td', { class: 'n' }, fmtT(v.tonnes)))));
  }

  // ---------- needs checking
  async function loadChecking() {
    const rows = await api('/api/tickets?' + qs({ ...range(), issues_only: true }));
    const list = $('#issue-list');
    const items = [];
    for (const r of rows) for (const i of r.issues) items.push([r, i]);
    if (!items.length) { list.replaceChildren(el('div', { class: 'empty' }, 'Nothing to check for these dates.')); }
    else list.replaceChildren(...items.map(([r, i]) => issueCard(r, i)));

    const all = await api('/api/tickets?' + qs({ ...range(), category: '' }));
    const done = [];
    for (const r of all) for (const x of r.resolved) done.push([r, x]);
    $('#t-resolved').replaceChildren(...(done.length ? done.map(([r, x]) => el('tr', {},
      el('td', {}, r.ticket), el('td', {}, day(r.date)), el('td', {}, labelFor(x.field)),
      el('td', {}, x.value + (x.note ? ` — ${x.note}` : '')), el('td', {}, x.resolved_by || ''),
      el('td', {}, el('button', { class: 'btn small', on: { click: async () => {
        await api(`/api/resolve/${r.ticket}/${x.field}`, { method: 'DELETE' }); toast('Undone'); refresh(); } } }, 'Undo'))))
      : [el('tr', {}, el('td', { colspan: 6, class: 'muted' }, 'None yet.'))]));
  }
  const labelFor = (f) => ({ presence: 'In one report only', customer: 'Customer', vehicle: 'Vehicle', product: 'Product', net_t: 'Tonnes' }[f] || f);

  function issueCard(r, i) {
    const save = async (value) => {
      if (!value) return;
      await api('/api/resolve', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ticket: r.ticket, field: i.field, value: String(value) }) });
      toast('Saved'); refresh();
    };
    const head = el('div', { class: 'head' }, el('b', {}, i.label), el('span', { class: 'muted' },
      `Ticket ${r.ticket} · ${day(r.date)} ${r.time || ''} · ${r.customer} · ${r.product} · ${fmtT(r.tonnes)} t · ${r.vehicle}`));
    let vals, act;
    if (i.field === 'presence') {
      vals = el('div', { class: 'vals' }, el('div', { class: 'val' }, el('span', {}, 'Found'), i.clerk));
      act = el('div', { class: 'act' },
        el('button', { class: 'btn small', on: { click: () => save('keep') } }, 'Real sale – keep it'),
        el('button', { class: 'btn small', on: { click: () => save('exclude') } }, 'Not a sale – leave it out'));
    } else {
      vals = el('div', { class: 'vals' },
        el('div', { class: 'val' }, el('span', {}, "Clerk's sheet"), String(i.clerk ?? '—')),
        el('div', { class: 'val' }, el('span', {}, 'Weighbridge software'), String(i.software ?? '—')));
      const other = el('input', { placeholder: 'Other value' });
      act = el('div', { class: 'act' },
        el('button', { class: 'btn small', on: { click: () => save(i.clerk) } }, 'Use clerk'),
        el('button', { class: 'btn small', on: { click: () => save(i.software) } }, 'Use software'),
        other, el('button', { class: 'btn small', on: { click: () => save(other.value.trim()) } }, 'Save'));
    }
    return el('div', { class: 'issue' }, head, vals, act);
  }

  // ---------- tickets
  async function loadTickets() {
    const rows = await api('/api/tickets?' + qs({ ...range(), q: $('#q').value.trim(), category: $('#cat').value }));
    $('#t-count').textContent = `${fmtN(rows.length)} tickets · ${fmtT(rows.reduce((a, r) => a + (r.excluded ? 0 : r.tonnes), 0))} t`;
    const shown = rows.slice(0, 1000);
    $('#t-tickets').replaceChildren(...shown.map((r) => el('tr', { class: (r.issues.length ? 'flag ' : '') + (r.excluded ? 'excluded' : '') },
      el('td', {}, r.ticket), el('td', {}, day(r.date) + (r.date_estimated ? ' ?' : '')), el('td', {}, r.time || ''), el('td', {}, r.shift || ''),
      el('td', {}, r.customer), el('td', {}, r.product), el('td', { class: 'n' }, fmtT(r.tonnes)), el('td', {}, r.vehicle),
      el('td', {}, r.transporter), el('td', {}, r.destination), el('td', {}, r.pay === 'CA' ? 'Cash' : r.pay === 'CR' ? 'Credit' : ''),
      el('td', { class: 'n' }, r.pay === 'CA' ? fmtN(r.cash_amount) : ''), el('td', {}, r.invoice_no || ''),
      el('td', {}, el('span', { class: 'pill ' + (r.in_clerk && r.in_software ? 'ok' : 'warn') },
        r.in_clerk && r.in_software ? 'both' : r.in_clerk ? 'clerk only' : r.software_source === 'monthly' ? 'monthly only' : 'software only')))));
    if (rows.length > shown.length) $('#t-tickets').append(el('tr', {}, el('td', { colspan: 14, class: 'muted' }, `Showing the first 1,000. Narrow the dates or search, or download Excel for all.`)));
  }
  let qt; $('#q').addEventListener('input', () => { clearTimeout(qt); qt = setTimeout(loadTickets, 250); });
  $('#cat').addEventListener('change', loadTickets);

  // ---------- days
  async function loadDays() {
    const rows = (await api('/api/coverage')).reverse();
    const mark = (ok) => el('span', { class: 'pill ' + (ok ? 'ok' : 'bad') }, ok ? 'loaded' : 'missing');
    $('#t-days').replaceChildren(...rows.map((r) => {
      const notes = [];
      if (r.clerk_total_wrong) notes.push(`Sheet's printed total (${fmtT(r.clerk_printed)} t) doesn't match its own rows (${fmtT(r.clerk_rows_total)} t)`);
      if (r.monthly_only) notes.push(`${r.monthly_only} tickets only in the monthly report`);
      if (r.issues) notes.push(`${r.issues} to check`);
      return el('tr', { class: r.clerk && r.software ? '' : 'flag' }, el('td', {}, day(r.date)), el('td', {}, mark(r.clerk)), el('td', {}, mark(r.software)),
        el('td', { class: 'n' }, r.trips), el('td', { class: 'n' }, fmtT(r.tonnes)), el('td', { class: 'muted' }, notes.join(' · ')));
    }));
  }

  // ---------- uploads
  const kindName = { clerk: "Clerk's sales sheet", software_daily: 'Software report (daily)', software_monthly: 'Software report (monthly)', unknown: 'Not a sales report' };
  async function upload(fileList) {
    const files = [...fileList]; if (!files.length) return;
    const out = $('#upload-result');
    out.replaceChildren(el('div', { class: 'res' }, `Reading ${files.length} file${files.length > 1 ? 's' : ''}…`));
    const fd = new FormData(); files.forEach((f) => fd.append('files', f));
    let res;
    try { res = await api('/api/upload', { method: 'POST', body: fd }); } catch (e) { out.replaceChildren(); return; }
    const c = res.results.reduce((a, r) => ((a[r.status] = (a[r.status] || 0) + 1), a), {});
    out.replaceChildren(
      el('div', { class: 'res' }, el('b', {}, `${c.loaded || 0} loaded`), c.duplicate ? `· ${c.duplicate} already uploaded (skipped)` : '',
        c.not_a_report ? `· ${c.not_a_report} not sales reports` : '', (c.unreadable || c.not_a_pdf) ? `· ${(c.unreadable || 0) + (c.not_a_pdf || 0)} couldn't be read` : ''),
      ...res.results.filter((r) => r.status !== 'duplicate').map((r) => el('div', { class: 'res' },
        el('span', { class: 'pill ' + (r.status === 'loaded' ? (r.check_ok === false || (r.unread_lines || []).length ? 'warn' : 'ok') : 'bad') }, r.status.replace(/_/g, ' ')),
        el('b', {}, r.filename), kindName[r.kind] ? ` · ${kindName[r.kind]}` : '',
        r.date_from ? ` · ${day(r.date_from)}${r.date_to && r.date_to !== r.date_from ? ' – ' + day(r.date_to) : ''}` : '',
        r.rows != null ? ` · ${r.rows} tickets, ${fmtT(r.tonnes)} t` : '',
        r.check_ok === false ? ` · the report's printed total is ${fmtT(r.printed_tonnes)} t` : '',
        (r.unread_lines || []).length ? ` · ${r.unread_lines.length} line(s) couldn't be read` : '')));
    loadFiles();
  }
  const drop = $('#drop');
  $('#file-input').addEventListener('change', (e) => { upload(e.target.files); e.target.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => upload(e.dataTransfer.files));

  async function loadFiles() {
    const rows = await api('/api/files');
    $('#t-files').replaceChildren(...rows.map((f) => {
      const unread = JSON.parse(f.unread_lines || '[]').length;
      const check = f.check_ok === 1 ? el('span', { class: 'pill ok' }, 'adds up')
        : f.check_ok === 0 ? el('span', { class: 'pill warn', title: `Printed total ${f.printed_tonnes} t` }, `printed total ${fmtT(f.printed_tonnes)} t`)
        : el('span', { class: 'pill mute' }, '—');
      return el('tr', {},
        el('td', {}, f.date_from ? day(f.date_from) + (f.date_to && f.date_to !== f.date_from ? ' – ' + day(f.date_to) : '') : '—'),
        el('td', {}, kindName[f.kind] || f.kind),
        el('td', {}, el('a', { href: `/api/files/${f.id}/pdf`, target: '_blank', rel: 'noopener' }, f.filename)),
        el('td', { class: 'n' }, f.rows ?? ''), el('td', { class: 'n' }, fmtT(f.tonnes)),
        el('td', {}, check, unread ? el('span', { class: 'pill warn' }, `${unread} unread`) : ''),
        el('td', {}, el('span', { class: 'pill ' + (f.status === 'loaded' ? 'ok' : 'mute') }, f.status === 'replaced' ? 'replaced by newer' : f.status.replace(/_/g, ' '))),
        el('td', { class: 'muted' }, (f.uploaded_at || '').replace('T', ' ').slice(0, 16) + (f.uploaded_by ? ` · ${f.uploaded_by}` : '')),
        el('td', {}, el('button', { class: 'btn small', on: { click: async () => {
          if (!window.confirm(`Remove ${f.filename} and its tickets?`)) return;
          await api(`/api/files/${f.id}`, { method: 'DELETE' }); toast('Removed'); loadFiles(); } } }, 'Remove')));
    }));
  }

  // ---------- refresh
  async function badge() {
    const d = await api('/api/dashboard?' + qs(range()));
    const b = $('#badge-issues'); b.hidden = !d.totals.open_issues; b.textContent = d.totals.open_issues;
  }
  async function refresh() {
    try {
      if (tab === 'dashboard') await loadDashboard();
      if (tab === 'checking') await loadChecking();
      if (tab === 'tickets') await loadTickets();
      if (tab === 'days') await loadDays();
      if (tab === 'uploads') await loadFiles();
      if (tab !== 'dashboard') await badge(); else $('#badge-issues').hidden = !Number($('#k-issues').textContent.replace(/,/g, '')), $('#badge-issues').textContent = $('#k-issues').textContent;
    } catch (e) { if (e.message !== 'login') console.error(e); }
  }

  function start(user) {
    $('#login').hidden = true; $('#app').hidden = false; $('#who').textContent = user;
    fillMonths();
    const h = location.hash.slice(1);
    go(['dashboard', 'checking', 'tickets', 'days', 'uploads'].includes(h) ? h : 'dashboard');
  }
  fetch('/api/me').then((r) => (r.ok ? r.json().then((j) => start(j.user)) : showLogin()));
})();
