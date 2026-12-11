"""Native OIDC (Pocket ID compatible), SQLite sessions, and Access Group scoping."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import Request

from . import db, jws, settings

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "dnd_session"
OIDC_STATE_COOKIE_NAME = "dnd_oidc_state"
# The provider's refresh token, kept in the user's own browser (HttpOnly, /auth/ only) so
# the database never holds provider credentials. It is only used to re-check group membership.
REFRESH_COOKIE_NAME = "dnd_refresh"
REFRESH_COOKIE_PATH = "/auth/"
_MAX_REFRESH_COOKIE_BYTES = 3500
_OIDC_STATE_TTL_SECONDS = 600
_OIDC_DISCOVERY_TTL_SECONDS = 3600
_SESSION_TOUCH_SECONDS = 300.0  # how often an active session's last_seen_at is written
_AUTH_CACHE_TTL_SECONDS = 30.0
_AUTH_CACHE_MAX_ENTRIES = 256

_DISCOVERY_LOCK = threading.Lock()
_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JWKS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
# One re-check at a time: providers that rotate refresh tokens reject a token used twice.
_REVALIDATE_LOCK = threading.Lock()
_REVALIDATE_TIMEOUT_SECONDS = 5.0  # /auth/me waits on this, so keep an unreachable provider cheap
_REVALIDATE_RETRY_SECONDS = 60.0
_REVALIDATE_FAILED_AT: dict[str, float] = {}  # session token hash -> monotonic time of the last failed attempt
_AUTH_CACHE_LOCK = threading.Lock()
_AUTH_CACHE: dict[tuple, tuple[float, AuthContext]] = {}


class OIDCError(RuntimeError):
    """Raised when an OIDC discovery, callback, or token validation step fails."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status  # HTTP status when the provider answered with an error


class AccountDisabledError(OIDCError):
    """Raised when a disabled user attempts to sign in via OIDC."""


@dataclass(frozen=True)
class AuthContext:
    authenticated: bool
    auth_source: str | None
    user_id: str | None
    user: str | None
    email: str | None
    username: str | None
    role: Literal["admin", "reader", "none"]
    can_edit: bool
    can_read_pdfs: bool
    unrestricted: bool
    has_access: bool
    login_required: bool
    groups: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    oidc_groups: tuple[str, ...] = field(default_factory=tuple)
    scope_fingerprint: str = "all"
    # The session is valid but its groups are overdue for a re-check; GET /auth/me performs it.
    session_stale: bool = False

    @property
    def access_pending(self) -> bool:
        return self.authenticated and not self.has_access

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "authenticated": self.authenticated,
            "auth_source": self.auth_source,
            "user": self.user,
            "email": self.email,
            "username": self.username,
            "role": self.role,
            "can_edit": self.can_edit,
            "can_read_pdfs": self.can_read_pdfs,
            "has_access": self.has_access,
            "login_required": self.login_required,
            "access_pending": self.access_pending,
            "unrestricted": self.unrestricted,
            "groups": [g["name"] for g in self.groups],
            "oidc_enabled": settings.oidc_enabled(),
            "oidc_provider_name": settings.OIDC_PROVIDER_NAME,
            "anonymous_access": settings.ANONYMOUS_ACCESS,
            "auth_enabled": settings.auth_enabled(),
            # How often the browser should poll /auth/me so group re-checks happen on time.
            "session_check_seconds": (
                max(60, settings.SESSION_REVALIDATE_MINUTES * 30)
                if self.authenticated and self.auth_source == "oidc" and settings.SESSION_REVALIDATE_MINUTES > 0
                else 0
            ),
        }


def clear_oidc_cache() -> None:
    with _DISCOVERY_LOCK:
        _DISCOVERY_CACHE.clear()
        _JWKS_CACHE.clear()
    _REVALIDATE_FAILED_AT.clear()
    with _AUTH_CACHE_LOCK:
        _AUTH_CACHE.clear()


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "group"


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(v) for v in parsed if isinstance(v, str) and v.strip()]


def _load_groups_by_rows(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    if not rows:
        return []
    group_ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(group_ids))
    includes: dict[str, list[str]] = {gid: [] for gid in group_ids}
    excludes: dict[str, list[str]] = {gid: [] for gid in group_ids}
    for wrow in conn.execute(
        f"SELECT group_id, work_id, mode FROM access_group_work "
        f"WHERE group_id IN ({marks}) ORDER BY work_id",
        group_ids,
    ):
        if wrow["mode"] == "include":
            includes[wrow["group_id"]].append(wrow["work_id"])
        else:
            excludes[wrow["group_id"]].append(wrow["work_id"])

    out: list[dict[str, Any]] = []
    for r in rows:
        gid = r["id"]
        out.append({
            "id": gid,
            "name": r["name"],
            "description": r["description"],
            "oidc_group": r["oidc_group"],
            "is_guest_default": bool(r["is_guest_default"]),
            "role": r["role"],
            "can_read_pdfs": bool(r["can_read_pdfs"]),
            "allow_all_works": bool(r["allow_all_works"]),
            "editions": _parse_json_list(r["editions_json"]),
            "book_types": _parse_json_list(r["book_types_json"]),
            "settings": _parse_json_list(r["settings_json"]),
            "series": _parse_json_list(r["series_json"]),
            "tags": _parse_json_list(r["tags_json"]),
            "include_work_ids": includes[gid],
            "exclude_work_ids": excludes[gid],
        })
    return out


