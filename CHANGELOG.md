# Changelog

User-visible changes are recorded here using MAJOR.MINOR.PATCH version numbers.

## [4.2.0] - 2026-12-19

### Added
- `GET /api/summary`: headline collection and PDF-indexing numbers (books owned in print and as PDF, pages indexed, OCR worker status) for dashboard widgets such as Homepage's `customapi`.
- `/api/pdf-index` now reports `indexed_pages`, the total pages with searchable text.

## [4.1.2] - 2026-12-15

### Changed
- Docker image: the OS package layer is rebuilt so it includes Debian's shadow (login/passwd) fix for CVE-2026-150246.

## [4.1.1] - 2026-12-15

### Changed
- Resolved CodeQL security alerts by replacing untyped **filters unpacking into db.list_books with a typed _BookFilterParams dataclass and explicit keyword arguments, and measuring Release column sizer widths from plain text instead of an HTML-stripping regex.

## [4.1.0] - 2026-12-11

### Changed
- Purchase details are now for editors only: price paid, acquired from, acquired date, copy condition, and a printing's notes are no longer returned to read-only or anonymous visitors by /api/works, /api/books, or the CSV exports; /api/stats omits its collector analytics for them and the insurance CSV returns 403. PDF indexing status also names only the books a scoped reader can see.
- Installs without a login now refuse requests whose Host header is a public DNS name other than DND_TRACKER_PUBLIC_URL or the new DND_TRACKER_ALLOWED_HOSTS (localhost, IP addresses, single-label names, and .local/.lan/.internal/.home.arpa names keep working), so a web page that points its own domain at your machine cannot read or edit the collection. With a login configured the check applies once DND_TRACKER_ALLOWED_HOSTS is set. Upgrade note: if you open an unauthenticated install under a public name (a tunnel, for example), add that name to DND_TRACKER_ALLOWED_HOSTS.
- Tightened OIDC sessions: the ID token signature is verified against the provider's published keys (RS/PS/ES 256-512, or HS with the client secret; DND_TRACKER_OIDC_VERIFY_SIGNATURE=false opts out), sessions are signed out after DND_TRACKER_SESSION_IDLE_HOURS (default 72) without activity, and a signed-in user's groups are re-checked with the provider every DND_TRACKER_SESSION_REVALIDATE_MINUTES (default 60) using its refresh token, ending the session if the provider refuses. Upgrade notes: sessions idle for more than three days are signed out once, and group re-checks need a provider that issues refresh tokens (often the offline_access scope).
- Performance: ETags and the auth cache are now keyed on a counter that only collection and access changes bump, so the OCR worker's heartbeat and indexing progress no longer invalidate them every few seconds; /api/books returns only the fields the collection views render (add full=true for every column), is serialized directly, and gzip uses level 6, roughly halving its response time and trimming the payload by about 40%; shelves, grid, and table keep only the rows near the viewport in the DOM, cutting the default view from about 25,000 nodes to about 2,000.
- UI: on phones the collection toolbar scrolls away instead of staying pinned, Select / New box set / Add book fold into an Actions menu, and Sort is available without opening Filters; the details drawer now takes keyboard focus, keeps Tab inside it, has an accessible name, and returns focus to the book on close, and toasts are announced by screen readers; price paid is entered as a currency and an amount and the acquired date as a year and month, with a notes field for anything else, so entries always count in spend totals (older free-text values are kept until replaced).
- Docker image: the OS package layer is rebuilt so it includes Debian's fix for glibc CVE-2026-136270, and the Dockerfile gains an OS_UPDATES_AS_OF date to force that refresh in future.

## [4.0.3] - 2026-12-09

### Changed
- Hardened reverse-proxy and OIDC trust boundaries: ignore Remote-User/Remote-Email headers whenever built-in OIDC is enabled, require a verified trusted proxy peer (not loopback) for proxy identity and X-Forwarded-* headers, and parse X-Forwarded-For right-to-left for rate limiting.
- Pinned OIDC discovery to verify the returned issuer matches DND_TRACKER_OIDC_ISSUER.

## [4.0.2] - 2026-12-08

### Changed
- Hardened OIDC authentication: bound OIDC login state to a short-lived HttpOnly cookie to prevent login CSRF, added rate limiting to /auth/login and /auth/oidc/callback, validated HTTPS on discovered OIDC endpoints, and blocked disabled users from creating sessions or falling back to anonymous access.
- Improved auth and scoped-browsing performance: skipped auth DB lookups on public static assets, consolidated session and access-group queries into one SQLite connection with a bounded DB-version-invalidated in-memory cache, added a partial index on release(cover_path), and scoped boxed-set content counts to match visible books.

## [4.0.1] - 2026-12-08

### Changed
- Hardened OIDC callback error redirects to use a fixed allowlist of static error codes (resolving the CodeQL URL redirection alert), sanitized provider error logs, and added explicit local-path validation on post-login redirects.

## [4.0.0] - 2026-12-08

### Changed
- Built-in OpenID Connect (OIDC) login (Pocket ID, Authentik, Authelia OIDC, Keycloak) using Python's standard library (Authorization Code + PKCE, Discovery, UserInfo, and SQLite-backed HttpOnly sessions) with zero new dependencies.
- Three flexible deployment modes via DND_TRACKER_ANONYMOUS_ACCESS and DND_TRACKER_DEFAULT_USER_ACCESS: open local mode, public read-only browsing with optional Sign in on a single hostname, or private login-required mode.
- Tiered Access Groups and scoped readers: admins can create groups in the new Access & Users UI to restrict readers (and optionally anonymous guests) by edition, book type, setting, series, tag, and explicit include/exclude book overrides, with optional OIDC group auto-mapping and per-group PDF access toggles—enforced across catalog, detail, stats, search, export, PDF, and cover endpoints.
- Updated docker-compose.yml, .env.example, and documentation for Pocket ID / OIDC setup and Access Groups.

## [3.0.1] - 2026-12-08

### Changed
- Expose purchase and condition details (condition, price paid, acquired from, acquired date) in Add book, Edit book, Add release, and Edit release dialogs whenever Own print copy is checked.

## [3.0.0] - 2026-12-07

