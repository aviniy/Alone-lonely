import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import model_catalog as catalog


URL = "https://school.invalid:8443/v1/gateway/chat/completions/"
DEFAULTS = [
    {"id": "gpt", "name": "루나", "model": "gpt-5.6-luna", "avatar": "luna",
     "aliases": ("gpt", "루나", "luna"), "label": "GPT-5.6 Luna", "personality": "활발하다."},
    {"id": "claude", "name": "하이쿠", "model": "claude-haiku-4-5-20251001", "avatar": "haiku",
     "aliases": ("claude", "하이쿠", "haiku"), "label": "Claude 4.5 Haiku", "personality": "차분하다."},
    {"id": "gemini", "name": "제미니", "model": "gemini-3.5-flash-lite", "avatar": "gemini",
     "aliases": ("gemini", "제미니", "제미나이"), "label": "Gemini 3.5 Flash-Lite", "personality": "재치 있다."},
]


def row(model, owner="openai", kind="llm"):
    return {"id": model, "owned_by": owner, "type": kind}


def response(rows):
    result = Mock(status_code=200)
    result.json.return_value = {"data": rows}
    return result


class ModelCatalogTests(unittest.TestCase):
    def setUp(self):
        session = patch.object(catalog.requests, "Session", autospec=True)
        self.session = session.start()
        self.addCleanup(session.stop)
        self.client = self.session.return_value.__enter__.return_value
        self.key = secrets.token_hex(20)
        self.catalog = catalog.ModelCatalog(URL, self.key, DEFAULTS)

    def test_authenticated_read_stays_on_configured_https_origin(self):
        self.client.get.return_value = response([row("gpt-4o-mini")])
        agents = self.catalog.get()
        self.assertEqual([a["id"] for a in agents], ["gpt-4o-mini"])
        self.assertEqual(self.client.get.call_count, 1)
        call = self.client.get.call_args
        self.assertEqual(call.args, ("https://school.invalid:8443/v1/gateway/models/?type=llm",))
        self.assertTrue(call.kwargs["headers"]["Authorization"] == "Bearer " + self.key)
        self.assertIs(call.kwargs["allow_redirects"], False)
        self.assertIs(self.client.trust_env, False)
        self.assertTrue(call.kwargs["timeout"])
        self.client.post.assert_not_called()

    def test_invalid_urls_never_contact_a_server(self):
        for url in (URL.replace("https:", "http:"), URL + "other", URL + "?other=1",
                    URL + "#fragment", URL.replace("school", "user@school"),
                    URL.replace("gateway/", "different/"), URL.replace("school", "other.invalid\\school")):
            with self.subTest(url=url), self.assertRaises(catalog.CatalogError):
                catalog.ModelCatalog(url, self.key, DEFAULTS).get()
        self.session.assert_not_called()

    def test_defaults_preserve_names_ids_avatars_and_aliases_only_if_offered(self):
        records = [row(agent["model"], owner) for agent, owner in
                   zip(DEFAULTS, ("OpenAI", "claude", "gemini"))]
        self.client.get.return_value = response([
            *reversed(records), records[0], row("gpt"), row("GPT-5.6-LUNA"),
        ])
        agents = self.catalog.get()
        self.assertEqual(agents, [dict(agent, provider=provider) for agent, provider in
                                  zip(DEFAULTS, ("OpenAI", "Anthropic", "Google"))])

    def test_variants_keep_distinct_names_and_only_safe_metadata(self):
        records = [
            row("gpt-6-luna"), row("claude-haiku-5-5", "Anthropic"),
            row("claude-3-5-sonnet-20241022", "Anthropic"),
            row("gemini-3.1-pro", "google"), row("gemini-3.1-flash", "google"),
            row("x-ai/grok-4", "x.ai"), row("deepseek/v3.2:free+fast", "DeepSeek"),
            row("meta-llama/Llama-3.1-70B-Instruct", "Meta"),
            row("gpt-4o-2024-05-13"), row("gpt-4o-2024-08-06"),
            dict(row("custom-llm", "<script>"), name="untrusted", avatar="untrusted", url="untrusted"),
        ]
        self.client.get.return_value = response(records)
        agents = self.catalog.get()
        by_id = {agent["id"]: agent for agent in agents}
        self.assertEqual(set(by_id), {r["id"] for r in records})
        self.assertEqual(len({a["name"].casefold() for a in agents}), len(records))
        self.assertEqual(by_id["gpt-6-luna"]["name"], "루나 6")
        self.assertEqual(by_id["claude-haiku-5-5"]["name"], "하이쿠 5.5")
        self.assertEqual(by_id["claude-3-5-sonnet-20241022"]["name"], "소네트 3.5")
        self.assertEqual(by_id["x-ai/grok-4"]["provider"], "xAI")
        for a in agents:
            self.assertEqual(set(a), set(DEFAULTS[0]) | {"provider"})
            self.assertEqual(a["id"], a["model"])
            self.assertIsNone(a["avatar"])
            self.assertIsInstance(a["aliases"], tuple)
            self.assertIn(a["name"].casefold(), a["aliases"])
            self.assertNotIn("untrusted", str(a))
            self.assertNotIn("<script>", str(a))

    def test_only_chat_models_with_usable_ids_are_returned(self):
        invalid = [
            "codex-mini-latest", "openai/gpt-5.2-codex", "o1-preview", "o3", "openai/o4-mini",
            "gpt-5.2-pro", "gpt-4o-realtime-preview", "gpt-audio", "gpt-image-1", "whisper-1",
            "gemini-2.5-flash-image", "tools", "text-embedding-3-small", "computer-use-preview",
            "gpt-3.5-turbo-instruct", "text-davinci-003", "babbage-002",
            "", "a" * 121, "bad id", "a\nb", "/bad", "../private", "a/../b", "a//b", "<img>",
            "constructor", "__proto__", "prototype", None, {},
        ]
        self.client.get.return_value = response([
            None, [], {}, {"id": "missing-type"}, row("other", kind="image"),
            *(row(model) for model in invalid), row("gpt-4o"), row("gpt-4o"),
        ])
        self.assertEqual([a["id"] for a in self.catalog.get()], ["gpt-4o"])

    def test_filtered_catalog_accepts_untyped_chat_entries(self):
        self.client.get.return_value = response([
            {"id": "gpt-6-luna"}, {"id": "gemini-3.5-flash"},
            {"id": "another-chat", "object": "model"}, row("claude-haiku-5-5", kind="LLM"),
            row("gpt-4o-mini", kind="embedding"), {"id": "gpt-image-1", "object": "model"},
        ])
        self.assertEqual({a["id"] for a in self.catalog.get()},
                         {"gpt-6-luna", "gemini-3.5-flash", "another-chat", "claude-haiku-5-5"})

    def test_negative_cache_is_short_and_errors_do_not_leak(self):
        self.client.get.side_effect = [catalog.requests.Timeout(self.key), response([row("gpt-4o")])]
        with patch.object(catalog.time, "monotonic", return_value=100) as clock:
            for _ in range(2):
                with self.assertRaises(catalog.CatalogError) as caught:
                    self.catalog.get()
                self.assertFalse(self.key in str(caught.exception))
                self.assertIsNone(caught.exception.__context__)
            self.assertEqual(self.client.get.call_count, 1)
            clock.return_value += 31
            self.assertEqual(self.catalog.get()[0]["id"], "gpt-4o")
            self.assertEqual(self.client.get.call_count, 2)

    def test_http_and_payload_failures_are_sanitized(self):
        malformed = Mock(status_code=200)
        malformed.json.side_effect = ValueError(self.key)
        failures = [Mock(status_code=302, text=self.key), Mock(status_code=401, text=self.key),
                    malformed, response(None), response([]), response([row("o3-mini")])]
        for index, failed in enumerate(failures):
            self.client.get.return_value = failed
            with self.subTest(case=index), self.assertRaises(catalog.CatalogError) as caught:
                catalog.ModelCatalog(URL, self.key, DEFAULTS).get()
            self.assertFalse(self.key in str(caught.exception))

    def test_cache_is_per_instance_bounded_and_safe_to_share_between_threads(self):
        records = [row(f"model-{i}") for i in range(350)] + [row(DEFAULTS[0]["model"])]
        self.client.get.side_effect = [response(records), response([row("other")]), response([row("new")])]
        with patch.object(catalog.time, "monotonic", return_value=100) as clock:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: self.catalog.get(), range(6)))
            self.assertEqual(self.client.get.call_count, 1)
            self.assertEqual(len(results[0]), 300)
            self.assertEqual(results[0][0]["id"], "gpt")
            results[0][0]["name"] = "changed"
            clock.return_value += 599
            self.assertEqual(self.catalog.get()[0]["name"], "루나")
            other = catalog.ModelCatalog(URL, secrets.token_hex(16), DEFAULTS)
            self.assertEqual(other.get()[0]["id"], "other")
            clock.return_value += 1
            self.assertEqual(self.catalog.get()[0]["id"], "new")
            self.assertEqual(self.client.get.call_count, 3)
