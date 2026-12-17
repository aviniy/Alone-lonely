import unittest
from copy import deepcopy

from demo import demo_reply


AGENTS = ("gpt", "claude", "gemini")


class DemoReplyTests(unittest.TestCase):
    def next_reply(self, history, forced_agent=None):
        before = deepcopy(history)
        reply = demo_reply(history, forced_agent=forced_agent)
        self.assertEqual(history, before)
        return reply

    def play_round(self, history, prompt, forced_agent=None):
        history.append({"speaker": "user", "content": prompt})
        speakers = []
        replies = []
        for turn in range(len(AGENTS)):
            reply = self.next_reply(history, forced_agent if turn == 0 else None)
            self.assertIsNotNone(reply)
            agent, text = reply
            self.assertIn(agent, AGENTS)
            self.assertIsInstance(text, str)
            self.assertTrue(text.strip())
            history.append({"speaker": "ai", "agent_id": agent, "content": text})
            speakers.append(agent)
            replies.append(text)

        self.assertCountEqual(speakers, AGENTS)
        self.assertEqual(len(set(replies)), len(AGENTS))
        self.assertIsNone(self.next_reply(history))
        return replies

    def test_waits_for_a_user(self):
        self.assertIsNone(self.next_reply([]))
        self.assertIsNone(self.next_reply([{"speaker": "ai", "agent_id": "gpt", "content": "안녕!"}]))

    def test_each_member_replies_once_then_stops(self):
        for prompt in ("안녕!", "오늘 저녁 뭐 먹을까?", "주말에 뭐 하고 놀까?", "셋이서 끝말잇기 해 봐", "기타 질문"):
            with self.subTest(prompt=prompt):
                self.play_round([], prompt)

    def test_forced_opener_and_mention(self):
        for agent in AGENTS:
            with self.subTest(agent=agent):
                history = []
                self.play_round(history, "오늘 저녁 뭐 먹을까?", forced_agent=agent)
                self.assertEqual(history[1]["agent_id"], agent)

        history = []
        self.play_round(history, "@하이쿠 주말에 뭐 하고 놀까?")
        self.assertEqual(history[1]["agent_id"], "claude")

    def test_new_topic_starts_a_fresh_round(self):
        history = []
        dinner = self.play_round(history, "오늘 저녁 뭐 먹을까?")
        weekend = self.play_round(history, "주말에 뭐 하고 놀까?")
        for text in dinner:
            self.assertRegex(text, "밥|김치|달걀|치즈")
        for text in weekend:
            self.assertRegex(text, "산책|사진|동네")

    def test_short_prompt_can_leave_word_chain(self):
        history = []
        self.play_round(history, "끝말잇기")
        replies = self.play_round(history, "저녁 메뉴")
        self.assertRegex(replies[0], "밥|김치|달걀")

    def test_word_chain_accepts_a_correction_and_continues(self):
        history = []
        opening = self.play_round(history, "셋이서 끝말잇기 해 봐")
        for text, word in zip(opening, ("사과", "과자", "자동차")):
            self.assertIn(word, text)

        retry = self.play_round(history, "바나나")
        self.assertRegex(retry[-1], "차.{0,2}로 시작")
        for prompt, next_word in (("차표", "표지"), ("두부", "부채"), ("기차", "차고"), ("불꽃", "꽃병")):
            with self.subTest(prompt=prompt):
                replies = self.play_round(history, prompt)
                self.assertIn(next_word, replies[0])
