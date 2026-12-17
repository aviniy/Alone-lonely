"""One model speaks per request. The moderator controls the next request."""
import re


STOP = re.compile(
    r"(?:다들|얘들아|모두|이제|잠깐|잠시|좀|토론|대화|진짜|제발)*"
    r"(?:/?stop|/?pause|/멈춤|멈춤|스톱|정지|일시정지|잠깐만?|잠시만|"
    r"(?:그만|중단|중지)(?:해|하자|해줘|하세요|해라|해주세요)?|"
    r"멈(?:춰|추자|추세요|추라고(?:했잖아)?|춰라|춰줘|춰주세요|춰요|춰봐|춰주라|추기))",
    re.IGNORECASE,
)
NEXT = re.compile(r"\s*\[\[\s*next\s*:\s*(\d{1,3})\s*\]\]\s*$", re.IGNORECASE)


def is_stop(text):
    return bool(STOP.fullmatch(re.sub(r"[\s,.!?~。！？…]+", "", text)))


def validate_members(data, by_id):
    style = data.get("style")
    selected = data.get("participants")
    if style not in ("chat", "debate") or not isinstance(selected, list):
        raise ValueError
    if not 1 <= len(selected) <= 8 or (style == "debate" and len(selected) < 2):
        raise ValueError
    if any(not isinstance(key, str) or key not in by_id for key in selected):
        raise ValueError
    if len(set(selected)) != len(selected):
        raise ValueError
    forced = data.get("forced_agent")
    if forced is not None and forced not in selected:
        raise ValueError
    return [by_id[key] for key in selected]


def mentioned(text, members):
    text = text.casefold()
    hits = []
    for agent in members:
        for alias in agent["aliases"]:
            token = "@" + alias.casefold()
            if token in text:
                hits.append((text.index(token), -len(token), agent["id"]))
    return min(hits)[2] if hits else None


def choose(members, replies, forced, hint, debate):
    ids = [agent["id"] for agent in members]
    if not replies:
        return forced or ids[0]
    if not debate:
        first = ids.index(replies[0]) if replies[0] in ids else 0
        return next((x for x in ids[first:] + ids[:first] if x not in replies), None)

    # Respect a handoff unless the same pair keeps excluding another member.
    candidates = [k for k in ids if k != replies[-1]]
    elapsed = {k: replies[::-1].index(k) if k in replies else len(replies) for k in candidates}
    longest = max(candidates, key=elapsed.get)
    if hint in candidates and elapsed[longest] < 2 * len(ids) - 1:
        return hint
    return longest


def discuss(gateway, data, messages, members, by_id):
    """Return speaker, text and a suggestion, never schedule a call here."""
    start = max(i for i, item in enumerate(messages) if item["speaker"] == "user")
    moderator = messages[start]["content"]
    replies = [item["agent_id"] for item in messages[start + 1:]]
    debate = data["style"] == "debate"
    forced = data.get("forced_agent") or mentioned(moderator, members)
    who = choose(members, replies, forced, data.get("next_agent"), debate)
    if not who:
        return None
    person = by_id[who]
    history = []
    for item in messages:
        name = "중재자" if item["speaker"] == "user" else by_id.get(item["agent_id"], {}).get("name", "이전 참여자")
        history.append({"role": "user", "content": f"[{name}] {item['content']}"})

    roster = ", ".join(f"{i}. {agent['name']}" for i, agent in enumerate(members, 1))
    prompt = (
        f"이 단톡방의 참여자는 {roster}. 너는 {person['name']}야. {person['personality']} "
        "[중재자]는 사용자이고 가장 최근 중재 발언이 주제와 방향을 정해. "
        "다른 사람이 한 말을 대신 쓰거나 이름표를 붙이지 말고 네 의견만 자연스러운 한국어로 말해. "
    )
    if debate:
        prompt += (
            "지금은 자유 토론이야. 앞선 의견의 구체적인 부분을 짚고 근거, 반례, 대안이나 "
            "새로운 질문 중 하나로 대화를 한 단계 진전시켜. 첫 발언이면 주제에 바로 답해. "
            "이미 나온 말을 반복하지 말고 동의할 때도 새 근거를 더해. 서로 다르게 생각해도 좋아. "
            "중재자에게 매번 진행을 묻지 말고, 1~3문장으로 다른 참여자와 직접 이야기해. "
            "마지막 줄에는 다음으로 답하면 좋을 다른 참여자의 번호를 [[next:2]] 형식으로 적어."
        )
    else:
        prompt += "질문에 직접 답하고 다른 사람의 답을 그대로 반복하지 마. 1~3문장으로 답해."

    content = gateway.complete(person, history, prompt)
    hint = None
    match = NEXT.search(content)
    if match:
        number = int(match[1])
        if debate and 1 <= number <= len(members) and members[number - 1]["id"] != who:
            hint = members[number - 1]["id"]
        content = content[:match.start()].strip()
    if debate and hint is None:
        hint = mentioned(content, [agent for agent in members if agent["id"] != who])
    return who, content, hint
