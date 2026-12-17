"""Single-owner sign-in. Registration is available only from a terminal."""
import argparse
from collections import deque
from dataclasses import dataclass
from getpass import GetPassWarning, getpass
import hashlib
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
import warnings

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import jsonify, request


MAGIC = b"alone-key-v1\x00"
COOKIE = "__Host-alone"
IDLE = 30 * 60
LIFETIME = 8 * 60 * 60


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 1_000_000, dklen=32)


def validate(password, key):
    if not key or not key.isascii() or not key.isprintable() or " " in key or len(key) > 4096:
        raise ValueError("API 키만 입력해 주세요. 공백과 줄바꿈은 사용할 수 없어요.")
    if len(password.strip()) < 12 or len(password) > 128 or password.strip() == key:
        raise ValueError("API 키와 다른 12~128자 암호를 정해 주세요.")


def register(vault_path, password, key):
    """Create a new encrypted file in a private directory outside the app."""
    validate(password, key)
    path = Path(vault_path)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    ciphertext = AESGCM(derive(password, salt)).encrypt(nonce, key.encode(), MAGIC)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(MAGIC + salt + nonce + ciphertext)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def unlock(blob, password):
    if not blob.startswith(MAGIC) or not len(MAGIC) + 44 < len(blob) <= 8192:
        raise ValueError
    envelope = blob[len(MAGIC):]
    key = derive(password, envelope[:16])
    return AESGCM(key).decrypt(envelope[16:28], envelope[28:], MAGIC).decode("ascii")


@dataclass
class Session:
    gateway: object
    history_id: str
    created: float
    last_turn: float
    version: bytes


class WebLogin:
    def __init__(self, vault_path, origin, gateway_factory):
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or origin != "https://" + url.netloc):
            raise ValueError("HTTPS 접속 주소만 입력해 주세요. 경로는 생략하세요.")
        self.path = Path(vault_path)
        self.origin = origin
        self.gateway_factory = gateway_factory
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.sessions = {}
        self.attempts = deque(maxlen=120)

    def _read(self):
        try:
            return self.path.read_bytes()
        except OSError:
            return b""

    def current(self, *, touch=False):
        now = time.monotonic()
        with self.lock:
            if not self.sessions:
                return None
            version = hashlib.sha256(self._read()).digest()
            self.sessions = {
                token: item for token, item in self.sessions.items()
                if now - item.last_turn < IDLE and now - item.created < LIFETIME
                and item.version == version
            }
            item = self.sessions.get(request.cookies.get(COOKIE))
            if item and touch:
                item.last_turn = now
            return item

    def login(self):
        if (request.content_length or 0) > 2048:
            return jsonify(error="암호를 확인해 주세요."), 413
        data = request.get_json(silent=True)
        password = data.get("password") if isinstance(data, dict) else None
        if not isinstance(password, str) or not 1 <= len(password) <= 128:
            return jsonify(error="암호를 확인해 주세요."), 400
        if not self.busy.acquire(blocking=False):
            return jsonify(error="잠시 후 다시 시도해 주세요."), 429
        try:
            addr = request.headers.get("X-Alone-Address") or request.remote_addr
            now = time.monotonic()
            while self.attempts and self.attempts[0][0] <= now - 300:
                self.attempts.popleft()
            if (sum(ip == addr for _, ip in self.attempts) >= 5
                    or sum(t > now - 60 for t, _ in self.attempts) >= 20):
                return jsonify(error="시도 횟수를 초과했어요. 5분 후 다시 시도해 주세요."), 429
            blob = self._read()
            if not blob:
                return jsonify(error="관리자 등록이 필요해요."), 503
            try:
                key = unlock(blob, password)
            except (InvalidTag, ValueError):
                self.attempts.append((now, addr))
                return jsonify(error="암호를 확인해 주세요."), 401
            token = secrets.token_urlsafe(32)
            item = Session(self.gateway_factory(key), secrets.token_hex(12),
                           now, now, hashlib.sha256(blob).digest())
            with self.lock:
                self.sessions.pop(request.cookies.get(COOKIE), None)
                while len(self.sessions) >= 5:
                    self.sessions.pop(next(iter(self.sessions)))
                self.sessions[token] = item
            response = jsonify(ok=True)
            response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="Strict", path="/")
            return response
        finally:
            self.busy.release()

    def logout(self):
        with self.lock:
            self.sessions.pop(request.cookies.get(COOKIE), None)
        response = jsonify(ok=True)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="Strict")
        return response

    def attach(self, app):
        @app.before_request
        def same_origin():
            if request.method == "POST" and (request.headers.get("Origin") != self.origin
                    or request.headers.get("X-Alone-Client") != "web" or not request.is_json):
                return jsonify(error="공식 HTTPS 주소에서 다시 열어 주세요."), 403

        @app.get("/api/session")
        def session_status():
            item = self.current()
            return jsonify(history_id=item.history_id if item else "")

        app.post("/api/login")(self.login)
        app.post("/api/logout")(self.logout)

def enroll(path):
    if not sys.stdin.isatty():
        raise SystemExit("대화형 터미널에서 실행해 주세요.")
    print("관리자 등록 · API 키와 암호는 입력하는 동안 화면에 표시되지 않습니다.", flush=True)
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        while True:
            key = getpass("학교 API 키 > ").strip()
            if key and key.isascii() and key.isprintable() and " " not in key and len(key) <= 4096:
                break
            print("API 키가 비어 있거나 잘못된 형식입니다. 키만 다시 입력하세요.")
        while True:
            password = getpass("새 로그인 암호 (12~128자, API 키와 다르게) > ")
            try:
                validate(password, key)
            except ValueError as error:
                print(error)
                continue
            if password == getpass("새 로그인 암호 확인 > "):
                break
            print("암호가 일치하지 않습니다. 암호만 다시 입력하세요.")
    register(path, password, key)
    print("관리자 등록 완료. 웹에서 방금 정한 암호로 로그인하세요.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="단일 관리자용 API 키 등록")
    parser.add_argument("vault", type=Path)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    if args.vault.exists() and not args.replace:
        parser.error("이미 등록되어 있어요. 변경하려면 --replace 옵션을 사용하세요.")
    enroll(args.vault)
