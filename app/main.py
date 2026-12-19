"""FastAPI app: JSON API + static UI. Run with `python -m app` (see run.bat)."""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate
from io import StringIO
from itertools import groupby
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES
from starlette.staticfiles import NotModifiedResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import auth, backup, covers, db, pdf_import, pdf_indexer, seed, settings
from .version import APP_VERSION

STATIC_DIR = db.ROOT / "static"
logger = logging.getLogger(__name__)
# Shown to the user when a linked PDF's cover can't be rendered; the details go to the log,
# since PyMuPDF and file errors can include server paths.
COVER_RENDER_WARNING = (
    "PDF linked, but its first page couldn't be rendered as a cover. "
    "Upload a cover image instead, or check the server log for details."
)

OPENAPI_TAGS = [
    {"name": "Collection", "description": "Browse, search, and inspect books, box sets, and catalog metadata."},
    {"name": "Books & Releases", "description": "Editor-only endpoints for creating, editing, bulk-updating, and deleting books and printings."},
    {"name": "Covers & PDFs", "description": "Serve covers and linked PDFs, upload/reset covers, browse the configured PDF library, and link files."},
    {"name": "PDF Search & Indexing", "description": "Full-text search across indexed PDFs and editor controls for the OCR/indexing worker."},
    {"name": "PDF Library Import", "description": "Editor-only library scanner and batch-matching workflow for linking PDFs."},
    {"name": "Export & Backup", "description": "Download CSV inventories and export/restore portable JSON backups of user-owned data."},
    {"name": "Branding", "description": "Editor-only header title and logo customization."},
    {"name": "Auth & Access", "description": "Optional OpenID Connect sign-in (Pocket ID compatible), sessions, and admin access-group management."},
]

API_DESCRIPTION = """\
HTTP API for **D&D Collection Tracker**.

### Access & Authentication
- **Local installs** (no `DND_TRACKER_ADMINS` set): all endpoints are open for reading and editing.
- **Authenticated Docker deployments** (`DND_TRACKER_ADMINS` + `DND_TRACKER_TRUSTED_PROXIES`): the reverse proxy authenticates users and sends `Remote-User` / `Remote-Email`. Anyone can call read-only `GET` endpoints; only configured admins can call `POST`, `PATCH`, `DELETE`, and editor-only `GET` endpoints (`/api/backup.json`, `/api/pdf-library`, `/api/pdf-import/*`).
- **Purchase details** (price paid, acquired from/date, condition, and a printing's notes) are returned to editors only; the insurance CSV is editor-only too.
- **Cross-site protection:** Mutating requests with a cross-site `Sec-Fetch-Site` or mismatched `Origin` header are rejected (`403`). Non-browser scripts (`curl`, Python) work normally without browser `Origin` headers.

### Interactive Docs
- **Scalar:** `/api/docs`
- **ReDoc:** `/redoc`
- **Swagger UI:** `/docs`
- **OpenAPI JSON:** `/openapi.json`
"""

app = FastAPI(
    title="D&D Collection Tracker",
    version=APP_VERSION,
    description=API_DESCRIPTION,
    openapi_tags=OPENAPI_TAGS,
)
# Exclude PDFs from gzip: compressing large binary PDFs burns CPU on the event loop,
# strips Content-Length, and disables browser HTTP byte-range streaming.
# Level 6 rather than Starlette's 9: about half the CPU for a few percent more bytes.
app.add_middleware(
    GZipMiddleware,
    minimum_size=1000,
    compresslevel=6,
    exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/pdf"),
)


def _is_cross_site(request: Request) -> bool:
    fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if fetch_site and fetch_site not in ("same-origin", "none"):
        return True
    origin = request.headers.get("origin", "").strip()
    if origin:
        expected = (
            request.headers.get("x-forwarded-host", "").split(",")[0].strip()
            if settings.from_trusted_proxy(request)
            else ""
        ) or request.headers.get("host", "").strip()
        if not expected or urlsplit(origin).netloc.lower() != expected.lower():
            return True
    return False


_API_DOC_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/api/docs", "/openapi.json"})
_RATE_LIMITED_PATHS = frozenset({
    "/api/search/pdf",
    "/api/search/pdf.csv",
    "/api/export.csv",
    "/api/export-view.csv",
    "/auth/login",
    "/auth/oidc/callback",
})
MAX_PDF_SEARCH_TERMS = 10
MAX_PDF_SEARCH_EXPORT_PAGES = 20_000


class _RateLimiter:
    """Thread-safe sliding-window (60s) rate limiter keyed by client IP."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._lock = Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()

    def check(self, key: str, limit: int) -> int | None:
        """Record a hit; return Retry-After seconds if over ``limit``, else None."""
        if limit <= 0:
            return None
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry = max(1, int(self._window - (now - q[0])) + 1)
                return retry
            q.append(now)
            # Evict stale keys periodically to bound memory.
            if len(self._hits) > 2048:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
                for k in stale:
                    del self._hits[k]
        return None


_rate_limiter = _RateLimiter()


def _client_key(request: Request) -> str:
    if settings.from_trusted_proxy(request):
        raw_xff = request.headers.get("x-forwarded-for", "")
        hops = [ip.strip() for ip in raw_xff.split(",") if ip.strip()]
        if hops:
            for ip in reversed(hops):
                if ip not in settings.TRUSTED_PROXIES:
                    return ip
            return hops[-1]
    return request.client.host if request.client else "unknown"


def _is_protected_data_path(path: str) -> bool:
    if path.startswith("/api/") or path.startswith("/pdf/"):
        return True
    if path.startswith("/covers/") and not path.startswith("/covers/brand-logo"):
        return True
    if path in _API_DOC_PATHS:
        return True
    return False


def _guard_rejection(request: Request) -> JSONResponse | None:
    if not settings.allowed_client(request):
        return JSONResponse({"detail": "Open this app through its public address (behind the login)."}, status_code=403)
    if not settings.host_allowed(request.headers.get("host", "")):
        return JSONResponse(
            {"detail": "This host name isn't allowed for the tracker. Add it to DND_TRACKER_ALLOWED_HOSTS."},
            status_code=400,
        )
    path = request.url.path
    if not settings.ENABLE_API_DOCS and path in _API_DOC_PATHS:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if path in _RATE_LIMITED_PATHS and settings.RATE_LIMIT_PER_MINUTE > 0:
        retry_after = _rate_limiter.check(_client_key(request), settings.RATE_LIMIT_PER_MINUTE)
        if retry_after is not None:
            return JSONResponse(
                {"detail": "Too many requests. Please wait a moment and try again."},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
    if path in ("/healthz", "/auth/login", "/auth/oidc/callback", "/auth/me"):
        return None
    if path == "/auth/logout":
        if request.method not in ("GET", "HEAD", "OPTIONS") and _is_cross_site(request):
            return JSONResponse({"detail": "Cross-site state-changing requests are not allowed."}, status_code=403)
        return None

    is_read = request.method in ("GET", "HEAD", "OPTIONS")
    is_protected = _is_protected_data_path(path)
    # Skip auth DB lookups on public static assets (HTML, JS, CSS, brand logo, changelog).
    if is_read and not is_protected:
        return None

    ctx = auth.resolve_request_auth(request)
    if is_protected:
        if ctx.login_required:
            return JSONResponse(
                {"detail": "Sign in required.", "login_required": True, "session_stale": ctx.session_stale},
                status_code=401,
            )
        if not ctx.has_access:
            return JSONResponse(
                {
                    "detail": "Your account does not have access yet. Ask an administrator to assign you to a group.",
                    "access_pending": True,
                },
                status_code=403,
            )
    if not is_read:
        if not ctx.can_edit:
            return JSONResponse({"detail": "You have read-only access to this collection."}, status_code=403)
        if _is_cross_site(request):
            return JSONResponse({"detail": "Cross-site state-changing requests are not allowed."}, status_code=403)
    return None


def _apply_security_headers(path: str, headers: MutableHeaders) -> None:
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "same-origin")
    headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path in ("/docs", "/redoc"):
        headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' data: https://cdn.jsdelivr.net https://fonts.gstatic.com; "
            "img-src 'self' data: https://fastapi.tiangolo.com https://cdn.jsdelivr.net; "
            "connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'self'",
        )
    elif path != "/api/docs":
        headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'",
        )
    if path.startswith("/auth/") or path.startswith("/api/admin/"):
        headers["Cache-Control"] = "private, no-store"
    elif path.startswith("/api/pdf-import"):
        headers["Cache-Control"] = (
            "private, no-store, no-transform" if path == "/api/pdf-import/file" else "private, no-store"
        )
    elif path == "/api/pdf-library":
        headers["Cache-Control"] = "private, no-store"
    elif path.startswith("/api/") and path != "/api/docs":
        headers.setdefault("Cache-Control", "private, no-cache")


class _SecurityGuardMiddleware:
    """Only DND_TRACKER_ADMINS may change anything; everyone else can browse and read PDFs.

    Implemented as pure ASGI middleware rather than BaseHTTPMiddleware to avoid
    per-chunk stream-pumping overhead when serving large PDFs.
    """

    def __init__(self, asgi_app: ASGIApp) -> None:
        self.app = asgi_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        rejection = _guard_rejection(request)
        if rejection is not None:
            await rejection(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                _apply_security_headers(path, MutableHeaders(raw=message["headers"]))
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(_SecurityGuardMiddleware)


async def _read_only_guard(request: Request, call_next):
    """Callable guard helper shared with unit tests."""
    rejection = _guard_rejection(request)
    if rejection is not None:
        return rejection
    response = await call_next(request)
    _apply_security_headers(request.url.path, response.headers)
    return response


@app.on_event("startup")
def _startup() -> None:
    started = time.monotonic()
    settings.check_startup()
    t0 = time.monotonic()
    db.init_db()
    t1 = time.monotonic()
    n_works, n_rels = seed.seed(skip_if_unchanged=True)
    t2 = time.monotonic()
    pdf_import.recover_scan()
    t3 = time.monotonic()
    logger.info(
        "Startup complete in %.2fs (init_db=%.2fs, seed=%.2fs [%d works, %d releases], recover_scan=%.2fs)",
        t3 - started, t1 - t0, t2 - t1, n_works, n_rels, t3 - t2,
    )


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Container liveness: answers without touching the database (see app/healthcheck.py)."""
    return {"status": "ok"}


# ---------------------------------------------------------------- auth & access

def _require_admin(request: Request) -> auth.AuthContext:
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_edit:
        raise HTTPException(403, "You have read-only access to this collection.")
    return ctx


def _set_refresh_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=auth.REFRESH_COOKIE_NAME,
        value=token,
        max_age=settings.SESSION_TTL_HOURS * 3600,
        httponly=True,
        samesite="lax",
        secure=auth.cookie_secure(request),
        path=auth.REFRESH_COOKIE_PATH,
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(key=auth.SESSION_COOKIE_NAME, path="/", samesite="lax")
    response.delete_cookie(key=auth.REFRESH_COOKIE_NAME, path=auth.REFRESH_COOKIE_PATH, samesite="lax")


@app.get("/auth/me", tags=["Auth & Access"], summary="Get current authentication state and branding")
def auth_me(request: Request, response: Response):
    """Also where a signed-in user's groups are re-checked with the identity provider when due."""
    outcome, new_refresh = auth.revalidate_session(
        request.cookies.get(auth.SESSION_COOKIE_NAME), request.cookies.get(auth.REFRESH_COOKIE_NAME)
    )
    if new_refresh:
        _set_refresh_cookie(response, request, new_refresh)
    elif outcome == "ended":
        _clear_session_cookies(response)
    ctx = auth.resolve_request_auth(request)
    branding = _public_branding()
    return {**ctx.to_public_dict(), **branding}


