# D&D Collection Tracker

**A self-hosted bookshelf for your Dungeons & Dragons collection.** Browse by edition, track the specific printings you own, link and search inside your own PDFs, and share a read-only view with your group.

[![Live Demo](https://img.shields.io/badge/demo-dnd--demo.hematic.net-2c6e4f)](https://dnd-demo.hematic.net/)
[![Docker Hub](https://img.shields.io/docker/v/hematic/dnd-collection-tracker?sort=semver&label=docker)](https://hub.docker.com/r/hematic/dnd-collection-tracker)
[![License](https://img.shields.io/github/license/hematic/dnd-collection-tracker)](LICENSE)
[![Release Notes](https://img.shields.io/badge/changelog-release%20notes-555)](CHANGELOG.md)

![A populated 5e (2014) shelf showing book covers, boxed sets, and physical and PDF ownership badges](./docs/media/populated-shelves.png)

*Try the read-only [live demo](https://dnd-demo.hematic.net/) to explore the full catalog of **1,387 books and sets across 1,521 releases** (OD&D through the 2024 rules, plus edition-independent companions).*

## Highlights

- **Browse & filter effortlessly:** Switch between **Shelves**, **Grid**, and **Table** views with an edition jump bar, active filter chips, `/` search, bookmarkable URLs, and filters for edition, book type, level range, setting, series, year, publisher, and ownership. → [Browsing & managing](docs/guide/browsing.md)
- **Track printings, box sets & page bookmarks:** Track physical and PDF ownership per printing, group books into box sets, follow numbered series, save clickable `#page=N` PDF bookmarks, and bulk-edit in Select mode. → [Browsing & managing](docs/guide/browsing.md#tracking-printings-covers--pdf-bookmarks)
- **Batch-import your PDF library:** Scan an existing folder of PDFs without moving or modifying files, review suggested matches, and link them in batches. → [Import a PDF library](docs/guide/pdf-import.md)
- **Full-text PDF search with local OCR:** Search inside your linked PDFs by word or exact phrase, filter by edition, book type, or setting, jump straight to matching pages, and export matches to CSV. → [Search inside PDFs](docs/guide/pdf-search.md)
- **Export, back up & audit:** Export filtered or inventory CSVs, download/restore one-click JSON backups, and check linked PDFs for missing or duplicate files. → [Back up and restore](docs/hosting/backup.md)
- **Self-hosted or local, zero cloud lock-in:** Single SQLite database, hardened read-only Docker containers (amd64 & arm64), optional built-in OIDC login (Pocket ID, Authentik, Authelia, Keycloak) or reverse-proxy auth, tiered **Access Groups** to scope readers to specific editions/types/tags/books, and an interactive OpenAPI reference at `/api/docs`. → [Docker hosting](docs/hosting/docker.md) · [Reverse proxy and login](docs/hosting/reverse-proxy.md)

## Quick start

Run locally with Docker (Engine 28+ or current Docker Desktop):

```sh
mkdir -p dnd-tracker/pdfs
cd dnd-tracker
curl -fLO https://raw.githubusercontent.com/hematic/dnd-collection-tracker/main/compose.local.yml
docker compose -f compose.local.yml up -d
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) and drop your PDFs in `./pdfs`.

> **Local only:** `compose.local.yml` has no login. For a shared server or remote access, follow [Docker hosting](docs/hosting/docker.md#authenticated-setup) and [Reverse proxy and login](docs/hosting/reverse-proxy.md). Prefer running without Docker? See [Running without Docker](docs/hosting/local.md).

## Documentation

### Using the app

| Guide | What it covers |
|---|---|
| [Browsing & managing](docs/guide/browsing.md) | Views, filters, series, box sets, page bookmarks, bulk edits, branding, exports, link health check, screenshots |
| [Import a PDF library](docs/guide/pdf-import.md) | Scanning an existing PDF folder, match tiers, reviewing and batch-linking |
| [Search inside PDFs](docs/guide/pdf-search.md) | Full-text search, Book Type/Setting/Edition filters, OCR worker controls, CSV export |

### Hosting & reference

| Guide | What it covers |
|---|---|
| [Docker hosting](docs/hosting/docker.md) | Local and authenticated Compose setups, updating, health checks, security hardening, troubleshooting |
| [Reverse proxy and login](docs/hosting/reverse-proxy.md) | Built-in OIDC (Pocket ID & others), tiered Access Groups, proxy forward auth, and Traefik / Caddy / nginx examples |
| [Configuration reference](docs/hosting/configuration.md) | Every environment variable and its default |
| [Back up and restore](docs/hosting/backup.md) | Full `/data` backups, portable JSON backups, and restoring |
| [Running without Docker](docs/hosting/local.md) | `run.bat` on Windows, or Python on macOS and Linux |
| [The catalog](docs/reference/catalog.md) | Adding books, how catalog updates preserve your data, book type definitions, change logs |
| [API reference](docs/reference/api.md) | Live Scalar (`/api/docs`), ReDoc (`/redoc`), Swagger (`/docs`), OpenAPI schema, and `curl` examples |
| [Release notes](CHANGELOG.md) | Full version history |

---

*The built-in catalog ships with bibliographic metadata only—no PDFs or cover art. Bring PDFs you've purchased, for example from DMs Guild or DriveThruRPG. Unofficial fan project, not affiliated with or endorsed by Wizards of the Coast. Dungeons & Dragons and D&D are trademarks of Wizards of the Coast LLC.*
