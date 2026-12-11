// App state, filter UI, URL-hash persistence and view switching.
import { api } from './api.js';
import { confirmDialog } from './dialog.js';
import { EDITION_COLORS, booksPerRow, esc, renderGrid, renderShelfRows, renderShelves, renderTable } from './shelf.js';
import { closeDrawer, initDetail, openDrawer, workForm } from './detail.js';
import { clickItem, initSelect, isSelecting, paint } from './select.js';
import { initPdfImport } from './pdf-import.js';
import { initAccess, openAccessDialog } from './access.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const THEME_KEY = 'theme';

function preferredTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch { /* use system preference */ }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function syncThemeButton() {
  const current = document.documentElement.dataset.theme
    || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  const next = current === 'dark' ? 'light' : 'dark';
  const label = `Switch to ${next} theme`;
  $('#toggle-theme').textContent = next === 'dark' ? '☾ Dark' : '☀ Light';
  $('#toggle-theme').setAttribute('aria-label', label);
  $('#toggle-theme').title = label;
}

const savedTheme = (() => {
  try { return localStorage.getItem(THEME_KEY); } catch { return null; }
})();
if (savedTheme === 'light' || savedTheme === 'dark') {
  document.documentElement.dataset.theme = savedTheme;
}

const DEFAULTS = {
  page: 'collection', view: 'shelf', sort: 'year', desc: true, grouped: true, all: false, contents: false,
  hide: [], edition: [], type: [], setting: [], series: [], tag: [], publisher: [], ymin: '', ymax: '', lmin: '', lmax: '', pmin: '', pmax: '', owned: false, not_physically_owned: false, pdf: false, no_pdf: false, pdf_for_sale: false, q: '', book: '',
};
let state = { ...DEFAULTS };
let meta = null;
let books = [];
let collapsed = new Set();
const PDF_SEARCH_PAGE_SIZE = 30;
const PDF_SEARCH_DELAY_MS = 350;
let pdfSearchQuery = '';
let pdfSearchOffset = 0;
let pdfSearchRevision = 0;
const pdfSearchGroups = new Map();
let pdfSearchPoll = null;
let pdfIndexRefreshing = false;
let pdfIndexRefreshPending = false;
let pdfSearchMatch = 'all';
try { collapsed = new Set(JSON.parse(localStorage.getItem('collapsedShelves') || '[]')); } catch { /* storage unavailable */ }

// ---------------------------------------------------------------- URL hash <-> state

function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  const s = { ...DEFAULTS };
  const list = (k) => (p.get(k) ? p.get(k).split('|').filter(Boolean) : []);
  const bool = (k, d) => (p.has(k) ? p.get(k) === '1' : d);
  if (p.get('page') === 'pdf-search') s.page = 'pdf-search';
  if (p.get('page') === 'pdf-import' && meta?.can_edit && meta.pdf_library_enabled) s.page = 'pdf-import';
  if (p.get('view')) s.view = p.get('view');
  if (p.get('sort')) s.sort = p.get('sort');
  s.desc = bool('desc', DEFAULTS.desc);
  s.grouped = bool('grouped', true);
  s.all = bool('all', false);
  s.contents = bool('contents', false);
  s.owned = bool('owned', false);
  s.not_physically_owned = bool('not_physically_owned', false);
  s.pdf = bool('pdf', false);
  s.no_pdf = bool('no_pdf', false);
  s.pdf_for_sale = bool('pdf_for_sale', false);
  s.hide = list('hide');
  s.edition = list('edition');
  s.type = list('type');
  s.setting = p.getAll('setting');
  s.series = p.getAll('series');
  s.tag = p.getAll('tag');
  s.publisher = p.getAll('publisher');
  s.ymin = p.get('ymin') || '';
  s.ymax = p.get('ymax') || '';
  s.lmin = p.get('lmin') || '';
  s.lmax = p.get('lmax') || '';
  s.pmin = p.get('pmin') || '';
  s.pmax = p.get('pmax') || '';
  s.q = p.get('q') || '';
  s.book = p.get('book') || '';
  return s;
}

function writeHash() {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(state)) {
    const d = DEFAULTS[k];
    if (Array.isArray(v)) {
      // Free-text names may contain pipes; repeated parameters also preserve blanks.
      if (k === 'publisher' || k === 'setting' || k === 'series' || k === 'tag') v.forEach(value => p.append(k, value));
      else if (v.length) p.set(k, v.join('|'));
    }
    else if (typeof v === 'boolean') { if (v !== d) p.set(k, v ? '1' : '0'); }
    else if (v !== d && v !== '') p.set(k, v);
  }
  const h = p.toString();
  history.replaceState(null, '', h ? '#' + h : location.pathname);
}

// ---------------------------------------------------------------- filter UI

function buildChecklists() {
  $('#edition-list').innerHTML = meta.editions.map(e => `
    <label class="check"><input type="checkbox" data-list="edition" value="${e}">
      <span class="swatch" style="background:${EDITION_COLORS[e] || '#555'}"></span>${e}</label>`).join('');
  $('#type-list').innerHTML = meta.book_types.map(t => `
    <label class="check"><input type="checkbox" data-list="type" value="${t}">${t}</label>`).join('');
  buildCatalogChecklists();
  $('#export-edition').innerHTML = '<option value="">All editions</option>' +
    meta.editions.map(e => `<option value="${e}">${e}</option>`).join('');
  // Purchase details are for editors, so readers aren't offered the insurance inventory.
  if (!meta.can_edit) $('#export-scope option[value="insurance"]')?.remove();
  $('#sort-quick').innerHTML = $('#sort').innerHTML;
  $('#pdf-search-editions').innerHTML =
    '<button class="secondary" type="button" data-all-editions aria-pressed="true">All editions</button>' +
    meta.editions.map(e => `<button class="secondary" type="button" data-edition="${esc(e)}" aria-pressed="true">${esc(e)}</button>`).join('');
  const pdfType = $('#pdf-search-type');
  if (pdfType) {
    pdfType.innerHTML = '<option value="">All types</option>' +
      meta.book_types.map(t => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
  }
  if (meta.year_min) { $('#year-min').placeholder = meta.year_min; $('#year-max').placeholder = meta.year_max; }
}

function filterChecklist(key) {
  const input = $(`[data-checklist-filter="${key}"]`);
  const term = (input?.value || '').trim().toLowerCase();
  $$(`#${key}-list .check`).forEach(label => {
    label.hidden = Boolean(term) && !label.textContent.toLowerCase().includes(term);
  });
}

function buildCatalogChecklist(key, names, blankLabel) {
  const choices = [...new Set([...(names || []), ...state[key]])]
    .filter(Boolean).sort((a, b) => a.localeCompare(b));
  const items = blankLabel ? ['', ...choices] : choices;
  $(`#${key}-list`).innerHTML = items.length
    ? items.map(name => `
      <label class="check"><input type="checkbox" data-list="${key}" value="${esc(name)}">${esc(name || blankLabel)}</label>`).join('')
    : '<p class="rmeta">None yet</p>';
  filterChecklist(key);
}

function buildCatalogChecklists() {
  buildCatalogChecklist('setting', meta.settings, 'No setting set');
  buildCatalogChecklist('series', meta.series, null);
  buildCatalogChecklist('publisher', meta.publishers, 'None');
  if ($('#tag-list')) buildCatalogChecklist('tag', meta.tags, null);
  const pdfSetting = $('#pdf-search-setting');
  if (pdfSetting) {
    const cur = pdfSetting.value;
    pdfSetting.innerHTML = '<option value="">All settings</option>' +
      (meta.settings || []).map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join('');
    pdfSetting.value = cur;
  }
}

// ---------------------------------------------------------------- saved views & sidebar state

const SAVED_VIEWS_KEY = 'savedFilterViews';
const FILTER_GROUPS_KEY = 'filterGroupsOpen';

function loadSavedViews() {
  try {
    const parsed = JSON.parse(localStorage.getItem(SAVED_VIEWS_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter(v => v && typeof v.name === 'string' && typeof v.hash === 'string') : [];
  } catch {
    return [];
  }
}

function storeSavedViews(views) {
  try { localStorage.setItem(SAVED_VIEWS_KEY, JSON.stringify(views)); } catch { /* ignore */ }
}

function renderSavedViews() {
  const list = $('#saved-views-list');
  if (!list) return;
  const views = loadSavedViews();
  const badge = document.querySelector('[data-count-for="saved-views"]');
  if (badge) {
    badge.textContent = views.length ? String(views.length) : '';
    badge.hidden = !views.length;
  }
  if (!views.length) {
    list.innerHTML = '<p class="rmeta">Save your current filters and sort order for one-click recall.</p>';
    return;
  }
  list.innerHTML = views.map((v, idx) => `
    <div class="saved-view-row">
      <button type="button" class="saved-view-apply" data-apply-view="${idx}" title="Apply saved view">${esc(v.name)}</button>
      <button type="button" class="saved-view-del" data-delete-view="${idx}" aria-label="Delete saved view ${esc(v.name)}" title="Delete saved view">×</button>
    </div>`).join('');
}

function restoreFilterGroups() {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_GROUPS_KEY) || 'null');
    if (saved && typeof saved === 'object') {
      $$('.filter-group[data-filter-group]').forEach(group => {
        const key = group.dataset.filterGroup;
        if (Object.prototype.hasOwnProperty.call(saved, key)) group.open = Boolean(saved[key]);
      });
    }
  } catch { /* ignore */ }
}

