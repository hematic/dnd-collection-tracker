// Thin fetch wrapper around the tracker's JSON API.
async function request(method, url, body, isForm = false, retried = false) {
  const opts = { method, headers: { 'X-Requested-With': 'fetch' } };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    let stale = false;
    try {
      const j = await res.json();
      if (j.detail) msg = typeof j.detail === 'string' ? j.detail : j.detail.map(d => d.msg).join('; ');
      stale = res.status === 401 && j.session_stale === true;
    } catch { /* not JSON */ }
    // The session is fine but its groups are overdue for a check: /auth/me does that, then retry once.
    if (stale && !retried && (await fetch('/auth/me', { headers: opts.headers })).ok) {
      return request(method, url, body, isForm, true);
    }
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

const enc = encodeURIComponent;

export const api = {
  authMe: () => request('GET', '/auth/me'),
  logout: () => request('POST', '/auth/logout'),
  adminAccess: () => request('GET', '/api/admin/access'),
  createAccessGroup: (body) => request('POST', '/api/admin/groups', body),
  updateAccessGroup: (id, body) => request('PATCH', `/api/admin/groups/${enc(id)}`, body),
  deleteAccessGroup: (id) => request('DELETE', `/api/admin/groups/${enc(id)}`),
  updateUserAccess: (id, body) => request('PATCH', `/api/admin/users/${enc(id)}`, body),
  revokeUserSessions: (id) => request('POST', `/api/admin/users/${enc(id)}/revoke-sessions`),
  deleteUser: (id) => request('DELETE', `/api/admin/users/${enc(id)}`),
  meta: () => request('GET', '/api/meta'),
  stats: () => request('GET', '/api/stats'),
  boxsets: () => request('GET', '/api/boxsets'),
  books: (params) => request('GET', '/api/books?' + new URLSearchParams(params)),
  searchPdfText: (params) => request('GET', '/api/search/pdf?' + new URLSearchParams(params)),
  exportPdfSearchUrl: (params) => '/api/search/pdf.csv?' + new URLSearchParams(params),
  pdfIndexStatus: () => request('GET', '/api/pdf-index'),
  startPdfIndex: (mode) => request('POST', `/api/pdf-index?mode=${enc(mode)}`),
  retryPdfIndex: (id) => request('POST', `/api/pdf-index/${enc(id)}/retry`),
  work: (id) => request('GET', `/api/works/${enc(id)}`),
  createWork: (body) => request('POST', '/api/works', body),
  updateWork: (id, body) => request('PATCH', `/api/works/${enc(id)}`, body),
  deleteWork: (id) => request('DELETE', `/api/works/${enc(id)}`),
  addTag: (workId, tag) => request('POST', `/api/works/${enc(workId)}/tags`, { tag }),
  removeTag: (workId, tag) => request('DELETE', `/api/works/${enc(workId)}/tags?` + new URLSearchParams({ tag })),
  createRelease: (workId, body) => request('POST', `/api/works/${enc(workId)}/releases`, body),
  updateRelease: (id, body) => request('PATCH', `/api/releases/${enc(id)}`, body),
  deleteRelease: (id) => request('DELETE', `/api/releases/${enc(id)}`),
  linkPdf: (id, path) => request('PATCH', `/api/releases/${enc(id)}/pdf`, { path }),
  pdfLibrary: (directory) => request('GET', '/api/pdf-library?' + new URLSearchParams({ directory })),
  linkLibraryPdf: (id, library_path) => request('PATCH', `/api/releases/${enc(id)}/pdf`, { library_path }),
  auditPdfLinks: () => request('GET', '/api/pdf-links/audit'),
  addBookmark: (releaseId, body) => request('POST', `/api/releases/${enc(releaseId)}/bookmarks`, body),
  deleteBookmark: (bookmarkId) => request('DELETE', `/api/bookmarks/${enc(bookmarkId)}`),
  scanPdfImport: () => request('POST', '/api/pdf-import/scan'),
  pdfImportStatus: () => request('GET', '/api/pdf-import'),
  pdfImportFiles: (params) => request('GET', '/api/pdf-import/files?' + new URLSearchParams(params)),
  decidePdfImport: (body) => request('PATCH', '/api/pdf-import/files', body),
  linkPdfImport: (body) => request('POST', '/api/pdf-import/link', body),
  uploadCover: (id, file) => {
    const fd = new FormData();
    fd.append('file', file);
    return request('POST', `/api/releases/${enc(id)}/cover`, fd, true);
  },
  importBackup: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return request('POST', '/api/backup/import', fd, true);
  },
  updateBranding: (title) => request('PATCH', '/api/branding', { title }),
  uploadBrandLogo: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return request('POST', '/api/branding/logo', fd, true);
  },
  removeBrandLogo: () => request('DELETE', '/api/branding/logo'),
  resetCover: (id) => request('DELETE', `/api/releases/${enc(id)}/cover`),
  openExternal: (id) => request('POST', `/api/releases/${enc(id)}/open-external`),
  bulk: (body) => request('POST', '/api/bulk', body),
  pdfUrl: (id) => `/pdf/${enc(id)}`,
};
