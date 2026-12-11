// Detail drawer (work + all its releases) and the add/edit forms.
import { api } from './api.js';
import { confirmDialog } from './dialog.js';
import { coverHTML, displayedItems, esc, formatLevels, revealItem } from './shelf.js';

let ctx = null; // { meta, onChange, toast }

const drawer = () => document.getElementById('drawer');
const backdrop = () => document.getElementById('drawer-backdrop');

// Everything behind the open drawer: made inert so Tab and screen readers stay inside it.
const behindDrawer = () => document.querySelectorAll('.topbar, .layout, #back-to-top');

function focusDrawer() {
  if (!drawer().hidden && !document.querySelector('dialog[open]') && !drawer().contains(document.activeElement)) {
    drawer().focus();
  }
}

export function initDetail(context) {
  ctx = context;
  backdrop().addEventListener('click', closeDrawer);
  // A dialog opened from the drawer hands focus back to a button that a re-render has replaced.
  document.addEventListener('close', () => setTimeout(focusDrawer, 0), true);
  document.addEventListener('keydown', (e) => {
    if (drawer().hidden || document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape') return closeDrawer();
    if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.altKey && !e.ctrlKey && !e.metaKey
        && !e.target.closest('input, textarea, select, [contenteditable]')) {
      e.preventDefault();
      stepShelf(e.key === 'ArrowLeft' ? -1 : 1);
    }
  });
}

// Release id of the shelf/grid/table item the drawer was opened from; prev/next step from it.
let shelfKey = null;
let drawerSeq = 0;
let lastTrigger = null;

export function closeDrawer() {
  drawerSeq++;
  const wasOpen = !drawer().hidden;
  drawer().hidden = true;
  backdrop().hidden = true;
  behindDrawer().forEach(el => { el.inert = false; });
  ctx?.onDrawerChange?.(null);
  // Back to where the reader was: the book last shown if it is on the shelf, else the opener.
  const shown = wasOpen && shelfKey ? revealItem(shelfKey) : null;
  if (shown) shown.focus({ preventScroll: true });
  else if (lastTrigger?.isConnected) lastTrigger.focus();
  lastTrigger = null;
}

function shelfNeighbours() {
  const items = displayedItems();
  const i = items.findIndex(b => b.id === shelfKey);
  return i < 0 ? {} : { prev: items[i - 1], next: items[i + 1], index: i, total: items.length };
}

function stepShelf(dir) {
  const target = shelfNeighbours()[dir < 0 ? 'prev' : 'next'];
  if (!target) return;
  revealItem(target.id)?.scrollIntoView({ block: 'nearest' });
  openDrawer(target.work_id, target.id, { fromShelf: true });
}

export async function openDrawer(workId, focusReleaseId, { fromShelf = false } = {}) {
  if (drawer().hidden && document.activeElement && !drawer().contains(document.activeElement)) {
    lastTrigger = document.activeElement;
  }
  if (fromShelf) shelfKey = focusReleaseId;
  const seq = ++drawerSeq;
  try {
    const work = await api.work(workId);
    if (seq !== drawerSeq) return; // superseded by a newer navigation or close
    renderDrawer(work, focusReleaseId);
  } catch (e) {
    if (seq === drawerSeq) ctx.toast(e.message, true);
  }
}

// A selector for the drawer control that has keyboard focus, so a re-render (stepping with
// ‹ ›, ticking a box, saving a field) can hand focus back to its replacement.
function focusedControl(el) {
  const active = document.activeElement;
  if (!active || !el.contains(active)) return null;
  const release = active.closest('[data-release]');
  const scope = release ? `[data-release="${CSS.escape(release.dataset.release)}"] ` : '';
  if (active.dataset.flag) return `${scope}[data-flag="${active.dataset.flag}"]`;
  if (!active.dataset.act) return null;
  return `${scope}[data-act="${active.dataset.act}"]${active.dataset.dir ? `[data-dir="${active.dataset.dir}"]` : ''}`;
}

function options(list, selected) {
  return list.map(v => `<option ${v === selected ? 'selected' : ''}>${esc(v)}</option>`).join('');
}