function saveFilterGroups() {
  const map = {};
  $$('.filter-group[data-filter-group]').forEach(group => {
    map[group.dataset.filterGroup] = group.open;
  });
  try { localStorage.setItem(FILTER_GROUPS_KEY, JSON.stringify(map)); } catch { /* ignore */ }
}

function renderActiveFilters() {
  const host = $('#active-filters');
  if (!host) return;
  const chips = [];
  const chip = (label, key, val = '') =>
    `<button type="button" class="filter-chip" data-remove-filter="${esc(key)}" data-remove-val="${esc(val)}" title="Remove filter">${esc(label)} <span aria-hidden="true">×</span></button>`;
  if (state.q) chips.push(chip(`Search: “${state.q}”`, 'q'));
  if (state.owned) chips.push(chip('Physically owned', 'owned'));
  if (state.not_physically_owned) chips.push(chip('Not physically owned', 'not_physically_owned'));
  if (state.pdf) chips.push(chip('Has linked PDF', 'pdf'));
  if (state.no_pdf) chips.push(chip('Has No Linked PDF', 'no_pdf'));
  if (state.pdf_for_sale) chips.push(chip('PDF available to buy', 'pdf_for_sale'));
  if (state.all) chips.push(chip('Every release', 'all'));
  if (state.contents) chips.push(chip('Box set contents', 'contents'));
  if (state.ymin || state.ymax) {
    const range = state.ymin && state.ymax ? `${state.ymin}–${state.ymax}` : state.ymin ? `From ${state.ymin}` : `To ${state.ymax}`;
    chips.push(chip(`Year: ${range}`, 'year'));
  }
  if (state.lmin || state.lmax) {
    const range = state.lmin && state.lmax
      ? (state.lmin === state.lmax ? state.lmin : `${state.lmin}–${state.lmax}`)
      : state.lmin ? `${state.lmin}+` : `Up to ${state.lmax}`;
    chips.push(chip(`Level: ${range}`, 'level'));
  }
  if (state.pmin || state.pmax) {
    const range = state.pmin && state.pmax
      ? (state.pmin === state.pmax ? `${state.pmin}` : `${state.pmin}–${state.pmax}`)
      : state.pmin ? `${state.pmin}+` : `Up to ${state.pmax}`;
    chips.push(chip(`Pages: ${range}`, 'pages'));
  }
  state.edition.forEach(v => chips.push(chip(v, 'edition', v)));
  state.type.forEach(v => chips.push(chip(v, 'type', v)));
  state.setting.forEach(v => chips.push(chip(`Setting: ${v || 'No setting set'}`, 'setting', v)));
  state.series.forEach(v => chips.push(chip(`Series: ${v}`, 'series', v)));
  state.tag.forEach(v => chips.push(chip(`Tag: ${v}`, 'tag', v)));
  state.publisher.forEach(v => chips.push(chip(`Publisher: ${v || 'None'}`, 'publisher', v)));
  $$('[data-hide]:checked').forEach(c => {
    const text = c.closest('label')?.textContent.trim();
    if (text) chips.push(chip(text, 'hide', c.dataset.hide));
  });
  host.hidden = !chips.length;
  host.innerHTML = chips.length
    ? chips.join('') + (chips.length > 1 ? '<button type="button" class="link" data-remove-filter="all-filters">Clear all</button>' : '')
    : '';
}

function syncControls() {
  $$('.view-switch button').forEach(b => b.classList.toggle('active', b.dataset.view === state.view));
  $('#sort').value = state.sort;
  $('#sort-quick').value = state.sort;
  $('#sort-dir').textContent = state.desc ? '↓' : '↑';
  $('#sort-dir-quick').textContent = $('#sort-dir').textContent;
  $('#group-shelves').checked = state.grouped;
  $('#group-shelves').closest('label').hidden = state.view !== 'shelf';
  $('#all-releases').checked = state.all;
  $('#show-contents').checked = state.contents;
  const printMode = state.owned ? 'owned' : state.not_physically_owned ? 'missing' : 'any';
  const pdfMode = state.pdf ? 'pdf' : state.no_pdf ? 'no_pdf' : state.pdf_for_sale ? 'pdf_for_sale' : 'any';
  $$('[data-seg-print]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.segPrint === printMode)));
  $$('[data-seg-pdf]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.segPdf === pdfMode)));
  const filteredExport = $('#export-scope').value === 'filtered';
  $('#export-edition').disabled = filteredExport;
  $('#export-filtered-hint').hidden = !filteredExport;
  $('#export-csv').href = exportUrl();
  $('#year-min').value = state.ymin;
  $('#year-max').value = state.ymax;
  $('#level-min').value = state.lmin;
  $('#level-max').value = state.lmax;
  if ($('#pages-min')) $('#pages-min').value = state.pmin;
  if ($('#pages-max')) $('#pages-max').value = state.pmax;
  if ($('#search') !== document.activeElement) $('#search').value = state.q;
  $$('[data-hide]').forEach(c => { c.checked = c.dataset.hide.split('|').every(k => state.hide.includes(k)); });
  $$('[data-list]').forEach(c => { c.checked = state[c.dataset.list].includes(c.value); });
  let totalFilters = 0;
  $$('[data-filter-group]').forEach(group => {
    const g = group.dataset.filterGroup;
    if (g === 'saved-views') return;
    const count = g === 'collection'
      ? (printMode !== 'any' ? 1 : 0) + (pdfMode !== 'any' ? 1 : 0)
      : g === 'year'
        ? [$('#year-min').value, $('#year-max').value].filter(Boolean).length
        : g === 'level'
          ? [$('#level-min').value, $('#level-max').value].filter(Boolean).length
          : g === 'pages'
            ? [$('#pages-min')?.value, $('#pages-max')?.value].filter(Boolean).length
            : group.querySelectorAll('input[type="checkbox"]:checked').length;
    totalFilters += count;
    const badge = group.querySelector('[data-count-for]');
    badge.textContent = count ? String(count) : '';
    badge.hidden = !count;
  });
  const mobileBadge = $('#mobile-filter-count');
  if (mobileBadge) {
    mobileBadge.textContent = totalFilters ? String(totalFilters) : '';
    mobileBadge.hidden = !totalFilters;
  }
  renderActiveFilters();
}

function syncBranding() {
  const logo = $('#brand-logo');
  const title = $('#brand-title');
  const hasLogo = Boolean(meta.brand_logo_url);
  logo.hidden = !hasLogo;
  if (hasLogo) logo.src = meta.brand_logo_url;
  else logo.removeAttribute('src');
  // Blank title hides the text only when a logo is present; otherwise fall back to default.
  const customText = meta.brand_title;
  const text = customText === null || customText === undefined ? 'D&D Collection' : customText;
  const showText = Boolean(text) || !hasLogo;
  title.hidden = !showText;
  title.textContent = text || 'D&D Collection';
  document.title = text ? `${text} — D&D Collection Tracker` : 'D&D Collection Tracker';
}

function openBrandingDialog() {
  const dlg = $('#form-dialog');
  const currentTitle = meta.brand_title ?? 'D&D Collection';
  const render = () => {
    dlg.innerHTML = `<form method="dialog" class="bulk-form">
      <h2>Customize header branding</h2>
      <div class="grid-form">
        <label class="full">Header title
          <input name="title" maxlength="80" value="${esc(meta.brand_title ?? '')}" placeholder="D&amp;D Collection (leave blank for logo only)">
        </label>
      </div>
      <div class="brand-logo-editor">
        ${meta.brand_logo_url ? `<img class="brand-logo-preview" src="${esc(meta.brand_logo_url)}" alt="Current logo">` : '<span class="rmeta">No logo uploaded</span>'}
        <div class="actions">
          <label class="secondary" style="cursor:pointer">Upload logo<input type="file" accept="image/png,image/jpeg,image/webp" data-brand-upload hidden></label>
          ${meta.brand_logo_url ? '<button type="button" class="secondary danger" data-brand-remove>Remove logo</button>' : ''}
        </div>
      </div>
      <p class="rmeta">PNG, JPEG, or WebP. Leave title blank with a logo to show only the image, or click Reset to restore “D&amp;D Collection”.</p>
      <div class="form-error" hidden></div>
      <div class="form-actions">
        <button type="button" class="secondary" data-brand-reset>Reset title</button>
        <span style="flex:1"></span>
        <button type="button" class="secondary" data-cancel>Cancel</button>
        <button type="submit" class="primary">Save</button>
      </div>
    </form>`;
    const form = dlg.querySelector('form');
    const showErr = (msg) => { const b = form.querySelector('.form-error'); b.textContent = msg; b.hidden = false; };
    form.querySelector('[data-cancel]').onclick = () => dlg.close();
    form.querySelector('[data-brand-reset]').onclick = async () => {
      try {
        Object.assign(meta, await api.updateBranding(null));
        syncBranding();
        toast('Header title reset');
        dlg.close();
      } catch (err) { showErr(err.message); }
    };
    form.querySelector('[data-brand-upload]').onchange = async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        Object.assign(meta, await api.uploadBrandLogo(file));
        syncBranding();
        toast('Logo updated');
        render();
      } catch (err) { showErr(err.message); }
    };
    const rmBtn = form.querySelector('[data-brand-remove]');
    if (rmBtn) rmBtn.onclick = async () => {
      try {
        Object.assign(meta, await api.removeBrandLogo());
        syncBranding();
        toast('Logo removed');
        render();
      } catch (err) { showErr(err.message); }
    };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const raw = form.querySelector('[name="title"]').value.trim();
      const next = raw === '' && !meta.brand_logo_url ? null : raw;
      try {
        Object.assign(meta, await api.updateBranding(next));
        syncBranding();
        toast('Branding saved');
        dlg.close();
      } catch (err) { showErr(err.message); }
    };
  };
  render();
  dlg.showModal();
  dlg.querySelector('input[name="title"]')?.focus();
}

