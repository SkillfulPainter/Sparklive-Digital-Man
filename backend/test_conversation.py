from __future__ import annotations

import unittest
from datetime import datetime, timezone

from backend.conversation import LiveProductConversation
from backend.schemas import ViewerComment


def comment(text: str) -> ViewerComment:
    return ViewerComment(
        id=text,
        user="观众",
        text=text,
        created_at=datetime.now(timezone.utc),
    )


class LiveProductConversationTests(unittest.TestCase):
    def test_history_is_an_append_only_dialogue_per_agent(self) -> None:
        session = LiveProductConversation()
        session.add_comment(comment("异地团队能用吗？"))
        session.reserve_comments(1)
        session.stage_turn(
            1,
            director_input="本轮弹幕：异地团队能用吗？",
            director_markdown="- 先回答异地协同。",
            host_input="导播建议：先回答异地协同。",
            host_text="支持按项目配置，异地团队也能协作。",
        )

        director_history = session.director_history()
        host_history = session.host_history()

        self.assertEqual(director_history[0]["role"], "user")
        self.assertIn("异地团队能用吗", director_history[0]["content"])
        self.assertEqual(director_history[1]["role"], "assistant")
        self.assertEqual(director_history[2]["role"], "user")
        self.assertIn("异地团队也能协作", director_history[2]["content"])
        self.assertEqual(host_history[0]["role"], "user")
        self.assertIn("先回答异地协同", host_history[0]["content"])
        self.assertEqual(host_history[1]["role"], "assistant")

    def test_comments_are_assigned_once_and_pending_turns_can_be_rolled_back(self) -> None:
        session = LiveProductConversation()
        session.add_comment(comment("第一个问题"))
        first_comments = session.reserve_comments(1)
        session.stage_turn(
            1,
            director_input="第一轮输入",
            director_markdown="第一轮导播",
            host_input="第一轮主播输入",
            host_text="第一轮主播",
        )
        session.add_comment(comment("第二个问题"))
        second_comments = session.reserve_comments(2)
        session.stage_turn(
            2,
            director_input="第二轮输入",
            director_markdown="第二轮导播",
            host_input="第二轮主播输入",
            host_text="第二轮主播",
        )

        self.assertEqual([item.text for item in first_comments], ["第一个问题"])
        self.assertEqual([item.text for item in second_comments], ["第二个问题"])
        self.assertIn("第二轮主播", session.director_history()[-1]["content"])

        session.discard_pending()

        self.assertEqual(session.turn_count(), 0)
        session.add_comment(comment("第三个问题"))
        restored_comments = session.reserve_comments(3)
        self.assertEqual(
            [item.text for item in restored_comments],
            ["第一个问题", "第二个问题", "第三个问题"],
        )

    def test_clear_is_the_product_switch_boundary(self) -> None:
        session = LiveProductConversation()
        session.add_comment(comment("商品问题"))
        session.reserve_comments(1)
        session.stage_turn(
            1,
            director_input="输入",
            director_markdown="导播",
            host_input="主播输入",
            host_text="主播",
        )
        session.commit_turn(1)

        session.clear()

        self.assertEqual(session.turn_count(), 0)
        self.assertEqual(session.director_history(), [])
        self.assertEqual(session.host_history(), [])


if __name__ == "__main__":
    unittest.main()