function releaseHTML(r, work, focus) {
  const b = { ...r, title: work.title, edition: work.edition };
  const libraryEnabled = ctx.meta.pdf_library_enabled;
  const libraryPath = r.pdf_path?.startsWith('library:');
  const flags = `
    <label class="check"><input type="checkbox" data-flag="owned_physical" ${r.owned_physical ? 'checked' : ''}> Own print copy</label>
    <label class="check"><input type="checkbox" data-flag="owned_pdf" ${r.owned_pdf ? 'checked' : ''}> Own PDF</label>`;
  const meta = [r.year, r.publisher, r.product_code && `Code ${r.product_code}`, r.isbn && `ISBN ${r.isbn}`].filter(Boolean).map(esc).join(' · ');
  const collectorParts = r.owned_physical
    ? [
        r.copy_condition && `Condition: ${r.copy_condition}`,
        r.price_paid && `Paid: ${r.price_paid}`,
        r.acquired_from && `From: ${r.acquired_from}`,
        r.acquired_date && `Acquired: ${r.acquired_date}`,
      ].filter(Boolean)
    : [];
  return `<div class="release ${r.is_primary ? 'primary-rel' : ''}" data-release="${esc(r.id)}" ${focus ? 'id="focus-release"' : ''}>
    <div class="mini">${coverHTML(b)}</div>
    <div>
      <div class="rhead">
        <span class="kind-chip">${esc(r.release_kind)}</span>
        <span>${esc(r.label || (r.release_kind === 'Original' ? 'Original printing' : r.release_kind))}</span>
        ${r.is_primary ? '<span class="kind-chip" title="Shown on the shelf when releases are grouped">Shelf default</span>' : ''}
      </div>
      <div class="rmeta">${meta || '&nbsp;'}</div>
      ${r.notes ? `<div class="rmeta">${esc(r.notes)}</div>` : ''}
      <div class="flags">${flags}</div>
      ${collectorParts.length ? `<div class="collector-meta rmeta">${collectorParts.map(esc).join(' · ')}</div>` : ''}
      ${r.owned_physical ? `<div class="collector-form" hidden data-collector-form>
        <input type="text" name="copy_condition" list="condition-presets" maxlength="60" placeholder="Condition (e.g. Fine)" aria-label="Copy condition" value="${esc(r.copy_condition || '')}">
        ${moneyField('price_paid', r.price_paid)}
        <input type="text" name="acquired_from" maxlength="120" placeholder="Acquired from (e.g. LGS, eBay)" aria-label="Acquired from" value="${esc(r.acquired_from || '')}">
        ${dateField('acquired_date', r.acquired_date)}
        <textarea name="notes" rows="1" maxlength="20000" placeholder="Notes (shipping, seller, signed…)" aria-label="Release notes">${esc(r.notes || '')}</textarea>
        <button type="button" class="secondary" data-act="save-collector">Save</button>
      </div>` : ''}
      ${r.pdf_path ? `<div class="pdf-path" title="Linked PDF">📄 ${esc(libraryPath ? r.pdf_path.slice('library:'.length) : r.pdf_path)}</div>` : ''}
      ${r.has_pdf && r.ocr_pages != null ? `<div class="rmeta">OCR: ${r.ocr_pages} of ${r.pdf_page_count} PDF pages</div>` : ''}
      ${r.has_pdf && r.bookmarks?.length ? `<div class="bookmarks" aria-label="PDF page bookmarks">${r.bookmarks.map(bm => `
        <span class="bookmark-chip">
          <a href="${api.pdfUrl(r.id)}#page=${bm.page_number}" target="_blank" rel="noopener">p. ${bm.page_number} · ${esc(bm.label)}</a>
          <button type="button" class="bookmark-del" data-act="delete-bookmark" data-bookmark-id="${bm.id}" aria-label="Remove bookmark ${esc(bm.label)}" title="Remove bookmark">×</button>
        </span>`).join('')}</div>` : ''}
      ${r.has_pdf ? `<div class="bookmark-form" hidden data-bookmark-form>
        <input type="number" name="page_number" min="1" max="99999" placeholder="Page #" aria-label="Page number">
        <input type="text" name="label" maxlength="120" placeholder="Label, e.g. Magic Items" aria-label="Bookmark label">
        <button type="button" class="secondary" data-act="save-bookmark">Add</button>
      </div>` : ''}
      <div class="pdf-link" ${r.has_pdf || libraryEnabled ? 'hidden' : ''} data-pdf-form>
        <input type="text" aria-label="PDF path on the server" placeholder='Paste full PDF path, e.g. D:\\Books\\DnD\\PHB.pdf' value="${esc(libraryPath ? '' : r.pdf_path || '')}">
        <button class="secondary" data-act="save-pdf">Link</button>
      </div>
      <div class="actions">
        ${r.has_pdf ? `
          <button class="primary" data-act="open-pdf">Open PDF</button>
          <button class="secondary" data-act="open-ext" title="Open in your default PDF app">Open in app</button>
          <button class="secondary" data-act="toggle-bookmark">+ Bookmark</button>` : ''}
        ${!r.has_pdf && libraryEnabled ? '<button class="primary" data-act="browse-pdf">Browse PDF library</button>' : ''}
        ${r.owned_physical ? `<button class="secondary" data-act="toggle-collector">${collectorParts.length ? 'Edit collector notes' : '+ Collector notes'}</button>` : ''}
        <button class="secondary" data-act="edit-release">Edit</button>
        <details class="more-menu">
          <summary class="secondary" aria-label="More release actions" title="More actions">⋯</summary>
          <div class="more-menu-panel">
            ${r.has_pdf && libraryEnabled ? '<button type="button" data-act="browse-pdf">Change PDF</button>' : ''}
            ${libraryEnabled || r.has_pdf ? `<button type="button" data-act="change-pdf">${libraryEnabled ? 'Enter PDF path manually' : 'Change PDF'}</button>` : ''}
            <label class="more-menu-item">Upload cover<input type="file" accept="image/png,image/jpeg,image/webp" data-act="upload" hidden></label>
            ${r.cover_source === 'upload' ? `<button type="button" data-act="reset-cover">${r.has_pdf ? 'Use PDF cover' : 'Remove cover'}</button>` : ''}
            ${r.cover_source === 'pdf' ? '<button type="button" data-act="reset-cover">Re-render cover</button>' : ''}
            ${!r.is_primary ? '<button type="button" data-act="make-primary">Make shelf default</button>' : ''}
            ${r.has_pdf ? '<button type="button" data-act="unlink-pdf">Unlink PDF</button>' : ''}
            ${work.releases.length > 1 ? '<button type="button" class="danger" data-act="delete-release">Delete release</button>' : ''}
          </div>
        </details>
      </div>
    </div>
  </div>`;
}

function storeLinkLabel(url) {
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (host === 'dmsguild.com' || host.endsWith('.dmsguild.com')) return 'Buy PDF on DMs Guild';
    if (host === 'drivethrurpg.com' || host.endsWith('.drivethrurpg.com')) return 'Buy PDF on DriveThruRPG';
  } catch { /* ignore */ }
  return 'Buy official PDF';
}

