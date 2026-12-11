"""Deployment settings, all from environment variables (none are needed locally).

DND_TRACKER_DATA      Folder holding tracker.db and covers/ (default: ./data).
DND_TRACKER_PDF_ROOT  Optional folder exposed by the PDF library picker.
DND_TRACKER_PDF_MAP   Translate stored PDF paths to where the files are on this machine.
                      "from=to" pairs separated by ";", e.g.
                      \\\\nas\\Books=/pdfs
                      Matching ignores case and treats \\ and / the same.
DND_TRACKER_ADMINS    Comma-separated usernames/emails allowed to make changes, matched
                      against the Remote-User / Remote-Email headers set by TinyAuth
                      (via Traefik forward auth). Everyone else is read-only.
                      Unset = everyone can edit (local use).
DND_TRACKER_TRUSTED_PROXIES
                      Comma-separated IPs of the reverse proxy (Traefik). When set, only
                      requests from these IPs (and localhost, for the healthcheck) are
                      served, so nobody on the LAN can skip the login by hitting the
                      published port directly with forged Remote-* headers.
DND_TRACKER_REQUIRE_TRUSTED_PROXIES
                      "true" makes the app refuse to start without
                      DND_TRACKER_TRUSTED_PROXIES. docker-compose.yml sets it, because
                      Compose can't require "this variable or its old name, TRAEFIK_IP".
DND_TRACKER_PUBLIC_PDFS
                      "false" restricts /pdf/{release_id} to authenticated users (requests
                      carrying Remote-User/Remote-Email) when DND_TRACKER_ADMINS is set.
                      Default: true (read-only visitors can open linked PDFs).
DND_TRACKER_ENABLE_API_DOCS
                      "false" disables /docs, /redoc, /api/docs, and /openapi.json.
                      Default: true.
DND_TRACKER_RATE_LIMIT
                      Maximum requests per minute per client IP on expensive search and
                      export endpoints (/api/search/pdf*, /api/export*). Set to 0 to disable.
                      Default: 60.
DND_TRACKER_OIDC_ISSUER
                      Optional OpenID Connect issuer URL (e.g. your Pocket ID URL). When set,
                      native OIDC login is enabled and requires DND_TRACKER_OIDC_CLIENT_ID.
DND_TRACKER_OIDC_CLIENT_ID
                      OIDC client ID registered in your identity provider.
DND_TRACKER_OIDC_CLIENT_SECRET
                      Optional OIDC client secret (sent at the token endpoint when set).
DND_TRACKER_PUBLIC_URL
                      Public base URL of this app (e.g. https://dnd.example.com) used to build
                      the /auth/oidc/callback redirect URI.
DND_TRACKER_OIDC_SCOPES
                      Space-separated OIDC scopes (default: "openid profile email groups").
DND_TRACKER_OIDC_PROVIDER_NAME
                      Label shown on the sign-in button (default: "SSO", e.g. "Pocket ID").
DND_TRACKER_OIDC_ADMIN_GROUPS
                      Comma-separated OIDC group names that grant full admin access.
DND_TRACKER_ANONYMOUS_ACCESS
                      What unauthenticated visitors get when auth is enabled:
                        "none"     = login required for all collection/PDF/API access
                        "readonly" = public read-only browsing (plus Sign in for admins/extras)
                      Default: "none" when OIDC is configured, "readonly" otherwise.
DND_TRACKER_DEFAULT_USER_ACCESS
                      What an authenticated non-admin user with no matching access group gets:
                        "none"     = pending approval until an admin assigns a group
                        "readonly" = read-only access to the full collection
                      Default: "none" when OIDC is configured, "readonly" otherwise.
DND_TRACKER_SESSION_TTL_HOURS
                      Lifetime of native OIDC login sessions in hours (default: 168 = 7 days).
DND_TRACKER_SESSION_IDLE_HOURS
                      Sign a native OIDC session out after this many hours without a request
                      (default: 72). Set to 0 to keep sessions until DND_TRACKER_SESSION_TTL_HOURS.
DND_TRACKER_SESSION_REVALIDATE_MINUTES
                      How often a signed-in user's groups are re-checked with the identity provider,
                      using its refresh token (default: 60). Applies when the provider issues refresh
                      tokens (many need the "offline_access" scope). Set to 0 to disable.
DND_TRACKER_OIDC_VERIFY_SIGNATURE
                      "false" skips checking the ID token signature against the provider's published
                      keys and relies on the TLS connection to the token endpoint instead. Default: true.
DND_TRACKER_COOKIE_SECURE
                      "auto" (default), "true", or "false" for the Secure flag on session cookies.
DND_TRACKER_ALLOWED_HOSTS
                      Comma-separated extra host names the app may be opened under (a leading "."
                      matches subdomains; "*" turns the check off). Without a login configured, the
                      app only answers to localhost, IP addresses, single-label and private-suffix
                      names (.local, .lan, .internal, .home.arpa), the DND_TRACKER_PUBLIC_URL host,
                      and names listed here, so a web page that rebinds its DNS name to this machine
                      is refused. With a login configured the check applies only once this is set,
                      because a reverse proxy may rewrite the Host header.
"""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request


