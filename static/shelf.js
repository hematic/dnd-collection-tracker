// Rendering of the shelf, grid and table views.
export const EDITION_COLORS = {
  'OD&D': '#8c6d3f',
  'Basic': '#2f5f9e',
  'AD&D 1e': '#a2462a',
  'AD&D 2e': '#3d3d3d',
  '3.0': '#7a1f1f',
  '3.5': '#5a2a6e',
  '4e': '#1f5a7a',
  '5e (2014)': '#9b2c1f',
  '5e (2024)': '#2c6e4f',
  'D&D Companions': '#756039',
  'Other': '#6b6b6b',
};

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export { esc };

export function formatLevels(b) {
  if (b.level_min == null) return '';
  if (b.level_max == null) return `${b.level_min}+`;
  return b.level_min === b.level_max ? String(b.level_min) : `${b.level_min}–${b.level_max}`;
}

export function coverHTML(b) {
  if (b.cover_url) return `<img src="${esc(b.cover_url)}" alt="" loading="lazy" decoding="async">`;
  const color = EDITION_COLORS[b.edition] || '#555';
  return `<div class="placeholder" style="--ed:${color}">
      <span class="ph-ed">${esc(b.edition)}</span>
      <span class="ph-title">${esc(b.title)}</span>
      <span class="ph-code">${esc(b.product_code || '')}</span>
    </div>`;
}

function ribbonHTML(kind) {
  if (!kind || kind === 'Original') return '';
  const short = { 'Premium Reprint': 'PREMIUM', 'Special Edition': 'SPECIAL', 'Alternate Cover': 'ALT COVER' }[kind] || kind.toUpperCase();
  return `<span class="ribbon k-${kind.replace(/\s+/g, '-')}">${esc(short)}</span>`;
}

function tooltip(b) {
  const parts = [b.title, `${b.edition} · ${b.book_type}`, [b.display_year, b.release_kind, b.label].filter(Boolean).join(' · ')];
  if (b.product_code) parts.push(`Code ${b.product_code}`);
  if (b.module) parts.push(`Module ${b.module}`);
  const levels = formatLevels(b);
  if (levels) parts.push(`Levels ${levels}`);
  if (b.page_count) parts.push(`${b.page_count} pages`);
  const owned = [b.own_hc && 'hardcover', b.own_pdf && 'PDF'].filter(Boolean);
  if (owned.length) parts.push(`Owned: ${owned.join(' + ')}`);
  if (b.release_count > 1) parts.push(`${b.release_count} releases of this book`);
  if (b.content_count) parts.push(`Box set containing ${b.content_count} books`);
  if (b.parent_title) parts.push(`Part of: ${b.parent_title}`);
  parts.push(b.content_count ? 'Click to view books in this box set' : b.pdf_release_id ? 'Click to open PDF' : 'Click for details');
  return parts.join('\n');
}

function ownedBadge(b) {
  const parts = [b.own_hc && 'HC', b.own_pdf && 'PDF'].filter(Boolean);
  if (!parts.length) return '';
  const cls = b.own_hc && b.own_pdf ? 'both' : b.own_hc ? 'hc' : 'pdf';
  return `<span class="badge own ${cls}">${parts.join(' + ')}</span>`;
}

function bookCard(b, showAll) {
  const chips = [
    b.content_count ? `<span class="badge more box" title="Box set with ${b.content_count} books inside">📦 ${b.content_count} books</span>` : '',
    !showAll && b.release_count > 1 ? `<span class="badge more" title="${b.release_count} releases (printings/reprints) of this book">${b.release_count} rel.</span>` : '',
  ].join('');
  const more = chips ? `<span class="chips">${chips}</span>` : '';
  const opensPdf = Boolean(!b.content_count && b.pdf_release_id);
  const hoverAction = opensPdf
    ? `<span class="cover-hover"><span class="cover-action" aria-hidden="true">PDF ↗</span><button type="button" class="cover-info-btn" data-info aria-label="Details: ${esc(b.title)}" title="Book details">i</button></span>`
    : `<span class="cover-hover"><span class="cover-action" aria-hidden="true">${b.content_count ? 'Contents' : 'Details'}</span></span>`;
  return `<div class="book" data-work="${esc(b.work_id)}" data-release="${esc(b.id)}" data-pdf-release="${esc(b.content_count ? '' : b.pdf_release_id || '')}"
              role="button" tabindex="0" title="${esc(tooltip(b))}">
      <span class="cover">${coverHTML(b)}
        ${ribbonHTML(b.release_kind)}
        ${more}
        ${hoverAction}
        <span class="badges">
          ${b.display_year ? `<span class="badge">${esc(b.display_year)}</span>` : ''}
          ${ownedBadge(b)}
        </span>
      </span>
      <div class="caption" data-info><div class="t">${esc(b.title)}</div>
        <div class="s">${esc(b.edition)} · ${esc(b.book_type)}${b.release_kind !== 'Original' ? ' · ' + esc(b.release_kind) : ''}</div></div>
    </div>`;
}

