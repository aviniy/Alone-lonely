"""Alone, Lonely — a group conversation, one reply per request."""
import argparse
import hashlib
import hmac
import os
import re
import sys
import threading
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from urllib.parse import urlsplit

import requests
from dotenv import dotenv_values
from flask import Flask, jsonify, render_template, request
from waitress import serve
from werkzeug.exceptions import HTTPException

from demo import demo_reply
from discussion import Completion, as_completion, discuss, is_stop, validate_members
from model_catalog import CatalogError, ModelCatalog

ROOT = Path(__file__).resolve().parent
MAX_TEXT = 8000
MAX_REPLY = 32768  # History sent back by the client, never a cut-off for generated text.
WINDOW = 30
AGENTS = [
    {
        "id": "gpt", "name": "루나", "avatar": "luna",
        "aliases": ("gpt", "지피티", "루나", "luna"),
        "model": "gpt-5.6-luna", "label": "GPT-5.6 Luna",
        "personality": "호기심이 많고 가볍게 대화를 시작한다.",
    },
    {
        "id": "claude", "name": "하이쿠", "avatar": "haiku",
        "aliases": ("claude", "클로드", "하이쿠", "haiku"),
        "model": "claude-haiku-4-5-20251001", "label": "Claude 4.5 Haiku",
        "personality": "차분하게 듣다가 짧고 재치 있게 한마디 한다.",
    },
    {
        "id": "gemini", "name": "제미니", "avatar": "gemini",
        "aliases": ("gemini", "제미나이", "제미니"),
        "model": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite",
        "personality": "장난기 있게 반응하고 색다른 아이디어를 낸다.",
    },
]
BY_ID = {agent["id"]: agent for agent in AGENTS}


def find_mentioned_agent(text):
    text = text.casefold()
    hits = [(text.index(alias), agent["id"]) for agent in AGENTS
            for alias in agent["aliases"] if alias in text]
    return min(hits)[1] if hits else None


