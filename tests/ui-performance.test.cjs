const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { Script } = require('node:vm');

const source = readFileSync(join(__dirname, '../static/app.js'), 'utf8');
const coverSource = source.slice(
  source.indexOf('// ---------------------------------------------------------------- cover size'),
  source.indexOf('// ---------------------------------------------------------------- data + render'),
);
const pollingSource = source.slice(
  source.indexOf('function bindPdfSearch()'),
  source.indexOf('// ---------------------------------------------------------------- cover size'),
);
const flush = () => new Promise(resolve => setImmediate(resolve));

test('collection summary omits the linked PDF count when filtering by PDF presence', () => {
  const render = new Script(source.slice(source.indexOf('function render()'), source.indexOf('function update(')) + '\nrender;');
  for (const [filters, books, expected] of [
    [{ pdf: true }, [{ has_pdf: true }, { has_pdf: true }], '2 books match your filters'],
    [{ no_pdf: true, all: true }, [{ has_pdf: false }], '1 release matches your filters'],
    [{ owned: true }, [{ has_pdf: true }, { has_pdf: false }], '2 books match your filters · 1 with a linked PDF'],
  ]) {
    const summary = {};
    render.runInNewContext({
      $: selector => selector === '#summary' ? summary : {},
      state: { ...filters, view: 'grid' },
      DEFAULTS: {},
      books,
      meta: {},
      collapsed: new Set(),
      renderGrid() {},
      paint() {},
    })();
    assert.equal(summary.textContent, expected);
  }
});

test('companion shelves render separately after RPG editions and before Other with independent collapse state', () => {
  const shelfSource = readFileSync(join(__dirname, '../static/shelf.js'), 'utf8')
    .replace(/^export \{ esc \};$/m, '').replace(/^export /gm, '');
  const { renderShelves } = new Script(shelfSource + '\n({ renderShelves });').runInNewContext({
    getComputedStyle: () => ({ getPropertyValue: () => '128' }),
    document: { documentElement: {} },
  });
  const element = { clientWidth: 1000, innerHTML: '' };
  const editions = ['AD&D 1e', '5e (2024)', 'D&D Companions', 'Other'];
  renderShelves(element, editions.map((edition, index) => ({
    edition, title: edition === 'Other' ? 'Personal third-party guide' : 'Official companion',
    id: `release-${index}`, work_id: `work-${index}`, release_kind: 'Original', book_type: 'Other',
  })), { editions, showAll: false, grouped: true, collapsed: new Set(['D&D Companions']) });
  const position = edition => element.innerHTML.indexOf(`data-edition="${edition}"`);
  assert.ok(position('5e (2024)') < position('AD&amp;D 1e'));
  assert.ok(position('AD&amp;D 1e') < position('D&amp;D Companions'));
  assert.ok(position('D&amp;D Companions') < position('Other'));
  assert.match(element.innerHTML, /class="shelf collapsed" data-edition="D&amp;D Companions"/);
  assert.match(element.innerHTML, /data-edition="D&amp;D Companions"[\s\S]*?<div class="shelf-rows"><\/div>/);
  assert.match(element.innerHTML, /class="shelf " data-edition="Other"/);
  assert.match(element.innerHTML, /Personal third-party guide/);
});

test('rapid cover-size changes render once per frame only when shelf columns change', () => {
  const frames = new Map();
  const sizes = new Map();
  const slider = {};
  let renders = 0;
  let perRow = 4;
  const state = { view: 'shelf' };
  const setCoverSize = new Script(coverSource + '\nsetCoverSize;').runInNewContext({
    document: { documentElement: { style: { setProperty: (key, value) => sizes.set(key, value) } } },
    $: () => slider,
    localStorage: { setItem() {} },
    books: [{}],
    state,
    booksPerRow: () => perRow,
    render: () => { renders += 1; },
    requestAnimationFrame: callback => {
      frames.set(frames.size + 1, callback);
      return frames.size;
    },
  });
  for (const size of [180, 220, 260]) setCoverSize(size);
  assert.equal(renders, 0);
  assert.equal(frames.size, 1);
  assert.equal(sizes.get('--cover-w'), '260px');
  assert.equal(slider.value, 260);
  frames.values().next().value();
  assert.equal(renders, 1);

  // Same column count skips re-rendering; grid view never schedules a re-render.
  frames.clear();
  setCoverSize(270);
  frames.values().next().value();
  assert.equal(renders, 1);

  frames.clear();
  state.view = 'grid';
  setCoverSize(200);
  assert.equal(frames.size, 0);
});