// How many covers fit across one shelf at the current window width.
export function booksPerRow(el) {
  const css = getComputedStyle(document.documentElement);
  const coverW = parseFloat(css.getPropertyValue('--cover-w')) || 128;
  const gap = 14, pad = 28; // keep in sync with .shelf-row gap / .shelf-body padding
  return Math.max(1, Math.floor((el.clientWidth - pad + gap) / (coverW + gap)));
}

// Title label on the shelf edge under each book; clicking it opens the details.
function shelfTag(b) {
  return `<div class="shelf-tag-slot">
      <button class="shelf-tag" data-info data-work="${esc(b.work_id)}" data-release="${esc(b.id)}" title="Details: ${esc(b.title)}">
        <span class="t">${esc(b.title)}</span>
        ${b.parent_title ? `<span class="s">in ${esc(b.parent_title)}</span>` : ''}
      </button>
    </div>`;
}

// ---------------------------------------------------------------- windowing
// Only chunks near the viewport (a shelf row, a grid card, a block of table rows) hold DOM.
// The rest are placeholders kept at their last measured height, so a full catalog costs a
// few hundred nodes instead of tens of thousands. Without IntersectionObserver the
// progressive renderers further down are used instead.
const WINDOW_MARGIN = '1200px 0px';
const chunkById = new Map();      // data-chunk id -> { items, html, blank }
const chunkOfRelease = new Map(); // release id -> data-chunk id
let chunkSeq = 0;
let observer = null;
let afterMount = null;

function canWindow(el) {
  return typeof IntersectionObserver === 'function' && typeof el.querySelectorAll === 'function';
}

function resetWindow(onMount) {
  observer?.disconnect();
  observer = null;
  chunkById.clear();
  chunkOfRelease.clear();
  afterMount = onMount || null;
}

// A placeholder element for `items`. Eager chunks are filled at once so the first paint has content.
function chunkHTML(tag, cls, items, html, eager, blank = () => '') {
  const id = String(++chunkSeq);
  chunkById.set(id, { items, html, blank });
  for (const b of items) chunkOfRelease.set(b.id, id);
  return `<${tag} class="${cls}" data-chunk="${id}"${eager ? ' data-mounted="1"' : ''}>${eager ? html(items) : blank()}</${tag}>`;
}

function mountChunk(el) {
  const chunk = chunkById.get(el.dataset.chunk);
  if (!chunk || el.dataset.mounted) return false;
  el.innerHTML = chunk.html(chunk.items);
  el.dataset.mounted = '1';
  return true;
}

function unmountChunks(els) {
  // Measure every chunk, then empty them, then measure again: two layouts however many leave.
  const full = els.map(el => el.offsetHeight);
  els.forEach((el, i) => {
    el.style.removeProperty('--chunk-extra');
    el.innerHTML = chunkById.get(el.dataset.chunk)?.blank(full[i]) ?? '';
    delete el.dataset.mounted;
  });
  // What the CSS estimate misses (a two-line title, say) is kept so nothing below moves.
  const empty = els.map(el => el.offsetHeight);
  els.forEach((el, i) => {
    if (full[i] !== empty[i]) el.style.setProperty('--chunk-extra', `${full[i] - empty[i]}px`);
  });
}

function onChunksIntersect(entries) {
  const leaving = [];
  let mounted = false;
  for (const { target, isIntersecting } of entries) {
    if (!target.isConnected) continue;
    if (isIntersecting) mounted = mountChunk(target) || mounted;
    else if (target.dataset.mounted && !target.contains(document.activeElement)) leaving.push(target);
  }
  if (leaving.length) unmountChunks(leaving);
  if (mounted) afterMount?.();
}

function observeChunks(host, root = null) {
  observer ||= new IntersectionObserver(onChunksIntersect, { root, rootMargin: WINDOW_MARGIN });
  host.querySelectorAll('[data-chunk]').forEach(el => observer.observe(el));
}

