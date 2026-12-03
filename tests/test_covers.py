import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import covers, db, main


class CoverFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.covers = self.root / "covers"
        self.covers.mkdir()
        self.enterContext(patch.object(db, "COVERS_DIR", self.covers))
        (self.covers / "2e-phb--orig.webp").write_bytes(b"cover")
        (self.covers / ".2e-phb--orig.preview.jpg.tmp").write_bytes(b"partial")
        (self.root / "tracker.db").write_bytes(b"database")

    def test_serves_a_stored_cover(self):
        self.assertEqual(
            covers.cover_file("2e-phb--orig.webp"),
            Path(self.covers, "2e-phb--orig.webp").resolve(),
        )
        response = main.serve_cover("2e-phb--orig.webp")
        self.assertEqual(Path(response.path).name, "2e-phb--orig.webp")

    def test_rejects_names_outside_the_covers_folder(self):
        for name in (
            "../tracker.db",
            "..",
            ".",
            "",
            str(self.root / "tracker.db"),
            "..\\tracker.db",
            "covers/../../tracker.db",
            ".2e-phb--orig.preview.jpg.tmp",
            "missing.jpg",
        ):
            with self.subTest(name=name):
                self.assertIsNone(covers.cover_file(name))
                with self.assertRaises(HTTPException) as raised:
                    main.serve_cover(name)
                self.assertEqual(raised.exception.status_code, 404)

    def test_saved_covers_stay_in_the_covers_folder(self):
        png = b"\x89PNG\r\n\x1a\npayload"
        self.assertEqual(covers.save_upload("2e/phb", "image/png", png), "2e_phb.png")
        self.assertEqual((self.covers / "2e_phb.png").read_bytes(), png)
        self.assertEqual(covers.save_pdf_cover("a\\b", b"jpg"), "a_b.jpg")
        for release_id in ("../../escape", "..", ".hidden"):
            with self.subTest(release_id=release_id):
                with self.assertRaises(ValueError):
                    covers.save_upload(release_id, "image/png", png)
        self.assertFalse((self.root / "escape.png").exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["covers", "tracker.db"])

    def test_rejects_uploads_whose_bytes_do_not_match_their_image_type(self):
        for content_type, data in (
            ("image/png", b"<html>not a png</html>"),
            ("image/jpeg", b"\x89PNG\r\n\x1a\nactually-png"),
            ("image/webp", b"RIFF1234NOTW"),
        ):
            with self.subTest(content_type=content_type):
                with self.assertRaisesRegex(ValueError, "do not match"):
                    covers.save_upload("2e-phb--orig", content_type, data)
        self.assertEqual(
            covers.save_upload("2e-phb--orig", "image/webp", b"RIFF\x00\x00\x00\x00WEBPdata"),
            "2e-phb--orig.webp",
        )

    def test_clearing_a_cover_keeps_other_releases_covers(self):
        for name in ("2e-phb--orig.preview.jpg", "2e-phb--orig-2.jpg"):
            (self.covers / name).write_bytes(b"x")
        covers.remove("2e-phb--orig")
        self.assertEqual(
            sorted(p.name for p in self.covers.iterdir()),
            [".2e-phb--orig.preview.jpg.tmp", "2e-phb--orig-2.jpg"],
        )

    def test_rejects_a_symlink_that_leaves_the_covers_folder(self):
        link = self.covers / "escape.jpg"
        try:
            link.symlink_to(self.root / "tracker.db")
        except OSError:
            self.skipTest("Creating symlinks is not permitted here")
        self.assertIsNone(covers.cover_file("escape.jpg"))

    def test_rejects_oversized_pixel_dimensions_before_decoding(self):
        import struct
        # Minimal PNG header claiming 20000 x 20000 pixels (400 MP > 40 MP cap).
        bomb = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 20000, 20000) + b"\x00" * 10
        with self.assertRaisesRegex(ValueError, "40 megapixels"):
            covers.save_upload("2e-phb--orig", "image/png", bomb)

    def test_cover_version_caches_directory_scan_and_updates_on_change(self):
        self.assertEqual(covers.cover_version("missing.jpg"), "0")
        name = covers.save_upload("2e-dmg--orig", "image/jpeg", b"\xff\xd8\xffabc")
        v1 = covers.cover_version(name)
        self.assertNotEqual(v1, "0")
        self.assertEqual(covers.cover_version(name), v1)
        covers.save_upload("2e-dmg--orig", "image/jpeg", b"\xff\xd8\xffabcdef")
        self.assertNotEqual(covers.cover_version(name), v1)
        covers.remove("2e-dmg--orig")
        self.assertEqual(covers.cover_version(name), "0")

    def test_rejects_direct_preview_requests_to_prevent_recursive_generation(self):
        (self.covers / "2e-phb--orig.preview.jpg").write_bytes(b"\xff\xd8\xffpreview")
        self.assertIsNone(covers.cover_file("2e-phb--orig.preview.jpg"))
        self.assertIsNone(covers.preview_file("2e-phb--orig.preview.jpg"))
        with self.assertRaises(HTTPException) as raised:
            main.serve_cover("2e-phb--orig.preview.jpg")
        self.assertEqual(raised.exception.status_code, 404)
        self.assertFalse((self.covers / "2e-phb--orig.preview.preview.jpg").exists())

    def test_preview_skips_decoding_when_image_dimensions_cannot_be_parsed(self):
        unparseable = self.covers / "bad-header.png"
        unparseable.write_bytes(b"\x89PNG\r\n\x1a\nnot-an-ihdr-chunk")
        self.assertEqual(covers.preview_file("bad-header.png"), unparseable.resolve())
        self.assertFalse((self.covers / "bad-header.preview.png").exists())
        self.assertFalse((self.covers / "bad-header.preview.jpg").exists())


if __name__ == "__main__":
    unittest.main()