function polling(status) {
  const timers = new Map();
  const elements = new Map();
  const listeners = new Map();
  const searches = [];
  let nextTimer = 0;
  let requests = 0;
  let getStatus = () => Promise.resolve(status);
  const document = {
    hidden: false,
    body: { classList: { toggle() {} } },
    addEventListener: (name, handler) => listeners.set(name, handler),
  };
  const $ = selector => {
    if (!elements.has(selector)) {
      elements.set(selector, {
        open: false,
        classList: { remove() {}, toggle() {} },
        setAttribute() {},
        replaceChildren() {},
        addEventListener(name, handler) { listeners.set(`${selector}:${name}`, handler); },
      });
    }
    return elements.get(selector);
  };
  const schedule = (callback, delay) => {
    const id = ++nextTimer;
    timers.set(id, { callback, delay });
    return id;
  };
  const app = new Script(`
    let state = { page: 'pdf-search' };
    let meta = { can_edit: true, editions: ['Basic'] };
    ${source.slice(source.indexOf('const PDF_SEARCH_PAGE_SIZE'), source.indexOf('try { collapsed'))}
    ${pollingSource}
    ({ bindPdfSearch, setActivePage, refreshPdfIndexStatus });
  `).runInNewContext({
    $, document, URLSearchParams,
    $$: () => [{ dataset: { edition: 'Basic' } }],
    writeHash() {},
    esc: value => value,
    api: {
      pdfIndexStatus: () => { requests += 1; return getStatus(); },
      searchPdfText: params => new Promise(resolve => searches.push({ params, resolve })),
    },
    setTimeout: schedule,
    setInterval: schedule,
    clearTimeout: id => timers.delete(id),
    clearInterval: id => timers.delete(id),
  });
  return {
    ...app, timers, document, listeners, elements, searches,
    requests: () => requests,
    setResponse: handler => { getStatus = handler; },
  };
}

const idleStatus = {
  linked: 1, done: 1, queued: 0, processing: 0, not_indexed: 0, error: 0,
  ocr_books: 0, ocr_pages: 0, ocr_unrecorded: 0, failures: [],
  worker_online: true, paused: false,
};

test('live PDF search coalesces typing, submits on Enter, and ignores results after clearing', async () => {
  const app = polling(idleStatus);
  app.bindPdfSearch();
  const input = app.elements.get('#pdf-search-query');
  app.elements.get('#pdf-search-match').value = 'all';
  const type = value => {
    input.value = value;
    app.listeners.get('#pdf-search-query:input')({ isComposing: false });
  };
  type('rak');
  type('rakshasa');
  assert.equal(app.timers.size, 1);
  assert.equal(app.searches.length, 0);
  const [id, timer] = [...app.timers][0];
  app.timers.delete(id);
  const first = timer.callback();
  assert.equal(app.searches[0].params.get('q'), 'rakshasa');

  type('dragon');
  app.listeners.get('#pdf-search-form:submit')({ preventDefault() {} });
  assert.equal(app.timers.size, 0);
  assert.equal(app.searches[1].params.get('q'), 'dragon');
  type('  ');
  assert.equal(app.timers.size, 0);
  assert.equal(app.elements.get('#pdf-search-output').hidden, true);
  app.searches[0].resolve({ total: 0, results: [] });
  app.searches[1].resolve({ total: 0, results: [] });
  await first;
  await flush();
  assert.equal(app.elements.get('#pdf-search-summary').textContent, '');
});

