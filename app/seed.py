"""Idempotent import of data/catalog.json into SQLite.

Catalog format (compact on purpose so it is easy to hand-edit):

    {"works": [
       {"id": "1e-phb", "title": "Players Handbook", "edition": "AD&D 1e",
        "type": "Core Rulebook", "year": 1978, "code": "2010", "setting": null,
        "module": "B2", "module_aliases": ["M1"],       # optional, searchable
        "description": "One-line summary.",             # optional, shown in book details
        "releases": [                                  # optional
           {"key": "orig", "kind": "Original", "label": "...", "year": 1978,
            "code": "2010", "isbn": "...", "publisher": "TSR", "primary": true},
           {"key": "2012", "kind": "Premium Reprint", "year": 2012}
        ]}
    ]}

A boxed set may list the books inside it:

        "contents": [{"title": "Sigil and the Outlands", "type": "Campaign Setting"}, ...]

Each becomes its own work (id "<box id>--<slug>", parent_id = the box) with the
box's edition/year/setting unless overridden, so it can have its own PDF/cover.

"retired" lists ids of works dropped from the catalog. Their rows are removed from
existing collections only if untouched: no PDF, cover, owned flag, note, user edit,
user-added release, mapping, or child book.

If "releases" is omitted a single Original release is created from the work's
year/code. Release ids are "<work id>--<key>". Re-running the seed updates
catalog fields only; user fields (PDF path, cover, owned flags, notes) are kept.
A blank setting is filled from the catalog even on edited or mapped books.
Deleted entries and explicitly chosen shelf defaults are also preserved.
An empty collection with no deletion or approval history receives the full catalog.
On subsequent imports, entries marked requires_reconciliation reuse approved
mappings but do not create unapproved books or releases. Releases may also be
gated individually. preserve_existing_bibliography prevents updates to existing
work/release rows while still allowing permitted inserts on fresh collections.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from . import db

CATALOG = db.CATALOG_PATH
CATALOG_HASH_KEY = "catalog_sha256"


def _default_publisher(year: int | None) -> str:
    if year is None:
        return ""
    return "TSR" if year <= 1997 else "Wizards of the Coast"


def _expand(work: dict) -> list[dict]:
    rels = work.get("releases") or [{"key": "orig", "kind": "Original", "primary": True}]
    if not any(r.get("primary") for r in rels):
        rels[0]["primary"] = True
    out = []
    for i, r in enumerate(rels):
        year = r.get("year", work.get("year"))
        out.append(
            {
                "id": f"{work['id']}--{r.get('key') or i}",
                "work_id": work["id"],
                "release_kind": r.get("kind", "Original"),
                "label": r.get("label"),
                "year": year,
                "publisher": r.get("publisher") or work.get("publisher") or _default_publisher(year),
                "product_code": r.get("code", work.get("code") if r.get("kind", "Original") == "Original" else None),
                "isbn": r.get("isbn"),
                "is_primary": 1 if r.get("primary") else 0,
                **({"requires_reconciliation": True} if r.get("requires_reconciliation") else {}),
            }
        )
    return out


def _flatten(works: list[dict]) -> list[dict]:
    out = []
    for w in works:
        out.append(w)
        for c in w.get("contents") or []:
            key = c.get("key") or re.sub(r"[^a-z0-9]+", "-", c["title"].lower()).strip("-")
            out.append({
                "id": f"{w['id']}--{key}",
                "title": c["title"],
                "edition": c.get("edition", w["edition"]),
                "type": c.get("type", "Sourcebook"),
                "year": c.get("year", w.get("year")),
                "code": c.get("code"),
                "setting": c.get("setting", w.get("setting")),
                **({"module": c["module"]} if c.get("module") else {}),
                **({"module_aliases": c["module_aliases"]} if c.get("module_aliases") else {}),
                **({"level_min": c["level_min"]} if c.get("level_min") is not None else {}),
                **({"level_max": c["level_max"]} if c.get("level_max") is not None else {}),
                **({"series": c["series"]} if c.get("series") else {}),
                **({"series_order": c["series_order"]} if c.get("series_order") is not None else {}),
                **({"pages": c["pages"]} if c.get("pages") is not None else {}),
                **({"store_url": c["store_url"]} if c.get("store_url") else {}),
                **({"description": c["description"]} if c.get("description") else {}),
                "publisher": c.get("publisher", w.get("publisher")),
                "parent_id": w["id"],
                "requires_reconciliation": w.get("requires_reconciliation", False),
                "preserve_existing_bibliography": c.get("preserve_existing_bibliography", False),
            })
    return out


def _remove_retired(conn: sqlite3.Connection, retired: list[str]) -> None:
    """Delete untouched copies of works the catalog no longer carries."""
    for work_id in retired:
        conn.execute(
            """DELETE FROM work WHERE id = ? AND source = 'catalog' AND TRIM(COALESCE(notes, '')) = ''
                 AND primary_release_override = 0
                 AND NOT EXISTS (SELECT 1 FROM work c WHERE c.parent_id = work.id)
                 AND NOT EXISTS (SELECT 1 FROM catalog_work_mapping m WHERE m.local_id = work.id)
                 AND NOT EXISTS (SELECT 1 FROM catalog_work_redirect d WHERE d.work_id = work.id)
                 AND NOT EXISTS (
                     SELECT 1 FROM release r WHERE r.work_id = work.id AND (
                         r.source <> 'catalog' OR r.pdf_path IS NOT NULL OR r.cover_path IS NOT NULL
                         OR r.owned_physical OR r.owned_pdf OR TRIM(COALESCE(r.notes, '')) <> ''
                         OR EXISTS (SELECT 1 FROM catalog_release_mapping m WHERE m.local_id = r.id)))""",
            (work_id,),
        )


def seed(path: Path | None = None, *, skip_if_unchanged: bool = False) -> tuple[int, int]:
    path = CATALOG if path is None else path
    if not path.exists():
        return 0, 0
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if skip_if_unchanged:
        with db.connect(read_only=True) as conn:
            row = conn.execute(
                "SELECT value FROM app_setting WHERE key = ?",
                (CATALOG_HASH_KEY,),
            ).fetchone()
            if row and row["value"] == digest and conn.execute("SELECT 1 FROM work LIMIT 1").fetchone():
                return 0, 0
    data = json.loads(raw.decode("utf-8"))
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        fresh = not any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in (
            "work", "release", "catalog_deletion", "catalog_work_mapping",
            "catalog_release_mapping", "catalog_metadata_repair", "catalog_copy_repair", "catalog_work_redirect",
        ))
        _remove_retired(conn, data.get("retired", []))
        counts = seed_catalog(conn, data["works"], fresh_installation=fresh)
        conn.execute(
            "INSERT INTO app_setting (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (CATALOG_HASH_KEY, digest),
        )
        return counts


def seed_catalog(conn: sqlite3.Connection, catalog_works: list[dict], *,
                 fresh_installation: bool = False) -> tuple[int, int]:
    """Seed within the caller's transaction, resolving approved local identities."""
    works = _flatten(catalog_works)
    n_work, n_rel = 0, 0
    work_mappings = dict(conn.execute("SELECT catalog_id, local_id FROM catalog_work_mapping"))
    release_mappings = dict(conn.execute("SELECT catalog_id, local_id FROM catalog_release_mapping"))
    deleted = {"work": set(), "release": set()}
    for row in conn.execute("SELECT entity_type, entity_id FROM catalog_deletion"):
        deleted[row["entity_type"]].add(row["entity_id"])
    primary_overrides = {
        row["id"] for row in conn.execute(
            "SELECT id FROM work WHERE primary_release_override = 1"
        )
    }
    for w in works:
        local_id = work_mappings.get(w["id"], w["id"])
        if w["id"] in deleted["work"] or local_id in deleted["work"]:
            continue
        existing = conn.execute("SELECT id FROM work WHERE id = ?", (local_id,)).fetchone()
        if (w.get("requires_reconciliation") and not fresh_installation
                and w["id"] not in work_mappings and not existing):
            continue
        if w["id"] in work_mappings:
            if not existing:
                raise ValueError("Mapped local work no longer exists")
            if local_id != w["id"] and conn.execute("SELECT 1 FROM work WHERE id = ?", (w["id"],)).fetchone():
                raise ValueError("Both canonical and mapped local work exist; manual review required")
        else:
            parent_id = w.get("parent_id")
            local_parent = work_mappings.get(parent_id, parent_id)
            if parent_id in deleted["work"] or local_parent in deleted["work"]:
                local_parent = None
            conn.execute(
                """INSERT INTO work (id, title, edition, book_type, first_year, setting, parent_id, module,
                                     level_min, level_max, series, series_order, page_count, store_url, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'catalog')
                   ON CONFLICT(id) DO UPDATE SET
                     title=excluded.title, edition=excluded.edition,
                     book_type=excluded.book_type, first_year=excluded.first_year,
                     module=COALESCE(excluded.module, work.module),
                     level_min=excluded.level_min, level_max=excluded.level_max,
                     series=excluded.series, series_order=excluded.series_order,
                     page_count=excluded.page_count,
                     store_url=excluded.store_url,
                     setting=excluded.setting, parent_id=excluded.parent_id
                   WHERE work.source = 'catalog' AND NOT ?""",
                (local_id, w["title"], w["edition"], w["type"], w.get("year"), w.get("setting"), local_parent,
                 w.get("module"), w.get("level_min"), w.get("level_max"),
                 w.get("series"), w.get("series_order"), w.get("pages"), w.get("store_url"),
                 bool(w.get("preserve_existing_bibliography"))),
            )
        if w.get("setting") and not w.get("preserve_existing_bibliography"):
            # A blank setting is never a user choice worth keeping, so fill it even on
            # edited or mapped books; any setting the user did choose is left alone.
            conn.execute(
                "UPDATE work SET setting = ? WHERE id = ? AND TRIM(COALESCE(setting, '')) = ''",
                (w["setting"], local_id),
            )
        if w.get("level_min") is not None and not w.get("preserve_existing_bibliography"):
            conn.execute(
                "UPDATE work SET level_min = ?, level_max = ? "
                "WHERE id = ? AND level_min IS NULL AND level_max IS NULL",
                (w.get("level_min"), w.get("level_max"), local_id),
            )
        if w.get("series") and not w.get("preserve_existing_bibliography"):
            conn.execute(
                "UPDATE work SET series = ?, series_order = ? "
                "WHERE id = ? AND TRIM(COALESCE(series, '')) = ''",
                (w["series"], w.get("series_order"), local_id),
            )
        if w.get("pages") is not None and not w.get("preserve_existing_bibliography"):
            conn.execute(
                "UPDATE work SET page_count = ? WHERE id = ? AND page_count IS NULL",
                (w["pages"], local_id),
            )
        if w.get("store_url") and not w.get("preserve_existing_bibliography"):
            conn.execute(
                "UPDATE work SET store_url = ? "
                "WHERE id = ? AND TRIM(COALESCE(store_url, '')) = ''",
                (w["store_url"], local_id),
            )
        # NULL means the module was never set, so filling it overrides no user choice.
        # Descriptions are catalog-only (users keep their own notes), so always refresh them.
        conn.execute(
            "UPDATE work SET module = COALESCE(module, ?), module_aliases = ?, description = ? WHERE id = ?",
            (w.get("module"), " ".join(w.get("module_aliases") or []) or None, w.get("description"), local_id),
        )
        n_work += 1
        for r in _expand(w):
            canonical_release = r["id"]
            r["id"] = release_mappings.get(canonical_release, canonical_release)
            r["work_id"] = local_id
            if canonical_release in deleted["release"] or r["id"] in deleted["release"]:
                continue
            if ((w.get("requires_reconciliation") or r.get("requires_reconciliation")) and not fresh_installation
                    and canonical_release not in release_mappings
                    and not conn.execute("SELECT 1 FROM release WHERE id = ?", (canonical_release,)).fetchone()):
                continue
            if canonical_release in release_mappings:
                existing_release = conn.execute("SELECT work_id FROM release WHERE id = ?", (r["id"],)).fetchone()
                if not existing_release or existing_release["work_id"] != local_id:
                    raise ValueError("Mapped release belongs to a different or missing local work")
                if r["id"] != canonical_release and conn.execute(
                    "SELECT 1 FROM release WHERE id = ?", (canonical_release,)
                ).fetchone():
                    raise ValueError("Both canonical and mapped local release exist; manual review required")
            else:
                r["preserve_primary"] = local_id in primary_overrides or w["id"] in work_mappings
                r["preserve_bibliography"] = bool(w.get("preserve_existing_bibliography"))
                if r["preserve_primary"]:
                    r["is_primary"] = 0
                conn.execute(
                    """INSERT INTO release (id, work_id, release_kind, label, year, publisher,
                                            product_code, isbn, is_primary, source)
                       VALUES (:id, :work_id, :release_kind, :label, :year, :publisher,
                               :product_code, :isbn, :is_primary, 'catalog')
                       ON CONFLICT(id) DO UPDATE SET
                         release_kind=excluded.release_kind, label=excluded.label,
                         year=excluded.year, publisher=excluded.publisher,
                         product_code=excluded.product_code, isbn=excluded.isbn,
                         is_primary=CASE WHEN :preserve_primary THEN release.is_primary
                                         ELSE excluded.is_primary END
                       WHERE release.source = 'catalog' AND NOT :preserve_bibliography""",
                    r,
                )
            n_rel += 1
    return n_work, n_rel


if __name__ == "__main__":
    db.init_db()
    w, r = seed()
    print(f"Seeded {w} works / {r} releases")
