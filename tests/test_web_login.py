"""In-process tests for the browser login and the offline demo boundary."""
import hashlib
from http.cookies import SimpleCookie
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch

import app
import web_login


ORIGIN = "https://test.invalid"
WEB = {"Origin": ORIGIN, "X-Alone-Client": "web"}
TURN = {"messages": [{"speaker": "user", "content": "안녕"}], "forced_agent": "claude"}


def fast_derive(password, salt):
    return hashlib.sha256(salt + password.encode()).digest()


class WebLoginTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.vault = Path(directory.name) / "owner.vault"
        self.password = secrets.token_hex(16)
        self.key = secrets.token_hex(32)
        self.gateway = Mock()
        self.gateway.reply.return_value = ("claude", "개인 모드 테스트 응답")
        block = patch.object(app.requests, "Session", side_effect=AssertionError("Unexpected HTTP call"))
        block.start()
        self.addCleanup(block.stop)

    def make_client(self, *, registered=True, real_kdf=False):
        if not real_kdf:
            kdf = patch.object(web_login, "derive", fast_derive)
            kdf.start()
            self.addCleanup(kdf.stop)
        if registered:
            web_login.register(self.vault, self.password, self.key)

        def factory(key):
            self.assertTrue(secrets.compare_digest(key, self.key))
            return self.gateway

        web = web_login.WebLogin(self.vault, ORIGIN, factory)
        self.site = app.create_app(web=web)
        self.site.testing = True
        self.client = self.site.test_client()

    def post(self, path, payload, *, headers=WEB, client=None, address="192.0.2.1"):
        response = (client or self.client).post(
            path, base_url=ORIGIN, json=payload, headers=headers,
            environ_overrides={"REMOTE_ADDR": address},
        )
        self.assertFalse(any(value.encode() in response.data for value in (self.password, self.key)))
        return response

    def login(self, **options):
        return self.post("/api/login", {"password": self.password}, **options)

    def turn(self, mode, **options):
        return self.post("/api/turn", TURN, headers={**WEB, "X-Alone-Mode": mode}, **options)

    def history(self, client=None):
        response = (client or self.client).get("/api/session", base_url=ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.cache_control.no_store)
        value = response.json["history_id"]
        self.assertIsInstance(value, str)
        return value

    def assert_page(self, mode):
        page = self.client.get("/", base_url=ORIGIN)
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.cache_control.no_store)
        self.assertTrue(f'data-mode="{mode}"'.encode() in page.data)
        self.assertFalse(any(value.encode() in page.data for value in (self.password, self.key)))

    def test_model_picker_and_debate_follow_the_current_login(self):
        self.make_client()
        self.gateway.models.return_value = (app.AGENTS, "")
        self.gateway.complete.return_value = "첫 의견이야. [[next:2]]"
        path = "/api/models"
        self.assertEqual(self.client.get(path, base_url=ORIGIN).status_code, 401)
        self.gateway.models.assert_not_called()
        self.assertEqual(self.login().status_code, 200)
        catalog = self.client.get(path, base_url=ORIGIN)
        self.assertEqual(catalog.status_code, 200)
        self.assertTrue(catalog.cache_control.no_store)
        self.assertEqual([a["id"] for a in catalog.json["models"]], ["gpt", "claude", "gemini"])
        headers = {**WEB, "X-Alone-Mode": "owner", "X-Alone-History": self.history()}
        debate = {**TURN, "participants": ["claude", "gemini"], "style": "debate"}
        response = self.post("/api/turn", debate, headers=headers)
        self.assertEqual(response.json["next_agent"], "gemini")
        self.assertEqual(self.post("/api/logout", {}).status_code, 200)
        self.assertEqual(self.client.get(path, base_url=ORIGIN).status_code, 401)
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.post("/api/turn", debate, headers=headers).status_code, 409)
        self.gateway.complete.assert_called_once()

    def test_real_vault_round_trip(self):
        self.make_client(real_kdf=True)
        stored = self.vault.read_bytes()
        self.assertTrue(stored)
        self.assertFalse(any(value.encode() in stored for value in (self.password, self.key)))
        self.assertEqual(self.login().status_code, 200)
        response = self.turn("owner")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["message"]["content"], self.gateway.reply.return_value[1])
        self.gateway.reply.assert_called_once_with(TURN["messages"], "claude")

    @patch.object(web_login, "derive", fast_derive)
    def test_web_gateway_only_receives_the_unlocked_key(self):
        web_login.register(self.vault, self.password, self.key)
        with patch.object(app, "gateway_url", return_value=ORIGIN + "/gateway"), \
                patch.object(app, "Gateway") as gateway:
            self.client = app.create_web_app(self.vault, ORIGIN).test_client()
            self.assertEqual(self.turn("demo").status_code, 200)
            gateway.assert_not_called()
            self.assertEqual(self.login().status_code, 200)
            self.assertTrue(gateway.call_args.args == (ORIGIN + "/gateway", self.key))
            gateway.return_value.reply.return_value = ("gpt", "반가워!")
            self.assertEqual(self.turn("owner").json["message"]["agent_id"], "gpt")
            self.assertEqual(self.post("/api/logout", {}).status_code, 200)
            self.assertEqual(self.turn("owner").status_code, 401)

    def test_altered_vault_is_rejected(self):
        self.make_client()
        content = bytearray(self.vault.read_bytes())
        content[-1] ^= 1
        self.vault.write_bytes(content)
        self.assertEqual(self.login().status_code, 401)
        self.assertFalse(self.history())
        self.gateway.reply.assert_not_called()

    def test_session_cookie_logout_and_revocation(self):
        self.make_client()
        self.assert_page("demo")
        self.assertFalse(self.history())
        self.assertEqual(self.turn("owner").status_code, 401)
        response = self.login()
        self.assertEqual(response.status_code, 200)
        cookie = SimpleCookie(response.headers["Set-Cookie"])["__Host-alone"]
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        self.assertEqual(cookie["samesite"].lower(), "strict")
        self.assertEqual(cookie["path"], "/")
        self.assertFalse(cookie["domain"])
        self.assert_page("owner")
        history = self.history()
        self.assertTrue(history and history == self.history())
        self.assertFalse(cookie.value in history)
        other = self.site.test_client()
        self.assertFalse(self.history(other))
        self.assertEqual(self.turn("owner", client=other).status_code, 401)
        self.assertEqual(self.post("/api/logout", {}).status_code, 200)
        self.assert_page("demo")
        self.assertFalse(self.history())
        # A stale test cookie must also fail after the server invalidates the session.
        other.set_cookie(cookie.key, cookie.value, domain="test.invalid", secure=True)
        self.assertEqual(self.turn("owner", client=other).status_code, 401)
        self.gateway.reply.assert_not_called()
        self.assertEqual(self.login().status_code, 200)
        self.assertTrue(self.history() != history)

    def test_demo_never_uses_logged_in_gateway_and_mode_is_explicit(self):
        self.make_client()
        self.assertEqual(self.login().status_code, 200)
        demo = self.turn("demo")
        self.assertEqual(demo.status_code, 200)
        self.assertIn("message", demo.json)
        self.assertIn(self.post("/api/turn", TURN).status_code, (400, 403))
        self.assertIn(self.turn("other").status_code, (400, 403))
        self.gateway.reply.assert_not_called()

    def test_session_polling_does_not_extend_idle_expiry(self):
        self.make_client()
        with patch.object(web_login.time, "monotonic", return_value=1000) as clock:
            self.assertEqual(self.login().status_code, 200)
            history = self.history()
            clock.return_value += web_login.IDLE - 1
            self.assertTrue(history and history == self.history())
            clock.return_value += 1
            self.assertFalse(self.history())
            self.assert_page("demo")
            self.assertEqual(self.turn("owner").status_code, 401)
        self.gateway.reply.assert_not_called()

    def test_active_turns_extend_idle_but_not_absolute_lifetime(self):
        self.make_client()
        start = 1000
        with patch.object(web_login.time, "monotonic", return_value=start) as clock:
            self.assertEqual(self.login().status_code, 200)
            interval = web_login.IDLE // 2
            for elapsed in range(interval, web_login.LIFETIME, interval):
                clock.return_value = start + elapsed
                self.assertEqual(self.turn("owner").status_code, 200)
            clock.return_value = start + web_login.LIFETIME - 1
            self.assertEqual(self.turn("owner").status_code, 200)
            self.gateway.reply.reset_mock()
            clock.return_value += 1
            self.assertEqual(self.turn("owner").status_code, 401)
            self.assertFalse(self.history())
            self.gateway.reply.assert_not_called()

    def test_password_rotation_ends_existing_sessions(self):
        self.make_client()
        second = self.site.test_client()
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.login(client=second).status_code, 200)
        self.assertTrue(self.history() and self.history(second))
        new_password = secrets.token_hex(16)
        web_login.register(self.vault, new_password, self.key)
        for client in (self.client, second):
            self.assertEqual(self.turn("owner", client=client).status_code, 401)
            self.assertFalse(self.history(client))
        self.gateway.reply.assert_not_called()
        self.assertEqual(self.login().status_code, 401)
        self.password = new_password
        self.assertEqual(self.login().status_code, 200)
        self.assert_page("owner")

    def test_all_writes_require_trusted_origin_and_client_header(self):
        self.make_client()
        invalid = ({"Origin": ORIGIN}, {"X-Alone-Client": "web"},
                   {**WEB, "Origin": ORIGIN + ".other.invalid"})
        for headers in invalid:
            self.assertEqual(self.login(headers=headers).status_code, 403)
        self.assertFalse(self.history())
        self.assertEqual(self.login().status_code, 200)
        history = self.history()
        for headers in invalid:
            turn_headers = {**headers, "X-Alone-Mode": "owner"}
            self.assertEqual(self.post("/api/turn", TURN, headers=turn_headers).status_code, 403)
            self.assertEqual(self.post("/api/logout", {}, headers=headers).status_code, 403)
        self.assertTrue(history and history == self.history())
        self.gateway.reply.assert_not_called()

    def test_unregistered_vault_leaves_only_demo_available(self):
        self.make_client(registered=False)
        self.assert_page("demo")
        self.assertIn(self.login().status_code, (401, 403, 503))
        self.assertFalse(self.history())
        self.assertEqual(self.turn("owner").status_code, 401)
        self.assertEqual(self.turn("demo").status_code, 200)
        self.assertFalse(self.vault.exists())
        self.gateway.reply.assert_not_called()

    def test_five_failures_limit_only_that_client_address(self):
        self.make_client()
        wrong = {"password": secrets.token_hex(16)}
        for _ in range(5):
            self.assertEqual(self.post("/api/login", wrong).status_code, 401)
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(self.history())
        self.assertEqual(self.turn("owner").status_code, 401)
        self.assertEqual(self.login(address="192.0.2.2").status_code, 200)
        self.gateway.reply.assert_not_called()