test('PDF status polling slows down when idle and waits for each response', async () => {
  const app = polling({ ...idleStatus, done: 0, queued: 1 });
  app.setActivePage('pdf-search');
  await flush();
  assert.equal(app.timers.size, 1);
  const [id, activeTimer] = [...app.timers][0];
  app.timers.delete(id);
  app.setResponse(() => Promise.resolve(idleStatus));
  await activeTimer.callback();
  assert.equal(app.timers.size, 1);
  const idleTimer = [...app.timers.values()][0];
  assert.ok(activeTimer.delay <= 2500);
  assert.ok(idleTimer.delay >= 10000);
});

test('hidden tabs stop polling and resume immediately when visible', async () => {
  const app = polling(idleStatus);
  app.bindPdfSearch();
  app.setActivePage('pdf-search');
  await flush();
  app.document.hidden = true;
  app.listeners.get('visibilitychange')();
  assert.equal(app.timers.size, 0);
  const requests = app.requests();
  await app.refreshPdfIndexStatus();
  assert.equal(app.requests(), requests);
  app.document.hidden = false;
  app.listeners.get('visibilitychange')();
  await flush();
  assert.equal(app.requests(), requests + 1);
  assert.equal(app.timers.size, 1);
  app.setActivePage('collection');
  assert.equal(app.timers.size, 0);
  app.listeners.get('visibilitychange')();
  await flush();
  assert.equal(app.requests(), requests + 1);
});

test('slow PDF status requests do not overlap or accumulate timers', async () => {
  const app = polling(idleStatus);
  let finish;
  const pending = new Promise(resolve => { finish = resolve; });
  app.setResponse(() => pending);
  const first = app.refreshPdfIndexStatus();
  app.refreshPdfIndexStatus();
  assert.equal(app.requests(), 1);
  assert.equal(app.timers.size, 0);
  finish(idleStatus);
  await first;
  assert.equal(app.timers.size, 1);
  const timer = [...app.timers.values()][0];
  assert.equal(timer.delay, 0);
});

test('paused and offline queues use the slower polling interval', async () => {
  for (const change of [{ paused: true }, { worker_online: false }]) {
    const app = polling({ ...idleStatus, done: 0, queued: 1, ...change });
    await app.refreshPdfIndexStatus();
    assert.equal(app.timers.size, 1);
    assert.ok([...app.timers.values()][0].delay >= 10000);
  }
});

test('status failures remain visible and recover on the next poll', async () => {
  const app = polling(idleStatus);
  app.setResponse(() => Promise.reject(new Error('Server unavailable')));
  await app.refreshPdfIndexStatus();
  assert.match(app.elements.get('#pdf-index-status').textContent, /Server unavailable/);
  const [id, timer] = [...app.timers][0];
  app.timers.delete(id);
  app.setResponse(() => Promise.resolve({ ...idleStatus, done: 0, queued: 1 }));
  await timer.callback();
  assert.equal(app.requests(), 2);
  assert.equal(app.timers.size, 1);
  assert.ok([...app.timers.values()][0].delay <= 2500);
});

test('index progress, current PDF, OCR totals and failures are reported separately', async () => {
  const app = polling({
    ...idleStatus, linked: 12, done: 8, queued: 2, processing: 1, error: 1,
    ocr_books: 6, ocr_pages: 42, ocr_unrecorded: 1,
    current: { title: 'Sample bestiary', indexed_pages: 12, page_count: 20, ocr_pages: 3 },
    failures: [{ title: 'Sample adventure', error: 'PDF not found', release_id: 'failed' }],
  });
  await app.refreshPdfIndexStatus();
  const element = id => app.elements.get(`#pdf-index-${id}`);
  assert.equal(element('status').textContent, '8 of 12 linked PDFs indexed');
  assert.equal(element('progress').value, 8);
  assert.equal(element('progress').max, 12);
  assert.equal(element('current-title').textContent, 'Sample bestiary');
  assert.match(element('current-pages').textContent, /12 of 20 pages.*3 OCRed/);
  assert.match(element('metrics').innerHTML, /<li>2 queued<\/li>.*<li>OCR: 6 PDFs, 42 pages<\/li>/);
  assert.equal(element('issues').hidden, false);
  assert.equal(element('issues-label').textContent, 'Indexing failures (1)');
  assert.match(element('failures').innerHTML, /data-retry-pdf="failed"/);

  app.setResponse(() => Promise.resolve(idleStatus));
  await app.refreshPdfIndexStatus();
  assert.equal(element('current').hidden, true);
  assert.equal(element('issues').hidden, true);
});