def _scope_fingerprint(groups: list[dict[str, Any]], *, can_read_pdfs: bool, unrestricted: bool, has_access: bool) -> str:
    if unrestricted and has_access:
        return f"all:pdf={int(can_read_pdfs)}"
    if not has_access:
        return "none"
    payload = json.dumps(
        [
            {
                "id": g["id"],
                "all": g["allow_all_works"],
                "ed": g["editions"],
                "bt": g["book_types"],
                "st": g["settings"],
                "sr": g["series"],
                "tg": g["tags"],
                "inc": g["include_work_ids"],
                "exc": g["exclude_work_ids"],
            }
            for g in groups
        ],
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    return f"scoped:{digest}:pdf={int(can_read_pdfs)}"


def _resolve_proxy_identity(request: Request) -> tuple[str | None, str | None]:
    """Read reverse-proxy identity headers only in header-based proxy auth mode.

    When built-in OIDC is enabled, ``DND_TRACKER_TRUSTED_PROXIES`` only controls
    forwarded headers and client gating—never identity headers. When
    ``DND_TRACKER_TRUSTED_PROXIES`` is configured without OIDC, identity headers
    are accepted only from a verified trusted proxy peer (not loopback).
    """
    if settings.oidc_enabled():
        return None, None
    if settings.TRUSTED_PROXIES and not settings.from_trusted_proxy(request):
        return None, None
    remote_user = request.headers.get("remote-user", "").strip() or None
    remote_email = request.headers.get("remote-email", "").strip() or None
    return remote_user, remote_email


def resolve_request_auth(request: Request | None) -> AuthContext:
    """Resolve and cache the AuthContext for an incoming request."""
    if request is None:
        return AuthContext(
            authenticated=False,
            auth_source=None,
            user_id=None,
            user=None,
            email=None,
            username=None,
            role="admin",
            can_edit=True,
            can_read_pdfs=True,
            unrestricted=True,
            has_access=True,
            login_required=False,
            scope_fingerprint="all:pdf=1",
        )

    cache_key = (
        settings.OIDC_ISSUER,
        frozenset(settings.ADMINS),
        frozenset(settings.OIDC_ADMIN_GROUPS),
        settings.ANONYMOUS_ACCESS,
        settings.DEFAULT_USER_ACCESS,
        settings.PUBLIC_PDFS,
        frozenset(settings.TRUSTED_PROXIES),
    )
    cached = getattr(request.state, "_auth_ctx_entry", None)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    token_hash = _hash_token(raw_cookie) if raw_cookie else ""
    proxy_user, proxy_email = _resolve_proxy_identity(request)
    mem_key = (cache_key, db.db_version_token(), token_hash, proxy_user or "", proxy_email or "")
    now_mono = time.monotonic()
    with _AUTH_CACHE_LOCK:
        mem_hit = _AUTH_CACHE.get(mem_key)
        if mem_hit is not None and mem_hit[0] > now_mono:
            ctx = mem_hit[1]
            request.state._auth_ctx_entry = (cache_key, ctx)
            return ctx

    ctx, ttl_seconds = _compute_request_auth(token_hash, proxy_user, proxy_email)
    if ttl_seconds > 0:
        exp_mono = now_mono + min(_AUTH_CACHE_TTL_SECONDS, ttl_seconds)
        with _AUTH_CACHE_LOCK:
            if len(_AUTH_CACHE) >= _AUTH_CACHE_MAX_ENTRIES:
                _AUTH_CACHE.clear()
            _AUTH_CACHE[mem_key] = (exp_mono, ctx)
    request.state._auth_ctx_entry = (cache_key, ctx)
    return ctx


def _stale_at(validated_at: float | None, refreshable: int | None) -> float | None:
    """When a session's groups become too old to trust, or None if it is never re-checked.

    /auth/me re-checks once a session is one interval old; requests are refused after two,
    which leaves a browser that polls /auth/me a full interval to get it done.
    """
    interval = settings.SESSION_REVALIDATE_MINUTES * 60
    if not refreshable or interval <= 0 or validated_at is None:
        return None
    return float(validated_at) + 2 * interval


def _touch_session(token_hash: str, now: float) -> None:
    try:
        with db.connect() as conn:
            conn.execute("PRAGMA busy_timeout = 250")
            conn.execute("UPDATE user_session SET last_seen_at = ? WHERE token_hash = ?", (now, token_hash))
    except sqlite3.OperationalError:
        pass  # a busy database only delays the idle clock; the next request tries again


def _compute_request_auth(
    token_hash: str, proxy_user: str | None, proxy_email: str | None
) -> tuple[AuthContext, float]:
    # Mode 1: Open local install (neither OIDC nor DND_TRACKER_ADMINS configured).
    if not settings.auth_enabled():
        return (
            AuthContext(
                authenticated=False,
                auth_source=None,
                user_id=None,
                user=None,
                email=None,
                username=None,
                role="admin",
                can_edit=True,
                can_read_pdfs=True,
                unrestricted=True,
                has_access=True,
                login_required=False,
                scope_fingerprint="all:pdf=1",
            ),
            _AUTH_CACHE_TTL_SECONDS,
        )

    now = time.time()
    user_row: sqlite3.Row | None = None
    auth_source: str | None = None
    oidc_groups: list[str] = []
    session_ttl = _AUTH_CACHE_TTL_SECONDS
    matched_groups: list[dict[str, Any]] = []
    guest_groups: list[dict[str, Any]] = []
    idle_seconds = settings.SESSION_IDLE_HOURS * 3600
    session_stale = False
    touch_session = False

    # Single read-only SQLite connection resolves session/proxy user and any applicable groups.
    try:
        with db.connect(read_only=True) as conn:
            if token_hash:
                row = conn.execute(
                    "SELECT u.*, s.expires_at AS _session_expires_at, s.last_seen_at AS _session_seen_at, "
                    "s.validated_at AS _session_validated_at, s.refreshable AS _session_refreshable "
                    "FROM user_session s JOIN app_user u ON u.id = s.user_id "
                    "WHERE s.token_hash = ? AND s.expires_at > ? AND s.last_seen_at > ?",
                    (token_hash, now, now - idle_seconds if idle_seconds > 0 else 0.0),
                ).fetchone()
                stale_at = (
                    _stale_at(row["_session_validated_at"], row["_session_refreshable"])
                    if row is not None else None
                )
                if stale_at is not None and stale_at <= now:
                    session_stale = True
                elif row is not None:
                    user_row = row
                    auth_source = row["auth_source"]
                    oidc_groups = _parse_json_list(row["oidc_groups_json"])
                    deadlines = [float(row["_session_expires_at"])]
                    if stale_at is not None:
                        deadlines.append(stale_at)
                    if idle_seconds > 0:
                        deadlines.append(float(row["_session_seen_at"]) + idle_seconds)
                    session_ttl = max(0.0, min(deadlines) - now)
                    touch_session = now - float(row["_session_seen_at"]) > _SESSION_TOUCH_SECONDS

            if user_row is None and (proxy_user or proxy_email):
                auth_source = "proxy"
                for ident in (v.lower() for v in (proxy_user, proxy_email) if v):
                    row = conn.execute(
                        "SELECT * FROM app_user WHERE id = ?",
                        (f"proxy:{ident}",),
                    ).fetchone()
                    if row is not None:
                        user_row = row
                        break

            if (user_row is not None and user_row["role"] != "disabled") or (
                user_row is None and auth_source == "proxy"
            ):
                user_id = user_row["id"] if user_row is not None else None
                oidc_groups_lower = {g.strip().lower() for g in oidc_groups if g.strip()}
                group_rows_by_id: dict[str, sqlite3.Row] = {}
                if user_id:
                    for r in conn.execute(
                        "SELECT g.* FROM access_group g "
                        "JOIN user_access_group ug ON ug.group_id = g.id "
                        "WHERE ug.user_id = ? ORDER BY g.name COLLATE NOCASE",
                        (user_id,),
                    ):
                        group_rows_by_id[r["id"]] = r
                if oidc_groups_lower:
                    marks = ",".join("?" * len(oidc_groups_lower))
                    for r in conn.execute(
                        f"SELECT * FROM access_group "
                        f"WHERE TRIM(COALESCE(oidc_group, '')) != '' "
                        f"AND LOWER(TRIM(oidc_group)) IN ({marks}) "
                        f"ORDER BY name COLLATE NOCASE",
                        list(oidc_groups_lower),
                    ):
                        group_rows_by_id[r["id"]] = r
                matched_groups = _load_groups_by_rows(conn, list(group_rows_by_id.values()))
            elif user_row is None and auth_source is None and settings.ANONYMOUS_ACCESS == "readonly":
                rows = conn.execute(
                    "SELECT * FROM access_group WHERE is_guest_default = 1 AND role = 'reader' "
                    "ORDER BY name COLLATE NOCASE"
                ).fetchall()
                guest_groups = _load_groups_by_rows(conn, rows)
    except sqlite3.OperationalError:
        user_row = None
        matched_groups = []
        guest_groups = []
        touch_session = False

    if touch_session:
        _touch_session(token_hash, now)
    if session_stale:
        # Refuse rather than fall back to guest access: the browser re-checks via /auth/me and retries.
        return (
            AuthContext(
                authenticated=False,
                auth_source=None,
                user_id=None,
                user=None,
                email=None,
                username=None,
                role="none",
                can_edit=False,
                can_read_pdfs=False,
                unrestricted=False,
                has_access=False,
                login_required=True,
                scope_fingerprint="none",
                session_stale=True,
            ),
            _AUTH_CACHE_TTL_SECONDS,
        )

    # Authenticated user path (OIDC session or trusted reverse-proxy identity)
    if user_row is not None or auth_source == "proxy":
        if user_row is not None and user_row["role"] == "disabled":
            return (
                AuthContext(
                    authenticated=True,
                    auth_source=auth_source,
                    user_id=user_row["id"],
                    user=user_row["display_name"] or user_row["username"] or user_row["email"],
                    email=user_row["email"],
                    username=user_row["username"],
                    role="none",
                    can_edit=False,
                    can_read_pdfs=False,
                    unrestricted=False,
                    has_access=False,
                    login_required=False,
                    oidc_groups=tuple(oidc_groups),
                    scope_fingerprint="none",
                ),
                session_ttl,
            )

        user_id = user_row["id"] if user_row is not None else None
        username = (user_row["username"] if user_row is not None else None) or proxy_user
        email = (user_row["email"] if user_row is not None else None) or proxy_email
        display = (
            (user_row["display_name"] if user_row is not None else None)
            or username
            or email
        )
        external_sub = user_row["external_sub"] if user_row is not None else None

        ident_candidates = {
            v.strip().lower()
            for v in (username, email, external_sub)
            if v and v.strip()
        }
        oidc_groups_lower = {g.strip().lower() for g in oidc_groups if g.strip()}

        is_admin = (
            bool(ident_candidates & settings.ADMINS)
            or bool(oidc_groups_lower & settings.OIDC_ADMIN_GROUPS)
            or (user_row is not None and user_row["role"] == "admin")
            or any(g["role"] == "admin" for g in matched_groups)
        )

        if is_admin:
            return (
                AuthContext(
                    authenticated=True,
                    auth_source=auth_source,
                    user_id=user_id,
                    user=display,
                    email=email,
                    username=username,
                    role="admin",
                    can_edit=True,
                    can_read_pdfs=True,
                    unrestricted=True,
                    has_access=True,
                    login_required=False,
                    groups=tuple(matched_groups),
                    oidc_groups=tuple(oidc_groups),
                    scope_fingerprint="all:pdf=1",
                ),
                session_ttl,
            )

        if matched_groups:
            can_read_pdfs = any(g["can_read_pdfs"] for g in matched_groups)
            unrestricted = any(g["allow_all_works"] and not g["exclude_work_ids"] for g in matched_groups)
            fp = _scope_fingerprint(matched_groups, can_read_pdfs=can_read_pdfs, unrestricted=unrestricted, has_access=True)
            return (
                AuthContext(
                    authenticated=True,
                    auth_source=auth_source,
                    user_id=user_id,
                    user=display,
                    email=email,
                    username=username,
                    role="reader",
                    can_edit=False,
                    can_read_pdfs=can_read_pdfs,
                    unrestricted=unrestricted,
                    has_access=True,
                    login_required=False,
                    groups=tuple(matched_groups),
                    oidc_groups=tuple(oidc_groups),
                    scope_fingerprint=fp,
                ),
                session_ttl,
            )

        if settings.DEFAULT_USER_ACCESS == "readonly":
            return (
                AuthContext(
                    authenticated=True,
                    auth_source=auth_source,
                    user_id=user_id,
                    user=display,
                    email=email,
                    username=username,
                    role="reader",
                    can_edit=False,
                    can_read_pdfs=True,
                    unrestricted=True,
                    has_access=True,
                    login_required=False,
                    oidc_groups=tuple(oidc_groups),
                    scope_fingerprint="all:pdf=1",
                ),
                session_ttl,
            )

        return (
            AuthContext(
                authenticated=True,
                auth_source=auth_source,
                user_id=user_id,
                user=display,
                email=email,
                username=username,
                role="none",
                can_edit=False,
                can_read_pdfs=False,
                unrestricted=False,
                has_access=False,
                login_required=False,
                oidc_groups=tuple(oidc_groups),
                scope_fingerprint="none",
            ),
            session_ttl,
        )

    # Anonymous visitor path (auth is enabled)
    if settings.ANONYMOUS_ACCESS == "none":
        return (
            AuthContext(
                authenticated=False,
                auth_source=None,
                user_id=None,
                user=None,
                email=None,
                username=None,
                role="none",
                can_edit=False,
                can_read_pdfs=False,
                unrestricted=False,
                has_access=False,
                login_required=True,
                scope_fingerprint="none",
            ),
            _AUTH_CACHE_TTL_SECONDS,
        )

    # Mode 2: Public read-only browsing (optionally scoped by is_guest_default groups)
    if guest_groups:
        can_read_pdfs = settings.PUBLIC_PDFS and any(g["can_read_pdfs"] for g in guest_groups)
        unrestricted = any(g["allow_all_works"] and not g["exclude_work_ids"] for g in guest_groups)
        fp = _scope_fingerprint(guest_groups, can_read_pdfs=can_read_pdfs, unrestricted=unrestricted, has_access=True)
        return (
            AuthContext(
                authenticated=False,
                auth_source=None,
                user_id=None,
                user=None,
                email=None,
                username=None,
                role="reader",
                can_edit=False,
                can_read_pdfs=can_read_pdfs,
                unrestricted=unrestricted,
                has_access=True,
                login_required=False,
                groups=tuple(guest_groups),
                scope_fingerprint=fp,
            ),
            _AUTH_CACHE_TTL_SECONDS,
        )

    return (
        AuthContext(
            authenticated=False,
            auth_source=None,
            user_id=None,
            user=None,
            email=None,
            username=None,
            role="reader",
            can_edit=False,
            can_read_pdfs=settings.PUBLIC_PDFS,
            unrestricted=True,
            has_access=True,
            login_required=False,
            scope_fingerprint=f"all:pdf={int(settings.PUBLIC_PDFS)}",
        ),
        _AUTH_CACHE_TTL_SECONDS,
    )


# ---------------------------------------------------------------- Visibility SQL

def work_visibility_sql(ctx: AuthContext | None, alias: str = "w") -> tuple[str, list[Any]]:
    """Build a parameterized SQL WHERE expression limiting visible works for ``ctx``.

    Returns ``("", [])`` when unrestricted so callers add zero overhead in open/admin modes.
    """
    if ctx is None or ctx.unrestricted:
        return "", []
    if not ctx.has_access or not ctx.groups:
        return "0 = 1", []

    group_clauses: list[str] = []
    params: list[Any] = []

    for g in ctx.groups:
        pos_clauses: list[str] = []
        pos_params: list[Any] = []

        if g["allow_all_works"]:
            pos_clauses.append("1 = 1")
        else:
            rule_parts: list[str] = []
            rule_params: list[Any] = []
            if g["editions"]:
                marks = ",".join("?" * len(g["editions"]))
                rule_parts.append(f"{alias}.edition IN ({marks})")
                rule_params.extend(g["editions"])
            if g["book_types"]:
                marks = ",".join("?" * len(g["book_types"]))
                rule_parts.append(f"{alias}.book_type IN ({marks})")
                rule_params.extend(g["book_types"])
            if g["settings"]:
                marks = ",".join("?" * len(g["settings"]))
                rule_parts.append(f"TRIM(COALESCE({alias}.setting, '')) IN ({marks})")
                rule_params.extend(g["settings"])
            if g["series"]:
                marks = ",".join("?" * len(g["series"]))
                rule_parts.append(f"TRIM(COALESCE({alias}.series, '')) IN ({marks})")
                rule_params.extend(g["series"])
            if g["tags"]:
                marks = ",".join("?" * len(g["tags"]))
                rule_parts.append(
                    f"EXISTS (SELECT 1 FROM work_tag _vt "
                    f"WHERE _vt.work_id = {alias}.id AND _vt.tag COLLATE NOCASE IN ({marks}))"
                )
                rule_params.extend(g["tags"])
            if rule_parts:
                pos_clauses.append("(" + " AND ".join(rule_parts) + ")")
                pos_params.extend(rule_params)

        if g["include_work_ids"]:
            marks = ",".join("?" * len(g["include_work_ids"]))
            pos_clauses.append(f"{alias}.id IN ({marks})")
            pos_params.extend(g["include_work_ids"])

        if not pos_clauses:
            continue

        pos_sql = "(" + " OR ".join(pos_clauses) + ")"
        if g["exclude_work_ids"]:
            marks = ",".join("?" * len(g["exclude_work_ids"]))
            group_clauses.append(f"({pos_sql} AND {alias}.id NOT IN ({marks}))")
            params.extend(pos_params)
            params.extend(g["exclude_work_ids"])
        else:
            group_clauses.append(pos_sql)
            params.extend(pos_params)

    if not group_clauses:
        return "0 = 1", []
    return "(" + " OR ".join(group_clauses) + ")", params


def can_view_work(conn: sqlite3.Connection, ctx: AuthContext | None, work_id: str) -> bool:
    if ctx is None or ctx.unrestricted:
        return True
    if not ctx.has_access:
        return False
    vis_sql, vis_params = work_visibility_sql(ctx, alias="w")
    if not vis_sql:
        return True
    row = conn.execute(
        f"SELECT 1 FROM work w WHERE w.id = ? AND {vis_sql}",
        (work_id, *vis_params),
    ).fetchone()
    return row is not None


def can_view_cover(conn: sqlite3.Connection, ctx: AuthContext | None, cover_name: str) -> bool:
    """Brand logos are always visible; book covers require visibility of at least one matching work."""
    if cover_name.startswith("brand-logo"):
        return True
    if ctx is None or ctx.unrestricted:
        return True
    if not ctx.has_access:
        return False
    vis_sql, vis_params = work_visibility_sql(ctx, alias="w")
    if not vis_sql:
        return True
    row = conn.execute(
        f"SELECT 1 FROM release r JOIN work w ON w.id = r.work_id "
        f"WHERE r.cover_path = ? AND {vis_sql} LIMIT 1",
        (cover_name, *vis_params),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------- OIDC (stdlib)

def _validate_issuer_url(issuer: str) -> None:
    parsed = urllib.parse.urlparse(issuer)
    if parsed.scheme == "https" and parsed.netloc:
        return
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        return
    raise OIDCError("DND_TRACKER_OIDC_ISSUER must be an https:// URL.")


def _http_json(
    url: str,
    *,
    method: str = "GET",
    form_data: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json", **(headers or {})}
    body: bytes | None = None
    if form_data is not None:
        body = urllib.parse.urlencode(form_data).encode("utf-8")
        req_headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read(1024 * 1024)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        raise OIDCError(f"OIDC provider returned HTTP {exc.code}: {detail[:200]}", status=exc.code) from exc
    except urllib.error.URLError as exc:
        raise OIDCError(f"Could not reach OIDC provider: {exc.reason}") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OIDCError("OIDC provider returned invalid JSON.") from exc
    if not isinstance(parsed, dict):
        raise OIDCError("OIDC provider returned an unexpected response.")
    return parsed


def discover_oidc(issuer: str | None = None) -> dict[str, Any]:
    target = (issuer or settings.OIDC_ISSUER).strip().rstrip("/")
    if not target:
        raise OIDCError("OIDC is not configured.")
    _validate_issuer_url(target)
    now = time.monotonic()
    with _DISCOVERY_LOCK:
        cached = _DISCOVERY_CACHE.get(target)
        if cached is not None and now - cached[0] < _OIDC_DISCOVERY_TTL_SECONDS:
            return cached[1]
    doc = _http_json(f"{target}/.well-known/openid-configuration")
    for required in ("issuer", "authorization_endpoint", "token_endpoint"):
        if not doc.get(required):
            raise OIDCError(f"OIDC discovery document is missing {required!r}.")
    discovered_issuer = str(doc["issuer"]).strip().rstrip("/")
    if discovered_issuer != target:
        raise OIDCError(
            f"OIDC discovery issuer mismatch: expected {target!r}, got {discovered_issuer!r}."
        )
    _validate_issuer_url(str(doc["authorization_endpoint"]))
    _validate_issuer_url(str(doc["token_endpoint"]))
    if doc.get("userinfo_endpoint"):
        _validate_issuer_url(str(doc["userinfo_endpoint"]))
    with _DISCOVERY_LOCK:
        _DISCOVERY_CACHE[target] = (now, doc)
    return doc


def redirect_uri(request: Request) -> str:
    if settings.PUBLIC_URL:
        return f"{settings.PUBLIC_URL}/auth/oidc/callback"
    scheme = request.url.scheme
    host = request.headers.get("host") or request.url.netloc
    if settings.from_trusted_proxy(request):
        fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        fwd_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        if fwd_proto in ("http", "https"):
            scheme = fwd_proto
        if fwd_host:
            host = fwd_host
    return f"{scheme}://{host}/auth/oidc/callback"


def cookie_secure(request: Request) -> bool:
    if settings.COOKIE_SECURE == "true":
        return True
    if settings.COOKIE_SECURE == "false":
        return False
    return redirect_uri(request).startswith("https://")


def safe_next_path(raw: str | None) -> str:
    if not raw:
        return "/"
    val = raw.strip()
    if not val.startswith("/") or val.startswith("//") or "\\" in val or "\r" in val or "\n" in val:
        return "/"
    return val


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def start_oidc_login(request: Request, next_path: str | None = None) -> tuple[str, str]:
    if not settings.oidc_enabled():
        raise OIDCError("OIDC is not configured.")
    doc = discover_oidc()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    clean_next = safe_next_path(next_path)
    now = time.time()
    with db.connect() as conn:
        conn.execute("DELETE FROM oidc_auth_state WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO oidc_auth_state (state, nonce, code_verifier, next_path, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (state, nonce, code_verifier, clean_next, now, now + _OIDC_STATE_TTL_SECONDS),
        )
    params = {
        "response_type": "code",
        "client_id": settings.OIDC_CLIENT_ID,
        "redirect_uri": redirect_uri(request),
        "scope": settings.OIDC_SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": _pkce_challenge(code_verifier),
        "code_challenge_method": "S256",
    }
    sep = "&" if "?" in doc["authorization_endpoint"] else "?"
    return f"{doc['authorization_endpoint']}{sep}{urllib.parse.urlencode(params)}", _hash_token(state)


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise OIDCError("Invalid ID token format.")
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise OIDCError("Could not decode ID token payload.") from exc
    if not isinstance(claims, dict):
        raise OIDCError("ID token payload is not a JSON object.")
    return claims


def _validate_id_token_claims(
    claims: dict[str, Any],
    *,
    expected_issuer: str,
    expected_client_id: str,
    expected_nonce: str,
    now: float,
) -> None:
    iss = str(claims.get("iss", "")).rstrip("/")
    if iss != expected_issuer.rstrip("/"):
        raise OIDCError("ID token issuer mismatch.")
    aud = claims.get("aud")
    if isinstance(aud, str):
        if aud != expected_client_id:
            raise OIDCError("ID token audience mismatch.")
    elif isinstance(aud, list):
        if expected_client_id not in aud:
            raise OIDCError("ID token audience mismatch.")
        if len(aud) > 1 and claims.get("azp") != expected_client_id:
            raise OIDCError("ID token authorized party mismatch.")
    else:
        raise OIDCError("ID token missing audience.")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp + 60 < now:
        raise OIDCError("ID token has expired.")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce, expected_nonce):
        raise OIDCError("ID token nonce mismatch.")
    if not str(claims.get("sub", "")).strip():
        raise OIDCError("ID token missing subject.")


def _signing_keys(doc: dict[str, Any], *, refresh: bool = False) -> list[dict[str, Any]]:
    uri = str(doc.get("jwks_uri") or "")
    if not uri:
        raise OIDCError("OIDC discovery document has no jwks_uri, so the ID token signature can't be checked.")
    _validate_issuer_url(uri)
    now = time.monotonic()
    with _DISCOVERY_LOCK:
        cached = _JWKS_CACHE.get(uri)
        if cached is not None and not refresh and now - cached[0] < _OIDC_DISCOVERY_TTL_SECONDS:
            return cached[1]
    keys = _http_json(uri).get("keys")
    if not isinstance(keys, list):
        raise OIDCError("OIDC provider returned an invalid signing key set.")
    with _DISCOVERY_LOCK:
        _JWKS_CACHE[uri] = (now, keys)
    return keys


def _verify_id_token_signature(token: str, doc: dict[str, Any]) -> None:
    try:
        if not jws.needs_keys(token):
            jws.verify(token, [], hmac_secret=settings.OIDC_CLIENT_SECRET)
            return
        try:
            jws.verify(token, _signing_keys(doc))
        except jws.KeyNotFound:
            jws.verify(token, _signing_keys(doc, refresh=True))  # the provider may have rotated its keys
    except jws.UnsupportedAlgorithm as exc:
        raise OIDCError(
            f"{exc} Set DND_TRACKER_OIDC_VERIFY_SIGNATURE=false to rely on the TLS connection "
            "to your provider instead."
        ) from exc
    except jws.SignatureError as exc:
        raise OIDCError(f"ID token signature check failed: {exc}") from exc


def _can_revalidate(
    doc: dict[str, Any], refresh_token: Any, userinfo: dict[str, Any], claims: dict[str, Any]
) -> bool:
    """Whether later group re-checks are possible: a refresh token that fits in a cookie, and
    a UserInfo endpoint that is this provider's source of groups (some only put them in the ID token)."""
    return bool(
        settings.SESSION_REVALIDATE_MINUTES > 0
        and isinstance(refresh_token, str)
        and 0 < len(refresh_token) <= _MAX_REFRESH_COOKIE_BYTES
        and doc.get("userinfo_endpoint")
        and userinfo
        and ("groups" in userinfo or not _extract_groups(claims))
    )


def _extract_groups(claims: dict[str, Any]) -> list[str]:
    raw = claims.get("groups")
    if isinstance(raw, list):
        return [str(g).strip() for g in raw if isinstance(g, str) and g.strip()]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


def complete_oidc_callback(request: Request, code: str, state: str) -> tuple[str, str, dict[str, Any]]:
    if not settings.oidc_enabled():
        raise OIDCError("OIDC is not configured.")
    state_cookie = request.cookies.get(OIDC_STATE_COOKIE_NAME, "").strip()
    if not state_cookie or not hmac.compare_digest(state_cookie, _hash_token(state)):
        raise OIDCError("Sign-in session mismatch. Please try signing in again.")
    now = time.time()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT state, nonce, code_verifier, next_path, expires_at FROM oidc_auth_state WHERE state = ?",
            (state,),
        ).fetchone()
        conn.execute("DELETE FROM oidc_auth_state WHERE state = ? OR expires_at <= ?", (state, now))
    if row is None or row["expires_at"] <= now:
        raise OIDCError("Sign-in session expired or invalid. Please try signing in again.")

    doc = discover_oidc()
    token_form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(request),
        "client_id": settings.OIDC_CLIENT_ID,
        "code_verifier": row["code_verifier"],
    }
    if settings.OIDC_CLIENT_SECRET:
        token_form["client_secret"] = settings.OIDC_CLIENT_SECRET

    token_resp = _http_json(doc["token_endpoint"], method="POST", form_data=token_form)
    id_token = token_resp.get("id_token")
    access_token = token_resp.get("access_token")
    if not id_token:
        raise OIDCError("OIDC provider did not return an ID token.")

    if settings.OIDC_VERIFY_SIGNATURE:
        _verify_id_token_signature(str(id_token), doc)
    claims = _decode_jwt_payload(str(id_token))
    _validate_id_token_claims(
        claims,
        expected_issuer=str(doc["issuer"]),
        expected_client_id=settings.OIDC_CLIENT_ID,
        expected_nonce=row["nonce"],
        now=now,
    )

    # Fetch userinfo when available to ensure we get full profile + groups claims (Pocket ID supports both).
    userinfo: dict[str, Any] = {}
    if doc.get("userinfo_endpoint") and access_token:
        try:
            userinfo = _http_json(
                str(doc["userinfo_endpoint"]),
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if userinfo.get("sub") and str(userinfo["sub"]) != str(claims["sub"]):
                raise OIDCError("OIDC userinfo subject mismatch.")
        except OIDCError:
            raise
        except Exception:  # noqa: BLE001
            userinfo = {}

    sub = str(claims["sub"]).strip()
    email = (userinfo.get("email") or claims.get("email") or "").strip() or None
    username = (
        userinfo.get("preferred_username")
        or claims.get("preferred_username")
        or userinfo.get("nickname")
        or claims.get("nickname")
        or ""
    ).strip() or None
    display_name = (
        userinfo.get("name")
        or claims.get("name")
        or username
        or email
        or sub
    ).strip()
    groups = list(dict.fromkeys([*_extract_groups(claims), *_extract_groups(userinfo)]))

    user_id = f"oidc:{sub}"
    refresh_token = token_resp.get("refresh_token")
    refreshable = _can_revalidate(doc, refresh_token, userinfo, claims)
    raw_session_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_session_token)
    ttl = settings.SESSION_TTL_HOURS * 3600
    now_iso = _now_iso()

    with db.connect() as conn:
        conn.execute("DELETE FROM user_session WHERE expires_at <= ?", (now,))
        existing = conn.execute("SELECT id, role FROM app_user WHERE id = ?", (user_id,)).fetchone()
        if existing is not None and existing["role"] == "disabled":
            conn.execute("DELETE FROM user_session WHERE user_id = ?", (user_id,))
            raise AccountDisabledError("This account has been disabled by an administrator.")
        if existing is None:
            conn.execute(
                "INSERT INTO app_user "
                "(id, auth_source, external_sub, username, email, display_name, role, oidc_groups_json, last_login_at, updated_at) "
                "VALUES (?, 'oidc', ?, ?, ?, ?, 'reader', ?, ?, ?)",
                (user_id, sub, username, email, display_name, json.dumps(groups), now_iso, now_iso),
            )
        else:
            conn.execute(
                "UPDATE app_user SET username = ?, email = ?, display_name = ?, "
                "oidc_groups_json = ?, last_login_at = ?, updated_at = ? WHERE id = ?",
                (username, email, display_name, json.dumps(groups), now_iso, now_iso, user_id),
            )
        conn.execute(
            "INSERT INTO user_session "
            "(token_hash, user_id, created_at, expires_at, last_seen_at, validated_at, refreshable) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (token_hash, user_id, now, now + ttl, now, now, int(refreshable)),
        )

    return raw_session_token, row["next_path"], {
        "id": user_id,
        "username": username,
        "email": email,
        "display_name": display_name,
        "groups": groups,
        "refresh_token": refresh_token if refreshable else None,
    }