function renderDrawer(work, focusReleaseId) {
  // Header cover: same preference as the shelf (owned, then has a cover, then primary).
  const owned = (r) => r.owned_physical || r.owned_pdf || r.has_pdf;
  const hasAnyPdf = work.releases.some(r => r.has_pdf || r.owned_pdf);
  const storeLink = !hasAnyPdf && work.store_url
    ? `<a class="secondary store-link" href="${esc(work.store_url)}" target="_blank" rel="noopener noreferrer">${esc(storeLinkLabel(work.store_url))} ↗</a>`
    : '';
  const primary = work.releases.find(r => owned(r) && r.cover_url)
    || work.releases.find(r => r.cover_url)
    || work.releases.find(r => r.is_primary) || work.releases[0];
  const productCode = work.releases.find(r => r.is_primary)?.product_code;
  const levels = formatLevels(work);
  const seriesBooks = work.series_books || [];
  const seriesIdx = seriesBooks.findIndex(b => b.id === work.id);
  const seriesPos = seriesBooks.length > 1 && seriesIdx >= 0
    ? `Book ${work.series_order ?? seriesIdx + 1} of ${seriesBooks.length}`
    : work.series_order ? `Book ${work.series_order}` : '';
  const copyable = (value, label) => `<button type="button" class="copyable" data-act="copy" data-copy="${esc(value)}" data-label="${esc(label)}" title="Click to copy">${esc(value)}</button>`;
  const filterBtn = (key, value) => `<button type="button" class="meta-filter" data-act="filter" data-filter-key="${esc(key)}" data-filter-val="${esc(value)}" title="Show all ${esc(value)} books">Filter</button>`;
  const el = drawer();
  const { prev, next, index, total } = shelfNeighbours();
  const navTitle = (item) => item.title || '';
  const refocus = focusedControl(el);
  const nav = prev || next ? `
    <div class="drawer-nav">
      <span class="drawer-pos" aria-label="Book ${index + 1} of ${total}">${index + 1} / ${total}</span>
      <button class="icon-btn" data-act="nav" data-dir="-1" aria-label="Previous book" title="${prev ? `Previous: ${esc(navTitle(prev))} (←)` : 'First book'}" ${prev ? '' : 'disabled'}>‹</button>
      <button class="icon-btn" data-act="nav" data-dir="1" aria-label="Next book" title="${next ? `Next: ${esc(navTitle(next))} (→)` : 'Last book'}" ${next ? '' : 'disabled'}>›</button>
    </div>` : '';
  el.classList.toggle('has-nav', Boolean(nav));
  el.innerHTML = `
    <div class="drawer-bar">
      <span class="drawer-bar-title">${esc(work.title)}</span>
      ${nav}
      <button class="icon-btn close" data-act="close" aria-label="Close">✕</button>
    </div>
    <div class="drawer-body">
    <div class="drawer-head">
      <div class="cover">${coverHTML({ ...primary, title: work.title, edition: work.edition })}</div>
      <div>
        <div class="drawer-title-row">
          <h2>${copyable(work.title, 'Book title')}</h2>
        </div>
        <dl class="meta">
          <dt>Edition</dt><dd>${esc(work.edition)} ${filterBtn('edition', work.edition)}</dd>
          <dt>Type</dt><dd>${work.book_type ? `${copyable(work.book_type, 'Type')} ${filterBtn('type', work.book_type)}` : '—'}</dd>
          <dt>First published</dt><dd>${esc(work.first_year ?? '—')}</dd>
          <dt>Product code</dt><dd>${productCode ? copyable(productCode, 'Product code') : '—'}</dd>
          ${work.module ? `<dt>Module</dt><dd>${copyable(work.module, 'Module')}</dd>` : ''}
          ${levels ? `<dt>Levels</dt><dd>${copyable(levels, 'Levels')}</dd>` : ''}
          ${work.page_count ? `<dt>Pages</dt><dd>${copyable(String(work.page_count), 'Pages')}</dd>` : ''}
          ${work.setting ? `<dt>Setting</dt><dd>${copyable(work.setting, 'Setting')} ${filterBtn('setting', work.setting)}</dd>` : ''}
          ${work.series ? `<dt>Series</dt><dd>${copyable(work.series, 'Series')}${seriesPos ? ` <span class="rmeta">(${esc(seriesPos)})</span>` : ''} ${filterBtn('series', work.series)}</dd>` : ''}
          ${work.parent ? `<dt>Part of</dt><dd><a href="#" data-act="open-work" data-id="${esc(work.parent.id)}">📦 ${esc(work.parent.title)}</a></dd>` : ''}
          <dt>Releases</dt><dd>${work.releases.length}</dd>
          ${work.source === 'user' ? '<dt>Source</dt><dd>Added or edited by you</dd>' : ''}
        </dl>
        ${work.description ? `<p class="description">${esc(work.description)}</p>` : ''}
        ${work.notes ? `<p>${esc(work.notes)}</p>` : ''}
        ${(work.tags?.length || ctx.meta.can_edit) ? `<div class="tags-row" aria-label="Tags">
          ${(work.tags || []).map(tag => `
            <span class="tag-chip">
              <button type="button" class="tag-filter" data-act="filter" data-filter-key="tag" data-filter-val="${esc(tag)}" title="Show all books tagged ${esc(tag)}">#${esc(tag)}</button>
              <button type="button" class="tag-del" data-act="delete-tag" data-tag="${esc(tag)}" aria-label="Remove tag ${esc(tag)}" title="Remove tag">×</button>
            </span>`).join('')}
          <span class="tag-add-form" data-tag-form>
            <input type="text" name="tag" list="tag-presets" maxlength="40" placeholder="+ Add tag…" aria-label="Add custom tag">
            <button type="button" class="secondary" data-act="add-tag">Add</button>
          </span>
        </div>` : ''}
        <datalist id="tag-presets">${(ctx.meta.tags || []).map(t => `<option value="${esc(t)}"></option>`).join('')}</datalist>
        <datalist id="condition-presets">${CONDITION_PRESETS.map(c => `<option value="${esc(c)}"></option>`).join('')}</datalist>
        <div class="actions">
          ${storeLink}
          <button class="secondary" data-act="edit-work">Edit book</button>
          <button class="secondary" data-act="add-release">+ Add release</button>
          ${work.parent
            ? '<button class="secondary" data-act="remove-from-set">Remove from box set</button>'
            : `<button class="secondary" data-act="add-existing">📦 Put existing books in this set</button>
               <button class="secondary" data-act="add-content">+ New book inside this set</button>`}
          <button class="secondary danger" data-act="delete-work">Delete book</button>
        </div>
      </div>
    </div>
    ${seriesHTML(work)}
    ${contentsHTML(work)}
    <h3>Releases &amp; printings</h3>
    ${work.releases.map(r => releaseHTML(r, work, r.id === focusReleaseId)).join('')}
    </div>
  `;
  el.hidden = false;
  backdrop().hidden = false;
  el.setAttribute('aria-label', `Details: ${work.title}`);
  behindDrawer().forEach(node => { node.inert = true; });
  el.scrollTop = 0;
  ctx?.onDrawerChange?.(work.id);
  document.getElementById('focus-release')?.scrollIntoView({ block: 'nearest' });
  const again = refocus && el.querySelector(`${refocus}:not([disabled])`);
  if (again) again.focus({ preventScroll: true });
  else focusDrawer();

  el.onclick = (e) => handleClick(e, work);
  el.onchange = (e) => handleChange(e, work);
  el.oninput = (e) => syncComposed(e.target);
  el.onkeydown = (e) => {
    if (e.key === 'Enter' && e.target.matches('[data-pdf-form] input')) {
      e.target.closest('[data-pdf-form]').querySelector('[data-act="save-pdf"]').click();
    } else if (e.key === 'Enter' && e.target.matches('[data-bookmark-form] input')) {
      e.target.closest('[data-bookmark-form]').querySelector('[data-act="save-bookmark"]').click();
    } else if (e.key === 'Enter' && e.target.matches('[data-collector-form] input')) {
      e.target.closest('[data-collector-form]').querySelector('[data-act="save-collector"]').click();
    } else if (e.key === 'Enter' && e.target.matches('[data-tag-form] input')) {
      e.target.closest('[data-tag-form]').querySelector('[data-act="add-tag"]').click();
    }
  };
}

