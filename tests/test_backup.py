import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Request

from app import backup, db, main, seed, settings


class BackupExportImportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog_path = self.root / "catalog.json"
        self.catalog = {
            "works": [
                {
                    "id": "cat-book",
                    "title": "Catalog Book",
                    "edition": "AD&D 2e",
                    "type": "Sourcebook",
                    "year": 1991,
                    "releases": [
                        {"key": "orig", "primary": True},
                        {"key": "reprint", "kind": "Reprint", "year": 1995},
                    ],
                },
                {
                    "id": "cat-delete",
                    "title": "To Be Deleted",
                    "edition": "AD&D 1e",
                    "type": "Adventure",
                    "year": 1980,
                },
            ]
        }
        self.catalog_path.write_text(json.dumps(self.catalog), encoding="utf-8")
        for name, value in (
            ("DATA_DIR", self.root / "data"),
            ("DB_PATH", self.root / "data" / "tracker.db"),
            ("COVERS_DIR", self.root / "data" / "covers"),
        ):
            self.enterContext(patch.object(db, name, value))
        db.init_db()
        seed.seed(self.catalog_path)

    def test_round_trip_restores_ownership_notes_custom_books_pdf_links_and_deletions(self):
        # Make a mix of user changes on catalog and custom entries.
        main.update_work("cat-book", main.WorkUpdate(notes="My personal note"))
        main.update_release(
            "cat-book--reprint",
            main.ReleaseIn(
                owned_physical=True,
                owned_pdf=True,
                is_primary=True,
                copy_condition="Very Good",
                price_paid="$40",
                acquired_from="Gen Con",
                acquired_date="2025-08",
                notes="Signed",
            ),
        )
        with db.connect() as conn:
            conn.execute(
                "UPDATE release SET pdf_path = 'library:2e/book.pdf' WHERE id = 'cat-book--reprint'"
            )
        custom = main.create_work(
            main.NewWork(
                title="Custom Homebrew Box",
                edition="5e (2024)",
                book_type="Boxed Set",
                first_year=2026,
                setting="Greyhawk",
                level_min=5,
                level_max=8,
                series="Homebrew Saga",
                series_order=1,
                page_count=192,
                store_url="https://www.drivethrurpg.com/en/product/12345/homebrew",
                notes="Kickstarter edition",
                release=main.ReleaseIn(owned_physical=True, publisher="Indie Press"),
            )
        )
        child = main.create_work(
            main.NewWork(
                title="Custom Booklet",
                edition="5e (2024)",
                book_type="Adventure",
                parent_id=custom["id"],
            )
        )
        main.delete_work("cat-delete")
        main.add_bookmark("cat-book--reprint", main.BookmarkIn(page_number=88, label="Town Map"))
        main.add_work_tag("cat-book", main.TagIn(tag="Wishlist"))

        exported = backup.export_user_data()
        self.assertEqual(exported["format"], backup.FORMAT)
        self.assertEqual(exported["version"], backup.VERSION)

        # Fresh database seeded from the same catalog.
        fresh = self.root / "fresh"
        with patch.object(db, "DATA_DIR", fresh), \
                patch.object(db, "DB_PATH", fresh / "tracker.db"), \
                patch.object(db, "COVERS_DIR", fresh / "covers"):
            db.init_db()
            seed.seed(self.catalog_path)
            summary = backup.import_user_data(exported)
            self.assertEqual(summary["skipped_pdf_paths"], 0)
            self.assertEqual(summary["deletions_applied"], 1)
            self.assertEqual(summary["bookmarks_applied"], 1)
            self.assertEqual(summary["tags_applied"], 1)

            cat = main.work_detail("cat-book")
            self.assertEqual(cat["notes"], "My personal note")
            self.assertEqual(cat["primary_release_override"], 1)
            self.assertEqual(cat["tags"], ["Wishlist"])
            reprint = next(r for r in cat["releases"] if r["id"] == "cat-book--reprint")
            self.assertEqual(reprint["owned_physical"], 1)
            self.assertEqual(reprint["owned_pdf"], 1)
            self.assertEqual(reprint["is_primary"], 1)
            self.assertEqual(reprint["pdf_path"], "library:2e/book.pdf")
            self.assertEqual(reprint["copy_condition"], "Very Good")
            self.assertEqual(reprint["price_paid"], "$40")
            self.assertEqual(reprint["acquired_from"], "Gen Con")
            self.assertEqual(reprint["acquired_date"], "2025-08")
            self.assertEqual(reprint["notes"], "Signed")
            self.assertEqual([(b["page_number"], b["label"]) for b in reprint["bookmarks"]], [(88, "Town Map")])

            restored_box = main.work_detail(custom["id"])
            self.assertEqual(restored_box["title"], "Custom Homebrew Box")
            self.assertEqual((restored_box["level_min"], restored_box["level_max"]), (5, 8))
            self.assertEqual((restored_box["series"], restored_box["series_order"]), ("Homebrew Saga", 1))
            self.assertEqual(restored_box["page_count"], 192)
            self.assertEqual(restored_box["store_url"], "https://www.drivethrurpg.com/en/product/12345/homebrew")
            self.assertEqual([c["id"] for c in restored_box["contents"]], [child["id"]])

            with self.assertRaises(HTTPException) as missing:
                main.work_detail("cat-delete")
            self.assertEqual(missing.exception.status_code, 404)

    def test_import_skips_pdf_paths_outside_configured_library_and_rejects_bad_payloads(self):
        lib = self.root / "pdfs"
        lib.mkdir()
        payload = {
            "format": backup.FORMAT,
            "version": backup.VERSION,
            "works": [],
            "releases": [
                {
                    "id": "cat-book--orig",
                    "work_id": "cat-book",
                    "source": "catalog",
                    "is_primary": 1,
                    "owned_physical": 1,
                    "owned_pdf": 1,
                    "pdf_path": "/etc/passwd",
                    "notes": None,
                }
            ],
            "deletions": [],
        }
        with patch.object(settings, "PDF_ROOT", str(lib)), patch.object(settings, "PDF_MAP", []):
            summary = backup.import_user_data(payload)
        self.assertEqual(summary["skipped_pdf_paths"], 1)
        self.assertIsNone(main.work_detail("cat-book")["releases"][0]["pdf_path"])

        for bad in (
            {"format": "other", "version": 1},
            {"format": backup.FORMAT, "version": 999},
            {"format": backup.FORMAT, "version": 1, "works": [{"id": "x", "source": "user", "title": "T", "edition": "Bad", "book_type": "Other"}]},
            {"format": backup.FORMAT, "version": 1, "works": [{"id": "x", "source": "user", "title": "T", "edition": "Other", "book_type": "Other", "level_min": 5, "level_max": 3}]},
            {"format": backup.FORMAT, "version": 1, "works": [{"id": "x", "source": "user", "title": "T", "edition": "Other", "book_type": "Other", "series_order": 1}]},
            {"format": backup.FORMAT, "version": 1, "works": [{"id": "x", "source": "user", "title": "T", "edition": "Other", "book_type": "Other", "first_year": True}]},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    backup.import_user_data(bad)

    def test_import_rejects_non_pdf_paths_even_without_pdf_root_and_prevents_nested_boxes(self):
        payload = {
            "format": backup.FORMAT,
            "version": backup.VERSION,
            "works": [
                {"id": "box-a", "source": "user", "title": "Box A", "edition": "Other", "book_type": "Boxed Set"},
                {"id": "box-b", "source": "user", "title": "Box B", "edition": "Other", "book_type": "Boxed Set", "parent_id": "box-a"},
                {"id": "box-c", "source": "user", "title": "Box C", "edition": "Other", "book_type": "Sourcebook", "parent_id": "box-b"},
            ],
            "releases": [
                {
                    "id": "cat-book--orig",
                    "work_id": "cat-book",
                    "source": "catalog",
                    "is_primary": 1,
                    "owned_physical": 0,
                    "owned_pdf": 1,
                    "pdf_path": "C:\\Windows\\System32\\calc.exe",
                    "notes": None,
                }
            ],
            "deletions": [],
        }
        with patch.object(settings, "PDF_ROOT", None), patch.object(settings, "PDF_MAP", []):
            summary = backup.import_user_data(payload)
        self.assertEqual(summary["skipped_pdf_paths"], 1)
        self.assertIsNone(main.work_detail("cat-book")["releases"][0]["pdf_path"])
        self.assertIsNone(main.work_detail("box-c")["parent_id"])

    def test_export_endpoint_requires_editor_access(self):
        request = Request({"type": "http", "method": "GET", "path": "/api/backup.json", "headers": []})
        with patch.object(settings, "ADMINS", {"admin@example.com"}):
            with self.assertRaises(HTTPException) as denied:
                main.export_backup(request)
            self.assertEqual(denied.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
