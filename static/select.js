// Select mode: pick several books (click / shift-click) and change one property on all of them.
import { api } from './api.js';
import { displayedItems, esc } from './shelf.js';

let ctx = null;                 // { meta, toast, reload }
let on = false;
const picked = new Map();       // release id -> work id
let lastClicked = null;         // release id, for shift-click ranges

const $ = (s) => document.querySelector(s);
const items = () => [...document.querySelectorAll('#content [data-release]')];

export const isSelecting = () => on;

export function initSelect(context) {
  ctx = context;
  const bar = document.createElement('div');
  bar.id = 'bulk-bar';
  bar.className = 'bulk-bar';
  bar.hidden = true;
  bar.innerHTML = `
    <span class="bulk-count"></span>
    <button class="secondary" data-bulk="all">Select all shown</button>
    <button class="secondary" data-bulk="clear">Clear</button>
    <button class="primary" data-bulk="edit">Change a property…</button>
    <button class="secondary" data-bulk="done">Done</button>`;
  document.body.append(bar);
  bar.addEventListener('click', (e) => {
    const act = e.target.closest('[data-bulk]')?.dataset.bulk;
    if (act === 'all') { displayedItems().forEach(b => picked.set(b.id, b.work_id)); paint(); }
    if (act === 'clear') { picked.clear(); paint(); }
    if (act === 'edit') editDialog();
    if (act === 'done') setMode(false);
  });
  $('#select-mode').addEventListener('click', () => setMode(!on));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && on && !$('#form-dialog').open && $('#drawer').hidden) setMode(false);
  });
}

export function setMode(value) {
  on = value;
  if (!on) { picked.clear(); lastClicked = null; }
  document.body.classList.toggle('selecting', on);
  $('#select-mode').classList.toggle('active', on);
  $('#select-mode').textContent = on ? '✓ Selecting' : 'Select';
  $('#bulk-bar').hidden = !on;
  paint();
}

// Called for every click on a book while select mode is on.
export function clickItem(e, item) {
  const id = item.dataset.release;
  if (e.shiftKey && lastClicked) {
    // The range runs over every book in the view, including rows scrolled out of the DOM.
    const shown = displayedItems();
    const ids = shown.map(b => b.id);
    const [a, b] = [ids.indexOf(lastClicked), ids.indexOf(id)].sort((x, y) => x - y);
    if (a >= 0) {
      for (const book of shown.slice(a, b + 1)) picked.set(book.id, book.work_id);
    }
  } else if (picked.has(id)) {
    picked.delete(id);
  } else {
    picked.set(id, item.dataset.work);
  }
  lastClicked = id;
  paint();
}

// Re-apply the selected look after every render and whenever scrolling brings rows into the DOM.
export function paint() {
  items().forEach(el => el.classList.toggle('selected', on && picked.has(el.dataset.release)));
  const n = picked.size;
  const bar = $('#bulk-bar');
  bar.querySelector('.bulk-count').textContent = n
    ? `${n} selected` : 'Click books to select them (shift-click for a range)';
  bar.querySelector('[data-bulk="edit"]').disabled = !n;
  bar.querySelector('[data-bulk="clear"]').disabled = !n;
}

// ---------------------------------------------------------------- bulk edit dialog

const yesNo = '<select name="v"><option value="1">Yes</option><option value="0">No</option></select>';