function seriesHTML(work) {
  const books = work.series_books || [];
  if (books.length < 2) return '';
  return `<h3>Series: ${esc(work.series)} (${books.length} books)</h3>
    <ol class="series-list">${books.map((b, i) => {
      const num = b.series_order ?? i + 1;
      const meta = [b.module, b.first_year, b.owned_physical && 'HC', b.owned_pdf && 'PDF'].filter(Boolean).join(' · ');
      const current = b.id === work.id;
      return `<li class="series-item ${current ? 'current' : ''}">
        <span class="series-num">${esc(num)}.</span>
        ${current
          ? `<strong>${esc(b.title)}</strong>`
          : `<a href="#" data-act="open-work" data-id="${esc(b.id)}">${esc(b.title)}</a>`}
        ${meta ? `<span class="rmeta">${esc(meta)}</span>` : ''}
      </li>`;
    }).join('')}</ol>`;
}

function contentsHTML(work) {
  if (!work.contents?.length) return '';
  return `<h3>Books in this box set (${work.contents.length})</h3>
    <div class="contents">${work.contents.map(c => `
      <div class="content-item">
        <div class="mini">${coverHTML({ ...c, edition: work.edition })}</div>
        <div>
          <a href="#" class="ct" data-act="open-work" data-id="${esc(c.id)}">${esc(c.title)}</a>
          <div class="rmeta">${esc(c.book_type)}${c.owned_physical ? ' · HC' : ''}${c.owned_pdf ? ' · PDF' : ''}</div>
          <div class="actions">
            ${c.pdf_release_id ? `<button class="primary" data-act="open-child-pdf" data-id="${esc(c.pdf_release_id)}">Open PDF</button>` : ''}
            <button class="secondary" data-act="open-work" data-id="${esc(c.id)}">${c.pdf_release_id ? 'Details' : 'Link PDF / details'}</button>
            <button class="secondary" data-act="remove-child" data-id="${esc(c.id)}" title="Take this book out of the set (it is not deleted)">Remove</button>
          </div>
        </div>
      </div>`).join('')}
    </div>`;
}

async function refresh(work, updated, msg, { shelf = true, meta = true } = {}) {
  if (updated?.warning) ctx.toast(updated.warning, true);
  else if (msg) ctx.toast(msg);
  renderDrawer(updated || await api.work(work.id));
  if (shelf) ctx.onChange({ meta });
}

async function handleClick(e, work) {
  const clickedMenu = e.target.closest('details.more-menu');
  drawer().querySelectorAll('details.more-menu[open]').forEach(menu => {
    if (menu !== clickedMenu) menu.open = false;
  });
  const btn = e.target.closest('[data-act]');
  if (!btn || btn.tagName === 'INPUT') return;
  if (clickedMenu && btn.closest('.more-menu-panel')) clickedMenu.open = false;
  const relEl = btn.closest('[data-release]');
  const rid = relEl?.dataset.release;
  const rel = work.releases.find(r => r.id === rid);
  try {
    switch (btn.dataset.act) {
      case 'close': return closeDrawer();
      case 'nav': return stepShelf(Number(btn.dataset.dir));
      case 'filter': return ctx.onFilter?.({ [btn.dataset.filterKey]: [btn.dataset.filterVal] });
      case 'copy':
        if (!navigator.clipboard?.writeText) throw new Error('Clipboard access is unavailable in this browser');
        await navigator.clipboard.writeText(btn.dataset.copy);
        return ctx.toast(`${btn.dataset.label} copied`);
      case 'open-work': e.preventDefault(); return openDrawer(btn.dataset.id);
      case 'open-child-pdf': return window.open(api.pdfUrl(btn.dataset.id), '_blank', 'noopener');
      case 'add-content': return workForm(null, { parent_id: work.id, edition: work.edition, first_year: work.first_year, setting: work.setting });
      case 'add-existing': return pickBooksForSet(work);
      case 'remove-child':
        await api.updateWork(btn.dataset.id, { parent_id: null });
        return refresh(work, null, 'Removed from box set');
      case 'remove-from-set':
        return refresh(work, await api.updateWork(work.id, { parent_id: null }), 'Removed from box set');
      case 'open-pdf': return window.open(api.pdfUrl(rid), '_blank', 'noopener');
      case 'open-ext': await api.openExternal(rid); return ctx.toast('Opened in your PDF app');
      case 'toggle-bookmark': {
        const form = relEl.querySelector('[data-bookmark-form]');
        form.hidden = !form.hidden;
        if (!form.hidden) form.querySelector('input[name="page_number"]').focus();
        return;
      }
      case 'save-bookmark': {
        const form = relEl.querySelector('[data-bookmark-form]');
        const page = Number(form.querySelector('input[name="page_number"]').value);
        const label = form.querySelector('input[name="label"]').value.trim();
        if (!Number.isInteger(page) || page < 1) return ctx.toast('Enter a valid page number', true);
        if (!label) return ctx.toast('Enter a label for the bookmark', true);
        return refresh(work, await api.addBookmark(rid, { page_number: page, label }), 'Bookmark saved', { shelf: false, meta: false });
      }
      case 'delete-bookmark':
        return refresh(work, await api.deleteBookmark(btn.dataset.bookmarkId), 'Bookmark removed', { shelf: false, meta: false });
      case 'toggle-collector': {
        const form = relEl.querySelector('[data-collector-form]');
        form.hidden = !form.hidden;
        if (!form.hidden) form.querySelector('input[name="copy_condition"]').focus();
        return;
      }
      case 'save-collector': {
        const form = relEl.querySelector('[data-collector-form]');
        const body = {
          copy_condition: form.querySelector('input[name="copy_condition"]').value.trim() || null,
          price_paid: form.querySelector('input[name="price_paid"]').value.trim() || null,
          acquired_from: form.querySelector('input[name="acquired_from"]').value.trim() || null,
          acquired_date: form.querySelector('input[name="acquired_date"]').value.trim() || null,
          notes: form.querySelector('textarea[name="notes"]').value.trim() || null,
        };
        return refresh(work, await api.updateRelease(rid, body), 'Collector notes saved', { shelf: false, meta: false });
      }
      case 'add-tag': {
        const input = drawer().querySelector('[data-tag-form] input[name="tag"]');
        const tag = input.value.trim();
        if (!tag) return ctx.toast('Enter a tag name', true);
        return refresh(work, await api.addTag(work.id, tag), `Tagged “${tag}”`);
      }
      case 'delete-tag':
        return refresh(work, await api.removeTag(work.id, btn.dataset.tag), 'Tag removed');
      case 'browse-pdf': return pickLibraryPdf(work, rel, btn);
      case 'change-pdf': {
        const form = relEl.querySelector('[data-pdf-form]');
        form.hidden = false;
        form.querySelector('input').select();
        return;
      }
      case 'save-pdf': {
        const path = relEl.querySelector('[data-pdf-form] input').value;
        if (!path.trim()) return ctx.toast('Paste the full path to a PDF first', true);
        return refresh(work, await api.linkPdf(rid, path), 'PDF linked', { meta: false });
      }
      case 'unlink-pdf':
        return refresh(work, await api.linkPdf(rid, ''), 'PDF unlinked', { meta: false });
      case 'reset-cover':
        return refresh(work, await api.resetCover(rid), 'Cover updated', { meta: false });
      case 'make-primary':
        return refresh(work, await api.updateRelease(rid, { is_primary: true }), null, { meta: false });
      case 'edit-release':
        return releaseForm(work, rel);
      case 'add-release':
        return releaseForm(work, null);
      case 'delete-release':
        if (!await confirmDialog({
          title: 'Delete release',
          message: `Delete the release "${rel.label || rel.release_kind}"?`,
          confirmLabel: 'Delete',
          danger: true,
        })) return;
        return refresh(work, await api.deleteRelease(rid), 'Release deleted');
      case 'edit-work':
        return workForm(work);
      case 'delete-work':
        if (!await confirmDialog({
          title: 'Delete book',
          message: `Delete "${work.title}" and all its releases? Linked PDFs on disk are not touched.`,
          confirmLabel: 'Delete book',
          danger: true,
        })) return;
        await api.deleteWork(work.id);
        closeDrawer();
        ctx.toast('Book deleted');
        return ctx.onChange();
    }
  } catch (err) {
    ctx.toast(err.message, true);
  }
}

