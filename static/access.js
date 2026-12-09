// Admin UI for managing Access Groups (book/category scoping) and Users.
import { api } from './api.js';
import { confirmDialog } from './dialog.js';
import { esc } from './shelf.js';

let _meta = null;
let _toast = () => {};
let _data = null;
let _activeTab = 'groups';
let _editingGroup = null; // null = list view, object = create/edit form state

export function initAccess({ meta, toast }) {
  _meta = meta;
  _toast = toast;
}

export async function openAccessDialog() {
  const dlg = document.getElementById('access-dialog');
  if (!dlg) return;
  _editingGroup = null;
  dlg.innerHTML = `<div class="help-dialog-head">
    <h2 id="access-title">Access &amp; Users</h2>
    <button class="icon-btn" type="button" data-close-access aria-label="Close" title="Close">×</button>
  </div><p class="rmeta">Loading access settings…</p>`;
  dlg.querySelector('[data-close-access]').onclick = () => dlg.close();
  if (!dlg.open) dlg.showModal();
  await refreshAndRender();
}

async function refreshAndRender() {
  const dlg = document.getElementById('access-dialog');
  try {
    _data = await api.adminAccess();
  } catch (e) {
    _toast(e.message, true);
    dlg.close();
    return;
  }
  renderDialog();
}

function emptyGroupDraft() {
  return {
    id: null,
    name: '',
    description: '',
    oidc_group: '',
    is_guest_default: false,
    role: 'reader',
    can_read_pdfs: true,
    allow_all_works: false,
    editions: [],
    book_types: [],
    settings: [],
    series: [],
    tags: [],
    include_works: [],
    exclude_works: [],
  };
}

function renderStatusBanner(d) {
  const parts = [];
  if (d.oidc_enabled) {
    parts.push(`OIDC enabled (${esc(d.oidc_provider_name)})`);
    parts.push(`Anonymous visitors: <strong>${d.anonymous_access === 'readonly' ? 'read-only' : 'login required'}</strong>`);
    parts.push(`New signed-in users: <strong>${d.default_user_access === 'readonly' ? 'full read-only' : 'pending approval'}</strong>`);
  } else {
    parts.push('OIDC is not configured (set <code>DND_TRACKER_OIDC_ISSUER</code> &amp; <code>DND_TRACKER_OIDC_CLIENT_ID</code> to enable Pocket ID / OIDC login).');
  }
  if (d.env_admins?.length) {
    parts.push(`Env admins: <code>${esc(d.env_admins.join(', '))}</code>`);
  }
  return `<div class="access-banner">${parts.join(' · ')}</div>`;
}

function summarizeGroupRules(g) {
  if (g.role === 'admin') return 'Full collection &amp; edit access';
  const bits = [];
  if (g.allow_all_works) {
    bits.push('All books');
  } else {
    if (g.editions.length) bits.push(`Editions: ${g.editions.join(', ')}`);
    if (g.book_types.length) bits.push(`Types: ${g.book_types.join(', ')}`);
    if (g.settings.length) bits.push(`Settings: ${g.settings.join(', ')}`);
    if (g.series.length) bits.push(`Series: ${g.series.join(', ')}`);
    if (g.tags.length) bits.push(`Tags: ${g.tags.join(', ')}`);
  }
  if (g.include_works?.length) bits.push(`+${g.include_works.length} included`);
  if (g.exclude_works?.length) bits.push(`−${g.exclude_works.length} excluded`);
  return bits.length ? esc(bits.join(' · ')) : '<em>No books matched yet</em>';
}