async function openPdfAuditDialog() {
  const dlg = $('#form-dialog');
  dlg.innerHTML = `<form method="dialog" class="audit-dialog">
    <h2>PDF link health check</h2>
    <p class="rmeta" data-audit-status>Checking linked PDFs…</p>
    <div data-audit-body></div>
    <div class="form-actions">
      <button type="button" class="secondary" data-audit-refresh>Re-check</button>
      <span style="flex:1"></span>
      <button type="button" class="primary" data-cancel>Close</button>
    </div>
  </form>`;
  dlg.querySelector('[data-cancel]').onclick = () => dlg.close();
  const statusEl = dlg.querySelector('[data-audit-status]');
  const bodyEl = dlg.querySelector('[data-audit-body]');
  const runCheck = async () => {
    statusEl.textContent = 'Checking linked PDFs…';
    bodyEl.innerHTML = '';
    try {
      const r = await api.auditPdfLinks();
      const m = r.missing.length;
      const d = r.duplicates.length;
      statusEl.textContent = !m && !d
        ? `Checked ${r.checked} linked PDF${r.checked === 1 ? '' : 's'}. All files are present and unique.`
        : `Checked ${r.checked} linked PDF${r.checked === 1 ? '' : 's'} · ${m} missing · ${d} duplicate file${d === 1 ? '' : 's'}.`;
      let html = '';
      if (m) {
        html += `<h3>Missing or unreadable PDFs (${m})</h3><ul class="audit-list">${r.missing.map(item => `
          <li class="audit-item">
            <div>
              <button type="button" class="link" data-open-work="${esc(item.work_id)}" data-open-release="${esc(item.release_id)}">${esc(item.title)}</button>
              <span class="rmeta">${esc(item.edition)} · ${esc(item.release_kind)}${item.label ? ` · ${esc(item.label)}` : ''}</span>
              <div class="rmeta">${esc(item.pdf_path)} — ${esc(item.reason)}</div>
            </div>
            <button type="button" class="secondary danger" data-unlink-release="${esc(item.release_id)}">Unlink</button>
          </li>`).join('')}</ul>`;
      }
      if (d) {
        html += `<h3>Duplicate PDF targets (${d})</h3><ul class="audit-list">${r.duplicates.map(dup => `
          <li class="audit-item audit-dup">
            <div>
              <div class="rmeta"><strong>${esc(dup.path)}</strong></div>
              <div class="audit-dup-links">${dup.releases.map(item => `
                <button type="button" class="link" data-open-work="${esc(item.work_id)}" data-open-release="${esc(item.release_id)}">${esc(item.title)} (${esc(item.edition)} · ${esc(item.release_kind)})</button>
              `).join(' · ')}</div>
            </div>
          </li>`).join('')}</ul>`;
      }
      bodyEl.innerHTML = html;
    } catch (err) {
      statusEl.textContent = `Check failed: ${err.message}`;
    }
  };
  bodyEl.onclick = async (e) => {
    const openBtn = e.target.closest('[data-open-work]');
    if (openBtn) {
      dlg.close();
      setActivePage('collection');
      openDrawer(openBtn.dataset.openWork, openBtn.dataset.openRelease);
      return;
    }
    const unlinkBtn = e.target.closest('[data-unlink-release]');
    if (unlinkBtn) {
      unlinkBtn.disabled = true;
      try {
        await api.linkPdf(unlinkBtn.dataset.unlinkRelease, '');
        toast('PDF unlinked');
        await reloadCollection({ meta: false });
        await runCheck();
      } catch (err) {
        toast(err.message, true);
        unlinkBtn.disabled = false;
      }
    }
  };
  dlg.querySelector('[data-audit-refresh]').onclick = runCheck;
  dlg.showModal();
  await runCheck();
}