def revalidate_session(raw_session_token: str | None, refresh_token: str | None) -> tuple[str, str | None]:
    """Re-check a signed-in user's groups with the identity provider when they are due.

    Returns ``(outcome, new_refresh_token)``. Outcomes: "skipped" (not due, not possible, or
    the provider could not be reached), "refreshed", and "ended" (the provider no longer
    vouches for this user, so the session was deleted). Makes network calls: call it from a
    worker thread, never from the event loop.
    """
    interval = settings.SESSION_REVALIDATE_MINUTES * 60
    if not raw_session_token or not settings.oidc_enabled() or interval <= 0:
        return "skipped", None
    token_hash = _hash_token(raw_session_token.strip())

    def _end_session() -> tuple[str, None]:
        with db.connect() as conn:
            conn.execute("DELETE FROM user_session WHERE token_hash = ?", (token_hash,))
        return "ended", None

    with _REVALIDATE_LOCK:
        now = time.time()
        with db.connect(read_only=True) as conn:
            session = conn.execute(
                "SELECT s.validated_at, s.refreshable, u.id AS user_id, u.external_sub, u.username, "
                "u.email, u.display_name, u.oidc_groups_json "
                "FROM user_session s JOIN app_user u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ? AND u.auth_source = 'oidc'",
                (token_hash, now),
            ).fetchone()
        if (
            session is None
            or not session["refreshable"]
            or session["validated_at"] is None
            or now - float(session["validated_at"]) < interval
            or not refresh_token
            or time.monotonic() - _REVALIDATE_FAILED_AT.get(token_hash, float("-inf")) < _REVALIDATE_RETRY_SECONDS
        ):
            return "skipped", None

        try:
            doc = discover_oidc()
            form = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": settings.OIDC_CLIENT_ID,
            }
            if settings.OIDC_CLIENT_SECRET:
                form["client_secret"] = settings.OIDC_CLIENT_SECRET
            tokens = _http_json(
                doc["token_endpoint"], method="POST", form_data=form, timeout=_REVALIDATE_TIMEOUT_SECONDS
            )
            access_token = tokens.get("access_token")
            if not access_token or not doc.get("userinfo_endpoint"):
                raise OIDCError("OIDC provider did not return an access token.")
            userinfo = _http_json(
                str(doc["userinfo_endpoint"]),
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=_REVALIDATE_TIMEOUT_SECONDS,
            )
        except OIDCError as exc:
            if exc.status in (400, 401, 403):
                # invalid_grant and friends: the user was disabled or removed, or the grant was revoked.
                logger.info("Ending session for %s: provider refused the re-check (%s)", session["user_id"], exc)
                return _end_session()
            logger.warning("Could not re-check session for %s: %s", session["user_id"], exc)
            if len(_REVALIDATE_FAILED_AT) > 1024:
                _REVALIDATE_FAILED_AT.clear()
            _REVALIDATE_FAILED_AT[token_hash] = time.monotonic()
            return "skipped", None

        if str(userinfo.get("sub") or "") != str(session["external_sub"] or ""):
            logger.warning("Ending session for %s: provider returned a different subject", session["user_id"])
            return _end_session()

        groups = _extract_groups(userinfo)
        email = str(userinfo.get("email") or "").strip() or session["email"]
        username = (
            str(userinfo.get("preferred_username") or userinfo.get("nickname") or "").strip()
            or session["username"]
        )
        display_name = str(userinfo.get("name") or "").strip() or session["display_name"]
        changed = (
            groups != _parse_json_list(session["oidc_groups_json"])
            or (email, username, display_name) != (session["email"], session["username"], session["display_name"])
        )
        with db.connect() as conn:
            if changed:
                conn.execute(
                    "UPDATE app_user SET username = ?, email = ?, display_name = ?, oidc_groups_json = ?, "
                    "updated_at = ? WHERE id = ?",
                    (username, email, display_name, json.dumps(groups), _now_iso(), session["user_id"]),
                )
            conn.execute(
                "UPDATE user_session SET validated_at = ? WHERE token_hash = ?", (time.time(), token_hash)
            )
        with _AUTH_CACHE_LOCK:
            _AUTH_CACHE.clear()
        new_refresh = tokens.get("refresh_token")
        if not isinstance(new_refresh, str) or not 0 < len(new_refresh) <= _MAX_REFRESH_COOKIE_BYTES:
            new_refresh = None
        return "refreshed", new_refresh