function renderGroupsTab() {
  if (_editingGroup) return renderGroupForm(_editingGroup);
  const groups = _data.groups || [];
  const cards = groups.length
    ? groups.map((g) => `<div class="access-card">
        <div class="access-card-head">
          <div>
            <strong>${esc(g.name)}</strong>
            <span class="access-pill ${g.role === 'admin' ? 'pill-admin' : ''}">${g.role === 'admin' ? 'Admin' : 'Reader'}</span>
            ${g.role === 'reader' ? `<span class="access-pill">${g.can_read_pdfs ? 'PDFs allowed' : 'Catalog only'}</span>` : ''}
            ${g.is_guest_default ? '<span class="access-pill pill-guest">Anonymous guest default</span>' : ''}
            ${g.oidc_group ? `<span class="access-pill">OIDC group: ${esc(g.oidc_group)}</span>` : ''}
          </div>
          <div class="access-card-actions">
            <button type="button" class="secondary" data-edit-group="${esc(g.id)}">Edit</button>
            <button type="button" class="secondary danger-btn" data-delete-group="${esc(g.id)}">Delete</button>
          </div>
        </div>
        ${g.description ? `<p class="rmeta">${esc(g.description)}</p>` : ''}
        <p class="access-rule-summary">${summarizeGroupRules(g)}</p>
      </div>`).join('')
    : '<p class="rmeta">No access groups yet. Create a group to limit readers to specific editions, book types, tags, or individual books.</p>';

  return `
    <div class="access-toolbar">
      <p class="rmeta">Within a group, different category filters combine with <strong>AND</strong> (e.g. 5e AND Core Rulebook/Supplement). Users in multiple groups see the union of all their groups.</p>
      <button type="button" class="primary" id="access-new-group">+ New group</button>
    </div>
    <div class="access-list">${cards}</div>
  `;
}

function renderCheckboxGrid(field, label, options, selected) {
  if (!options || !options.length) return '';
  const set = new Set(selected || []);
  return `<fieldset class="access-rule-box">
    <legend>${esc(label)}</legend>
    <div class="access-check-grid">
      ${options.map((opt) => `<label class="check">
        <input type="checkbox" data-rule-field="${esc(field)}" value="${esc(opt)}"${set.has(opt) ? ' checked' : ''}>
        <span>${esc(opt)}</span>
      </label>`).join('')}
    </div>
  </fieldset>`;
}

function renderOverrideChips(kind, works) {
  if (!works || !works.length) return `<span class="rmeta">None</span>`;
  return works.map((w) => `<span class="access-chip">
    ${esc(w.title)} <small>(${esc(w.edition)})</small>
    <button type="button" class="chip-x" data-remove-override="${kind}" data-work-id="${esc(w.id)}" aria-label="Remove">×</button>
  </span>`).join('');
}

function renderGroupForm(g) {
  const isReader = g.role !== 'admin';
  return `<form id="access-group-form" class="access-form">
    <h3>${g.id ? `Edit group: ${esc(g.name)}` : 'New access group'}</h3>
    <div class="access-form-row">
      <label>Group name
        <input type="text" name="name" value="${esc(g.name)}" maxlength="80" required placeholder="e.g. 5e Players">
      </label>
      <label>Role
        <select name="role">
          <option value="reader"${g.role === 'reader' ? ' selected' : ''}>Reader (view only)</option>
          <option value="admin"${g.role === 'admin' ? ' selected' : ''}>Admin (full edit)</option>
        </select>
      </label>
    </div>
    <div class="access-form-row">
      <label>Description (optional)
        <input type="text" name="description" value="${esc(g.description || '')}" maxlength="300" placeholder="Who this group is for">
      </label>
      <label>OIDC / Pocket ID group name (optional)
        <input type="text" name="oidc_group" value="${esc(g.oidc_group || '')}" maxlength="120" placeholder="e.g. dnd-5e-players">
      </label>
    </div>
    ${isReader ? `
      <div class="access-checks-inline">
        <label class="check"><input type="checkbox" name="can_read_pdfs"${g.can_read_pdfs ? ' checked' : ''}> Allow opening &amp; searching PDFs</label>
        <label class="check"><input type="checkbox" name="is_guest_default"${g.is_guest_default ? ' checked' : ''}> Apply to anonymous guests (in read-only mode)</label>
        <label class="check"><input type="checkbox" name="allow_all_works"${g.allow_all_works ? ' checked' : ''}> Allow all books (before explicit exclusions)</label>
      </div>
      ${!g.allow_all_works ? `<div class="access-rules-grid">
        ${renderCheckboxGrid('editions', 'Editions', _meta?.editions || [], g.editions)}
        ${renderCheckboxGrid('book_types', 'Book types', _meta?.book_types || [], g.book_types)}
        ${renderCheckboxGrid('tags', 'Tags', _meta?.tags || [], g.tags)}
        ${renderCheckboxGrid('settings', 'Settings', _meta?.settings || [], g.settings)}
        ${renderCheckboxGrid('series', 'Series', _meta?.series || [], g.series)}
      </div>` : ''}
      <fieldset class="access-rule-box">
        <legend>Explicit book overrides</legend>
        <div class="access-override-search">
          <input type="search" id="access-work-search" placeholder="Search books by title to include or exclude…">
          <div id="access-work-results" class="access-work-results" hidden></div>
        </div>
        <div class="access-override-row">
          <div><strong>Always include:</strong> <div class="access-chip-list" id="access-include-chips">${renderOverrideChips('include', g.include_works)}</div></div>
          <div><strong>Always exclude:</strong> <div class="access-chip-list" id="access-exclude-chips">${renderOverrideChips('exclude', g.exclude_works)}</div></div>
        </div>
      </fieldset>
    ` : '<p class="rmeta">Admin groups grant full access to all books, PDFs, and editing tools.</p>'}
    <div class="form-actions">
      <button type="button" class="secondary" id="access-cancel-group">Cancel</button>
      <button type="submit" class="primary">${g.id ? 'Save group' : 'Create group'}</button>
    </div>
  </form>`;
}