function bindControls() {
  $$('.view-switch button').forEach(b => b.addEventListener('click', () => update({ view: b.dataset.view }, false)));
  bindPdfSearch();
  bindHelp();
  $('#edit-branding').addEventListener('click', openBrandingDialog);
  $('#toggle-theme').addEventListener('click', () => {
    const theme = preferredTheme() === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* theme still applies for this page */ }
    syncThemeButton();
  });
  for (const id of ['#sort', '#sort-quick']) $(id).addEventListener('change', (e) => update({ sort: e.target.value }));
  for (const id of ['#sort-dir', '#sort-dir-quick']) $(id).addEventListener('click', () => update({ desc: !state.desc }));
  bindActionsMenu();
  $('#group-shelves').addEventListener('change', (e) => update({ grouped: e.target.checked }, false));
  $('#all-releases').addEventListener('change', (e) => update({ all: e.target.checked }));
  $('#show-contents').addEventListener('change', (e) => update({ contents: e.target.checked }));
  $('#cover-size').addEventListener('input', (e) => setCoverSize(e.target.value));
  $$('[data-seg-print]').forEach(b => b.addEventListener('click', () => {
    const v = b.dataset.segPrint;
    update({ owned: v === 'owned', not_physically_owned: v === 'missing' });
  }));
  $$('[data-seg-pdf]').forEach(b => b.addEventListener('click', () => {
    const v = b.dataset.segPdf;
    update({ pdf: v === 'pdf', no_pdf: v === 'no_pdf', pdf_for_sale: v === 'pdf_for_sale' });
  }));
  $('#open-stats')?.addEventListener('click', openStatsDialog);
  const exportDialog = $('#export-dialog');
  $('#open-export')?.addEventListener('click', () => {
    syncControls();
    exportDialog?.showModal();
  });
  $$('[data-close-export]').forEach(b => b.addEventListener('click', () => exportDialog?.close()));
  for (const id of ['#year-min', '#year-max']) {
    $(id).addEventListener('change', () => update({ ymin: $('#year-min').value, ymax: $('#year-max').value }));
  }
  for (const id of ['#level-min', '#level-max']) {
    $(id).addEventListener('change', () => update({ lmin: $('#level-min').value, lmax: $('#level-max').value }));
  }
  for (const id of ['#pages-min', '#pages-max']) {
    $(id)?.addEventListener('change', () => update({ pmin: $('#pages-min').value, pmax: $('#pages-max').value }));
  }
  $$('.filter-group[data-filter-group]').forEach(group => {
    group.addEventListener('toggle', saveFilterGroups);
  });
  const saveCurrentView = () => {
    const input = $('#saved-view-name');
    const name = (input?.value || '').trim();
    if (!name) { toast('Enter a name for this view', true); input?.focus(); return; }
    writeHash();
    const hash = location.hash;
    const views = loadSavedViews().filter(v => v.name.toLowerCase() !== name.toLowerCase());
    views.unshift({ name, hash });
    storeSavedViews(views.slice(0, 30));
    if (input) input.value = '';
    renderSavedViews();
    toast(`Saved view “${name}”`);
  };
  $('#save-view-btn')?.addEventListener('click', saveCurrentView);
  $('#saved-view-name')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); saveCurrentView(); }
  });
  $('#saved-views-list')?.addEventListener('click', (e) => {
    const applyBtn = e.target.closest('[data-apply-view]');
    if (applyBtn) {
      const views = loadSavedViews();
      const view = views[Number(applyBtn.dataset.applyView)];
      if (!view) return;
      history.replaceState(null, '', view.hash || location.pathname);
      state = readHash();
      setActivePage('collection');
      syncControls();
      load();
      toast(`Applied view “${view.name}”`);
      return;
    }
    const delBtn = e.target.closest('[data-delete-view]');
    if (delBtn) {
      const idx = Number(delBtn.dataset.deleteView);
      const views = loadSavedViews();
      const [removed] = views.splice(idx, 1);
      storeSavedViews(views);
      renderSavedViews();
      if (removed) toast(`Removed view “${removed.name}”`);
    }
  });
  let t;
  $('#search').addEventListener('input', (e) => { clearTimeout(t); t = setTimeout(() => update({ q: e.target.value.trim() }), 200); });
  $('#search').addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if ($('#search').value) { $('#search').value = ''; clearTimeout(t); update({ q: '' }); }
    else $('#search').blur();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && $('#filters').classList.contains('open') && !document.querySelector('dialog[open]') && $('#drawer').hidden) {
      $('#filters').classList.remove('open');
      $('#toggle-filters').setAttribute('aria-expanded', 'false');
      $('#toggle-filters').setAttribute('aria-label', 'Show filters');
      $('#toggle-filters').focus();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]') || !$('#drawer').hidden) return;
    if (e.target.closest('input, textarea, select, [contenteditable]')) return;
    if (e.key === '/' && state.page === 'collection') {
      e.preventDefault();
      $('#search').focus();
      $('#search').select();
    } else if (e.key === '?') {
      e.preventDefault();
      $('#open-help').click();
    }
  });
  $$('[data-checklist-filter]').forEach(input => {
    input.addEventListener('input', () => filterChecklist(input.dataset.checklistFilter));
  });
  $('#active-filters').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-remove-filter]');
    if (!btn) return;
    const key = btn.dataset.removeFilter;
    const val = btn.dataset.removeVal;
    if (key === 'all-filters') return update({ ...DEFAULTS, view: state.view, sort: state.sort, desc: state.desc, grouped: state.grouped });
    if (key === 'year') return update({ ymin: '', ymax: '' });
    if (key === 'level') return update({ lmin: '', lmax: '' });
    if (key === 'pages') return update({ pmin: '', pmax: '' });
    if (key === 'hide') {
      const kinds = val.split('|');
      return update({ hide: state.hide.filter(k => !kinds.includes(k)) });
    }
    if (Array.isArray(state[key])) return update({ [key]: state[key].filter(v => v !== val) });
    update({ [key]: DEFAULTS[key] });
  });

  $$('[data-hide]').forEach(c => c.addEventListener('change', () => {
    const kinds = c.dataset.hide.split('|');
    const hide = state.hide.filter(k => !kinds.includes(k));
    update({ hide: c.checked ? [...hide, ...kinds] : hide });
  }));
  $('#filters').addEventListener('change', (e) => {
    const c = e.target.closest('[data-list]');
    if (!c) return;
    const key = c.dataset.list;
    const set = new Set(state[key]);
    c.checked ? set.add(c.value) : set.delete(c.value);
    update({ [key]: [...set] });
  });
  $$('[data-clear]').forEach(b => b.addEventListener('click', () => update({ [b.dataset.clear]: [] })));
  $('#reset').addEventListener('click', () => update({ ...DEFAULTS, view: state.view }));
  $('#export-scope').addEventListener('change', syncControls);
  $('#export-edition').addEventListener('change', syncControls);
  $('#import-backup').addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (!await confirmDialog({
      title: 'Restore JSON backup',
      message: `Restore user data from "${file.name}"? Matching ownership, notes, custom books, and PDF links will be updated.`,
      confirmLabel: 'Restore backup',
    })) return;
    try {
      const r = await api.importBackup(file);
      const parts = [
        `${r.works_applied} book${r.works_applied === 1 ? '' : 's'}`,
        `${r.releases_applied} release${r.releases_applied === 1 ? '' : 's'}`,
        r.deletions_applied ? `${r.deletions_applied} deletion${r.deletions_applied === 1 ? '' : 's'}` : '',
      ].filter(Boolean).join(', ');
      const warn = r.skipped_pdf_paths ? ` (${r.skipped_pdf_paths} PDF path${r.skipped_pdf_paths === 1 ? '' : 's'} outside library skipped)` : '';
      toast(`Backup restored: ${parts}${warn}`, Boolean(r.skipped_pdf_paths));
      await reloadCollection();
    } catch (err) {
      toast(`Backup restore failed: ${err.message}`, true);
    }
  });
  const filters = $('#filters');
  const toggleFilters = (open) => {
    filters.classList.toggle('open', open);
    const toggle = $('#toggle-filters');
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Hide filters' : 'Show filters');
  };
  $('#toggle-filters').addEventListener('click', () => toggleFilters(!filters.classList.contains('open')));
  $('#close-filters').addEventListener('click', () => toggleFilters(false));
  const topBtn = $('#back-to-top');
  const syncTopBtn = () => { topBtn.hidden = window.scrollY <= 500; };
  window.addEventListener('scroll', syncTopBtn, { passive: true });
  topBtn.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));
  syncTopBtn();
  $('#audit-pdf-links')?.addEventListener('click', () => {
    $('#export-dialog')?.close();
    openPdfAuditDialog();
  });
  $('#add-book').addEventListener('click', () => workForm(null));
  $('#add-set').addEventListener('click', () => workForm(null, { book_type: 'Boxed Set', edition: state.edition[0] }));
}

// On narrow screens Select / New box set / Add book fold into one "Actions" menu.
function bindActionsMenu() {
  const toggle = $('#actions-toggle');
  const menu = $('#actions-menu');
  const setOpen = (open) => {
    menu.classList.toggle('open', open);
    toggle.setAttribute('aria-expanded', String(open));
  };
  toggle.addEventListener('click', () => setOpen(!menu.classList.contains('open')));
  menu.addEventListener('click', () => setOpen(false));
  document.addEventListener('click', (e) => { if (!e.target.closest('.collection-actions')) setOpen(false); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && menu.classList.contains('open')) { setOpen(false); toggle.focus(); }
  });
}

function bindHelp() {
  const dialog = $('#help-dialog');
  const sections = $$('[data-help-section]');
  const open = (topic) => {
    sections.forEach(section => {
      section.open = topic
        ? section.dataset.helpSection === topic
        : section.dataset.helpSection === 'collection';
    });
    dialog.showModal();
    if (topic) dialog.querySelector(`[data-help-section="${topic}"]`)?.scrollIntoView({ block: 'nearest' });
  };
  $('#open-help').addEventListener('click', () => open(null));
  $$('[data-help-topic]').forEach(button => {
    button.addEventListener('click', () => open(button.dataset.helpTopic));
  });
  $$('[data-close-help]').forEach(button => button.addEventListener('click', () => dialog.close()));
}

