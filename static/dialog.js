// Shared theme-aware confirmation dialog helper backed by <dialog id="confirm-dialog">.
import { esc } from './shelf.js';

export function confirmDialog({
  title = 'Confirm action',
  message = '',
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  danger = false,
} = {}) {
  const dlg = document.getElementById('confirm-dialog');
  if (!dlg || typeof dlg.showModal !== 'function') {
    return Promise.resolve(window.confirm(message || title));
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      dlg.removeEventListener('cancel', onCancel);
      dlg.removeEventListener('close', onClose);
      if (dlg.open) dlg.close();
      resolve(value);
    };
    const onCancel = (e) => {
      e.preventDefault();
      finish(false);
    };
    const onClose = () => finish(false);

    dlg.innerHTML = `<form method="dialog" class="confirm-form">
      <div class="help-dialog-head">
        <h2 id="confirm-title">${esc(title)}</h2>
        <button class="icon-btn" type="button" data-confirm-cancel aria-label="Close" title="Close">×</button>
      </div>
      <p class="confirm-message">${esc(message)}</p>
      <div class="form-actions">
        <button type="button" class="secondary" data-confirm-cancel>${esc(cancelLabel)}</button>
        <button type="submit" class="${danger ? 'primary danger-btn' : 'primary'}" data-confirm-ok>${esc(confirmLabel)}</button>
      </div>
    </form>`;

    dlg.querySelectorAll('[data-confirm-cancel]').forEach((btn) => {
      btn.onclick = () => finish(false);
    });
    dlg.querySelector('form').onsubmit = (e) => {
      e.preventDefault();
      finish(true);
    };
    dlg.addEventListener('cancel', onCancel);
    dlg.addEventListener('close', onClose);
    dlg.showModal();
    dlg.querySelector('[data-confirm-ok]')?.focus();
  });
}
