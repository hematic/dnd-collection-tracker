"""JSON export and restore of user-owned collection data."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from . import covers, db, pdf_indexer, settings
from .version import APP_VERSION

FORMAT = "dnd-collection-tracker-backup"
VERSION = 1
MAX_IMPORT_BYTES = 20 * 1024 * 1024


def export_user_data() -> dict[str, Any]:
    """Export all user-owned data (edits, custom books/releases, ownership, notes, PDF links, deletions)."""
    with db.connect(read_only=True) as conn:
        user_works = [
            dict(row)
            for row in conn.execute(
                "SELECT id, title, edition, book_type, first_year, setting, module, level_min, level_max, "
                "series, series_order, page_count, store_url, notes, primary_release_override, parent_id, source "
                "FROM work WHERE source = 'user' ORDER BY id"
            )
        ]
        catalog_work_overrides = [
            {
                "id": row["id"],
                "source": "catalog",
                "notes": row["notes"],
                "primary_release_override": row["primary_release_override"],
                **({"module": ""} if row["module"] == "" else {}),
            }
            for row in conn.execute(
                "SELECT id, notes, primary_release_override, module FROM work "
                "WHERE source = 'catalog' AND ("
                "TRIM(COALESCE(notes, '')) != '' OR primary_release_override = 1 OR module = ''"
                ") ORDER BY id"
            )
        ]

        user_releases = [
            dict(row)
            for row in conn.execute(
                "SELECT id, work_id, release_kind, label, year, publisher, product_code, isbn, "
                "is_primary, pdf_path, owned_physical, owned_pdf, "
                "copy_condition, price_paid, acquired_from, acquired_date, notes, source "
                "FROM release WHERE source = 'user' ORDER BY id"
            )
        ]
        catalog_release_overrides = [
            {
                "id": row["id"],
                "work_id": row["work_id"],
                "source": "catalog",
                "is_primary": row["is_primary"],
                "pdf_path": row["pdf_path"],
                "owned_physical": row["owned_physical"],
                "owned_pdf": row["owned_pdf"],
                "copy_condition": row["copy_condition"],
                "price_paid": row["price_paid"],
                "acquired_from": row["acquired_from"],
                "acquired_date": row["acquired_date"],
                "notes": row["notes"],
            }
            for row in conn.execute(
                "SELECT r.id, r.work_id, r.is_primary, r.pdf_path, r.owned_physical, r.owned_pdf, "
                "r.copy_condition, r.price_paid, r.acquired_from, r.acquired_date, r.notes "
                "FROM release r JOIN work w ON w.id = r.work_id "
                "WHERE r.source = 'catalog' AND ("
                "r.owned_physical = 1 OR r.owned_pdf = 1 OR r.pdf_path IS NOT NULL "
                "OR TRIM(COALESCE(r.notes, '')) != '' "
                "OR TRIM(COALESCE(r.copy_condition, '')) != '' "
                "OR TRIM(COALESCE(r.price_paid, '')) != '' "
                "OR TRIM(COALESCE(r.acquired_from, '')) != '' "
                "OR TRIM(COALESCE(r.acquired_date, '')) != '' "
                "OR w.primary_release_override = 1"
                ") ORDER BY r.id"
            )
        ]

        deletions = [
            {"entity_type": row["entity_type"], "entity_id": row["entity_id"]}
            for row in conn.execute(
                "SELECT entity_type, entity_id FROM catalog_deletion ORDER BY entity_type, entity_id"
            )
        ]
        bookmarks = [
            {"release_id": row["release_id"], "page_number": row["page_number"], "label": row["label"]}
            for row in conn.execute(
                "SELECT release_id, page_number, label FROM pdf_bookmark ORDER BY release_id, page_number, id"
            )
        ]
        tags = [
            {"work_id": row["work_id"], "tag": row["tag"]}
            for row in conn.execute(
                "SELECT work_id, tag FROM work_tag ORDER BY work_id, tag COLLATE NOCASE"
            )
        ]
        brand_row = conn.execute(
            "SELECT value FROM app_setting WHERE key = 'brand_title'"
        ).fetchone()

    return {
        "format": FORMAT,
        "version": VERSION,
        "app_version": APP_VERSION,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **({"brand_title": brand_row["value"]} if brand_row is not None else {}),
        "works": [*user_works, *catalog_work_overrides],
        "releases": [*user_releases, *catalog_release_overrides],
        "deletions": deletions,
        "bookmarks": bookmarks,
        "tags": tags,
    }


def _check_opt_int(value: Any, name: str, lo: int, hi: int, ctx: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not (lo <= value <= hi):
        raise ValueError(f"Invalid {name} {value!r} for {ctx}")
    return value


def _validate_payload(payload: Any) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict]]:
    if not isinstance(payload, dict):
        raise ValueError("Backup file must contain a JSON object")
    if payload.get("format") != FORMAT:
        raise ValueError("Not a D&D Collection Tracker backup file")
    if payload.get("version") != VERSION:
        raise ValueError(f"Unsupported backup format version: {payload.get('version')!r}")

    works = payload.get("works", [])
    releases = payload.get("releases", [])
    deletions = payload.get("deletions", [])
    bookmarks = payload.get("bookmarks", [])
    tags = payload.get("tags", [])
    if (
        not isinstance(works, list)
        or not isinstance(releases, list)
        or not isinstance(deletions, list)
        or not isinstance(bookmarks, list)
        or not isinstance(tags, list)
    ):
        raise ValueError("Backup lists (works, releases, deletions, bookmarks, tags) must be JSON arrays")

    for w in works:
        if not isinstance(w, dict) or not isinstance(w.get("id"), str) or not w["id"].strip():
            raise ValueError("Every work entry must have a non-empty string id")
        if w.get("source") == "user":
            ctx = f"work {w['id']!r}"
            if not isinstance(w.get("title"), str) or not w["title"].strip():
                raise ValueError(f"Work {w['id']!r} is missing a title")
            if w.get("edition") not in db.EDITIONS:
                raise ValueError(f"Unknown edition {w.get('edition')!r} for {ctx}")
            if w.get("book_type") not in db.BOOK_TYPES:
                raise ValueError(f"Unknown book type {w.get('book_type')!r} for {ctx}")
            _check_opt_int(w.get("first_year"), "first_year", 1900, 2100, ctx)
            lmin = _check_opt_int(w.get("level_min"), "level_min", 0, 50, ctx)
            lmax = _check_opt_int(w.get("level_max"), "level_max", 0, 50, ctx)
            if lmax is not None and lmin is None:
                raise ValueError(f"level_max requires level_min for {ctx}")
            if lmin is not None and lmax is not None and lmax < lmin:
                raise ValueError(f"level_max must be >= level_min for {ctx}")
            sorder = _check_opt_int(w.get("series_order"), "series_order", 1, 999, ctx)
            series = w.get("series")
            if sorder is not None and (not isinstance(series, str) or not series.strip()):
                raise ValueError(f"series_order requires a series name for {ctx}")
            _check_opt_int(w.get("page_count"), "page_count", 1, 99999, ctx)
            store_url = w.get("store_url")
            if store_url is not None:
                if not isinstance(store_url, str):
                    raise ValueError(f"Invalid store_url for {ctx}")
                u = store_url.strip()
                if u:
                    parsed = urlsplit(u)
                    if parsed.scheme != "https" or not parsed.netloc:
                        raise ValueError(f"store_url must be an https:// URL for {ctx}")

    for r in releases:
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("id"), str)
            or not r["id"].strip()
            or not isinstance(r.get("work_id"), str)
            or not r["work_id"].strip()
        ):
            raise ValueError("Every release entry must have non-empty string id and work_id")
        if r.get("source") == "user":
            kind = r.get("release_kind") or "Original"
            if kind not in db.RELEASE_KINDS:
                raise ValueError(f"Unknown release kind {kind!r} for release {r['id']!r}")
            _check_opt_int(r.get("year"), "year", 1900, 2100, f"release {r['id']!r}")

    for d in deletions:
        if (
            not isinstance(d, dict)
            or d.get("entity_type") not in ("work", "release")
            or not isinstance(d.get("entity_id"), str)
            or not d["entity_id"].strip()
        ):
            raise ValueError("Invalid deletion entry in backup")

    for bm in bookmarks:
        if (
            not isinstance(bm, dict)
            or not isinstance(bm.get("release_id"), str)
            or not bm["release_id"].strip()
            or not isinstance(bm.get("label"), str)
            or not bm["label"].strip()
        ):
            raise ValueError("Invalid bookmark entry in backup")
        _check_opt_int(bm.get("page_number"), "page_number", 1, 99999, f"bookmark on {bm['release_id']!r}")
        if bm.get("page_number") is None:
            raise ValueError(f"Missing page_number for bookmark on {bm['release_id']!r}")

    for t in tags:
        if (
            not isinstance(t, dict)
            or not isinstance(t.get("work_id"), str)
            or not t["work_id"].strip()
            or not isinstance(t.get("tag"), str)
            or not t["tag"].strip()
        ):
            raise ValueError("Invalid tag entry in backup")

    return works, releases, deletions, bookmarks, tags


def _safe_pdf_path(raw: Any) -> tuple[str | None, bool]:
    """Return (stored_path, skipped). Rejects non-PDF paths and paths outside PDF_ROOT."""
    if not raw or not isinstance(raw, str):
        return None, False
    raw = raw.strip()
    if not raw:
        return None, False
    if raw.startswith(settings.LIBRARY_PREFIX) and not settings.PDF_ROOT:
        rel = raw[len(settings.LIBRARY_PREFIX):]
        parts = rel.split("/") if rel else []
        if not parts or any(p in ("", ".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
            return None, True
        if not parts[-1].lower().endswith(".pdf"):
            return None, True
        return raw, False
    if settings.local_path(raw) is None:
        return None, True
    return raw, False


def import_user_data(payload: Any) -> dict[str, int]:
    """Merge a JSON backup into the current database inside a single transaction."""
    works, releases, deletions, bookmarks, tags = _validate_payload(payload)
    works_applied = 0
    releases_applied = 0
    deletions_applied = 0
    bookmarks_applied = 0
    tags_applied = 0
    skipped_pdf_paths = 0

    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        redirects = dict(conn.execute("SELECT old_id, work_id FROM catalog_work_redirect"))

        def resolve_work(wid: str) -> str:
            return redirects.get(wid, wid)

        # Insert/update top-level works before child works so parent_id foreign keys succeed.
        ordered_works = sorted(works, key=lambda w: bool(w.get("parent_id")))
        for w in ordered_works:
            wid = resolve_work(w["id"])
            if w.get("source") == "user":
                parent_id = resolve_work(w["parent_id"]) if w.get("parent_id") else None
                if parent_id == wid:
                    parent_id = None
                elif parent_id:
                    parent_row = conn.execute("SELECT parent_id FROM work WHERE id = ?", (parent_id,)).fetchone()
                    if (
                        parent_row is None
                        or parent_row["parent_id"] is not None
                        or conn.execute("SELECT 1 FROM work WHERE parent_id = ?", (wid,)).fetchone()
                    ):
                        parent_id = None
                conn.execute(
                    """INSERT INTO work (
                           id, title, edition, book_type, first_year, setting, module, level_min, level_max,
                           series, series_order, page_count, store_url, notes, primary_release_override, parent_id, source
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')
                       ON CONFLICT(id) DO UPDATE SET
                           title = excluded.title,
                           edition = excluded.edition,
                           book_type = excluded.book_type,
                           first_year = excluded.first_year,
                           setting = excluded.setting,
                           module = excluded.module,
                           level_min = excluded.level_min,
                           level_max = excluded.level_max,
                           series = excluded.series,
                           series_order = excluded.series_order,
                           page_count = excluded.page_count,
                           store_url = excluded.store_url,
                           notes = excluded.notes,
                           primary_release_override = excluded.primary_release_override,
                           parent_id = excluded.parent_id,
                           source = 'user'""",
                    (
                        wid,
                        w["title"].strip(),
                        w["edition"],
                        w["book_type"],
                        w.get("first_year"),
                        w.get("setting"),
                        w.get("module"),
                        w.get("level_min"),
                        w.get("level_max"),
                        w.get("series"),
                        w.get("series_order"),
                        w.get("page_count"),
                        (w.get("store_url") or "").strip() or None,
                        w.get("notes"),
                        int(bool(w.get("primary_release_override"))),
                        parent_id,
                    ),
                )
                works_applied += 1
            else:
                updates = ["notes = ?", "primary_release_override = ?"]
                params: list[Any] = [w.get("notes"), int(bool(w.get("primary_release_override")))]
                if "module" in w and w["module"] == "":
                    updates.append("module = ''")
                params.append(wid)
                cur = conn.execute(f"UPDATE work SET {', '.join(updates)} WHERE id = ?", params)
                if cur.rowcount:
                    works_applied += 1

        for r in releases:
            wid = resolve_work(r["work_id"])
            if not conn.execute("SELECT 1 FROM work WHERE id = ?", (wid,)).fetchone():
                continue
            rid = r["id"]
            existing = conn.execute("SELECT pdf_path FROM release WHERE id = ?", (rid,)).fetchone()
            pdf_path, skipped = _safe_pdf_path(r.get("pdf_path"))
            if skipped:
                skipped_pdf_paths += 1
                # Preserve any already-linked valid PDF on this machine if the backup path was rejected.
                pdf_path = existing["pdf_path"] if existing else None

            if r.get("source") == "user":
                conn.execute(
                    """INSERT INTO release (
                           id, work_id, release_kind, label, year, publisher, product_code, isbn,
                           is_primary, pdf_path, owned_physical, owned_pdf,
                           copy_condition, price_paid, acquired_from, acquired_date, notes, source
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')
                       ON CONFLICT(id) DO UPDATE SET
                           work_id = excluded.work_id,
                           release_kind = excluded.release_kind,
                           label = excluded.label,
                           year = excluded.year,
                           publisher = excluded.publisher,
                           product_code = excluded.product_code,
                           isbn = excluded.isbn,
                           is_primary = excluded.is_primary,
                           pdf_path = excluded.pdf_path,
                           owned_physical = excluded.owned_physical,
                           owned_pdf = excluded.owned_pdf,
                           copy_condition = excluded.copy_condition,
                           price_paid = excluded.price_paid,
                           acquired_from = excluded.acquired_from,
                           acquired_date = excluded.acquired_date,
                           notes = excluded.notes,
                           source = 'user'""",
                    (
                        rid,
                        wid,
                        r.get("release_kind") or "Original",
                        r.get("label"),
                        r.get("year"),
                        r.get("publisher"),
                        r.get("product_code"),
                        r.get("isbn"),
                        int(bool(r.get("is_primary"))),
                        pdf_path,
                        int(bool(r.get("owned_physical"))),
                        int(bool(r.get("owned_pdf"))),
                        r.get("copy_condition"),
                        r.get("price_paid"),
                        r.get("acquired_from"),
                        r.get("acquired_date"),
                        r.get("notes"),
                    ),
                )
                releases_applied += 1
            else:
                cur = conn.execute(
                    "UPDATE release SET owned_physical = ?, owned_pdf = ?, pdf_path = ?, "
                    "copy_condition = ?, price_paid = ?, acquired_from = ?, acquired_date = ?, "
                    "notes = ?, is_primary = ? WHERE id = ? AND work_id = ?",
                    (
                        int(bool(r.get("owned_physical"))),
                        int(bool(r.get("owned_pdf"))),
                        pdf_path,
                        r.get("copy_condition"),
                        r.get("price_paid"),
                        r.get("acquired_from"),
                        r.get("acquired_date"),
                        r.get("notes"),
                        int(bool(r.get("is_primary"))),
                        rid,
                        wid,
                    ),
                )
                if cur.rowcount:
                    releases_applied += 1

            if existing and existing["pdf_path"] != pdf_path:
                pdf_indexer.clear_release_index(conn, rid)

        for d in deletions:
            etype, eid = d["entity_type"], d["entity_id"]
            conn.execute(
                "INSERT OR IGNORE INTO catalog_deletion (entity_type, entity_id) VALUES (?, ?)",
                (etype, eid),
            )
            if etype == "work":
                for row in conn.execute("SELECT id FROM release WHERE work_id = ?", (eid,)).fetchall():
                    covers.remove(row["id"])
                conn.execute("DELETE FROM release WHERE work_id = ?", (eid,))
                conn.execute("UPDATE work SET parent_id = NULL WHERE parent_id = ?", (eid,))
                conn.execute("DELETE FROM work WHERE id = ?", (eid,))
            else:
                rel = conn.execute("SELECT work_id, is_primary FROM release WHERE id = ?", (eid,)).fetchone()
                if rel:
                    count = conn.execute(
                        "SELECT COUNT(*) FROM release WHERE work_id = ?", (rel["work_id"],)
                    ).fetchone()[0]
                    if count > 1:
                        covers.remove(eid)
                        conn.execute("DELETE FROM release WHERE id = ?", (eid,))
                        if rel["is_primary"]:
                            replacement = conn.execute(
                                "SELECT id FROM release WHERE work_id = ? ORDER BY year, id LIMIT 1",
                                (rel["work_id"],),
                            ).fetchone()
                            if replacement:
                                db.set_primary_release(conn, rel["work_id"], replacement["id"])
            deletions_applied += 1

        for bm in bookmarks:
            rid = bm["release_id"]
            if not conn.execute("SELECT 1 FROM release WHERE id = ?", (rid,)).fetchone():
                continue
            label = bm["label"].strip()[:120]
            page = bm["page_number"]
            if not conn.execute(
                "SELECT 1 FROM pdf_bookmark WHERE release_id = ? AND page_number = ? AND label = ?",
                (rid, page, label),
            ).fetchone():
                conn.execute(
                    "INSERT INTO pdf_bookmark (release_id, page_number, label) VALUES (?, ?, ?)",
                    (rid, page, label),
                )
            bookmarks_applied += 1

        for t in tags:
            wid = resolve_work(t["work_id"])
            if not conn.execute("SELECT 1 FROM work WHERE id = ?", (wid,)).fetchone():
                continue
            tag = " ".join(t["tag"].split())[:40]
            if not tag:
                continue
            conn.execute("INSERT OR IGNORE INTO work_tag (work_id, tag) VALUES (?, ?)", (wid, tag))
            tags_applied += 1

        if "brand_title" in payload:
            bt = payload["brand_title"]
            if bt is None:
                conn.execute("DELETE FROM app_setting WHERE key = 'brand_title'")
            elif isinstance(bt, str):
                conn.execute(
                    "INSERT INTO app_setting (key, value) VALUES ('brand_title', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (bt.strip()[:80],),
                )

    return {
        "works_applied": works_applied,
        "releases_applied": releases_applied,
        "deletions_applied": deletions_applied,
        "bookmarks_applied": bookmarks_applied,
        "tags_applied": tags_applied,
        "skipped_pdf_paths": skipped_pdf_paths,
    }
