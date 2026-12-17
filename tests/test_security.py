"""Security regressions for access auth, CSRF, uploads and credential binding."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer


PACK_DIR = Path(__file__).resolve().parents[1]
if str(PACK_DIR) not in sys.path:
    sys.path.insert(0, str(PACK_DIR))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_security_test_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_security_test_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(
        f"waxa_security_test_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_security_test_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
waxa_security = _load("waxa_security", "waxa_security.py")
studio_db = _load("studio_db", "studio_db.py")
projects = _load("projects", "projects.py")
standalone = _load("standalone", "standalone.py")
ai_client = _load("ai_client", "ai_client.py")
publish_targets = _load("publish_targets", "publish_targets.py")
civitai_publish = _load("civitai_publish", "civitai_publish.py")

CSRF = {waxa_security.CSRF_HEADER: "1"}
_ENV_KEYS = (
    "WAXA_STUDIO_DB",
    "WAXA_OUTPUT_DIR",
    "WAXA_USER_DIR",
    "WAXA_AUTH_STATE",
    "WAXA_PAIR_BASE_URL",
    "WAXA_ALLOWED_HOSTS",
    "WAXA_LOCAL_BYPASS",
    "WAXA_ASSETS_DB",
    "WAXA_DISABLE_ROUTES",
    "WAXA_AI_BASE_URL",
    "WAXA_AI_API_KEY",
    "WAXA_AI_MODEL",
    "OPENAI_API_KEY",
)


class SecurityTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="waxa-security-")
        self.addCleanup(self._tmp.cleanup)
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.db_file = os.path.join(self._tmp.name, "waxa_studio.db")
        self.out_dir = os.path.join(self._tmp.name, "output")
        self.user_dir = os.path.join(self._tmp.name, "user")
        self.auth_file = os.path.join(self.user_dir, "waxa_studio_auth.json")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        for key in ("WAXA_ASSETS_DB", "WAXA_AI_BASE_URL", "WAXA_AI_API_KEY", "WAXA_AI_MODEL", "OPENAI_API_KEY"):
            os.environ.pop(key, None)
        os.environ["WAXA_STUDIO_DB"] = self.db_file
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_AUTH_STATE"] = self.auth_file
        os.environ["WAXA_DISABLE_ROUTES"] = "1"
        os.environ.pop("WAXA_LOCAL_BYPASS", None)
        studio_db._INITIALIZED_PATH = None
        # TestClient connects over loopback; these tests model a remote phone
        # or another LAN device, so turn off the same-machine bypass.  The
        # LocalAccessTestCase below exercises the real loopback behaviour.
        self._remote_patch = mock.patch.object(
            waxa_security.WaxaSecurity,
            "_is_local_request",
            return_value=False,
        )
        self._remote_patch.start()
        self.addCleanup(self._remote_patch.stop)

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    @staticmethod
    async def _login(client: TestClient, app) -> str:
        security = app[waxa_security.STATE_KEY]
        response = await client.post(
            "/waxa/auth/login",
            json={"code": security.manager.code, "label": "单元测试设备"},
            headers=CSRF,
        )
        assert response.status == 200, await response.text()
        return security.manager.code

    async def test_code_login_is_one_time_setup_then_cookie_is_reused(self) -> None:
        app = standalone.create_standalone_app()
        security = app[waxa_security.STATE_KEY]
        code = security.manager.code
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")

        async with TestClient(TestServer(app)) as client:
            page = await client.get(
                "/waxa",
                headers={"Accept": "text/html"},
                allow_redirects=False,
            )
            self.assertEqual(page.status, 302)
            self.assertTrue(page.headers["Location"].startswith("/waxa/auth?next="))

            denied = await client.get("/waxa/projects/list")
            self.assertEqual(denied.status, 401)
            self.assertEqual((await denied.json())["error"], "auth_required")

            wrong = await client.post(
                "/waxa/auth/login",
                json={"code": "AAAA-AAAA"},
                headers=CSRF,
            )
            self.assertEqual(wrong.status, 401)

            login = await client.post(
                "/waxa/auth/login",
                json={"code": code, "label": "测试电脑", "next": "/waxa/projects"},
                headers=CSRF,
            )
            self.assertEqual(login.status, 200)
            self.assertEqual((await login.json())["next"], "/waxa/projects")
            cookie = login.headers.get("Set-Cookie", "")
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Strict", cookie)

            # A normal request uses the session cookie; the security code is not
            # sent again and no username is involved.
            first = await client.get("/waxa/projects/list")
            second = await client.get("/waxa/settings/general")
            self.assertEqual(first.status, 200)
            self.assertEqual(second.status, 200)
            slash = await client.get("/waxa/", allow_redirects=False)
            home_alias = await client.get("/waxa/home", allow_redirects=False)
            self.assertEqual(slash.status, 302)
            self.assertEqual(slash.headers["Location"], "/waxa")
            self.assertEqual(home_alias.status, 302)

            # The API does not expose the code through an unauthenticated route.
            client.session.cookie_jar.clear()
            private = await client.get("/waxa/auth/code")
            self.assertEqual(private.status, 401)

    async def test_host_port_csrf_and_security_headers(self) -> None:
        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            await self._login(client, app)

            invalid_host = await client.get(
                "/waxa/projects/list",
                headers={"Host": "evil.example"},
            )
            self.assertEqual(invalid_host.status, 403)
            self.assertEqual((await invalid_host.json())["error"], "invalid_host")

            no_csrf = await client.post("/waxa/auth/qr", json={})
            self.assertEqual(no_csrf.status, 403)
            self.assertEqual((await no_csrf.json())["error"], "csrf_failed")

            other_port = await client.post(
                "/waxa/auth/qr",
                json={},
                headers={"Origin": "http://127.0.0.1:65530", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(other_port.status, 403)

            same_origin = await client.post(
                "/waxa/auth/qr",
                json={},
                headers={
                    "Origin": str(client.make_url("")).rstrip("/"),
                    "Sec-Fetch-Site": "same-origin",
                },
            )
            self.assertEqual(same_origin.status, 200)

            page = await client.get("/waxa", headers={"Accept": "text/html"})
            self.assertEqual(page.status, 200)
            self.assertIn("script-src 'self'", page.headers["Content-Security-Policy"])
            self.assertEqual(page.headers["X-Frame-Options"], "DENY")
            self.assertEqual(page.headers["X-Content-Type-Options"], "nosniff")

            # Existing or uploaded HTML must never be rendered inline as a
            # same-origin document by the media route.
            evil = os.path.join(self.out_dir, "evil.html")
            with open(evil, "w", encoding="utf-8") as handle:
                handle.write("<script>parent.pwned=1</script>")
            media = await client.get("/view?filename=evil.html&type=output")
            self.assertEqual(media.status, 200)
            self.assertEqual(media.headers["X-Content-Type-Options"], "nosniff")
            self.assertTrue(media.headers["Content-Disposition"].startswith("attachment"))
            self.assertIn("sandbox", media.headers["Content-Security-Policy"])

    async def test_qr_pairing_is_short_lived_one_time_and_has_no_username(self) -> None:
        app = standalone.create_standalone_app()
        security = app[waxa_security.STATE_KEY]
        async with TestClient(TestServer(app)) as client:
            await self._login(client, app)
            created = await client.post("/waxa/auth/qr", json={}, headers=CSRF)
            self.assertEqual(created.status, 200)
            data = await created.json()
            self.assertEqual(data["expires_in"], waxa_security.PAIR_TTL_SECONDS)
            self.assertIn("<svg", data["svg"])
            url = data["url"]
            token = parse_qs(urlsplit(url).query)["token"][0]
            self.assertEqual(urlsplit(url).path, "/waxa/auth/pair")

            # The QR itself must decode to the generated URL.
            import cv2
            import numpy as np

            matrix = waxa_security.render_qr_matrix(url).astype("uint8")
            decoded = ""
            for pad, scale in ((4, 10), (8, 12), (6, 16)):
                padded = np.pad(matrix, pad, constant_values=255)
                padded = cv2.resize(
                    padded, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST
                )
                decoded, _points, _ = cv2.QRCodeDetector().detectAndDecode(padded)
                if decoded == url:
                    break
            self.assertEqual(decoded, url)

            # Clear the creator's cookie and pair as a fresh phone browser.
            client.session.cookie_jar.clear()
            paired = await client.post(
                "/waxa/auth/pair",
                json={"token": token, "label": "手机测试"},
                headers=CSRF,
            )
            self.assertEqual(paired.status, 200)
            self.assertIn("HttpOnly", paired.headers.get("Set-Cookie", ""))
            self.assertEqual((await client.get("/waxa/projects/list")).status, 200)

            client.session.cookie_jar.clear()
            reused = await client.post(
                "/waxa/auth/pair",
                json={"token": token},
                headers=CSRF,
            )
            self.assertEqual(reused.status, 410)
            self.assertEqual((await reused.json())["error"], "qr_expired")

            # Expired pair links fail the same generic way.
            token2 = security.manager.create_pair_token()
            security.manager._state["pair_tokens"][waxa_security._token_hash(token2)]["expires_at"] = 0
            security.manager._save_locked()
            expired = await client.post(
                "/waxa/auth/pair",
                json={"token": token2},
                headers=CSRF,
            )
            self.assertEqual(expired.status, 410)

    def test_lan_ip_skips_proxy_fake_ip_and_pair_base_url_can_be_overridden(self) -> None:
        fake_infos = [
            (2, 1, 6, "", ("198.18.0.1", 0)),
            (2, 1, 6, "", ("192.168.7.155", 0)),
        ]
        request = types.SimpleNamespace(headers={"Host": "127.0.0.1:8199"}, secure=False)
        with mock.patch.object(waxa_security.socket, "getaddrinfo", return_value=fake_infos), mock.patch.object(
            waxa_security.socket, "socket", side_effect=OSError("no route")
        ):
            self.assertEqual(waxa_security._detect_lan_ip(), "192.168.7.155")
            with mock.patch.dict(os.environ, {"WAXA_PAIR_BASE_URL": ""}):
                self.assertEqual(
                    waxa_security.WaxaSecurity._pair_base_url(request),
                    "http://192.168.7.155:8199",
                )
        with mock.patch.dict(os.environ, {"WAXA_PAIR_BASE_URL": "https://waxa.tail1234.ts.net/"}):
            self.assertEqual(
                waxa_security.WaxaSecurity._pair_base_url(request),
                "https://waxa.tail1234.ts.net",
            )

    def test_sessions_last_30_days_and_active_use_extends_them(self) -> None:
        manager = waxa_security.AuthManager(lambda: self.auth_file)
        base = 1_800_000_000.0
        with mock.patch.object(waxa_security, "_now", return_value=base):
            token, session = manager.create_session("电脑")
        self.assertEqual(session["expires_at"] - base, waxa_security.SESSION_TTL_SECONDS)
        self.assertEqual(waxa_security.SESSION_TTL_SECONDS, 30 * 24 * 60 * 60)

        # Still valid shortly before the original expiry.  The 300s touch
        # throttle is bypassed by the time jump, so expiry slides forward.
        active = base + waxa_security.SESSION_TTL_SECONDS - 10
        with mock.patch.object(waxa_security, "_now", return_value=active):
            refreshed = manager.validate_session(token)
        self.assertIsNotNone(refreshed)
        with mock.patch.object(waxa_security, "_now", return_value=active + 100):
            still_valid = manager.validate_session(token)
        self.assertIsNotNone(still_valid)

        # Thirty days of inactivity expires the cookie even though the original
        # issue time plus 30 days has long passed.
        idle_end = active + waxa_security.SESSION_TTL_SECONDS + 1
        with mock.patch.object(waxa_security, "_now", return_value=idle_end):
            self.assertIsNone(manager.validate_session(token))

    async def test_code_regeneration_and_device_revocation(self) -> None:
        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            old_code = await self._login(client, app)
            created = await client.post("/waxa/auth/qr", json={}, headers=CSRF)
            token = parse_qs(urlsplit((await created.json())["url"]).query)["token"][0]
            client.session.cookie_jar.clear()
            await client.post("/waxa/auth/pair", json={"token": token}, headers=CSRF)
            sessions = await (await client.get("/waxa/auth/sessions")).json()
            self.assertEqual(len(sessions["sessions"]), 2)
            current = next(item for item in sessions["sessions"] if item["current"])
            other = next(item for item in sessions["sessions"] if not item["current"])
            revoked = await client.post(
                "/waxa/auth/sessions/revoke",
                json={"id": other["id"]},
                headers=CSRF,
            )
            self.assertEqual(revoked.status, 200)

            new_code = await client.post("/waxa/auth/code/regenerate", json={}, headers=CSRF)
            self.assertEqual(new_code.status, 200)
            self.assertNotEqual((await new_code.json())["code"], old_code)
            self.assertEqual((await client.get("/waxa/projects/list")).status, 200)

    async def test_upload_rejects_html_and_accepts_matching_png(self) -> None:
        proj = studio_db.create_project({"title": "安全上传测试"})
        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            await self._login(client, app)

            bad = FormData()
            bad.add_field("project", proj["id"])
            bad.add_field("type", "style")
            bad.add_field("name", "bad")
            bad.add_field(
                "file",
                "<html><script>alert(1)</script></html>".encode(),
                filename="bad.html",
                content_type="text/html",
            )
            response = await client.post(
                "/waxa/projects/upload_studio_asset",
                data=bad,
                headers=CSRF,
            )
            self.assertEqual(response.status, 415)
            self.assertEqual((await response.json())["error"], "unsupported_file_type")
            found_html = [
                os.path.join(directory, name)
                for directory, _dirs, files in os.walk(self.out_dir)
                for name in files
                if name.lower().endswith((".html", ".svg"))
            ]
            self.assertEqual(found_html, [])

            good = FormData()
            good.add_field("project", proj["id"])
            good.add_field("type", "style")
            good.add_field("name", "ok")
            good.add_field(
                "file",
                b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
                filename="ok.png",
                content_type="image/png",
            )
            ok = await client.post(
                "/waxa/projects/upload_studio_asset",
                data=good,
                headers=CSRF,
            )
            self.assertEqual(ok.status, 200, await ok.text())
            payload = await ok.json()
            self.assertEqual(payload["media_kind"], "image")
            self.assertEqual(payload["size"], 72)
            self.assertEqual(payload["item"]["type"], "style_ref")
            self.assertEqual(payload["item"]["type_label"], "风格参考")
            png_files = [
                name
                for _directory, _dirs, files in os.walk(self.out_dir)
                for name in files
                if name == "ok.png"
            ]
            self.assertEqual(png_files, ["ok.png"])
            leftovers = [
                name
                for _directory, _dirs, files in os.walk(self.out_dir)
                for name in files
                if name.endswith(".part")
            ]
            self.assertEqual(leftovers, [])

    async def test_ai_piclist_and_civitai_credentials_stay_bound_to_their_target(self) -> None:
        # AI settings API helper.
        first = ai_client.save_settings(
            {
                "provider": "custom",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-test-original-123456",
                "model": "m",
            }
        )
        self.assertTrue(first["has_key"])
        with self.assertRaises(ValueError):
            ai_client.save_settings({"base_url": "https://attacker.example/v1"})
        # A path change on the same origin does not move the credential.
        same_host = ai_client.save_settings({"base_url": "https://api.example.com/v2"})
        self.assertTrue(same_host["has_key"])
        changed = ai_client.save_settings(
            {"base_url": "https://new.example.com/v1", "api_key": "sk-test-new-987654"}
        )
        self.assertTrue(changed["has_key"])
        self.assertFalse(changed["credential_rebind_required"])

        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            await self._login(client, app)
            saved = await client.post(
                "/waxa/publish/settings",
                json={
                    "piclist": {
                        "enabled": True,
                        "url": "http://127.0.0.1:36677",
                        "key": "piclist-secret",
                    }
                },
                headers=CSRF,
            )
            self.assertEqual(saved.status, 200, await saved.text())
            self.assertNotIn("key_origin", await saved.json())

            rebound = await client.post(
                "/waxa/publish/settings",
                json={"piclist": {"url": "http://127.0.0.1:39999"}},
                headers=CSRF,
            )
            self.assertEqual(rebound.status, 400)
            self.assertEqual((await rebound.json())["error"], "credential_rebind_required")
            self.assertEqual(
                publish_targets._read_settings()["piclist"]["key"],
                "piclist-secret",
            )

            same_origin = await client.post(
                "/waxa/publish/settings",
                json={"piclist": {"url": "http://127.0.0.1:36677/api"}},
                headers=CSRF,
            )
            self.assertEqual(same_origin.status, 200)

            civ = await client.post(
                "/waxa/civitai/settings",
                json={"api_key": "civitai-secret", "mcp_url": "https://mcp.civitai.com/mcp"},
                headers=CSRF,
            )
            self.assertEqual(civ.status, 200, await civ.text())
            civ_rebind = await client.post(
                "/waxa/civitai/settings",
                json={"mcp_url": "http://127.0.0.1:43210/mcp"},
                headers=CSRF,
            )
            self.assertEqual(civ_rebind.status, 400)
            self.assertEqual((await civ_rebind.json())["code"], "credential_rebind_required")
            civ_proxy = await client.post(
                "/waxa/civitai/settings",
                json={"proxy": "http://127.0.0.1:7890"},
                headers=CSRF,
            )
            self.assertEqual(civ_proxy.status, 400)
            self.assertEqual((await civ_proxy.json())["code"], "credential_rebind_required")

    def test_known_xss_sink_and_protocol_check_are_gone(self) -> None:
        shell = (PACK_DIR / "web" / "waxa_shell_v080.js").read_text(encoding="utf-8")
        project = "\n".join(
            [
                (PACK_DIR / "web" / "waxa_project_v070.js").read_text(encoding="utf-8"),
                *(p.read_text(encoding="utf-8") for p in sorted((PACK_DIR / "web" / "waxa").glob("*.js"))),
            ]
        )
        auth_js = (PACK_DIR / "web" / "waxa_auth_v081.js").read_text(encoding="utf-8")
        self.assertNotIn('modelSelect.innerHTML = `<option value="${cur}">${cur}</option>`', shell)
        self.assertIn("currentOption.textContent = cur", shell)
        self.assertIn("safeExternalHttpUrl(pub.url)", project)
        self.assertIn('openLink.rel = "noopener noreferrer"', project)
        self.assertIn('["security", "访问安全"]', project)
        self.assertIn('phoneAccessButton("手机访问")', project)
        self.assertIn("openPhoneAccessDialog", project)
        self.assertIn("/waxa/settings?tab=security", project)
        self.assertNotIn("accessSecurityLink", project)
        self.assertIn("mountSecurityPanel", project)
        self.assertIn('"waxa-settings-card"', auth_js)
        self.assertNotIn("waxa_auth_v081.css", auth_js)

    async def test_comfyui_route_table_gets_the_same_middleware(self) -> None:
        from aiohttp import web

        async def marker(_request):
            return web.json_response({"ok": True})

        routes = web.RouteTableDef()
        routes.get("/waxa/projects/list")(marker)
        routes.get("/api/waxa/projects/list")(marker)

        class FakePromptServer:
            instance = None

        fake_server = types.ModuleType("server")
        fake_server.PromptServer = FakePromptServer
        FakePromptServer.instance = types.SimpleNamespace(
            app=web.Application(),
            routes=routes,
        )
        with mock.patch.dict(sys.modules, {"server": fake_server}), mock.patch.dict(
            os.environ, {"WAXA_DISABLE_ROUTES": "0"}
        ):
            installed = waxa_security.install_comfyui_security()
        self.assertIsNotNone(installed)
        app = FakePromptServer.instance.app
        app.add_routes(routes)
        async with TestClient(TestServer(app)) as client:
            denied = await client.get("/waxa/projects/list")
            self.assertEqual(denied.status, 401)
            denied_api = await client.get("/api/waxa/projects/list")
            self.assertEqual(denied_api.status, 401)
            login = await self._login(client, app)
            self.assertEqual(login, app[waxa_security.STATE_KEY].manager.code)
            allowed = await client.get("/waxa/projects/list")
            self.assertEqual(allowed.status, 200)
            self.assertEqual((await allowed.json())["ok"], True)
            allowed_api = await client.get("/api/waxa/projects/list")
            self.assertEqual(allowed_api.status, 200)


class LocalAccessTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="waxa-local-")
        self.addCleanup(self._tmp.cleanup)
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.db_file = os.path.join(self._tmp.name, "waxa_studio.db")
        self.out_dir = os.path.join(self._tmp.name, "output")
        self.user_dir = os.path.join(self._tmp.name, "user")
        self.auth_file = os.path.join(self.user_dir, "waxa_studio_auth.json")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        for key in _ENV_KEYS:
            if key != "WAXA_DISABLE_ROUTES":
                os.environ.pop(key, None)
        os.environ["WAXA_STUDIO_DB"] = self.db_file
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_AUTH_STATE"] = self.auth_file
        os.environ["WAXA_DISABLE_ROUTES"] = "1"
        studio_db._INITIALIZED_PATH = None

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    async def test_local_machine_needs_no_code_and_security_controls_work(self) -> None:
        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            home = await client.get(
                "/waxa",
                headers={"Accept": "text/html"},
                allow_redirects=False,
            )
            self.assertEqual(home.status, 200)
            self.assertEqual((await client.get("/waxa/projects/list")).status, 200)
            self.assertEqual((await client.get("/waxa/auth/code")).status, 200)

            login_page = await client.get("/waxa/auth", allow_redirects=False)
            self.assertEqual(login_page.status, 302)
            self.assertEqual(login_page.headers["Location"], "/waxa")

            status = await (await client.get("/waxa/auth/status")).json()
            self.assertTrue(status["authenticated"])
            self.assertTrue(status["local"])
            sessions = await (await client.get("/waxa/auth/sessions")).json()
            self.assertTrue(sessions["local"])

            qr = await client.post("/waxa/auth/qr", json={}, headers=CSRF)
            self.assertEqual(qr.status, 200)
            self.assertIn("/waxa/auth/pair?token=", (await qr.json())["url"])

            security_page = await client.get(
                "/waxa/security",
                headers={"Accept": "text/html"},
                allow_redirects=False,
            )
            self.assertEqual(security_page.status, 302)
            self.assertEqual(security_page.headers["Location"], "/waxa/settings?tab=security")

            port = client.make_url("/").port
            localhost = await client.get(
                "/waxa/projects/list",
                headers={"Host": f"localhost:{port}"},
            )
            self.assertEqual(localhost.status, 200)

    async def test_forwarded_header_or_env_switch_disables_local_bypass(self) -> None:
        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            proxied = await client.get(
                "/waxa",
                headers={"Accept": "text/html", "X-Forwarded-For": "203.0.113.9"},
                allow_redirects=False,
            )
            self.assertEqual(proxied.status, 302)
            self.assertTrue(proxied.headers["Location"].startswith("/waxa/auth?next="))
            denied = await client.get(
                "/waxa/projects/list",
                headers={"X-Forwarded-For": "203.0.113.9"},
            )
            self.assertEqual(denied.status, 401)

            with mock.patch.dict(os.environ, {"WAXA_LOCAL_BYPASS": "0"}):
                off = await client.get("/waxa/projects/list")
                self.assertEqual(off.status, 401)
                login_page = await client.get("/waxa/auth", allow_redirects=False)
                self.assertEqual(login_page.status, 200)

    def test_local_machine_lan_address_is_local_but_phone_address_is_not(self) -> None:
        own_ip = "192.168.7.155"
        machine = types.SimpleNamespace(headers={"Host": f"{own_ip}:8188"}, remote=own_ip)
        phone = types.SimpleNamespace(headers={"Host": f"{own_ip}:8188"}, remote="192.168.7.200")
        proxied_host = types.SimpleNamespace(
            headers={"Host": "waxa.tail1234.ts.net"},
            remote=own_ip,
        )
        with mock.patch.object(waxa_security, "_local_machine_ips", return_value=frozenset({own_ip})):
            self.assertTrue(waxa_security.WaxaSecurity._is_local_request(machine))
            self.assertFalse(waxa_security.WaxaSecurity._is_local_request(phone))
            self.assertFalse(waxa_security.WaxaSecurity._is_local_request(proxied_host))


if __name__ == "__main__":
    unittest.main(verbosity=2)