def logout_session(raw_token: str | None) -> None:
    if not raw_token:
        return
    token_hash = _hash_token(raw_token)
    with db.connect() as conn:
        conn.execute("DELETE FROM user_session WHERE token_hash = ?", (token_hash,))


# ---------------------------------------------------------------- Admin CRUD helpers

def list_admin_access() -> dict[str, Any]:
    with db.connect(read_only=True) as conn:
        group_rows = conn.execute(
            "SELECT * FROM access_group ORDER BY name COLLATE NOCASE"
        ).fetchall()
        groups = _load_groups_by_rows(conn, group_rows)
        # Attach work titles for include/exclude overrides so the UI can display them cleanly.
        all_override_ids = {
            wid
            for g in groups
            for wid in (*g["include_work_ids"], *g["exclude_work_ids"])
        }
        titles: dict[str, dict[str, Any]] = {}
        if all_override_ids:
            marks = ",".join("?" * len(all_override_ids))
            for r in conn.execute(
                f"SELECT id, title, edition FROM work WHERE id IN ({marks})",
                list(all_override_ids),
            ):
                titles[r["id"]] = {"id": r["id"], "title": r["title"], "edition": r["edition"]}
        for g in groups:
            g["include_works"] = [titles[wid] for wid in g["include_work_ids"] if wid in titles]
            g["exclude_works"] = [titles[wid] for wid in g["exclude_work_ids"] if wid in titles]

        user_rows = conn.execute(
            "SELECT * FROM app_user ORDER BY last_login_at DESC, created_at DESC"
        ).fetchall()
        user_groups_map: dict[str, list[str]] = {}
        for ug in conn.execute("SELECT user_id, group_id FROM user_access_group"):
            user_groups_map.setdefault(ug["user_id"], []).append(ug["group_id"])
        session_counts = dict(
            conn.execute(
                "SELECT user_id, COUNT(*) FROM user_session WHERE expires_at > ? GROUP BY user_id",
                (time.time(),),
            ).fetchall()
        )

    users = []
    for u in user_rows:
        ident_candidates = {
            v.strip().lower()
            for v in (u["username"], u["email"], u["external_sub"])
            if v and v.strip()
        }
        oidc_grps = _parse_json_list(u["oidc_groups_json"])
        env_admin = (
            bool(ident_candidates & settings.ADMINS)
            or bool({g.lower() for g in oidc_grps} & settings.OIDC_ADMIN_GROUPS)
        )
        users.append({
            "id": u["id"],
            "auth_source": u["auth_source"],
            "username": u["username"],
            "email": u["email"],
            "display_name": u["display_name"],
            "role": u["role"],
            "env_admin": env_admin,
            "oidc_groups": oidc_grps,
            "group_ids": user_groups_map.get(u["id"], []),
            "active_sessions": session_counts.get(u["id"], 0),
            "last_login_at": u["last_login_at"],
            "created_at": u["created_at"],
        })

    return {
        "groups": groups,
        "users": users,
        "oidc_enabled": settings.oidc_enabled(),
        "oidc_provider_name": settings.OIDC_PROVIDER_NAME,
        "anonymous_access": settings.ANONYMOUS_ACCESS,
        "default_user_access": settings.DEFAULT_USER_ACCESS,
        "env_admins": sorted(settings.ADMINS),
        "oidc_admin_groups": sorted(settings.OIDC_ADMIN_GROUPS),
    }


