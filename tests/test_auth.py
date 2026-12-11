"""Tests for native OIDC (Pocket ID compatible), 3 deployment modes, sessions, and Access Group scoping."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from app import auth, covers, db, main, settings

JWS_VECTORS = json.loads(Path(__file__).with_name("jws_vectors.json").read_text(encoding="utf-8"))


class _ASGIResponse:
    def __init__(self, status_code: int, raw_headers: list[tuple[bytes, bytes]], body: bytes) -> None:
        self.status_code = status_code
        self.headers: dict[str, str] = {}
        self.cookies: dict[str, str] = {}
        for k, v in raw_headers:
            kl = k.decode("latin-1").lower()
            vs = v.decode("latin-1")
            if kl == "set-cookie":
                jar = SimpleCookie()
                jar.load(vs)
                for name, morsel in jar.items():
                    self.cookies[name] = morsel.value
            else:
                self.headers[kl] = vs
        self._body = body

    @property
    def text(self) -> str:
        return self._body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self._body.decode("utf-8"))


class _ASGITestClient:
    """Minimal dependency-free ASGI caller (no httpx required in CI)."""

    def __init__(self, app) -> None:
        self.app = app
        self.cookies: dict[str, str] = {}

    def request(
        self,
        method: str,
        url: str,
        *,
        json_body=None,
        headers: dict[str, str] | None = None,
        client_host: str = "127.0.0.1",
    ) -> _ASGIResponse:
        parsed = urlparse(url)
        raw_headers: list[tuple[bytes, bytes]] = [(b"host", b"testserver")]
        body = b""
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            raw_headers.append((b"content-type", b"application/json"))
        if self.cookies:
            cookie_hdr = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            raw_headers.append((b"cookie", cookie_hdr.encode("latin-1")))
        for k, v in (headers or {}).items():
            if k.lower() == "host":
                raw_headers = [h for h in raw_headers if h[0] != b"host"]
            raw_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed.path,
            "raw_path": parsed.path.encode("latin-1"),
            "query_string": parsed.query.encode("latin-1"),
            "headers": raw_headers,
            "client": (client_host, 50000),
            "server": ("testserver", 80),
        }

        async def _call():
            sent_body = False
            status = 500
            resp_headers: list[tuple[bytes, bytes]] = []
            chunks: list[bytes] = []

            async def receive():
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(message):
                nonlocal status, resp_headers
                if message["type"] == "http.response.start":
                    status = message["status"]
                    resp_headers = list(message.get("headers", []))
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await asyncio.wait_for(self.app(scope, receive, send), timeout=5)
            return _ASGIResponse(status, resp_headers, b"".join(chunks))

        return asyncio.run(_call())

    def get(self, url: str, *, headers=None, follow_redirects=False) -> _ASGIResponse:
        return self.request("GET", url, headers=headers)

    def post(self, url: str, *, json=None, headers=None) -> _ASGIResponse:
        return self.request("POST", url, json_body=json, headers=headers)

    def patch(self, url: str, *, json=None, headers=None) -> _ASGIResponse:
        return self.request("PATCH", url, json_body=json, headers=headers)

    def delete(self, url: str, *, headers=None) -> _ASGIResponse:
        return self.request("DELETE", url, headers=headers)


CLIENT_SECRET = "secret-123"


def _fake_jwt(payload: dict, *, secret: str = CLIENT_SECRET) -> str:
    """An ID token signed the way a provider configured for HS256 signs it: with the client secret."""
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), f"{hdr}.{body}".encode(), hashlib.sha256).digest()
    return f"{hdr}.{body}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode()}"


class AuthAndScopingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.covers_dir = self.data_dir / "covers"
        self.pdf_dir = self.root / "pdfs"
        self.data_dir.mkdir(parents=True)
        self.covers_dir.mkdir(parents=True)
        self.pdf_dir.mkdir(parents=True)

        self.db_patch = patch.multiple(
            db,
            DATA_DIR=self.data_dir,
            DB_PATH=self.data_dir / "tracker.db",
            COVERS_DIR=self.covers_dir,
        )
        self.db_patch.start()
        self.pdf_patch = patch.object(settings, "PDF_ROOT", str(self.pdf_dir))
        self.pdf_patch.start()
        auth.clear_oidc_cache()
        db.init_db()

        # Minimal valid 1x1 PNG for cover tests + minimal PDF bytes
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
        (self.covers_dir / "phb5e.png").write_bytes(png_bytes)
        (self.covers_dir / "strahd5e.png").write_bytes(png_bytes)
        (self.covers_dir / "brand-logo.png").write_bytes(png_bytes)
        (self.pdf_dir / "phb5e.pdf").write_bytes(pdf_bytes)
        (self.pdf_dir / "strahd5e.pdf").write_bytes(pdf_bytes)

        with db.connect() as conn:
            conn.executemany(
                "INSERT INTO work (id, title, edition, book_type, first_year, setting, series) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("phb5e", "Player's Handbook (5e)", "5e (2014)", "Core Rulebook", 2014, "Core", "5e Core"),
                    ("xge5e", "Xanathar's Guide", "5e (2014)", "Supplement", 2017, "Core", "5e Core"),
                    ("mm5e", "Monster Manual (5e)", "5e (2014)", "Core Rulebook", 2014, "Core", "5e Core"),
                    ("strahd5e", "Curse of Strahd", "5e (2014)", "Adventure", 2016, "Ravenloft", "Strahd"),
                    ("phb2e", "Player's Handbook (2e)", "AD&D 2e", "Core Rulebook", 1989, "Core", None),
                ],
            )
            conn.executemany(
                "INSERT INTO release (id, work_id, release_kind, year, is_primary, pdf_path, cover_path, owned_physical) "
                "VALUES (?, ?, 'Original', ?, 1, ?, ?, 1)",
                [
                    ("phb5e--orig", "phb5e", 2014, "library:phb5e.pdf", "phb5e.png"),
                    ("xge5e--orig", "xge5e", 2017, None, None),
                    ("mm5e--orig", "mm5e", 2014, None, None),
                    ("strahd5e--orig", "strahd5e", 2016, "library:strahd5e.pdf", "strahd5e.png"),
                    ("phb2e--orig", "phb2e", 1989, None, None),
                ],
            )
            conn.execute("INSERT INTO work_tag (work_id, tag) VALUES ('strahd5e', 'dm-only')")
            conn.execute("INSERT INTO work_tag (work_id, tag) VALUES ('phb2e', 'classic')")
            # Seed FTS pages for PDF search isolation tests
            conn.execute(
                "INSERT INTO pdf_index (release_id, status, page_count, indexed_pages) VALUES ('phb5e--orig', 'done', 1, 1)"
            )
            conn.execute(
                "INSERT INTO pdf_index (release_id, status, page_count, indexed_pages) VALUES ('strahd5e--orig', 'done', 1, 1)"
            )
            conn.execute(
                "INSERT INTO pdf_text_page (release_id, page_number, text) VALUES ('phb5e--orig', 1, 'fireball wizard spell')"
            )
            conn.execute(
                "INSERT INTO pdf_text_page (release_id, page_number, text) VALUES ('strahd5e--orig', 1, 'fireball vampire castle')"
            )

        self.client = _ASGITestClient(main.app)

    def tearDown(self) -> None:
        self.pdf_patch.stop()
        self.db_patch.stop()
        auth.clear_oidc_cache()
        self.tmp.cleanup()

    def _oidc_env(self, *, anonymous="none", default_user="none", admins=None, admin_groups=None):
        return patch.multiple(
            settings,
            OIDC_ISSUER="https://id.example.com",
            OIDC_CLIENT_ID="dnd-tracker",
            OIDC_CLIENT_SECRET=CLIENT_SECRET,
            PUBLIC_URL="https://dnd.example.com",
            OIDC_PROVIDER_NAME="Pocket ID",
            ADMINS=admins if admins is not None else {"admin@example.com"},
            OIDC_ADMIN_GROUPS=admin_groups if admin_groups is not None else set(),
            ANONYMOUS_ACCESS=anonymous,
            DEFAULT_USER_ACCESS=default_user,
            TRUSTED_PROXIES=set(),
            COOKIE_SECURE="false",
        )

    def _login_as(
        self, *, sub: str, email: str, username: str, groups: list[str] | None = None,
        refresh_token: str | None = None, signing_secret: str = CLIENT_SECRET, expect_rejected: bool = False,
    ):
        """Drive /auth/login -> /auth/oidc/callback with mocked OIDC endpoints and return session cookie.

        With ``refresh_token`` the provider issues one and the client keeps the cookie it is given.
        With ``expect_rejected`` the callback must fail, and its response is returned instead."""
        discovery = {
            "issuer": "https://id.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/api/oidc/token",
            "userinfo_endpoint": "https://id.example.com/api/oidc/userinfo",
        }
        with patch.object(auth, "discover_oidc", return_value=discovery):
            resp = self.client.get("/auth/login?next=/%23view=grid", follow_redirects=False)
            self.assertEqual(resp.status_code, 302)
            state_cookie = resp.cookies.get(auth.OIDC_STATE_COOKIE_NAME)
            self.assertTrue(state_cookie)
            self.client.cookies[auth.OIDC_STATE_COOKIE_NAME] = state_cookie
            loc = urlparse(resp.headers["location"])
            qs = parse_qs(loc.query)
            state = qs["state"][0]
            nonce = qs["nonce"][0]
            self.assertEqual(qs["code_challenge_method"][0], "S256")

            id_token = _fake_jwt({
                "iss": "https://id.example.com",
                "aud": "dnd-tracker",
                "sub": sub,
                "email": email,
                "preferred_username": username,
                "nonce": nonce,
                "exp": int(time.time()) + 300,
                "groups": groups or [],
            }, secret=signing_secret)

            def fake_http_json(url, **kwargs):
                if url == discovery["token_endpoint"]:
                    issued = {"id_token": id_token, "access_token": "tok-xyz"}
                    return {**issued, "refresh_token": refresh_token} if refresh_token else issued
                if url == discovery["userinfo_endpoint"]:
                    return {"sub": sub, "email": email, "preferred_username": username, "name": username.title(), "groups": groups or []}
                raise AssertionError(f"Unexpected URL: {url}")

            with patch.object(auth, "_http_json", side_effect=fake_http_json):
                cb = self.client.get(
                    f"/auth/oidc/callback?code=authcode-1&state={state}",
                    follow_redirects=False,
                )
            if expect_rejected:
                self.assertEqual(cb.status_code, 400)
                self.assertNotIn(auth.SESSION_COOKIE_NAME, cb.cookies)
                return cb
            self.assertEqual(cb.status_code, 302)
            self.assertEqual(cb.headers["location"], "/#view=grid")
            cookie = cb.cookies.get(auth.SESSION_COOKIE_NAME)
            self.assertTrue(cookie)
            self.assertEqual(cb.cookies.get(auth.REFRESH_COOKIE_NAME) or None, refresh_token)
            if refresh_token:
                self.client.cookies[auth.REFRESH_COOKIE_NAME] = refresh_token
            else:
                self.client.cookies.pop(auth.REFRESH_COOKIE_NAME, None)
            # Replaying the same state must fail (single-use).
            with patch.object(auth, "_http_json", side_effect=fake_http_json):
                replay = self.client.get(
                    f"/auth/oidc/callback?code=authcode-1&state={state}",
                    follow_redirects=False,
                )
            self.assertEqual(replay.status_code, 400)
            return cookie

    # ---- Startup validation ----

    def test_startup_validation_for_oidc(self):
        with patch.multiple(
            settings,
            OIDC_ISSUER="https://id.example.com",
            OIDC_CLIENT_ID="",
            REQUIRE_TRUSTED_PROXIES=False,
            TRUSTED_PROXIES=set(),
        ):
            with self.assertRaises(RuntimeError):
                settings.check_startup()

        # OIDC enabled satisfies REQUIRE_TRUSTED_PROXIES even without TRUSTED_PROXIES
        with patch.multiple(
            settings,
            OIDC_ISSUER="https://id.example.com",
            OIDC_CLIENT_ID="dnd-tracker",
            REQUIRE_TRUSTED_PROXIES=True,
            TRUSTED_PROXIES=set(),
            ANONYMOUS_ACCESS="none",
            DEFAULT_USER_ACCESS="none",
        ):
            settings.check_startup()

    # ---- Mode 1, 2, 3 ----

    def test_mode_1_open_local(self):
        with patch.multiple(settings, OIDC_ISSUER="", ADMINS=set(), TRUSTED_PROXIES=set()):
            me = self.client.get("/auth/me").json()
            self.assertTrue(me["can_edit"])
            self.assertFalse(me["login_required"])
            self.assertFalse(me["oidc_enabled"])
            books = self.client.get("/api/books").json()
            self.assertEqual(len(books), 5)

    def test_mode_2_public_readonly_with_optional_oidc_and_guest_scope(self):
        with self._oidc_env(anonymous="readonly", default_user="none"):
            me = self.client.get("/auth/me").json()
            self.assertTrue(me["oidc_enabled"])
            self.assertFalse(me["login_required"])
            self.assertFalse(me["can_edit"])
            self.assertTrue(me["has_access"])
            self.assertEqual(len(self.client.get("/api/books").json()), 5)
            # Anonymous cannot edit
            r = self.client.post("/api/works/phb5e/tags", json={"tag": "nope"}, headers={"X-Requested-With": "fetch"})
            self.assertEqual(r.status_code, 403)

            # Configure a guest-default group that hides Adventures and disables PDFs for guests
            auth.save_access_group({
                "name": "Public Guest View",
                "is_guest_default": True,
                "role": "reader",
                "can_read_pdfs": False,
                "editions": ["5e (2014)"],
                "book_types": ["Core Rulebook", "Supplement"],
            })
            books = self.client.get("/api/books").json()
            self.assertEqual({b["work_id"] for b in books}, {"phb5e", "xge5e", "mm5e"})
            self.assertEqual(self.client.get("/pdf/phb5e--orig").status_code, 403)
            self.assertEqual(self.client.get("/covers/strahd5e.png").status_code, 404)
            self.assertEqual(self.client.get("/covers/phb5e.png").status_code, 200)
            self.assertEqual(self.client.get("/covers/brand-logo.png").status_code, 200)

    def test_mode_3_private_login_required(self):
        with self._oidc_env(anonymous="none", default_user="none"):
            me = self.client.get("/auth/me").json()
            self.assertTrue(me["login_required"])
            self.assertFalse(me["has_access"])
            self.assertEqual(self.client.get("/healthz").status_code, 200)
            self.assertEqual(self.client.get("/covers/brand-logo.png").status_code, 200)
            self.assertEqual(self.client.get("/api/meta").status_code, 401)
            self.assertEqual(self.client.get("/api/books").status_code, 401)
            self.assertEqual(self.client.get("/pdf/phb5e--orig").status_code, 401)
            self.assertEqual(self.client.get("/covers/phb5e.png").status_code, 401)

    # ---- OIDC login, tiers, scoping, overrides, logout ----

    def test_oidc_login_and_scoped_group_isolation(self):
        with self._oidc_env(anonymous="none", default_user="none", admin_groups={"pocket-admins"}):
            # 1. Admin logs in via OIDC group
            admin_cookie = self._login_as(
                sub="sub-admin", email="dm@example.com", username="dm", groups=["pocket-admins"]
            )
            self.client.cookies[auth.SESSION_COOKIE_NAME] = admin_cookie
            meta = self.client.get("/api/meta").json()
            self.assertTrue(meta["can_edit"])
            self.assertEqual(meta["role"], "admin")

            # Admin creates two groups:
            # - "5e Players": 5e AND (Core Rulebook OR Supplement), excluding Monster Manual, mapped to OIDC group "players-5e"
            g1 = self.client.post(
                "/api/admin/groups",
                json={
                    "name": "5e Players",
                    "oidc_group": "players-5e",
                    "role": "reader",
                    "can_read_pdfs": True,
                    "editions": ["5e (2014)"],
                    "book_types": ["Core Rulebook", "Supplement"],
                    "exclude_work_ids": ["mm5e"],
                },
                headers={"X-Requested-With": "fetch"},
            )
            self.assertEqual(g1.status_code, 201, g1.text)
            g1_id = g1.json()["id"]

            # - "Classic Bonus": tagged 'classic' (OR union test)
            g2 = self.client.post(
                "/api/admin/groups",
                json={
                    "name": "Classic Bonus",
                    "role": "reader",
                    "can_read_pdfs": True,
                    "tags": ["classic"],
                },
                headers={"X-Requested-With": "fetch"},
            )
            self.assertEqual(g2.status_code, 201)
            g2_id = g2.json()["id"]

            # 2. New player logs in with NO groups -> pending approval (403)
            self.client.cookies.clear()
            pending_cookie = self._login_as(sub="sub-new", email="new@example.com", username="newbie", groups=[])
            self.client.cookies[auth.SESSION_COOKIE_NAME] = pending_cookie
            me = self.client.get("/auth/me").json()
            self.assertTrue(me["access_pending"])
            self.assertEqual(self.client.get("/api/books").status_code, 403)

            # 3. Scoped player logs in with OIDC group "players-5e"
            self.client.cookies.clear()
            player_cookie = self._login_as(
                sub="sub-player", email="alice@example.com", username="alice", groups=["players-5e"]
            )
            self.client.cookies[auth.SESSION_COOKIE_NAME] = player_cookie

            # Only phb5e and xge5e visible (mm5e excluded, strahd5e is Adventure, phb2e is 2e)
            books = self.client.get("/api/books").json()
            self.assertEqual({b["work_id"] for b in books}, {"phb5e", "xge5e"})

            # Work detail: visible works return 200 with filtered series_books; hidden works return 404
            phb = self.client.get("/api/works/phb5e").json()
            self.assertEqual({s["id"] for s in phb["series_books"]}, {"phb5e", "xge5e"})
            self.assertEqual(self.client.get("/api/works/strahd5e").status_code, 404)
            self.assertEqual(self.client.get("/api/works/mm5e").status_code, 404)

            # Stats & meta only reflect visible works
            st = self.client.get("/api/stats").json()
            self.assertEqual(st["total"], 2)
            p_meta = self.client.get("/api/meta").json()
            self.assertNotIn("Ravenloft", p_meta["settings"])
            self.assertNotIn("dm-only", p_meta["tags"])

            # PDF search only returns matches from visible works
            sr = self.client.get("/api/search/pdf?q=fireball").json()
            self.assertEqual(sr["total"], 1)
            self.assertEqual(sr["results"][0]["release_id"], "phb5e--orig")

            # Export CSV only includes visible works
            csv_text = self.client.get("/api/export.csv?scope=all").text
            self.assertIn("Player's Handbook (5e)", csv_text)
            self.assertNotIn("Curse of Strahd", csv_text)
            self.assertNotIn("Monster Manual", csv_text)

            # Direct PDF & cover access enforced
            self.assertEqual(self.client.get("/pdf/phb5e--orig").status_code, 200)
            self.assertEqual(self.client.get("/pdf/strahd5e--orig").status_code, 404)
            self.assertEqual(self.client.get("/covers/phb5e.png").status_code, 200)
            self.assertEqual(self.client.get("/covers/strahd5e.png").status_code, 404)

            # Non-admin cannot access /api/admin/access
            self.assertEqual(self.client.get("/api/admin/access").status_code, 403)

            # 4. Admin assigns "Classic Bonus" directly to Alice -> union (OR across groups)
            self.client.cookies[auth.SESSION_COOKIE_NAME] = admin_cookie
            upd = self.client.patch(
                "/api/admin/users/oidc:sub-player",
                json={"group_ids": [g2_id]},
                headers={"X-Requested-With": "fetch"},
            )
            self.assertEqual(upd.status_code, 204)

            self.client.cookies[auth.SESSION_COOKIE_NAME] = player_cookie
            books_union = self.client.get("/api/books").json()
            self.assertEqual({b["work_id"] for b in books_union}, {"phb5e", "xge5e", "phb2e"})

            # 5. Logout revokes session cookie
            out = self.client.post("/auth/logout", headers={"X-Requested-With": "fetch"})
            self.assertEqual(out.status_code, 204)
            self.client.cookies[auth.SESSION_COOKIE_NAME] = player_cookie
            self.assertEqual(self.client.get("/api/books").status_code, 401)

            # 6. Admin can delete group
            self.client.cookies[auth.SESSION_COOKIE_NAME] = admin_cookie
            self.assertEqual(
                self.client.delete(f"/api/admin/groups/{g1_id}", headers={"X-Requested-With": "fetch"}).status_code,
                204,
            )

    def test_oidc_error_callback_uses_static_redirect_codes(self):
        with self._oidc_env(anonymous="none", default_user="none"):
            r1 = self.client.get("/auth/oidc/callback?error=access_denied&error_description=https://evil.example")
            self.assertEqual(r1.status_code, 302)
            self.assertEqual(r1.headers["location"], "/?auth_error=access_denied")
            r2 = self.client.get("/auth/oidc/callback?error=weird&error_description=bad%0d%0aheader")
            self.assertEqual(r2.status_code, 302)
            self.assertEqual(r2.headers["location"], "/?auth_error=provider_error")

    def test_oidc_callback_rejects_missing_or_wrong_state_cookie_csrf(self):
        discovery = {
            "issuer": "https://id.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/api/oidc/token",
        }
        with self._oidc_env(anonymous="none", default_user="none"), patch.object(
            auth, "discover_oidc", return_value=discovery
        ):
            resp = self.client.get("/auth/login", follow_redirects=False)
            state = parse_qs(urlparse(resp.headers["location"]).query)["state"][0]
            # No state cookie -> rejected
            self.client.cookies.clear()
            r1 = self.client.get(f"/auth/oidc/callback?code=abc&state={state}")
            self.assertEqual(r1.status_code, 400)
            # Wrong state cookie -> rejected
            self.client.cookies[auth.OIDC_STATE_COOKIE_NAME] = "wrong-hash"
            r2 = self.client.get(f"/auth/oidc/callback?code=abc&state={state}")
            self.assertEqual(r2.status_code, 400)

    def test_disabled_user_cannot_login_or_fall_back_to_guest(self):
        discovery = {
            "issuer": "https://id.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/api/oidc/token",
            "userinfo_endpoint": "https://id.example.com/api/oidc/userinfo",
        }
        with self._oidc_env(anonymous="readonly", default_user="readonly"):
            cookie = self._login_as(sub="sub-ban", email="ban@example.com", username="banned", groups=[])
            self.client.cookies[auth.SESSION_COOKIE_NAME] = cookie
            self.assertEqual(self.client.get("/api/books").status_code, 200)

            # Admin disables user -> sessions revoked, and even if a session row existed it won't fall back to guest
            auth.update_user_access("oidc:sub-ban", role="disabled")
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO user_session (token_hash, user_id, created_at, expires_at, last_seen_at) "
                    "VALUES (?, 'oidc:sub-ban', ?, ?, ?)",
                    (auth._hash_token("stale-tok"), time.time(), time.time() + 3600, time.time()),
                )
            self.client.cookies[auth.SESSION_COOKIE_NAME] = "stale-tok"
            self.assertEqual(self.client.get("/api/books").status_code, 403)

            # Attempting a fresh OIDC login redirects to account_disabled and sets no session cookie
            self.client.cookies.clear()
            with patch.object(auth, "discover_oidc", return_value=discovery):
                resp = self.client.get("/auth/login")
                self.client.cookies[auth.OIDC_STATE_COOKIE_NAME] = resp.cookies[auth.OIDC_STATE_COOKIE_NAME]
                qs = parse_qs(urlparse(resp.headers["location"]).query)
                id_token = _fake_jwt({
                    "iss": "https://id.example.com",
                    "aud": "dnd-tracker",
                    "sub": "sub-ban",
                    "email": "ban@example.com",
                    "nonce": qs["nonce"][0],
                    "exp": int(time.time()) + 300,
                })
                with patch.object(auth, "_http_json", return_value={"id_token": id_token}):
                    cb = self.client.get(f"/auth/oidc/callback?code=c1&state={qs['state'][0]}")
            self.assertEqual(cb.status_code, 302)
            self.assertEqual(cb.headers["location"], "/?auth_error=account_disabled")
            self.assertNotIn(auth.SESSION_COOKIE_NAME, cb.cookies)

    # ---- Purchase details, host names, ID token signatures, session lifetime ----

    def test_purchase_details_are_for_editors_only(self):
        private = ("price_paid", "acquired_from", "acquired_date", "copy_condition", "notes")
        with db.connect() as conn:
            conn.execute(
                "UPDATE release SET price_paid = '$1,250', acquired_from = 'J. Doe', acquired_date = '2026-05', "
                "copy_condition = 'Near Mint', notes = 'kept in the safe' WHERE id = 'phb5e--orig'"
            )
        main._rate_limiter.clear()
        with patch.multiple(
            settings, OIDC_ISSUER="", ADMINS={"admin"}, TRUSTED_PROXIES=set(),
            ANONYMOUS_ACCESS="readonly", DEFAULT_USER_ACCESS="readonly",
        ):
            for headers, editor in ((None, False), ({"Remote-User": "admin"}, True)):
                with self.subTest(editor=editor):
                    release = self.client.get("/api/works/phb5e", headers=headers).json()["releases"][0]
                    listed = next(
                        r for r in self.client.get("/api/books?full=true", headers=headers).json()
                        if r["id"] == "phb5e--orig"
                    )
                    for row in (release, listed):
                        self.assertEqual([row[key] is not None for key in private], [editor] * len(private))
                    self.assertEqual("collector" in self.client.get("/api/stats", headers=headers).json(), editor)
                    insurance = self.client.get("/api/export.csv?scope=insurance", headers=headers)
                    self.assertEqual(insurance.status_code, 200 if editor else 403)
                    for url in ("/api/export.csv?scope=all", "/api/export-view.csv"):
                        text = self.client.get(url, headers=headers).text
                        self.assertIn("Player's Handbook (5e)", text)
                        self.assertEqual("Price paid" in text, editor)
                        self.assertEqual("$1,250" in text, editor)
            # The default listing carries only what the collection views render.
            row = self.client.get("/api/books", headers={"Remote-User": "admin"}).json()[0]
            self.assertEqual(set(row), set(main._BOOK_LIST_FIELDS))
            self.assertFalse(set(private) & set(row))

    def test_index_status_names_only_books_a_scoped_reader_can_see(self):
        with db.connect() as conn:
            conn.execute("UPDATE pdf_index SET status = 'error', error = 'unreadable'")
        with self._oidc_env(anonymous="readonly", default_user="none"):
            auth.save_access_group({
                "name": "Guests", "is_guest_default": True, "role": "reader",
                "can_read_pdfs": True, "book_types": ["Core Rulebook"],
            })
            status = self.client.get("/api/pdf-index").json()
            self.assertEqual(status["error"], 2)
            self.assertEqual([f["title"] for f in status["failures"]], ["Player's Handbook (5e)"])

    def test_foreign_host_names_are_refused_without_a_login(self):
        rebinding = {"Host": "attacker.example:8000", "Origin": "http://attacker.example:8000",
                     "Sec-Fetch-Site": "same-origin"}
        with patch.multiple(settings, OIDC_ISSUER="", ADMINS=set(), TRUSTED_PROXIES=set(),
                            ALLOWED_HOSTS=set(), PUBLIC_URL=""):
            for method, url in (("GET", "/api/books"), ("GET", "/api/backup.json"), ("GET", "/"),
                                ("PATCH", "/api/works/phb5e")):
                with self.subTest(method=method, url=url):
                    refused = self.client.request(method, url, json_body={"notes": "x"} if method == "PATCH" else None,
                                                  headers=rebinding)
                    self.assertEqual(refused.status_code, 400)
                    self.assertIn("DND_TRACKER_ALLOWED_HOSTS", refused.json()["detail"])
            for host in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000", "192.168.1.20:8765", "nas:8765", "nas.local"):
                with self.subTest(host=host):
                    self.assertEqual(self.client.get("/api/books", headers={"Host": host}).status_code, 200)
            with patch.object(settings, "ALLOWED_HOSTS", {"dnd.example.com", ".ts.net"}):
                for host, status in (("dnd.example.com", 200), ("box.tail1234.ts.net", 200), ("attacker.example", 400)):
                    self.assertEqual(self.client.get("/api/books", headers={"Host": host}).status_code, status)
            with patch.object(settings, "PUBLIC_URL", "https://dnd.example.com"):
                self.assertEqual(self.client.get("/api/books", headers={"Host": "dnd.example.com"}).status_code, 200)
        # Behind a login a proxy may rewrite Host, so the check is opt-in there.
        with patch.multiple(settings, OIDC_ISSUER="", ADMINS={"admin"}, TRUSTED_PROXIES=set(),
                            ANONYMOUS_ACCESS="readonly", ALLOWED_HOSTS=set()):
            self.assertEqual(self.client.get("/api/books", headers={"Host": "anything.example"}).status_code, 200)
            with patch.object(settings, "ALLOWED_HOSTS", {"dnd.example.com"}):
                self.assertEqual(self.client.get("/api/books", headers={"Host": "anything.example"}).status_code, 400)

    def test_id_token_signature_must_verify(self):
        with self._oidc_env():
            rejected = self._login_as(
                sub="sub-forged", email="admin@example.com", username="admin",
                signing_secret="not-the-client-secret", expect_rejected=True,
            )
            self.assertIn("signature", rejected.json()["detail"])
            with db.connect(read_only=True) as conn:
                self.assertIsNone(conn.execute("SELECT 1 FROM app_user WHERE id = 'oidc:sub-forged'").fetchone())

        doc = {"jwks_uri": "https://id.example.com/jwks"}
        vector = JWS_VECTORS["ES256"]
        key_sets = [{"keys": []}, {"keys": [vector["jwk"]]}]
        with patch.object(auth, "_http_json", side_effect=key_sets) as fetch:
            auth._verify_id_token_signature(vector["token"], doc)  # refetches once: the key was rotated in
            auth._verify_id_token_signature(vector["token"], doc)  # then served from the cache
            self.assertEqual(fetch.call_count, 2)
            head, body, sig = vector["token"].split(".")
            with self.assertRaisesRegex(auth.OIDCError, "signature"):
                auth._verify_id_token_signature(f"{head}.{body[:-2]}AA.{sig}", doc)
        unsigned = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode() + "." + body + "."
        with self.assertRaisesRegex(auth.OIDCError, "DND_TRACKER_OIDC_VERIFY_SIGNATURE"):
            auth._verify_id_token_signature(unsigned, doc)
        with self.assertRaisesRegex(auth.OIDCError, "jwks_uri"):
            auth._verify_id_token_signature(vector["token"], {})

    def _set_session_times(self, cookie: str, **columns: float) -> None:
        """Move a session's timestamps back by the given number of seconds, as if time had passed."""
        with db.connect() as conn:
            for column, seconds in columns.items():
                conn.execute(
                    f"UPDATE user_session SET {column} = {column} - ? WHERE token_hash = ?",
                    (seconds, auth._hash_token(cookie)),
                )
        auth.clear_oidc_cache()

    def test_idle_sessions_are_signed_out_and_active_ones_stay(self):
        with self._oidc_env(anonymous="none", default_user="readonly"), patch.object(settings, "SESSION_IDLE_HOURS", 1):
            cookie = self._login_as(sub="sub-idle", email="idle@example.com", username="idle")
            self.client.cookies[auth.SESSION_COOKIE_NAME] = cookie
            # Ten quiet minutes: still signed in, and the request restarts the idle clock.
            self._set_session_times(cookie, last_seen_at=600)
            self.assertEqual(self.client.get("/api/books").status_code, 200)
            with db.connect(read_only=True) as conn:
                last_seen = conn.execute("SELECT last_seen_at FROM user_session").fetchone()[0]
            self.assertGreater(last_seen, time.time() - 5)
            # Two quiet hours: signed out.
            self._set_session_times(cookie, last_seen_at=7200)
            self.assertEqual(self.client.get("/api/books").status_code, 401)
            with patch.object(settings, "SESSION_IDLE_HOURS", 0):
                auth.clear_oidc_cache()
                self.assertEqual(self.client.get("/api/books").status_code, 200)

    def test_groups_are_rechecked_with_the_provider(self):
        discovery = {
            "issuer": "https://id.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/api/oidc/token",
            "userinfo_endpoint": "https://id.example.com/api/oidc/userinfo",
        }
        calls: list[tuple[str, dict | None]] = []
        provider_groups = ["pocket-admins"]

        def provider(url, **kwargs):
            calls.append((url, kwargs.get("form_data")))
            if url == discovery["token_endpoint"]:
                return {"access_token": "at-2", "refresh_token": "rt-2"}
            return {"sub": "sub-admin", "email": "dm@example.com", "preferred_username": "dm", "groups": provider_groups}

        def auth_me(side_effect=provider):
            with patch.object(auth, "discover_oidc", return_value=discovery), \
                    patch.object(auth, "_http_json", side_effect=side_effect):
                return self.client.get("/auth/me")

        def sign_in(**kwargs) -> str:
            self.client.cookies.clear()
            cookie = self._login_as(
                sub="sub-admin", email="dm@example.com", username="dm", groups=["pocket-admins"], **kwargs
            )
            self.client.cookies[auth.SESSION_COOKIE_NAME] = cookie
            return cookie

        with self._oidc_env(anonymous="none", default_user="none", admin_groups={"pocket-admins"}):
            cookie = sign_in(refresh_token="rt-1")
            me = auth_me()
            self.assertTrue(me.json()["can_edit"])
            self.assertEqual(me.json()["session_check_seconds"], 1800)
            self.assertEqual(calls, [])  # checked at sign-in, so nothing to ask yet

            # An hour on, the provider says the admin group is gone: the next /auth/me picks that up.
            provider_groups.clear()
            self._set_session_times(cookie, validated_at=3700)
            me = auth_me()
            self.assertEqual(calls[0], (discovery["token_endpoint"], {
                "grant_type": "refresh_token", "refresh_token": "rt-1",
                "client_id": "dnd-tracker", "client_secret": CLIENT_SECRET,
            }))
            self.assertEqual(me.cookies[auth.REFRESH_COOKIE_NAME], "rt-2")  # rotated token is kept
            self.assertFalse(me.json()["can_edit"])
            self.assertTrue(me.json()["access_pending"])
            self.assertEqual(self.client.get("/api/admin/access").status_code, 403)

            # A client that never calls /auth/me can't hold on to old privileges either.
            provider_groups.append("pocket-admins")
            cookie = sign_in(refresh_token="rt-1")
            self._set_session_times(cookie, validated_at=2 * 3600 + 60)
            overdue = self.client.get("/api/books")
            self.assertEqual(overdue.status_code, 401)
            self.assertTrue(overdue.json()["session_stale"])
            self.assertTrue(auth_me().json()["can_edit"])
            self.assertEqual(self.client.get("/api/books").status_code, 200)

            # The provider is unreachable: keep the session and try again later.
            self._set_session_times(cookie, validated_at=3700)
            self.assertTrue(auth_me(auth.OIDCError("Could not reach OIDC provider: timed out")).json()["authenticated"])
            calls.clear()
            self.assertTrue(auth_me().json()["authenticated"])
            self.assertEqual(calls, [])  # no second attempt within the minute
            auth._REVALIDATE_FAILED_AT.clear()

            # The provider refuses the refresh token (user disabled or removed): the session ends.
            ended = auth_me(auth.OIDCError("OIDC provider returned HTTP 400: invalid_grant", status=400))
            self.assertTrue(ended.json()["login_required"])
            self.assertEqual(ended.cookies[auth.SESSION_COOKIE_NAME], "")
            self.assertEqual(ended.cookies[auth.REFRESH_COOKIE_NAME], "")
            with db.connect(read_only=True) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM user_session").fetchone()[0], 1)  # the first sign-in

            # Without a refresh token there is nothing to re-check with, so the session runs to its normal expiry.
            calls.clear()
            cookie = sign_in()
            self._set_session_times(cookie, validated_at=5 * 3600)
            self.assertEqual(self.client.get("/api/books").status_code, 200)
            self.assertTrue(auth_me().json()["can_edit"])
            self.assertEqual(calls, [])

    def test_version_token_changes_only_with_collection_or_access_data(self):
        with self._oidc_env(anonymous="none", default_user="readonly"):
            cookie = self._login_as(sub="sub-v", email="v@example.com", username="v")
            token = db.db_version_token()
            with db.connect() as conn:
                # The OCR worker's heartbeat and progress, and a session being used.
                conn.execute("UPDATE pdf_index_control SET worker_heartbeat = ? WHERE id = 1", (time.time(),))
                conn.execute("UPDATE pdf_index SET indexed_pages = indexed_pages + 1")
                conn.execute("UPDATE user_session SET last_seen_at = last_seen_at + 1")
            self.assertEqual(db.db_version_token(), token)
            for change in (
                "UPDATE release SET owned_pdf = 1 WHERE id = 'xge5e--orig'",
                "INSERT INTO work_tag (work_id, tag) VALUES ('xge5e', 'new')",
                "UPDATE user_session SET validated_at = validated_at + 1",
                "DELETE FROM user_session",
            ):
                with self.subTest(change=change):
                    with db.connect() as conn:
                        conn.execute(change)
                    changed = db.db_version_token()
                    self.assertNotEqual(changed, token)
                    token = changed
            self.assertTrue(cookie)

    def test_auth_login_is_rate_limited(self):
        discovery = {
            "issuer": "https://id.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/api/oidc/token",
        }
        with self._oidc_env(), patch.object(auth, "discover_oidc", return_value=discovery), patch.object(
            settings, "RATE_LIMIT_PER_MINUTE", 2
        ), patch.object(main, "_rate_limiter", main._RateLimiter()):
            self.assertEqual(self.client.get("/auth/login").status_code, 302)
            self.assertEqual(self.client.get("/auth/login").status_code, 302)
            self.assertEqual(self.client.get("/auth/login").status_code, 429)

    def test_oidc_ignores_proxy_identity_headers_even_from_trusted_proxy(self):
        with self._oidc_env(anonymous="none", default_user="none"), patch.object(
            settings, "TRUSTED_PROXIES", {"10.0.0.5"}
        ):
            r = self.client.request(
                "GET",
                "/api/books",
                headers={"remote-email": "admin@example.com", "remote-user": "admin@example.com"},
                client_host="10.0.0.5",
            )
            self.assertEqual(r.status_code, 401)
            me = self.client.request(
                "GET",
                "/auth/me",
                headers={"remote-email": "admin@example.com"},
                client_host="10.0.0.5",
            ).json()
            self.assertFalse(me["authenticated"])
            self.assertFalse(me["can_edit"])

    def test_proxy_auth_requires_verified_proxy_peer_and_rejects_loopback_spoofing(self):
        with patch.multiple(
            settings,
            OIDC_ISSUER="",
            ADMINS={"admin@example.com"},
            TRUSTED_PROXIES={"10.0.0.5"},
        ):
            # Loopback is allowed for healthchecks, but must not be trusted for Remote-User.
            loopback_me = self.client.request(
                "GET",
                "/auth/me",
                headers={"remote-email": "admin@example.com"},
                client_host="127.0.0.1",
            ).json()
            self.assertFalse(loopback_me["can_edit"])

            # Verified trusted proxy IP is accepted.
            proxy_me = self.client.request(
                "GET",
                "/auth/me",
                headers={"remote-email": "admin@example.com"},
                client_host="10.0.0.5",
            ).json()
            self.assertTrue(proxy_me["can_edit"])

    def test_forwarded_headers_require_trusted_peer_and_parse_xff_right_to_left(self):
        from starlette.requests import Request

        def make_req(client_host: str, headers: list[tuple[bytes, bytes]]) -> Request:
            return Request({
                "type": "http",
                "method": "POST",
                "path": "/api/works/phb5e/tags",
                "headers": headers,
                "client": (client_host, 50000),
            })

        with patch.object(settings, "TRUSTED_PROXIES", {"10.0.0.5", "10.0.0.6"}):
            # Untrusted loopback cannot spoof X-Forwarded-For or X-Forwarded-Host.
            untrusted = make_req(
                "127.0.0.1",
                [
                    (b"host", b"internal.local"),
                    (b"origin", b"https://evil.example"),
                    (b"x-forwarded-host", b"evil.example"),
                    (b"x-forwarded-for", b"198.51.100.9"),
                ],
            )
            self.assertEqual(main._client_key(untrusted), "127.0.0.1")
            self.assertTrue(main._is_cross_site(untrusted))

            # Trusted proxy: rightmost untrusted XFF hop wins over client-spoofed leftmost IP.
            trusted = make_req(
                "10.0.0.5",
                [
                    (b"host", b"internal.local"),
                    (b"origin", b"https://dnd.example.com"),
                    (b"x-forwarded-host", b"dnd.example.com"),
                    (b"x-forwarded-for", b"1.2.3.4, 203.0.113.7, 10.0.0.6"),
                ],
            )
            self.assertEqual(main._client_key(trusted), "203.0.113.7")
            self.assertFalse(main._is_cross_site(trusted))

    def test_discover_oidc_pins_issuer_to_configured_url(self):
        auth.clear_oidc_cache()
        mismatched = {
            "issuer": "https://evil.example.com",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/token",
        }
        with patch.object(auth, "_http_json", return_value=mismatched):
            with self.assertRaisesRegex(auth.OIDCError, "issuer mismatch"):
                auth.discover_oidc("https://id.example.com")

        matching = {
            "issuer": "https://id.example.com/",
            "authorization_endpoint": "https://id.example.com/authorize",
            "token_endpoint": "https://id.example.com/token",
        }
        with patch.object(auth, "_http_json", return_value=matching):
            doc = auth.discover_oidc("https://id.example.com")
            self.assertEqual(doc["issuer"], "https://id.example.com/")


if __name__ == "__main__":
    unittest.main()