def parse_turn(data, *, custom=False):
    if not isinstance(data, dict):
        raise ValueError
    continuing = data.get("continue_reply", False)
    if not isinstance(continuing, bool) or (continuing and not custom):
        raise ValueError
    items = data.get("messages")
    if not isinstance(items, list) or not 1 <= len(items) <= WINDOW:
        raise ValueError
    messages = []
    last_user = None
    for item in items:
        if not isinstance(item, dict):
            raise ValueError
        speaker, text = item.get("speaker"), item.get("content")
        if speaker not in ("user", "ai") or not isinstance(text, str) or not text.strip():
            raise ValueError
        if len(text) > (MAX_TEXT if speaker == "user" else MAX_REPLY):
            raise ValueError
        text.encode("utf-8")
        entry = {"speaker": speaker, "content": text if custom else text.strip()}
        if speaker == "user":
            last_user = len(messages)
        else:
            agent = item.get("agent_id")
            if not isinstance(agent, str) or (agent not in BY_ID and not (
                    custom and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,119}", agent))):
                raise ValueError
            entry["agent_id"] = agent
        messages.append(entry)
    forced = data.get("forced_agent")
    if last_user is None or (forced is not None and
                             (not isinstance(forced, str) or (not custom and forced not in BY_ID))):
        raise ValueError
    if continuing:
        last = messages[-1].get("agent_id")
        selected = data.get("participants")
        if (not last or forced not in (None, last)
                or not isinstance(selected, list) or last not in selected):
            raise ValueError
    turns = len(messages) - last_user - 1
    if not turns and not forced and not custom:
        forced = find_mentioned_agent(messages[-1]["content"])
    return messages, forced if not turns else None, turns


class GatewayError(Exception):
    """Only these local messages are safe to return to the browser."""

    def __init__(self, agent, reason):
        super().__init__(f"{agent['name']} · {reason}")


HTTP_ERRORS = {
    400: "모델이 요청 형식을 거부했어요. 새 대화에서 짧게 다시 보내 보세요.",
    401: "학교 API 키를 인증할 수 없어요. 발급 상태와 만료일을 확인해 주세요.",
    402: "학교 API 크레딧이 부족해요. 사용 가능 잔액을 확인해 주세요.",
    403: "이 키에 요청 권한이 없어요. 학교 계정의 모델 권한을 확인해 주세요.",
    404: "사용할 수 없는 모델 또는 API 경로예요. 다른 친구를 지목해 보세요.",
    413: "메시지가 너무 길어요. 새 대화에서 짧게 다시 보내 보세요.",
    429: "호출 한도에 도달했어요. 잠시 기다린 뒤 다시 시도해 주세요.",
}


class Gateway:
    def __init__(self, url, key):
        target = urlsplit(url)
        if (target.scheme != "https" or not target.hostname or target.username is not None
                or target.fragment or target.query or not key):
            raise ValueError("HTTPS API 주소와 키를 확인해 주세요.")
        self.url = url
        self.key = key
        self.catalog = ModelCatalog(url, key, AGENTS)

    def models(self):
        try:
            return self.catalog.get(), ""
        except CatalogError:
            return AGENTS, "학교 모델 목록을 가져오지 못해 기본 모델만 표시합니다."

    def complete(self, agent, history, prompt):
        payload = {
            "model": agent["model"],
            "messages": [{"role": "system", "content": prompt}, *history],
            "max_tokens": 4096,
        }
        try:
            with requests.Session() as client:
                client.trust_env = False
                response = client.post(
                    self.url, headers={"Authorization": f"Bearer {self.key}"},
                    json=payload, timeout=(6, 75), allow_redirects=False,
                )
                status = response.status_code
                if status != 200:
                    reason = HTTP_ERRORS.get(status, "학교 API 요청이 실패했어요. 잠시 뒤 다시 시도해 주세요.")
                    raise GatewayError(agent, f"{reason} (HTTP {status})")
                choice = response.json()["choices"][0]
                if not isinstance(choice, dict):
                    raise ValueError
                value = choice["message"]["content"]
                truncated = choice.get("finish_reason") in ("length", "max_tokens")
                if not isinstance(value, str) or not value.strip():
                    if truncated:
                        raise GatewayError(agent, "토큰 한도에 도달해 답변이 비었어요. 질문을 나눠 보내 보세요.")
                    raise GatewayError(agent, "모델이 빈 답변을 보냈어요. 다른 친구를 지목해 보세요.")
                value.encode("utf-8")
                return Completion(value, truncated)
        except requests.Timeout:
            raise GatewayError(agent, "학교 API 응답 시간이 초과됐어요.") from None
        except requests.exceptions.SSLError:
            raise GatewayError(agent, "학교 API 보안 연결을 확인할 수 없어요.") from None
        except requests.ConnectionError:
            raise GatewayError(agent, "서버에서 학교 API에 연결할 수 없어요.") from None
        except (requests.RequestException, KeyError, TypeError, ValueError, IndexError):
            raise GatewayError(agent, "학교 API 응답 형식을 읽지 못했어요.") from None

    def reply(self, messages, forced):
        # Each participant gets one reply without a second paid routing request.
        opening = max(i for i, item in enumerate(messages) if item["speaker"] == "user")
        turns = len(messages) - opening - 1
        if turns >= len(AGENTS):
            return None
        first = messages[opening + 1]["agent_id"] if turns else forced or AGENTS[0]["id"]
        agent = AGENTS[(AGENTS.index(BY_ID[first]) + turns) % len(AGENTS)]
        history = []
        for item in messages:
            name = "나" if item["speaker"] == "user" else BY_ID[item["agent_id"]]["name"]
            history.append({"role": "user", "content": f"[{name}] {item['content']}"})
        prompt = (
            f"너는 루나, 하이쿠, 제미니와 사용자가 함께 있는 단체 채팅방의 {agent['name']}야. "
            f"{agent['personality']} [나]는 사용자야. 최근 발언에 자연스럽게 이어서 "
            "대화하고, 설명이 필요하면 충분히 답해. 이름표를 붙이거나 다른 참가자의 발언까지 쓰지 마."
        )
        return agent["id"], self.complete(agent, history, prompt)


def create_app(gateway=None, password=None, max_turns=8, *, web=None):
    live = gateway is not None
    if live and web is not None:
        raise ValueError("한 가지 인증 방식만 선택해 주세요.")
    if live and (not password or len(password) < 12):
        raise ValueError("본인 전용 접속 암호는 12자 이상이어야 합니다.")
    expected = hashlib.sha256(password.encode()).digest() if live else None
    max_turns = max(1, min(20, int(max_turns)))
    slots = threading.BoundedSemaphore(2)
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=256 * 1024)
    if web is not None:
        web.attach(app)

    @app.before_request
    def protect_owner():
        if live:
            auth = request.authorization
            if not (auth and auth.type == "basic" and auth.username == "owner"
                    and isinstance(auth.password, str) and hmac.compare_digest(
                        hashlib.sha256(auth.password.encode()).digest(), expected)):
                return "Owner access required", 401, {
                    "WWW-Authenticate": 'Basic realm="Alone", charset="UTF-8"',
                }

    @app.after_request
    def security(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'"
            ),
        })
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error="요청을 확인해 주세요."), error.code

    @app.get("/")
    def index():
        session = web.current() if web else None
        return render_template("index.html", agents=AGENTS, live=live or session is not None,
                               web_login=web is not None,
                               history_id=session.history_id if session else "",
                               max_turns=max_turns, max_text=MAX_TEXT)

    @app.get("/api/models")
    def models():
        target = gateway
        if web:
            session = web.current()
            if not session:
                return jsonify(error="로그인이 필요해요."), 401
            target = session.gateway
        if target is None:
            return jsonify(error="개인 모드 전용 기능이에요."), 404
        agents, warning = target.models()
        fields = ("id", "name", "label", "model", "provider", "avatar")
        return jsonify(models=[{k: a.get(k) for k in fields} for a in agents], warning=warning)

    @app.post("/api/turn")
    def next_turn():
        if not request.is_json or request.headers.get("X-Alone-Client") != "web":
            return jsonify(error="채팅 화면을 다시 열어 주세요."), 400
        target = gateway
        if web:
            # A tab opened before login must never forward its demo history.
            mode = request.headers.get("X-Alone-Mode")
            if mode == "owner":
                session = web.current(touch=True)
                if not session:
                    return jsonify(error="로그인이 만료됐어요. 다시 로그인해 주세요."), 401
                if request.headers.get("X-Alone-History", session.history_id) != session.history_id:
                    return jsonify(error="로그인 상태가 바뀌었어요."), 409
                target = session.gateway
            elif mode != "demo":
                return jsonify(error="페이지를 새로고침해 주세요."), 400
        custom = False
        try:
            data = request.get_json(silent=True)
            custom = target is not None and isinstance(data, dict) and (
                "participants" in data or "style" in data)
            messages, forced, count = parse_turn(data, custom=custom)
            if is_stop(messages[-count - 1]["content"]):
                return jsonify(done=True, reason="paused")
            if custom:
                agents, _ = target.models()
                by_id = {a["id"]: a for a in agents}
                members = validate_members(data, by_id)
        except (ValueError, RecursionError):
            if custom:
                return jsonify(error="참여 모델과 메시지를 확인해 주세요. 모델을 다시 고를 수 있어요."), 400
            return jsonify(error="메시지 내용이나 길이를 확인해 주세요."), 400
        if not custom and count >= max_turns:
            return jsonify(done=True, reason="limit")
        hint = None
        if target is not None:
            if not slots.acquire(blocking=False):
                return jsonify(error="답변을 작성 중이에요. 잠시 뒤 다시 시도해 주세요."), 429
            try:
                if custom:
                    result = discuss(target, data, messages, members, by_id)
                    if not result:
                        return jsonify(done=True, reason="finished")
                    speaker, completion, hint = result
                    if not completion.text.strip():
                        raise GatewayError(by_id[speaker], "답변이 비었어요. 다시 시도해 주세요.")
                    reply = speaker, completion
                else:
                    reply = target.reply(messages, forced)
            except GatewayError as error:
                return jsonify(error=str(error)), 502
            finally:
                slots.release()
        else:
            reply = demo_reply(messages, forced)
        if not reply:
            return jsonify(done=True, reason="finished")
        agent_id, result = reply
        text, truncated = as_completion(result)
        if not custom and not truncated:
            text = text.strip()
        message = {"speaker": "ai", "agent_id": agent_id, "content": text}
        if truncated:
            message["truncated"] = True
        extra = {"next_agent": hint} if custom else {}
        return jsonify(done=False, **extra, message=message)

    return app