async function editDialog() {
  const { meta } = ctx;
  let sets = [];
  try { sets = await api.boxsets(); } catch { /* picker stays empty */ }
  const opts = (list) => list.map(v => `<option>${esc(v)}</option>`).join('');
  const seriesDatalist = `<datalist id="bulk-series-list">${(meta.series || []).map(s => `<option value="${esc(s)}"></option>`).join('')}</datalist>`;
  const tagDatalist = `<datalist id="bulk-tag-list">${(meta.tags || []).map(t => `<option value="${esc(t)}"></option>`).join('')}</datalist>`;
  const FIELDS = {
    add_tag: ['Add tag', `<input name="v" list="bulk-tag-list" maxlength="40" placeholder="e.g. Wishlist, Current Campaign">${tagDatalist}`,
      f => ({ add_tag: f.v.value.trim() })],
    remove_tag: ['Remove tag', `<input name="v" list="bulk-tag-list" maxlength="40" placeholder="Tag to remove">${tagDatalist}`,
      f => ({ remove_tag: f.v.value.trim() })],
    edition: ['Edition', `<select name="v">${opts(meta.editions)}</select>`, f => ({ work: { edition: f.v.value.trim() } })],
    book_type: ['Book type', `<select name="v">${opts(meta.book_types)}</select>`, f => ({ work: { book_type: f.v.value.trim() } })],
    first_year: ['First published (year)', '<input name="v" type="number" min="1970" max="2100" placeholder="blank = clear">',
      f => ({ work: { first_year: f.v.value.trim() === '' ? null : Number(f.v.value.trim()) } })],
    setting: ['Setting', '<input name="v" placeholder="e.g. Forgotten Realms (blank = clear)">', f => ({ work: { setting: f.v.value.trim() || null } })],
    series: ['Series', `<input name="v" list="bulk-series-list" placeholder="e.g. Saltmarsh (blank = clear)">${seriesDatalist}`,
      f => ({ work: { series: f.v.value.trim() || null } })],
    levels: ['Levels (min – max)',
      '<div class="bulk-levels"><input name="lmin" type="number" min="0" max="50" placeholder="Min (blank = clear)"><span>–</span><input name="lmax" type="number" min="0" max="50" placeholder="Max (optional)"></div>',
      f => ({
        work: {
          level_min: f.lmin.value.trim() === '' ? null : Number(f.lmin.value.trim()),
          level_max: f.lmax.value.trim() === '' ? null : Number(f.lmax.value.trim()),
        },
      })],
    module: ['Module', '<input name="v" placeholder="e.g. B2 (blank = clear)">', f => ({ work: { module: f.v.value.trim() } })],
    parent_id: ['Part of box set', `<select name="v"><option value="">— Not part of a box set —</option>${
      sets.map(b => `<option value="${esc(b.id)}">${esc(b.title)} (${esc(b.edition)})</option>`).join('')}</select>`,
      f => ({ work: { parent_id: f.v.value.trim() || null } })],
    publisher: ['Publisher (of the selected release)', '<input name="v" placeholder="e.g. Kobold Press">', f => ({ release: { publisher: f.v.value.trim() || null } })],
    owned_physical: ['Own print copy (selected release)', yesNo, f => ({ release: { owned_physical: f.v.value.trim() === '1' } })],
    owned_pdf: ['Own PDF (selected release)', yesNo, f => ({ release: { owned_pdf: f.v.value.trim() === '1' } })],
  };
  const releaseIds = [...picked.keys()];
  const workIds = [...new Set(picked.values())];
  const dlg = $('#form-dialog');
  dlg.innerHTML = `<form method="dialog" class="bulk-form">
      <h2>Change ${workIds.length} book${workIds.length === 1 ? '' : 's'}</h2>
      <div class="form-grid">
        <label class="full">Property<select name="field">${
          Object.entries(FIELDS).map(([k, [label]]) => `<option value="${k}">${esc(label)}</option>`).join('')}</select></label>
        <label class="full">New value<span class="bulk-value"></span></label>
      </div>
      <div class="form-error" hidden></div>
      <div class="form-actions">
        <button type="button" class="secondary" data-cancel>Cancel</button>
        <button type="submit" class="primary">Apply to ${workIds.length}</button>
      </div>
    </form>`;
  const form = dlg.querySelector('form');
  const showValue = () => { form.querySelector('.bulk-value').innerHTML = FIELDS[form.field.value][1]; };
  form.field.addEventListener('change', showValue);
  showValue();
  dlg.querySelector('[data-cancel]').onclick = () => dlg.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const [label, , build] = FIELDS[form.field.value];
    const change = build(form);
    try {
      await api.bulk({ work_ids: workIds, release_ids: releaseIds, ...change });
      dlg.close();
      ctx.toast(`${label.replace(/ \(.*\)$/, '')} updated on ${workIds.length} book${workIds.length === 1 ? '' : 's'}`);
      ctx.reload();
    } catch (err) {
      const box = form.querySelector('.form-error');
      box.textContent = err.message;
      box.hidden = false;
    }
  };
  dlg.showModal();
}