function bindPdfSearch() {
  document.addEventListener('visibilitychange', () => {
    clearTimeout(pdfSearchPoll);
    pdfSearchPoll = null;
    if (!document.hidden && state.page === 'pdf-search') refreshPdfIndexStatus();
  });
  $('#open-collection').addEventListener('click', () => setActivePage('collection'));
  $('#open-pdf-search').addEventListener('click', () => {
    setActivePage('pdf-search');
    $('#pdf-search-query').focus();
  });
  const queryInput = $('#pdf-search-query');
  let searchTimer;
  function updateSearch(delay = 0) {
    clearTimeout(searchTimer);
    pdfSearchQuery = queryInput.value.trim();
    pdfSearchMatch = $('#pdf-search-match').value;
    $('#pdf-search-page').classList.toggle('has-search', Boolean(pdfSearchQuery));
    $('#pdf-search-output').hidden = !pdfSearchQuery;
    resetPdfSearch();
    if (!pdfSearchQuery) return;
    if (delay) searchTimer = setTimeout(searchPdfPages, delay);
    else searchPdfPages();
  }
  queryInput.addEventListener('input', (e) => {
    if (!e.isComposing) updateSearch(PDF_SEARCH_DELAY_MS);
    else clearTimeout(searchTimer);
  });
  queryInput.addEventListener('compositionend', () => updateSearch(PDF_SEARCH_DELAY_MS));
  $('#pdf-search-match').addEventListener('change', () => updateSearch());
  $('#pdf-search-type')?.addEventListener('change', () => updateSearch());
  $('#pdf-search-setting')?.addEventListener('change', () => updateSearch());
  $('#pdf-search-form').addEventListener('submit', (e) => {
    e.preventDefault();
    updateSearch();
  });
  $('#pdf-search-editions').addEventListener('click', (e) => {
    const button = e.target.closest('button');
    if (!button) return;
    const all = $('#pdf-search-editions [data-all-editions]');
    const editions = $$('#pdf-search-editions [data-edition]');
    const pressed = button.getAttribute('aria-pressed') !== 'true';
    if (button === all) editions.forEach(item => item.setAttribute('aria-pressed', String(pressed)));
    else button.setAttribute('aria-pressed', String(pressed));
    all.setAttribute('aria-pressed', String(editions.every(item => item.getAttribute('aria-pressed') === 'true')));
    updateSearch();
  });
  $('#pdf-search-more').addEventListener('click', searchPdfPages);
  $('#index-pdfs').addEventListener('click', () => startPdfIndex('all'));
  $('#reindex-pdfs').addEventListener('click', async () => {
    if (await confirmDialog({
      title: 'Re-index all PDFs',
      message: 'Re-index every linked PDF? This may take a while.',
      confirmLabel: 'Re-index all',
    })) startPdfIndex('reindex');
  });
  $('#retry-pdfs').addEventListener('click', () => startPdfIndex('failed'));
  $('#pause-pdfs').addEventListener('click', () => startPdfIndex('pause'));
  $('#pdf-index-failures').addEventListener('click', async (e) => {
    const button = e.target.closest('[data-retry-pdf]');
    if (!button) return;
    button.disabled = true;
    try {
      await api.retryPdfIndex(button.dataset.retryPdf);
      toast('PDF queued for re-indexing');
      await refreshPdfIndexStatus();
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
}

const PDF_INDEX_ACTIVE_POLL_MS = 2500;
const PDF_INDEX_IDLE_POLL_MS = 15000;

function setActivePage(page) {
  state.page = page;
  writeHash();
  document.body.classList.toggle('pdf-mode', page !== 'collection');
  $('#collection-page').hidden = page !== 'collection';
  $('#pdf-search-page').hidden = page !== 'pdf-search';
  $('#open-collection').setAttribute('aria-pressed', String(page === 'collection'));
  $('#open-pdf-search').setAttribute('aria-pressed', String(page === 'pdf-search'));
  $('#open-pdf-import').setAttribute('aria-pressed', String(page === 'pdf-import'));
  $('#pdf-import-page').hidden = page !== 'pdf-import';
  $('#pdf-import-page').onPageChange?.(page === 'pdf-import');
  clearTimeout(pdfSearchPoll);
  pdfSearchPoll = null;
  if (page === 'pdf-search') {
    $('#filters').classList.remove('open');
    $('#toggle-filters').setAttribute('aria-expanded', 'false');
    $('#toggle-filters').setAttribute('aria-label', 'Show filters');
    refreshPdfIndexStatus();
  }
}

async function refreshPdfIndexStatus() {
  clearTimeout(pdfSearchPoll);
  pdfSearchPoll = null;
  if (state.page !== 'pdf-search' || document.hidden) return;
  if (pdfIndexRefreshing) {
    pdfIndexRefreshPending = true;
    return;
  }
  pdfIndexRefreshing = true;
  let pollDelay = PDF_INDEX_IDLE_POLL_MS;
  try {
    const status = await api.pdfIndexStatus();
    const active = status.queued > 0 || status.processing > 0;
    renderPdfIndexStatus(status, active);
    $('#pdf-index-actions').hidden = !meta.can_edit;
    if (active && !status.paused && status.worker_online) pollDelay = PDF_INDEX_ACTIVE_POLL_MS;
    const needsIndex = status.not_indexed > 0 || status.error > 0 || status.ocr_unrecorded > 0;
    $('#index-pdfs').textContent = status.paused && active
      ? 'Resume indexing'
      : status.linked === 0 ? 'No linked PDFs'
        : needsIndex ? 'Start indexing' : 'Check for new or changed PDFs';
    $('#index-pdfs').disabled = !meta.can_edit || status.linked === 0 || (!status.paused && active);
    $('#pause-pdfs').disabled = !meta.can_edit || status.paused || !active;
    $('#reindex-pdfs').disabled = !meta.can_edit || active || status.linked === 0;
    $('#retry-pdfs').disabled = !meta.can_edit || status.error === 0 || active;
  } catch (error) {
    $('#pdf-index-status').textContent = `Could not load PDF index status: ${error.message}`;
    $('#pdf-index-progress').hidden = true;
    $('#pdf-index-details').hidden = true;
  } finally {
    pdfIndexRefreshing = false;
    const delay = pdfIndexRefreshPending ? 0 : pollDelay;
    pdfIndexRefreshPending = false;
    if (state.page === 'pdf-search' && !document.hidden) {
      pdfSearchPoll = setTimeout(refreshPdfIndexStatus, delay);
    }
  }
}

function renderPdfIndexStatus(status, active) {
  const number = value => value.toLocaleString();
  const overview = $('#pdf-index-status');
  const count = `${number(status.done)} of ${number(status.linked)} linked PDFs indexed`;
  if (overview.textContent !== count) overview.textContent = count;
  const progress = $('#pdf-index-progress');
  progress.hidden = !status.linked;
  progress.max = status.linked || 1;
  progress.value = status.done;
  $('#pdf-index-details').hidden = false;

  const current = status.processing ? status.current : null;
  const activity = [
    status.paused && active ? 'Paused' : '',
    !status.worker_online && active ? 'OCR worker offline' : '',
  ].filter(Boolean).join(' · ');
  $('#pdf-index-current').hidden = !current && !activity;
  $('#pdf-index-activity').textContent = activity || (current ? 'Processing' : '');
  $('#pdf-index-current-title').textContent = current?.title || '';
  $('#pdf-index-current-pages').textContent = current
    ? `${number(current.indexed_pages)} of ${number(current.page_count)} pages · ${number(current.ocr_pages ?? 0)} OCRed`
    : '';
  const metrics = [
    status.queued ? `${number(status.queued)} queued` : '',
    status.not_indexed ? `${number(status.not_indexed)} not started` : '',
    `OCR: ${number(status.ocr_books)} PDF${status.ocr_books === 1 ? '' : 's'}, ${number(status.ocr_pages)} page${status.ocr_pages === 1 ? '' : 's'}`,
    status.ocr_unrecorded ? `${number(status.ocr_unrecorded)} without OCR details` : '',
  ];
  $('#pdf-index-metrics').innerHTML = metrics.filter(Boolean).map(text => `<li>${text}</li>`).join('');

  $('#pdf-index-issues').hidden = !status.error;
  $('#pdf-index-issues-label').textContent = `Indexing failures (${number(status.error)})`;
  const failures = $('#pdf-index-failures');
  const markup = status.failures.map(f => `
    <li class="pdf-index-failure">
      <strong>${esc(f.title)}</strong>
      <span class="rmeta">${esc(f.error || 'Indexing failed')}</span>
      ${meta.can_edit ? `<button class="secondary" type="button" data-retry-pdf="${esc(f.release_id)}">Retry</button>` : ''}
    </li>`).join('');
  if (failures.innerHTML !== markup) failures.innerHTML = markup;
}

async function startPdfIndex(mode) {
  try {
    const result = await api.startPdfIndex(mode);
    if (mode === 'pause') toast('PDF indexing paused');
    else if (mode === 'resume') toast('PDF indexing resumed');
    else toast(result.queued ? `Queued ${result.queued} PDF${result.queued === 1 ? '' : 's'}` : 'No PDFs need indexing');
    await refreshPdfIndexStatus();
  } catch (error) {
    toast(error.message, true);
  }
}

function resetPdfSearch() {
  pdfSearchRevision++;
  pdfSearchOffset = 0;
  pdfSearchGroups.clear();
  $('#pdf-search-results').replaceChildren();
  $('#pdf-search-summary').textContent = '';
  $('#pdf-search-error').hidden = true;
  $('#pdf-search-export').hidden = true;
  $('#pdf-search-more').hidden = true;
  $('#pdf-search-more').disabled = false;
}

async function searchPdfPages() {
  const summary = $('#pdf-search-summary');
  const more = $('#pdf-search-more');
  const download = $('#pdf-search-export');
  const errorEl = $('#pdf-search-error');
  if (more.disabled || !pdfSearchQuery) return;
  const activeEditions = $$('#pdf-search-editions [data-edition][aria-pressed="true"]');
  if (!activeEditions.length) {
    summary.textContent = 'Select at least one edition to show matches.';
    return;
  }
  const revision = pdfSearchRevision;
  const params = new URLSearchParams({ q: pdfSearchQuery, match: pdfSearchMatch });
  if (activeEditions.length !== meta.editions.length) {
    activeEditions.forEach(item => params.append('editions', item.dataset.edition));
  }
  const bookType = $('#pdf-search-type')?.value;
  if (bookType) params.append('book_types', bookType);
  const settingVal = $('#pdf-search-setting')?.value;
  if (settingVal) params.append('setting', settingVal);
  const pageParams = new URLSearchParams(params);
  pageParams.set('limit', PDF_SEARCH_PAGE_SIZE);
  pageParams.set('offset', pdfSearchOffset);
  errorEl.hidden = true;
  more.disabled = true;
  if (!pdfSearchOffset) summary.textContent = 'Searching indexed PDFs…';
  try {
    const result = await api.searchPdfText(pageParams);
    if (revision !== pdfSearchRevision) return;
    const matchDescription = { all: 'all words', any: 'any word', phrase: 'the exact phrase' }[pdfSearchMatch];
    const count = `${result.total} matching page${result.total === 1 ? '' : 's'}`;
    for (const row of result.results) appendPdfSearchPage(row);
    pdfSearchOffset += result.results.length;
    summary.textContent = result.total
      ? `${count} for ${matchDescription} “${pdfSearchQuery}”${pdfSearchOffset < result.total ? ` · ${pdfSearchOffset} loaded` : ''}`
      : `No matching indexed pages for “${pdfSearchQuery}”. The PDF index may still be processing.`;
    more.hidden = pdfSearchOffset >= result.total || !result.results.length;
    download.hidden = !result.total;
    if (result.total) download.href = api.exportPdfSearchUrl(params);
  } catch (error) {
    if (revision !== pdfSearchRevision) return;
    if (!pdfSearchOffset) summary.textContent = '';
    errorEl.textContent = error.message;
    errorEl.hidden = false;
  } finally {
    if (revision === pdfSearchRevision) more.disabled = false;
  }
}

function appendPdfSearchPage(row) {
  let group = pdfSearchGroups.get(row.release_id);
  if (!group) {
    group = document.createElement('details');
    group.className = 'pdf-search-result';
    group.innerHTML = `<summary><b>${esc(row.title)}</b>
      <span>${esc(row.edition)} · ${esc(row.release_kind)}${row.label ? ` · ${esc(row.label)}` : ''}</span>
    </summary>`;
    $('#pdf-search-results').append(group);
    pdfSearchGroups.set(row.release_id, group);
  }
  group.insertAdjacentHTML('beforeend', `
    <div class="pdf-search-page-match">
      <a href="${api.pdfUrl(row.release_id)}#page=${row.page_number}" target="_blank" rel="noopener">
        Open PDF at page ${row.page_number}
      </a>
      <p>${esc(row.snippet).replaceAll('\u001f', '<mark>').replaceAll('\u001e', '</mark>')}</p>
    </div>`);
}

// ---------------------------------------------------------------- cover size

let coverSizeFrame = null;
let lastPerRow = 0;

function setCoverSize(px, save = true) {
  document.documentElement.style.setProperty('--cover-w', `${px}px`);
  $('#cover-size').value = px;
  if (save) { try { localStorage.setItem('coverSize', px); } catch { /* ignore */ } }
  // Grid and table reflow purely via CSS; shelves only need a re-render when books per row changes.
  if (books.length && state.view === 'shelf' && coverSizeFrame === null) {
    coverSizeFrame = requestAnimationFrame(() => {
      coverSizeFrame = null;
      if (!books.length || state.view !== 'shelf') return;
      const perRow = booksPerRow($('#content'));
      if (perRow !== lastPerRow) { lastPerRow = perRow; render(); }
    });
  }
}

// ---------------------------------------------------------------- data + render

function queryParams() {
  const p = { sort: state.sort, desc: state.desc, all_releases: state.all, contents: state.contents };
  if (state.edition.length) p.edition = state.edition.join('|');
  if (state.type.length) p.type = state.type.join('|');
  if (state.hide.length) p.hide_kinds = state.hide.join('|');
  if (state.ymin) p.year_min = state.ymin;
  if (state.ymax) p.year_max = state.ymax;
  if (state.lmin) p.level_min = state.lmin;
  if (state.lmax) p.level_max = state.lmax;
  if (state.pmin) p.pages_min = state.pmin;
  if (state.pmax) p.pages_max = state.pmax;
  if (state.owned) p.owned = true;
  if (state.not_physically_owned) p.not_physically_owned = true;
  if (state.pdf) p.has_pdf = true;
  if (state.no_pdf) p.no_pdf = true;
  if (state.pdf_for_sale) p.pdf_for_sale = true;
  if (state.q) p.q = state.q;
  const params = new URLSearchParams(p);
  state.setting.forEach(setting => params.append('setting', setting));
  state.series.forEach(series => params.append('series', series));
  state.tag.forEach(tag => params.append('tag', tag));
  state.publisher.forEach(publisher => params.append('publisher', publisher));
  return params;
}

function exportUrl() {
  const scope = $('#export-scope').value;
  if (scope === 'filtered') return `/api/export-view.csv?${queryParams()}`;
  const params = new URLSearchParams({ scope });
  if ($('#export-edition').value) params.set('edition', $('#export-edition').value);
  return `/api/export.csv?${params}`;
}

async function reloadCollection({ meta: refreshMeta = true } = {}) {
  if (refreshMeta) {
    try {
      Object.assign(meta, await api.meta());
      buildCatalogChecklists();
      syncControls();
    } catch (e) {
      toast(`Could not refresh setting and publisher choices: ${e.message}`, true);
    }
  }
  await load();
}

let loadSeq = 0;
async function load() {
  const seq = ++loadSeq;
  const content = $('#content');
  content?.classList.add('loading');
  try {
    const result = await api.books(queryParams());
    if (seq !== loadSeq) return; // a newer request superseded this one
    books = result;
    render();
  } catch (e) {
    toast(e.message, true);
  } finally {
    if (seq === loadSeq) content?.classList.remove('loading');
  }
}

async function openStatsDialog() {
  const dlg = $('#stats-dialog');
  if (!dlg) return;
  dlg.innerHTML = `<div class="help-dialog-head">
      <h2 id="stats-title">Collection Stats</h2>
      <button class="icon-btn" type="button" data-close-stats aria-label="Close">×</button>
    </div>
    <p class="rmeta">Calculating collection statistics…</p>`;
  dlg.querySelector('[data-close-stats]').onclick = () => dlg.close();
  dlg.showModal();
  let stats;
  try {
    stats = await api.stats();
  } catch (e) {
    dlg.innerHTML = `<div class="help-dialog-head">
        <h2 id="stats-title">Collection Stats</h2>
        <button class="icon-btn" type="button" data-close-stats aria-label="Close">×</button>
      </div>
      <p class="form-error">${esc(e.message)}</p>`;
    dlg.querySelector('[data-close-stats]').onclick = () => dlg.close();
    return;
  }
  const { total, owned_physical: hc, owned_pdf: pdf, owned_any: both, owned_pages: ownedPages } = stats;
  const pct = (n, d) => d ? Math.round((n / d) * 100) : 0;
  const edRows = stats.by_edition || [];
  const settingRows = stats.by_setting || [];
  const seriesRows = stats.by_series || [];
  const collector = stats.collector || {};
  const spendEntries = Object.entries(collector.spend_by_currency || {});
  const fmtMoney = (cur, amt) => {
    const num = amt.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return cur.length === 1 || cur.endsWith('$') ? `${cur}${num}` : `${cur} ${num}`;
  };
  const spendSummary = spendEntries.map(([cur, amt]) => fmtMoney(cur, amt)).join(' · ');
  const conditions = collector.conditions || [];
  const acqYears = collector.acquisitions_by_year || [];
  const hasCollectorData = spendEntries.length || conditions.length || acqYears.length;
  const maxAcq = acqYears.reduce((m, r) => Math.max(m, r.count), 1);

  const collectorHTML = hasCollectorData ? `
    <h3>Collector Analytics</h3>
    <div class="stats-collector">
      ${spendEntries.length ? `<div class="stat-card"><strong>${esc(spendSummary)}</strong><span>Total spend (${collector.priced_copies} priced ${collector.priced_copies === 1 ? 'copy' : 'copies'}${collector.unparsed_prices ? `, ${collector.unparsed_prices} other` : ''})</span></div>` : ''}
      ${conditions.length ? `<div class="stats-chips-block"><span class="rmeta">Copy condition</span><div class="stats-chips">${conditions.map(c => `<span class="stats-chip">${esc(c.condition)} <strong>${c.count}</strong></span>`).join('')}</div></div>` : ''}
      ${acqYears.length ? `<div class="stats-acq-block"><span class="rmeta">Acquisitions by year</span><div class="stats-acq-list">${acqYears.map(r => `
        <div class="stats-acq-row">
          <span class="stats-acq-year">${esc(r.year)}</span>
          <span class="stats-bar"><span class="stats-fill hc" style="width:${pct(r.count, maxAcq)}%"></span></span>
          <span class="rmeta">${r.count}</span>
        </div>`).join('')}</div></div>` : ''}
    </div>` : '';

  const barRow = (attr, value, label, s, swatch = '') => `
    <button type="button" class="stats-ed-row" ${attr}="${esc(value)}" title="Filter collection to ${esc(value)}">
      <span class="stats-ed-name">${swatch}${esc(label)}</span>
      <span class="stats-ed-bars">
        <span class="stats-bar" title="Print: ${s.hc} / ${s.total} (${pct(s.hc, s.total)}%)"><span class="stats-fill hc" style="width:${pct(s.hc, s.total)}%"></span></span>
        <span class="stats-bar" title="PDF: ${s.pdf} / ${s.total} (${pct(s.pdf, s.total)}%)"><span class="stats-fill pdf" style="width:${pct(s.pdf, s.total)}%"></span></span>
      </span>
      <span class="stats-ed-nums rmeta">${s.hc} HC · ${s.pdf} PDF / ${s.total}</span>
    </button>`;

  dlg.innerHTML = `
    <div class="help-dialog-head">
      <h2 id="stats-title">Collection Stats</h2>
      <button class="icon-btn" type="button" data-close-stats aria-label="Close">×</button>
    </div>
    <div class="stats-cards">
      <div class="stat-card"><strong>${total.toLocaleString()}</strong><span>Total books</span></div>
      <div class="stat-card"><strong>${hc.toLocaleString()} <small>${pct(hc, total)}%</small></strong><span>Print owned</span></div>
      <div class="stat-card"><strong>${pdf.toLocaleString()} <small>${pct(pdf, total)}%</small></strong><span>PDF owned / linked</span></div>
      <div class="stat-card"><strong>${both.toLocaleString()} <small>${pct(both, total)}%</small></strong><span>Any format owned</span></div>
      ${ownedPages ? `<div class="stat-card"><strong>${ownedPages.toLocaleString()}</strong><span>Owned pages</span></div>` : ''}
    </div>
    ${collectorHTML}
    <h3>By Edition</h3>
    <div class="stats-editions">${edRows.map(s => barRow(
      'data-stats-edition', s.edition, s.edition, s,
      `<span class="swatch" style="background:${EDITION_COLORS[s.edition] || '#555'}"></span>`,
    )).join('')}</div>
    ${settingRows.length ? `<h3>By Campaign Setting</h3><div class="stats-editions">${settingRows.map(s => barRow('data-stats-setting', s.setting, s.setting, s)).join('')}</div>` : ''}
    ${seriesRows.length ? `<h3>By Series</h3><div class="stats-editions">${seriesRows.map(s => barRow('data-stats-series', s.series, s.series, s)).join('')}</div>` : ''}
    <div class="form-actions">
      <button class="primary" type="button" data-close-stats>Done</button>
    </div>`;
  dlg.querySelectorAll('[data-close-stats]').forEach(b => { b.onclick = () => dlg.close(); });
  dlg.querySelectorAll('[data-stats-edition]').forEach(b => {
    b.onclick = () => {
      dlg.close();
      setActivePage('collection');
      update({ ...DEFAULTS, view: state.view, sort: state.sort, desc: state.desc, grouped: state.grouped, edition: [b.dataset.statsEdition] });
    };
  });
  dlg.querySelectorAll('[data-stats-setting]').forEach(b => {
    b.onclick = () => {
      dlg.close();
      setActivePage('collection');
      update({ ...DEFAULTS, view: state.view, sort: state.sort, desc: state.desc, grouped: state.grouped, setting: [b.dataset.statsSetting] });
    };
  });
  dlg.querySelectorAll('[data-stats-series]').forEach(b => {
    b.onclick = () => {
      dlg.close();
      setActivePage('collection');
      update({ ...DEFAULTS, view: state.view, sort: 'series', desc: false, grouped: state.grouped, series: [b.dataset.statsSeries] });
    };
  });
}

function render() {
  const el = $('#content');
  const filtered = JSON.stringify({ ...state, page: 0, view: 0, sort: 0, desc: 0, grouped: 0, book: 0 }) !==
    JSON.stringify({ ...DEFAULTS, page: 0, view: 0, sort: 0, desc: 0, grouped: 0, book: 0 });
  const singular = books.length === 1;
  const unit = state.all ? 'release' : 'book';
  const pdfSummary = state.pdf || state.no_pdf ? '' : ` · ${books.filter(b => b.has_pdf).length} with a linked PDF`;
  $('#summary').textContent = `${books.length} ${unit}${singular ? '' : 's'}` +
    (filtered ? ` match${singular ? 'es' : ''} your filters` : '') + pdfSummary;
  if (!books.length) {
    el.innerHTML = filtered
      ? '<div class="empty"><p>No books match these filters.</p><button type="button" class="secondary" data-reset-empty>Reset filters</button></div>'
      : '<div class="empty">No books match these filters.</div>';
    return;
  }
  const opts = { editions: meta.editions, showAll: state.all, grouped: state.grouped, collapsed, sort: state.sort, desc: state.desc, onChunk: paint };
  if (state.view === 'grid') renderGrid(el, books, opts);
  else if (state.view === 'table') renderTable(el, books, opts);
  else { lastPerRow = booksPerRow(el); renderShelves(el, books, opts); }
  paint();
}

function update(patch, reload = true) {
  state = { ...state, ...patch };
  writeHash();
  syncControls();
  if (reload) load(); else render();
}

// ---------------------------------------------------------------- clicks on books

function bindContent() {
  const content = $('#content');
  const activate = (e) => {
    if (e.target.closest('[data-reset-empty]')) {
      return update({ ...DEFAULTS, view: state.view, sort: state.sort, desc: state.desc, grouped: state.grouped });
    }
    const jumpBtn = e.target.closest('[data-jump]');
    if (jumpBtn) {
      const ed = jumpBtn.dataset.jump;
      const section = $$('#content .shelf[data-edition]').find(s => s.dataset.edition === ed);
      if (!section) return;
      if (section.classList.contains('collapsed')) section.querySelector('[data-collapse]')?.click();
      section.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    const collapseAllBtn = e.target.closest('[data-collapse-all]');
    if (collapseAllBtn) {
      const collapse = collapseAllBtn.dataset.collapseAll === 'collapse';
      $$('#content .shelf[data-edition]').forEach(s => {
        collapse ? collapsed.add(s.dataset.edition) : collapsed.delete(s.dataset.edition);
      });
      try { localStorage.setItem('collapsedShelves', JSON.stringify([...collapsed])); } catch { /* ignore */ }
      return render();
    }
    const collapseBtn = e.target.closest('[data-collapse]');
    if (collapseBtn) {
      const ed = collapseBtn.dataset.collapse;
      const isCollapsed = !collapsed.has(ed);
      isCollapsed ? collapsed.add(ed) : collapsed.delete(ed);
      try { localStorage.setItem('collapsedShelves', JSON.stringify([...collapsed])); } catch { /* ignore */ }
      const section = collapseBtn.closest('.shelf');
      if (section) {
        section.classList.toggle('collapsed', isCollapsed);
        collapseBtn.setAttribute('aria-expanded', String(!isCollapsed));
        collapseBtn.textContent = isCollapsed ? 'Show ▸' : 'Hide ▾';
        const rowsEl = section.querySelector('.shelf-rows');
        if (rowsEl) {
          if (isCollapsed) rowsEl.innerHTML = '';
          else {
            renderShelfRows(rowsEl, books.filter(b => b.edition === ed), { showAll: state.all });
            paint();
          }
        }
        const toggleAll = $('#content [data-collapse-all]');
        if (toggleAll) {
          const allCollapsed = $$('#content .shelf[data-edition]').every(s => s.classList.contains('collapsed'));
          toggleAll.dataset.collapseAll = allCollapsed ? 'expand' : 'collapse';
          toggleAll.textContent = allCollapsed ? 'Expand all' : 'Collapse all';
        }
        return;
      }
      return render();
    }
    const th = e.target.closest('th[data-sort]');
    if (th) return update(th.dataset.sort === state.sort ? { desc: !state.desc } : { sort: th.dataset.sort, desc: false });

    const item = e.target.closest('[data-release]');
    if (!item) return;
    if (isSelecting()) return clickItem(e, item);
    const wantsInfo = e.target.closest('[data-info]') || item.tagName === 'TR';
    if (!wantsInfo && item.dataset.pdfRelease && meta?.can_read_pdfs !== false) {
      window.open(api.pdfUrl(item.dataset.pdfRelease), '_blank', 'noopener');
    } else {
      openDrawer(item.dataset.work, item.dataset.release, { fromShelf: true });
    }
  };
  content.addEventListener('click', activate);
  content.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.book, tr[data-release]')) { e.preventDefault(); activate(e); }
  });
}

// ---------------------------------------------------------------- toast

let toastTimer;
export function toast(msg, isError = false) {
  const el = $('#toast');
  // Announced by screen readers: errors interrupt, confirmations wait their turn.
  el.setAttribute('role', isError ? 'alert' : 'status');
  el.setAttribute('aria-live', isError ? 'assertive' : 'polite');
  el.className = 'toast' + (isError ? ' error' : '');
  el.hidden = false;
  el.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 6000 : 2500);
}

// ---------------------------------------------------------------- boot

// While signed in through OIDC, ask the server now and then who we are. That is when it
// re-checks group membership with the identity provider; if access changed, start over.
function watchSession(authState) {
  if (!authState.session_check_seconds) return;
  const access = (a) => [a.authenticated, a.can_edit, a.can_read_pdfs, a.has_access, a.login_required].join();
  const before = access(authState);
  let checking = false;
  const check = async () => {
    if (checking || document.hidden) return;
    checking = true;
    try {
      if (access(await api.authMe()) !== before) location.reload();
    } catch { /* offline or restarting: the next check will do */ } finally {
      checking = false;
    }
  };
  setInterval(check, authState.session_check_seconds * 1000);
  document.addEventListener('visibilitychange', check);
}

function renderAuthGate(authState) {
  meta = {
    brand_title: authState.brand_title,
    brand_logo_url: authState.brand_logo_url,
    can_edit: false,
  };
  syncBranding();
  syncThemeButton();
  $('#toggle-theme')?.addEventListener('click', () => {
    const cur = document.documentElement.dataset.theme || preferredTheme();
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem(THEME_KEY, next); } catch { /* ignore */ }
    syncThemeButton();
  });
  document.body.classList.add('readonly', 'auth-gated');
  for (const sel of ['.layout', '#open-collection', '#open-pdf-search', '#open-pdf-import', '#open-stats', '#open-export', '#open-help', '#edit-branding']) {
    const el = $(sel);
    if (el) el.hidden = true;
  }
  const gate = $('#auth-gate');
  const AUTH_ERROR_MESSAGES = {
    access_denied: 'Sign-in was cancelled or denied.',
    login_required: 'Please sign in to continue.',
    consent_required: 'Additional consent is required by your identity provider.',
    interaction_required: 'Please complete sign-in with your identity provider.',
    account_disabled: 'This account has been disabled by an administrator.',
    provider_error: 'Sign-in failed. Please try again.',
  };
  const authErrorCode = new URLSearchParams(location.search).get('auth_error');
  const authError = authErrorCode ? (AUTH_ERROR_MESSAGES[authErrorCode] || AUTH_ERROR_MESSAGES.provider_error) : null;
  const nextUrl = encodeURIComponent(location.pathname + location.hash);
  const provider = authState.oidc_provider_name || 'SSO';
  const title = authState.brand_title === null || authState.brand_title === undefined
    ? 'D&D Collection'
    : (authState.brand_title || 'D&D Collection');

  if (authState.access_pending) {
    gate.innerHTML = `<section class="auth-card">
      ${authState.brand_logo_url ? `<img class="auth-card-logo" src="${esc(authState.brand_logo_url)}" alt="">` : ''}
      <h2>Access Pending</h2>
      <p>Signed in as <strong>${esc(authState.user || authState.email || 'user')}</strong>.</p>
      <p class="rmeta">Your account doesn't have an access group assigned yet. Ask an administrator to grant you access, then refresh this page.</p>
      <div class="auth-card-actions">
        <button type="button" class="secondary" id="gate-refresh">Refresh</button>
        <button type="button" class="primary" id="gate-signout">Sign out</button>
      </div>
    </section>`;
    gate.hidden = false;
    $('#gate-refresh').onclick = () => location.reload();
    $('#gate-signout').onclick = async () => {
      try { await api.logout(); } finally { location.reload(); }
    };
    return;
  }

  gate.innerHTML = `<section class="auth-card">
    ${authState.brand_logo_url ? `<img class="auth-card-logo" src="${esc(authState.brand_logo_url)}" alt="">` : ''}
    <h2>${esc(title)}</h2>
    <p class="rmeta">Sign in to browse this collection.</p>
    ${authError ? `<p class="auth-error">${esc(authError)}</p>` : ''}
    <div class="auth-card-actions">
      <a class="primary btn-link" href="/auth/login?next=${nextUrl}">Sign in with ${esc(provider)}</a>
    </div>
  </section>`;
  gate.hidden = false;
}