// The books on screen in display order, whether or not their chunk currently holds DOM.
// Collapsed shelves have no chunks, so their books are left out.
export function displayedItems() {
  const chunks = [...document.querySelectorAll('#content [data-chunk]')];
  if (chunks.length) return chunks.flatMap(el => chunkById.get(el.dataset.chunk)?.items || []);
  return [...document.querySelectorAll('#content .book[data-release], #content tr[data-release]')]
    .filter(el => !el.closest('.collapsed'))
    .map(el => ({
      id: el.dataset.release,
      work_id: el.dataset.work,
      title: el.querySelector('.caption .t, td')?.textContent.trim() || '',
    }));
}

// The element for a release, filling its chunk first when that is currently a placeholder.
export function revealItem(releaseId) {
  const chunk = document.querySelector(`#content [data-chunk="${chunkOfRelease.get(releaseId)}"]`);
  if (chunk && mountChunk(chunk)) afterMount?.();
  return document.querySelector(`#content .book[data-release="${CSS.escape(releaseId)}"], #content tr[data-release="${CSS.escape(releaseId)}"]`);
}

const EAGER_SHELF_UNITS = 4;
const EAGER_GRID_CARDS = 60;
const TABLE_CHUNK_ROWS = 40;
const TABLE_ROW_HEIGHT = 38; // keep in sync with the table row height in styles.css

function shelfUnits(list, perRow, showAll, eager) {
  let html = '';
  for (let i = 0; i < list.length; i += perRow) {
    html += chunkHTML('div', 'shelf-unit', list.slice(i, i + perRow), row => shelfUnitInner(row, showAll), eager.left-- > 0);
  }
  return html;
}

let renderSeq = 0;

function canChunk(el) {
  return typeof requestAnimationFrame === 'function' && typeof el.insertAdjacentHTML === 'function';
}

function scheduleChunks(token, step) {
  requestAnimationFrame(() => {
    if (token !== renderSeq) return;
    if (step()) scheduleChunks(token, step);
  });
}

function shelfUnitInner(row, showAll) {
  return `
      <div class="shelf-body"><div class="shelf-row">${row.map(b => bookCard(b, showAll)).join('')}</div></div>
      <div class="shelf-plank"></div>
      <div class="shelf-tags">${row.map(shelfTag).join('')}</div>
    `;
}

function shelfRows(list, perRow, showAll) {
  let html = '';
  for (let i = 0; i < list.length; i += perRow) {
    html += `<div class="shelf-unit">${shelfUnitInner(list.slice(i, i + perRow), showAll)}</div>`;
  }
  return html;
}

// Fill one (just expanded) shelf without re-rendering the others.
export function renderShelfRows(el, list, { showAll }) {
  const host = el.closest('#content') || el;
  if (canWindow(el)) {
    el.innerHTML = shelfUnits(list, booksPerRow(host), showAll, { left: EAGER_SHELF_UNITS });
    observeChunks(el);
    return;
  }
  el.innerHTML = shelfRows(list, booksPerRow(host), showAll);
}