@app.get("/auth/login", tags=["Auth & Access"], summary="Start OpenID Connect sign-in")
def auth_login(request: Request, next: str | None = None):
    if not settings.oidc_enabled():
        raise HTTPException(404, "OpenID Connect sign-in is not configured.")
    try:
        target, state_cookie = auth.start_oidc_login(request, next)
    except auth.OIDCError as exc:
        logger.warning("OIDC login start failed: %s", exc)
        raise HTTPException(502, str(exc)) from exc
    resp = RedirectResponse(target, status_code=302)
    resp.set_cookie(
        key=auth.OIDC_STATE_COOKIE_NAME,
        value=state_cookie,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=auth.cookie_secure(request),
        path="/auth/oidc/callback",
    )
    return resp


_OIDC_ERROR_REDIRECTS = {
    "access_denied": "/?auth_error=access_denied",
    "login_required": "/?auth_error=login_required",
    "consent_required": "/?auth_error=consent_required",
    "interaction_required": "/?auth_error=interaction_required",
    "account_disabled": "/?auth_error=account_disabled",
}


def _safe_local_redirect(raw: str | None) -> str:
    """Validate that a redirect target is strictly a local relative path (no host/scheme)."""
    if not raw:
        return "/"
    cleaned = raw.replace("\\", "").strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme or parsed.netloc or not cleaned.startswith("/") or cleaned.startswith("//"):
        return "/"
    return cleaned


@app.get("/auth/oidc/callback", tags=["Auth & Access"], summary="Complete OpenID Connect sign-in callback")
def auth_oidc_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    if not settings.oidc_enabled():
        raise HTTPException(404, "OpenID Connect sign-in is not configured.")
    if error:
        safe_log = re.sub(r"[\r\n]+", " ", (error_description or error).strip())[:200]
        logger.warning("OIDC provider returned error: %s", safe_log)
        target = _OIDC_ERROR_REDIRECTS.get(error.strip().lower(), "/?auth_error=provider_error")
        resp = RedirectResponse(target, status_code=302)
        resp.delete_cookie(key=auth.OIDC_STATE_COOKIE_NAME, path="/auth/oidc/callback", samesite="lax")
        return resp
    if not code or not state:
        raise HTTPException(400, "Missing OIDC authorization code or state.")
    try:
        raw_token, next_path, info = auth.complete_oidc_callback(request, code, state)
    except auth.AccountDisabledError:
        resp = RedirectResponse("/?auth_error=account_disabled", status_code=302)
        resp.delete_cookie(key=auth.OIDC_STATE_COOKIE_NAME, path="/auth/oidc/callback", samesite="lax")
        return resp
    except auth.OIDCError as exc:
        logger.warning("OIDC callback failed: %s", exc)
        raise HTTPException(400, str(exc)) from exc
    resp = RedirectResponse(_safe_local_redirect(next_path), status_code=302)
    resp.delete_cookie(key=auth.OIDC_STATE_COOKIE_NAME, path="/auth/oidc/callback", samesite="lax")
    resp.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=settings.SESSION_TTL_HOURS * 3600,
        httponly=True,
        samesite="lax",
        secure=auth.cookie_secure(request),
        path="/",
    )
    if info.get("refresh_token"):
        _set_refresh_cookie(resp, request, info["refresh_token"])
    else:
        resp.delete_cookie(key=auth.REFRESH_COOKIE_NAME, path=auth.REFRESH_COOKIE_PATH, samesite="lax")
    return resp


@app.post("/auth/logout", status_code=204, tags=["Auth & Access"], summary="Sign out of the current session")
def auth_logout(request: Request):
    auth.logout_session(request.cookies.get(auth.SESSION_COOKIE_NAME))
    resp = Response(status_code=204)
    _clear_session_cookies(resp)
    return resp


class AccessGroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    oidc_group: str | None = Field(default=None, max_length=120)
    is_guest_default: bool = False
    role: Literal["admin", "reader"] = "reader"
    can_read_pdfs: bool = True
    allow_all_works: bool = False
    editions: list[str] = Field(default_factory=list)
    book_types: list[str] = Field(default_factory=list)
    settings: list[str] = Field(default_factory=list)
    series: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    include_work_ids: list[str] = Field(default_factory=list)
    exclude_work_ids: list[str] = Field(default_factory=list)


class UserAccessPatch(BaseModel):
    role: Literal["admin", "reader", "disabled"] | None = None
    group_ids: list[str] | None = None


@app.get("/api/admin/access", tags=["Auth & Access"], summary="List users, access groups, and auth settings (admin only)")
def admin_list_access(request: Request):
    _require_admin(request)
    return auth.list_admin_access()


