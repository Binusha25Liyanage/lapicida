/* LAPICIDA — web UI controller.
 * Talks to Python through window.pywebview.api (see app/bridge.py).
 * Python pushes events with LAP.onEvents([...]).
 */
(() => {
  'use strict';

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const api = () => window.pywebview.api;
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icons = () => window.lucide && lucide.createIcons();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const FIELD_LABELS = {
    pages: 'Pages', copies: 'Copies', paper: 'Paper size', orientation: 'Orientation', sides: 'Sides',
    color: 'Color', scaling: 'Scaling', custom_pct: 'Custom %', per_sheet: 'Pages per sheet',
  };
  const TEXT_FIELDS = ['pages', 'copies', 'custom_pct'];

  const S = {
    rows: [], sel: new Set(), anchor: null, settings: {}, choices: {}, perFileKeys: [],
    printing: false, logText: [], logBig: false, ready: false,
  };

  // =====================================================================
  //  Events from Python
  // =====================================================================
  window.LAP = {
    onEvents(batch) {
      for (const e of batch) {
        try { handle(e); } catch (err) { console.error(err); }
      }
    },
  };

  function handle(e) {
    switch (e.type) {
      case 'log': appendLog(e); break;
      case 'files': setRows(e.rows); break;
      case 'progress': setProgress(e.value, e.max, e.label); break;
      case 'printing': onPrinting(e); break;
      case 'ask': askPause(e); break;
      case 'chip': setChip(e.status); break;
    }
  }

  // =====================================================================
  //  Log
  // =====================================================================
  const MAX_LOG = 3000;
  function appendLog({ ts, level, msg }) {
    const box = $('#log');
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    const div = document.createElement('div');
    div.className = 'log-line';
    div.innerHTML = `<span class="text-light-outline-variant">${esc(ts)}</span> <span class="tag-${esc(level)}">[${esc(level)}]</span> <span class="msg-${esc(level)}">${esc(msg)}</span>`;
    box.appendChild(div);
    S.logText.push(`${ts}  ${level.padEnd(5)}  ${msg}`);
    while (box.childElementCount > MAX_LOG) { box.firstElementChild.remove(); S.logText.shift(); }
    if (nearBottom) box.scrollTop = box.scrollHeight;
  }

  // =====================================================================
  //  File table
  // =====================================================================
  function byCell(r) {
    if (r.kind === 'error') return `<span class="pill-error" title="${esc(r.error)}">Error</span>`;
    if (r.by === 'Default') return `<span class="text-light-on-surface-variant">Default</span>`;
    if (r.by.startsWith('Manual')) return `<span class="pill-manual">Manual</span>`;
    return `<span class="pill-rule">${esc(r.by)}</span>`;
  }

  function setRows(rows) {
    S.rows = rows || [];
    const ids = new Set(S.rows.map((r) => r.id));
    S.sel = new Set([...S.sel].filter((i) => ids.has(i)));
    renderRows();
  }

  function renderRows() {
    const tb = $('#rows');
    tb.innerHTML = S.rows.map((r) => {
      const sel = S.sel.has(r.id) ? ' is-selected' : '';
      const sub = r.kind === 'manual' ? 'text-ochre-ink' : r.kind === 'rule' ? 'text-rule-ink' : 'text-light-on-surface-variant';
      const strong = r.paper.startsWith('Auto') ? '' : ' font-medium';
      return `<tr data-id="${r.id}" class="row-${r.kind}${sel}" title="${esc(r.info)}">
        <td class="num ${sub}">${r.n}</td>
        <td class="text-ink ${r.kind === 'manual' || sel ? 'font-medium' : ''} max-w-[340px] truncate">${esc(r.name)}</td>
        <td class="num ${sub}">${esc(r.type)}</td>
        <td class="num">${esc(r.pages)}</td>
        <td class="num${strong}">${esc(r.paper)}</td>
        <td>${esc(r.orient)}</td>
        <td>${esc(r.scaling)}</td>
        <td class="num">${esc(r.copies)}</td>
        <td>${esc(r.color)}</td>
        <td class="num">${esc(r.sheet)}</td>
        <td>${byCell(r)}</td></tr>`;
    }).join('');
    $('#empty').hidden = S.rows.length > 0;
    updateSelectionUi();
  }

  function updateSelectionUi() {
    const n = S.rows.length, s = S.sel.size;
    const man = S.rows.filter((r) => r.kind === 'manual').length;
    const rul = S.rows.filter((r) => r.kind === 'rule').length;
    $('#status').textContent = n
      ? `${n} file${n === 1 ? '' : 's'} · ${man} with own settings · ${rul} set by rules${s ? ` · ${s} selected` : ''}`
      : 'No files';
    $$('[data-needs-sel]').forEach((b) => { b.disabled = s === 0; });
    $('#print-label').textContent = s ? `Print ${s} selected` : 'Print';
  }

  function selectedIds() {
    return S.rows.filter((r) => S.sel.has(r.id)).map((r) => r.id);
  }

  function onRowClick(ev) {
    const tr = ev.target.closest('tr[data-id]');
    if (!tr) return;
    const id = +tr.dataset.id;
    const order = S.rows.map((r) => r.id);
    if (ev.shiftKey && S.anchor != null) {
      const a = order.indexOf(S.anchor), b = order.indexOf(id);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      if (!ev.ctrlKey) S.sel.clear();
      order.slice(lo, hi + 1).forEach((i) => S.sel.add(i));
    } else if (ev.ctrlKey || ev.metaKey) {
      S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id);
      S.anchor = id;
    } else {
      S.sel = new Set([id]);
      S.anchor = id;
    }
    renderRows();
  }

  // =====================================================================
  //  Settings panel
  // =====================================================================
  function fillSelect(sel, values, current) {
    sel.innerHTML = values.map((v) => `<option value="${esc(v)}"${String(v) === String(current) ? ' selected' : ''}>${esc(v)}</option>`).join('');
  }

  function applySettings(st) {
    S.settings = st;
    $$('#panel [data-key]').forEach((el) => {
      const k = el.dataset.key;
      if (k === 'printer') return;
      if (el.type === 'checkbox') el.checked = !!st[k];
      else if (el.tagName === 'SELECT') fillSelect(el, S.choices[k] || [], st[k]);
      else el.value = st[k] ?? '';
    });
    const custom = st.scaling === 'Custom %';
    $('#custom_pct').disabled = !custom;
  }

  function setPrinters(list, current, custom) {
    const sel = $('#printer');
    sel.innerHTML = (list.length ? list : ['(no printers found)']).map((p) => `<option${p === current ? ' selected' : ''}>${esc(p)}</option>`).join('');
    S.settings.printer = current;
    $('#devmode-label').textContent = custom ? 'Custom properties set ✔' : 'Using printer defaults';
  }

  function setChip(st) {
    if (!st) return;
    const dot = $('#chip-dot');
    dot.className = 'w-2.5 h-2.5 rounded-full inline-block ' +
      (st.level === 'ok' ? 'bg-verdigris' : st.level === 'warn' ? 'bg-ochre' : 'bg-terracotta');
    $('#chip-text').textContent = `${st.name} · ${st.text}`;
  }

  async function onSettingChange(el) {
    const k = el.dataset.key;
    let v = el.type === 'checkbox' ? el.checked : el.value;
    if (k === 'copies' || k === 'custom_pct' || k === 'margin_mm') {
      v = parseInt(v, 10);
      if (Number.isNaN(v) || v < (k === 'margin_mm' ? 0 : 1)) v = k === 'custom_pct' ? 100 : k === 'margin_mm' ? 0 : 1;
      el.value = v;
    }
    S.settings[k] = v;
    if (k === 'scaling') $('#custom_pct').disabled = v !== 'Custom %';
    const rows = await api().set_setting(k, v);
    setRows(rows);
    if (k === 'printer') {
      setChip(await api().printer_status(v));
      $('#devmode-label').textContent = 'Using printer defaults';
    }
  }

  // =====================================================================
  //  Modals
  // =====================================================================
  function openModal(html, { onClose } = {}) {
    const root = $('#modal-root');
    const wrap = document.createElement('div');
    wrap.className = 'backdrop';
    wrap.innerHTML = html;
    root.appendChild(wrap);
    icons();
    const close = () => { wrap.remove(); onClose && onClose(); };
    wrap.addEventListener('mousedown', (e) => { if (e.target === wrap) wrap.dataset.downOnBackdrop = '1'; });
    wrap.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', close));
    wrap._close = close;
    const first = wrap.querySelector('input:not([disabled]), select, .btn-primary');
    first && setTimeout(() => first.focus(), 30);
    return { el: wrap, close };
  }

  function topModal() {
    const all = $$('#modal-root > .backdrop');
    return all[all.length - 1];
  }

  function dialogShell({ title, sub = '', chip = '', body = '', foot = '', width = 'w-[460px]' }) {
    return `<div role="dialog" class="dialog ${width}">
      <header class="dialog-head">
        <div>
          <h1 class="dialog-title">${title}</h1>
          ${sub ? `<p class="text-body-sm text-light-on-surface-variant mt-0.5">${sub}</p>` : ''}
          ${chip}
        </div>
        <button type="button" data-close class="p-1 rounded hover:bg-parchment text-granite" aria-label="Close"><i data-lucide="x" class="w-4 h-4"></i></button>
      </header>
      <div class="overflow-y-auto">${body}</div>
      <footer class="dialog-foot">${foot}</footer>
    </div>`;
  }

  function confirmDialog({ title, message, ok = 'OK', cancel = 'Cancel', tone = 'normal', icon = 'help-circle' }) {
    return new Promise((resolve) => {
      let done = false;
      const iconBox = tone === 'danger'
        ? 'bg-[#F3DED8] border-terracotta text-terracotta'
        : tone === 'warn' ? 'bg-ochre-tint border-ochre text-ochre-ink' : 'bg-limestone border-granite text-bronze';
      const m = openModal(`<div role="alertdialog" class="dialog w-[460px]">
        <div class="p-gutter-xl flex items-start gap-gutter-lg">
          <div class="w-12 h-12 rounded border ${iconBox} flex items-center justify-center shrink-0"><i data-lucide="${icon}" class="w-6 h-6"></i></div>
          <div class="min-w-0">
            <h1 class="dialog-title mb-gutter-xs">${esc(title)}</h1>
            <p class="text-body-md text-ink leading-relaxed whitespace-pre-line">${esc(message)}</p>
          </div>
        </div>
        <footer class="dialog-foot justify-end">
          ${cancel ? `<button type="button" class="btn-secondary" data-no>${esc(cancel)}</button>` : ''}
          <button type="button" class="${tone === 'danger' ? 'btn-primary !bg-terracotta !border-terracotta' : 'btn-primary'}" data-yes>${esc(ok)}</button>
        </footer></div>`, { onClose: () => { if (!done) resolve(false); } });
      m.el.querySelector('[data-yes]').onclick = () => { done = true; m.close(); resolve(true); };
      const no = m.el.querySelector('[data-no]');
      if (no) no.onclick = () => { done = true; m.close(); resolve(false); };
      setTimeout(() => m.el.querySelector('[data-yes]').focus(), 30);
    });
  }
  const alertDialog = (title, message, tone = 'warn', icon = 'alert-triangle') =>
    confirmDialog({ title, message, ok: 'OK', cancel: '', tone, icon });

  // ---- override field rows (file settings + rule editor) ----
  function overrideFields(values, blank) {
    return S.perFileKeys.map((k) => {
      const v = values[k];
      const set = v !== undefined && v !== null && v !== '';
      const cls = `field ${set ? 'field-set' : ''} w-full`;
      let input;
      if (TEXT_FIELDS.includes(k)) {
        input = `<input type="text" data-f="${k}" value="${set ? esc(v) : ''}" placeholder="${blank}" class="${cls} font-mono placeholder:text-light-on-surface-variant">`;
      } else {
        const opts = [`<option value="">${blank}</option>`].concat((S.choices[k] || []).map((o) =>
          `<option value="${esc(o)}"${String(o) === String(v) ? ' selected' : ''}>${esc(o)}</option>`));
        input = `<select data-f="${k}" class="${cls} ${set ? '' : 'text-light-on-surface-variant'}">${opts.join('')}</select>`;
      }
      return `<div class="form-row"><label class="text-ink font-medium">${FIELD_LABELS[k]}</label>${input}</div>`;
    }).join('');
  }

  function wireOverrideHighlight(root) {
    root.querySelectorAll('[data-f]').forEach((el) => {
      const upd = () => {
        const set = el.value.trim() !== '';
        el.classList.toggle('field-set', set);
        el.classList.toggle('text-light-on-surface-variant', !set && el.tagName === 'SELECT');
      };
      el.addEventListener('input', upd);
      el.addEventListener('change', upd);
    });
  }

  function readOverrides(root) {
    const out = {};
    for (const el of root.querySelectorAll('[data-f]')) {
      const k = el.dataset.f, v = el.value.trim();
      if (!v) continue;
      if (k === 'copies' || k === 'custom_pct') {
        const n = parseInt(v, 10);
        if (Number.isNaN(n) || n < 1) throw new Error(`${FIELD_LABELS[k]} must be a number of 1 or more`);
        out[k] = n;
      } else if (k === 'pages') {
        if (!/^\s*(all|\d+\s*(-\s*\d*)?(\s*,\s*\d+\s*(-\s*\d*)?)*)\s*$/i.test(v)) throw new Error('Pages: use All or something like 1-3, 5, 8-');
        out[k] = v;
      } else out[k] = v;
    }
    return out;
  }

  // ---- File print settings dialog ----
  async function editDialog() {
    const ids = selectedIds();
    if (!ids.length) return alertDialog('Nothing selected', 'Select one or more files first (Ctrl / Shift + click).', 'normal', 'mouse-pointer-click');
    const info = await api().get_files(ids);
    if (!info) return;
    const title = info.count === 1 ? esc(info.name) : `${info.count} FILES SELECTED`;
    const chip = info.count === 1 ? `<div class="mt-gutter-sm inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-parchment border border-light-outline-variant font-mono text-mono-xs text-ink">
        <i data-lucide="file-check" class="w-3.5 h-3.5 text-bronze"></i><span>Detected: ${esc(info.info)}</span></div>` : '';
    const m = openModal(dialogShell({
      title: `<span class="${info.count === 1 ? 'normal-case font-body text-body-md font-semibold tracking-normal break-all' : ''}">${title}</span>`,
      sub: '(Default) = use the main settings panel / rules', chip,
      body: `<form class="p-gutter-lg space-y-2.5 text-body-md" onsubmit="return false">${overrideFields(info.manual, '(Default)')}</form>`,
      foot: `<button type="button" class="text-body-sm text-terracotta hover:underline font-medium" data-clear>Clear all overrides</button>
             <div class="flex items-center gap-gutter-sm"><button type="button" class="btn-secondary" data-close>Cancel</button>
             <button type="button" class="btn-primary" data-apply>Apply to ${info.count} file(s)</button></div>`,
    }));
    wireOverrideHighlight(m.el);
    m.el.querySelector('[data-apply]').onclick = async () => {
      let values;
      try { values = readOverrides(m.el); } catch (e) { return alertDialog('Check the values', e.message); }
      setRows(await api().edit_files(ids, values));
      m.close();
    };
    m.el.querySelector('[data-clear]').onclick = async () => { setRows(await api().reset_files(ids)); m.close(); };
  }

  // ---- Rules manager ----
  function describe(settings) {
    return Object.entries(settings || {}).map(([k, v]) => `${k.replace('_', ' ')} = ${v}`).join(', ') || '(nothing)';
  }

  async function rulesDialog() {
    let rules = JSON.parse(JSON.stringify(await api().get_rules() || []));
    let cur = null;
    const m = openModal(dialogShell({
      width: 'w-[860px]', title: 'RULES — AUTOMATIC SETTINGS BY FILE NAME',
      sub: 'Rules run when files are added. If several match, the lower rule wins. Manual settings always win.',
      body: `<div class="p-gutter-lg"><div class="bg-parchment border border-granite rounded overflow-hidden min-h-[220px] max-h-[52vh] overflow-y-auto">
        <table class="w-full text-left border-collapse">
          <thead><tr class="bg-limestone border-b border-granite text-light-on-surface-variant">
            <th class="px-gutter-md py-gutter-xs font-label text-label-sm w-16">On</th>
            <th class="px-gutter-md py-gutter-xs font-label text-label-sm w-44">Name</th>
            <th class="px-gutter-md py-gutter-xs font-label text-label-sm w-48">Matches</th>
            <th class="px-gutter-md py-gutter-xs font-label text-label-sm">Applies</th></tr></thead>
          <tbody data-rules class="divide-y divide-light-outline-variant text-body-md"></tbody></table>
        <p data-norules class="text-center text-body-sm text-light-on-surface-variant py-gutter-xl">No rules yet — click <b>Add</b> or <b>Examples</b>.</p>
        </div></div>`,
      foot: `<div class="flex items-center gap-gutter-xs">
          <button type="button" class="btn-secondary" data-r="add">Add</button>
          <button type="button" class="btn-secondary" data-r="edit">Edit</button>
          <button type="button" class="btn-secondary !text-terracotta" data-r="del">Delete</button>
          <span class="divider-v"></span>
          <button type="button" class="inline-flex items-center justify-center w-8 h-8 rounded border border-granite bg-parchment hover:bg-limestone" data-r="up" title="Move up"><i data-lucide="arrow-up" class="w-4 h-4"></i></button>
          <button type="button" class="inline-flex items-center justify-center w-8 h-8 rounded border border-granite bg-parchment hover:bg-limestone" data-r="down" title="Move down"><i data-lucide="arrow-down" class="w-4 h-4"></i></button>
          <span class="divider-v"></span>
          <button type="button" class="btn-secondary !border-light-outline-variant" data-r="examples">Examples</button></div>
        <div class="flex items-center gap-gutter-sm"><button type="button" class="btn-secondary" data-close>Cancel</button>
          <button type="button" class="btn-primary" data-r="save">Save &amp; Apply</button></div>`,
    }));
    const tb = m.el.querySelector('[data-rules]');
    const draw = () => {
      tb.innerHTML = rules.map((r, i) => `<tr data-i="${i}" class="${i === cur ? 'bg-ochre-tint' : 'bg-parchment hover:bg-limestone'} cursor-default">
        <td class="px-gutter-md py-gutter-sm"><button type="button" role="switch" aria-checked="${r.enabled !== false}" class="switch" data-toggle="${i}"><span></span></button></td>
        <td class="px-gutter-md py-gutter-sm font-medium text-ink">${esc(r.name)}</td>
        <td class="px-gutter-md py-gutter-sm font-mono text-mono-sm text-ink">${esc(r.pattern)}</td>
        <td class="px-gutter-md py-gutter-sm font-mono text-mono-sm ${i === cur ? 'text-ink' : 'text-light-on-surface-variant'}">${esc(describe(r.settings))}</td></tr>`).join('');
      m.el.querySelector('[data-norules]').hidden = rules.length > 0;
    };
    draw();
    tb.addEventListener('click', (e) => {
      const t = e.target.closest('[data-toggle]');
      if (t) { const i = +t.dataset.toggle; rules[i].enabled = rules[i].enabled === false; draw(); return; }
      const tr = e.target.closest('tr[data-i]');
      if (tr) { cur = +tr.dataset.i; draw(); }
    });
    tb.addEventListener('dblclick', (e) => { const tr = e.target.closest('tr[data-i]'); if (tr) { cur = +tr.dataset.i; act('edit'); } });
    const act = (a) => {
      if (a === 'add') ruleEditor({}, (r) => { rules.push(r); cur = rules.length - 1; draw(); });
      if (a === 'edit' && cur != null) ruleEditor(rules[cur], (r) => { rules[cur] = r; draw(); });
      if (a === 'del' && cur != null) { rules.splice(cur, 1); cur = null; draw(); }
      if ((a === 'up' || a === 'down') && cur != null) {
        const j = cur + (a === 'up' ? -1 : 1);
        if (j >= 0 && j < rules.length) { [rules[cur], rules[j]] = [rules[j], rules[cur]]; cur = j; draw(); }
      }
      if (a === 'examples') api().example_rules().then((ex) => { rules = rules.concat(ex); draw(); });
      if (a === 'save') api().save_rules(rules).then((rows) => { setRows(rows); m.close(); });
    };
    m.el.querySelectorAll('[data-r]').forEach((b) => { b.onclick = () => act(b.dataset.r); });
  }

  function ruleEditor(rule, onOk) {
    const m = openModal(dialogShell({
      title: 'RULE',
      body: `<form class="p-gutter-lg space-y-3 text-body-md" onsubmit="return false">
        <div class="form-row"><label class="text-ink font-medium">Rule name</label>
          <input type="text" data-rn value="${esc(rule.name || '')}" class="field w-full"></div>
        <div class="grid grid-cols-[140px_1fr] items-start gap-gutter-md"><label class="text-ink font-medium pt-1.5">File name matches</label>
          <div><input type="text" data-rp value="${esc(rule.pattern || '')}" class="field w-full font-mono">
          <p class="text-body-sm text-light-on-surface-variant mt-1">Text = name contains · .xlsx = extension · *Legal*.pdf = wildcard</p></div></div>
        <div class="form-row"><label class="text-ink font-medium">Enabled</label>
          <div><button type="button" role="switch" aria-checked="${rule.enabled !== false}" class="switch" data-re><span></span></button></div></div>
        <div class="pt-gutter-sm border-t border-light-outline-variant">
          <h2 class="section-title text-light-on-surface-variant mb-gutter-sm">SETTINGS THIS RULE APPLIES</h2>
          <div class="space-y-2">${overrideFields(rule.settings || {}, '(Not set)')}</div></div>
      </form>`,
      foot: `<span></span><div class="flex items-center gap-gutter-sm"><button type="button" class="btn-secondary" data-close>Cancel</button>
        <button type="button" class="btn-primary" data-ok>OK</button></div>`,
    }));
    wireOverrideHighlight(m.el);
    const sw = m.el.querySelector('[data-re]');
    sw.onclick = () => sw.setAttribute('aria-checked', sw.getAttribute('aria-checked') !== 'true');
    m.el.querySelector('[data-ok]').onclick = () => {
      const pattern = m.el.querySelector('[data-rp]').value.trim();
      if (!pattern) return alertDialog('Missing pattern', 'Enter what the file name should match.');
      let settings;
      try { settings = readOverrides(m.el); } catch (e) { return alertDialog('Check the values', e.message); }
      if (!Object.keys(settings).length) return alertDialog('No settings', 'Choose at least one setting for this rule.');
      onOk({ name: m.el.querySelector('[data-rn]').value.trim() || pattern, pattern,
             enabled: sw.getAttribute('aria-checked') === 'true', settings });
      m.close();
    };
  }

  // ---- paper change pause (asked by the print worker) ----
  function askPause(e) {
    let answered = false;
    const m = openModal(`<div role="alertdialog" class="dialog w-[440px]">
      <div class="p-gutter-xl flex items-start gap-gutter-lg">
        <div class="w-12 h-12 rounded bg-ochre-tint border border-ochre flex items-center justify-center shrink-0">
          <svg viewBox="0 0 24 24" class="w-7 h-7 text-ochre-ink" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
            <path d="M6 14H4a2 2 0 0 0-2 2v3a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2h-2"></path>
            <path d="M7 14V4a1 1 0 0 1 1-1h8a1 1 0 0 1 1 1v10"></path><path d="M9.5 7h5"></path><path d="M9.5 10h5"></path></svg>
        </div>
        <div><h1 class="dialog-title mb-gutter-xs">${esc(e.title)}</h1>
          <p class="text-body-md text-ink leading-relaxed">${esc(e.message)}</p></div>
      </div>
      <footer class="dialog-foot justify-end">
        <button type="button" class="btn-secondary" data-no>Cancel</button>
        <button type="button" class="btn-primary" data-yes>OK, continue</button></footer></div>`,
    { onClose: () => { if (!answered) api().answer(e.token, false); } });
    m.el.querySelector('[data-yes]').onclick = () => { answered = true; api().answer(e.token, true); m.close(); };
    m.el.querySelector('[data-no]').onclick = () => { answered = true; api().answer(e.token, false); m.close(); };
  }

  // =====================================================================
  //  Preview
  // =====================================================================
  const PV = { open: false, idx: 0, count: 0, sheet: 0, token: 0, cache: {} };

  function openPreview() {
    if (!S.rows.length) return alertDialog('Nothing to preview', 'Add some files first.', 'normal', 'eye');
    const sel = selectedIds();
    PV.idx = sel.length ? S.rows.findIndex((r) => r.id === sel[0]) : 0;
    PV.open = true;
    const root = $('#preview-root');
    root.innerHTML = `<div class="fixed inset-0 z-30 bg-limestone flex flex-col" style="animation: dlg-in 150ms cubic-bezier(0.2,0,0,1)">
      <header class="bg-slate text-on-slate px-gutter-lg py-gutter-sm border-b border-granite flex items-center justify-between shrink-0 gap-gutter-md">
        <div class="flex items-center gap-gutter-sm">
          <img src="img/icon.png" alt="" class="w-6 h-6 rounded-sm object-cover">
          <h1 class="font-headline text-title-md text-on-slate tracking-wider">PRINT PREVIEW</h1>
        </div>
        <div class="flex items-center gap-gutter-xs min-w-0">
          <button type="button" class="btn-dark" data-pv="prev-file">◀ File</button>
          <select data-pv-file class="w-[460px] min-w-0 rounded border-granite bg-parchment text-ink text-body-sm py-1 px-gutter-sm font-medium focus:ring-bronze focus:border-bronze"></select>
          <button type="button" class="btn-dark" data-pv="next-file">File ▶</button>
          <button type="button" class="inline-flex items-center justify-center w-8 h-8 rounded bg-ink hover:bg-granite text-on-slate border border-granite ml-gutter-xs" data-pv="refresh" title="Refresh"><i data-lucide="refresh-cw" class="w-4 h-4"></i></button>
          <button type="button" class="inline-flex items-center justify-center w-8 h-8 rounded bg-ink hover:bg-terracotta text-on-slate border border-granite ml-gutter-xs" data-pv="close" title="Close (Esc)"><i data-lucide="x" class="w-4 h-4"></i></button>
        </div>
      </header>
      <div class="bg-parchment border-b border-granite px-gutter-lg py-1.5 flex items-center justify-between gap-gutter-md shrink-0">
        <p data-pv-info class="font-mono text-mono-sm text-ink truncate">Preparing…</p>
        <span data-pv-dev class="font-mono text-mono-xs text-light-on-surface-variant whitespace-nowrap"></span>
      </div>
      <main class="flex-1 grid grid-cols-[128px_1fr] min-h-0">
        <aside data-pv-thumbs class="bg-parchment border-r border-granite p-gutter-md flex flex-col items-center gap-gutter-md overflow-y-auto"></aside>
        <section data-pv-canvas class="bg-stone-canvas flex items-center justify-center p-gutter-xl overflow-hidden relative">
          <img data-pv-img alt="" class="max-w-full max-h-full shadow-2xl bg-white" hidden>
          <div data-pv-msg class="text-on-slate font-mono text-mono-sm flex items-center gap-gutter-sm"><i data-lucide="loader" class="w-4 h-4 animate-spin"></i>Rendering…</div>
        </section>
      </main>
      <footer class="bg-parchment border-t border-granite px-gutter-lg py-gutter-sm flex items-center justify-between shrink-0">
        <div class="flex items-center gap-gutter-sm">
          <button type="button" class="px-gutter-md py-1 rounded border border-granite bg-limestone hover:bg-parchment text-ink text-label-md" data-pv="prev">◀ Sheet</button>
          <span data-pv-count class="font-mono text-mono-sm text-ink px-gutter-sm tabular-nums min-w-[110px] text-center">–</span>
          <button type="button" class="px-gutter-md py-1 rounded border border-granite bg-limestone hover:bg-parchment text-ink text-label-md" data-pv="next">Sheet ▶</button>
        </div>
        <p class="text-body-sm text-light-on-surface-variant">Shown with a 4 mm printer edge. Copies are not repeated in preview. ← → sheets · PgUp/PgDn files · Esc close</p>
      </footer></div>`;
    icons();
    const fileSel = root.querySelector('[data-pv-file]');
    fileSel.innerHTML = S.rows.map((r, i) => `<option value="${i}">${r.n}. ${esc(r.name)}</option>`).join('');
    fileSel.onchange = () => loadPreview(+fileSel.value);
    root.querySelectorAll('[data-pv]').forEach((b) => { b.onclick = () => pvAction(b.dataset.pv); });
    root.querySelector('[data-pv-thumbs]').addEventListener('click', (e) => {
      const t = e.target.closest('[data-sheet]');
      if (t) showSheet(+t.dataset.sheet);
    });
    loadPreview(PV.idx);
  }

  function closePreview() { PV.open = false; PV.token++; $('#preview-root').innerHTML = ''; }

  function pvAction(a) {
    if (a === 'close') return closePreview();
    if (a === 'prev') return showSheet(PV.sheet - 1);
    if (a === 'next') return showSheet(PV.sheet + 1);
    if (a === 'prev-file' && PV.idx > 0) return loadPreview(PV.idx - 1);
    if (a === 'next-file' && PV.idx < S.rows.length - 1) return loadPreview(PV.idx + 1);
    if (a === 'refresh') return loadPreview(PV.idx);
  }

  async function loadPreview(i) {
    const root = $('#preview-root');
    const row = S.rows[i];
    if (!row) return;
    PV.idx = i; PV.sheet = 0; PV.count = 0; PV.cache = {};
    const token = ++PV.token;
    root.querySelector('[data-pv-file]').value = String(i);
    root.querySelector('[data-pv-info]').textContent = `Preparing ${row.name}…`;
    root.querySelector('[data-pv-thumbs]').innerHTML = '';
    root.querySelector('[data-pv-img]').hidden = true;
    const msg = root.querySelector('[data-pv-msg]');
    msg.hidden = false;
    msg.innerHTML = '<i data-lucide="loader" class="w-4 h-4 animate-spin"></i>Rendering…';
    icons();
    const res = await api().preview_prepare(row.id);
    if (token !== PV.token) return;
    if (!res || res.error) {
      root.querySelector('[data-pv-info]').textContent = `Cannot preview: ${res ? res.error : 'unknown error'}`;
      msg.innerHTML = '<i data-lucide="alert-triangle" class="w-4 h-4"></i>Nothing to show';
      icons();
      return;
    }
    PV.count = res.count;
    const pill = res.kind === 'manual' ? 'pill-manual' : res.kind === 'rule' ? 'pill-rule' : 'inline-block px-1.5 py-0.5 rounded-sm bg-limestone text-light-on-surface-variant text-label-sm';
    root.querySelector('[data-pv-info]').innerHTML = `${esc(res.info)}${res.assumed ? ` <span class="text-light-on-surface-variant">(printer paper shown as ${esc(res.paper)})</span>` : ''} <span class="${pill} ml-1">set by: ${esc(res.by)}</span>`;
    root.querySelector('[data-pv-dev]').textContent = `${res.printer} · ${res.dpi} DPI`;
    setRows(await api().rows());   // refresh detection results in the table
    if (!res.count) { msg.innerHTML = 'No pages selected (check the Pages setting)'; return; }
    const thumbs = root.querySelector('[data-pv-thumbs]');
    const tw = res.landscape ? 'w-28 h-20' : 'w-20 h-28';
    thumbs.innerHTML = Array.from({ length: res.count }, (_, k) => `<button type="button" data-sheet="${k}" class="flex flex-col items-center gap-1 shrink-0">
        <div class="${tw} bg-white border border-granite rounded-sm shadow-sm overflow-hidden flex items-center justify-center"><img data-thumb="${k}" alt="" class="w-full h-full object-contain"></div>
        <span class="font-mono text-mono-xs text-light-on-surface-variant">Sheet ${k + 1}</span></button>`).join('');
    await showSheet(0);
    for (let k = 0; k < Math.min(res.count, 60); k++) {          // thumbnails, lazily
      if (token !== PV.token) return;
      const url = await api().preview_sheet(row.id, k, true);
      const img = thumbs.querySelector(`[data-thumb="${k}"]`);
      if (img && url) img.src = url;
    }
  }

  async function showSheet(k) {
    if (!PV.open || k < 0 || k >= PV.count) return;
    PV.sheet = k;
    const root = $('#preview-root');
    const row = S.rows[PV.idx];
    const url = PV.cache[k] || (PV.cache[k] = await api().preview_sheet(row.id, k, false));
    if (!PV.open || PV.sheet !== k) return;
    const img = root.querySelector('[data-pv-img]');
    img.src = url; img.hidden = false;
    root.querySelector('[data-pv-msg]').hidden = true;
    root.querySelector('[data-pv-count]').textContent = `Sheet ${k + 1} of ${PV.count}`;
    root.querySelectorAll('[data-sheet]').forEach((b) => {
      const on = +b.dataset.sheet === k;
      b.firstElementChild.classList.toggle('ring-2', on);
      b.firstElementChild.classList.toggle('ring-bronze', on);
      b.lastElementChild.className = `font-mono text-mono-xs ${on ? 'text-ink font-medium' : 'text-light-on-surface-variant'}`;
      if (on) b.scrollIntoView({ block: 'nearest' });
    });
  }

  // =====================================================================
  //  Printing
  // =====================================================================
  function setProgress(value, max, label) {
    const pct = max ? Math.round((value / max) * 100) : 0;
    $('#bar').style.width = `${pct}%`;
    if (label) $('#bar-label').textContent = label;
  }

  function onPrinting(e) {
    S.printing = e.active;
    $('#print-btn').disabled = e.active;
    $('#stop-btn').disabled = !e.active;
    if (e.active) {
      setProgress(0, e.total, `Preparing ${e.total} file(s)…`);
      return;
    }
    const errs = e.errors || [];
    setProgress(1, 1, errs.length ? `Finished with ${errs.length} error(s)` : `Sent ${e.sent} file(s) to the print queue ✔`);
    if (errs.length) alertDialog('Some files failed', `Details are in the Activity Log.\n\n${errs.join('\n')}`, 'danger', 'alert-octagon');
  }

  async function doPrint() {
    if (S.printing) return;
    if (!S.rows.length) return alertDialog('Nothing to print', 'Add some files first.', 'normal', 'printer');
    const ids = selectedIds();
    $('#bar-label').textContent = 'Checking printer…';
    const pre = await api().print_precheck(ids);
    if (!pre.ok) {
      if (pre.printers) setPrinters(pre.printers.printers, pre.printers.printer, pre.printers.devmodeCustom);
      $('#bar-label').textContent = 'Ready';
      return alertDialog('Cannot print', pre.error);
    }
    setChip(await api().printer_status());
    if (!pre.printerOk) {
      const go = await confirmDialog({ title: 'Printer problems', tone: 'danger', icon: 'alert-triangle', ok: 'Send anyway',
        message: 'The printer check found problems (see the Activity Log).\nSend the files anyway? They will wait in the print queue.' });
      if (!go) { api().ui_log('WARN', 'Print cancelled after failed printer check'); $('#bar-label').textContent = 'Ready'; return; }
    }
    const ok = await confirmDialog({ title: 'Print', icon: 'printer', ok: 'Print',
      message: `Print ${pre.count} file(s) (${pre.selected ? 'selected' : 'all'}) on “${pre.printer}”?` });
    if (!ok) { $('#bar-label').textContent = 'Ready'; return; }
    await api().print_start(ids);
  }

  // =====================================================================
  //  Actions
  // =====================================================================
  const ACTIONS = {
    'add-files': async () => setRows(await api().add_files()),
    'add-folder': async () => setRows(await api().add_folder()),
    remove: async () => { setRows(await api().remove(selectedIds())); S.sel.clear(); updateSelectionUi(); },
    clear: async () => {
      if (S.rows.length && !(await confirmDialog({ title: 'Clear list', message: `Remove all ${S.rows.length} file(s) from the list?`, ok: 'Clear', icon: 'trash-2' }))) return;
      S.sel.clear(); setRows(await api().clear());
    },
    up: async () => setRows(await api().move(selectedIds(), -1)),
    down: async () => setRows(await api().move(selectedIds(), 1)),
    sort: async () => setRows(await api().sort_files()),
    edit: editDialog,
    'reset-sel': async () => setRows(await api().reset_files(selectedIds())),
    rules: rulesDialog,
    check: async () => setChip(await api().check_printer()),
    queue: () => api().open_queue(),
    'copy-log': async () => { await api().copy_text(S.logText.join('\n')); flash('#bar-label', 'Log copied to clipboard'); },
    'save-log': () => api().save_log(S.logText.join('\n')),
    'log-folder': () => api().open_log_folder(),
    'clear-log': () => { $('#log').innerHTML = ''; S.logText = []; },
    'log-size': () => { S.logBig = !S.logBig; $('#log').classList.toggle('h-44', !S.logBig); $('#log').classList.toggle('h-96', S.logBig); },
    'refresh-printers': async () => { const r = await api().refresh_printers(); setPrinters(r.printers, r.printer, r.devmodeCustom); setChip(await api().printer_status()); },
    properties: async () => { const custom = await api().printer_properties(); $('#devmode-label').textContent = custom ? 'Custom properties set ✔' : 'Using printer defaults'; },
    'copies-dec': () => stepCopies(-1),
    'copies-inc': () => stepCopies(1),
    'save-defaults': async () => { if (await api().save_defaults()) flash('#bar-label', 'Settings saved as default'); },
    'reset-defaults': async () => { const r = await api().reset_defaults(); applySettings(r.settings); setRows(r.rows); $('#devmode-label').textContent = 'Using printer defaults'; },
    shortcut: async () => {
      if (await api().create_shortcut()) alertDialog('Shortcut created', 'Desktop and Start Menu shortcuts were created.\n\nTo pin LAPICIDA to the taskbar: right-click the desktop icon → Show more options → Pin to taskbar.', 'normal', 'monitor-check');
      else alertDialog('Shortcut failed', 'Could not create the shortcut — see the Activity Log.');
    },
    preview: openPreview,
    stop: () => api().stop(),
    print: doPrint,
  };

  function stepCopies(d) {
    const el = $('#copies');
    el.value = Math.max(1, (parseInt(el.value, 10) || 1) + d);
    onSettingChange(el);
  }

  let flashTimer;
  function flash(sel, text) {
    const el = $(sel), prev = el.textContent;
    el.textContent = text;
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { if (el.textContent === text) el.textContent = S.printing ? prev : 'Ready'; }, 2500);
  }

  // =====================================================================
  //  Wiring + startup
  // =====================================================================
  function wire() {
    document.addEventListener('click', (e) => {
      const b = e.target.closest('[data-act]');
      if (b && !b.disabled && ACTIONS[b.dataset.act]) ACTIONS[b.dataset.act]();
    });
    $('#rows').addEventListener('click', onRowClick);
    $('#rows').addEventListener('dblclick', (e) => {
      const tr = e.target.closest('tr[data-id]');
      if (tr) { S.sel = new Set([+tr.dataset.id]); renderRows(); editDialog(); }
    });
    $('#table-wrap').addEventListener('click', (e) => {
      if (!e.target.closest('tr[data-id]') && !e.target.closest('thead') && !e.target.closest('button')) { S.sel.clear(); renderRows(); }
    });
    $$('#panel [data-key]').forEach((el) => {
      el.addEventListener('change', () => onSettingChange(el));
      if (el.tagName === 'INPUT' && el.type === 'text') el.addEventListener('keydown', (e) => { if (e.key === 'Enter') el.blur(); });
    });
    $('#chip').addEventListener('click', ACTIONS.check);

    document.addEventListener('keydown', (e) => {
      const inField = /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || '');
      const modal = topModal();
      if (e.key === 'Escape') {
        if (modal) { modal._close(); e.preventDefault(); return; }
        if (PV.open) { closePreview(); e.preventDefault(); return; }
      }
      if (modal || inField) return;
      if (PV.open) {
        if (e.key === 'ArrowLeft') showSheet(PV.sheet - 1);
        if (e.key === 'ArrowRight') showSheet(PV.sheet + 1);
        if (e.key === 'PageUp') pvAction('prev-file');
        if (e.key === 'PageDown') pvAction('next-file');
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') { S.sel = new Set(S.rows.map((r) => r.id)); renderRows(); e.preventDefault(); }
      if (e.key === 'Delete' && S.sel.size) ACTIONS.remove();
      if (e.key === 'Enter' && S.sel.size) editDialog();
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'p') { doPrint(); e.preventDefault(); }
    });
  }

  async function splashStep(pct, text) {
    $('#splash-bar').style.width = `${pct}%`;
    $('#splash-text').textContent = text;
  }

  async function start() {
    if (S.ready) return;
    S.ready = true;
    const t0 = Date.now();
    icons();
    wire();
    await splashStep(25, 'Loading settings…');
    const init = await api().init();
    S.choices = init.choices;
    S.perFileKeys = init.perFileKeys;
    $$('.app-version').forEach((el) => { el.textContent = `v${init.version}`; });
    applySettings(init.settings);
    setPrinters(init.printers, init.settings.printer, init.devmodeCustom);
    setRows(init.rows);
    await splashStep(60, 'Checking printers…');
    setChip(await api().startup_check());
    await splashStep(100, 'Ready');
    await sleep(Math.max(250, 1100 - (Date.now() - t0)));
    $('#splash').classList.add('fade-out');
    setTimeout(() => $('#splash').remove(), 300);
    if (init.askShortcut) {
      await sleep(400);
      const yes = await confirmDialog({ title: 'Desktop shortcut', icon: 'monitor', ok: 'Create shortcut', cancel: 'Not now',
        message: 'Create a desktop & Start Menu shortcut for LAPICIDA?\nYou can pin it to the taskbar afterwards.' });
      api().shortcut_answered();
      if (yes) ACTIONS.shortcut();
    }
  }

  if (window.pywebview && window.pywebview.api) start();
  else window.addEventListener('pywebviewready', start);
})();