def save_access_group(data: dict[str, Any], *, group_id: str | None = None) -> dict[str, Any]:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("Group name is required.")
    description = (data.get("description") or "").strip() or None
    oidc_group = (data.get("oidc_group") or "").strip() or None
    role = data.get("role", "reader")
    if role not in ("admin", "reader"):
        raise ValueError("Role must be 'admin' or 'reader'.")
    is_guest_default = int(bool(data.get("is_guest_default", False))) if role == "reader" else 0
    can_read_pdfs = 1 if role == "admin" else int(bool(data.get("can_read_pdfs", True)))
    allow_all_works = 1 if role == "admin" else int(bool(data.get("allow_all_works", False)))

    editions = [s.strip() for s in (data.get("editions") or []) if isinstance(s, str) and s.strip()]
    book_types = [s.strip() for s in (data.get("book_types") or []) if isinstance(s, str) and s.strip()]
    settings_list = [s.strip() for s in (data.get("settings") or []) if isinstance(s, str) and s.strip()]
    series_list = [s.strip() for s in (data.get("series") or []) if isinstance(s, str) and s.strip()]
    tags = [s.strip() for s in (data.get("tags") or []) if isinstance(s, str) and s.strip()]
    include_ids = list(dict.fromkeys(s.strip() for s in (data.get("include_work_ids") or []) if isinstance(s, str) and s.strip()))
    exclude_ids = [
        wid for wid in dict.fromkeys(s.strip() for s in (data.get("exclude_work_ids") or []) if isinstance(s, str) and s.strip())
        if wid not in include_ids
    ]

    now_iso = _now_iso()
    with db.connect() as conn:
        if group_id is None:
            base = _slug(name)
            gid = base
            n = 2
            while conn.execute("SELECT 1 FROM access_group WHERE id = ?", (gid,)).fetchone():
                gid = f"{base}-{n}"
                n += 1
            conn.execute(
                "INSERT INTO access_group "
                "(id, name, description, oidc_group, is_guest_default, role, can_read_pdfs, "
                "allow_all_works, editions_json, book_types_json, settings_json, series_json, tags_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    gid, name, description, oidc_group, is_guest_default, role, can_read_pdfs,
                    allow_all_works, json.dumps(editions), json.dumps(book_types),
                    json.dumps(settings_list), json.dumps(series_list), json.dumps(tags), now_iso,
                ),
            )
        else:
            if not conn.execute("SELECT 1 FROM access_group WHERE id = ?", (group_id,)).fetchone():
                raise KeyError("Access group not found.")
            gid = group_id
            conn.execute(
                "UPDATE access_group SET name = ?, description = ?, oidc_group = ?, "
                "is_guest_default = ?, role = ?, can_read_pdfs = ?, allow_all_works = ?, "
                "editions_json = ?, book_types_json = ?, settings_json = ?, series_json = ?, "
                "tags_json = ?, updated_at = ? WHERE id = ?",
                (
                    name, description, oidc_group, is_guest_default, role, can_read_pdfs,
                    allow_all_works, json.dumps(editions), json.dumps(book_types),
                    json.dumps(settings_list), json.dumps(series_list), json.dumps(tags), now_iso, gid,
                ),
            )
            conn.execute("DELETE FROM access_group_work WHERE group_id = ?", (gid,))

        for wid in include_ids:
            if conn.execute("SELECT 1 FROM work WHERE id = ?", (wid,)).fetchone():
                conn.execute(
                    "INSERT OR REPLACE INTO access_group_work (group_id, work_id, mode) VALUES (?, ?, 'include')",
                    (gid, wid),
                )
        for wid in exclude_ids:
            if conn.execute("SELECT 1 FROM work WHERE id = ?", (wid,)).fetchone():
                conn.execute(
                    "INSERT OR REPLACE INTO access_group_work (group_id, work_id, mode) VALUES (?, ?, 'exclude')",
                    (gid, wid),
                )

        row = conn.execute("SELECT * FROM access_group WHERE id = ?", (gid,)).fetchone()
        return _load_groups_by_rows(conn, [row])[0]


