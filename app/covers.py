"""Cover images: render page 1 of a linked PDF, or store an uploaded image."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from . import db

ALLOWED_UPLOAD = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
COVER_WIDTH = 400  # px; plenty for a shelf thumbnail and the detail drawer
PREVIEW_MAX_DIMENSION = 840
PREVIEW_JPEG_QUALITY = 82
COVER_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
_PDF_LOCK = Lock()
_VERSION_LOCK = Lock()
_VERSION_CACHE_KEY: tuple[str, int] | None = None
_VERSION_CACHE: dict[str, str] = {}
logger = logging.getLogger(__name__)


def _invalidate_version_cache() -> None:
    global _VERSION_CACHE_KEY
    with _VERSION_LOCK:
        _VERSION_CACHE_KEY = None
        _VERSION_CACHE.clear()


def cover_version(name: str) -> str:
    """Return a cache-busting token for ``name`` without stat'ing every cover per request."""
    global _VERSION_CACHE_KEY
    covers_dir = db.COVERS_DIR
    try:
        dir_mtime_ns = os.stat(covers_dir).st_mtime_ns
    except FileNotFoundError:
        return "0"
    key = (str(covers_dir), dir_mtime_ns)
    with _VERSION_LOCK:
        if _VERSION_CACHE_KEY != key:
            versions: dict[str, str] = {}
            try:
                with os.scandir(covers_dir) as it:
                    for entry in it:
                        if entry.is_file():
                            st = entry.stat()
                            versions[entry.name] = f"{st.st_mtime_ns:x}-{st.st_size:x}"
            except FileNotFoundError:
                pass
            _VERSION_CACHE.clear()
            _VERSION_CACHE.update(versions)
            _VERSION_CACHE_KEY = key
        return _VERSION_CACHE.get(name, "0")


def pdf_title(path: Path) -> str | None:
    import pymupdf

    try:
        with _PDF_LOCK, pymupdf.open(path) as doc:
            if doc.is_pdf and not doc.needs_pass:
                return ((doc.metadata or {}).get("title") or "")[:512] or None
    except (RuntimeError, ValueError, OSError) as exc:
        logger.debug("Could not read PDF title from %s; matching by filename: %s", path, exc)
    return None


def _safe_name(release_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", release_id)


def _in_covers_dir(name: str) -> Path:
    """Where ``name`` lives in the covers folder. Every cover path, read or written, goes
    through here: ``name`` must look like a stored cover and stay inside the folder."""
    # Stored names are _safe_name(release_id) plus an extension; anything else, including
    # hidden temporary files and "..", is never a cover.
    if not COVER_NAME.fullmatch(name):
        raise ValueError("Invalid cover file name")
    root = os.path.realpath(db.COVERS_DIR)
    candidate = os.path.realpath(os.path.join(root, name))
    if not candidate.startswith(root + os.sep):
        raise ValueError("Cover path is outside the covers folder")
    return Path(candidate)


def _clear_existing(release_id: str) -> None:
    """Delete this release's cover and its cached previews."""
    prefix = _safe_name(release_id) + "."
    for p in db.COVERS_DIR.iterdir():
        if p.name.startswith(prefix):
            p.unlink(missing_ok=True)
    _invalidate_version_cache()


def render_from_pdf(release_id: str, pdf_path: str) -> str:
    """Render the first page of ``pdf_path``; return the stored file name."""
    return save_pdf_cover(release_id, render_pdf_cover(pdf_path))


def render_pdf_cover(pdf_path: str) -> bytes:
    """Render without modifying stored covers or holding a database transaction."""
    import pymupdf  # imported lazily so the app still starts if it is missing

    with _PDF_LOCK, pymupdf.open(pdf_path) as doc:
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")
        page = doc.load_page(0)
        zoom = min(COVER_WIDTH / page.rect.width, PREVIEW_MAX_DIMENSION / page.rect.height)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes(output="jpg", jpg_quality=PREVIEW_JPEG_QUALITY)


def save_pdf_cover(release_id: str, data: bytes) -> str:
    _clear_existing(release_id)
    name = _safe_name(release_id) + ".jpg"
    _in_covers_dir(name).write_bytes(data)
    _invalidate_version_cache()
    return name


def _matches_image_type(content_type: str, data: bytes) -> bool:
    if content_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if content_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


def save_upload(release_id: str, content_type: str, data: bytes) -> str:
    ext = ALLOWED_UPLOAD.get(content_type)
    if not ext:
        raise ValueError("Cover must be a PNG, JPEG or WebP image")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Image is larger than 15 MB")
    if not _matches_image_type(content_type, data):
        raise ValueError("File contents do not match a valid PNG, JPEG or WebP image")
    _clear_existing(release_id)
    name = _safe_name(release_id) + ext
    _in_covers_dir(name).write_bytes(data)
    _invalidate_version_cache()
    return name


def remove(release_id: str) -> None:
    _clear_existing(release_id)


def cover_file(name: str) -> Path | None:
    """The stored cover called ``name``, or None. ``name`` comes from the request URL."""
    try:
        path = _in_covers_dir(name)
    except ValueError:
        return None
    return path if path.is_file() else None


def preview_file(name: str) -> Path | None:
    """Return a cached, display-sized preview for PNG/JPEG covers."""
    source = cover_file(name)
    if source is None or source.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return source

    source_stat = source.stat()
    for extension in (".jpg", ".png"):
        preview = source.with_name(f"{source.stem}.preview{extension}")
        try:
            if preview.stat().st_mtime_ns >= source_stat.st_mtime_ns:
                return preview
        except FileNotFoundError:
            pass

    with _PDF_LOCK:
        return _render_preview(source)


def _render_preview(source: Path) -> Path:
    import pymupdf  # imported lazily so the app still starts if it is missing

    pix = pymupdf.Pixmap(str(source))
    has_alpha = bool(pix.alpha)
    extension = ".png" if has_alpha else ".jpg"
    preview = source.with_name(f"{source.stem}.preview{extension}")

    scale = min(1, PREVIEW_MAX_DIMENSION / max(pix.width, pix.height))
    if scale < 1:
        pix = pymupdf.Pixmap(
            pix,
            max(1, round(pix.width * scale)),
            max(1, round(pix.height * scale)),
        )
    if not has_alpha and (pix.colorspace is None or pix.colorspace.n not in (1, 3)):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)

    with NamedTemporaryFile(dir=source.parent, prefix=f".{preview.name}.", suffix=".tmp", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        if has_alpha:
            pix.save(str(temporary), output="png")
        else:
            pix.save(str(temporary), output="jpg", jpg_quality=PREVIEW_JPEG_QUALITY)
        temporary.replace(preview)
    finally:
        temporary.unlink(missing_ok=True)
    return preview
