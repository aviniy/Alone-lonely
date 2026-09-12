import os
import random
import requests
from flask import Flask, render_template, request, jsonify
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

API_BASE_URL = os.getenv("API_BASE_URL", "").rstrip("/")
API_KEY = os.getenv("API_KEY", "")
API_PATH = os.getenv("API_PATH", "/chat/completions/")
MAX_AI_TURNS = int(os.getenv("MAX_AI_TURNS", "20"))

AGENTS = [
    {
        "id": "gpt",
        "name": "GPT-5.6 Luna",
        "aliases": ["gpt", "지피티", "루나"],
        "model": "gpt-5.6-luna",
        "personality": "가볍고 빠르게 대화한다. 다른 참가자의 말에 자연스럽게 반응한다."
    },
    {
        "id": "claude",
        "name": "Claude 4.5 Haiku",
        "aliases": ["claude", "클로드", "하이쿠"],
        "model": "claude-haiku-4-5-20251001",
        "personality": "짧고 자연스럽게 말한다. 필요할 때만 끼어든다."
    },
    {
        "id": "gemini",
        "name": "Gemini 3.5 Flash-Lite",
        "aliases": ["gemini", "제미나이", "제미니"],
        "model": "gemini-3.5-flash-lite",
        "personality": "빠르고 캐주얼하게 반응한다. 장황하게 설명하지 않는다."
    },
]

chat_history = []


def find_mentioned_agent(text):
    lowered = text.lower()
    for agent in AGENTS:
        for alias in agent.get("aliases", []):
            if alias.lower() in lowered:
                return agent
    return None


def api_url():
    return f"{API_BASE_URL}{API_PATH}"


def call_model(agent, messages, max_tokens=300):
    if not API_BASE_URL or not API_KEY:
        raise RuntimeError("API_BASE_URL 또는 API_KEY가 설정되지 않았어. .env 파일을 확인해.")

    system_prompt = f"""
너는 여러 AI와 인간이 함께 있는 단체 채팅방의 참가자다.

이름: {agent['name']}
성격: {agent['personality']}

규칙:
- 단체 채팅처럼 자연스럽고 짧게 말해라.
- 사용자가 대화를 주도한다.
- 다른 AI의 발언을 읽고 동의하거나 반박하거나 질문할 수 있다.
- 매번 모든 말에 답할 필요는 없다.
- 네 이름을 답변 앞에 직접 붙이지 마라.
- 불필요하게 장문으로 설명하지 마라.
""".strip()

    payload = {
        "model": agent["model"],
        "messages": [{"role": "system", "content": system_prompt}] + messages,
        "max_tokens": max_tokens,
        "temperature": 0.9,
    }

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }

    response = requests.post(api_url(), headers=headers, json=payload, timeout=90)
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"].strip()


def history_for_api():
    result = []
    for item in chat_history[-30:]:
        if item["speaker"] == "user":
            content = f"[사용자] {item['content']}"
        else:
            content = f"[{item['name']}] {item['content']}"
        result.append({"role": "user", "content": content})
    return result


def choose_next_speaker(last_speaker=None):
    router = AGENTS[0]
    agent_list = "\n".join(
        f"- {agent['id']}: {agent['name']}"
        for agent in AGENTS
    )

    prompt = f"""
너는 AI 단체 채팅방의 보이지 않는 진행자다.

참가자:
{agent_list}

직전 발언자:
{last_speaker}

현재까지의 대화를 보고 다음에 말하면 가장 자연스러운 참가자를 하나 골라라.

출력 가능한 값:
gpt
claude
gemini
STOP

중요 규칙:
- 직전 발언에 질문이 있으면 가능한 한 누군가 답하게 해라.
- 누군가 다른 참가자에게 직접 말을 걸었다면 그 참가자를 선택해라.
- 사용자가 여러 AI에게 토론이나 대화를 시켰다면 한두 마디 만에 STOP하지 마라.
- 아직 의견 충돌이나 열린 질문이 있으면 대화를 계속해라.
- 같은 말을 반복하기 시작했거나 주제가 자연스럽게 끝났으면 STOP.
- 단순 자기소개나 짧은 질문은 필요한 답이 끝났으면 STOP.
- 직전 발언자와 같은 참가자를 연속으로 선택하는 것은 가급적 피하라.
- 사용자에게 매번 진행을 요구하지 말고 AI끼리 자연스럽게 이어갈 수 있으면 이어가라.

반드시 gpt, claude, gemini, STOP 중 하나만 출력해라.
""".strip()

    messages = history_for_api()
    messages.append({"role": "user", "content": prompt})

    try:
        result = call_model(router, messages, max_tokens=10).strip().lower()
        if result == "stop":
            return None
        for agent in AGENTS:
            if agent["id"] == result:
                return agent
    except Exception as e:
        print("화자 선택 실패:", e)

    candidates = [agent for agent in AGENTS if agent["id"] != last_speaker]
    return random.choice(candidates) if candidates else None


@app.route("/")
def index():
    return render_template("index.html", agents=AGENTS)


@app.route("/api/history", methods=["GET"])
def get_history():
    return jsonify({"messages": chat_history})


@app.route("/api/reset", methods=["POST"])
def reset_chat():
    chat_history.clear()
    return jsonify({"ok": True})


@app.route("/api/send-user", methods=["POST"])
def send_user():
    data = request.get_json(force=True)
    text = (data.get("message") or "").strip()

    if not text:
        return jsonify({"error": "메시지가 비어 있어."}), 400

    chat_history.append({
        "speaker": "user",
        "name": "나",
        "content": text,
    })

    mentioned_agent = find_mentioned_agent(text)
    return jsonify({
        "ok": True,
        "mentioned_agent": mentioned_agent["id"] if mentioned_agent else None
    })


@app.route("/api/next-turn", methods=["POST"])
def next_turn():
    data = request.get_json(force=True)
    last_speaker = data.get("last_speaker")
    forced_agent_id = data.get("forced_agent")

    speaker = None

    if forced_agent_id:
        for agent in AGENTS:
            if agent["id"] == forced_agent_id:
                speaker = agent
                break

    if speaker is None:
        speaker = choose_next_speaker(last_speaker)

    if speaker is None:
        return jsonify({"done": True})

    try:
        messages = history_for_api()
        messages.append({
            "role": "user",
            "content": f"""
너는 {speaker['name']}이다.

너는 지금 실제 단체 채팅에 참여하고 있다.
대화 기록에서 가장 최근 발언들을 특히 중요하게 읽고,
바로 직전 대화에 자연스럽게 이어서 말해라.

규칙:
- 직전 참가자가 질문했다면 그 질문에 반응해라.
- 다른 AI가 의견을 냈다면 동의, 반박, 질문 등으로 이어갈 수 있다.
- 갑자기 관계없는 새로운 주제로 넘어가지 마라.
- 이미 나온 말을 반복하지 마라.
- 사용자에게만 말하지 말고 다른 AI와 직접 대화해도 된다.
- 상대가 답하고 싶을 만한 질문을 자연스럽게 던질 수도 있다.
- 대화가 진행 중이면 굳이 결론을 내려 끝내지 마라.
- 단체 채팅답게 짧고 자연스럽게 말해라.
""".strip()
        })

        answer = call_model(speaker, messages)
        item = {
            "speaker": "ai",
            "agent_id": speaker["id"],
            "name": speaker["name"],
            "model": speaker["model"],
            "content": answer,
        }
        chat_history.append(item)
        return jsonify({"done": False, "message": item})

    except Exception as e:
        return jsonify({"done": True, "error": str(e)}), 500


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