function renderUsersTab() {
  const users = _data.users || [];
  const groups = _data.groups || [];
  if (!users.length) {
    return '<p class="rmeta">No users have signed in via OIDC yet. Once someone signs in with Pocket ID, they will appear here so you can assign their role and access groups.</p>';
  }
  return `<div class="access-list">${users.map((u) => {
    const assigned = new Set(u.group_ids || []);
    const label = u.display_name || u.username || u.email || u.id;
    const sub = [u.username, u.email].filter((v) => v && v !== label).join(' · ');
    return `<div class="access-card" data-user-card="${esc(u.id)}">
      <div class="access-card-head">
        <div>
          <strong>${esc(label)}</strong>
          ${sub ? `<span class="rmeta"> (${esc(sub)})</span>` : ''}
          ${u.env_admin ? '<span class="access-pill pill-admin">Env admin</span>' : ''}
          <span class="access-pill">${esc(u.auth_source)}</span>
          ${u.active_sessions ? `<span class="access-pill">${u.active_sessions} active session${u.active_sessions === 1 ? '' : 's'}</span>` : ''}
        </div>
        <div class="access-card-actions">
          <button type="button" class="secondary" data-revoke-user="${esc(u.id)}">Sign out</button>
          <button type="button" class="secondary danger-btn" data-delete-user="${esc(u.id)}">Delete</button>
        </div>
      </div>
      ${u.oidc_groups?.length ? `<p class="rmeta">OIDC groups: ${u.oidc_groups.map((g) => `<code>${esc(g)}</code>`).join(' ')}</p>` : ''}
      <div class="access-user-controls">
        <label>Role
          <select data-user-role="${esc(u.id)}">
            <option value="reader"${u.role === 'reader' ? ' selected' : ''}>Reader</option>
            <option value="admin"${u.role === 'admin' ? ' selected' : ''}>Admin</option>
            <option value="disabled"${u.role === 'disabled' ? ' selected' : ''}>Disabled</option>
          </select>
        </label>
        <div class="access-user-groups">
          <span class="rmeta">Assigned groups:</span>
          ${groups.length
            ? groups.map((g) => `<label class="check">
                <input type="checkbox" data-user-group="${esc(u.id)}" value="${esc(g.id)}"${assigned.has(g.id) ? ' checked' : ''}>
                <span>${esc(g.name)}</span>
              </label>`).join('')
            : '<span class="rmeta">No groups created yet</span>'}
        </div>
        <button type="button" class="primary" data-save-user="${esc(u.id)}">Save</button>
      </div>
    </div>`;
  }).join('')}</div>`;
}

function renderDialog() {
  const dlg = document.getElementById('access-dialog');
  if (!dlg || !_data) return;
  dlg.innerHTML = `
    <div class="help-dialog-head">
      <h2 id="access-title">Access &amp; Users</h2>
      <button class="icon-btn" type="button" data-close-access aria-label="Close" title="Close">×</button>
    </div>
    ${renderStatusBanner(_data)}
    <div class="access-tabs" role="tablist">
      <button type="button" class="secondary" role="tab" aria-selected="${_activeTab === 'groups'}" data-access-tab="groups">Access Groups (${_data.groups.length})</button>
      <button type="button" class="secondary" role="tab" aria-selected="${_activeTab === 'users'}" data-access-tab="users">Users (${_data.users.length})</button>
    </div>
    <div class="access-body">
      ${_activeTab === 'groups' ? renderGroupsTab() : renderUsersTab()}
    </div>
    <div class="form-actions">
      <button class="secondary" type="button" data-close-access>Done</button>
    </div>
  `;
  bindDialogEvents(dlg);
}