export function renderShelves(el, books, { editions, showAll, grouped, collapsed, onChunk }) {
  const token = ++renderSeq;
  const perRow = booksPerRow(el);
  const windowed = canWindow(el);
  if (windowed) resetWindow(onChunk);
  if (windowed && !grouped) {
    el.innerHTML = `<section class="shelf">${shelfUnits(books, perRow, showAll, { left: EAGER_SHELF_UNITS })}</section>`;
    observeChunks(el);
    return;
  }
  if (!grouped) {
    const INITIAL_UNITS = 4;
    const CHUNK_UNITS = 6;
    const initialCount = INITIAL_UNITS * perRow;
    if (!canChunk(el) || books.length <= initialCount) {
      el.innerHTML = `<section class="shelf">${shelfRows(books, perRow, showAll)}</section>`;
      return;
    }
    el.innerHTML = `<section class="shelf">${shelfRows(books.slice(0, initialCount), perRow, showAll)}</section>`;
    const host = el.firstElementChild;
    let offset = initialCount;
    scheduleChunks(token, () => {
      const next = books.slice(offset, offset + CHUNK_UNITS * perRow);
      if (!next.length) return false;
      host.insertAdjacentHTML('beforeend', shelfRows(next, perRow, showAll));
      offset += next.length;
      onChunk?.();
      return offset < books.length;
    });
    return;
  }
  // Newest RPG edition first; non-edition shelves stay at the bottom.
  const companionShelves = ['D&D Companions', 'Other'];
  const order = editions.filter(e => !companionShelves.includes(e)).reverse()
    .concat(companionShelves.filter(e => editions.includes(e)));
  const byEd = new Map(order.map(e => [e, []]));
  for (const b of books) (byEd.get(b.edition) || byEd.set(b.edition, []).get(b.edition)).push(b);
  const sections = [...byEd].filter(([, list]) => list.length);
  const allCollapsed = sections.every(([ed]) => collapsed.has(ed));
  const jumpBar = sections.length > 1 ? `
    <nav class="edition-jump" aria-label="Jump to edition">
      ${sections.map(([ed]) => `<button type="button" class="jump-pill" data-jump="${esc(ed)}"><span class="swatch" style="background:${EDITION_COLORS[ed] || '#555'}"></span>${esc(ed)}</button>`).join('')}
      <button type="button" class="link jump-toggle" data-collapse-all="${allCollapsed ? 'expand' : 'collapse'}">${allCollapsed ? 'Expand all' : 'Collapse all'}</button>
    </nav>` : '';

  const sectionMarkup = (ed, list, rows) => {
    const color = EDITION_COLORS[ed] || '#555';
    const hc = list.filter(b => b.own_hc).length;
    const pdf = list.filter(b => b.own_pdf).length;
    const isCollapsed = collapsed.has(ed);
    return `
    <section class="shelf ${isCollapsed ? 'collapsed' : ''}" data-edition="${esc(ed)}" style="--ed:${color}">
      <div class="shelf-head">
        <h2>${esc(ed)}</h2>
        <span class="count">${list.length} ${showAll ? 'release' : 'book'}${list.length === 1 ? '' : 's'}
          ${hc || pdf ? ` · ${hc} HC · ${pdf} PDF` : ''}</span>
        <button data-collapse="${esc(ed)}" aria-expanded="${!isCollapsed}">${isCollapsed ? 'Show ▸' : 'Hide ▾'}</button>
      </div>
      <div class="shelf-rows">${isCollapsed ? '' : rows()}</div>
    </section>`;
  };
  const allRows = (list) => () => shelfRows(list, perRow, showAll);

  if (windowed) {
    const eager = { left: EAGER_SHELF_UNITS };
    el.innerHTML = jumpBar + sections.map(([ed, list]) => sectionMarkup(ed, list, () => shelfUnits(list, perRow, showAll, eager))).join('');
    observeChunks(el);
    return;
  }

  if (!canChunk(el) || books.length <= 160) {
    el.innerHTML = jumpBar + sections.map(([ed, list]) => sectionMarkup(ed, list, allRows(list))).join('');
    return;
  }

  // Render the first 2 expanded sections immediately and fill remaining shelves over animation frames.
  let immediateExpanded = 0;
  const deferred = [];
  el.innerHTML = jumpBar + sections.map(([ed, list], idx) => {
    const isCollapsed = collapsed.has(ed);
    const renderNow = !isCollapsed && immediateExpanded < 2;
    if (renderNow) immediateExpanded++;
    else if (!isCollapsed) deferred.push([idx, list]);
    return sectionMarkup(ed, list, renderNow ? allRows(list) : () => '');
  }).join('');

  if (deferred.length) {
    const shelfEls = el.querySelectorAll('section.shelf');
    let dIdx = 0;
    scheduleChunks(token, () => {
      if (dIdx >= deferred.length) return false;
      const [secIdx, list] = deferred[dIdx++];
      const rowsEl = shelfEls[secIdx]?.querySelector('.shelf-rows');
      if (rowsEl && !shelfEls[secIdx].classList.contains('collapsed') && !rowsEl.children.length) {
        rowsEl.innerHTML = shelfRows(list, perRow, showAll);
        onChunk?.();
      }
      return dIdx < deferred.length;
    });
  }
}

export function renderGrid(el, books, { showAll, onChunk } = {}) {
  const token = ++renderSeq;
  if (canWindow(el)) {
    resetWindow(onChunk);
    // One chunk per card: the CSS grid still decides the columns, so resizing needs no re-render.
    el.innerHTML = `<div class="grid">${books.map((b, i) =>
      chunkHTML('div', 'grid-cell', [b], ([book]) => bookCard(book, showAll), i < EAGER_GRID_CARDS)).join('')}</div>`;
    observeChunks(el);
    return;
  }
  const INITIAL = 100;
  const CHUNK = 120;
  if (!canChunk(el) || books.length <= INITIAL) {
    el.innerHTML = `<div class="grid">${books.map(b => bookCard(b, showAll)).join('')}</div>`;
    return;
  }
  el.innerHTML = `<div class="grid">${books.slice(0, INITIAL).map(b => bookCard(b, showAll)).join('')}</div>`;
  const grid = el.firstElementChild;
  let offset = INITIAL;
  scheduleChunks(token, () => {
    const next = books.slice(offset, offset + CHUNK);
    if (!next.length) return false;
    grid.insertAdjacentHTML('beforeend', next.map(b => bookCard(b, showAll)).join(''));
    offset += next.length;
    onChunk?.();
    return offset < books.length;
  });
}