async function handleChange(e, work) {
  const rid = e.target.closest('[data-release]')?.dataset.release;
  try {
    if (e.target.dataset.flag) {
      const updated = await api.updateRelease(rid, { [e.target.dataset.flag]: e.target.checked });
      if (e.target.dataset.flag === 'owned_physical') {
        renderDrawer(updated);
      }
      ctx.onChange({ meta: false });
    } else if (e.target.dataset.act === 'upload' && e.target.files[0]) {
      await refresh(work, await api.uploadCover(rid, e.target.files[0]), 'Cover uploaded', { meta: false });
    }
  } catch (err) {
    ctx.toast(err.message, true);
  }
}

// ---------------------------------------------------------------- forms

const libraryIcon = (path) => `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;
const folderIcon = libraryIcon('M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z');
const fileIcon = libraryIcon('M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zm0 0v6h6M8 13h8m-8 4h6');
const nextIcon = libraryIcon('m9 6 6 6-6 6');

function pickLibraryPdf(work, release, trigger) {
  const dlg = document.getElementById('pdf-library-dialog');
  dlg.innerHTML = `<form method="dialog" class="pdf-library">
    <header class="pdf-library-header">
      <h2 id="pdf-library-title">Browse PDF library</h2>
      <p id="pdf-library-description">Choose a PDF for this printing. The file stays in your library.</p>
      <nav aria-label="Current library folder"><ol data-location></ol></nav>
      <label class="pdf-library-filter">
        ${libraryIcon('M21 21l-4.4-4.4M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0')}
        <input type="search" aria-label="Filter this folder" placeholder="Filter this folder…" autocomplete="off" autofocus>
      </label>
    </header>
    <div class="pdf-library-body" data-body>
      <p class="pdf-library-status" data-status role="status"></p>
      <ul class="pdf-library-files" aria-label="Folders and PDF files" data-files></ul>
    </div>
    <footer class="pdf-library-footer">
      <p class="pdf-library-selection" data-selection></p>
      <div class="form-error" role="alert" hidden></div>
      <div class="form-actions">
        <button type="button" class="secondary" data-cancel>Cancel</button>
        <button type="submit" class="primary" disabled>Link PDF</button>
      </div>
    </footer>
  </form>`;
  const form = dlg.querySelector('form');
  const location = form.querySelector('[data-location]');
  const filter = form.querySelector('input[type="search"]');
  const body = form.querySelector('[data-body]');
  const files = form.querySelector('[data-files]');
  const status = form.querySelector('[data-status]');
  const selection = form.querySelector('[data-selection]');
  const error = form.querySelector('.form-error');
  const submit = form.querySelector('[type="submit"]');
  const cancel = form.querySelector('[data-cancel]');
  let loading = false;
  let saving = false;

  const showError = (err) => {
    error.textContent = err.message;
    error.hidden = false;
  };
  const updateSelection = () => {
    const selected = files.querySelector('input:checked');
    const name = selected?.closest('label').querySelector('.pdf-library-name').textContent;
    selection.textContent = name || 'No PDF selected';
    submit.disabled = saving || !selected;
  };
  const applyFilter = () => {
    if (loading) return;
    const query = filter.value.trim().toLowerCase();
    let visible = 0;
    for (const row of files.children) {
      row.hidden = !row.dataset.name.includes(query);
      if (!row.hidden) visible++;
      else if (row.querySelector('input')?.checked) row.querySelector('input').checked = false;
    }
    status.textContent = visible ? '' : query ? 'No names match this filter.' : 'This folder has no folders or PDFs.';
    updateSelection();
  };
  const load = async (target) => {
    loading = true;
    filter.focus();
    const parts = target ? target.split('/') : [];
    location.innerHTML = ['Library', ...parts].map((name, index) => {
      if (parts.length > 3 && index > 0 && index < parts.length - 1) {
        return index === 1 ? `<li aria-hidden="true">${nextIcon}<span>…</span></li>` : '';
      }
      const current = index === parts.length;
      const path = parts.slice(0, index).join('/');
      return `<li>${index ? nextIcon : ''}${current
        ? `<span aria-current="location">${esc(name)}</span>`
        : `<button type="button" data-directory="${esc(path)}">${esc(name)}</button>`}</li>`;
    }).join('');
    files.replaceChildren();
    filter.value = '';
    body.scrollTop = 0;
    files.setAttribute('aria-busy', 'true');
    updateSelection();
    error.hidden = true;
    status.textContent = 'Loading folder…';
    try {
      const { entries } = await api.pdfLibrary(target);
      if (!dlg.open || !form.isConnected) return;
      files.innerHTML = entries.map(entry => {
        const name = `<span class="pdf-library-name">${esc(entry.name)}</span>`;
        return `<li data-name="${esc(entry.name.toLowerCase())}">${entry.directory
          ? `<button type="button" class="pdf-library-row" data-directory="${esc(entry.path)}">${folderIcon}${name}${nextIcon}</button>`
          : `<label class="pdf-library-row"><input type="radio" name="pdf" value="${esc(entry.path)}">${fileIcon}${name}</label>`
        }</li>`;
      }).join('');
      loading = false;
      applyFilter();
    } catch (err) {
      status.textContent = '';
      showError(err);
    } finally {
      loading = false;
      files.removeAttribute('aria-busy');
    }
  };
  const parentOf = (path) => path.split('/').slice(0, -1).join('/');
  filter.oninput = applyFilter;
  filter.onkeydown = (event) => { if (event.key === 'Enter') event.preventDefault(); };
  form.onclick = (event) => {
    const folder = event.target.closest('[data-directory]');
    if (folder && !loading && !saving) load(folder.dataset.directory);
  };
  files.onchange = updateSelection;
  cancel.onclick = () => { if (!saving) dlg.close(); };
  dlg.onclose = () => { if (trigger.isConnected) trigger.focus(); };
  dlg.onkeydown = (event) => {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.preventDefault();
    event.stopPropagation();
    if (!saving) dlg.close();
  };
  dlg.oncancel = (event) => {
    if (form.isConnected && saving) event.preventDefault();
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const selected = files.querySelector('input:checked');
    if (!selected || saving) return;
    saving = true;
    submit.textContent = 'Linking…';
    cancel.disabled = true;
    updateSelection();
    error.hidden = true;
    try {
      const updated = await api.linkLibraryPdf(release.id, selected.value);
      dlg.close();
      await refresh(work, updated, 'PDF linked', { meta: false });
      drawer().querySelector(`[data-release="${CSS.escape(release.id)}"] [data-act="browse-pdf"]`)?.focus();
    } catch (err) {
      showError(err);
    } finally {
      saving = false;
      cancel.disabled = false;
      submit.textContent = 'Link PDF';
      updateSelection();
    }
  };
  dlg.showModal();
  const relative = release.pdf_path?.startsWith('library:') ? release.pdf_path.slice('library:'.length) : '';
  load(parentOf(relative));
}

const CONDITION_PRESETS = ['Mint', 'Near Mint', 'Fine', 'Very Good', 'Good', 'Fair', 'Poor'];
const CURRENCIES = ['$', '€', '£', '¥', 'CA$', 'A$', 'NZ$'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
// The same shapes the server totals in Collection Stats: an optional currency and a plain amount.
const PRICE_RE = /^\s*(CA\$|US\$|A\$|NZ\$|USD|CAD|AUD|EUR|GBP|JPY|[$€£¥])?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*(USD|CAD|AUD|EUR|GBP|JPY|[$€£¥])?\s*$/i;
const DATE_RE = /^(\d{4})(?:-(0[1-9]|1[0-2]))?$/;

function lastCurrency() {
  try { return localStorage.getItem('collectorCurrency') || '$'; } catch { return '$'; }
}

// Price and date are stored as text, but entered through a currency + amount and a year +
// month so they always count in the stats. The hidden input carries what is saved; a value
// these controls can't express (an older free-text entry) stays as it is until it is replaced.
function moneyField(name, value, attrs = '') {
  const raw = (value || '').trim();
  const parsed = PRICE_RE.exec(raw);
  const currency = parsed ? (parsed[1] || parsed[4] || '$').toUpperCase() : lastCurrency();
  const amount = parsed ? parsed[2].replace(/,/g, '') + (parsed[3] ? `.${parsed[3]}` : '') : '';
  const choices = CURRENCIES.includes(currency) ? CURRENCIES : [...CURRENCIES, currency];
  return `<span class="compose" data-compose="money">
      <select data-part="currency" aria-label="Currency" ${attrs}>${choices.map(c => `<option ${c === currency ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>
      <input data-part="amount" type="number" min="0" step="0.01" inputmode="decimal" placeholder="Price paid" aria-label="Price paid" value="${esc(amount)}" ${attrs}>
      <input type="hidden" name="${name}" value="${esc(raw)}" data-composed ${attrs}>
      ${raw && !parsed ? `<small class="compose-note">Saved as “${esc(raw)}”, which isn't counted in spend totals. Enter an amount to replace it.</small>` : ''}
    </span>`;
}

function dateField(name, value, attrs = '') {
  const raw = (value || '').trim();
  const parsed = DATE_RE.exec(raw);
  const [, year = '', month = ''] = parsed || [];
  return `<span class="compose" data-compose="date">
      <input data-part="year" type="number" min="1970" max="2100" step="1" inputmode="numeric" placeholder="Year acquired" aria-label="Year acquired" value="${esc(year)}" ${attrs}>
      <select data-part="month" aria-label="Month acquired" ${attrs}><option value="">Month</option>${MONTHS.map((m, i) => {
        const mm = String(i + 1).padStart(2, '0');
        return `<option value="${mm}" ${mm === month ? 'selected' : ''}>${m}</option>`;
      }).join('')}</select>
      <input type="hidden" name="${name}" value="${esc(raw)}" data-composed ${attrs}>
      ${raw && !parsed ? `<small class="compose-note">Saved as “${esc(raw)}”. Pick a year to replace it.</small>` : ''}
    </span>`;
}

// Keep a composed field's hidden input in step with its visible parts.
function syncComposed(target) {
  const group = target?.closest?.('[data-compose]');
  if (!group) return;
  const part = (name) => group.querySelector(`[data-part="${name}"]`).value.trim();
  const main = group.dataset.compose === 'money' ? 'amount' : 'year';
  // Touching only the currency or month leaves a saved free-text value alone.
  if (!part(main) && target.dataset.part !== main) return;
  let composed = '';
  if (main === 'amount' && part('amount')) {
    const currency = part('currency');
    composed = /^[A-Z]+$/i.test(currency) ? `${currency} ${part('amount')}` : `${currency}${part('amount')}`;
    try { localStorage.setItem('collectorCurrency', currency); } catch { /* ignore */ }
  } else if (main === 'year' && part('year')) {
    composed = part('month') ? `${part('year')}-${part('month')}` : part('year');
  }
  group.querySelector('[data-composed]').value = composed;
  group.querySelector('.compose-note')?.remove();
}

function showForm(title, fieldsHTML, onSubmit) {
  const dlg = document.getElementById('form-dialog');
  dlg.innerHTML = `<form method="dialog">
      <h2>${esc(title)}</h2>
      <div class="form-grid">${fieldsHTML}</div>
      <div class="form-error" hidden></div>
      <div class="form-actions">
        <button type="button" class="secondary" data-cancel>Cancel</button>
        <button type="submit" class="primary">Save</button>
      </div>
    </form>`;
  const form = dlg.querySelector('form');
  dlg.querySelector('[data-cancel]').onclick = () => dlg.close();
  form.querySelectorAll('[data-collector-group]').forEach(group => {
    const toggle = form.querySelector(`input[type=checkbox][name="${group.dataset.collectorGroup}"]`);
    if (!toggle) return;
    const sync = () => {
      group.hidden = !toggle.checked;
      group.querySelectorAll('input, select, textarea').forEach(el => { el.disabled = !toggle.checked; });
    };
    toggle.addEventListener('change', sync);
    sync();
  });
  form.oninput = (e) => syncComposed(e.target);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    form.querySelectorAll('input[type=checkbox]').forEach(c => { data[c.name] = c.checked; });
    for (const k of ['first_year', 'year', 'level_min', 'level_max', 'series_order', 'page_count']) {
      if (k in data) data[k] = data[k] === '' ? null : Number(data[k]);
    }
    for (const [k, v] of Object.entries(data)) if (v === '') data[k] = null;
    try {
      await onSubmit(data);
      dlg.close();
    } catch (err) {
      const box = form.querySelector('.form-error');
      box.textContent = err.message;
      box.hidden = false;
    }
  };
  dlg.showModal();
  form.querySelector('input, select')?.focus();
}

const field = (label, name, value, attrs = '', full = false) =>
  `<label class="${full ? 'full' : ''}">${label}<input name="${name}" value="${esc(value ?? '')}" ${attrs}></label>`;
const select = (label, name, list, value) =>
  `<label>${label}<select name="${name}">${options(list, value)}</select></label>`;

function releaseFields(r, defaults = {}, prefix = '') {
  const v = r || defaults;
  return `
    ${select('Release kind', `${prefix}release_kind`, ctx.meta.release_kinds, v.release_kind || 'Reprint')}
    ${field('Year', `${prefix}year`, v.year, 'type="number" min="1970" max="2100"')}
    ${field('Label (what makes it distinct)', `${prefix}label`, v.label, 'placeholder="e.g. 2012 premium reprint, gold foil cover"', true)}
    ${field('Publisher', `${prefix}publisher`, v.publisher)}
    ${field('Product code', `${prefix}product_code`, v.product_code)}
    ${field('ISBN', `${prefix}isbn`, v.isbn, '', true)}
    <label class="full">Notes<textarea name="${prefix}notes" rows="2">${esc(v.notes || '')}</textarea></label>`;
}

function collectorFields(r, prefix = '') {
  const v = r || {};
  const owned = Boolean(v.owned_physical);
  const disabled = owned ? '' : 'disabled';
  return `
    <div class="collector-fields-group" data-collector-group="${prefix}owned_physical" ${owned ? '' : 'hidden'}>
      <div class="form-subhead">Purchase &amp; condition details</div>
      ${field('Condition', `${prefix}copy_condition`, v.copy_condition, `list="form-condition-presets" maxlength="60" placeholder="e.g. Fine" ${disabled}`)}
      <label>Price paid${moneyField(`${prefix}price_paid`, v.price_paid, disabled)}</label>
      ${field('Acquired from', `${prefix}acquired_from`, v.acquired_from, `maxlength="120" placeholder="e.g. LGS, eBay" ${disabled}`)}
      <label>Acquired${dateField(`${prefix}acquired_date`, v.acquired_date, disabled)}</label>
      <datalist id="form-condition-presets">${CONDITION_PRESETS.map(c => `<option value="${esc(c)}"></option>`).join('')}</datalist>
    </div>`;
}

// Multi-select picker: tick existing books to place them inside `set` (untick to take them out).
async function pickBooksForSet(set) {
  const all = await api.books({ sort: 'title', desc: false, contents: true });
  const books = all.filter(b => b.work_id !== set.id && !b.content_count);
  const inSet = new Set((set.contents || []).map(c => c.id));
  const dlg = document.getElementById('form-dialog');
  dlg.innerHTML = `<form method="dialog" class="picker">
      <h2>Books in “${esc(set.title)}”</h2>
      <p class="rmeta">Tick the books that belong in this set. Unticking takes a book out (it isn't deleted).</p>
      <input type="search" class="picker-q" placeholder="Filter, e.g. Game Master's Book" autocomplete="off">
      <div class="picker-list">${books.map(b => `
        <label class="check" data-text="${esc(`${b.title} ${b.edition} ${b.display_year ?? ''}`.toLowerCase())}">
          <input type="checkbox" value="${esc(b.work_id)}" ${inSet.has(b.work_id) ? 'checked' : ''}>
          <span><b>${esc(b.title)}</b> <span class="rmeta">${esc(b.edition)}${b.display_year ? ' · ' + b.display_year : ''}${
            b.parent_id && b.parent_id !== set.id ? ` · in ${esc(b.parent_title)}` : ''}</span></span>
        </label>`).join('')}</div>
      <div class="form-error" hidden></div>
      <div class="form-actions">
        <span class="rmeta picker-count"></span>
        <button type="button" class="secondary" data-cancel>Cancel</button>
        <button type="submit" class="primary">Save</button>
      </div>
    </form>`;
  const form = dlg.querySelector('form');
  const boxes = [...form.querySelectorAll('.picker-list input')];
  const count = () => { form.querySelector('.picker-count').textContent = `${boxes.filter(c => c.checked).length} selected`; };
  count();
  form.addEventListener('change', count);
  form.querySelector('.picker-q').addEventListener('input', (e) => {
    const q = e.target.value.trim().toLowerCase().replace(/[’']/g, '');
    form.querySelectorAll('.picker-list label').forEach(l => {
      l.hidden = q && !l.dataset.text.replace(/[’']/g, '').includes(q);
    });
  });
  form.querySelector('.picker-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.preventDefault(); });
  dlg.querySelector('[data-cancel]').onclick = () => dlg.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const changes = boxes.filter(c => c.checked !== inSet.has(c.value));
    try {
      for (const c of changes) await api.updateWork(c.value, { parent_id: c.checked ? set.id : null });
      dlg.close();
      await refresh(set, null, changes.length ? `Updated ${changes.length} book${changes.length === 1 ? '' : 's'}` : '');
    } catch (err) {
      const box = form.querySelector('.form-error');
      box.textContent = err.message;
      box.hidden = false;
    }
  };
  dlg.showModal();
  form.querySelector('.picker-q').focus();
}

export async function workForm(work, defaults = {}) {
  const editing = !!work;
  const w = work || defaults;
  const shelfRelease = editing ? work.releases.find(r => r.is_primary) || work.releases[0] : null;
  let sets = [];
  try { sets = (await api.boxsets()).filter(b => b.id !== work?.id); } catch { /* picker just stays empty */ }
  const currentParent = editing ? work.parent?.id : defaults.parent_id;
  const parentPicker = work?.contents?.length ? '' : `
      <label class="full">Part of box set
        <select name="parent_id">
          <option value="">— Not part of a box set —</option>
          ${[['Box sets', sets.filter(b => b.book_type === 'Boxed Set')], ['Other books', sets.filter(b => b.book_type !== 'Boxed Set')]]
            .filter(([, list]) => list.length)
            .map(([label, list]) => `<optgroup label="${label}">${list.map(b =>
              `<option value="${esc(b.id)}" ${b.id === currentParent ? 'selected' : ''}>${esc(b.title)} (${esc(b.edition)}${b.first_year ? ', ' + b.first_year : ''})</option>`).join('')}</optgroup>`).join('')}
        </select>
      </label>`;
  const releaseBlock = editing ? `
      <label class="full" style="margin-top:6px;font-weight:600;color:var(--ink)">Shelf default release details</label>
      ${releaseFields(shelfRelease, {}, 'first_release_')}
      <label class="check"><input type="checkbox" name="first_release_owned_physical" ${shelfRelease.owned_physical ? 'checked' : ''}> Own print copy</label>
      <label class="check"><input type="checkbox" name="first_release_owned_pdf" ${shelfRelease.owned_pdf ? 'checked' : ''}> Own PDF</label>
      ${collectorFields(shelfRelease, 'first_release_')}` : `
      <label class="full" style="margin-top:6px;font-weight:600;color:var(--ink)">First release</label>
      ${releaseFields(null, { release_kind: 'Original' })}
      <label class="check"><input type="checkbox" name="owned_physical"> Own print copy</label>
      ${collectorFields(null)}`;
  const newSet = !editing && defaults.book_type === 'Boxed Set';
  const title = editing ? 'Edit book' : defaults.parent_id ? 'Add a book inside this box set'
    : newSet ? 'New box set (or collection)' : 'Add a book';
  showForm(title, `
      ${field('Title', 'title', editing ? w.title : '', 'required', true)}
      ${select('Edition', 'edition', ctx.meta.editions, w.edition)}
      ${select('Book type', 'book_type', ctx.meta.book_types, w.book_type)}
      ${field('First published', 'first_year', w.first_year, 'type="number" min="1970" max="2100"')}
      ${field('Pages', 'page_count', w.page_count, 'type="number" min="1" max="99999" placeholder="e.g. 256"')}
      ${field('Setting', 'setting', w.setting, 'placeholder="e.g. Forgotten Realms"')}
      ${field('Module number', 'module', w.module, 'placeholder="e.g. B2"')}
      ${field('Min level', 'level_min', w.level_min, 'type="number" min="0" max="50" placeholder="e.g. 1"')}
      ${field('Max level', 'level_max', w.level_max, 'type="number" min="0" max="50" placeholder="e.g. 3 (blank = N+)"')}
      ${field('Series', 'series', w.series, 'placeholder="e.g. Avatar Trilogy"')}
      ${field('Series #', 'series_order', w.series_order, 'type="number" min="1" max="999" placeholder="e.g. 1"')}
      ${field('Official PDF store URL', 'store_url', w.store_url, 'type="url" placeholder="https://www.dmsguild.com/product/…"', true)}
      ${newSet ? '' : parentPicker}
      ${editing ? `<label class="full">Notes<textarea name="notes" rows="2">${esc(w.notes || '')}</textarea></label>` : ''}
      ${releaseBlock}`,
    async (d) => {
      const parent_id = 'parent_id' in d ? (d.parent_id || null) : undefined;
      if (editing) {
        const { title, edition, book_type, first_year, setting, module, level_min, level_max, series, series_order, page_count, store_url, notes } = d;
        const body = { title, edition, book_type, first_year, setting, module, level_min, level_max, series, series_order, page_count, store_url, notes };
        if (parent_id !== undefined) body.parent_id = parent_id;
        body.release_id = shelfRelease.id;
        body.release = {
          release_kind: d.first_release_release_kind,
          year: d.first_release_year,
          label: d.first_release_label,
          publisher: d.first_release_publisher,
          product_code: d.first_release_product_code,
          isbn: d.first_release_isbn,
          notes: d.first_release_notes,
          owned_physical: d.first_release_owned_physical,
          owned_pdf: d.first_release_owned_pdf,
        };
        if (d.first_release_owned_physical) {
          body.release.copy_condition = d.first_release_copy_condition;
          body.release.price_paid = d.first_release_price_paid;
          body.release.acquired_from = d.first_release_acquired_from;
          body.release.acquired_date = d.first_release_acquired_date;
        }
        await refresh(work, await api.updateWork(work.id, body), 'Saved');
      } else {
        const { title, edition, book_type, first_year, setting, module, level_min, level_max, series, series_order, page_count, store_url, parent_id: _p, ...rel } = d;
        if (rel.year == null) rel.year = first_year;
        const created = await api.createWork({ title, edition, book_type, first_year, setting, module, level_min, level_max, series, series_order, page_count, store_url, parent_id: parent_id ?? null, release: rel });
        ctx.toast('Book added');
        ctx.onChange();
        renderDrawer(created);
        if (newSet) setTimeout(() => pickBooksForSet(created), 0); // go straight to filling it
      }
    });
}

function releaseForm(work, rel) {
  const fields = `
    ${releaseFields(rel)}
    <label class="check"><input type="checkbox" name="owned_physical" ${rel?.owned_physical ? 'checked' : ''}> Own print copy</label>
    <label class="check"><input type="checkbox" name="owned_pdf" ${rel?.owned_pdf ? 'checked' : ''}> Own PDF</label>
    ${collectorFields(rel)}`;
  showForm(rel ? 'Edit release' : `Add a release of “${work.title}”`, fields, async (d) => {
    const updated = rel ? await api.updateRelease(rel.id, d) : await api.createRelease(work.id, d);
    await refresh(work, updated, rel ? 'Saved' : 'Release added');
  });
}