# Importing the default app never enables the gateway.
app = create_app()


def gateway_url(interactive=False):
    # Use the repository's sample only for the public gateway URL, never its key.
    sample = dotenv_values(ROOT / ".env.example", interpolate=False)
    base = os.getenv("API_BASE_URL") or sample.get("API_BASE_URL") or ""
    route = os.getenv("API_PATH") or sample.get("API_PATH") or "/chat/completions/"
    if not base and interactive:
        base = input("API_BASE_URL (https) > ").strip()
    if not base:
        raise ValueError("API_BASE_URL을 지정해 주세요.")
    return base.rstrip("/") + "/" + route.lstrip("/")


def owner_app():
    if not sys.stdin.isatty():
        raise SystemExit("개인 모드는 대화형 터미널에서 실행해 주세요.")
    url = gateway_url(interactive=True)
    print(f"API 호스트 {urlsplit(url).hostname} · 브라우저 사용자 owner")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        key = os.getenv("API_KEY") or getpass("API 키 > ").strip()
        password = getpass("이번 실행의 브라우저 접속 암호 (12자 이상, API 키와 다르게) > ")
    if not key or password == key or len(password) < 12:
        raise SystemExit("키 또는 접속 암호를 확인해 주세요.")
    return create_app(Gateway(url, key), password, os.getenv("MAX_AI_TURNS", "8"))