const COLS = [
  ['title', 'Title', b => b.title],
  ['edition', 'Edition', b => b.edition],
  ['type', 'Type', b => b.book_type],
  ['year', 'Year', b => b.display_year ?? ''],
  [
    null,
    'Release',
    b => `<span class="kind-chip">${esc(b.release_kind)}</span>${b.label ? ' ' + esc(b.label) : ''}`,
    true,
    b => `${b.release_kind ?? ''}${b.label ? ' ' + b.label : ''}`,
  ],
  ['code', 'Code', b => b.product_code || ''],
  ['module', 'Module', b => b.module || ''],
  ['level', 'Levels', b => formatLevels(b)],
  ['pages', 'Pages', b => b.page_count ?? ''],
  ['setting', 'Setting', b => b.setting || ''],
  [null, 'Owned', b => [b.own_hc && 'HC', b.own_pdf && (b.pdf_release_id ? 'PDF' : 'PDF (unlinked)')].filter(Boolean).join(' + ')],
];

function tableRow(b) {
  return `<tr data-work="${esc(b.work_id)}" data-release="${esc(b.id)}" tabindex="0">${COLS.map(([key, , fn, raw]) =>
    `<td class="${key === 'title' ? 'title' : ''}">${raw ? fn(b) : esc(fn(b))}</td>`).join('')}</tr>`;
}

// A zero-height row holding each column's longest values, so the columns keep one width
// while blocks of rows come and go. The title column wraps and takes whatever is left.
function sizerRow(books) {
  const cells = COLS.map(([key, , fn, raw, textFn]) => {
    if (key === 'title') return '<td></td>';
    const widest = new Map();
    for (const b of books) {
      const value = String(fn(b));
      if (value) widest.set(value, textFn ? String(textFn(b)).length : value.length);
    }
    const longest = [...widest].sort((a, b) => b[1] - a[1]).slice(0, 3);
    return `<td>${longest.map(([value]) => `<div>${raw ? value : esc(value)}</div>`).join('')}</td>`;
  });
  return `<tbody class="sizer" aria-hidden="true"><tr>${cells.join('')}</tr></tbody>`;
}

export function renderTable(el, books, { sort, desc, onChunk }) {
  const token = ++renderSeq;
  const INITIAL = 120;
  const CHUNK = 160;
  const head = `<thead><tr>${COLS.map(([key, label]) => `<th ${key ? `data-sort="${key}"` : ''}>${label}${key === sort ? (desc ? ' ↓' : ' ↑') : ''}</th>`).join('')}</tr></thead>`;
  if (canWindow(el)) {
    resetWindow(onChunk);
    let bodies = '';
    for (let i = 0; i < books.length; i += TABLE_CHUNK_ROWS) {
      const rows = books.slice(i, i + TABLE_CHUNK_ROWS);
      const spacer = (height = rows.length * TABLE_ROW_HEIGHT) =>
        `<tr class="chunk-spacer" aria-hidden="true"><td colspan="${COLS.length}" style="height:${height}px"></td></tr>`;
      bodies += chunkHTML('tbody', 'rows', rows, list => list.map(tableRow).join(''), i === 0, spacer);
    }
    el.innerHTML = `<div class="table-wrap"><table class="books">${head}${sizerRow(books)}${bodies}</table></div>`;
    // The table scrolls inside its own box, so that box is what chunks are measured against.
    observeChunks(el, el.firstElementChild);
    return;
  }
  if (!canChunk(el) || books.length <= INITIAL) {
    el.innerHTML = `<div class="table-wrap"><table class="books">${head}<tbody>${books.map(tableRow).join('')}</tbody></table></div>`;
    return;
  }
  el.innerHTML = `<div class="table-wrap"><table class="books">${head}<tbody>${books.slice(0, INITIAL).map(tableRow).join('')}</tbody></table></div>`;
  const tbody = el.querySelector('tbody');
  let offset = INITIAL;
  scheduleChunks(token, () => {
    const next = books.slice(offset, offset + CHUNK);
    if (!next.length) return false;
    tbody.insertAdjacentHTML('beforeend', next.map(tableRow).join(''));
    offset += next.length;
    onChunk?.();
    return offset < books.length;
  });
}
