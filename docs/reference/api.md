# API Reference

← [Back to README](../../README.md) · [Reverse proxy and login](../hosting/reverse-proxy.md)

The tracker exposes its full HTTP API as an auto-generated OpenAPI 3.1 schema, with three built-in interactive documentation views on every running instance (no extra setup or packages required):

| Path | Viewer | Best for |
|---|---|---|
| `/api/docs` | **Scalar** | Modern, searchable interactive API reference with `curl`, Python, and JS examples |
| `/redoc` | **ReDoc** | Clean three-pane read-only reference |
| `/docs` | **Swagger UI** | Classic interactive "Try it out" explorer |
| `/openapi.json` | **OpenAPI 3.1 JSON** | Importing into Postman, Bruno, Insomnia, or code generators |

## Access & authentication

- **Local installs** (`DND_TRACKER_ADMINS` and `DND_TRACKER_OIDC_ISSUER` unset): all endpoints can be called without authentication.
- **Built-in OIDC deployments** (`DND_TRACKER_OIDC_ISSUER` + `DND_TRACKER_OIDC_CLIENT_ID`):
  - Users sign in via `/auth/login` → `/auth/oidc/callback` (Authorization Code + PKCE) and receive an `HttpOnly` `dnd_session` cookie.
  - When `DND_TRACKER_ANONYMOUS_ACCESS=none` (default with OIDC), unauthenticated calls to `/api/*`, `/pdf/*`, and book `/covers/*` return `401`. When set to `readonly`, anonymous visitors can browse read-only (optionally scoped by a guest-default Access Group).
  - Scoped readers only see books matching their assigned or OIDC-mapped Access Groups across `/api/books`, `/api/works/{work_id}`, `/api/stats`, `/api/summary`, `/api/meta`, `/api/search/pdf*`, `/api/export*`, `/pdf/{release_id}`, and `/covers/{name}`.
- **Reverse-proxy deployments** (`DND_TRACKER_ADMINS` + `DND_TRACKER_TRUSTED_PROXIES`):
  - Your reverse proxy handles login and sends `Remote-User` or `Remote-Email` to the app.
- **Purchase details are editor-only:** `price_paid`, `acquired_from`, `acquired_date`, `copy_condition`, and a printing's `notes` are `null` for everyone else in `/api/works/{work_id}` and `/api/books?full=true`. `/api/stats` omits its `collector` block, the CSV exports omit the purchase columns, and `/api/export.csv?scope=insurance` returns `403`.
- **Host names:** an install without a login answers only to `localhost`, IP addresses, private network names, and names in `DND_TRACKER_ALLOWED_HOSTS` (`400` otherwise).
- **Editor-only & CSRF protection:**
  - All `POST`, `PATCH`, and `DELETE` endpoints (except `POST /auth/logout`)—plus editor-only `GET` endpoints (`/api/admin/access`, `/api/backup.json`, `/api/pdf-library`, `/api/pdf-links/audit`, `/api/pdf-import/*`)—require an admin identity (otherwise `403`).
  - Mutating requests with a cross-site `Sec-Fetch-Site` or mismatched `Origin` header are rejected (`403`). Non-browser scripts (`curl`, Python) work normally.

## Endpoint groups

- **Auth & Access** — `GET /auth/me`, `GET /auth/login`, `GET /auth/oidc/callback`, `POST /auth/logout`; *(admin)* `GET /api/admin/access`, `POST/PATCH/DELETE /api/admin/groups`, `PATCH/DELETE /api/admin/users/{user_id}`, `POST /api/admin/users/{user_id}/revoke-sessions`
- **Collection** — `/api/meta`, `/api/stats`, `/api/summary`, `/api/books`, `/api/works/{work_id}`, `/api/boxsets`
- **Books & Releases** *(editor)* — `POST/PATCH/DELETE /api/works`, `POST/DELETE /api/works/{work_id}/tags`, `POST /api/bulk`, `POST/PATCH/DELETE /api/releases`
- **Covers & PDFs** — `/pdf/{release_id}`, `/covers/{name}`, `PATCH /api/releases/{release_id}/pdf`, `POST/DELETE /api/releases/{release_id}/cover`, `POST /api/releases/{release_id}/bookmarks`, `DELETE /api/bookmarks/{bookmark_id}`, `GET /api/pdf-library`, `GET /api/pdf-links/audit` *(editor)*
- **PDF Search & Indexing** — `GET /api/search/pdf`, `GET /api/search/pdf.csv`, `GET/POST /api/pdf-index`, `GET /api/pdf-index/books`, `POST /api/pdf-index/{release_id}/retry`
- **PDF Library Import** *(editor)* — `/api/pdf-import/scan`, `/api/pdf-import`, `/api/pdf-import/files`, `/api/pdf-import/link`, `/api/pdf-import/preview`, `/api/pdf-import/file`
- **Export & Backup** — `GET /api/export.csv`, `GET /api/export-view.csv`, `GET /api/backup.json` *(editor)*, `POST /api/backup/import` *(editor)*
- **Branding** *(editor)* — `PATCH /api/branding`, `POST/DELETE /api/branding/logo`

## Dashboard summary

`GET /api/summary` returns a small, uncached JSON object for dashboards: `books`, `owned_print`, `owned_pdf` and `owned_any`, plus `pdfs_linked`, `pdfs_indexed`, `pages_indexed`, `ocr_pages` and `worker` (`idle`, `indexing`, `paused` or `offline`) for readers who may open PDFs. A [Homepage](https://gethomepage.dev) `customapi` widget can read it directly:

```yaml
widget:
  type: customapi
  url: https://dnd.example.com/api/summary
  refreshInterval: 300000
  mappings:
    - { field: owned_print, label: In print, format: number }
    - { field: owned_pdf, label: PDFs, format: number }
    - { field: pages_indexed, label: Pages indexed, format: number }
    - { field: worker, label: OCR worker, format: text }
```

## Collection rows

`GET /api/books` returns the fields the collection views render: `id` (the release), `work_id`, `title`, `edition`, `book_type`, `release_kind`, `label`, `display_year`, `product_code`, `module`, `level_min`, `level_max`, `page_count`, `setting`, `parent_id`, `parent_title`, `content_count`, `release_count`, `own_hc`, `own_pdf`, `has_pdf`, `pdf_release_id`, and `cover_url`. Add `full=true` for every release and work column (publisher, ISBN, series, ownership flags, and, for editors, purchase details).

## Quick examples

```sh
# List 5e adventures playable at level 5
curl -s "http://127.0.0.1:8765/api/books?edition=5e+(2014)&type=Adventure&level_min=5&level_max=5" | jq '.[].title'

# Mark a release as physically owned (editor)
curl -X PATCH http://127.0.0.1:8765/api/releases/1e-phb--orig \
  -H "Content-Type: application/json" \
  -d '{"owned_physical": true}'

# Download a JSON backup of user-owned data (editor)
curl -fLOJ http://127.0.0.1:8765/api/backup.json

# Start PDF indexing for any unindexed linked PDFs (editor)
curl -X POST "http://127.0.0.1:8765/api/pdf-index?mode=all"
```