@app.post("/api/admin/groups", status_code=201, tags=["Auth & Access"], summary="Create an access group (admin only)")
def admin_create_group(request: Request, body: AccessGroupIn):
    _require_admin(request)
    try:
        return auth.save_access_group(body.model_dump())
    except sqlite3.IntegrityError:
        raise HTTPException(409, "An access group with that name already exists.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.patch("/api/admin/groups/{group_id}", tags=["Auth & Access"], summary="Update an access group (admin only)")
def admin_update_group(group_id: str, request: Request, body: AccessGroupIn):
    _require_admin(request)
    try:
        return auth.save_access_group(body.model_dump(), group_id=group_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except sqlite3.IntegrityError:
        raise HTTPException(409, "An access group with that name already exists.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/api/admin/groups/{group_id}", status_code=204, tags=["Auth & Access"], summary="Delete an access group (admin only)")
def admin_delete_group(group_id: str, request: Request):
    _require_admin(request)
    try:
        auth.delete_access_group(group_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(status_code=204)


@app.patch("/api/admin/users/{user_id}", status_code=204, tags=["Auth & Access"], summary="Update a user's role or assigned groups (admin only)")
def admin_update_user(user_id: str, request: Request, body: UserAccessPatch):
    _require_admin(request)
    try:
        auth.update_user_access(user_id, role=body.role, group_ids=body.group_ids)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(status_code=204)


@app.post("/api/admin/users/{user_id}/revoke-sessions", tags=["Auth & Access"], summary="Sign out all active sessions for a user (admin only)")
def admin_revoke_sessions(user_id: str, request: Request):
    _require_admin(request)
    try:
        revoked = auth.revoke_user_sessions(user_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"revoked": revoked}


@app.delete("/api/admin/users/{user_id}", status_code=204, tags=["Auth & Access"], summary="Delete a user and revoke their sessions (admin only)")
def admin_delete_user(user_id: str, request: Request):
    _require_admin(request)
    try:
        auth.delete_user(user_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(status_code=204)


# ---------------------------------------------------------------- helpers

def _cover_url(name: str | None) -> str | None:
    if not name:
        return None
    return f"/covers/{name}?v={covers.cover_version(name)}"


def _public_release(r: dict) -> dict:
    r = dict(r)
    r["cover_url"] = _cover_url(r.get("cover_path"))
    r["has_pdf"] = bool(r.get("pdf_path"))
    return r


def _get_release(conn, release_id: str) -> dict:
    row = conn.execute("SELECT * FROM release WHERE id = ?", (release_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Release not found")
    return dict(row)


def _split(v: str | None) -> list[str] | None:
    if not v:
        return None
    return [s for s in v.split("|") if s]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "book"


def _check_enum(value: str | None, allowed: list[str], name: str) -> None:
    if value is not None and value not in allowed:
        raise HTTPException(422, f"Unknown {name}: {value}")


# ---------------------------------------------------------------- read API

@app.get("/changelog", include_in_schema=False)
def changelog():
    return FileResponse(
        db.ROOT / "CHANGELOG.md",
        media_type="text/plain",
        headers={"Cache-Control": "no-cache"},
    )


SCALAR_VERSION = "1.86.1"
SCALAR_CDN_URL = f"https://cdn.jsdelivr.net/npm/@scalar/api-reference@{SCALAR_VERSION}/dist/browser/standalone.js"
SCALAR_SRI = "sha384-v1p/+OBXCeOjkLrNN8uhg7ZOlv9i0cnHZzvLyo2n6tk/P+xsqdL3Lqj89PT3V1Ly"


@app.get("/api/docs", include_in_schema=False)
def scalar_docs():
    """Interactive Scalar API reference backed by FastAPI's /openapi.json."""
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>D&amp;D Collection Tracker — API Reference</title>
</head>
<body>
  <script id="api-reference" data-url="/openapi.json"></script>
  <script src="{SCALAR_CDN_URL}" integrity="{SCALAR_SRI}" crossorigin="anonymous"></script>
</body>
</html>
"""
    return Response(
        html,
        media_type="text/html",
        headers={
            "Cache-Control": "no-cache",
            "Content-Security-Policy": (
                "default-src 'self'; "
                "script-src 'self' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "font-src 'self' data: https://cdn.jsdelivr.net; "
                "img-src 'self' data:; "
                "connect-src 'self'; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'self'"
            ),
        },
    )


@app.get("/api/meta", tags=["Collection"], summary="Get app metadata, filter choices, and branding")
def meta(request: Request):
    ctx = auth.resolve_request_auth(request)
    vis = auth.work_visibility_sql(ctx, alias="w")
    snap = db.meta_snapshot(visibility=vis)
    return {
        **ctx.to_public_dict(),
        "api_docs_enabled": settings.ENABLE_API_DOCS,
        "can_open_external": hasattr(os, "startfile"),
        "pdf_library_enabled": bool(settings.PDF_ROOT),
        "version": APP_VERSION,
        "editions": db.EDITIONS,
        "book_types": db.BOOK_TYPES,
        "publishers": snap["publishers"],
        "settings": snap["settings"],
        "series": snap["series"],
        "tags": snap["tags"],
        "release_kinds": db.RELEASE_KINDS,
        "year_min": snap["year_min"],
        "year_max": snap["year_max"],
        "brand_title": snap["brand_title"],
        "brand_logo_url": _cover_url(snap["brand_logo"]),
    }


def _public_branding() -> dict[str, str | None]:
    b = db.get_branding()
    return {
        "brand_title": b["brand_title"],
        "brand_logo_url": _cover_url(b["brand_logo"]),
    }


class BrandingIn(BaseModel):
    title: str | None = Field(default=None, max_length=80)


@app.patch("/api/branding", tags=["Branding"], summary="Update or reset custom header title")
def update_branding(body: BrandingIn):
    # None resets to default ("D&D Collection"); "" hides the text when a logo is set.
    value = None if body.title is None else body.title.strip()
    db.set_app_setting("brand_title", value)
    return _public_branding()


@app.post("/api/branding/logo", tags=["Branding"], summary="Upload a custom header logo (PNG, JPEG, or WebP)")
async def upload_brand_logo(file: UploadFile = File(...)):
    data = await file.read(covers.MAX_UPLOAD_BYTES + 1)
    content_type = file.content_type or ""

    def _save():
        try:
            name = covers.save_upload("brand-logo", content_type, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        db.set_app_setting("brand_logo", name)
        return _public_branding()

    return await run_in_threadpool(_save)


@app.delete("/api/branding/logo", tags=["Branding"], summary="Remove the custom header logo")
def remove_brand_logo():
    covers.remove("brand-logo")
    db.set_app_setting("brand_logo", None)
    return _public_branding()


def _weak_etag(*parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f'W/"{digest}"'


def _etag_matches(request: Request | None, etag: str) -> bool:
    if request is None:
        return False
    inm = request.headers.get("if-none-match", "").strip()
    if not inm:
        return False
    if inm == "*":
        return True
    bare = etag.removeprefix("W/")
    return any(tag.strip().removeprefix("W/") == bare for tag in inm.split(","))


@app.get("/api/stats", tags=["Collection"], summary="Get collection completion and collector analytics")
def stats(request: Request, response: Response):
    ctx = auth.resolve_request_auth(request)
    etag = _weak_etag("stats", db.db_version_token(), ctx.scope_fingerprint, str(int(ctx.can_edit)))
    if _etag_matches(request, etag):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, no-cache"})
    response.headers["ETag"] = etag
    # Spend, condition and acquisition rollups are purchase details: editors only.
    return db.collection_stats(visibility=auth.work_visibility_sql(ctx, alias="w"), collector=ctx.can_edit)


@app.get("/api/summary", tags=["Collection"], summary="Get a compact collection and indexing summary for dashboards")
def summary(request: Request):
    """Headline numbers for dashboard widgets such as Homepage's customapi: one small, uncached response."""
    ctx = auth.resolve_request_auth(request)
    visibility = auth.work_visibility_sql(ctx, alias="w")
    stats = db.collection_stats(visibility=visibility, collector=False)
    result = {
        "books": stats["total"],
        "owned_print": stats["owned_physical"],
        "owned_pdf": stats["owned_pdf"],
        "owned_any": stats["owned_any"],
    }
    if ctx.can_read_pdfs:
        index = pdf_indexer.status(visibility=visibility)
        if index["paused"]:
            worker = "paused"
        elif not index["worker_online"]:
            worker = "offline"
        elif index["processing"] or index["queued"]:
            worker = "indexing"
        else:
            worker = "idle"
        result.update(
            pdfs_linked=index["linked"],
            pdfs_indexed=index["done"],
            pages_indexed=index["indexed_pages"],
            ocr_pages=index["ocr_pages"],
            worker=worker,
        )
    return result


# What the shelf, grid and table views render. ?full=true returns every release and work column.
_BOOK_LIST_FIELDS = (
    "id", "work_id", "title", "edition", "book_type", "release_kind", "label", "display_year",
    "product_code", "module", "level_min", "level_max", "page_count", "setting", "parent_id",
    "parent_title", "content_count", "release_count", "own_hc", "own_pdf", "has_pdf",
    "pdf_release_id", "cover_url",
)
# Purchase details and private notes on a printing: editors only.
_COLLECTOR_FIELDS = ("copy_condition", "price_paid", "acquired_from", "acquired_date", "notes")


@dataclass(frozen=True)
class _BookFilterParams:
    editions: list[str] | None = None
    types: list[str] | None = None
    publishers: list[str] | None = None
    settings: list[str] | None = None
    series: list[str] | None = None
    tags: list[str] | None = None
    kinds: list[str] | None = None
    hide_kinds: list[str] | None = None
    year_min: int | None = None
    year_max: int | None = None
    level_min: int | None = None
    level_max: int | None = None
    pages_min: int | None = None
    pages_max: int | None = None
    owned: bool = False
    not_physically_owned: bool = False
    has_pdf: bool = False
    no_pdf: bool = False
    pdf_for_sale: bool = False
    q: str | None = None
    sort: str = "year"
    desc: bool = False
    all_releases: bool = False
    show_contents: bool = False


def _book_filters(
    edition: str | None = None,
    type: str | None = None,
    publisher: Annotated[list[str] | None, Query()] = None,
    kinds: str | None = None,
    hide_kinds: str | None = None,
    year_min: int | None = None,
    year_max: int | None = None,
    level_min: int | None = None,
    level_max: int | None = None,
    pages_min: int | None = None,
    pages_max: int | None = None,
    owned: bool = False,
    not_physically_owned: bool = False,
    has_pdf: bool = False,
    no_pdf: bool = False,
    pdf_for_sale: bool = False,
    q: str | None = None,
    sort: str = "year",
    desc: bool = False,
    all_releases: bool = False,
    contents: bool = False,
    setting: Annotated[list[str] | None, Query()] = None,
    series: Annotated[list[str] | None, Query()] = None,
    tag: Annotated[list[str] | None, Query()] = None,
) -> _BookFilterParams:
    """The collection view's query parameters, as arguments for db.list_books."""
    return _BookFilterParams(
        editions=_split(edition),
        types=_split(type),
        publishers=publisher,
        settings=setting,
        series=series,
        tags=tag,
        kinds=_split(kinds),
        hide_kinds=_split(hide_kinds),
        year_min=year_min,
        year_max=year_max,
        level_min=level_min,
        level_max=level_max,
        pages_min=pages_min,
        pages_max=pages_max,
        owned=owned,
        not_physically_owned=not_physically_owned,
        has_pdf=has_pdf,
        no_pdf=no_pdf,
        pdf_for_sale=pdf_for_sale,
        q=q,
        sort=sort,
        desc=desc,
        all_releases=all_releases,
        show_contents=contents,
    )


BookFilters = Annotated[_BookFilterParams, Depends(_book_filters)]


def _visible_books(ctx: auth.AuthContext, filters: _BookFilterParams) -> list[dict]:
    rows = db.list_books(
        editions=filters.editions,
        types=filters.types,
        publishers=filters.publishers,
        settings=filters.settings,
        series=filters.series,
        tags=filters.tags,
        kinds=filters.kinds,
        hide_kinds=filters.hide_kinds,
        year_min=filters.year_min,
        year_max=filters.year_max,
        level_min=filters.level_min,
        level_max=filters.level_max,
        pages_min=filters.pages_min,
        pages_max=filters.pages_max,
        owned=filters.owned,
        not_physically_owned=filters.not_physically_owned,
        has_pdf=filters.has_pdf,
        no_pdf=filters.no_pdf,
        pdf_for_sale=filters.pdf_for_sale,
        q=filters.q,
        sort=filters.sort,
        desc=filters.desc,
        all_releases=filters.all_releases,
        show_contents=filters.show_contents,
        visibility=auth.work_visibility_sql(ctx, alias="w"),
        child_visibility=auth.work_visibility_sql(ctx, alias="c"),
    )
    for r in rows:
        r["cover_url"] = _cover_url(r.get("cover_path"))
        if not ctx.can_edit:
            for key in _COLLECTOR_FIELDS:
                r[key] = None
    return rows


def books(request: Request = None, **params) -> list[dict]:  # type: ignore[assignment]
    """Every column of the rows GET /api/books lists for these query parameters."""
    return _visible_books(auth.resolve_request_auth(request), _book_filters(**params))


@app.get("/api/books", tags=["Collection"], summary="List, filter, search, and sort books or releases")
def list_collection(request: Request, filters: BookFilters, full: bool = False):
    """Rows carry the fields the collection views render; add ``full=true`` for every column."""
    ctx = auth.resolve_request_auth(request)
    etag = _weak_etag(
        "books", db.db_version_token(), ctx.scope_fingerprint, str(int(ctx.can_edit)), str(request.url.query)
    )
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    rows = _visible_books(ctx, filters)
    if not full:
        rows = [{key: row[key] for key in _BOOK_LIST_FIELDS} for row in rows]
    # Serialized here: FastAPI's generic encoder takes longer than the query on a full catalog.
    return Response(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
        media_type="application/json",
        headers=headers,
    )


def _hide_index_errors(rows: list[dict], request: Request) -> list[dict]:
    """Indexing errors can name server paths; only editors, who can fix them, see the text.
    Readers get no error text, and the UI shows "Indexing failed"."""
    if auth.resolve_request_auth(request).can_edit:
        return rows
    return [{**row, "error": None} if row.get("error") else row for row in rows]


@app.get("/api/pdf-index", tags=["PDF Search & Indexing"], summary="Get PDF indexing progress, worker status, and failures")
def pdf_index_status(request: Request):
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_read_pdfs:
        raise HTTPException(403, "You do not have permission to search or open PDFs.")
    status = pdf_indexer.status(visibility=auth.work_visibility_sql(ctx, alias="w"))
    status["failures"] = _hide_index_errors(status["failures"], request)
    return status


@app.get("/api/pdf-index/books", tags=["PDF Search & Indexing"], summary="List indexed or OCRed linked PDFs")
def pdf_index_books(
    request: Request,
    ocr_only: bool = True,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_read_pdfs:
        raise HTTPException(403, "You do not have permission to search or open PDFs.")
    vis_sql, vis_params = auth.work_visibility_sql(ctx, alias="w")
    vis_and = f"AND {vis_sql} " if vis_sql else ""
    with db.connect(read_only=True) as conn:
        rows = conn.execute(
            "SELECT r.id AS release_id, w.title, w.edition, r.release_kind, r.label, "
            "COALESCE(i.status, 'not_indexed') AS status, "
            "COALESCE(i.indexed_pages, 0) AS indexed_pages, "
            "COALESCE(i.page_count, 0) AS page_count, i.ocr_pages, i.error "
            "FROM release r JOIN work w ON w.id = r.work_id "
            "LEFT JOIN pdf_index i ON i.release_id = r.id "
            f"WHERE r.pdf_path IS NOT NULL AND (? = 0 OR i.ocr_pages > 0) {vis_and}"
            "ORDER BY i.ocr_pages DESC, w.title COLLATE NOCASE, r.release_kind "
            "LIMIT ? OFFSET ?",
            (ocr_only, *vis_params, limit, offset),
        ).fetchall()
    results = _hide_index_errors([dict(row) for row in rows], request)
    return {"results": results, "limit": limit, "offset": offset}


@app.post("/api/pdf-index", tags=["PDF Search & Indexing"], summary="Start, pause, resume, re-index, or retry PDF indexing")
def start_pdf_index(mode: str = Query("all", pattern="^(all|reindex|failed|pause|resume)$")):
    if mode == "pause":
        pdf_indexer.pause_worker()
        return {"queued": 0, "mode": mode}
    if mode == "resume":
        queued = pdf_indexer.enqueue_all()
        pdf_indexer.resume_worker()
        return {"queued": queued, "mode": mode}
    if mode == "failed":
        queued = pdf_indexer.retry_failed()
    else:
        queued = pdf_indexer.enqueue_all(force=mode == "reindex")
    pdf_indexer.resume_worker()
    return {"queued": queued, "mode": mode}


@app.post("/api/pdf-index/{release_id}/retry", tags=["PDF Search & Indexing"], summary="Queue one release for forced re-indexing")
def retry_pdf_index(release_id: str):
    with db.connect() as conn:
        release = conn.execute(
            "SELECT pdf_path FROM release WHERE id = ?", (release_id,)
        ).fetchone()
    if release is None or not release["pdf_path"]:
        raise HTTPException(404, "No linked PDF found for this release")
    pdf_indexer.enqueue(release_id, force=True)
    pdf_indexer.resume_worker()
    return {"queued": True, "release_id": release_id}


def _pdf_search_criteria(
    q: str = Query(..., min_length=1, max_length=200),
    match: str = Query("all", pattern="^(all|any|phrase)$"),
    edition: str | None = None,
    editions: Annotated[list[str] | None, Query()] = None,
    book_types: Annotated[list[str] | None, Query()] = None,
    setting: Annotated[list[str] | None, Query()] = None,
):
    edition = edition or None
    _check_enum(edition, db.EDITIONS, "edition")
    selected = list(dict.fromkeys(editions or []))
    for item in selected:
        _check_enum(item, db.EDITIONS, "edition")
    selected_types = list(dict.fromkeys(book_types or []))
    for item in selected_types:
        _check_enum(item, db.BOOK_TYPES, "book type")
    selected_settings = list(dict.fromkeys(s.strip() for s in (setting or []) if s is not None))
    terms = re.findall(r"[\w]+", q, flags=re.UNICODE)[:MAX_PDF_SEARCH_TERMS]
    if match == "any" and terms and all(len(t) < 2 for t in terms):
        raise HTTPException(422, "Enter at least one word with 2 or more characters for 'any word' search")
    if match == "phrase" and terms:
        match_query = f'"{" ".join(terms)}"*'
    else:
        operator = " AND " if match == "all" else " OR "
        match_query = operator.join(f'"{term}"*' for term in terms)
    return q, match, edition, selected, selected_types, selected_settings, match_query


PdfSearchCriteria = Annotated[
    tuple[str, str, str | None, list[str], list[str], list[str], str], Depends(_pdf_search_criteria)
]
PDF_MATCH_COLUMNS = "r.id AS release_id, w.title, w.edition, r.release_kind, r.label, pdf_text_page.page_number"
PDF_MATCH_ORDER = (
    " ORDER BY w.title COLLATE NOCASE, w.id, r.is_primary DESC, r.year, r.id, pdf_text_page.page_number"
)


def _pdf_match_sql(
    edition: str | None,
    editions: list[str],
    book_types: list[str],
    settings_list: list[str],
    vis_sql: str = "",
) -> str:
    sql = (
        " FROM pdf_text_fts "
        "JOIN pdf_text_page ON pdf_text_page.id = pdf_text_fts.rowid "
        "JOIN pdf_index ON pdf_index.release_id = pdf_text_page.release_id "
        "JOIN release r ON r.id = pdf_text_page.release_id "
        "JOIN work w ON w.id = r.work_id "
        "WHERE pdf_text_fts MATCH ? AND pdf_index.status = 'done' "
        "AND r.pdf_path IS NOT NULL "
    )
    if edition is not None:
        sql += "AND w.edition = ? "
    if editions:
        sql += "AND w.edition IN (" + ", ".join("?" for _ in editions) + ") "
    if book_types:
        sql += "AND w.book_type IN (" + ", ".join("?" for _ in book_types) + ") "
    if settings_list:
        sql += "AND TRIM(COALESCE(w.setting, '')) IN (" + ", ".join("?" for _ in settings_list) + ") "
    if vis_sql:
        sql += f"AND {vis_sql} "
    return sql


@app.get("/api/search/pdf", tags=["PDF Search & Indexing"], summary="Search full text of indexed PDFs")
def search_pdf_text(
    criteria: PdfSearchCriteria,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    request: Request = None,  # type: ignore[assignment]
):
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_read_pdfs:
        raise HTTPException(403, "You do not have permission to search or open PDFs.")
    q, match, edition, editions, book_types, settings_list, match_query = criteria
    result = {
        "query": q, "match": match, "edition": edition, "editions": editions,
        "book_types": book_types, "settings": settings_list,
    }
    if not match_query:
        return {**result, "total": 0, "results": []}
    vis_sql, vis_params = auth.work_visibility_sql(ctx, alias="w")
    sql = _pdf_match_sql(edition, editions, book_types, settings_list, vis_sql)
    params = (match_query, *([edition] if edition else []), *editions, *book_types, *settings_list, *vis_params)
    with db.connect(read_only=True) as conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT COUNT(*)" + sql, params).fetchone()[0]
        rows = conn.execute(
            "SELECT " + PDF_MATCH_COLUMNS + ", "
            "snippet(pdf_text_fts, 0, ?, ?, ' … ', 22) AS snippet"
            + sql + PDF_MATCH_ORDER + " LIMIT ? OFFSET ?",
            ("\x1f", "\x1e", *params, limit, offset),
        ).fetchall()
    return {**result, "total": total, "results": [dict(row) for row in rows]}


@app.get("/api/search/pdf.csv", tags=["PDF Search & Indexing"], summary="Export PDF full-text search matches as CSV (streamed, bounded)")
def export_pdf_search(criteria: PdfSearchCriteria, request: Request = None):  # type: ignore[assignment]
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_read_pdfs:
        raise HTTPException(403, "You do not have permission to search or open PDFs.")
    _, _, edition, editions, book_types, settings_list, match_query = criteria
    vis_sql, vis_params = auth.work_visibility_sql(ctx, alias="w")

    def _stream():
        buf = StringIO(newline="")
        writer = csv.writer(buf, lineterminator="\r\n")
        buf.write("\ufeff")
        writer.writerow([
            "Title", "Edition", "Book type", "Publisher", "Release",
            "Physical copy owned", "Matching PDF pages",
        ])
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)
        if not match_query:
            return
        with db.connect(read_only=True) as conn:
            rows = conn.execute(
                "SELECT " + PDF_MATCH_COLUMNS + ", w.book_type, r.publisher, r.owned_physical"
                + _pdf_match_sql(edition, editions, book_types, settings_list, vis_sql)
                + PDF_MATCH_ORDER + " LIMIT ?",
                (
                    match_query, *([edition] if edition else []), *editions, *book_types,
                    *settings_list, *vis_params, MAX_PDF_SEARCH_EXPORT_PAGES,
                ),
            )
            for _, matching_pages in groupby(rows, key=lambda row: row["release_id"]):
                first = next(matching_pages)
                pages = [first["page_number"], *(row["page_number"] for row in matching_pages)]
                release = first["release_kind"]
                if first["label"]:
                    release = f"{release} ({first['label']})"
                writer.writerow([
                    *(_csv_cell(first[key]) for key in ("title", "edition", "book_type", "publisher")),
                    _csv_cell(release),
                    "Yes" if first["owned_physical"] else "No",
                    _format_pdf_pages(pages),
                ])
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate(0)

    return StreamingResponse(
        _stream(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dnd-pdf-search.csv"'},
    )


def _format_pdf_pages(pages: list[int]) -> str:
    parts = []
    for _, run in groupby(enumerate(pages), key=lambda item: item[1] - item[0]):
        consecutive = [page for _, page in run]
        if len(consecutive) >= 3:
            parts.append(f"{consecutive[0]}-{consecutive[-1]}")
        else:
            parts.extend(str(page) for page in consecutive)
    return ", ".join(parts)


@app.get("/api/export.csv", tags=["Export & Backup"], summary="Export book inventory or collector insurance CSV by scope and edition")
def export_csv(scope: str, edition: str | None = None, request: Request = None):  # type: ignore[assignment]
    """Download a book-level inventory CSV (or per-copy insurance CSV), optionally scoped to one edition."""
    if scope not in {"all", "missing", "owned", "insurance"}:
        raise HTTPException(422, "Unknown export scope")
    if edition is not None and edition not in db.EDITIONS:
        raise HTTPException(422, f"Unknown edition: {edition}")

    ctx = auth.resolve_request_auth(request)
    if scope == "insurance" and not ctx.can_edit:
        raise HTTPException(403, "The insurance inventory is available to editors only.")
    vis = auth.work_visibility_sql(ctx, alias="w")
    if scope == "insurance":
        rows = db.export_insurance_releases(edition=edition, visibility=vis)
    else:
        physical_owned = {"all": None, "missing": False, "owned": True}[scope]
        rows = db.export_books(edition=edition, physical_owned=physical_owned, visibility=vis)
    filename = f"dnd-collection-{scope}{'-' + _slug(edition) if edition else ''}.csv"
    return _inventory_csv(rows, filename, collector=ctx.can_edit)


def _export_view_rows(request: Request, filters: BookFilters) -> list[dict]:
    return _visible_books(auth.resolve_request_auth(request), filters)


@app.get("/api/export-view.csv", tags=["Export & Backup"], summary="Export the current filtered and sorted collection view as CSV")
def export_view_csv(request: Request = None, rows: list[dict] = Depends(_export_view_rows)):  # type: ignore[assignment]
    """Download the same filtered, sorted releases returned by the collection API."""
    inventory = [
        {**row, "release_year": row["year"], "physically_owned": row["own_hc"], "release_notes": row.get("notes")}
        for row in rows
    ]
    return _inventory_csv(
        inventory, "dnd-collection-filtered.csv", collector=auth.resolve_request_auth(request).can_edit
    )


def _format_levels(level_min: int | None, level_max: int | None) -> str:
    if level_min is None:
        return ""
    if level_max is None:
        return f"{level_min}+"
    return str(level_min) if level_min == level_max else f"{level_min}-{level_max}"


def _inventory_csv(rows: list[dict], filename: str, *, collector: bool = True) -> Response:
    """``collector`` adds the purchase-detail columns, which only editors may download."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    collector_header = ["Copy condition", "Price paid", "Acquired from", "Acquired date", "Release notes"]
    writer.writerow([
        "Title", "Edition", "Book type", "First published", "Release year",
        "Release kind", "Publisher", "Product code", "Module", "Levels", "Series", "Series #",
        "Pages", "ISBN", "Setting", "Part of box set", "Physical copy owned",
        *(collector_header if collector else []),
    ])
    for row in rows:
        values = [
            row["title"], row["edition"], row["book_type"], row["first_year"],
            row["release_year"], row["release_kind"], row["publisher"],
            row["product_code"], row["module"], _format_levels(row.get("level_min"), row.get("level_max")),
            row.get("series"), row.get("series_order"), row.get("page_count"),
            row["isbn"], row["setting"], row["parent_title"],
            "Yes" if row["physically_owned"] else "No",
        ]
        if collector:
            values += [
                row.get("copy_condition"), row.get("price_paid"),
                row.get("acquired_from"), row.get("acquired_date"), row.get("release_notes"),
            ]
        writer.writerow([_csv_cell(value) for value in values])

    return _csv_response(output, filename)


def _csv_response(output: StringIO, filename: str) -> Response:
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@app.get("/api/backup.json", tags=["Export & Backup"], summary="Download a JSON backup of user-owned collection data (editor only)")
def export_backup(request: Request):
    """Download a JSON backup of user-owned data (ownership, notes, custom entries, PDF links)."""
    if not auth.resolve_request_auth(request).can_edit:
        raise HTTPException(403, "You have read-only access to this collection.")
    payload = backup.export_user_data()
    filename = f"dnd-collection-backup-{date.today().isoformat()}.json"
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@app.post("/api/backup/import", tags=["Export & Backup"], summary="Restore or merge a JSON backup into the collection")
async def import_backup(file: UploadFile = File(...)):
    """Restore/merge a JSON user-data backup into the current collection."""
    raw = await file.read(backup.MAX_IMPORT_BYTES + 1)
    if len(raw) > backup.MAX_IMPORT_BYTES:
        raise HTTPException(422, "Backup file is larger than 20 MB")

    def _restore():
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(422, f"Invalid JSON backup file: {exc}") from exc
        try:
            return backup.import_user_data(payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    return await run_in_threadpool(_restore)


@app.get("/api/works/{work_id}", tags=["Collection"], summary="Get full details, releases, box-set contents, and series siblings for a book")
def get_work(work_id: str, request: Request):
    ctx = auth.resolve_request_auth(request)
    out = work_detail(work_id, ctx=ctx)
    if not ctx.can_edit:
        for r in out["releases"]:
            r["pdf_path"] = None  # read-only visitors don't need file-server paths
            for key in _COLLECTOR_FIELDS:
                r[key] = None
    return out


def work_detail(work_id: str, *, ctx: auth.AuthContext | None = None):
    work_sql = (
        "SELECT w.*, (SELECT COALESCE(json_group_array(tag), '[]') FROM "
        "(SELECT tag FROM work_tag WHERE work_id = w.id ORDER BY tag COLLATE NOCASE)) AS _tags_json "
        "FROM work w WHERE w.id = ?"
    )
    vis_sql, vis_params = auth.work_visibility_sql(ctx, alias="w")
    vis_and = f" AND {vis_sql}" if vis_sql else ""
    with db.connect(read_only=True) as conn:
        w = conn.execute(work_sql, (work_id,)).fetchone()
        if w is None:
            redirect = conn.execute("SELECT work_id FROM catalog_work_redirect WHERE old_id=?", (work_id,)).fetchone()
            if redirect:
                work_id = redirect["work_id"]
                w = conn.execute(work_sql, (work_id,)).fetchone()
        if w is None or not auth.can_view_work(conn, ctx, work_id):
            raise HTTPException(404, "Book not found")
        rels = conn.execute(
            "SELECT r.*, i.ocr_pages, i.page_count AS pdf_page_count "
            "FROM release r LEFT JOIN pdf_index i ON i.release_id = r.id "
            "WHERE r.work_id = ? ORDER BY r.is_primary DESC, r.year, r.id",
            (work_id,),
        ).fetchall()
        bookmarks_by_release: dict[str, list[dict]] = {}
        pdf_rel_ids = [r["id"] for r in rels if r["pdf_path"]]
        if pdf_rel_ids:
            marks = ",".join("?" * len(pdf_rel_ids))
            for bm in conn.execute(
                f"SELECT id, release_id, page_number, label FROM pdf_bookmark "
                f"WHERE release_id IN ({marks}) ORDER BY page_number, id",
                pdf_rel_ids,
            ):
                bookmarks_by_release.setdefault(bm["release_id"], []).append({
                    "id": bm["id"],
                    "page_number": bm["page_number"],
                    "label": bm["label"],
                })
        parent = (
            conn.execute(
                f"SELECT w.id, w.title FROM work w WHERE w.id = ?{vis_and}",
                (w["parent_id"], *vis_params),
            ).fetchone()
            if w["parent_id"]
            else None
        )
        children = conn.execute(
            f"SELECT w.id, w.title, w.book_type, w.first_year FROM work w "
            f"WHERE w.parent_id = ?{vis_and} ORDER BY w.title",
            (work_id, *vis_params),
        ).fetchall()
        child_releases: dict[str, list[dict]] = {}
        if children:
            child_ids = [c["id"] for c in children]
            marks = ",".join("?" * len(child_ids))
            for row in conn.execute(
                f"SELECT r.* FROM release r WHERE r.work_id IN ({marks}) ORDER BY r.is_primary DESC, r.year",
                child_ids,
            ):
                child_releases.setdefault(row["work_id"], []).append(dict(row))
        kids = []
        for c in children:
            crels = child_releases.get(c["id"], [])
            face = next((r for r in crels if r["cover_path"]), crels[0] if crels else {})
            pdf = next((r for r in crels if r["pdf_path"]), None)
            kids.append({
                **dict(c),
                "cover_url": _cover_url(face.get("cover_path")),
                "pdf_release_id": pdf["id"] if pdf else None,
                "owned_physical": any(r["owned_physical"] for r in crels),
                "owned_pdf": any(r["owned_pdf"] or r["pdf_path"] for r in crels),
            })
        series_books = []
        if w["series"] and w["series"].strip():
            series_rows = conn.execute(
                "SELECT w.id, w.title, w.edition, w.first_year, w.module, w.series_order, "
                "EXISTS(SELECT 1 FROM release r WHERE r.work_id = w.id AND r.owned_physical = 1) AS owned_physical, "
                "EXISTS(SELECT 1 FROM release r WHERE r.work_id = w.id AND (r.owned_pdf = 1 OR r.pdf_path IS NOT NULL)) AS owned_pdf "
                f"FROM work w WHERE TRIM(w.series) = TRIM(?){vis_and} "
                "ORDER BY w.series_order IS NULL, w.series_order, w.first_year, w.title COLLATE NOCASE",
                (w["series"], *vis_params),
            ).fetchall()
            series_books = [
                {**dict(r), "owned_physical": bool(r["owned_physical"]), "owned_pdf": bool(r["owned_pdf"])}
                for r in series_rows
            ]
    out = dict(w)
    out["tags"] = json.loads(out.pop("_tags_json", "[]") or "[]")
    out["releases"] = [
        {**_public_release(dict(r)), "bookmarks": bookmarks_by_release.get(r["id"], [])}
        for r in rels
    ]
    out["parent"] = dict(parent) if parent else None
    out["contents"] = kids
    out["series_books"] = series_books
    return out


@app.get("/api/boxsets", tags=["Collection"], summary="List books eligible to act as a parent box set")
def boxsets(request: Request = None):  # type: ignore[assignment]
    """Works that can hold other books (anything not itself inside a set)."""
    vis_sql, vis_params = auth.work_visibility_sql(auth.resolve_request_auth(request), alias="w")
    vis_and = f" AND {vis_sql}" if vis_sql else ""
    with db.connect(read_only=True) as conn:
        rows = conn.execute(
            f"SELECT w.id, w.title, w.edition, w.book_type, w.first_year FROM work w "
            f"WHERE w.parent_id IS NULL{vis_and} "
            "ORDER BY (w.book_type != 'Boxed Set'), w.title",
            vis_params,
        ).fetchall()
    return [dict(r) for r in rows]


def _check_parent(conn, work_id: str | None, parent_id: str | None) -> None:
    if not parent_id:
        return
    if parent_id == work_id:
        raise HTTPException(422, "A book can't be inside itself")
    p = conn.execute("SELECT parent_id FROM work WHERE id = ?", (parent_id,)).fetchone()
    if p is None:
        raise HTTPException(422, "That box set doesn't exist")
    if p["parent_id"]:
        raise HTTPException(422, "Box sets can't be nested inside another book")
    if work_id and conn.execute("SELECT 1 FROM work WHERE parent_id = ?", (work_id,)).fetchone():
        raise HTTPException(422, "This book contains other books, so it can't go inside a set")


# ---------------------------------------------------------------- write API

class WorkIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    edition: str | None = Field(default=None, max_length=60)
    book_type: str | None = Field(default=None, max_length=60)
    first_year: int | None = Field(default=None, ge=1900, le=2100)
    setting: str | None = Field(default=None, max_length=120)
    module: str | None = Field(default=None, max_length=60)
    level_min: int | None = Field(default=None, ge=0, le=50)
    level_max: int | None = Field(default=None, ge=0, le=50)
    series: str | None = Field(default=None, max_length=200)
    series_order: int | None = Field(default=None, ge=1, le=999)
    page_count: int | None = Field(default=None, ge=1, le=99999)
    store_url: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=20000)
    parent_id: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def check_levels(self):
        if self.level_max is not None and self.level_min is None:
            raise ValueError("Set a minimum level when specifying a maximum level")
        if self.level_min is not None and self.level_max is not None and self.level_max < self.level_min:
            raise ValueError("Maximum level must be at least the minimum level")
        if self.series is not None:
            self.series = self.series.strip() or None
        if self.series_order is not None and not self.series:
            raise ValueError("Set a series name when specifying a series book number")
        if self.store_url is not None:
            self.store_url = self.store_url.strip() or None
            if self.store_url is not None:
                parsed = urlsplit(self.store_url)
                if parsed.scheme != "https" or not parsed.netloc:
                    raise ValueError("Store URL must be an https:// link")
        return self


class ReleaseIn(BaseModel):
    release_kind: str | None = Field(default=None, max_length=60)
    label: str | None = Field(default=None, max_length=200)
    year: int | None = Field(default=None, ge=1900, le=2100)
    publisher: str | None = Field(default=None, max_length=120)
    product_code: str | None = Field(default=None, max_length=80)
    isbn: str | None = Field(default=None, max_length=40)
    is_primary: bool | None = None
    owned_physical: bool | None = None
    owned_pdf: bool | None = None
    copy_condition: str | None = Field(default=None, max_length=60)
    price_paid: str | None = Field(default=None, max_length=40)
    acquired_from: str | None = Field(default=None, max_length=120)
    acquired_date: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=20000)

    @model_validator(mode="after")
    def clean_collector_fields(self):
        for name in ("copy_condition", "price_paid", "acquired_from", "acquired_date"):
            val = getattr(self, name)
            if val is not None:
                setattr(self, name, val.strip() or None)
        return self


class WorkUpdate(WorkIn):
    release_id: str | None = None
    release: ReleaseIn | None = None


class NewWork(WorkIn):
    title: str = Field(max_length=300)
    edition: str = Field(max_length=60)
    book_type: str = Field(max_length=60)
    release: ReleaseIn | None = None


class PdfIn(BaseModel):
    path: str | None = None
    library_path: str | None = None


@app.post("/api/works", status_code=201, tags=["Books & Releases"], summary="Create a custom book with its initial release")
def create_work(body: NewWork):
    _check_enum(body.edition, db.EDITIONS, "edition")
    _check_enum(body.book_type, db.BOOK_TYPES, "book type")
    rel = body.release or ReleaseIn()
    _check_enum(rel.release_kind, db.RELEASE_KINDS, "release kind")
    with db.connect() as conn:
        _check_parent(conn, None, body.parent_id)
        base = "user-" + _slug(f"{body.edition}-{body.title}")
        wid, n = base, 2
        while conn.execute("SELECT 1 FROM work WHERE id = ?", (wid,)).fetchone():
            wid, n = f"{base}-{n}", n + 1
        conn.execute(
            "INSERT INTO work (id, title, edition, book_type, first_year, setting, module, level_min, level_max, "
            "series, series_order, page_count, store_url, notes, parent_id, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')",
            (wid, body.title.strip(), body.edition, body.book_type, body.first_year, body.setting,
             (body.module or "").strip() or None, body.level_min, body.level_max,
             body.series, body.series_order, body.page_count, body.store_url, body.notes,
             body.parent_id or None),
        )
        conn.execute(
            "INSERT INTO release (id, work_id, release_kind, label, year, publisher, product_code, isbn, "
            "is_primary, owned_physical, owned_pdf, copy_condition, price_paid, acquired_from, acquired_date, source) "
            "VALUES (?,?,?,?,?,?,?,?,1,?,?,?,?,?,?,'user')",
            (
                f"{wid}--u1", wid, rel.release_kind or "Original", rel.label,
                rel.year if rel.year is not None else body.first_year,
                rel.publisher, rel.product_code, rel.isbn,
                int(bool(rel.owned_physical)), int(bool(rel.owned_pdf)),
                rel.copy_condition, rel.price_paid, rel.acquired_from, rel.acquired_date,
            ),
        )
    return work_detail(wid)


@app.patch("/api/works/{work_id}", tags=["Books & Releases"], summary="Update a book (and optionally its shelf-default release)")
def update_work(work_id: str, body: WorkUpdate):
    _check_enum(body.edition, db.EDITIONS, "edition")
    _check_enum(body.book_type, db.BOOK_TYPES, "book type")
    if body.release:
        _check_enum(body.release.release_kind, db.RELEASE_KINDS, "release kind")
    if (body.release_id is None) != (body.release is None):
        raise HTTPException(422, "A release id and release details must be provided together")

    fields = body.model_dump(exclude={"release_id", "release"}, exclude_unset=True)
    if "parent_id" in fields:
        fields["parent_id"] = fields["parent_id"] or None
    release_fields = body.release.model_dump(exclude_unset=True) if body.release else {}
    with db.connect() as conn:
        if "module" in fields:
            fields["module"] = (fields["module"] or "").strip()
            current = conn.execute("SELECT module FROM work WHERE id = ?", (work_id,)).fetchone()
            # A blank left blank is not a change; clearing a set module is stored as "".
            if current and not fields["module"] and not current["module"]:
                del fields["module"]
        if fields:
            catalog_fields = {"title", "edition", "book_type", "first_year", "setting", "module", "level_min", "level_max", "series", "series_order", "page_count", "store_url", "parent_id"}
            sets = ", ".join(f"{k} = ?" for k in fields)
            # Editing catalog data marks the row as user-owned so a re-seed keeps it.
            extra = ", source = 'user'" if catalog_fields & fields.keys() else ""
            if "parent_id" in fields:
                _check_parent(conn, work_id, fields["parent_id"])
            cur = conn.execute(f"UPDATE work SET {sets}{extra} WHERE id = ?", (*fields.values(), work_id))
            if cur.rowcount == 0:
                raise HTTPException(404, "Book not found")
        elif not conn.execute("SELECT 1 FROM work WHERE id = ?", (work_id,)).fetchone():
            raise HTTPException(404, "Book not found")

        if release_fields:
            release = conn.execute(
                "SELECT * FROM release WHERE id = ? AND work_id = ?",
                (body.release_id, work_id),
            ).fetchone()
            if release is None:
                raise HTTPException(404, "Release not found for this book")
            for key in ("is_primary", "owned_physical", "owned_pdf"):
                if key in release_fields:
                    release_fields[key] = int(bool(release_fields[key]))
            catalog_fields = set(release_fields) - set(db.USER_FIELDS) - {"is_primary"}
            sets = ", ".join(f"{key} = ?" for key in release_fields)
            extra = ", source = 'user'" if catalog_fields else ""
            conn.execute(
                f"UPDATE release SET {sets}{extra} WHERE id = ? AND work_id = ?",
                (*release_fields.values(), body.release_id, work_id),
            )
            if "is_primary" in release_fields:
                db.set_primary_release(
                    conn, work_id, release["id"], is_primary=bool(release_fields["is_primary"])
                )
    return work_detail(work_id)


def _clean_tag(raw: str) -> str:
    tag = " ".join(raw.split())
    if not tag or len(tag) > 40:
        raise HTTPException(422, "Tag must be between 1 and 40 characters")
    return tag


class TagIn(BaseModel):
    tag: str = Field(min_length=1, max_length=40)


@app.post("/api/works/{work_id}/tags", status_code=201, tags=["Books & Releases"], summary="Add a custom tag to a book")
def add_work_tag(work_id: str, body: TagIn):
    tag = _clean_tag(body.tag)
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM work WHERE id = ?", (work_id,)).fetchone():
            raise HTTPException(404, "Book not found")
        existing = conn.execute(
            "SELECT tag FROM work_tag WHERE work_id = ? AND tag = ? COLLATE NOCASE",
            (work_id, tag),
        ).fetchone()
        if not existing:
            conn.execute("INSERT INTO work_tag (work_id, tag) VALUES (?, ?)", (work_id, tag))
    return work_detail(work_id)


@app.delete("/api/works/{work_id}/tags", tags=["Books & Releases"], summary="Remove a custom tag from a book")
def remove_work_tag(work_id: str, tag: str = Query(..., min_length=1, max_length=40)):
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM work WHERE id = ?", (work_id,)).fetchone():
            raise HTTPException(404, "Book not found")
        conn.execute(
            "DELETE FROM work_tag WHERE work_id = ? AND tag = ? COLLATE NOCASE",
            (work_id, " ".join(tag.split())),
        )
    return work_detail(work_id)


EntityId = Annotated[str, Field(min_length=1, max_length=256)]


class BulkRelease(BaseModel):
    publisher: str | None = Field(default=None, max_length=120)
    owned_physical: bool | None = None
    owned_pdf: bool | None = None


class BulkIn(BaseModel):
    work_ids: list[EntityId] = Field(default_factory=list, max_length=5000)
    release_ids: list[EntityId] = Field(default_factory=list, max_length=5000)  # the shelf releases that were selected (for owned flags etc.)
    work: WorkIn | None = None
    release: BulkRelease | None = None
    add_tag: str | None = Field(default=None, max_length=40)
    remove_tag: str | None = Field(default=None, max_length=40)


@app.post("/api/bulk", tags=["Books & Releases"], summary="Apply a bulk edit to multiple books or releases in one transaction")
def bulk_update(body: BulkIn):
    """Apply the same change to many books at once, all-or-nothing."""
    wf = body.work.model_dump(exclude_unset=True) if body.work else {}
    rf = body.release.model_dump(exclude_unset=True) if body.release else {}
    add_tag = _clean_tag(body.add_tag) if body.add_tag is not None and body.add_tag.strip() else None
    remove_tag = _clean_tag(body.remove_tag) if body.remove_tag is not None and body.remove_tag.strip() else None
    wf.pop("title", None)  # titles are never bulk-edited
    _check_enum(wf.get("edition"), db.EDITIONS, "edition")
    _check_enum(wf.get("book_type"), db.BOOK_TYPES, "book type")
    if "parent_id" in wf:
        wf["parent_id"] = wf["parent_id"] or None
    if "module" in wf:
        wf["module"] = (wf["module"] or "").strip()
    if "series" in wf and not wf["series"]:
        wf["series_order"] = None
    for k in ("owned_physical", "owned_pdf"):
        if k in rf:
            rf[k] = int(bool(rf[k]))
    if not wf and not rf and not add_tag and not remove_tag:
        raise HTTPException(422, "Nothing to change")
    with db.connect() as conn:
        if wf:
            sets = ", ".join(f"{k} = ?" for k in wf) + ", source = 'user'"
            for wid in body.work_ids:
                if "parent_id" in wf:
                    try:
                        _check_parent(conn, wid, wf["parent_id"])
                    except HTTPException as e:
                        title = conn.execute("SELECT title FROM work WHERE id = ?", (wid,)).fetchone()
                        raise HTTPException(422, f"{title['title'] if title else wid}: {e.detail}")
                conn.execute(f"UPDATE work SET {sets} WHERE id = ?", (*wf.values(), wid))
        if rf:
            extra = ", source = 'user'" if "publisher" in rf else ""
            sets = ", ".join(f"{k} = ?" for k in rf) + extra
            for rid in body.release_ids:
                conn.execute(f"UPDATE release SET {sets} WHERE id = ?", (*rf.values(), rid))
        if add_tag:
            for wid in body.work_ids:
                if not conn.execute(
                    "SELECT 1 FROM work_tag WHERE work_id = ? AND tag = ? COLLATE NOCASE", (wid, add_tag)
                ).fetchone():
                    conn.execute("INSERT OR IGNORE INTO work_tag (work_id, tag) VALUES (?, ?)", (wid, add_tag))
        if remove_tag:
            for wid in body.work_ids:
                conn.execute(
                    "DELETE FROM work_tag WHERE work_id = ? AND tag = ? COLLATE NOCASE", (wid, remove_tag)
                )
    return {
        "works": len(body.work_ids) if (wf or add_tag or remove_tag) else 0,
        "releases": len(body.release_ids) if rf else 0,
    }


@app.delete("/api/works/{work_id}", status_code=204, tags=["Books & Releases"], summary="Delete a book and record catalog deletion")
def delete_work(work_id: str):
    with db.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO catalog_deletion (entity_type, entity_id) "
            "SELECT 'work', id FROM work WHERE id = ?",
            (work_id,),
        )
        for r in conn.execute("SELECT id FROM release WHERE work_id = ?", (work_id,)).fetchall():
            covers.remove(r["id"])
        conn.execute("DELETE FROM release WHERE work_id = ?", (work_id,))
        conn.execute("UPDATE work SET parent_id = NULL WHERE parent_id = ?", (work_id,))
        conn.execute("DELETE FROM work WHERE id = ?", (work_id,))


@app.post("/api/works/{work_id}/releases", status_code=201, tags=["Books & Releases"], summary="Add a new printing/release to an existing book")
def create_release(work_id: str, body: ReleaseIn):
    _check_enum(body.release_kind, db.RELEASE_KINDS, "release kind")
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM work WHERE id = ?", (work_id,)).fetchone():
            raise HTTPException(404, "Book not found")
        n = 1
        while conn.execute("SELECT 1 FROM release WHERE id = ?", (f"{work_id}--u{n}",)).fetchone():
            n += 1
        rid = f"{work_id}--u{n}"
        conn.execute(
            "INSERT INTO release (id, work_id, release_kind, label, year, publisher, product_code, isbn, "
            "is_primary, owned_physical, owned_pdf, copy_condition, price_paid, acquired_from, acquired_date, notes, source) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'user')",
            (
                rid, work_id, body.release_kind or "Reprint", body.label, body.year, body.publisher,
                body.product_code, body.isbn, int(bool(body.is_primary)),
                int(bool(body.owned_physical)), int(bool(body.owned_pdf)),
                body.copy_condition, body.price_paid, body.acquired_from, body.acquired_date, body.notes,
            ),
        )
        if body.is_primary:
            db.set_primary_release(conn, work_id, rid)
    return work_detail(work_id)


@app.patch("/api/releases/{release_id}", tags=["Books & Releases"], summary="Update a printing's metadata, ownership flags, or shelf-default status")
def update_release(release_id: str, body: ReleaseIn):
    _check_enum(body.release_kind, db.RELEASE_KINDS, "release kind")
    fields = body.model_dump(exclude_unset=True)
    with db.connect() as conn:
        rel = _get_release(conn, release_id)
        if fields:
            for k in ("is_primary", "owned_physical", "owned_pdf"):
                if k in fields:
                    fields[k] = int(bool(fields[k]))
            catalog_fields = set(fields) - set(db.USER_FIELDS) - {"is_primary"}
            extra = ", source = 'user'" if catalog_fields else ""
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE release SET {sets}{extra} WHERE id = ?", (*fields.values(), release_id))
            if "is_primary" in fields:
                db.set_primary_release(
                    conn, rel["work_id"], release_id, is_primary=bool(fields["is_primary"])
                )
    return work_detail(rel["work_id"])


@app.delete("/api/releases/{release_id}", tags=["Books & Releases"], summary="Delete a printing (requires at least one other printing on the book)")
def delete_release(release_id: str):
    with db.connect() as conn:
        rel = _get_release(conn, release_id)
        count = conn.execute("SELECT COUNT(*) FROM release WHERE work_id = ?", (rel["work_id"],)).fetchone()[0]
        if count <= 1:
            raise HTTPException(400, "A book needs at least one release; delete the book instead")
        conn.execute(
            "INSERT OR IGNORE INTO catalog_deletion (entity_type, entity_id) VALUES ('release', ?)",
            (release_id,),
        )
        covers.remove(release_id)
        conn.execute("DELETE FROM release WHERE id = ?", (release_id,))
        if rel["is_primary"]:
            replacement = conn.execute(
                "SELECT id FROM release WHERE work_id = ? ORDER BY year, id LIMIT 1",
                (rel["work_id"],),
            ).fetchone()
            db.set_primary_release(conn, rel["work_id"], replacement["id"])
    return work_detail(rel["work_id"])


# ---------------------------------------------------------------- PDFs & covers

class BookmarkIn(BaseModel):
    page_number: int = Field(ge=1, le=99999)
    label: str = Field(min_length=1, max_length=120)


@app.post("/api/releases/{release_id}/bookmarks", status_code=201, tags=["Covers & PDFs"], summary="Add a page bookmark to a release's linked PDF")
def add_bookmark(release_id: str, body: BookmarkIn):
    label = body.label.strip()
    if not label:
        raise HTTPException(422, "Bookmark label cannot be blank")
    with db.connect() as conn:
        rel = _get_release(conn, release_id)
        if not rel["pdf_path"]:
            raise HTTPException(422, "Link a PDF before adding page bookmarks")
        conn.execute(
            "INSERT INTO pdf_bookmark (release_id, page_number, label) VALUES (?, ?, ?)",
            (release_id, body.page_number, label),
        )
    return work_detail(rel["work_id"])


@app.delete("/api/bookmarks/{bookmark_id}", tags=["Covers & PDFs"], summary="Delete a PDF page bookmark")
def delete_bookmark(bookmark_id: int):
    with db.connect() as conn:
        row = conn.execute(
            "SELECT b.id, r.work_id FROM pdf_bookmark b JOIN release r ON r.id = b.release_id WHERE b.id = ?",
            (bookmark_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Bookmark not found")
        conn.execute("DELETE FROM pdf_bookmark WHERE id = ?", (bookmark_id,))
    return work_detail(row["work_id"])


@app.get("/api/pdf-links/audit", tags=["Covers & PDFs"], summary="Check all linked PDFs for missing files and duplicate targets (editor only)")
def audit_pdf_links(request: Request):
    if not auth.resolve_request_auth(request).can_edit:
        raise HTTPException(403, "You have read-only access to this collection.")
    with db.connect(read_only=True) as conn:
        rows = [
            dict(r) for r in conn.execute(
                "SELECT r.id AS release_id, r.work_id, w.title, w.edition, r.release_kind, r.label, r.pdf_path "
                "FROM release r JOIN work w ON w.id = r.work_id "
                "WHERE r.pdf_path IS NOT NULL "
                "ORDER BY w.title COLLATE NOCASE, r.is_primary DESC, r.id"
            )
        ]
    missing = []
    by_identity: dict[tuple[int, int] | str, list[dict]] = {}
    identity_display: dict[tuple[int, int] | str, str] = {}
    for r in rows:
        raw = r["pdf_path"]
        display_path = raw[len(settings.LIBRARY_PREFIX):] if raw.startswith(settings.LIBRARY_PREFIX) else raw
        entry = {
            "release_id": r["release_id"],
            "work_id": r["work_id"],
            "title": r["title"],
            "edition": r["edition"],
            "release_kind": r["release_kind"],
            "label": r["label"],
            "pdf_path": display_path,
        }
        p = settings.local_path(raw)
        if p is None:
            missing.append({**entry, "reason": "Path is outside the configured library or not a .pdf"})
            continue
        try:
            st = p.stat()
            if not stat.S_ISREG(st.st_mode):
                raise FileNotFoundError
        except OSError:
            missing.append({**entry, "reason": "File not found on disk"})
            continue
        ident: tuple[int, int] | str = (st.st_dev, st.st_ino) if st.st_ino else os.path.normcase(str(p.resolve()))
        by_identity.setdefault(ident, []).append(entry)
        identity_display.setdefault(ident, display_path)

    duplicates = [
        {"path": identity_display[ident], "releases": items}
        for ident, items in by_identity.items()
        if len(items) > 1
    ]
    return JSONResponse(
        {"checked": len(rows), "missing": missing, "duplicates": duplicates},
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/pdf-library", tags=["Covers & PDFs"], summary="Browse folders and PDFs inside the configured PDF library (editor only)")
def browse_pdf_library(request: Request, directory: str = ""):
    if not auth.resolve_request_auth(request).can_edit:
        raise HTTPException(403, "You have read-only access to this collection.")
    if not settings.PDF_ROOT:
        raise HTTPException(404, "No PDF library folder is configured")
    try:
        folder = settings.library_path(directory)
        entries = []
        for child in folder.iterdir():
            relative = f"{directory}/{child.name}" if directory else child.name
            try:
                target = settings.library_path(relative)
            except (ValueError, OSError, RuntimeError):
                continue
            is_dir = target.is_dir()
            if is_dir or (child.suffix.lower() == ".pdf" and target.suffix.lower() == ".pdf" and target.is_file()):
                entries.append({"name": child.name, "path": relative, "directory": is_dir})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, RuntimeError):
        raise HTTPException(404, "PDF library folder is missing or unreadable") from None
    entries.sort(key=lambda entry: (not entry["directory"], str(entry["name"]).casefold(), entry["name"]))
    return {"entries": entries}


@app.patch("/api/releases/{release_id}/pdf", tags=["Covers & PDFs"], summary="Link or unlink a PDF for a release and render its cover")
def link_pdf(release_id: str, body: PdfIn):
    if body.library_path is not None:
        if body.path is not None or not body.library_path:
            raise HTTPException(422, "Select a PDF from the library")
        raw = settings.LIBRARY_PREFIX + body.library_path
    else:
        raw = (body.path or "").strip().strip('"').strip("'")
        if not settings.PDF_ROOT:
            raw = os.path.expanduser(raw)
    work_id, warning = _set_release_pdf(release_id, raw)
    out = work_detail(work_id)
    if raw:
        out["warning"] = warning
    return out


def _safe_pdf_stat(p: Path, *, follow_symlinks: bool) -> os.stat_result | None:
    """Stat a validated PDF path, enforcing library containment when PDF_ROOT is configured."""
    abs_path = os.path.abspath(str(p))
    resolved = os.path.realpath(abs_path) if follow_symlinks else os.path.normpath(abs_path)
    if settings.PDF_ROOT:
        allowed_roots = [os.path.expanduser(settings.PDF_ROOT), *(dst for _, dst in settings.PDF_MAP)]
        for root in allowed_roots:
            abs_root = os.path.abspath(root)
            base = os.path.realpath(abs_root) if follow_symlinks else os.path.normpath(abs_root)
            prefix = base if base.endswith(os.sep) else base + os.sep
            if resolved.startswith(prefix):
                try:
                    file_stat = os.stat(resolved)
                except OSError:
                    return None
                return file_stat if stat.S_ISREG(file_stat.st_mode) else None
        raise HTTPException(422, "Select a valid PDF inside the configured library")
    if os.name != "nt":
        if not resolved.startswith(os.sep):
            raise HTTPException(422, "Select a valid PDF file")
    else:
        anchor = Path(resolved).anchor
        if not anchor or not resolved.startswith(anchor):
            raise HTTPException(422, "Select a valid PDF file")
    try:
        file_stat = os.stat(resolved)
    except OSError:
        return None
    return file_stat if stat.S_ISREG(file_stat.st_mode) else None


def _set_release_pdf(
    release_id: str, raw: str, *, validate: Callable[[sqlite3.Connection, bool], None] | None = None,
) -> tuple[str, str | None]:
    warning = None
    rendered = None
    file_stat = None
    with db.connect(read_only=True) as conn:
        rel = _get_release(conn, release_id)
        if validate is not None:
            validate(conn, False)
        index = _index_identity(conn, release_id)
    if raw:
        if not raw.startswith(settings.LIBRARY_PREFIX) and Path(raw.replace("\\", "/")).suffix.lower() != ".pdf":
            raise HTTPException(422, "That file is not a .pdf")
        p = settings.local_path(raw)
        if p is None:
            raise HTTPException(422, "Select a valid PDF inside the configured library")
        if p.suffix.lower() != ".pdf":
            raise HTTPException(422, "That file is not a .pdf")
        file_stat = _safe_pdf_stat(p, follow_symlinks=raw.startswith(settings.LIBRARY_PREFIX))
        if file_stat is None:
            detail = "PDF library file is missing or unreadable" if raw.startswith(settings.LIBRARY_PREFIX) else (
                f"File not found: {raw}" + (f" (looked in {p})" if str(p) != raw else "")
            )
            raise HTTPException(422, detail)
        # The same file under a new name (a library reorganization) keeps its cover.
        moved = _same_file(index, file_stat) and rel["cover_path"]
        if rel["cover_source"] != "upload" and not moved:
            try:
                rendered = covers.render_pdf_cover(str(p))
            except Exception:  # noqa: BLE001 - PDF linking can succeed without a cover
                logger.warning("Could not render a cover for release %s from %s", release_id, p, exc_info=True)
                warning = COVER_RENDER_WARNING

    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rel = _get_release(conn, release_id)
        if validate is not None:
            validate(conn, True)
        old_path = rel["pdf_path"]
        if not raw:
            conn.execute("UPDATE release SET pdf_path = NULL WHERE id = ?", (release_id,))
            if rel["cover_source"] == "pdf":
                covers.remove(release_id)
                conn.execute("UPDATE release SET cover_path = NULL, cover_source = NULL WHERE id = ?", (release_id,))
        else:
            conn.execute("UPDATE release SET pdf_path = ?, owned_pdf = 1 WHERE id = ?", (raw, release_id))
            if rendered is not None and rel["cover_source"] != "upload":
                try:
                    name = covers.save_pdf_cover(release_id, rendered)
                    conn.execute(
                        "UPDATE release SET cover_path = ?, cover_source = 'pdf' WHERE id = ?", (name, release_id)
                    )
                except Exception:  # noqa: BLE001 - PDF linked fine; cover is best-effort
                    logger.warning("Could not save the cover for release %s", release_id, exc_info=True)
                    warning = COVER_RENDER_WARNING
        # A moved or renamed file that is byte-for-byte the same size and age keeps its
        # finished search index, so reorganizing a library doesn't redo hours of OCR.
        if not raw or (old_path != raw and not _same_file(_index_identity(conn, release_id), file_stat)):
            pdf_indexer.clear_release_index(conn, release_id)
    return rel["work_id"], warning


def _index_identity(conn: sqlite3.Connection, release_id: str) -> tuple[int, int] | None:
    """The (size, mtime) of the file a release's finished search index was built from."""
    row = conn.execute(
        "SELECT file_size, file_mtime_ns FROM pdf_index WHERE release_id = ? AND status = 'done'",
        (release_id,),
    ).fetchone()
    if row is None or row["file_size"] is None or row["file_mtime_ns"] is None:
        return None
    return row["file_size"], row["file_mtime_ns"]


def _same_file(index: tuple[int, int] | None, file_stat: os.stat_result | None) -> bool:
    return index is not None and file_stat is not None and index == (file_stat.st_size, file_stat.st_mtime_ns)


def _require_pdf_import(request: Request) -> None:
    if not auth.resolve_request_auth(request).can_edit:
        raise HTTPException(403, "You have read-only access to this collection.")
    if not settings.PDF_ROOT:
        raise HTTPException(404, "No PDF library folder is configured")


ImportAccess = Annotated[None, Depends(_require_pdf_import)]
LibraryRelativePath = Annotated[str, Field(min_length=1, max_length=4096)]


class ImportDecision(BaseModel):
    generation: int = Field(ge=0)
    paths: list[LibraryRelativePath] = Field(min_length=1, max_length=50)
    action: Literal["choose", "ignore", "restore"]
    release_id: str | None = None

    @model_validator(mode="after")
    def check_choice(self):
        if self.action == "choose" and (len(self.paths) != 1 or not self.release_id):
            raise ValueError("Choose one printing for one PDF")
        return self


class ImportLinkItem(BaseModel):
    path: LibraryRelativePath
    release_id: str = Field(min_length=1, max_length=256)


class ImportLinks(BaseModel):
    generation: int = Field(ge=0)
    items: list[ImportLinkItem] = Field(min_length=1, max_length=25)


@app.post("/api/pdf-import/scan", status_code=202, tags=["PDF Library Import"], summary="Start a background scan of the PDF library")
def scan_pdf_import(_: ImportAccess):
    try:
        return {"generation": pdf_import.start_scan()}
    except pdf_import.ImportErrorState as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.get("/api/pdf-import", tags=["PDF Library Import"], summary="Get current PDF library scan status and tier counts")
def pdf_import_status(_: ImportAccess):
    return pdf_import.status()


@app.get("/api/pdf-import/files", tags=["PDF Library Import"], summary="List scanned library PDFs by match tier")
def pdf_import_files(
    _: ImportAccess, tier: Literal["all", "ready", "review", "none", "ignored"] = "ready",
    q: str = Query("", max_length=256), offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=50),
):
    return pdf_import.list_files(tier, q, offset, limit)


@app.patch("/api/pdf-import/files", status_code=204, tags=["PDF Library Import"], summary="Save review decisions (choose printing, ignore, or restore)")
def decide_pdf_import(_: ImportAccess, body: ImportDecision):
    try:
        pdf_import.decide(body.generation, body.paths, body.action, body.release_id)
    except pdf_import.ImportErrorState as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return Response(status_code=204)


_SAFE_IMPORT_ERRORS: tuple[str, ...] = (
    "Library folder is missing or unreadable.",
    "Select a folder inside the configured PDF library.",
    "The scan changed. Refresh the review list and try again.",
    "File is no longer in the review list.",
    "Choose a printing that does not already have a linked PDF.",
    "Another file is already assigned to that printing.",
    "PDF is missing or unreadable. Rescan the library.",
    "PDF changed since the scan. Rescan the library before using it.",
    "Restore the ignored file before linking it.",
    "The selected printing is missing or already has a PDF.",
    "Review this match and choose a printing before linking it.",
    "Another file was manually assigned to this printing.",
    "This PDF is already linked to a printing.",
    "Release not found",
    "Select a valid PDF inside the configured library",
    "That file is not a .pdf",
    "PDF library file is missing or unreadable",
)


def _safe_import_error(message: object) -> str:
    if isinstance(message, str):
        for allowed in _SAFE_IMPORT_ERRORS:
            if message == allowed:
                return allowed
    return "Could not link PDF."


@app.post("/api/pdf-import/link", tags=["PDF Library Import"], summary="Link approved PDF matches to their releases")
def link_pdf_import(_: ImportAccess, body: ImportLinks):
    results = []
    identities: dict[str, pdf_import.Identity | None] = {}
    for item in body.items:
        def validate(conn: sqlite3.Connection, consume: bool, entry: ImportLinkItem = item) -> None:
            pdf_import.validate_link(conn, body.generation, entry.path, entry.release_id, identities, consume=consume)

        try:
            _, warning = _set_release_pdf(item.release_id, settings.LIBRARY_PREFIX + item.path, validate=validate)
        except pdf_import.ImportErrorState as exc:
            results.append({"path": item.path, "error": _safe_import_error(str(exc))})
        except HTTPException as exc:
            results.append({"path": item.path, "error": _safe_import_error(exc.detail)})
        else:
            results.append({"path": item.path, "linked": True, "warning": warning})
    return {"results": results}


@app.get("/api/pdf-import/preview", tags=["PDF Library Import"], summary="Render page 1 JPEG preview for a scanned library PDF")
def preview_pdf_import(_: ImportAccess, path: str):
    try:
        source, _ = pdf_import.reviewed_file(path)
    except pdf_import.ImportErrorState as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    try:
        return Response(
            covers.render_pdf_cover(str(source)),
            media_type="image/jpeg",
            headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'"},
        )
    except (RuntimeError, ValueError, OSError) as exc:
        logger.info("Could not render library PDF preview for %r: %s", path, exc)
        raise HTTPException(422, "First page could not be previewed") from exc


def _is_not_modified(response_headers: Headers, request_headers: Headers) -> bool:
    if if_none_match := request_headers.get("if-none-match"):
        if if_none_match.strip() == "*":
            return True
        etag = response_headers.get("etag")
        if etag is not None:
            return etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
        return False
    try:
        if_modified_since = parsedate(request_headers["if-modified-since"])
        last_modified = parsedate(response_headers["last-modified"])
        return if_modified_since is not None and last_modified is not None and if_modified_since >= last_modified
    except KeyError:
        return False


class _PdfFileResponse(FileResponse):
    """FileResponse tuned for large PDFs: larger read chunks and 304 ETag/Last-Modified support."""

    chunk_size = 512 * 1024  # 512 KiB vs Starlette's 64 KiB default

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["method"] in ("GET", "HEAD"):
            request_headers = Headers(scope=scope)
            if "range" not in request_headers and _is_not_modified(self.headers, request_headers):
                await NotModifiedResponse(self.headers)(scope, receive, send)
                return
        await super().__call__(scope, receive, send)


def _pdf_response(
    path: Path,
    *,
    filename: str,
    stat_result: os.stat_result,
    cache_control: str = "private, no-cache, no-transform",
) -> FileResponse:
    return _PdfFileResponse(
        path,
        media_type="application/pdf",
        filename=filename,
        content_disposition_type="inline",
        stat_result=stat_result,
        headers={
            "Cache-Control": cache_control,
            "X-Accel-Buffering": "no",
            "Content-Security-Policy": "default-src 'none'; object-src 'self'; frame-ancestors 'self'",
        },
    )


@app.get("/api/pdf-import/file", tags=["PDF Library Import"], summary="Serve a scanned library PDF inline for review")
@app.head("/api/pdf-import/file", include_in_schema=False)
def open_pdf_import(_: ImportAccess, path: str):
    try:
        source, info = pdf_import.reviewed_file(path)
    except pdf_import.ImportErrorState as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return _pdf_response(
        source,
        filename=source.name,
        stat_result=info,
        cache_control="private, no-store, no-transform",
    )


@app.post("/api/releases/{release_id}/cover", tags=["Covers & PDFs"], summary="Upload a custom cover image (PNG, JPEG, or WebP) for a release")
async def upload_cover(release_id: str, file: UploadFile = File(...)):
    data = await file.read(covers.MAX_UPLOAD_BYTES + 1)
    content_type = file.content_type or ""

    def _save():
        with db.connect() as conn:
            rel = _get_release(conn, release_id)
            try:
                name = covers.save_upload(release_id, content_type, data)
            except ValueError as e:
                raise HTTPException(422, str(e))
            conn.execute("UPDATE release SET cover_path = ?, cover_source = 'upload' WHERE id = ?", (name, release_id))
        return work_detail(rel["work_id"])

    return await run_in_threadpool(_save)


@app.delete("/api/releases/{release_id}/cover", tags=["Covers & PDFs"], summary="Reset a release cover back to its linked PDF's first page (or none)")
def reset_cover(release_id: str):
    """Drop an uploaded cover and fall back to the PDF's first page (if linked)."""
    with db.connect() as conn:
        rel = _get_release(conn, release_id)
        covers.remove(release_id)
        name, source = None, None
        path = rel["pdf_path"] and settings.local_path(rel["pdf_path"])
        if path and path.is_file():
            try:
                name, source = covers.render_from_pdf(release_id, str(path)), "pdf"
            except Exception:  # noqa: BLE001
                pass
        conn.execute("UPDATE release SET cover_path = ?, cover_source = ? WHERE id = ?", (name, source, release_id))
    return work_detail(rel["work_id"])


@app.get("/pdf/{release_id}", tags=["Covers & PDFs"], summary="Serve a release's linked PDF inline")
@app.head("/pdf/{release_id}", include_in_schema=False)
def serve_pdf(release_id: str, request: Request = None):  # type: ignore[assignment]
    ctx = auth.resolve_request_auth(request)
    if not ctx.can_read_pdfs:
        raise HTTPException(403, "Sign in to open linked PDFs.")
    with db.connect(read_only=True) as conn:
        rel = _get_release(conn, release_id)
        if not auth.can_view_work(conn, ctx, rel["work_id"]):
            raise HTTPException(404, "Release not found")
    path = rel["pdf_path"] and settings.local_path(rel["pdf_path"])
    if not path or path.suffix.lower() != ".pdf":
        raise HTTPException(404, "No PDF linked, or the linked file has moved")
    try:
        file_stat = path.stat()
    except FileNotFoundError:
        raise HTTPException(404, "No PDF linked, or the linked file has moved") from None
    if not stat.S_ISREG(file_stat.st_mode):
        raise HTTPException(404, "No PDF linked, or the linked file has moved")
    return _pdf_response(path, filename=Path(path).name, stat_result=file_stat)


@app.post("/api/releases/{release_id}/open-external", status_code=204, tags=["Covers & PDFs"], summary="Open a linked PDF in the host's default viewer (Windows local only)")
def open_external(release_id: str):
    with db.connect(read_only=True) as conn:
        rel = _get_release(conn, release_id)
    path = rel["pdf_path"] and settings.local_path(rel["pdf_path"])
    if not path or path.suffix.lower() != ".pdf" or not path.is_file():
        raise HTTPException(404, "No PDF linked, or the linked file has moved")
    if not hasattr(os, "startfile"):
        raise HTTPException(501, "Opening in an external app is only supported on Windows")
    os.startfile(path)  # type: ignore[attr-defined]


@app.get("/covers/{name}", tags=["Covers & PDFs"], summary="Serve a cached preview of a stored cover or brand logo")
def serve_cover(name: str, request: Request = None):  # type: ignore[assignment]
    ctx = auth.resolve_request_auth(request)
    if not ctx.unrestricted:
        with db.connect(read_only=True) as conn:
            if not auth.can_view_cover(conn, ctx, name):
                raise HTTPException(404)
    p = covers.preview_file(name)
    if p is None:
        raise HTTPException(404)
    return FileResponse(
        p,
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'",
        },
    )


class NoCacheStatic(StaticFiles):
    """Revalidate unversioned HTML/JS/CSS on every load, but cache versioned asset URLs
    immutably when ``?v=`` matches the current asset stamp."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        scope = kwargs.get("scope") or (args[2] if len(args) > 2 else None)
        query = parse_qs(scope.get("query_string", b"").decode("latin-1")) if scope else {}
        if query.get("v") == [_asset_version()]:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            resp.headers["Cache-Control"] = "no-cache"
        return resp


_INDEX_CACHE_KEY: str | None = None
_INDEX_CACHE_VALUE: tuple[str, str] | None = None
_STATIC_STAMP_TTL = 2.0
_STATIC_STAMP_CACHE: tuple[float, tuple[str, list[str]]] | None = None


def _static_stamp() -> tuple[str, list[str]]:
    global _STATIC_STAMP_CACHE
    now = time.monotonic()
    if _STATIC_STAMP_CACHE is not None and now - _STATIC_STAMP_CACHE[0] < _STATIC_STAMP_TTL:
        return _STATIC_STAMP_CACHE[1]
    assets: list[tuple[str, int, int]] = []
    js_files: list[str] = []
    with os.scandir(STATIC_DIR) as it:
        for entry in it:
            name = entry.name
            if name == "index.html" or name.endswith(".js") or name.endswith(".css"):
                st = entry.stat()
                assets.append((name, st.st_mtime_ns, st.st_size))
                if name.endswith(".js"):
                    js_files.append(name)
    assets.sort()
    js_files.sort()
    stamp = "|".join(f"{name}:{mtime}:{size}" for name, mtime, size in assets)
    result = (hashlib.sha256(f"{APP_VERSION}|{stamp}".encode()).hexdigest()[:12], js_files)
    _STATIC_STAMP_CACHE = (now, result)
    return result


def _asset_version() -> str:
    return _static_stamp()[0]


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def index():
    """Serve index.html with versioned asset URLs.

    Proxies such as Cloudflare can replace no-cache with their own browser cache
    lifetime, so every release must load JS/CSS from new URLs. The import map
    versions the modules app.js imports, whose URLs the HTML cannot change.
    """
    global _INDEX_CACHE_KEY, _INDEX_CACHE_VALUE
    v, js_files = _static_stamp()
    if _INDEX_CACHE_KEY != v or _INDEX_CACHE_VALUE is None:
        modules = {f"./{name}": f"./{name}?v={v}" for name in js_files}
        import_map_json = json.dumps({"imports": modules})
        import_map_hash = base64.b64encode(hashlib.sha256(import_map_json.encode()).digest()).decode()
        import_map = f'<script type="importmap">{import_map_json}</script>\n  '
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        html = html.replace('href="styles.css"', f'href="styles.css?v={v}"')
        html = html.replace('<script type="module" src="app.js">', f'{import_map}<script type="module" src="app.js?v={v}">')
        csp = (
            f"default-src 'self'; script-src 'self' 'sha256-{import_map_hash}'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'self'"
        )
        _INDEX_CACHE_KEY = v
        _INDEX_CACHE_VALUE = (html, csp)
    html, csp = _INDEX_CACHE_VALUE
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache", "Content-Security-Policy": csp})


app.mount("/", NoCacheStatic(directory=STATIC_DIR, html=True), name="static")