def _norm(p: str) -> str:
    return p.replace("\\", "/").rstrip("/")


def _parse_map(raw: str) -> list[tuple[str, str]]:
    pairs = []
    for entry in raw.split(";"):
        if "=" in entry:
            src, dst = entry.split("=", 1)
            if src.strip() and dst.strip():
                pairs.append((_norm(src.strip()), dst.strip()))
    # Longest prefix first so nested mappings win.
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("false", "0", "no", "off")


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        return default


PDF_MAP = _parse_map(os.environ.get("DND_TRACKER_PDF_MAP", ""))
PDF_ROOT = os.environ.get("DND_TRACKER_PDF_ROOT")
LIBRARY_PREFIX = "library:"
ADMINS = {a.strip().lower() for a in os.environ.get("DND_TRACKER_ADMINS", "").split(",") if a.strip()}
IDENTITY_HEADERS = ("remote-user", "remote-email")
TRUSTED_PROXIES = {ip.strip() for ip in os.environ.get("DND_TRACKER_TRUSTED_PROXIES", "").split(",") if ip.strip()}
LOOPBACK = {"127.0.0.1", "::1"}
REQUIRE_TRUSTED_PROXIES = os.environ.get("DND_TRACKER_REQUIRE_TRUSTED_PROXIES", "").strip().lower() == "true"
PUBLIC_PDFS = _env_bool("DND_TRACKER_PUBLIC_PDFS", True)
ENABLE_API_DOCS = _env_bool("DND_TRACKER_ENABLE_API_DOCS", True)
RATE_LIMIT_PER_MINUTE = _env_int("DND_TRACKER_RATE_LIMIT", 60)

OIDC_ISSUER = os.environ.get("DND_TRACKER_OIDC_ISSUER", "").strip().rstrip("/")
OIDC_CLIENT_ID = os.environ.get("DND_TRACKER_OIDC_CLIENT_ID", "").strip()
OIDC_CLIENT_SECRET = os.environ.get("DND_TRACKER_OIDC_CLIENT_SECRET", "").strip()
PUBLIC_URL = os.environ.get("DND_TRACKER_PUBLIC_URL", "").strip().rstrip("/")
OIDC_SCOPES = os.environ.get("DND_TRACKER_OIDC_SCOPES", "openid profile email groups").strip() or "openid profile email groups"
OIDC_PROVIDER_NAME = os.environ.get("DND_TRACKER_OIDC_PROVIDER_NAME", "SSO").strip() or "SSO"
OIDC_ADMIN_GROUPS = {
    g.strip().lower() for g in os.environ.get("DND_TRACKER_OIDC_ADMIN_GROUPS", "").split(",") if g.strip()
}
_RAW_ANON = os.environ.get("DND_TRACKER_ANONYMOUS_ACCESS", "").strip().lower()
ANONYMOUS_ACCESS = _RAW_ANON or ("none" if OIDC_ISSUER else "readonly")
_RAW_DEFAULT_USER = os.environ.get("DND_TRACKER_DEFAULT_USER_ACCESS", "").strip().lower()
DEFAULT_USER_ACCESS = _RAW_DEFAULT_USER or ("none" if OIDC_ISSUER else "readonly")
SESSION_TTL_HOURS = max(1, _env_int("DND_TRACKER_SESSION_TTL_HOURS", 168))
SESSION_IDLE_HOURS = _env_int("DND_TRACKER_SESSION_IDLE_HOURS", 72)
SESSION_REVALIDATE_MINUTES = _env_int("DND_TRACKER_SESSION_REVALIDATE_MINUTES", 60)
OIDC_VERIFY_SIGNATURE = _env_bool("DND_TRACKER_OIDC_VERIFY_SIGNATURE", True)
COOKIE_SECURE = os.environ.get("DND_TRACKER_COOKIE_SECURE", "auto").strip().lower()
ALLOWED_HOSTS = {
    h.strip().lower().rstrip(".") for h in os.environ.get("DND_TRACKER_ALLOWED_HOSTS", "").split(",") if h.strip()
}
# Names that public DNS cannot hand to an attacker, so they can't be used for DNS rebinding.
_PRIVATE_HOST_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


def oidc_enabled() -> bool:
    return bool(OIDC_ISSUER)


def auth_enabled() -> bool:
    return bool(OIDC_ISSUER or ADMINS)