test('progressive grid rendering chunks large catalogs and cancels stale renders', () => {
  const shelfSource = readFileSync(join(__dirname, '../static/shelf.js'), 'utf8')
    .replace(/^export \{ esc \};$/m, '').replace(/^export /gm, '');
  const frames = [];
  const { renderGrid } = new Script(shelfSource + '\n({ renderGrid });').runInNewContext({
    getComputedStyle: () => ({ getPropertyValue: () => '128' }),
    document: { documentElement: {} },
    requestAnimationFrame: cb => frames.push(cb),
  });
  let appended = 0;
  let chunkCalls = 0;
  const gridEl = { insertAdjacentHTML: (_pos, html) => { appended += (html.match(/class="book"/g) || []).length; } };
  const host = { innerHTML: '', firstElementChild: gridEl, insertAdjacentHTML() {} };
  const many = Array.from({ length: 250 }, (_, i) => ({
    id: `r-${i}`, work_id: `w-${i}`, title: `Book ${i}`, edition: '5e (2014)',
    book_type: 'Sourcebook', release_kind: 'Original',
  }));
  renderGrid(host, many, { showAll: false, onChunk: () => { chunkCalls++; } });
  assert.equal((host.innerHTML.match(/class="book"/g) || []).length, 100);
  assert.equal(frames.length, 1);
  // Start a new render before the first chunk runs; the stale frame must be ignored.
  const staleFrame = frames.shift();
  renderGrid(host, many.slice(0, 50), { showAll: false, onChunk: () => { chunkCalls++; } });
  staleFrame();
  assert.equal(appended, 0);
  assert.equal(chunkCalls, 0);
});

