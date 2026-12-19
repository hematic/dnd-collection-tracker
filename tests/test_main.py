import asyncio
import csv
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pymupdf
from fastapi import HTTPException, Request

from app import covers, db, main, pdf_indexer, settings


class DatabaseOptimizationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for name, value in (
            ("DATA_DIR", root),
            ("DB_PATH", root / "tracker.db"),
            ("COVERS_DIR", root / "covers"),
        ):
            self.enterContext(patch.object(db, name, value))
        self.enterContext(patch.object(settings, "PDF_MAP", []))
        db.init_db()
        self.pdf_path = root / "book.pdf"
        with pymupdf.open() as document:
            document.new_page().insert_text((72, 72), "A cover for the test book.")
            document.save(self.pdf_path)
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type) "
                "VALUES ('book', 'Test book', 'AD&D 1e', 'Boxed Set')"
            )
            conn.execute("INSERT INTO release (id, work_id) VALUES ('release', 'book')")

    def test_retired_catalog_apis_and_assets_are_unavailable_even_to_admins(self):
        async def request(path, method):
            messages = []
            scope = {
                "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1", "method": method, "scheme": "http",
                "path": path, "raw_path": path.encode(), "query_string": b"",
                "root_path": "", "client": ("127.0.0.1", 1234), "server": ("test", 80),
                "headers": [(b"remote-user", b"admin")],
            }
            requested = False

            async def receive():
                nonlocal requested
                if not requested:
                    requested = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                messages.append(message)

            await asyncio.wait_for(main.app(scope, receive, send), timeout=5)
            return next(m["status"] for m in messages if m["type"] == "http.response.start")

        with db.connect(read_only=True) as conn:
            before = list(conn.iterdump())
        with patch.object(settings, "ADMINS", {"admin"}), patch.object(settings, "TRUSTED_PROXIES", set()):
            for path, methods in (
                ("/api/admin/reconciliation", ("GET",)),
                ("/api/admin/reconciliation/export.json", ("GET",)),
                ("/api/admin/reconciliation/pilot", ("GET", "POST")),
                ("/api/admin/reconciliation/metadata", ("GET", "POST")),
                ("/api/admin/reconciliation/copies", ("GET", "POST")),
                ("/reconciliation.js", ("GET",)),
                ("/catalog-pilot.js", ("GET",)),
                ("/catalog-metadata.js", ("GET",)),
            ):
                for method in methods:
                    with self.subTest(path=path, method=method):
                        self.assertEqual(asyncio.run(request(path, method)), 404 if method == "GET" else 405)
        self.assertFalse(any(path.startswith("/api/admin/reconciliation") for path in main.app.openapi()["paths"]))
        with db.connect(read_only=True) as conn:
            self.assertEqual(list(conn.iterdump()), before)

    def test_pdf_cover_rendering_does_not_hold_a_write_lock(self):
        original_render = pymupdf.Page.get_pixmap

        def render(page, *args, **kwargs):
            with closing(sqlite3.connect(db.DB_PATH, timeout=0)) as writer:
                writer.execute("UPDATE work SET notes = 'Another writer' WHERE id = 'book'")
                writer.commit()
            return original_render(page, *args, **kwargs)

        with patch.object(pymupdf.Page, "get_pixmap", render):
            result = main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        self.assertIsNone(result["warning"])
        self.assertEqual(result["notes"], "Another writer")
        release = result["releases"][0]
        self.assertEqual(release["pdf_path"], str(self.pdf_path))
        self.assertEqual(release["cover_source"], "pdf")
        self.assertTrue((db.COVERS_DIR / release["cover_path"]).is_file())

    def test_pdf_search_filters_and_export_includes_unloaded_matching_pages(self):
        with db.connect() as conn:
            conn.executemany(
                "INSERT INTO work (id, title, edition, book_type) VALUES (?, ?, ?, 'Sourcebook')",
                [
                    ("alpha", "alpha, Bestiary", "AD&D 2e"),
                    ("basic", "Basic bestiary", "Basic"),
                    ("zebra", "Zebra monsters", "5e (2024)"),
                ],
            )
            conn.executemany(
                "INSERT INTO release (id, work_id, pdf_path, label) VALUES (?, ?, '/test.pdf', ?)",
                [
                    ("alpha", "alpha", None),
                    ("alpha-alt", "alpha", "Alt cover"),
                    ("basic", "basic", None),
                    ("zebra", "zebra", None),
                    ("queued", "zebra", None),
                ],
            )
            conn.execute(
                "UPDATE release SET publisher = 'Example Press', owned_physical = 1 WHERE id = 'alpha'"
            )
            conn.execute(
                "INSERT INTO pdf_index (release_id, status) "
                "SELECT id, CASE WHEN id = 'queued' THEN 'queued' ELSE 'done' END "
                "FROM release WHERE pdf_path IS NOT NULL"
            )
            conn.executemany(
                "INSERT INTO pdf_text_page (release_id, page_number, text) VALUES (?, ?, ?)",
                [
                    ("alpha", 22, "A red dragon"),
                    ("alpha", 23, "A red dragon"),
                    ("alpha", 24, "A red dragon"),
                    ("alpha", 25, "A red dragon"),
                    ("alpha", 3, "Red dragons"),
                    ("alpha", 4, "A red dragon"),
                    ("alpha", 5, "The red beast is a dragon"),
                    ("alpha-alt", 6, "A red dragon"),
                    ("alpha-alt", 7, "A red dragon"),
                    ("alpha-alt", 8, "A red dragon"),
                    ("basic", 4, "A red dragon"),
                    ("zebra", 2, "A red dragon"),
                    ("queued", 1, "A red dragon"),
                ],
            )
        criteria = main._pdf_search_criteria(
            "red dragon", match="phrase", edition=None, editions=["AD&D 2e", "5e (2024)"],
        )
        first = main.search_pdf_text(criteria, limit=2, offset=0)
        second = main.search_pdf_text(criteria, limit=2, offset=2)
        self.assertEqual(first["total"], 10)
        self.assertEqual(
            [(page["release_id"], page["page_number"]) for page in first["results"] + second["results"]],
            [("alpha", 3), ("alpha", 4), ("alpha", 22), ("alpha", 23)],
        )
        self.assertIn("\x1fRed dragons\x1e", first["results"][0]["snippet"])
        export = main.export_pdf_search(criteria)

        async def _collect():
            chunks = []
            async for chunk in export.body_iterator:
                chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
            return b"".join(chunks)

        body = asyncio.run(_collect())
        self.assertEqual(list(csv.reader(StringIO(body.decode("utf-8-sig")))), [
            ["Title", "Edition", "Book type", "Publisher", "Release", "Physical copy owned", "Matching PDF pages"],
            ["alpha, Bestiary", "AD&D 2e", "Sourcebook", "Example Press", "Original", "Yes", "3, 4, 22-25"],
            ["alpha, Bestiary", "AD&D 2e", "Sourcebook", "", "Original (Alt cover)", "No", "6-8"],
            ["Zebra monsters", "5e (2024)", "Sourcebook", "", "Original", "No", "2"],
        ])

    def test_book_detail_reports_recorded_ocr_counts_per_printing(self):
        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = '/test.pdf' WHERE id = 'release'")
            conn.execute("INSERT INTO release (id, work_id) VALUES ('other', 'book')")
            conn.execute(
                "INSERT INTO pdf_index (release_id, status, ocr_pages, page_count) "
                "VALUES ('release', 'done', 0, 12)"
            )
        releases = {row["id"]: row for row in main.work_detail("book")["releases"]}
        self.assertEqual(releases["release"]["ocr_pages"], 0)
        self.assertEqual(releases["release"]["pdf_page_count"], 12)
        self.assertIsNone(releases["other"]["ocr_pages"])

    def test_library_picker_lists_only_folders_and_pdfs_and_requires_editor(self):
        root = self.pdf_path.parent / "library"
        root.mkdir()
        (root / "2e").mkdir()
        (root / "sample.PDF").write_bytes(self.pdf_path.read_bytes())
        (root / "notes.txt").touch()
        outside_link = root / "elsewhere.pdf"
        try:
            outside_link.symlink_to(self.pdf_path)
        except OSError:
            if outside_link.exists():
                raise
        reader = Request({"type": "http", "headers": []})
        editor = Request({"type": "http", "headers": [(b"remote-user", b"editor")]})
        with patch.object(settings, "PDF_ROOT", str(root)), patch.object(settings, "ADMINS", {"editor"}):
            with self.assertRaises(HTTPException) as denied:
                main.browse_pdf_library(reader)
            self.assertEqual(denied.exception.status_code, 403)
            self.assertEqual(main.browse_pdf_library(editor), {"entries": [
                {"name": "2e", "path": "2e", "directory": True},
                {"name": "sample.PDF", "path": "sample.PDF", "directory": False},
            ]})
            self.assertEqual(main.browse_pdf_library(editor, "2e"), {"entries": []})
            with self.assertRaises(HTTPException):
                main.link_pdf("release", main.PdfIn(library_path="elsewhere.pdf"))

    def test_only_editors_see_indexing_error_details(self):
        detail = "FileNotFoundError: /pdfs/private/book.pdf"
        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = ? WHERE id = 'release'", (str(self.pdf_path),))
            conn.execute(
                "INSERT INTO pdf_index (release_id, status, error, updated_at) "
                "VALUES ('release', 'error', ?, CURRENT_TIMESTAMP)",
                (detail,),
            )
        reader = Request({"type": "http", "headers": []})
        editor = Request({"type": "http", "headers": [(b"remote-user", b"editor")]})
        with patch.object(settings, "ADMINS", {"editor"}):
            for request, expected in ((reader, None), (editor, detail)):
                with self.subTest(editor=request is editor):
                    status = main.pdf_index_status(request)
                    self.assertEqual(status["error"], 1)
                    self.assertEqual([f["error"] for f in status["failures"]], [expected])
                    books = main.pdf_index_books(request, ocr_only=False, limit=10, offset=0)
                    self.assertEqual([b["error"] for b in books["results"]], [expected])

    def test_with_a_library_pasted_paths_must_stay_inside_it(self):
        root = self.pdf_path.parent / "library"
        (root / "2e").mkdir(parents=True)
        inside = root / "2e" / "inside.pdf"
        inside.write_bytes(self.pdf_path.read_bytes())
        outside = str(self.pdf_path)  # a real PDF next to the library, not in it
        with patch.object(settings, "PDF_ROOT", str(root)), \
                patch.object(settings, "PDF_MAP", [("//nas/Books", str(root))]):
            for pasted in (outside, r"\\nas\Books\..\book.pdf", str(root / ".." / "book.pdf")):
                with self.subTest(pasted=pasted):
                    self.assertIsNone(settings.local_path(pasted))
                    with self.assertRaises(HTTPException) as refused:
                        main.link_pdf("release", main.PdfIn(path=pasted))
                    self.assertEqual(refused.exception.status_code, 422)
            linked = main.link_pdf("release", main.PdfIn(path=r"\\nas\Books\2e\inside.pdf"))
            self.assertEqual(main.serve_pdf("release").path, inside.resolve())
            self.assertEqual(linked["releases"][0]["pdf_path"], r"\\nas\Books\2e\inside.pdf")
        # A symlink the library's owner put in the library keeps working for pasted links.
        link = root / "2e" / "linked.pdf"
        try:
            link.symlink_to(self.pdf_path)
        except OSError:
            pass  # symlinks need extra rights on some Windows setups
        else:
            with patch.object(settings, "PDF_ROOT", str(root)), \
                    patch.object(settings, "PDF_MAP", [("//nas/Books", str(root))]):
                main.link_pdf("release", main.PdfIn(path=r"\\nas\Books\2e\linked.pdf"))
                self.assertEqual(main.serve_pdf("release").path.name, "linked.pdf")
        # Without a library (a local install), any PDF the user can open may be linked.
        with patch.object(settings, "PDF_ROOT", None), patch.object(settings, "PDF_MAP", []):
            self.assertEqual(settings.local_path(outside), Path(outside))

    def test_library_link_survives_move_and_legacy_mapping_still_works(self):
        root = self.pdf_path.parent / "library"
        folder = root / "2e"
        folder.mkdir(parents=True)
        source = folder / "A Book & Map.pdf"
        source.write_bytes(self.pdf_path.read_bytes())
        attempted_legacy_path = r"\\nas\Books\2e\A Book & Map.pdf"
        with patch.object(settings, "PDF_ROOT", str(root)), \
                patch.object(settings, "PDF_MAP", [("//nas/Books", str(root))]):
            legacy = main.link_pdf("release", main.PdfIn(path=attempted_legacy_path))
            self.assertEqual(legacy["releases"][0]["pdf_path"], attempted_legacy_path)
            self.assertEqual(main.serve_pdf("release").path, source)
            work = main.link_pdf("release", main.PdfIn(library_path="2e/A Book & Map.pdf"))
            release = work["releases"][0]
            self.assertEqual(release["pdf_path"], "library:2e/A Book & Map.pdf")
            self.assertEqual(release["cover_source"], "pdf")
        moved = root.rename(root.with_name("moved-library"))
        with patch.object(settings, "PDF_ROOT", str(moved)):
            self.assertEqual(main.serve_pdf("release").path, (moved / "2e" / source.name).resolve())
            self.assertEqual(pdf_indexer.enqueue_all(), 1)

    def test_companion_shelf_supports_create_edit_and_filter_without_moving_other_books(self):
        companion = main.create_work(main.NewWork(
            title="Official companion", edition="D&D Companions", book_type="Other", first_year=1990,
            release=main.ReleaseIn(publisher="TSR", product_code="8442"),
        ))
        personal = main.create_work(main.NewWork(
            title="Personal third-party guide", edition="Other", book_type="Other",
            release=main.ReleaseIn(publisher="Independent Press", owned_pdf=True),
        ))
        self.assertEqual([row["work_id"] for row in db.list_books(editions=["D&D Companions"])], [companion["id"]])
        self.assertEqual([row["work_id"] for row in db.list_books(editions=["Other"])], [personal["id"]])
        main.update_work("book", main.WorkUpdate(edition="D&D Companions"))
        self.assertEqual({row["work_id"] for row in db.list_books(editions=["D&D Companions"])},
                         {companion["id"], "book"})
        self.assertEqual(main.work_detail(personal["id"]), personal)

    def test_upload_during_pdf_rendering_is_preserved(self):
        original_render = pymupdf.Page.get_pixmap
        uploaded = None

        def render(page, *args, **kwargs):
            nonlocal uploaded
            pixmap = original_render(page, *args, **kwargs)
            uploaded = pixmap.tobytes(output="png")
            with db.connect() as conn:
                name = covers.save_upload("release", "image/png", uploaded)
                conn.execute(
                    "UPDATE release SET cover_path = ?, cover_source = 'upload' WHERE id = 'release'",
                    (name,),
                )
            return pixmap

        with patch.object(pymupdf.Page, "get_pixmap", render):
            result = main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        self.assertIsNone(result["warning"])
        release = result["releases"][0]
        self.assertEqual(release["cover_source"], "upload")
        self.assertEqual((db.COVERS_DIR / release["cover_path"]).read_bytes(), uploaded)

    def test_render_failure_keeps_the_pdf_link_and_reports_a_warning(self):
        main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        broken = ValueError("broken cover at /secret/path")
        with patch.object(pymupdf.Page, "get_pixmap", side_effect=broken), \
                self.assertLogs("app.main", "WARNING") as logged:
            result = main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        # The details go to the server log, not to the browser.
        self.assertEqual(result["warning"], main.COVER_RENDER_WARNING)
        self.assertNotIn("/secret/path", result["warning"])
        self.assertIn("/secret/path", "\n".join(logged.output))
        release = result["releases"][0]
        self.assertEqual(release["pdf_path"], str(self.pdf_path))
        self.assertTrue((db.COVERS_DIR / release["cover_path"]).is_file())

    def test_reset_and_unlink_preserve_cover_and_index_cleanup(self):
        main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        reset = main.reset_cover("release")
        self.assertEqual(reset["releases"][0]["cover_source"], "pdf")
        pdf_indexer.enqueue("release")
        result = main.link_pdf("release", main.PdfIn(path=""))
        release = result["releases"][0]
        self.assertIsNone(release["pdf_path"])
        self.assertIsNone(release["cover_path"])
        self.assertEqual(release["owned_pdf"], 1)
        self.assertFalse(list(db.COVERS_DIR.glob("release.*")))
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pdf_index").fetchone()[0], 0)

    def _finish_index(self, path):
        stat = path.stat()
        with db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO pdf_index (release_id, status, file_size, file_mtime_ns, page_count, "
                "indexed_pages, ocr_pages) VALUES ('release', 'done', ?, ?, 1, 1, 1)",
                (stat.st_size, stat.st_mtime_ns),
            )
            conn.execute("INSERT INTO pdf_text_page (release_id, page_number, text) VALUES ('release', 1, 'ocr')")

    def test_relinking_a_moved_file_keeps_its_search_index_and_cover(self):
        main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        self._finish_index(self.pdf_path)
        moved = self.pdf_path.with_name("TSR 9112 - Moved Book (1984).pdf")
        self.pdf_path.rename(moved)
        with patch.object(covers, "render_pdf_cover", side_effect=AssertionError("re-rendered")):
            result = main.link_pdf("release", main.PdfIn(path=str(moved)))
        release = result["releases"][0]
        self.assertEqual(release["pdf_path"], str(moved))
        self.assertTrue((db.COVERS_DIR / release["cover_path"]).is_file())
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT status FROM pdf_index").fetchone()[0], "done")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pdf_text_page").fetchone()[0], 1)

    def test_relinking_a_different_file_clears_its_search_index(self):
        main.link_pdf("release", main.PdfIn(path=str(self.pdf_path)))
        self._finish_index(self.pdf_path)
        other = self.pdf_path.with_name("other.pdf")
        with pymupdf.open() as document:
            document.new_page().insert_text((72, 72), "A different book with different text.")
            document.save(other)
        main.link_pdf("release", main.PdfIn(path=str(other)))
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pdf_index").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pdf_text_page").fetchone()[0], 0)

    def test_box_contents_use_one_release_query_for_all_children(self):
        with db.connect() as conn:
            for index in range(4):
                conn.execute(
                    "INSERT INTO work (id, title, edition, book_type, parent_id) "
                    "VALUES (?, ?, 'AD&D 1e', 'Sourcebook', 'book')",
                    (f"child-{index}", f"Child {index}"),
                )
                if index < 3:
                    conn.execute(
                        "INSERT INTO release (id, work_id, is_primary) VALUES (?, ?, 1)",
                        (f"child-{index}-primary", f"child-{index}"),
                    )
                    conn.execute(
                        "INSERT INTO release (id, work_id, cover_path, pdf_path, owned_physical) "
                        "VALUES (?, ?, 'cover.jpg', '/library/book.pdf', 1)",
                        (f"child-{index}-pdf", f"child-{index}"),
                    )
        statements = []
        original_connect = db.connect

        @contextmanager
        def traced_connect(*args, **kwargs):
            with original_connect(*args, **kwargs) as conn:
                conn.set_trace_callback(statements.append)
                yield conn

        with patch.object(db, "connect", traced_connect):
            result = main.work_detail("book")
        selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
        self.assertLessEqual(len(selects), 5)
        self.assertEqual([child["title"] for child in result["contents"]],
                         ["Child 0", "Child 1", "Child 2", "Child 3"])
        for index, child in enumerate(result["contents"][:3]):
            self.assertEqual(child["pdf_release_id"], f"child-{index}-pdf")
            self.assertTrue(child["cover_url"].startswith("/covers/cover.jpg?"))
            self.assertTrue(child["owned_physical"])
            self.assertTrue(child["owned_pdf"])
        self.assertIsNone(result["contents"][3]["cover_url"])
        self.assertIsNone(result["contents"][3]["pdf_release_id"])

    def test_books_api_passes_publisher_selections_to_release_filtering(self):
        with db.connect() as conn:
            conn.execute("UPDATE release SET publisher = 'TSR' WHERE id = 'release'")
            conn.execute(
                "INSERT INTO release (id, work_id) VALUES ('missing-publisher', 'book')"
            )
        self.assertEqual([row["id"] for row in main.books(publisher=["TSR"])], ["release"])
        self.assertEqual(
            [row["id"] for row in main.books(publisher=[""])], ["missing-publisher"],
        )
        self.assertEqual(
            {row["id"] for row in main.books(publisher=["", "TSR"], all_releases=True)},
            {"release", "missing-publisher"},
        )

    def test_missing_pdf_filter_checks_other_releases_in_book_view(self):
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO release (id, work_id, pdf_path) "
                "VALUES ('linked', 'book', '/library/book.pdf')"
            )
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type) "
                "VALUES ('unlinked', 'Unlinked book', 'AD&D 1e', 'Sourcebook')"
            )
            conn.execute(
                "INSERT INTO release (id, work_id, owned_pdf) VALUES ('unlinked', 'unlinked', 1)"
            )
        self.assertEqual(
            [row["id"] for row in main.books(publisher=None, no_pdf=True)], ["unlinked"],
        )
        self.assertEqual(
            {row["id"] for row in main.books(publisher=None, no_pdf=True, all_releases=True)},
            {"release", "unlinked"},
        )
        self.assertEqual(
            [row["id"] for row in main.books(publisher=None, has_pdf=True)], ["linked"],
        )
        for all_releases in (False, True):
            self.assertEqual(main.books(
                publisher=None, no_pdf=True, has_pdf=True, all_releases=all_releases,
            ), [])

    def test_setting_choices_and_filters_use_book_metadata(self):
        custom = 'A&B | "Worlds"'
        with db.connect() as conn:
            conn.execute("UPDATE work SET setting = ' Greyhawk ' WHERE id = 'book'")
            conn.execute("INSERT INTO release (id, work_id) VALUES ('reprint', 'book')")
            for work_id, setting in (
                ("custom", custom), ("duplicate", "Greyhawk"), ("blank", "  "), ("unset", None),
            ):
                conn.execute(
                    "INSERT INTO work (id, title, edition, book_type, setting) "
                    "VALUES (?, ?, 'AD&D 2e', 'Sourcebook', ?)", (work_id, work_id, setting),
                )
                conn.execute("INSERT INTO release (id, work_id) VALUES (?, ?)", (work_id, work_id))

        request = Request({"type": "http", "headers": []})
        self.assertEqual(main.meta(request)["settings"], [custom, "Greyhawk"])
        self.assertEqual(
            {row["id"] for row in main.books(publisher=None, setting=[""])}, {"blank", "unset"},
        )
        self.assertEqual(
            {row["id"] for row in main.books(publisher=None, setting=["Greyhawk", custom])},
            {"release", "custom", "duplicate"},
        )
        self.assertEqual(
            {row["id"] for row in main.books(
                edition="AD&D 1e", publisher=None, setting=["Greyhawk", custom], all_releases=True,
            )}, {"release", "reprint"},
        )
        self.assertEqual(main.books(publisher=None, setting=["Grey"]), [])

    def test_filtered_csv_matches_collection_filters_order_and_release_options(self):
        title = '=Test, "box"'
        publisher = 'A&B | "Press"'
        with db.connect() as conn:
            conn.execute(
                "UPDATE work SET title = ?, first_year = 1990 WHERE id = 'book'", (title,),
            )
            conn.execute(
                "UPDATE release SET publisher = ?, year = 1996, is_primary = 1, "
                "owned_physical = 1, product_code = '=CODE', isbn = '001234' "
                "WHERE id = 'release'", (publisher,),
            )
            conn.execute(
                "INSERT INTO release (id, work_id, release_kind, year, owned_physical) "
                "VALUES ('reprint', 'book', 'Reprint', 1997, 1)"
            )
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, first_year, parent_id) "
                "VALUES ('child', 'Test child', 'AD&D 1e', 'Sourcebook', 1992, 'book')"
            )
            conn.execute(
                "INSERT INTO release (id, work_id, year) VALUES ('child', 'child', 1996)"
            )
            for work_id, name, pub, year, owned, pdf in (
                ("year", "Wrong year", publisher, 2005, 1, None),
                ("publisher", "Wrong publisher", "Other press", 1996, 1, None),
                ("linked", "Already linked", publisher, 1996, 1, "/library/book.pdf"),
                ("unowned", "Not physically owned", publisher, 1996, 0, None),
            ):
                conn.execute(
                    "INSERT INTO work (id, title, edition, book_type) "
                    "VALUES (?, ?, 'AD&D 1e', 'Sourcebook')", (work_id, name),
                )
                conn.execute(
                    "INSERT INTO release (id, work_id, publisher, year, owned_physical, pdf_path) "
                    "VALUES (?, ?, ?, ?, ?, ?)", (work_id, work_id, pub, year, owned, pdf),
                )
            conn.execute("UPDATE work SET setting = 'Greyhawk' WHERE id = 'book'")
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, setting) "
                "VALUES ('wrong-setting', 'Test in another setting', 'AD&D 1e', 'Sourcebook', 'Mystara')"
            )
            conn.execute(
                "INSERT INTO release (id, work_id, publisher, year, owned_physical) "
                "VALUES ('wrong-setting', 'wrong-setting', ?, 1996, 1)", (publisher,),
            )
        for all_releases, contents, count in (
            (False, False, 1), (False, True, 2), (True, False, 2), (True, True, 3),
        ):
            with self.subTest(all_releases=all_releases, contents=contents):
                books = main.books(
                    edition="AD&D 1e", type="Boxed Set|Sourcebook", publisher=[publisher, ""],
                    setting=["Greyhawk", ""],
                    year_min=1995, year_max=1999, owned=True, no_pdf=True,
                    sort="title", desc=True, all_releases=all_releases, contents=contents,
                )
                response = main.export_view_csv(rows=books)
                rows = list(csv.DictReader(StringIO(bytes(response.body).decode("utf-8-sig"))))
                self.assertEqual(len(rows), count)
                self.assertEqual(
                    [row["Title"] for row in rows],
                    [("'" if row["title"].startswith("=") else "") + row["title"] for row in books],
                )
                self.assertTrue(all(row["Physical copy owned"] == "Yes" for row in rows))
                original = next(row for row in rows if row["Release kind"] == "Original"
                                and row["Title"] == "'" + title)
                self.assertEqual(original["Publisher"], publisher)
                self.assertEqual(original["Setting"], "Greyhawk")
                self.assertEqual(original["First published"], "1990")
                self.assertEqual(original["Release year"], "1996")
                self.assertEqual(original["Product code"], "'=CODE")
                self.assertEqual(original["ISBN"], "001234")
                if contents:
                    child = next(row for row in rows if row["Title"] == "Test child")
                    self.assertEqual(child["Part of box set"], "'" + title)
                if all_releases:
                    self.assertTrue(any(row["Release kind"] == "Reprint" for row in rows))
                self.assertTrue(bytes(response.body).startswith(b"\xef\xbb\xbf"))
                self.assertIn("dnd-collection-filtered.csv", response.headers["content-disposition"])
        empty = main.export_view_csv(rows=[])
        self.assertEqual(
            list(csv.DictReader(StringIO(bytes(empty.body).decode("utf-8-sig")))), [],
        )

    def test_inventory_csv_keeps_existing_scopes_and_includes_box_contents(self):
        with db.connect() as conn:
            conn.execute("UPDATE release SET owned_physical = 1 WHERE id = 'release'")
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, parent_id) "
                "VALUES ('child', 'Test child', 'AD&D 1e', 'Sourcebook', 'book')"
            )
            conn.execute("INSERT INTO release (id, work_id) VALUES ('child', 'child')")
        for scope, edition, expected in (
            ("all", None, ["Test book", "Test child"]),
            ("owned", "AD&D 1e", ["Test book", "Test child"]),
            ("missing", None, []),
            ("all", "Other", []),
        ):
            with self.subTest(scope=scope, edition=edition):
                response = main.export_csv(scope=scope, edition=edition)
                rows = list(csv.DictReader(StringIO(bytes(response.body).decode("utf-8-sig"))))
                self.assertEqual([row["Title"] for row in rows], expected)
                if rows:
                    self.assertEqual(rows[1]["Part of box set"], "Test book")

    def test_index_versions_every_static_asset_url(self):
        html = bytes(main.index().body).decode("utf-8")
        version = re.search(r'href="styles\.css\?v=(\w+)"', html).group(1)
        self.assertIn(f'src="app.js?v={version}"', html)
        imports = json.loads(re.search(r'<script type="importmap">(.*?)</script>', html).group(1))["imports"]
        self.assertEqual(imports["./detail.js"], f"./detail.js?v={version}")
        self.assertLess(html.index("importmap"), html.index('type="module"'))

    def test_static_assets_cache_immutably_only_when_version_matches(self):
        static = main.NoCacheStatic(directory=main.STATIC_DIR, html=True)
        version = main._asset_version()
        css = main.STATIC_DIR / "styles.css"
        st = css.stat()

        def cache_control(query: bytes) -> str:
            resp = static.file_response(
                str(css),
                st,
                {"type": "http", "method": "GET", "path": "/styles.css", "query_string": query, "headers": []},
            )
            return resp.headers["Cache-Control"]

        self.assertEqual(cache_control(f"v={version}".encode()), "public, max-age=31536000, immutable")
        self.assertEqual(cache_control(b""), "no-cache")
        self.assertEqual(cache_control(b"v=stale"), "no-cache")

    def test_input_models_enforce_upper_bounds(self):
        from pydantic import ValidationError

        with self.assertRaises(ValidationError):
            main.WorkIn(notes="x" * 20001)
        with self.assertRaises(ValidationError):
            main.ReleaseIn(year=1800)
        with self.assertRaises(ValidationError):
            main.BulkIn(work_ids=[f"w{i}" for i in range(5001)])

    def test_guard_blocks_cross_site_mutations_and_sets_security_headers(self):
        def make_request(method: str, headers: dict[str, str]):
            raw_headers = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
            return Request({
                "type": "http", "method": method, "path": "/api/pdf-index",
                "headers": raw_headers, "client": ("127.0.0.1", 12345),
            })

        async def ok(_request):
            return main.JSONResponse({"ok": True})

        cross_fetch = asyncio.run(main._read_only_guard(
            make_request("POST", {"Host": "dnd.local", "Sec-Fetch-Site": "cross-site"}), ok
        ))
        self.assertEqual(cross_fetch.status_code, 403)

        cross_origin = asyncio.run(main._read_only_guard(
            make_request("POST", {"Host": "dnd.local", "Origin": "https://evil.example"}), ok
        ))
        self.assertEqual(cross_origin.status_code, 403)

        same_origin = asyncio.run(main._read_only_guard(
            make_request("POST", {
                "Host": "dnd.local",
                "Origin": "https://dnd.local",
                "Sec-Fetch-Site": "same-origin",
            }), ok
        ))
        self.assertEqual(same_origin.status_code, 200)
        self.assertEqual(same_origin.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(same_origin.headers["Referrer-Policy"], "same-origin")
        self.assertEqual(same_origin.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(
            same_origin.headers["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=()",
        )
        self.assertEqual(same_origin.headers["Cache-Control"], "private, no-cache")
        self.assertIn("default-src 'self'", same_origin.headers["Content-Security-Policy"])

        library_resp = asyncio.run(main._read_only_guard(
            Request({
                "type": "http", "method": "GET", "path": "/api/pdf-library",
                "headers": [], "client": ("127.0.0.1", 12345),
            }),
            ok,
        ))
        self.assertEqual(library_resp.headers["Cache-Control"], "private, no-store")

        index_resp = main.index()
        self.assertIn("script-src 'self' 'sha256-", index_resp.headers["Content-Security-Policy"])

        docs_resp = main.scalar_docs()
        docs_html = bytes(docs_resp.body).decode("utf-8")
        self.assertIn(f"@scalar/api-reference@{main.SCALAR_VERSION}/dist/browser/standalone.js", docs_html)
        self.assertIn(f'integrity="{main.SCALAR_SRI}"', docs_html)
        self.assertIn('crossorigin="anonymous"', docs_html)

    def test_work_detail_returns_ordered_series_siblings(self):
        with db.connect() as conn:
            conn.execute("UPDATE work SET series = 'Saltmarsh', series_order = 2 WHERE id = 'book'")
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, series, series_order) "
                "VALUES ('u1', 'The Sinister Secret of Saltmarsh', 'AD&D 1e', 'Adventure', 'Saltmarsh', 1)"
            )
            conn.execute("INSERT INTO release (id, work_id, owned_physical) VALUES ('u1--orig', 'u1', 1)")
        detail = main.work_detail("book")
        self.assertEqual([b["id"] for b in detail["series_books"]], ["u1", "book"])
        self.assertTrue(detail["series_books"][0]["owned_physical"])

    def test_branding_title_and_logo_can_be_updated_and_reset(self):
        from starlette.datastructures import Headers, UploadFile
        from io import BytesIO

        self.assertEqual(main._public_branding(), {"brand_title": None, "brand_logo_url": None})
        res = main.update_branding(main.BrandingIn(title="  Hematic's Vault  "))
        self.assertEqual(res["brand_title"], "Hematic's Vault")
        upload = UploadFile(
            file=BytesIO(b"\x89PNG\r\n\x1a\nfake-logo"),
            filename="logo.png",
            headers=Headers({"content-type": "image/png"}),
        )
        res = asyncio.run(main.upload_brand_logo(upload))
        self.assertTrue(res["brand_logo_url"].startswith("/covers/brand-logo.png?v="))
        res = main.remove_brand_logo()
        self.assertIsNone(res["brand_logo_url"])
        res = main.update_branding(main.BrandingIn(title=None))
        self.assertIsNone(res["brand_title"])

    def test_openapi_schema_tags_all_routes_and_scalar_docs_renders(self):
        schema = main.app.openapi()
        defined_tags = {t["name"] for t in schema["tags"]}
        for path, methods in schema["paths"].items():
            for method, op in methods.items():
                tags = op.get("tags") or []
                self.assertTrue(tags, f"{method.upper()} {path} is missing an OpenAPI tag")
                self.assertTrue(set(tags) <= defined_tags, f"{method.upper()} {path} uses unknown tag {tags}")
                self.assertTrue(op.get("summary"), f"{method.upper()} {path} is missing an OpenAPI summary")
        resp = main.scalar_docs()
        html = bytes(resp.body).decode("utf-8")
        self.assertIn("@scalar/api-reference", html)
        self.assertIn('data-url="/openapi.json"', html)

    def test_audit_pdf_links_detects_missing_and_duplicate_files(self):
        lib = db.DATA_DIR / "lib"
        lib.mkdir()
        shared = lib / "shared.pdf"
        shared.write_bytes(b"%PDF-1.4\n")
        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = 'library:shared.pdf' WHERE id = 'release'")
            conn.execute("INSERT INTO work (id, title, edition, book_type) VALUES ('b2', 'Second', 'AD&D 1e', 'Sourcebook')")
            conn.execute("INSERT INTO release (id, work_id, pdf_path) VALUES ('r2', 'b2', 'library:shared.pdf')")
            conn.execute("INSERT INTO work (id, title, edition, book_type) VALUES ('b3', 'Missing Book', 'AD&D 1e', 'Adventure')")
            conn.execute("INSERT INTO release (id, work_id, pdf_path) VALUES ('r3', 'b3', 'library:gone.pdf')")

        req = Request({"type": "http", "method": "GET", "path": "/api/pdf-links/audit", "headers": []})
        with patch.object(settings, "PDF_ROOT", str(lib)), patch.object(settings, "ADMINS", set()):
            data = json.loads(main.audit_pdf_links(req).body)
        self.assertEqual(data["checked"], 3)
        self.assertEqual([m["release_id"] for m in data["missing"]], ["r3"])
        self.assertEqual(len(data["duplicates"]), 1)
        self.assertEqual({r["release_id"] for r in data["duplicates"][0]["releases"]}, {"release", "r2"})

        with patch.object(settings, "ADMINS", {"admin@example.com"}):
            with self.assertRaises(HTTPException) as denied:
                main.audit_pdf_links(req)
            self.assertEqual(denied.exception.status_code, 403)

    def test_bulk_edit_supports_series_levels_and_module_and_series_sort(self):
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, series, series_order) "
                "VALUES ('u1', 'Part One', 'AD&D 1e', 'Adventure', 'Saltmarsh', 1)"
            )
            conn.execute("INSERT INTO release (id, work_id) VALUES ('u1--orig', 'u1')")
        main.bulk_update(main.BulkIn(
            work_ids=["book"],
            work=main.WorkIn(series="Saltmarsh", level_min=2, level_max=4, module="U2"),
        ))
        detail = main.work_detail("book")
        self.assertEqual(detail["series"], "Saltmarsh")
        self.assertEqual((detail["level_min"], detail["level_max"]), (2, 4))
        self.assertEqual(detail["module"], "U2")

        with db.connect() as conn:
            conn.execute("UPDATE work SET series_order = 2 WHERE id = 'book'")
        ordered = main.books(publisher=None, series=["Saltmarsh"], sort="series", desc=False)
        self.assertEqual([b["work_id"] for b in ordered], ["u1", "book"])

        # Clearing series also clears series_order.
        main.bulk_update(main.BulkIn(work_ids=["book"], work=main.WorkIn(series="")))
        cleared = main.work_detail("book")
        self.assertIsNone(cleared["series"])
        self.assertIsNone(cleared["series_order"])

    def test_pdf_search_filters_by_book_type_and_setting(self):
        with db.connect() as conn:
            conn.execute("UPDATE work SET book_type = 'Adventure', setting = 'Ravenloft' WHERE id = 'book'")
            conn.execute("UPDATE release SET pdf_path = 'a.pdf' WHERE id = 'release'")
            conn.execute("INSERT INTO pdf_index (release_id, status, page_count, indexed_pages) VALUES ('release', 'done', 1, 1)")
            conn.execute("INSERT INTO pdf_text_page (release_id, page_number, text) VALUES ('release', 1, 'Strahd rules Barovia')")
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, setting) "
                "VALUES ('mm', 'Monster Manual', 'AD&D 1e', 'Monster Book', 'Setting Agnostic')"
            )
            conn.execute("INSERT INTO release (id, work_id, pdf_path) VALUES ('mm--orig', 'mm', 'b.pdf')")
            conn.execute("INSERT INTO pdf_index (release_id, status, page_count, indexed_pages) VALUES ('mm--orig', 'done', 1, 1)")
            conn.execute("INSERT INTO pdf_text_page (release_id, page_number, text) VALUES ('mm--orig', 4, 'Strahd vampire stats')")

        crit_type = main._pdf_search_criteria(q="Strahd", match="all", book_types=["Monster Book"])
        res_type = main.search_pdf_text(crit_type, limit=30, offset=0)
        self.assertEqual([r["release_id"] for r in res_type["results"]], ["mm--orig"])

        crit_setting = main._pdf_search_criteria(q="Strahd", match="all", setting=["Ravenloft"])
        res_setting = main.search_pdf_text(crit_setting, limit=30, offset=0)
        self.assertEqual([r["release_id"] for r in res_setting["results"]], ["release"])

    def test_pdf_bookmarks_crud_and_validation(self):
        # Cannot add bookmark without a linked PDF.
        with self.assertRaises(HTTPException) as no_pdf:
            main.add_bookmark("release", main.BookmarkIn(page_number=12, label="Magic Items"))
        self.assertEqual(no_pdf.exception.status_code, 422)

        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = 'book.pdf' WHERE id = 'release'")
        detail = main.add_bookmark("release", main.BookmarkIn(page_number=142, label="Magic Items"))
        detail = main.add_bookmark("release", main.BookmarkIn(page_number=10, label="Intro"))
        bms = detail["releases"][0]["bookmarks"]
        self.assertEqual([(b["page_number"], b["label"]) for b in bms], [(10, "Intro"), (142, "Magic Items")])

        after = main.delete_bookmark(bms[0]["id"])
        self.assertEqual([b["page_number"] for b in after["releases"][0]["bookmarks"]], [142])

    def test_store_url_validation_and_persistence(self):
        from pydantic import ValidationError
        for bad in ("javascript:alert(1)", "http://www.dmsguild.com/product/1", "not-a-url"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    main.WorkIn(store_url=bad)
        created = main.create_work(main.NewWork(
            title="Store Test",
            edition="AD&D 2e",
            book_type="Adventure",
            store_url="https://www.dmsguild.com/product/17158/b2-the-keep-on-the-borderlands-basic",
        ))
        self.assertEqual(
            created["store_url"],
            "https://www.dmsguild.com/product/17158/b2-the-keep-on-the-borderlands-basic",
        )
        updated = main.update_work(created["id"], main.WorkUpdate(store_url=""))
        self.assertIsNone(updated["store_url"])

    def test_pdf_for_sale_filter_returns_only_missing_pdfs_with_store_url(self):
        with db.connect() as conn:
            conn.execute("UPDATE work SET store_url = 'https://www.dmsguild.com/product/1/a' WHERE id = 'book'")
            conn.execute("INSERT INTO work (id, title, edition, book_type, store_url) VALUES ('owned-pdf', 'Owned PDF', 'AD&D 1e', 'Adventure', 'https://www.dmsguild.com/product/2/b')")
            conn.execute("INSERT INTO release (id, work_id, owned_pdf) VALUES ('owned-pdf--orig', 'owned-pdf', 1)")
            conn.execute("INSERT INTO work (id, title, edition, book_type, store_url) VALUES ('linked-pdf', 'Linked PDF', 'AD&D 1e', 'Adventure', 'https://www.dmsguild.com/product/3/c')")
            conn.execute("INSERT INTO release (id, work_id, pdf_path) VALUES ('linked-pdf--orig', 'linked-pdf', 'c.pdf')")
            conn.execute("INSERT INTO work (id, title, edition, book_type) VALUES ('no-store', 'No Store', 'AD&D 1e', 'Adventure')")
            conn.execute("INSERT INTO release (id, work_id) VALUES ('no-store--orig', 'no-store')")
        rows = main.books(publisher=None, pdf_for_sale=True)
        self.assertEqual([r["work_id"] for r in rows], ["book"])

    def test_page_count_filter_sort_validation_and_csv(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            main.WorkIn(page_count=0)
        main.update_work("book", main.WorkUpdate(page_count=128))
        short = main.create_work(main.NewWork(title="Short Module", edition="AD&D 1e", book_type="Adventure", page_count=32))
        long = main.create_work(main.NewWork(title="Big Tome", edition="AD&D 1e", book_type="Sourcebook", page_count=320))
        unrated = main.create_work(main.NewWork(title="Unknown Pages", edition="AD&D 1e", book_type="Other"))

        ranged = main.books(publisher=None, pages_min=50, pages_max=200)
        self.assertEqual([r["work_id"] for r in ranged], ["book"])

        asc = main.books(publisher=None, sort="pages", desc=False)
        self.assertEqual([r["work_id"] for r in asc], [short["id"], "book", long["id"], unrated["id"]])

        desc_rows = main.books(publisher=None, sort="pages", desc=True)
        self.assertEqual([r["work_id"] for r in desc_rows], [long["id"], "book", short["id"], unrated["id"]])

        resp = main.export_view_csv(rows=ranged)
        csv_rows = list(csv.DictReader(StringIO(bytes(resp.body).decode("utf-8-sig"))))
        self.assertEqual(csv_rows[0]["Pages"], "128")

    def test_physical_collector_notes_preserve_catalog_source(self):
        updated = main.update_release(
            "release",
            main.ReleaseIn(
                owned_physical=True,
                copy_condition="  Fine  ",
                price_paid=" $35 ",
                acquired_from=" Local Game Store ",
                acquired_date=" 2026-05 ",
            ),
        )
        rel = updated["releases"][0]
        self.assertEqual(rel["source"], "catalog")
        self.assertEqual(rel["copy_condition"], "Fine")
        self.assertEqual(rel["price_paid"], "$35")
        self.assertEqual(rel["acquired_from"], "Local Game Store")
        self.assertEqual(rel["acquired_date"], "2026-05")

    def test_custom_tags_crud_filter_search_and_bulk(self):
        detail = main.add_work_tag("book", main.TagIn(tag="  Current   Campaign  "))
        self.assertEqual(detail["tags"], ["Current Campaign"])
        # Case-insensitive dedupe
        detail = main.add_work_tag("book", main.TagIn(tag="current campaign"))
        self.assertEqual(detail["tags"], ["Current Campaign"])
        self.assertEqual(detail["source"], "catalog")

        other = main.create_work(main.NewWork(title="Untagged Book", edition="AD&D 1e", book_type="Adventure"))
        tagged = main.books(publisher=None, tag=["Current Campaign"])
        self.assertEqual([r["work_id"] for r in tagged], ["book"])
        searched = main.books(publisher=None, q="Current Campaign")
        self.assertEqual([r["work_id"] for r in searched], ["book"])

        main.bulk_update(main.BulkIn(work_ids=["book", other["id"]], add_tag="Wishlist"))
        wishlist = main.books(publisher=None, tag=["Wishlist"])
        self.assertEqual({r["work_id"] for r in wishlist}, {"book", other["id"]})

        main.bulk_update(main.BulkIn(work_ids=[other["id"]], remove_tag="wishlist"))
        self.assertEqual(main.work_detail(other["id"])["tags"], [])

        after = main.remove_work_tag("book", tag="current campaign")
        self.assertEqual(after["tags"], ["Wishlist"])

    def test_link_pdf_does_not_expand_environment_variables(self):
        lib = db.DATA_DIR / "lib"
        lib.mkdir()
        with patch.object(settings, "PDF_ROOT", str(lib)), patch.dict("os.environ", {"SECRET_TOKEN": "top-secret-value"}):
            with self.assertRaises(HTTPException) as raised:
                main.link_pdf("release", main.PdfIn(path=f"{lib}/$SECRET_TOKEN.pdf"))
        self.assertEqual(raised.exception.status_code, 422)
        self.assertNotIn("top-secret-value", str(raised.exception.detail))

    def test_docs_and_redoc_include_content_security_policy(self):
        async def ok(_request):
            return main.Response("ok")

        for path in ("/docs", "/redoc"):
            req = Request({"type": "http", "method": "GET", "path": path, "headers": []})
            resp = asyncio.run(main._read_only_guard(req, ok))
            csp = resp.headers.get("content-security-policy", "")
            self.assertIn("object-src 'none'", csp)
            self.assertIn("frame-ancestors 'self'", csp)

    def test_pdf_serving_skips_gzip_supports_head_range_and_etag_revalidation(self):
        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = ? WHERE id = 'release'", (str(self.pdf_path),))
        expected_size = self.pdf_path.stat().st_size

        async def asgi_request(path: str, method: str = "GET", headers: list[tuple[bytes, bytes]] | None = None):
            messages = []
            scope = {
                "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1", "method": method, "scheme": "http",
                "path": path, "raw_path": path.encode(), "query_string": b"",
                "root_path": "", "client": ("127.0.0.1", 1234), "server": ("test", 80),
                "headers": headers or [],
            }
            requested = False

            async def receive():
                nonlocal requested
                if not requested:
                    requested = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                messages.append(message)

            await asyncio.wait_for(main.app(scope, receive, send), timeout=5)
            start = next(m for m in messages if m["type"] == "http.response.start")
            resp_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
            return start["status"], resp_headers, body

        # GET with Accept-Encoding: gzip must NOT gzip PDFs or strip Content-Length.
        status, headers, body = asyncio.run(
            asgi_request("/pdf/release", "GET", [(b"accept-encoding", b"gzip, deflate, br")])
        )
        self.assertEqual(status, 200)
        self.assertNotIn("content-encoding", headers)
        self.assertEqual(headers["content-length"], str(expected_size))
        self.assertEqual(headers["accept-ranges"], "bytes")
        self.assertEqual(headers["cache-control"], "private, no-cache, no-transform")
        self.assertEqual(headers["x-accel-buffering"], "no")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(len(body), expected_size)

        # HEAD must return metadata with an empty body.
        head_status, head_headers, head_body = asyncio.run(
            asgi_request("/pdf/release", "HEAD", [(b"accept-encoding", b"gzip")])
        )
        self.assertEqual(head_status, 200)
        self.assertEqual(head_headers["content-length"], str(expected_size))
        self.assertEqual(head_headers["accept-ranges"], "bytes")
        self.assertEqual(head_body, b"")

        # Byte-range request returns 206 Partial Content.
        range_status, range_headers, range_body = asyncio.run(
            asgi_request("/pdf/release", "GET", [(b"accept-encoding", b"gzip"), (b"range", b"bytes=0-63")])
        )
        self.assertEqual(range_status, 206)
        self.assertEqual(range_headers["content-range"], f"bytes 0-63/{expected_size}")
        self.assertEqual(len(range_body), 64)
        self.assertTrue(range_body.startswith(b"%PDF-"))

        # Conditional GET with ETag returns 304 Not Modified.
        not_mod_status, _, not_mod_body = asyncio.run(
            asgi_request("/pdf/release", "GET", [(b"if-none-match", headers["etag"].encode())])
        )
        self.assertEqual(not_mod_status, 304)
        self.assertEqual(not_mod_body, b"")

    def test_summary_endpoint_reports_ownership_index_and_worker(self):
        with db.connect() as conn:
            conn.execute(
                "UPDATE release SET owned_physical = 1, pdf_path = ? WHERE id = 'release'",
                (str(self.pdf_path),),
            )
            conn.execute(
                "INSERT INTO pdf_index (release_id, status, page_count, indexed_pages, ocr_pages) "
                "VALUES ('release', 'done', 7, 7, 3)"
            )
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type) VALUES ('other', 'Other', 'AD&D 1e', 'Adventure')"
            )
            conn.execute("INSERT INTO release (id, work_id) VALUES ('other-r', 'other')")

        async def get(path):
            scope = {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
                "query_string": b"", "headers": [],
                "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
            }
            messages = []
            requested = False

            async def receive():
                nonlocal requested
                if not requested:
                    requested = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                messages.append(message)

            await asyncio.wait_for(main.app(scope, receive, send), timeout=5)
            start = next(m for m in messages if m["type"] == "http.response.start")
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
            return start["status"], json.loads(body)

        status, body = asyncio.run(get("/api/summary"))
        self.assertEqual(status, 200)
        self.assertEqual(body["books"], 2)
        self.assertEqual(body["owned_print"], 1)
        self.assertEqual(body["owned_pdf"], 1)
        self.assertEqual(body["pdfs_linked"], 1)
        self.assertEqual(body["pdfs_indexed"], 1)
        self.assertEqual(body["pages_indexed"], 7)
        self.assertEqual(body["ocr_pages"], 3)
        self.assertIn(body["worker"], ("paused", "offline"))
        self.assertEqual(pdf_indexer.status()["indexed_pages"], 7)

    def test_stats_endpoint_collector_analytics_and_etag(self):
        with db.connect() as conn:
            conn.execute(
                "UPDATE work SET setting = 'Forgotten Realms', series = 'Avatar', series_order = 1, page_count = 96 WHERE id = 'book'"
            )
            conn.execute(
                "INSERT INTO work (id, title, edition, book_type, setting, series, series_order, page_count) "
                "VALUES ('book2', 'Tantras', 'AD&D 2e', 'Adventure', 'Forgotten Realms', 'Avatar', 2, 128)"
            )
            conn.execute(
                "UPDATE release SET owned_physical = 1, copy_condition = 'Fine', price_paid = '$25.50', "
                "acquired_from = 'FLGS', acquired_date = '2025-06' WHERE id = 'release'"
            )
            conn.execute(
                "INSERT INTO release (id, work_id, owned_physical, owned_pdf, copy_condition, price_paid, acquired_date) "
                "VALUES ('rel2', 'book2', 1, 1, 'fine', '€15', '2026-01-10')"
            )
            conn.execute(
                "INSERT INTO release (id, work_id, release_kind, owned_physical, price_paid) "
                "VALUES ('rel3', 'book2', 'Reprint', 1, 'gift')"
            )

        async def get(path, headers=()):
            scope = {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
                "query_string": b"", "headers": list(headers),
                "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
            }
            messages = []
            requested = False

            async def receive():
                nonlocal requested
                if not requested:
                    requested = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                messages.append(message)

            await asyncio.wait_for(main.app(scope, receive, send), timeout=5)
            start = next(m for m in messages if m["type"] == "http.response.start")
            resp_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
            return start["status"], resp_headers, body

        status, headers, body = asyncio.run(get("/api/stats"))
        self.assertEqual(status, 200)
        self.assertIn("etag", headers)
        data = json.loads(body)
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["owned_physical"], 2)
        self.assertEqual(data["owned_pdf"], 1)
        self.assertEqual(data["owned_pages"], 224)
        self.assertEqual(data["collector"]["spend_by_currency"], {"$": 25.5, "€": 15.0})
        self.assertEqual(data["collector"]["priced_copies"], 2)
        self.assertEqual(data["collector"]["unparsed_prices"], 1)
        self.assertEqual(data["collector"]["conditions"], [{"condition": "Fine", "count": 2}])
        self.assertEqual(
            data["collector"]["acquisitions_by_year"],
            [{"year": "2026", "count": 1}, {"year": "2025", "count": 1}],
        )
        self.assertEqual(data["by_setting"][0]["setting"], "Forgotten Realms")
        self.assertEqual(data["by_series"][0]["series"], "Avatar")

        # Matching ETag returns 304 Not Modified.
        status_304, _, body_304 = asyncio.run(get("/api/stats", [(b"if-none-match", headers["etag"].encode())]))
        self.assertEqual(status_304, 304)
        self.assertEqual(body_304, b"")

        # Insurance CSV includes only physically owned releases with collector columns.
        ins = main.export_csv(scope="insurance")
        rows = list(csv.DictReader(StringIO(ins.body.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["Copy condition"], "Fine")
        self.assertEqual(rows[0]["Price paid"], "$25.50")
        self.assertEqual(rows[0]["Acquired from"], "FLGS")
        self.assertEqual(rows[0]["Acquired date"], "2025-06")

    def test_books_etag_and_work_fts_search(self):
        with db.connect() as conn:
            conn.execute("UPDATE work SET title = 'Keep on the Borderlands', notes = 'Caves of Chaos' WHERE id = 'book'")

        # FTS5 catalog search matches title and notes.
        self.assertEqual([b["work_id"] for b in db.list_books(q="Borderlands")], ["book"])
        self.assertEqual([b["work_id"] for b in db.list_books(q="Chaos")], ["book"])
        self.assertEqual(db.list_books(q="Nonexistent"), [])

        async def get_books(headers=()):
            scope = {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "GET", "scheme": "http", "path": "/api/books", "raw_path": b"/api/books",
                "query_string": b"q=Borderlands", "headers": list(headers),
                "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
            }
            messages = []
            requested = False

            async def receive():
                nonlocal requested
                if not requested:
                    requested = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                messages.append(message)

            await asyncio.wait_for(main.app(scope, receive, send), timeout=5)
            start = next(m for m in messages if m["type"] == "http.response.start")
            resp_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
            return start["status"], resp_headers, body

        status, headers, _ = asyncio.run(get_books())
        self.assertEqual(status, 200)
        self.assertIn("etag", headers)
        status_304, _, _ = asyncio.run(get_books([(b"if-none-match", headers["etag"].encode())]))
        self.assertEqual(status_304, 304)

        # Updating the DB invalidates the ETag.
        with db.connect() as conn:
            conn.execute("UPDATE work SET notes = 'Updated note' WHERE id = 'book'")
        status_after, headers_after, _ = asyncio.run(get_books([(b"if-none-match", headers["etag"].encode())]))
        self.assertEqual(status_after, 200)
        self.assertNotEqual(headers_after["etag"], headers["etag"])

    def test_public_pdfs_api_docs_toggles_and_rate_limiting(self):
        with db.connect() as conn:
            conn.execute("UPDATE release SET pdf_path = ? WHERE id = 'release'", (str(self.pdf_path),))

        def req(path, headers=(), client="10.0.0.5"):
            return Request({
                "type": "http", "method": "GET", "path": path, "query_string": b"",
                "headers": list(headers), "client": (client, 12345),
            })

        with patch.object(settings, "ADMINS", {"alice"}), \
             patch.object(settings, "PUBLIC_PDFS", False):
            with self.assertRaises(HTTPException) as ctx:
                main.serve_pdf("release", req("/pdf/release"))
            self.assertEqual(ctx.exception.status_code, 403)
            resp = main.serve_pdf("release", req("/pdf/release", [(b"remote-user", b"bob")]))
            self.assertEqual(resp.status_code, 200)

        with patch.object(settings, "ENABLE_API_DOCS", False):
            for doc_path in ("/docs", "/redoc", "/api/docs", "/openapi.json"):
                rejected = main._guard_rejection(req(doc_path))
                self.assertIsNotNone(rejected)
                self.assertEqual(rejected.status_code, 404)

        # Single-character 'any' search is rejected; rate limit returns 429 with Retry-After.
        with self.assertRaises(HTTPException) as ctx:
            main._pdf_search_criteria(q="a b", match="any")
        self.assertEqual(ctx.exception.status_code, 422)

        main._rate_limiter.clear()
        with patch.object(settings, "RATE_LIMIT_PER_MINUTE", 2):
            self.assertIsNone(main._guard_rejection(req("/api/search/pdf", client="10.0.0.99")))
            self.assertIsNone(main._guard_rejection(req("/api/search/pdf", client="10.0.0.99")))
            limited = main._guard_rejection(req("/api/search/pdf", client="10.0.0.99"))
            self.assertIsNotNone(limited)
            self.assertEqual(limited.status_code, 429)
            self.assertIn("retry-after", {k.lower() for k in limited.headers})
        main._rate_limiter.clear()


if __name__ == "__main__":
    unittest.main()