(async function boot() {
  let authState = null;
  try {
    authState = await api.authMe();
  } catch (e) {
    $('#content').innerHTML = `<div class="empty">Could not reach the tracker server: ${esc(e.message)}</div>`;
    return;
  }
  if (authState.login_required || authState.access_pending) {
    renderAuthGate(authState);
    return;
  }
  try {
    meta = await api.meta();
  } catch (e) {
    $('#content').innerHTML = `<div class="empty">Could not reach the tracker server: ${esc(e.message)}</div>`;
    return;
  }
  state = readHash();
  syncBranding();
  syncThemeButton();
  watchSession(authState);
  if (meta.can_read_pdfs === false) {
    const pdfTab = $('#open-pdf-search');
    if (pdfTab) pdfTab.hidden = true;
    if (state.page === 'pdf-search') state.page = 'collection';
  }
  if (meta.can_edit && meta.pdf_library_enabled) {
    const importButton = $('#open-pdf-import');
    importButton.hidden = false;
    importButton.addEventListener('click', () => setActivePage('pdf-import'));
    initPdfImport($('#pdf-import-page'), $('#pdf-import-picker'), load);
  }
  if (meta.can_edit) {
    initAccess({ meta, toast });
    const accessBtn = $('#open-access');
    if (accessBtn) {
      accessBtn.hidden = false;
      accessBtn.addEventListener('click', openAccessDialog);
    }
  }
  if (meta.oidc_enabled && !meta.authenticated) {
    const signIn = $('#auth-signin');
    if (signIn) {
      signIn.href = `/auth/login?next=${encodeURIComponent(location.pathname + location.hash)}`;
      signIn.textContent = meta.oidc_provider_name ? `Sign in (${meta.oidc_provider_name})` : 'Sign in';
      signIn.hidden = false;
    }
  } else if (meta.authenticated && meta.auth_source === 'oidc') {
    const signOut = $('#auth-signout');
    if (signOut) {
      signOut.hidden = false;
      signOut.addEventListener('click', async () => {
        try { await api.logout(); } finally { location.reload(); }
      });
    }
  }
  setActivePage(state.page);
  document.body.classList.toggle('readonly', !meta.can_edit);
  document.body.classList.toggle('no-external', !meta.can_open_external);
  if (meta.user) $('#whoami').textContent = meta.can_edit ? meta.user : `${meta.user} (view only)`;
  $('#app-version').textContent = meta.version;
  const apiDocsWrap = $('#help-api-docs-wrap');
  if (apiDocsWrap) apiDocsWrap.hidden = meta.api_docs_enabled === false;
  restoreFilterGroups();
  renderSavedViews();
  // Keep sticky shelves and the sidebar below the app and collection toolbars.
  const topbar = $('.topbar');
  const collectionToolbar = $('.collection-toolbar');
  new ResizeObserver(() => {
    document.documentElement.style.setProperty('--topbar-h', `${topbar.offsetHeight}px`);
    document.documentElement.style.setProperty('--collection-toolbar-h', `${collectionToolbar.offsetHeight}px`);
  }).observe(topbar);
  new ResizeObserver(() => {
    document.documentElement.style.setProperty('--collection-toolbar-h', `${collectionToolbar.offsetHeight}px`);
  }).observe(collectionToolbar);
  try { const px = localStorage.getItem('coverSize'); if (px) setCoverSize(px, false); } catch { /* ignore */ }
  buildChecklists();
  bindControls();
  bindContent();
  initDetail({
    meta,
    onChange: reloadCollection,
    toast,
    onDrawerChange: (workId) => {
      const next = workId || '';
      if (state.book !== next) { state.book = next; writeHash(); }
    },
    onFilter: (patch) => {
      closeDrawer();
      setActivePage('collection');
      const extra = patch.series?.length ? { sort: 'series', desc: false } : {};
      update({ ...DEFAULTS, view: state.view, sort: state.sort, desc: state.desc, grouped: state.grouped, ...extra, ...patch });
    },
  });
  initSelect({ meta, toast, reload: reloadCollection });
  syncControls();
  window.addEventListener('hashchange', () => {
    state = readHash();
    buildCatalogChecklists();
    syncControls();
    setActivePage(state.page);
    load();
    if (state.book && state.page === 'collection') openDrawer(state.book);
    else if (!state.book && !$('#drawer').hidden) closeDrawer();
  });
  // Re-flow shelf rows when the window width changes the number of covers per row.
  let resizeTimer;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.view !== 'shelf') return;
      const n = booksPerRow($('#content'));
      if (n !== lastPerRow) { lastPerRow = n; render(); }
    }, 120);
  });
  await load();
  if (state.book && state.page === 'collection') openDrawer(state.book);
})();