test('native window.confirm() is replaced by confirmDialog in app.js and detail.js', () => {
  const detailSource = readFileSync(join(__dirname, '../static/detail.js'), 'utf8');
  assert.doesNotMatch(source, /\bconfirm\s*\(/);
  assert.doesNotMatch(detailSource, /\bconfirm\s*\(/);
});

test('collectorFields in book and release forms follow Own print copy state', async () => {
  const detailSource = readFileSync(join(__dirname, '../static/detail.js'), 'utf8');
  const start = detailSource.indexOf('const CONDITION_PRESETS =');
  const end = detailSource.indexOf('// Multi-select picker:');
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const options = (list, sel) => list.map(v => `<option ${v === sel ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const ctx = { meta: { release_kinds: ['Original', 'Reprint'] } };

  const collectorInputs = ['copy_condition', 'price_paid', 'acquired_from', 'acquired_date'].map(name => ({
    name: `first_release_${name}`,
    value: name === 'price_paid' ? '$30' : '',
    disabled: false,
  }));
  const group = {
    hidden: false,
    dataset: { collectorGroup: 'first_release_owned_physical' },
    querySelectorAll: () => collectorInputs,
  };
  let onToggle = null;
  const checkbox = {
    name: 'first_release_owned_physical',
    checked: false,
    addEventListener: (ev, cb) => { if (ev === 'change') onToggle = cb; },
  };
  const form = {
    onsubmit: null,
    querySelector: sel => (sel.includes('first_release_owned_physical') ? checkbox : { focus() {}, hidden: true }),
    querySelectorAll: sel => (sel === '[data-collector-group]' ? [group] : sel === 'input[type=checkbox]' ? [checkbox] : []),
  };
  const dlg = {
    innerHTML: '',
    querySelector: sel => (sel === 'form' ? form : { onclick: null }),
    showModal() {},
    close() {},
  };
  function FakeFormData() {
    const entries = [];
    for (const input of collectorInputs) {
      if (!input.disabled) entries.push([input.name, input.value]);
    }
    return entries[Symbol.iterator]();
  }

  const { collectorFields, showForm } = new Script(
    detailSource.slice(start, end) + '\n({ collectorFields, showForm });',
  ).runInNewContext({
    esc,
    options,
    ctx,
    FormData: FakeFormData,
    document: { getElementById: () => dlg },
  });

  // Unowned release renders hidden & disabled collector fields; owned release renders visible & enabled.
  const unownedHtml = collectorFields({ owned_physical: 0, price_paid: '$30' }, 'first_release_');
  assert.match(unownedHtml, /data-collector-group="first_release_owned_physical" hidden/);
  assert.match(unownedHtml, /name="first_release_price_paid" value="\$30"[^>]*disabled/);

  const ownedHtml = collectorFields({ owned_physical: 1, copy_condition: 'Fine', price_paid: '$30' }, 'first_release_');
  assert.doesNotMatch(ownedHtml, /data-collector-group="first_release_owned_physical" hidden/);
  assert.doesNotMatch(ownedHtml, /name="first_release_price_paid"[^>]*disabled/);

  // Toggling the checkbox in showForm toggles visibility/disabled and controls submitted payload.
  const submitted = [];
  showForm('Edit book', unownedHtml, async (data) => { submitted.push(data); });
  assert.equal(group.hidden, true);
  assert.ok(collectorInputs.every(i => i.disabled));
  await form.onsubmit({ preventDefault() {} });
  assert.equal(submitted[0].first_release_owned_physical, false);
  assert.equal('first_release_price_paid' in submitted[0], false);

  checkbox.checked = true;
  onToggle();
  assert.equal(group.hidden, false);
  assert.ok(collectorInputs.every(i => !i.disabled));
  await form.onsubmit({ preventDefault() {} });
  assert.equal(submitted[1].first_release_owned_physical, true);
  assert.equal(submitted[1].first_release_price_paid, '$30');
  assert.equal(submitted[1].first_release_copy_condition, null);
});


test('windowed shelves keep only the rows near the viewport in the DOM', () => {
  const shelfSource = readFileSync(join(__dirname, '../static/shelf.js'), 'utf8')
    .replace(/^export \{ esc \};$/m, '').replace(/^export /gm, '');
  const observed = [];
  let notify = null;
  const document = { documentElement: {}, activeElement: null };
  const { renderShelves } = new Script(shelfSource + '\n({ renderShelves });').runInNewContext({
    getComputedStyle: () => ({ getPropertyValue: () => '128' }),
    document,
    IntersectionObserver: class {
      constructor(callback) { notify = callback; }
      observe(el) { observed.push(el); }
      disconnect() { observed.length = 0; }
    },
  });
  // A stand-in for one placeholder element, as the page would find it by its data-chunk id.
  const placeholder = (id) => {
    const properties = new Map();
    return {
      dataset: { chunk: id }, isConnected: true, innerHTML: '', offsetHeight: 0, properties,
      contains: () => false,
      style: { setProperty: (k, v) => properties.set(k, v), removeProperty: k => properties.delete(k) },
    };
  };
  const host = {
    clientWidth: 1000, innerHTML: '',
    querySelectorAll: () => [...host.innerHTML.matchAll(/data-chunk="(\d+)"/g)].map(m => placeholder(m[1])),
  };
  const books = Array.from({ length: 300 }, (_, i) => ({
    id: `r-${i}`, work_id: `w-${i}`, title: `Book ${i}`, edition: i < 200 ? '5e (2014)' : 'AD&D 1e',
    book_type: 'Sourcebook', release_kind: 'Original',
  }));
  let mounts = 0;
  renderShelves(host, books, {
    editions: ['AD&D 1e', '5e (2014)'], showAll: false, grouped: true,
    collapsed: new Set(['AD&D 1e']), onChunk: () => { mounts++; },
  });
  // (1000 - 28 + 14) / (128 + 14) = 6 covers per shelf row.
  const cards = html => (html.match(/class="book"/g) || []).length;
  assert.equal(observed.length, Math.ceil(200 / 6));   // the collapsed shelf has no rows at all
  assert.equal(cards(host.innerHTML), 4 * 6);          // only the first rows are filled up front

  const far = observed[20];
  notify([{ target: far, isIntersecting: true }]);
  assert.equal(cards(far.innerHTML), 6);
  assert.match(far.innerHTML, /data-release="r-120"/);
  assert.equal(mounts, 1);
  notify([{ target: far, isIntersecting: true }]);      // already there: nothing to do
  assert.equal(mounts, 1);

  // Scrolled away again: emptied, but it keeps the height it had beyond the CSS estimate.
  Object.defineProperty(far, 'offsetHeight', { get: () => (far.innerHTML ? 362 : 320) });
  notify([{ target: far, isIntersecting: false }]);
  assert.equal(far.innerHTML, '');
  assert.equal(far.dataset.mounted, undefined);
  assert.equal(far.properties.get('--chunk-extra'), '42px');

  // The row holding keyboard focus stays, so focus isn't dropped while scrolling.
  const focused = observed[21];
  notify([{ target: focused, isIntersecting: true }]);
  focused.contains = () => true;
  notify([{ target: focused, isIntersecting: false }]);
  assert.equal(cards(focused.innerHTML), 6);
});

test('price and date are composed from structured inputs without losing older free text', () => {
  const detailSource = readFileSync(join(__dirname, '../static/detail.js'), 'utf8');
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const stored = new Map();
  const { moneyField, dateField, syncComposed } = new Script(
    detailSource.slice(detailSource.indexOf('const CONDITION_PRESETS ='), detailSource.indexOf('function showForm('))
      + '\n({ moneyField, dateField, syncComposed });',
  ).runInNewContext({ esc, localStorage: { getItem: k => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v) } });

  // Values the stats can total are split into their parts.
  const parsed = moneyField('price_paid', 'CA$1,250.50');
  assert.match(parsed, /<option selected>CA\$<\/option>/);
  assert.match(parsed, /data-part="amount"[^>]*value="1250.50"/);
  assert.doesNotMatch(parsed, /compose-note/);
  assert.match(moneyField('price_paid', '25 EUR'), /<option selected>EUR<\/option>/);
  const month = dateField('acquired_date', '2026-05');
  assert.match(month, /data-part="year"[^>]*value="2026"/);
  assert.match(month, /<option value="05" selected>May<\/option>/);

  // Older free text is kept in the saved value and explained, not silently dropped.
  const legacy = moneyField('price_paid', '$25 + shipping');
  assert.match(legacy, /name="price_paid" value="\$25 \+ shipping"/);
  assert.match(legacy, /compose-note/);
  assert.match(dateField('acquired_date', 'Gen Con 2019'), /name="acquired_date" value="Gen Con 2019"[\s\S]*compose-note/);

  const group = (kind, parts, saved) => {
    const hidden = { value: saved };
    let note = { removed: false, remove() { this.removed = true; } };
    const el = {
      dataset: { compose: kind }, hidden, note,
      querySelector: sel => sel === '[data-composed]' ? hidden
        : sel === '.compose-note' ? note
          : { value: parts[sel.match(/data-part="(\w+)"/)[1]] },
    };
    return { el, part: name => ({ dataset: { part: name }, closest: () => el }) };
  };
  const money = group('money', { currency: '€', amount: '' }, '$25 + shipping');
  syncComposed(money.part('currency'));               // only the currency changed
  assert.equal(money.el.hidden.value, '$25 + shipping');
  assert.equal(money.el.note.removed, false);
  const priced = group('money', { currency: '€', amount: '30.5' }, '$25 + shipping');
  syncComposed(priced.part('amount'));
  assert.equal(priced.el.hidden.value, '€30.5');
  assert.equal(priced.el.note.removed, true);
  assert.equal(stored.get('collectorCurrency'), '€');   // offered first next time
  const coded = group('money', { currency: 'USD', amount: '25' }, '');
  syncComposed(coded.part('amount'));
  assert.equal(coded.el.hidden.value, 'USD 25');
  const cleared = group('money', { currency: '$', amount: '' }, '$40');
  syncComposed(cleared.part('amount'));                // emptying the amount clears the price
  assert.equal(cleared.el.hidden.value, '');

  const yearOnly = group('date', { year: '2024', month: '' }, 'May 2024');
  syncComposed(yearOnly.part('year'));
  assert.equal(yearOnly.el.hidden.value, '2024');
  const yearMonth = group('date', { year: '2024', month: '05' }, '');
  syncComposed(yearMonth.part('month'));
  assert.equal(yearMonth.el.hidden.value, '2024-05');
});