### Changed
- Collector analytics, spend rollups, and insurance export: replaced client-side full-catalog stats with a SQL-backed GET /api/stats endpoint showing spend by currency, copy condition distribution, acquisitions by year, and clickable Campaign Setting and Series completion bars; added collector fields to inventory CSVs plus a dedicated Insurance / Collector inventory export scope.
- Security and abuse controls: added DND_TRACKER_PUBLIC_PDFS (gate /pdf/{release_id} behind reverse-proxy authentication), DND_TRACKER_ENABLE_API_DOCS (disable /docs, /redoc, /api/docs, and /openapi.json in production), bounded FTS5 PDF search terms with streamed/capped CSV export, and per-IP sliding-window rate limiting (DND_TRACKER_RATE_LIMIT).
- Backend and UI performance: added work_fts FTS5 catalog search, scoped CTEs, and weak ETag / 304 Not Modified caching on /api/books and /api/stats; added CSS content-visibility: auto and progressive requestAnimationFrame chunked rendering for large shelves, grids, and tables.
- UI improvements: added Saved Filter Views, persistent filter sidebar group state, multi-select searchable Series filtering, and a shared theme-aware <dialog> confirmation helper replacing all native window.confirm() prompts.

## [2.6.7] - 2026-12-07

### Changed
- Fixed slow container startup on large databases: removed unbounded `PRAGMA optimize` during catalog seeding, skipped re-seeding on startup when `data/catalog.json` is unchanged, and added per-step startup timing logs.
- Hardened the Docker image and build supply chain: pinned `python:3.13-slim-trixie` by immutable multi-arch digest, added a SHA-256 hashed `requirements.lock` installed with `--require-hashes --only-binary=:all:`, added Trivy vulnerability scanning in CI, and attached SBOM and SLSA provenance attestations to published images.
- Reduced Docker image size and improved build/startup efficiency: converted to a multi-stage BuildKit build with pip and apt cache mounts, replaced `tesseract-ocr` with `libtesseract5` and `tesseract-ocr-eng`, pre-compiled app bytecode at build time, tightened `.dockerignore` to an allowlist, and added OCI image labels.
- Updated `docker-compose.yml` and `compose.local.yml` with `init: true`, explicit `DND_TRACKER_ROLE` healthcheck detection, PID limits (`128`), and memory limits (`512m` web, `2g` OCR worker). Download the updated Compose files and `.env.example` from this release to pick up these defaults.

## [2.6.5] - 2026-12-04