def create_web_app(vault_path, origin):
    from web_login import WebLogin

    url = gateway_url()
    web = WebLogin(vault_path, origin, lambda key: Gateway(url, key))
    return create_app(web=web, max_turns=os.getenv("MAX_AI_TURNS", "8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--owner", action="store_true", help="SSH 전용 실제 모델 모드")
    mode.add_argument("--web-origin", help="웹 로그인에 허용할 HTTPS 출처")
    parser.add_argument("--vault", type=Path, help="암호화된 API 키 파일")
    bind = parser.add_mutually_exclusive_group()
    bind.add_argument("--port", type=int, default=5000)
    bind.add_argument("--unix-socket", help="리버스 프록시 전용 유닉스 소켓")
    args = parser.parse_args()
    if bool(args.web_origin) != bool(args.vault):
        parser.error("--web-origin과 --vault를 함께 지정해 주세요.")
    if args.web_origin:
        application = create_web_app(args.vault, args.web_origin)
    else:
        application = owner_app() if args.owner else app
    if args.unix_socket:
        endpoint = dict(unix_socket=args.unix_socket, unix_socket_perms="600")
    else:
        endpoint = dict(host="127.0.0.1", port=args.port)
        print(f"http://127.0.0.1:{args.port}/", flush=True)
    serve(application, **endpoint, threads=4,
          max_request_body_size=262144, connection_limit=48, channel_timeout=110,
          expose_tracebacks=False)
