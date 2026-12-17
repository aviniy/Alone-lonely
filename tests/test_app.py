import json
import secrets
import unittest
from unittest.mock import Mock, patch

from werkzeug.datastructures import Authorization

import app


TURN = "/api/turn"
WEB = {"X-Alone-Client": "web"}
ENDPOINT = "https://gateway.invalid/chat/completions"


def user(content):
    return {"speaker": "user", "content": content}


def answer(agent="gpt", content="반가워!"):
    return {"speaker": "ai", "agent_id": agent, "content": content}


def turn(client, messages, **options):
    # Browser JSON keeps Korean text as UTF-8, including near the body size limit.
    body = json.dumps({"messages": messages, **options}, ensure_ascii=False).encode()
    return client.post(TURN, data=body, content_type="application/json", headers=WEB)


def upstream(text, finish_reason=None):
    response = Mock(status_code=200)
    choice = {"message": {"content": text}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    response.json.return_value = {"choices": [choice]}
    return response


class AppTestCase(unittest.TestCase):
    def setUp(self):
        # The in-process Flask client is separate from the outbound HTTP client.
        session = patch.object(app.requests, "Session", autospec=True)
        self.session = session.start()
        self.addCleanup(session.stop)
        self.http = self.session.return_value.__enter__.return_value
        self.http.post.side_effect = AssertionError("Unexpected gateway request")

    def assert_error(self, response, status):
        self.assertEqual(response.status_code, status)
        self.assertTrue(response.is_json)
        self.assertTrue(response.json["error"])
        self.assertNotIn("message", response.json)
        self.assertTrue(response.cache_control.no_store)


class PublicAppTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.client = app.app.test_client()
        self.addCleanup(self.session.assert_not_called)

    def test_public_mode_needs_no_configuration_or_login(self):
        with (patch.object(app, "dotenv_values") as config,
              patch.object(app, "getpass") as prompt,
              patch.object(app, "Gateway") as gateway):
            client = app.create_app().test_client()
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'data-mode="demo"', page.data)
            self.assertTrue(page.cache_control.no_store)
            self.assertNotIn("WWW-Authenticate", page.headers)
            self.assertEqual(page.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")
            self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
            self.assertEqual(turn(client, [user("안녕")]).status_code, 200)
            config.assert_not_called()
            prompt.assert_not_called()
            gateway.assert_not_called()

    def test_demo_stops_and_does_not_store_history(self):
        messages = [user("오늘 저녁 뭐 먹을까?")]
        for _ in range(3):
            response = turn(self.client, messages)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json["done"])
            self.assertNotIn("Set-Cookie", response.headers)
            self.assertNotIn("messages", response.json)
            messages.append(response.json["message"])
        self.assertEqual(turn(self.client, messages).json, {"done": True, "reason": "finished"})
        self.assertEqual(turn(self.client, messages[:1]).json["message"], messages[1])
        other = app.app.test_client()
        self.assertEqual(other.get("/api/history").status_code, 404)
        self.assertEqual(turn(other, [user("@제미니 안녕")]).json["message"]["agent_id"], "gemini")

    def test_requires_json_and_web_client_header(self):
        body = {"messages": [user("안녕")]}
        self.assert_error(self.client.post(TURN, json=body), 400)
        self.assert_error(self.client.post(TURN, data="hello", headers=WEB), 400)
        self.assert_error(self.client.post(TURN, data="{", content_type="application/json", headers=WEB), 400)
        self.assert_error(self.client.get(TURN), 405)
        limit = app.app.config["MAX_CONTENT_LENGTH"]
        self.assert_error(turn(self.client, [user("a" * (limit + 1))]), 413)

    def test_rejects_invalid_messages_and_speaker_choices(self):
        valid = user("안녕")
        invalid = [
            [], {}, {"messages": "hello"}, {"messages": []},
            {"messages": [valid], "forced_agent": "unknown"},
            {"messages": [valid], "forced_agent": []},
        ]
        for messages in (
            [None], [{}], [answer()], [user("  ")], [user(7)],
            [{"speaker": "unknown", "content": "안녕"}],
            [valid, answer(None)], [valid, answer("unknown")], [valid, answer([])],
            [user("가" * (app.MAX_TEXT + 1))],
            [valid, answer(content="나" * (app.MAX_REPLY + 1))],
            [valid] * (app.WINDOW + 1),
        ):
            invalid.append({"messages": messages})
        for index, data in enumerate(invalid):
            with self.subTest(case=index):
                self.assert_error(self.client.post(TURN, json=data, headers=WEB), 400)

    def test_accepts_exact_window_and_text_limits(self):
        messages = [answer()] * (app.WINDOW - 2)
        messages.extend([answer(content="🌙" * 32768), user("나" * 8000)])
        self.assertEqual(turn(self.client, messages).status_code, 200)
        self.assert_error(turn(self.client, [user("나" * 8001)]), 400)
        self.assert_error(turn(self.client, [answer(content="🌙" * 32769), user("질문")]), 400)

    def test_utf8_body_limit_still_applies_to_valid_messages(self):
        messages = [answer(content="🌙" * 32768)] * 2 + [user("질문")]
        self.assertEqual(app.app.config["MAX_CONTENT_LENGTH"], 256 * 1024)
        self.assert_error(turn(self.client, messages), 413)


class OwnerAppTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.key = secrets.token_hex(16)
        self.password = secrets.token_hex(16)
        self.gateway = app.Gateway(ENDPOINT, self.key)
        self.application = app.create_app(self.gateway, self.password, max_turns=2)
        self.client = self.owner_client()

    def owner_client(self):
        client = self.application.test_client()
        auth = Authorization("basic", {"username": "owner", "password": self.password})
        client.environ_base["HTTP_AUTHORIZATION"] = auth.to_header()
        return client

    def test_owner_requires_a_password_and_https_gateway(self):
        for password in (None, "", "short"):
            with self.assertRaises(ValueError):
                app.create_app(self.gateway, password)
        with self.assertRaises(ValueError):
            app.Gateway("http://gateway.invalid/chat", self.key)
        with self.assertRaises(ValueError):
            app.Gateway(ENDPOINT, "")

    def test_owner_setup_rejects_redirected_input(self):
        with patch.object(app.sys.stdin, "isatty", return_value=False), patch.object(app, "getpass") as prompt:
            with self.assertRaises(SystemExit):
                app.owner_app()
            prompt.assert_not_called()

    @patch.object(app.sys.stdin, "isatty", return_value=True)
    def test_owner_setup_uses_separate_inputs_and_ignores_sample_key(self, isatty):
        sample = {"API_BASE_URL": "https://gateway.invalid", "API_KEY": secrets.token_hex(16)}
        with (patch.object(app, "os") as environment,
              patch.object(app, "dotenv_values", return_value=sample),
              patch.object(app, "getpass") as prompt,
              patch("builtins.print")):
            environment.getenv.side_effect = {}.get
            prompt.side_effect = [self.key, self.key]
            with self.assertRaises(SystemExit):
                app.owner_app()
            prompt.side_effect = [self.key, self.password]
            self.application = app.owner_app()

        self.http.post.side_effect = [upstream("안녕!")]
        response = turn(self.owner_client(), [user("안녕")], forced_agent="claude")
        self.assertEqual(response.status_code, 200)
        headers = self.http.post.call_args.kwargs["headers"]
        self.assertTrue(headers["Authorization"] == f"Bearer {self.key}")

    def test_owner_login_applies_to_page_assets_and_api(self):
        guest = self.application.test_client()
        for response in (
            guest.get("/"), guest.get("/static/style.css"),
            guest.get("/", auth=("owner", "incorrect")),
            guest.get("/", auth=("other", self.password)),
            turn(guest, [user("안녕")]),
        ):
            self.assertEqual(response.status_code, 401)
            self.assertTrue(response.headers["WWW-Authenticate"].startswith("Basic "))
            self.assertTrue(response.cache_control.no_store)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'data-mode="owner"', page.data)
        self.assertIn(b'data-limit="2"', page.data)
        self.assertFalse(self.key.encode() in page.data or self.password.encode() in page.data)
        self.assert_error(turn(self.client, []), 400)
        self.session.assert_not_called()

    def test_mentioned_speaker_starts_rotation_and_forcing_is_only_for_opening(self):
        self.application = app.create_app(self.gateway, self.password)
        client = self.owner_client()
        self.http.post.side_effect = [upstream("  안녕!  "), upstream("나도!"), upstream("반가워!")]
        messages = [user("  @Haiku 안녕, 루나도!  ")]
        first = turn(client, messages)
        self.assertEqual(first.json, {"done": False, "message": answer("claude", "안녕!")})
        self.assertEqual(self.http.post.call_count, 1)
        call = self.http.post.call_args
        self.assertEqual(call.args, (ENDPOINT,))
        self.assertFalse(self.http.trust_env)
        self.assertIs(call.kwargs["allow_redirects"], False)
        self.assertTrue(call.kwargs["headers"]["Authorization"] == f"Bearer {self.key}")
        self.assertEqual(call.kwargs["json"]["model"], app.BY_ID["claude"]["model"])
        messages.append(first.json["message"])
        second = turn(client, messages, forced_agent="gpt")
        self.assertEqual(second.json["message"], answer("gemini", "나도!"))
        self.assertEqual(self.http.post.call_count, 2)
        self.assertEqual(self.http.post.call_args.kwargs["json"]["model"], app.BY_ID["gemini"]["model"])
        sent = self.http.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(sent[1:], [
            {"role": "user", "content": "[나] @Haiku 안녕, 루나도!"},
            {"role": "user", "content": "[하이쿠] 안녕!"},
        ])
        messages.append(second.json["message"])
        third = turn(client, messages)
        self.assertEqual(third.json["message"], answer("gpt", "반가워!"))
        self.assertEqual(self.http.post.call_args.kwargs["json"]["model"], app.BY_ID["gpt"]["model"])
        messages.append(third.json["message"])
        self.assertTrue(turn(client, messages).json["done"])
        self.assertEqual(self.http.post.call_count, 3)

    def test_turn_budget_stops_before_gateway_and_resets_on_new_user_message(self):
        messages = [user("안녕"), answer(), answer("claude")]
        self.assertEqual(turn(self.client, messages).json, {"done": True, "reason": "limit"})
        self.session.assert_not_called()
        self.http.post.side_effect = [upstream("다시 시작!")]
        response = turn(self.client, [*messages, user("다시")], forced_agent="gemini")
        self.assertEqual(response.json["message"], answer("gemini", "다시 시작!"))
        self.assertEqual(self.http.post.call_count, 1)

    def test_each_speaker_answers_directly_once_and_stop_is_plain_text(self):
        self.application = app.create_app(self.gateway, self.password, max_turns=8)
        client = self.owner_client()
        replies = [("gpt", "STOP"), ("claude", "잠깐 멈출까?"), ("gemini", "다시 출발!")]
        self.http.post.side_effect = [upstream(text) for _, text in replies]
        messages = [user("안녕")]
        for count, (speaker, text) in enumerate(replies, 1):
            result = turn(client, messages)
            self.assertEqual(result.json, {"done": False, "message": answer(speaker, text)})
            self.assertEqual(self.http.post.call_count, count)
            payload = self.http.post.call_args.kwargs["json"]
            self.assertEqual(payload["model"], app.BY_ID[speaker]["model"])
            self.assertEqual(payload["max_tokens"], 4096)
            self.assertNotIn("temperature", payload)
            messages.append(result.json["message"])
        self.assertTrue(turn(client, messages).json["done"])
        self.assertEqual(self.http.post.call_count, 3)

    def test_generated_text_has_no_history_cutoff_or_extra_request(self):
        text = "긴 답변\n" * 7000 + "마지막 문장."
        self.http.post.side_effect = [upstream(text, "stop")]
        response = turn(self.client, [user("자세히 설명해 줘")])
        self.assertEqual(response.json, {"done": False, "message": answer(content=text)})
        self.http.post.assert_called_once()

    def test_only_upstream_length_limits_mark_nonempty_replies(self):
        for reason in ("length", "max_tokens", "stop", "content_filter", None):
            with self.subTest(reason=reason):
                self.http.post.reset_mock()
                self.http.post.side_effect = [upstream("작성 중", reason)]
                response = turn(self.client, [user("글을 써 줘")])
                expected = answer(content="작성 중")
                if reason in ("length", "max_tokens"):
                    expected["truncated"] = True
                self.assertEqual(response.json, {"done": False, "message": expected})
                self.http.post.assert_called_once()

    def test_partial_debate_waits_for_manual_continuation_and_keeps_code_whitespace(self):
        self.gateway.catalog.get = Mock(return_value=app.AGENTS)
        options = {"participants": ["gpt", "claude"], "style": "debate"}
        start = "@하이쿠 이 방법은 어때?\n```python\n" + "print(1)\n" * 300 + "if True:\n    "
        suffix = "print('완료')\n```"
        self.http.post.side_effect = [upstream(start, "length"), upstream(suffix, "stop")]
        messages = [user("코드를 보여 줘")]
        first = turn(self.client, messages, **options).json
        self.assertEqual(first, {"done": False, "next_agent": None,
                                 "message": {**answer(content=start), "truncated": True}})
        self.http.post.assert_called_once()
        messages.append(first["message"])
        second = turn(self.client, messages, continue_reply=True, next_agent="claude", **options).json
        self.assertEqual(second, {"done": False, "next_agent": None, "message": answer(content=suffix)})
        self.assertEqual(self.http.post.call_count, 2)
        sent = self.http.post.call_args.kwargs["json"]
        self.assertEqual(sent["model"], app.BY_ID["gpt"]["model"])
        self.assertEqual(sent["messages"][-1]["content"], "[루나] " + start)

    def test_history_is_scoped_to_the_request(self):
        self.http.post.side_effect = [upstream("첫 답"), upstream("새 답"), upstream("새 답")]
        first = turn(self.client, [user("첫 대화")], forced_agent="gpt")
        self.assertNotIn("Set-Cookie", first.headers)
        for client in (self.owner_client(), self.client):
            response = turn(client, [user("새 대화")], forced_agent="claude")
            self.assertEqual(response.json, {"done": False, "message": answer("claude", "새 답")})
            sent = self.http.post.call_args.kwargs["json"]["messages"]
            self.assertEqual(sent[1:], [{"role": "user", "content": "[나] 새 대화"}])

    def test_busy_gateway_returns_retryable_error_without_sending(self):
        with patch.object(app, "threading") as workers:
            workers.BoundedSemaphore.return_value.acquire.return_value = False
            self.application = app.create_app(self.gateway, self.password)
        self.assert_error(turn(self.owner_client(), [user("안녕")]), 429)
        self.session.assert_not_called()

    def test_upstream_status_errors_identify_the_speaker_without_echoing_details(self):
        cases = [(401, "gpt", "인증|키"), (402, "claude", "크레딧|잔액"), (429, "gemini", "한도|잠시")]
        for code, speaker, guidance in cases:
            with self.subTest(code=code):
                error = Mock(status_code=code, text=self.key)
                error.json.return_value = {"error": {"message": self.key}}
                self.http.post.side_effect = [error]
                response = turn(self.client, [user("안녕")], forced_agent=speaker)
                self.assert_error(response, 502)
                self.assertFalse(self.key in response.get_data(as_text=True))
                self.assertIn(str(code), response.json["error"])
                self.assertIn(app.BY_ID[speaker]["name"], response.json["error"])
                self.assertRegex(response.json["error"], guidance)
        self.assertEqual(self.http.post.call_count, 3)

    def test_empty_length_response_explains_limit_without_repeating_body_or_retrying(self):
        for reason in ("length", "max_tokens"):
            with self.subTest(reason=reason):
                self.http.post.reset_mock()
                empty = upstream("", reason)
                empty.text = self.key
                self.http.post.side_effect = [empty]
                response = turn(self.client, [user("안녕")])
                self.assert_error(response, 502)
                self.assertFalse(self.key in response.get_data(as_text=True))
                self.assertIn(app.BY_ID["gpt"]["name"], response.json["error"])
                self.assertRegex(response.json["error"], "길이|한도|토큰")
                self.http.post.assert_called_once()

    def test_gateway_failures_are_safe_and_release_capacity(self):
        malformed = Mock(status_code=200)
        malformed.json.return_value = {"choices": []}
        failures = [
            app.requests.Timeout(self.key), Mock(status_code=503, text=self.key),
            malformed, upstream(None), upstream("  "),
        ]
        self.http.post.side_effect = [*failures, upstream("복구 완료")]
        for index in range(len(failures)):
            with self.subTest(case=index):
                response = turn(self.client, [user("안녕")], forced_agent="gpt")
                self.assert_error(response, 502)
                self.assertFalse(self.key in response.get_data(as_text=True))
        final = turn(self.client, [user("안녕")], forced_agent="gpt")
        self.assertEqual(final.json["message"], answer("gpt", "복구 완료"))