### Changed
- Added contained 4e boxed-set booklets (Dungeon Master's Book and Reavers of Harkenwold in Dungeon Master's Kit; Cairn of the Winter King in Monster Vault).
- Added missing 3.5e, AD&D 2e, and AD&D 1e catalog entries (The Grand History of the Realms, GR1 Strongholds, GR2 Dungeons of Mystery, REF6 Rogues' Gallery, CR4-CR6 card decks, and 1985 1e Lankhmar: City of Adventure), bringing the catalog to 1,387 works across 1,521 releases.
- Fixed publication years for Cormyr: The Tearing of the Weave (2007), Shadowdale: The Scouring of the Land (2007), Defenders of the Faith (2001), and Lord of the Iron Fortress (2002).

## [2.6.4] - 2026-12-04

### Changed
- Added 32 official 5e (2014 and 2024) digital, Extra Life, DMs Guild, and D&D Beyond catalog entries (including Astarion's Book of Hungers, Netheril's Fall, Lorwyn: First Light, 50th Anniversary adventures, The Tortle Package, Wayfinder's Guide to Eberron, Domains of Delight, Minsc and Boo's Journal of Villainy, Essentials Kit sequels, Monstrous Compendium Vol. 1-4, and Plane Shift PDFs), bringing the catalog to 1,376 works across 1,510 releases.

## [2.6.3] - 2026-12-04

### Changed
- Served versioned static assets (?v=<stamp>) with immutable Cache-Control headers and cached the static asset stamp with a short TTL to avoid per-request directory scans.
- Tuned SQLite connections with PRAGMA temp_store=MEMORY, cache_size=-16000, synchronous=NORMAL (with WAL), and PRAGMA optimize after catalog seeding.
- Hardened HTTP responses and inputs: added Permissions-Policy header, defaulted /api/* to Cache-Control: private, no-cache (/api/pdf-library to private, no-store), hid Uvicorn's Server header, and bounded editor work/release/bulk payload sizes.

## [2.6.2] - 2026-12-04

### Changed
- Tightened PDF path containment checks in `_safe_pdf_stat` to resolve the remaining CodeQL path-injection alert.

## [2.6.1] - 2026-12-04

### Changed
- Hardened cover deletion, PDF path validation, and PDF import error responses to resolve CodeQL path-injection and exception-exposure alerts.

## [2.6.0] - 2026-12-03

### Changed
- **Faster in-browser PDF display:** Excluded PDF responses from GZip compression so browsers receive `Content-Length` and `Accept-Ranges: bytes` for immediate byte-range streaming instead of waiting for full-file compression and download.
- **PDF caching and streaming:** Added `304 Not Modified` (`ETag` / `Last-Modified`) revalidation, `HEAD` support, 512 KiB streaming chunks, pure ASGI security middleware (removing per-chunk streaming overhead), `Cache-Control: private, no-cache, no-transform`, `X-Accel-Buffering: no`, and `noopener` PDF tabs.

## [2.5.1] - 2026-12-03

### Changed
- Fixed sticky table header offset in Table view and dark-mode styling on the book details tag input; updated guide docs and screenshots for the 2.5 UI.

## [2.5.0] - 2026-12-03

### Added
- **Collection Stats modal:** Click **Stats** in the top bar for an at-a-glance overview of total books, Print and PDF completion percentages, total owned pages, and clickable per-edition progress bars.
- **Top-bar Export & Backup dialog:** Moved CSV inventory export, JSON backup/restore, and the PDF link health check out of the filter sidebar into a dedicated **Export** button in the top bar.

### Changed
- **Segmented "My Collection" filters:** Replaced the five ownership/PDF checkboxes with compact mutually exclusive segmented controls (**Print:** `Any | Owned | Missing`, **PDF:** `Any | Linked | Missing | Buyable`), preserving existing URL-hash bookmarks.
- **Detail drawer & release cards:** Added a sticky top bar (title, prev/next navigation, close) to the book details drawer, restored keyboard focus when closing the drawer, and tucked secondary/destructive release actions into a compact `⋯` menu.
- **Browsing & accessibility polish:** Added hover action pills (`PDF ↗` + `i` info button, or `Details`/`Contents`) on covers, sticky column headers in Table view, a one-click **Reset filters** button in empty results, a subtle loading fade while fetching, a mobile active-filter count badge on the `☰` button, keyboard `Enter`/`Space` on table rows, `?` to open Help, and `Esc` to close the mobile filter sidebar.

## [2.4.1] - 2026-12-03

### Security
- Blocked direct requests to `.preview.*` files in `/covers/{name}` to prevent recursive preview generation and disk amplification.
- Failed closed in cover preview generation when image dimensions cannot be parsed or exceed the 40 MP cap (reading up to `MAX_UPLOAD_BYTES` for JPEG headers).
- Stopped expanding environment variables in manual PDF paths (`PATCH /api/releases/{id}/pdf`).
- Escaped server error messages during UI boot in `static/app.js` and added `Content-Security-Policy` headers to `/docs` and `/redoc`.

### Changed
- Offloaded synchronous SQLite, JSON, and cover I/O in async upload/backup routes via `run_in_threadpool` so concurrent reads and `/healthz` stay responsive.
- Replaced `O(N)` cover-directory scans on cover updates with `O(1)` targeted unlinks and added double-checked locking for preview generation.
- Switched read-only endpoints (including polled PDF index status) to `read_only=True` SQLite connections with a single read snapshot, and deferred PDF import `candidates_json` decoding until after tier filtering and pagination.
- Avoided unnecessary `/api/meta` and full shelf reloads when saving bookmarks, collector notes, ownership checkboxes, covers, or PDF links in the book details drawer.

## [2.4.0] - 2026-12-03

### Added
- **Physical copy collector notes:** Printings with **Own print copy** checked now support optional collector details (**Condition** with presets, **Price paid**, **Acquired from**, and **Acquired date**) via an inline **+ Collector notes / Edit collector notes** form in the book details drawer. Notes stay hidden when a printing isn't marked as physically owned, never override catalog metadata ownership, and are included in JSON backups.
- **Custom tags:** Organize books with lightweight tags (such as `Wishlist`, `Current Campaign`, or `One-Shot Ideas`) from the book details drawer (with autocomplete) or in bulk via **Add tag / Remove tag** in Select mode. Click any `#tag` chip to filter, use the new **Tags** filter in the sidebar (with active chips and URL-hash persistence), or search by tag name. Tags are included in JSON backups.

## [2.3.1] - 2026-12-02

### Changed
- Backfilled **438 additional catalog page counts** (401 top-level books and 37 box-set child books), bringing catalog page-count coverage to **1,258 / 1,344 works (93.6%)**.

## [2.3.0] - 2026-12-02

### Added
- **Book page counts:** Books now track published page counts (`page_count`), shown in the book details drawer (click to copy), cover hover tooltips, a sortable **Pages** column in Table view, CSV exports, JSON backups, and the Add/Edit book form.
- **Pages filter & sort:** Added a collapsible **Pages** (`Min – Max`) range filter in the sidebar (with active filter chip and URL-hash persistence) and a **Pages** option in the Sort menu.
- Populated **820 verified page counts** in `data/catalog.json` from the DriveThruRPG/DMs Guild product API and Open Library ISBNs.
- **PDF available to buy filter:** Added a **PDF available to buy** checkbox under **My Collection** to list books that have an official PDF store link and aren't yet owned or linked as a PDF (with active filter chip, URL-hash persistence, and filtered CSV export support).

## [2.2.0] - 2026-12-02

### Added
- **Official PDF store links:** Books without an owned or linked PDF now show a direct **Buy PDF on DMs Guild ↗** (or **DriveThruRPG ↗**) button in the book details drawer whenever a verified official PDF link is available (visible to both editors and read-only visitors). Editors can also set a custom `https://` store URL on any book (included in JSON backups).
- Populated **819 verified official Wizards of the Coast DMs Guild PDF links** in `data/catalog.json` across OD&D through 5e.

### Changed
- Streamlined [README.md](README.md) into a concise landing page and reorganized documentation into `docs/guide/`, `docs/hosting/`, and `docs/reference/` (with dedicated user guides for browsing, PDF library import, and PDF search).

## [2.1.0] - 2026-12-01

### Added
- **PDF link health check** (`Check PDF links` under **Export & Backup**, editors only): audits all linked PDFs for missing/unreadable files and duplicate targets, with one-click navigation to each book and quick unlinking.
- **Per-book PDF page bookmarks**: save named page bookmarks on any linked PDF in the book details drawer (`+ Bookmark`) and jump straight to `#page=N`; bookmarks are included in JSON backups.
- **PDF Search filters for Book Type and Setting** (in addition to Edition), also applied to PDF Search CSV exports.
- **Series order** sort option in the Sort menu, automatically selected when filtering by a series.
- **Bulk edit support for Series, Levels (min–max), and Module** in Select mode.

### Changed
- Added gzip HTTP compression (`GZipMiddleware`) for large API/CSV responses, batched non-OCR PDF indexer page writes, consolidated `/api/meta` into one read-only SQLite connection, added SQLite filter indexes, cached `index.html` asset stamping, reduced JSON parsing in PDF Import status/filtering, and eliminated quadratic DOM queries during Shift-click range selection.

### Security
- Enforced `.pdf` file extensions across `local_path`, JSON backup restore, `serve_pdf`, and `open_external`.
- Pinned `@scalar/api-reference@1.86.1` with a `sha384` Subresource Integrity hash in `/api/docs`.
- Added `Content-Security-Policy` headers across app pages (with a dynamic `sha256` importmap hash), PDFs, and covers.
- Capped uploaded and previewed cover images at 40 megapixels before pixel decoding and switched cover saves to atomic writes.
- Added numeric-range and box-set hierarchy validation to JSON backup restore.

## [2.0.1] - 2026-12-01

### Fixed
- **Has No Linked PDF** now excludes a box set once every book inside it has a linked PDF (or the box itself does), while keeping it listed if any contained book is still missing a PDF. **Has linked PDF** now also matches box sets whose contained books have linked PDFs.

## [2.0.0] - 2026-12-01

### Added
- Interactive **Scalar** API documentation at `/api/docs` (alongside ReDoc at `/redoc`, Swagger UI at `/docs`, and OpenAPI 3.1 JSON at `/openapi.json`), with all endpoints organized into 7 tagged groups and a new [API reference guide](docs/reference/api.md) linked from the in-app Help dialog.

### Changed
- Updated [README.md](README.md) and documentation with current catalog counts (1,344 books and sets across 1,478 releases) and recent features.

## [1.9.1] - 2026-12-01

### Changed
- Moving or renaming PDFs in your library and relinking them no longer throws away their search index or cover.

## [1.9.0] - 2026-12-01

### Added
- Editors can now customize the top-left header branding with their own title text, a PNG/JPEG/WebP logo image, or both (click the `✎` button next to the title). Custom titles are included in JSON backups.

### Changed
- Bookshelf and detail-drawer covers now keep their natural aspect ratio resting flush on the shelf plank (and Grid/thumbnail covers use `object-fit: contain`), so tall or square covers are no longer cropped.
- Retired *Adventure Grid* (`C3689`) from the official catalog.

## [1.8.3] - 2026-12-01

### Fixed
- Clicking the cover of a box set that contains books now always opens the detail drawer so you can choose which book inside to open, even when the box set itself also has a linked PDF.

## [1.8.2] - 2026-11-30

### Changed
- Added clear definitions for all 9 book types in the in-app Help dialog and [docs/reference/catalog.md](docs/reference/catalog.md).
- Reclassified 23 monster-stat-block and lore books (*Libris Mortis*, *Lords of Madness*, *Fiendish Codex I & II*, *Open Grave*, *Demonomicon*, *Fizban's*, *Bigby's*, *Van Richten's Guides*, *Children of the Night*, *Monstrous Arcana*, *Dragons of Faerûn*) as **Monster Book** and aligned 27 descriptions so book types and descriptions match.
- Fixed type/description mismatches on *Forgotten Realms: Adventures in Faerûn* (`Sourcebook`), *Van Richten's Guide to Ravenloft*, *DL5 Dragons of Mystery* (`Sourcebook`), and *ALQ6 Cities of Bone* (`Boxed Set`).

## [1.8.1] - 2026-11-30

### Changed
- Trimmed catalog series from 179 down to 63 major story arcs, trilogies, and numbered multi-volume reference lines (380 books), dropping small 2-book pairings and loose product groupings.
- Replaced the long sidebar Series checklist with a compact, searchable dropdown (`All series — type to search…`).

## [1.8.0] - 2026-11-30

### Added
- Books can now belong to a named **Series** with an optional book number (`series`, `series_order`), editable in the Add/Edit book forms and included in collection search, CSV export, and JSON backup.
- The book detail drawer shows `Series: <name> (Book N of M)` with a **Filter** pill and a clickable ordered list of every book in the series (with `HC`/`PDF` indicators) so you can jump straight between books in an arc or multi-volume set.
- Collapsible **Series** filter group with live search in the sidebar, persisted in the URL hash (`#series=...`) with active filter chips.
- Grouped 751 catalog books across 179 adventure story arcs, trilogies, and multi-volume reference/product series. See [the series list](docs/reference/catalog-history/catalog-series-1.8.0.csv).

## [1.7.0] - 2026-11-30

### Added
- Adventure books now have a character level range (`Levels`, e.g. `1–3`, `5`, or `12+`) shown in the book details screen (clickable to copy), hover tooltip, Table view, CSV export, and JSON backup, and editable in the Add/Edit book forms.
- Sidebar **Level** range filter (`From` – `To`, matching any overlapping adventure) and **Level** sort option in the Sort menu and Table view.
- Populated verified level ranges for 574 catalog adventures across Basic through 5e (2024). See [the level range list](docs/reference/catalog-history/catalog-levels-1.7.0.csv).

## [1.6.0] - 2026-11-30

### Added
- One-click JSON backup export and restore from **Export & Backup** in the sidebar (editors only). Saves and restores ownership flags, notes, custom or edited books and releases, shelf-default overrides, deletions, and PDF links.

## [1.5.0] - 2026-11-30

### Added
- Edition jump bar with color pills and **Collapse all / Expand all** above grouped shelves.
- Active filter chips above the shelves with one-click removal and **Clear all**.
- Deep-linkable book details in the URL hash (`#book=...`), plus **Filter** buttons next to Edition, Type, and Setting and a `N / total` position indicator in the detail drawer.
- Press `/` to focus collection search (`Escape` to clear or blur), live filter inputs for the Setting and Publisher sidebar lists, and a floating **↑ Top** button when scrolled down.
- Sortable **Module** and **Setting** columns in Table view and in the sidebar Sort menu.

### Changed
- Collection search now also matches book descriptions and your own notes.
- Removed the redundant copy-title icon button next to the book title in the detail drawer (clicking the title itself copies it).
- Faster collection loading and browsing: replaced per-row SQL subqueries with grouped CTEs, cached cover version checks, skipped DOM rendering for collapsed shelves, toggled individual shelves in place, avoided unnecessary cover-size re-renders, and enabled CSS `content-visibility: auto`.

### Fixed
- Guarded detail drawer navigation against race conditions when stepping quickly with the arrow keys or closing mid-load.

### Security
- Capped cover upload reads before validation and verified PNG, JPEG, and WebP magic bytes match the declared image type.
- Added cross-site request checks (`Sec-Fetch-Site` and `Origin`/`Host`) on state-changing routes and set `X-Content-Type-Options`, `Referrer-Policy`, and `X-Frame-Options` response headers.

## [1.4.2] - 2026-11-30

### Added
- In the book detail view, use the ‹ › buttons or the left and right arrow keys to move to the previous or next book on the shelf without closing the details.

### Changed
- Renamed the "Physically owned only" filter to "Physically owned", and the blank publisher choice to "None".
- Shift-clicking a cover no longer opens the book details instead of its PDF. Click the title beneath the cover to open the details.

## [1.4.1] - 2026-11-30

### Fixed
- After an update, the app now loads its new screens and styles straight away, even behind proxies like Cloudflare that cache them for hours. Previously the book details could show blank fields and no description until the cache expired.

## [1.4.0] - 2026-11-30

### Added
- Every catalog book now has a short description in the book detail view. Descriptions come from the catalog and are kept separate from your own notes.

### Changed
- Added 262 product codes (mostly Wizards of the Coast item numbers for 3rd Edition to 5th Edition books) and corrected 120 that held a series name such as PHBR1 or S2 instead of the stock number. Also added 8 module numbers and corrected 10 settings, including moving the Oriental Adventures modules to Kara-Tur. See [the change list](docs/reference/catalog-history/catalog-changes-1.4.0.csv).

## [1.3.2] - 2026-11-30

### Fixed
- On read-only sites, such as the live demo, the book detail view again shows the title, type, product code, module and setting, and they can be clicked to copy.

## [1.3.1] - 2026-11-30

### Changed
- In the book detail view, click the title, type, product code, module or setting to copy it.

## [1.3.0] - 2026-11-29

### Changed
- Books now have a module number (such as B2 or EMH-10) that you can search, edit and export, and 120 more catalog books have one filled in. The book detail view shows the module number and product code.

## [1.2.8] - 2026-11-28

### Changed
- Removed 100 licensed third-party books (Kingdoms of Kalamar, Rokugan, and the 3e/3.5 Ravenloft and Dragonlance lines). On the next restart, existing collections drop their copies unless a book has a PDF, cover, owned flag, note or edit.

## [1.2.7] - 2026-11-28

### Changed
- Moved Vault of the Dracolich, a D&D Next adventure, from 4th Edition to 5th Edition.

## [1.2.6] - 2026-11-28

### Changed
- Moved the six Sundering-era D&D Encounters adventures (Murder in Baldur's Gate, Legacy of the Crystal Shard, Scourge of the Sword Coast and Dead in Thay) from 4th Edition to 5th Edition, and removed the character sheet packs and the Dragon of Icespire Peak preview from the catalog.

## [1.2.5] - 2026-11-26

### Changed
- Added 10 missing OD&D and Basic D&D products and item codes for the original boxed set.

## [1.2.4] - 2026-11-26

### Changed
- The Docker image now applies Debian security updates at build time, clearing the shadow and libzstd CVEs.

## [1.2.3] - 2026-11-26

### Changed
- Removed pip from the Docker image after install, clearing the urllib3, setuptools and msgpack CVEs reported by image scanners.

## [1.2.2] - 2026-11-26

### Changed
- Added 184 missing 3rd Edition and 3.5 books (including the licensed Ravenloft, Dragonlance, Rokugan and Kingdoms of Kalamar lines) and 14 new printings.

## [1.2.1] - 2026-11-25

### Changed
- Added 206 books and 254 printings to the catalog: missing AD&D 1e/2e products (including the Dark Sun, Al-Qadim and Birthright lines, Odyssey titles and RPGA modules), 4th Edition books and in-store play adventures, and 5th Edition books, promos, hobby-store covers and premium editions. Existing collections receive them on the next restart.

## [1.2.0] - 2026-11-25

### Added
- Editors can scan an existing PDF library, review suggested printings with first-page previews, and approve links in batches. Review decisions persist; original files and existing PDF links are unchanged.

## [1.1.11] - 2026-11-24

### Changed
- With a PDF library configured (always in Docker), linked PDFs must be inside the library or a `DND_TRACKER_PDF_MAP` target, so a pasted path can't expose other files on the server. Old NAS paths that map into the library, and symlinks inside it, keep working.
- Read-only visitors see "Indexing failed" instead of the full indexing error, which can include server file paths. Editors still see the details.
- When a linked PDF's cover can't be rendered, the warning no longer includes the underlying error; it's written to the server log instead.

## [1.1.10] - 2026-11-24

### Changed
- Rename the Compose setting `TRAEFIK_IP` to `DND_TRACKER_TRUSTED_PROXIES`. Existing `.env` files keep working: the old name is used when the new one is blank.
- Split the documentation into guides under [docs/](./docs/), with a new [configuration reference](./docs/hosting/configuration.md) and a [reverse proxy guide](./docs/hosting/reverse-proxy.md) covering Traefik, Caddy and nginx, including a read-only guest hostname beside a login for editors.
- Serve cover images only from names the app generates.

## [1.1.9] - 2026-11-24

### Changed
- Both Compose files now run the app and OCR worker with a read-only filesystem, no Linux capabilities, and `no-new-privileges`, and rotate container logs at 10 MB. Download the new `docker-compose.yml` or `compose.local.yml` to pick this up. If your Docker daemon sends logs to Loki or journald, remove the `logging` block.

## [1.1.8] - 2026-11-24

### Changed
- Docker health checks no longer query the database every minute, and the OCR worker now has its own health check, so `docker compose ps` shows it as unhealthy when it stops renewing its hold on the indexing queue.

## [1.1.7] - 2026-11-24

### Changed
- Fill in the catalog setting on books you edited or mapped to a local record when their setting is blank, so earlier setting updates now reach existing collections. A setting you chose yourself is never replaced.

## [1.1.6] - 2026-11-24

### Changed
- Assign a setting to the remaining 185 catalog entries, so every catalog book now has one. See the [complete change list since v1.1.5](./docs/reference/catalog-history/catalog-setting-changes-1.1.6.csv).
- Tag 163 rulebooks, supplements, and generic adventures as Setting Agnostic, including the 3.0/3.5/4e supplements, the 2e Monstrous Arcana and Dungeon Crawl adventures, and the 5e/2024 books not tied to one world.
- Tag the Cook/Marsh Expert Set, Moldvay Basic Set, Mentzer Rules Sets 1–5, Rules Cyclopedia, AC7, AC9, DMR2, RPGA1, RPGA2, and the Thunder Rift adventure *In the Phantom's Wake* as Mystara, following the [Vaults of Pandius product index](https://pandius.ix.iq.pl/prodlist.html).
- Add the **Historical Earth** setting for the six 2e historical campaign sourcebooks (Vikings, Celts, Charlemagne's Paladins, The Glory of Rome, The Crusades, Age of Heroes).
- Tag UK4 *When a Star Falls* as Greyhawk and *The Worlds of TSR* as Multiverse.

## [1.1.5] - 2026-11-24

### Changed
- Update 41 catalog settings. See the [complete change list since v1.1.4](./docs/reference/catalog-history/catalog-setting-changes-1.1.5.csv).
- Tag the standalone Basic D&D modules B1, B2, B5, B7, and B9 as Mystara.
- Tag the original *Pharaoh*, *Oasis of the White Palm*, and *Lost Tomb of Martek* modules as Setting Agnostic; the later *Desert of Desolation* compilation remains Forgotten Realms.
- Tag the standalone 3.0 editions of *The Sunless Citadel* and *The Forge of Fury* as Setting Agnostic.
- Tag the original R1–R4 modules as Greyhawk and the I12 *Egg of the Phoenix* compilation as Aquaria.
- Tag *Vecna: Eve of Ruin* as Multiverse.
- Assign settings to 13 more reviewed adventures, including Acheron for *Lord of the Iron Fortress*, Greyhawk for *The Rod of Seven Parts*, and Setting Agnostic for *Keys from the Golden Vault*.
- Use Mystara for the modules listed in the [Vaults of Pandius placement guide](https://pandius.ix.iq.pl/modules.html), including the DA1–DA4 Blackmoor adventures, X9, and XL1.
- Tag UK6 *All That Glitters...* and C6 *The Official RPGA Tournament Handbook* as Greyhawk. B1 and X1 remain Mystara.

## [1.1.4] - 2026-11-24

### Changed
- Fill in missing settings for 196 catalog entries, including *Tales from the Yawning Portal* (Forgotten Realms). See the [complete change list](./docs/reference/catalog-history/catalog-setting-changes-1.1.4.csv) and [upgrade instructions](./docs/reference/catalog.md#applying-the-catalog-setting-updates).
- Tag 157 entries as **Setting Agnostic** so they can be filtered separately from books that still have no setting assigned.

## [1.1.3] - 2026-11-23

### Fixed
- Retry OCR at a lower resolution when an image exceeds the renderer's size limit, and identify the PDF page if it still fails.
- Hide the redundant linked-PDF count when the collection is already filtered by PDF presence.

## [1.1.2] - 2026-11-23

### Changed
- Run PDF searches as you type without a Search button; press Enter to search immediately.
- Align the indexing controls and separate the currently processing PDF from the queue and OCR totals.
- Add book type, publisher, and physical ownership per printing to the PDF search CSV. Combine release kind and label, and condense runs of three or more matching pages into ranges.

## [1.1.1] - 2026-11-23

### Changed
- Split the PDF indexing sidebar into progress, controls, and expandable failure details. Move bulk actions into Maintenance.

## [1.1.0] - 2026-11-23

### Added
- Filter PDF search results with multi-select edition toggles and export all matching PDF pages as a CSV grouped by book printing.

### Changed
- Group PDF search matches by printing in alphabetical title order, with expandable page matches in PDF page order.
- Move the PDF indexing panel to the left of active searches on wide screens and show recorded OCR counts in book details instead of a library-wide list.

## [1.0.0] - 2026-11-20

### Changed
- Filter the collection by one or more book settings, including books without a setting, and preserve the selection in bookmarks and filtered CSV exports.
- Document how to back up and restore local and hosted Docker collections.

## [0.39.2] - 2026-11-19

### Added
- Publish versioned Docker Hub images for Linux amd64 and arm64, with matching GitHub releases.
- Let both Compose services pull the same prebuilt image and set their host UID and GID without rebuilding.

## [0.39.1] - 2026-11-19

### Changed
- Redesign the PDF library picker with breadcrumb navigation, keyboard-friendly rows, and a layout that fits narrow screens.

## [0.39.0] - 2026-11-19

### Changed
- Browse the configured PDF library and link releases using portable library-relative paths. Existing pasted paths still work.

## [0.38.1] - 2026-11-19

### Changed
- Make legacy Windows and NAS PDF path mappings optional and configurable in Docker Compose.

## [0.38.0] - 2026-11-19

### Removed
- Retire all one-off catalog comparison, diagnostic export, identity-mapping, metadata repair and verified-copy consolidation tools, including their UI, APIs, code, proposal manifests and Docker packaging.
- Remove obsolete catalog-review instructions and tool-only tests from the public app.

### Preserved
- Keep the full 1,048-work / 1,115-release fresh catalog, normal collection editing, indexing and exports.
- Retain existing catalog mappings, repair audits, deletion markers, old-work redirects, backups and startup preservation gates. No pending repair is applied automatically.

## [0.37.0] - 2026-11-19

### Added
- Add explicit PDF-fingerprint-verified S1/C1 printing repairs and Greyhawk booklet date corrections, with full backups, stale-preview guards, preservation checks and non-replaying audits.
- Offer separately confirmed C1 consolidation into one work with two preserved releases, an archived source work and a read-only redirect for its old bookmark.

### Changed
- Preserve existing bibliography during the reviewed rollout; add release-level reconciliation gates so new cover-family identities cannot duplicate existing copies on startup.
- Separate unknown printing years from original publication years and recognize explicitly documented, corroborated unknown-year alternate covers without guessing dates.
- Fresh instances receive 1,048 works and 1,115 releases, including both reviewed S1/C1 cover families and corrected 1983 Greyhawk booklet dates.

## [0.36.0] - 2026-11-19

### Changed
- Seed the complete reviewed catalog only into verified empty collections; preserve existing-collection reconciliation gates, mappings and deletions.
- Count conflicts on canonical or mapped identities as needing review and recognize compound stock-number suffixes without equating printings.
- Offer four explicitly reviewed, backup-backed Greyhawk/Forgotten Realms component parent-link repairs while preserving all release and private data.

## [0.35.0] - 2026-11-18

### Changed
- Distinguish corroborated catalog editions, printings and boxed-set components in the read-only comparison while retaining all matching evidence and genuine duplicate warnings.
- Resolve twelve documented comparison collisions without changing collection data, catalog identities, mappings, assets or approval history; retain High-Level Campaigns for explicit duplicate review.

## [0.34.0] - 2026-11-18

### Changed
- Add four copy-reviewed proposals separating original work years from verified reprints, preserving unresolved copy dates and all earlier approvals.
- Add two gated reprint identities with exact kind/year/stock/ISBN checks and separate backup-backed mapping confirmation; preserve local IDs, assets, private data and fresh-install gates.

## [0.33.0] - 2026-11-18

### Changed
- Add two source-verified ISBN-only proposals for WG9 Gargoyle and WGQ1 Patriots of Ulek, with exact mapped/unmapped counterpart guards and explicit backup-backed approval.
- Publish the corrected original-release ISBNs without changing catalog coverage, stable IDs, prior repair proposals, identity mappings, or startup bibliography; retain all copy-specific holds.

## [0.32.0] - 2026-11-18

### Changed
- Review the final 21 official catalog holds together; add six gated, source-backed identities while retaining 15 unresolved identity holds and the 70 personal third-party exclusions.
- Add five exact prerequisite repairs plus a work-only D&D Companions classification for The Worlds of TSR without changing its disputed printing or offering an unverified mapping.
- Distinguish L3 booklet stock 9844 from collector-set stock 11549, use photographed edition branding and publisher publication histories, and preserve all previous approvals, local IDs and fresh-install gates.

## [0.31.0] - 2026-11-18

### Changed
- Add a dedicated D&D Companions shelf, with separate filtering, editing, bookmarks and collapse state, positioned after RPG editions and before unchanged Other.
- Keep the ten reviewed companion identities stable and add exact, backup-backed edition-only follow-ups for pending or already-mapped records; preserve all 113 prior proposals and audit history.
- Leave unrelated Other and third-party books untouched, preserve fresh-install gates, and require explicit prerequisite approvals without automatic startup moves.

## [0.30.0] - 2026-11-18

### Changed
- Add ten gated official TSR companion identities and exact work-only classification proposals from an eleven-case review; retain The Worlds of TSR as an ISBN-specific printing hold.
- Use the existing Other edition for independent art, atlas, history, gamebook and game products with strict source-backed complete-product confirmation; preserve functional types and all release metadata.
- Preserve all previous approvals, personal exclusions and fresh-install gates; keep the 100-item transaction limit for the cumulative 113 repair proposals.

## [0.29.0] - 2026-11-18

### Changed
- Add five gated complete-product identities from an eleven-case bundle/component review, with five separate exact metadata proposals and six unresolved holds.
- Add narrow Basic accessory-title and legacy fourth-edition kit repair profiles; admit explicitly confirmed original Wizards 4e boxes without relaxing historical scopes or component guards.
- Preserve all previous identities, personal exclusions, and fresh-install gates; verify cumulative repairs and mappings in separate transactions of at most 100.

## [0.28.0] - 2026-11-18

### Changed
- Add sixteen gated identities from a consolidated thirty-record metadata review, with ten exact repair proposals and fourteen unresolved holds.
- Disambiguate original adventures, compilations, and historical screens with reviewed titles; preserve separate identities and strict matching.
- Add narrow stock-code accessory and 1983 Basic RPGA repair profiles, retain TSR imprints and supported local publication years, and preserve all previous approvals and personal exclusions.

## [0.27.0] - 2026-11-18

### Changed
- Add nineteen gated complete-product identities from a twenty-two-product official accessory review, with nine separate exact metadata proposals and three unresolved holds.
- Require a strict complete-product confirmation without forcing functional book types into Boxed Set; preserve existing whole-box confirmations and reject component relationships.
- Add a classification-only Basic accessory repair profile while retaining all existing repair permissions, personal exclusions, file links, and fresh-install gates.

## [0.26.0] - 2026-11-18

### Changed
- Add five source-verified TSR whole-box identities using the existing separately confirmed, backup-backed mapping workflow, taking approvals from 532 to 537 without metadata repairs.
- Resolve the remaining original-publisher source gaps for the five boxes; preserve all prior catalog entries, repair proposals, local records, files, and fresh-install gates.
- Clarify that personal third-party additions and their product families stay local-only and are outside the shared/default catalog expansion backlog.

## [0.25.0] - 2026-11-18

### Changed
- Consolidate the remaining 183-record review into 37 gated identities: 33 whole boxed products, Hero Builder's Guidebook, and three repair-first standalone products.
- Add opt-in edition-only correction for In the Phantom's Wake, title-only Elixer-to-Elixir correction for RPGA4, and title/missing-year correction for GR4 Treasure Chest while preserving its exact ISBN.
- Require a separate, strict whole-box confirmation in the UI and API; reject boxes with existing component relationships and leave PDF completeness unverified.
- Restrict the new Basic adventure profile to AD&D 1e-to-Basic edition changes while preserving all release metadata and existing repair permissions.
- Document one three-repair transaction followed by one 37-mapping transaction, taking 495 mappings to 532; keep the other 146 records held without inventing identifiers, merging components, renaming files, or changing links.

## [0.24.0] - 2026-11-18

### Changed
- Add four gated catalog identities for Into the Dragon's Lair, Servants of Darkness, The Shadow Rift, and The Wyrmskull Throne using their separately reviewed metadata corrections.
- Enable a mapping-only 491-to-495 approval batch without new metadata repairs, filename changes, merges, or changes to existing repair permissions.
- Preserve skipped-upgrade repair prerequisites and fresh-install gates; document the separate backup-backed mapping approval.

## [0.23.0] - 2026-11-18

### Changed
- Add eighteen explicitly approved AD&D title-only repairs and twenty gated catalog identities, keeping the two Greyhawk titles unchanged.
- Add an isolated title-only selector and narrowly validate formatted stock-code prerequisites without changing release metadata, filenames, prior mappings, or deferred proposals.
- Document the separate backup-backed title repair and catalog mapping workflow, taking approved mappings from 471 to 491.

## [0.22.0] - 2026-11-18

### Changed
- Add fifteen gated AD&D second-edition catalog mappings for previously repaired adventures, supplements, and trail maps without changing local metadata or files.
- Preserve all earlier mappings and repair history, keep deferred records excluded, and support repair-then-mapping upgrades with exact prerequisite metadata.

## [0.21.0] - 2026-11-18

### Changed
- Add gated identities for the 1981 Moldvay Basic Rulebook and the 1987 In Search of Adventure compilation, with a separate exact-before-value year repair.
- Expose thirteen OD&D/Basic holds as read-only PDF reviews and provide independent Basic-only and standalone-PDF repair selectors without selecting deferred repairs.

## [0.20.0] - 2026-11-18

### Changed
- Add three official fifth-edition standalone PDF identities with explicitly namespaced DMs Guild identifiers, exact source checks, and separate opt-in identifier repair and catalog mapping approvals.
- Add PDF-only repair selection so deferred AD&D proposals stay unchecked; preserve titles, filenames, links, private collection data, indexes, and all prior approvals.

## [0.19.0] - 2026-11-18

### Changed
- Add nineteen opt-in AD&D 2e metadata proposals with exact before-value guards and a separate narrowly validated repair profile; preserve the original thirty-five repairs and all catalog mappings.
- Prioritize pending metadata reviews, collapse completed history, and provide direct linked-PDF inspection before explicit backup-backed approval.

## [0.18.0] - 2026-11-18

### Changed
- Add forty-six reviewed AD&D 2e whole-product identities to both reconciliation-gated catalogs, preserving all 405 prior entries and the 100-entry approval limit.
- Keep the 19 repair-first records and 84 review holds separate; preserve local book/release data, repair history, files, and indexes through backup-backed mapping approval.

## [0.17.0] - 2026-11-18

### Changed
- Add seventeen reviewed AD&D 1e whole-product identities to both reconciliation-gated catalogs, preserving all 388 prior entries and the 100-entry approval limit.
- Keep the five proposed metadata corrections and 25 review holds separate; preserve local book/release data, repair history, files, and indexes through backup-backed mapping approval.

## [0.16.1] - 2026-11-17

### Changed
- Show ready catalog mappings first, keep blocked entries visible, and collapse completed mapping history by default.

## [0.16.0] - 2026-11-17

### Changed
- Add eleven reviewed Basic D&D whole-product identities to both reconciliation-gated catalogs, preserving all 377 prior entries and the 100-entry approval limit.

## [0.15.0] - 2026-11-17

### Changed
- Add 35 reviewed, reconciliation-gated third-edition catalog entries, correctly recognize verified Paizo product numbers, and preserve the prerequisite metadata-repair workflow for skipped-version upgrades.

## [0.14.0] - 2026-11-17

### Changed
- Add opt-in, backup-backed third-edition metadata repairs with exact before-value checks, admin review, persistent repair history, and preservation of IDs, files, personal data, and catalog mappings.

## [0.13.0] - 2026-11-17

### Changed
- Add eight verified remaining Basic D&D and AD&D 2e entries to the gated reconciliation catalog, preserving all 334 prior entries
- Keep strict metadata checks and the 100-entry transaction limit while testing both the smaller batch and full-limit UI flow

## [0.12.0] - 2026-11-17

### Changed
- Add 100 reviewed Basic D&D and AD&D books to reconciliation and the gated startup catalog, bringing the cumulative batch to 334 entries
- Verify preservation of all 234 existing approvals and full-limit bulk application against the latest diagnostic

## [0.11.0] - 2026-11-17

### Changed
- Add 100 verified AD&D 1e and 2e books to reconciliation and the gated startup catalog while preserving all 134 prior entries
- Verify a full 100-mapping transaction with one backup and safe multi-transaction upgrades without changing the existing limit

## [0.10.0] - 2026-11-17

### Changed
- Add 50 verified AD&D 2e sourcebooks and adventures to both reconciliation and the gated startup catalog, retaining 84 prior approvals
- Verify skipped-version reconciliation above 100 cumulative entries using separately confirmed, backup-backed transactions without raising the per-request limit

## [0.9.0] - 2026-11-17

### Changed
- Add 50 verified AD&D 2e adventures to reconciliation and the gated startup catalog in one release, preserving all 34 prior approvals
- Retain backup-backed atomic mapping, local IDs and personal data, and skip unapproved entries without creating duplicates

## [0.8.0] - 2026-11-17

### Changed
- Promote 34 reviewed adventures into the shared startup catalog while retaining reconciliation gates and approved local identities
- Keep unapproved entries and fresh installations gated; preserve existing records, deletion markers, and PDF indexes on restart

## [0.7.0] - 2026-11-17

### Changed
- Add bulk selection, selection counts, and visible in-progress status to catalog reconciliation with up to 100 mappings per backup-backed transaction
- Expand the reviewed Basic D&D reconciliation batch by 22 adventures while retaining all existing mappings

## [0.6.3] - 2026-11-17

### Changed
- Add five verified Basic D&D adventures to the opt-in reconciliation batch, preserving all seven previously approved mappings

## [0.6.2] - 2026-11-17

### Changed
- Expand the opt-in catalog reconciliation batch with five verified Basic D&D adventures while retaining existing mappings

## [0.6.1] - 2026-11-17

### Changed
- Fix Docker builds by including the catalog pilot manifest in the build context

## [0.6.0] - 2026-11-17

### Changed
- Add opt-in reviewed catalog pilot mappings with automatic database backups and stale-preview protection
- Preserve local IDs and personal data across seeding and mapped-record deletion; recognize compound product codes

## [0.5.0] - 2026-11-17

### Changed
- Add an admin-only read-only catalog reconciliation preview and ID-bearing diagnostic export
- Preserve all local records and omit stored PDF/cover paths, notes, indexed text, and file contents from diagnostics

## [0.4.0] - 2026-11-17

### Changed
- Add Has No Linked PDF filtering to My Collection, with bookmark persistence and per-release behavior when showing every release separately.
- Add Current filtered view CSV export using the active collection filters, sort order, and release visibility options while preserving existing inventory exports.

## [0.3.0] - 2026-11-17

### Changed
- Add publisher filtering and sorting, including books with no publisher set; preserve selections in bookmarked views and refresh publisher choices after edits.

## [0.2.0] - 2026-11-17

### Added
- A single version source, release preparation/check commands, and a documented Git-tagged release workflow.
- Release notes accessible from Help & About.
- Regression tests for collection persistence, PDF indexing, database connections, and frontend behavior.

### Fixed
- Deleted catalog books and releases no longer return after reseeding.
- Explicit shelf-default choices survive catalog updates without creating duplicate defaults.
- Forced PDF reindex requests made during processing retain their force flag.
- Bookmarked sort directions survive reloads.
- Database connections close after success, rollback, setup failures, and commit failures.

### Changed
- PDF covers render outside database write transactions, preserving uploads made during rendering.
- Box-content queries and PDF indexing queue writes are batched.
- Cover-size rendering is coalesced per animation frame.
- PDF status polling slows when idle, paused, or offline and stops in hidden tabs.
- Direct runtime dependencies are pinned while retaining Python 3.10 support.
- Removed unused code and stale styles; refreshed help text and catalog counts.

## [0.1.0] - 2026-11-15

### Added
- Initial displayed app version and Help & About dialog.
- Baseline collection browsing, editing, PDF linking, and Docker OCR worker support.