def check_startup() -> None:
    """Validate deployment auth settings on startup."""
    if OIDC_ISSUER and not OIDC_CLIENT_ID:
        raise RuntimeError(
            "Set DND_TRACKER_OIDC_CLIENT_ID when DND_TRACKER_OIDC_ISSUER is configured."
        )
    if ANONYMOUS_ACCESS not in ("none", "readonly"):
        raise RuntimeError(
            f"DND_TRACKER_ANONYMOUS_ACCESS must be 'none' or 'readonly' (got {ANONYMOUS_ACCESS!r})."
        )
    if DEFAULT_USER_ACCESS not in ("none", "readonly"):
        raise RuntimeError(
            f"DND_TRACKER_DEFAULT_USER_ACCESS must be 'none' or 'readonly' (got {DEFAULT_USER_ACCESS!r})."
        )
    if REQUIRE_TRUSTED_PROXIES and not TRUSTED_PROXIES and not OIDC_ISSUER:
        raise RuntimeError(
            "Set DND_TRACKER_TRUSTED_PROXIES to the IP your reverse proxy connects from "
            "(TRAEFIK_IP is also accepted). Without it, anyone who can reach the app's port "
            "could skip the login and claim to be an editor."
        )


def _host_name(raw: str) -> str:
    """The host part of a Host header value, without port, brackets or trailing dot."""
    host = raw.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else ""
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def host_allowed(raw_host: str) -> bool:
    """Whether the request's Host header names this app (see DND_TRACKER_ALLOWED_HOSTS)."""
    if "*" in ALLOWED_HOSTS or (not ALLOWED_HOSTS and auth_enabled()):
        return True
    host = _host_name(raw_host)
    if not host:
        return not raw_host.strip()  # no Host header at all: not a browser, nothing to rebind
    if host in ALLOWED_HOSTS or any(a.startswith(".") and host.endswith(a) for a in ALLOWED_HOSTS):
        return True
    if PUBLIC_URL and host == (urlsplit(PUBLIC_URL).hostname or "").lower():
        return True
    if host == "localhost" or host.endswith(_PRIVATE_HOST_SUFFIXES) or "." not in host:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def allowed_client(request: Request) -> bool:
    if not TRUSTED_PROXIES:
        return True
    host = request.client.host if request.client else ""
    return host in TRUSTED_PROXIES or host in LOOPBACK


def from_trusted_proxy(request: Request) -> bool:
    """Return True only when TRUSTED_PROXIES is configured and the immediate peer IP matches."""
    if not TRUSTED_PROXIES:
        return False
    host = request.client.host if request.client else ""
    return host in TRUSTED_PROXIES


def _inside(path: str | Path, roots: list[str], *, follow_symlinks: bool = True) -> Path | None:
    """``path`` with ".." (and, by default, symlinks) resolved, if that lies inside one of
    ``roots``. Without following symlinks, a library may link to files elsewhere on the
    server through symlinks its owner created, while a typed "../" still can't escape."""
    abs_path = os.path.abspath(path)
    real = os.path.realpath(abs_path) if follow_symlinks else os.path.normpath(abs_path)
    for root in roots:
        abs_root = os.path.abspath(root)
        base = os.path.realpath(abs_root) if follow_symlinks else os.path.normpath(abs_root)
        prefix = base if base.endswith(os.sep) else base + os.sep
        if real == base or real.startswith(prefix):
            return Path(real)
    return None


def library_path(relative: str) -> Path:
    if not PDF_ROOT:
        raise ValueError("No PDF library folder is configured")
    parts = relative.split("/") if relative else []
    if any(part in ("", ".", "..") or "\\" in part or ":" in part or "\0" in part for part in parts):
        raise ValueError("Invalid PDF library path")
    root = os.path.expanduser(PDF_ROOT)
    path = _inside(os.path.join(root, *parts), [root])
    if path is None:
        raise ValueError("Path is outside the PDF library")
    return path


def local_path(stored: str) -> Path | None:
    """Where a stored PDF path lives on this machine, or None if it may not be used.

    With a PDF library configured (always, in Docker), every PDF must lie inside the
    library or a DND_TRACKER_PDF_MAP target, so a pasted path can't expose other files
    on the server. Without one (a local install), any file the user can open is allowed.
    """
    if stored.startswith(LIBRARY_PREFIX):
        try:
            path = library_path(stored[len(LIBRARY_PREFIX):])
        except (ValueError, OSError, RuntimeError):
            return None
        return path if path.suffix.lower() == ".pdf" else None
    norm = _norm(stored)
    for src, dst in PDF_MAP:
        if norm.lower() == src.lower() or norm.lower().startswith(src.lower() + "/"):
            rest = norm[len(src):].lstrip("/")
            path = Path(dst, *rest.split("/")) if rest else Path(dst)
            break
    else:
        path = Path(stored)
    if path.suffix.lower() != ".pdf":
        return None
    if not PDF_ROOT:
        return path
    try:
        return _inside(
            path, [os.path.expanduser(PDF_ROOT), *(dst for _, dst in PDF_MAP)], follow_symlinks=False
        )
    except (ValueError, OSError):
        return None


def user(request: Request) -> str | None:
    for h in IDENTITY_HEADERS:
        v = request.headers.get(h, "").strip()
        if v:
            return v
    return None


def can_edit(request: Request) -> bool:
    if not ADMINS:
        return True
    ids = {request.headers.get(h, "").strip().lower() for h in IDENTITY_HEADERS}
    return bool(ids & ADMINS)


def can_read_pdfs(request: Request) -> bool:
    if PUBLIC_PDFS or not ADMINS:
        return True
    return user(request) is not None
