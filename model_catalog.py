"""Account-scoped chat participants from the configured Mindlogic gateway."""
import re
import threading
import time
from urllib.parse import urlsplit

import requests


_MAX_MODELS = 300
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,119}")
_CHAT_FAMILY = re.compile(r"(?:^|/)(?:gpt|claude|gemini|grok|deepseek|llama|qwen|mistral)[\d._-]", re.I)
_PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._+-]{0,39}")
# The llm catalog also contains models for APIs other than chat completions.
_OTHER_API = re.compile(
    r"(?:^|[.:+/_-])(?:o[0-9]+|codex|responses?|computer[-_]use|deep[-_]research|"
    r"tools?|tool[-_]use|search[-_]preview|audio|speech|tts|stt|voice|realtime|live|"
    r"transcribe|transcription|whisper|images?|imagen[0-9]*|dall[-_]?e|sora[0-9]*|"
    r"video|veo[0-9]*|embeddings?|embed|rerank|reranker|moderation|"
    r"babbage|davinci|curie|gpt-3\.5-turbo-instruct|imagegen|mcp|"
    r"gpt-5(?:\.[0-9]+)?-pro)(?=$|[.:+/_-])", re.I,
)
_PROVIDERS = {
    "openai": "OpenAI", "anthropic": "Anthropic", "google": "Google",
    "gpt": "OpenAI", "claude": "Anthropic", "gemini": "Google", "grok": "xAI",
    "googleai": "Google", "xai": "xAI", "meta": "Meta", "mistralai": "Mistral AI",
    "deepseek": "DeepSeek", "alibaba": "Alibaba", "cohere": "Cohere",
    "amazon": "Amazon", "moonshotai": "Moonshot AI", "perplexity": "Perplexity",
}
_WORDS = {
    "gpt": "GPT", "gemini": "제미니", "grok": "Grok", "qwen": "Qwen",
    "deepseek": "DeepSeek", "llama": "Llama", "mistral": "Mistral",
    "opus": "오푸스", "sonnet": "소네트", "haiku": "하이쿠", "luna": "루나",
    "pro": "프로", "flash": "플래시", "lite": "라이트", "mini": "미니", "nano": "나노",
}


class CatalogError(Exception):
    """The account's model list is temporarily unavailable."""


def _short_name(model):
    slug = model.rsplit("/", 1)[-1].lower()
    slug = re.sub(r"-(?:20\d{2}-?\d{2}-?\d{2}|latest)$", "", slug)
    family = re.fullmatch(
        r"(?:claude|gpt)-(?:([0-9]+(?:[.-][0-9]+)?)-)?(haiku|sonnet|opus|luna)"
        r"(?:-([0-9]+(?:[.-][0-9]+)?))?", slug,
    )
    if family:
        version = (family[1] or family[3] or "").replace("-", ".")
        return f"{_WORDS[family[2]]} {version}"[:28].strip()
    words = re.split(r"[-_:]+", slug)
    return " ".join(_WORDS.get(word, word.capitalize()) for word in words)[:28].strip()


def _provider(owner):
    if not isinstance(owner, str) or not _PROVIDER.fullmatch(owner.strip()):
        return "기타"
    code = re.sub(r"[ ._-]", "", owner.lower())
    return _PROVIDERS.get(code, owner.strip())


def _participants(rows, defaults):
    reserved = {agent["id"].casefold() for agent in defaults} | {"constructor", "prototype"}
    models = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = row.get("id")
        if (not isinstance(model, str) or not _MODEL_ID.fullmatch(model)
                or model.casefold() in reserved or ".." in model or "//" in model
                or model.endswith("/") or _OTHER_API.search(model)):
            continue
        # Some filtered lists use the OpenAI model format without a type field.
        kind = row.get("type")
        if kind is None:
            if row.get("object") != "model" and not _CHAT_FAMILY.search(model):
                continue
        elif not isinstance(kind, str) or kind.casefold() != "llm":
            continue
        models.setdefault(model, _provider(row.get("owned_by")))

    agents = []
    names = set()
    for default in defaults:
        model = default["model"]
        if model in models:
            agents.append({**default, "provider": models.pop(model), "aliases": tuple(default["aliases"])})
            names.add(default["name"].casefold())
    seen = {agent["model"].casefold() for agent in agents}
    for model, provider in sorted(models.items()):
        if len(agents) >= _MAX_MODELS:
            break
        if model.casefold() in seen:
            continue
        seen.add(model.casefold())
        base = _short_name(model) or model[:28]
        name = base
        suffix = 1
        while name.casefold() in names:
            suffix += 1
            name = f"{base} {suffix}"
        names.add(name.casefold())
        agents.append({
            "id": model, "model": model, "name": name, "provider": provider, "avatar": None,
            "label": model, "aliases": tuple(dict.fromkeys((name.casefold(), model.casefold()))),
            "personality": "다른 친구의 말을 되풀이하지 않고 새로운 생각을 짧게 보탠다.",
        })
    return agents


class ModelCatalog:
    def __init__(self, url, key, defaults):
        self._url = url
        self._key = key
        self._defaults = defaults
        self._lock = threading.Lock()
        self._expires = 0
        self._cached = None

    def _fetch(self):
        endpoint = urlsplit(self._url)
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
                or endpoint.path not in ("/v1/gateway/chat/completions", "/v1/gateway/chat/completions/")
                or re.search(r"[\\?#\s\x00-\x1f\x7f]", self._url) or not self._key):
            raise ValueError
        url = f"https://{endpoint.netloc}/v1/gateway/models/?type=llm"
        with requests.Session() as client:
            client.trust_env = False
            response = client.get(url, headers={"Authorization": f"Bearer {self._key}"},
                                  timeout=(4, 10), allow_redirects=False)
            if response.status_code != 200:
                raise ValueError
            data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError
        return _participants(data["data"], self._defaults)

    def get(self):
        """Return fresh dictionaries so a caller cannot change the cached participants."""
        with self._lock:
            if time.monotonic() >= self._expires:
                try:
                    self._cached = self._fetch()
                except (requests.RequestException, ValueError, TypeError, RecursionError):
                    self._cached = None
                self._expires = time.monotonic() + (600 if self._cached else 30)
            if not self._cached:
                raise CatalogError("모델 목록을 불러올 수 없어요. 잠시 후 다시 시도해 주세요.")
            return [agent.copy() for agent in self._cached]