function syncDraftFromForm(form, draft) {
  draft.name = form.elements.name.value;
  draft.role = form.elements.role.value;
  draft.description = form.elements.description.value;
  draft.oidc_group = form.elements.oidc_group.value;
  if (form.elements.can_read_pdfs) draft.can_read_pdfs = form.elements.can_read_pdfs.checked;
  if (form.elements.is_guest_default) draft.is_guest_default = form.elements.is_guest_default.checked;
  if (form.elements.allow_all_works) draft.allow_all_works = form.elements.allow_all_works.checked;
  for (const field of ['editions', 'book_types', 'settings', 'series', 'tags']) {
    const inputs = form.querySelectorAll(`input[data-rule-field="${field}"]`);
    if (inputs.length) {
      draft[field] = [...inputs].filter((i) => i.checked).map((i) => i.value);
    }
  }
}

function bindDialogEvents(dlg) {
  dlg.querySelectorAll('[data-close-access]').forEach((b) => { b.onclick = () => dlg.close(); });
  dlg.querySelectorAll('[data-access-tab]').forEach((b) => {
    b.onclick = () => {
      _activeTab = b.dataset.accessTab;
      _editingGroup = null;
      renderDialog();
    };
  });

  const newBtn = dlg.querySelector('#access-new-group');
  if (newBtn) {
    newBtn.onclick = () => {
      _editingGroup = emptyGroupDraft();
      renderDialog();
    };
  }

  dlg.querySelectorAll('[data-edit-group]').forEach((b) => {
    b.onclick = () => {
      const g = _data.groups.find((x) => x.id === b.dataset.editGroup);
      if (!g) return;
      _editingGroup = structuredClone(g);
      renderDialog();
    };
  });

  dlg.querySelectorAll('[data-delete-group]').forEach((b) => {
    b.onclick = async () => {
      const g = _data.groups.find((x) => x.id === b.dataset.deleteGroup);
      if (!g) return;
      const ok = await confirmDialog({
        title: `Delete group "${g.name}"?`,
        message: 'Users assigned only to this group will lose access to its books.',
        confirmLabel: 'Delete group',
        danger: true,
      });
      if (!ok) return;
      try {
        await api.deleteAccessGroup(g.id);
        _toast(`Deleted group "${g.name}".`);
        await refreshAndRender();
      } catch (e) {
        _toast(e.message, true);
      }
    };
  });

  const form = dlg.querySelector('#access-group-form');
  if (form && _editingGroup) {
    const rerenderForm = () => {
      syncDraftFromForm(form, _editingGroup);
      renderDialog();
    };
    form.elements.role.onchange = rerenderForm;
    if (form.elements.allow_all_works) form.elements.allow_all_works.onchange = rerenderForm;
    dlg.querySelector('#access-cancel-group').onclick = () => {
      _editingGroup = null;
      renderDialog();
    };
    dlg.querySelectorAll('[data-remove-override]').forEach((btn) => {
      btn.onclick = () => {
        syncDraftFromForm(form, _editingGroup);
        const wid = btn.dataset.workId;
        if (btn.dataset.removeOverride === 'include') {
          _editingGroup.include_works = _editingGroup.include_works.filter((w) => w.id !== wid);
        } else {
          _editingGroup.exclude_works = _editingGroup.exclude_works.filter((w) => w.id !== wid);
        }
        renderDialog();
      };
    });

    const searchInput = dlg.querySelector('#access-work-search');
    const resultsBox = dlg.querySelector('#access-work-results');
    if (searchInput && resultsBox) {
      let timer;
      searchInput.oninput = () => {
        clearTimeout(timer);
        const q = searchInput.value.trim();
        if (q.length < 2) {
          resultsBox.hidden = true;
          resultsBox.innerHTML = '';
          return;
        }
        timer = setTimeout(async () => {
          try {
            const rows = await api.books({ q, sort: 'title', contents: 'true' });
            const top = rows.slice(0, 8);
            if (!top.length) {
              resultsBox.innerHTML = '<div class="rmeta" style="padding:6px 8px">No matching books</div>';
              resultsBox.hidden = false;
              return;
            }
            resultsBox.innerHTML = top.map((r) => `<div class="access-work-hit">
              <span>${esc(r.title)} <small class="rmeta">(${esc(r.edition)})</small></span>
              <span>
                <button type="button" class="secondary" data-add-override="include" data-wid="${esc(r.work_id)}" data-title="${esc(r.title)}" data-ed="${esc(r.edition)}">+ Include</button>
                <button type="button" class="secondary" data-add-override="exclude" data-wid="${esc(r.work_id)}" data-title="${esc(r.title)}" data-ed="${esc(r.edition)}">− Exclude</button>
              </span>
            </div>`).join('');
            resultsBox.hidden = false;
            resultsBox.querySelectorAll('[data-add-override]').forEach((btn) => {
              btn.onclick = () => {
                syncDraftFromForm(form, _editingGroup);
                const item = { id: btn.dataset.wid, title: btn.dataset.title, edition: btn.dataset.ed };
                if (btn.dataset.addOverride === 'include') {
                  _editingGroup.exclude_works = _editingGroup.exclude_works.filter((w) => w.id !== item.id);
                  if (!_editingGroup.include_works.some((w) => w.id === item.id)) _editingGroup.include_works.push(item);
                } else {
                  _editingGroup.include_works = _editingGroup.include_works.filter((w) => w.id !== item.id);
                  if (!_editingGroup.exclude_works.some((w) => w.id === item.id)) _editingGroup.exclude_works.push(item);
                }
                renderDialog();
              };
            });
          } catch (e) {
            _toast(e.message, true);
          }
        }, 200);
      };
    }

    form.onsubmit = async (e) => {
      e.preventDefault();
      syncDraftFromForm(form, _editingGroup);
      const payload = {
        name: _editingGroup.name.trim(),
        description: _editingGroup.description.trim() || null,
        oidc_group: _editingGroup.oidc_group.trim() || null,
        is_guest_default: _editingGroup.is_guest_default,
        role: _editingGroup.role,
        can_read_pdfs: _editingGroup.can_read_pdfs,
        allow_all_works: _editingGroup.allow_all_works,
        editions: _editingGroup.editions,
        book_types: _editingGroup.book_types,
        settings: _editingGroup.settings,
        series: _editingGroup.series,
        tags: _editingGroup.tags,
        include_work_ids: _editingGroup.include_works.map((w) => w.id),
        exclude_work_ids: _editingGroup.exclude_works.map((w) => w.id),
      };
      try {
        if (_editingGroup.id) {
          await api.updateAccessGroup(_editingGroup.id, payload);
          _toast(`Saved group "${payload.name}".`);
        } else {
          await api.createAccessGroup(payload);
          _toast(`Created group "${payload.name}".`);
        }
        _editingGroup = null;
        await refreshAndRender();
      } catch (err) {
        _toast(err.message, true);
      }
    };
  }

  dlg.querySelectorAll('[data-save-user]').forEach((b) => {
    b.onclick = async () => {
      const uid = b.dataset.saveUser;
      const role = dlg.querySelector(`select[data-user-role="${CSS.escape(uid)}"]`)?.value;
      const groupIds = [...dlg.querySelectorAll(`input[data-user-group="${CSS.escape(uid)}"]`)]
        .filter((i) => i.checked)
        .map((i) => i.value);
      try {
        await api.updateUserAccess(uid, { role, group_ids: groupIds });
        _toast('Updated user access.');
        await refreshAndRender();
      } catch (e) {
        _toast(e.message, true);
      }
    };
  });

  dlg.querySelectorAll('[data-revoke-user]').forEach((b) => {
    b.onclick = async () => {
      try {
        const res = await api.revokeUserSessions(b.dataset.revokeUser);
        _toast(`Signed out ${res.revoked} active session${res.revoked === 1 ? '' : 's'}.`);
        await refreshAndRender();
      } catch (e) {
        _toast(e.message, true);
      }
    };
  });

  dlg.querySelectorAll('[data-delete-user]').forEach((b) => {
    b.onclick = async () => {
      const uid = b.dataset.deleteUser;
      const u = _data.users.find((x) => x.id === uid);
      const ok = await confirmDialog({
        title: `Delete user "${u?.display_name || u?.email || uid}"?`,
        message: 'This signs them out and removes their local group assignments. They can sign in again via OIDC unless disabled.',
        confirmLabel: 'Delete user',
        danger: true,
      });
      if (!ok) return;
      try {
        await api.deleteUser(uid);
        _toast('User deleted.');
        await refreshAndRender();
      } catch (e) {
        _toast(e.message, true);
      }
    };
  });
}
