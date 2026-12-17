import secrets
from unittest.mock import Mock, patch

from werkzeug.datastructures import Authorization

import app
from tests.test_app import AppTestCase, ENDPOINT, WEB, answer, turn, user


class DiscussionTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.session.assert_not_called)
        self.gateway = app.Gateway(ENDPOINT, secrets.token_hex(16))
        extra = dict(app.AGENTS[0], id="orbit", model="orbit-test", name="오빗",
                     label="Orbit", avatar=None, provider="Test", aliases=("오빗",))
        self.models = [*app.AGENTS, extra]
        self.gateway.catalog.get = Mock(return_value=self.models)
        self.gateway.complete = Mock(return_value="다른 관점도 있어.")
        password = secrets.token_hex(16)
        self.site = app.create_app(self.gateway, password, max_turns=8)
        self.site.testing = True
        self.client = self.site.test_client()
        auth = Authorization("basic", {"username": "owner", "password": password})
        self.client.environ_base["HTTP_AUTHORIZATION"] = auth.to_header()

    def discuss(self, messages, participants, style="debate", **options):
        response = turn(self.client, messages, participants=participants, style=style, **options)
        self.assertEqual(response.status_code, 200)
        return response.json

    def test_catalog_is_private_and_exposes_only_display_fields(self):
        self.assertEqual(self.site.test_client().get("/api/models", headers=WEB).status_code, 401)
        self.assertEqual(app.app.test_client().get("/api/models", headers=WEB).status_code, 404)
        self.gateway.catalog.get.assert_not_called()
        response = self.client.get("/api/models", headers=WEB)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.cache_control.no_store)
        fields = {"id", "name", "label", "model", "provider", "avatar"}
        self.assertEqual(set(response.json), {"models", "warning"})
        self.assertEqual(response.json["warning"], "")
        expected = [{field: agent.get(field) for field in fields} for agent in self.models]
        self.assertCountEqual(response.json["models"], expected)
        self.gateway.complete.assert_not_called()

    def test_public_client_cannot_enable_gateway_with_turn_options(self):
        with patch.object(app, "Gateway") as factory:
            client = app.create_app().test_client()
            response = client.post("/api/turn", headers={**WEB, "X-Alone-Mode": "owner"}, json={
                "messages": [user("토론하자")], "participants": ["gpt", "orbit"], "style": "debate",
            })
            self.assertIn(response.status_code, (200, 400))
            factory.assert_not_called()

    def test_rejects_invalid_selection_before_completion(self):
        pair = ["gpt", "orbit"]
        cases = [
            ([], "chat", None), ("gpt", "chat", None), (["gpt"], "debate", None),
            (["gpt", "gpt"], "chat", None), (["gpt", []], "debate", None),
            (["gpt", "unknown"], "debate", None), (pair, "unknown", None),
            (pair, "debate", "claude"),
        ]
        for ids, style, forced in cases:
            with self.subTest(ids=ids, style=style, forced=forced):
                response = turn(self.client, [user("시작")], participants=ids, style=style, forced_agent=forced)
                self.assert_error(response, 400)
        self.gateway.complete.assert_not_called()

    def test_eight_known_participants_allowed_but_nine_rejected(self):
        for i in range(5):
            self.models.append(dict(self.models[3], id=f"guest{i}", model=f"guest-{i}", name=f"손님{i}"))
        ids = [agent["id"] for agent in self.models]
        for style in ("chat", "debate"):
            with self.subTest(style=style):
                messages = [user("시작")]
                self.assertFalse(self.discuss(messages, ids[:8], style)["done"])
                self.assert_error(turn(self.client, messages, participants=ids, style=style), 400)
        self.assertEqual(self.gateway.complete.call_count, 2)

    def test_chat_stops_after_each_selected_speaker_once_even_after_a_change(self):
        for ids in (["gpt"], ["orbit", "gemini", "gpt"]):
            with self.subTest(ids=ids):
                messages = [user("처음"), answer("claude"), user("새 주제")]
                self.gateway.complete.reset_mock()
                for _ in ids:
                    messages.append(self.discuss(messages, ids, "chat")["message"])
                self.assertCountEqual([m["agent_id"] for m in messages[3:]], ids)
                self.assertTrue(self.discuss(messages, ids, "chat")["done"])
                self.assertEqual(self.gateway.complete.call_count, len(ids))

    def test_continue_requires_private_chat_or_debate(self):
        messages = [user("질문"), answer()]
        options = {"participants": ["gpt"], "style": "chat", "continue_reply": True}
        self.assertEqual(turn(self.site.test_client(), messages, **options).status_code, 401)
        self.assert_error(turn(app.app.test_client(), messages, **options), 400)
        self.assert_error(turn(self.client, messages, continue_reply=True), 400)
        self.gateway.catalog.get.assert_not_called()
        self.gateway.complete.assert_not_called()

    def test_continue_requires_boolean_and_last_selected_speaker(self):
        messages = [user("질문"), answer()]
        options = {"participants": ["gpt", "orbit"], "style": "chat"}
        for invalid in ("true", 1, 0, [], {}, None):
            with self.subTest(invalid=invalid):
                self.assert_error(turn(self.client, messages, continue_reply=invalid, **options), 400)
        for history, forced in (([user("질문")], None), ([*messages, user("다른 질문")], None),
                                ([*messages, answer("claude")], None), (messages, "orbit")):
            with self.subTest(history=history, forced=forced):
                response = turn(self.client, history, continue_reply=True, forced_agent=forced, **options)
                self.assert_error(response, 400)
        self.gateway.catalog.get.assert_not_called()
        self.gateway.complete.assert_not_called()

    def test_continue_uses_last_speaker_once_even_after_everyone_spoke(self):
        ids = ["gpt", "orbit"]
        messages = [user("@루나 코드로 보여 줘"), answer(), answer("orbit", "```python\nif True:\n")]
        suffix = "    print(42)\n```\n"
        self.gateway.complete.return_value = suffix
        for style in ("chat", "debate"):
            with self.subTest(style=style):
                self.gateway.complete.reset_mock()
                result = self.discuss(messages, ids, style, continue_reply=True, next_agent="gpt")
                self.assertEqual(result, {"done": False, "next_agent": None,
                                          "message": answer("orbit", suffix)})
                self.gateway.complete.assert_called_once()
                agent, history, prompt = self.gateway.complete.call_args.args
                self.assertEqual(agent["id"], "orbit")
                self.assertTrue(history[-1]["content"].endswith(messages[-1]["content"]))
                self.assertIn("남은 내용만", prompt)
                self.assertNotIn("[[next:", prompt)
        self.assertTrue(self.discuss(messages, ids, "chat", continue_reply=False)["done"])
        self.gateway.complete.assert_called_once()

    def test_continuation_can_hit_limit_again_without_handoff_or_retry(self):
        messages = [user("이야기해 줘"), answer()]
        self.gateway.complete.return_value = app.Completion(" 다음은 @오빗 의견이야.\n[[next:2]]", True)
        result = self.discuss(messages, ["gpt", "orbit"], continue_reply=True)
        self.assertEqual(result["message"], {**answer(content=" 다음은 @오빗 의견이야."), "truncated": True})
        self.assertIsNone(result["next_agent"])
        self.gateway.complete.assert_called_once()

    def test_continue_honors_stop_before_model_lookup(self):
        messages = [user("멈춰"), answer()]
        result = self.discuss(messages, ["gpt", "orbit"], continue_reply=True)
        self.assertEqual(result, {"done": True, "reason": "paused"})
        self.gateway.catalog.get.assert_not_called()
        self.gateway.complete.assert_not_called()

    def test_debate_continues_at_full_history_window_without_repeating_speaker(self):
        ids = ["gpt", "orbit"]
        messages = [user("찬반 의견을 나눠 봐")] + [answer(ids[i % 2]) for i in range(29)]
        result = self.discuss(messages, ids)
        self.assertFalse(result["done"])
        self.assertEqual(result["message"]["agent_id"], "orbit")
        self.gateway.complete.assert_called_once()

    def test_debate_handoff_uses_one_based_index_and_cannot_repeat_speaker(self):
        ids = ["gpt", "orbit", "gemini"]
        messages = [user("다른 의견은?")]
        self.gateway.complete.return_value = "같이 살펴보자. [[next:2]]"
        first = self.discuss(messages, ids, forced_agent="gemini")
        self.assertEqual(first["message"], answer("gemini", "같이 살펴보자."))
        self.assertEqual(first["next_agent"], "orbit")
        messages.append(first["message"])
        second = self.discuss(messages, ids, next_agent=first["next_agent"])
        self.assertEqual(second["message"], answer("orbit", "같이 살펴보자."))
        self.assertIsNone(second.get("next_agent"))
        messages.append(second["message"])
        third = self.discuss(messages, ids, next_agent="orbit")
        self.assertIn(third["message"]["agent_id"], ("gpt", "gemini"))
        self.assertEqual(self.gateway.complete.call_count, 3)

    def test_handoff_without_content_returns_an_error_without_retrying(self):
        self.gateway.complete.return_value = "[[next:2]]"
        response = turn(self.client, [user("의견 부탁해")], participants=["gpt", "orbit"], style="debate")
        self.assert_error(response, 502)
        self.gateway.complete.assert_called_once()

    def test_stop_commands_end_debate_before_completion(self):
        for command in ("멈춰", "다들 멈춰!", "그만", "/stop", "멈추라고", "스톱", "토론 중지해 줘",
                        "멈추라고 했잖아!", "잠깐 멈춰 줘", "이제 그만해라"):
            with self.subTest(command=command):
                result = self.discuss([user("시작"), answer(), user(command)], ["gpt", "orbit"])
                self.assertTrue(result["done"])
        self.gateway.catalog.get.assert_not_called()
        self.gateway.complete.assert_not_called()

    def test_stop_words_inside_questions_are_not_commands(self):
        for text in ("시간이 멈춰 버린다면?", "그만큼 중요한 이유가 뭐야?", "왜 멈추라고 한 거야?"):
            with self.subTest(text=text):
                self.assertFalse(self.discuss([user(text)], ["gpt", "orbit"])["done"])
        self.assertEqual(self.gateway.complete.call_count, 3)
