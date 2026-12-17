"""네트워크 없이 세 사람이 한 차례씩 주고받는 한국어 예시 대화."""
import re


_AGENTS = ("gpt", "claude", "gemini")
_NAMES = {
    "루나": "gpt", "luna": "gpt", "gpt": "gpt", "지피티": "gpt",
    "하이쿠": "claude", "haiku": "claude", "claude": "claude", "클로드": "claude",
    "제미나이": "gemini", "제미니": "gemini", "gemini": "gemini",
}
_MENTION = re.compile(r"@?(" + "|".join(_NAMES) + r")", re.I)


def _scene(text):
    if re.search(r"먹|메뉴|점심|저녁|아침|야식|식사|밥|배고|배가고|맛집|배달|요리", text):
        if re.search(r"가볍|가벼|담백|안맵|맵지않|순한|아침|야식", text):
            return (
                "달걀국에 밥 조금 말아 먹자! 대파 송송 썰어 넣으면 향이 진짜 좋아.",
                "달걀물을 붓고 바로 젓지 말고 잠깐 기다려 봐. 그래야 구름처럼 폭신해져.",
                "달걀국 옆에 김 한 접시도 부탁해. 밥 한 숟갈마다 바삭한 뚜껑을 씌울 거거든.",
            )
        return (
            "난 김치볶음밥 한 표! 마지막에 밥을 얇게 펴서 바닥을 바삭하게 구워 보자.",
            "볶음밥 위엔 반숙 달걀 하나. 노른자는 딱 먹기 직전에 터뜨리는 쪽이 좋아.",
            "김치볶음밥 반쪽엔 김 가루, 반쪽엔 치즈 어때? 한 접시에서 결승전을 여는 거야 🍳",
        )
    if re.search(r"주말|토요일|일요일|나들이|놀까|놀자|데이트|뭐할까|심심|나갈까", text):
        if re.search(r"실내|집에서|집콕|비오|비가|비올|추워|더워", text):
            return (
                "거실을 작은 영화관으로 바꿔 보자! 불 끄고 제일 푹신한 이불부터 꺼내는 거야.",
                "영화 고르는 데 한 편 분량을 쓰기 쉬우니 후보는 두 편만 추리자.",
                "집 영화관에선 중간에 멈추고 결말 맞히기 가능! 진 사람이 팝콘 그릇 설거지야.",
            )
        return (
            "주말엔 동네 사진 산책 어때? 평소에 그냥 지나치던 골목을 한 번 천천히 걸어 보자!",
            "산책 코스는 짧게 잡자. 돌아오는 길에 앉아서 사진을 고를 시간도 남겨 두고.",
            "사진 미션 하나 줄게. 동네에서 얼굴처럼 생긴 물건 세 개 찾기! 우편함이 은근 표정 부자야 📷",
        )
    if re.search(r"안녕|반가|하이|ㅎㅇ|hello|^hi[!.?~]*$", text):
        return (
            "안녕, 난 루나야! 저녁 메뉴를 못 정했을 때 불러 줘. 그런 고민이라면 자신 있어!",
            "반가워. 난 하이쿠야. 주말 계획을 세울 땐 꼭 빈칸을 하나 남겨 두는 편이야.",
            "제미니 등장! 끝말잇기 한 판 할래? 내 사전에 아직 몇 단어 남아 있어.",
        )
    return (
        "지금은 미리 준비한 대화로만 답할 수 있어. 저녁 메뉴 얘기부터 해 볼래?",
        "자유롭게 질문에 답하는 기능은 이 체험판에선 쉬고 있어. 주말에 할 일도 같이 골라 볼 수 있어.",
        "직접 한마디씩 주고받고 싶다면 ‘끝말잇기’라고 해 줘. 세 단어는 우리가 먼저 댈게!",
    )


# 각 줄은 세 사람의 단어와 다음 차례에 쓸 힌트다.
_CHAINS = {
    "사": ("사과", "과자", "자동차", "기차를 탈 때 끊는 것"),
    "표": ("표지", "지구", "구두", "콩으로 만드는 하얀 음식"),
    "부": ("부채", "채소", "소나기", "철로 위를 달리는 탈것"),
    "차": ("차고", "고양이", "이불", "밤하늘에 터지는 꽃"),
    "꽃": ("꽃병", "병아리", "리본", ""),
    "도": ("도토리", "리본", "본드", "하늘을 나는 작은 무인기"),
    "선": ("선물", "물감", "감자", "두 바퀴로 달리는 탈것"),
    "장": ("장미", "미역", "역사", "빨갛고 아삭한 과일"),
    "과": ("과일", "일기", "기린", ""),
    "거": ("거울", "울타리", "리본", ""),
    "론": ("론칭", "칭찬", "찬물", ""),
    "이": ("이슬", "슬리퍼", "퍼즐", ""),
}
_CUE = re.compile(r"네 차례! ‘([가-힣])’로 시작하는 단어")


def _chain(text, cue, turn, agent):
    if cue and (not re.fullmatch(r"[가-힣]{2,}", text) or not text.startswith(cue)):
        return ("잠깐, 우리 방금 어디까지 왔지?", f"앞 단어의 마지막 글자는 ‘{cue}’였어.",
                f"한 번 더! 네 차례! ‘{cue}’로 시작하는 단어 하나만 써 줘.")[turn]
    row = _CHAINS.get(text[-1] if cue else "사")
    if not row:
        return (f"앗, ‘{text[-1]}’에서 막혔다!", "준비한 단어장에 이어 갈 말이 없네. 이번 판은 네 승리야.",
                "재대결은 언제든 환영! ‘끝말잇기’라고 하면 다시 시작할게.")[turn]
    word = row[turn]
    reply = {"gpt": f"바로 간다! {word}!", "claude": f"내 단어는 {word}.", "gemini": f"짜잔, {word}!"}[agent]
    if turn == 2:
        if row[3]:
            return reply + f" 네 차례! ‘{word[-1]}’로 시작하는 단어 하나만 써 줘. 힌트는 {row[3]}."
        return reply + " 이번 판은 여기까지! ‘끝말잇기’라고 하면 한 판 더 할 수 있어."
    return reply


def demo_reply(messages, forced_agent=None):
    """마지막 사용자 발화 뒤의 다음 대사 한 개를 고른다."""
    index = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["speaker"] == "user"), None)
    if index is None:
        return None
    turn = len(messages) - index - 1
    if turn >= len(_AGENTS):
        return None
    raw = messages[index]["content"].strip().lower()
    mention = _MENTION.search(raw)
    first = forced_agent or (_NAMES[mention[1]] if mention else "gpt")
    if turn:
        first = messages[index + 1]["agent_id"]
    offset = _AGENTS.index(first) if first in _AGENTS else 0
    agent = _AGENTS[(offset + turn) % len(_AGENTS)]
    text = re.sub(r"[\s,.!?~:]+", "", _MENTION.sub("", raw))
    previous = messages[index - 1] if index else None
    cue = _CUE.search(previous["content"]) if previous and previous["speaker"] == "ai" else None
    if "끝말잇기" in text or "끝말잇끼" in text:
        return agent, _chain(text, None, turn, agent)
    switch = re.search(r"안녕|반가|하이|메뉴|주말|저녁|먹|그만|끝내", text)
    if cue and not switch and (text.startswith(cue[1]) or re.fullmatch(r"[가-힣]{1,4}", text)):
        return agent, _chain(text, cue[1], turn, agent)
    return agent, _scene(text)[_AGENTS.index(agent)]