def delete_access_group(group_id: str) -> None:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM access_group WHERE id = ?", (group_id,))
        if cur.rowcount == 0:
            raise KeyError("Access group not found.")


def update_user_access(
    user_id: str,
    *,
    role: str | None = None,
    group_ids: list[str] | None = None,
) -> None:
    if role is not None and role not in ("admin", "reader", "disabled"):
        raise ValueError("Role must be 'admin', 'reader', or 'disabled'.")
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM app_user WHERE id = ?", (user_id,)).fetchone():
            raise KeyError("User not found.")
        if role is not None:
            conn.execute(
                "UPDATE app_user SET role = ?, updated_at = ? WHERE id = ?",
                (role, _now_iso(), user_id),
            )
            if role == "disabled":
                conn.execute("DELETE FROM user_session WHERE user_id = ?", (user_id,))
        if group_ids is not None:
            conn.execute("DELETE FROM user_access_group WHERE user_id = ?", (user_id,))
            for gid in dict.fromkeys(group_ids):
                if conn.execute("SELECT 1 FROM access_group WHERE id = ?", (gid,)).fetchone():
                    conn.execute(
                        "INSERT OR IGNORE INTO user_access_group (user_id, group_id) VALUES (?, ?)",
                        (user_id, gid),
                    )


def revoke_user_sessions(user_id: str) -> int:
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM app_user WHERE id = ?", (user_id,)).fetchone():
            raise KeyError("User not found.")
        cur = conn.execute("DELETE FROM user_session WHERE user_id = ?", (user_id,))
        return cur.rowcount


def delete_user(user_id: str) -> None:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM app_user WHERE id = ?", (user_id,))
        if cur.rowcount == 0:
            raise KeyError("User not found.")
