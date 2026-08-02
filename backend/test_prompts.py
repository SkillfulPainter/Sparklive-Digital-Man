from __future__ import annotations

import unittest
from datetime import datetime, timezone

from backend.prompts import (
    DIRECTOR_SYSTEM_PROMPT,
    HOST_SYSTEM_PROMPT,
    build_director_user_prompt,
    build_host_user_prompt,
    build_live_progress_context,
    build_product_markdown,
    fallback_director_markdown,
    fallback_host_text,
)
from backend.schemas import Product, ViewerComment


def make_product() -> Product:
    return Product(
        id="cloud-workstation",
        name="赞奇云工作站",
        category="云工作站服务",
        summary="面向专业设计团队的弹性 GPU 云桌面服务。",
        detail="按项目所需配置 GPU、软件和权限。",
        highlights=["按需启用 GPU 和专业软件，避免一次性购置固定工作站。"],
        use_cases=["异地设计团队的临时高配制作与协同"],
        audience=["建筑可视化与影视制作团队"],
        cta="按项目软件和并发人数咨询配置。",
        talk_minutes=20,
        talk_style="项目交付型，强调协同和弹性成本。",
    )


class PromptTests(unittest.TestCase):
    def test_system_prompts_match_the_simplified_modules(self) -> None:
        self.assertIn("商品信息是唯一事实来源", HOST_SYSTEM_PROMPT)
        self.assertIn("完整对话记录", HOST_SYSTEM_PROMPT)
        self.assertIn("只输出 2 到 3 条", DIRECTOR_SYSTEM_PROMPT)
        self.assertIn("不要输出 JSON", DIRECTOR_SYSTEM_PROMPT)
        self.assertNotIn("最近五条", HOST_SYSTEM_PROMPT)

    def test_live_progress_uses_the_product_talk_duration(self) -> None:
        self.assertIn("开场", build_live_progress_context(60, 20))
        self.assertIn("中段", build_live_progress_context(10 * 60, 20))
        self.assertIn("后段", build_live_progress_context(19 * 60, 20))

    def test_turn_prompts_leave_history_to_the_session(self) -> None:
        director_prompt = build_director_user_prompt(
            comments="- 用户：异地团队能用吗？",
            elapsed_seconds=10 * 60,
            talk_minutes=20,
        )
        host_prompt = build_host_user_prompt(
            comments="- 用户：异地团队能用吗？",
            director_markdown="- 先讲：回答异地协同。",
            elapsed_seconds=10 * 60,
            talk_minutes=20,
        )

        self.assertIn("进度约 50%", director_prompt)
        self.assertIn("完整对话历史", director_prompt)
        self.assertIn("根据对话历史", host_prompt)
        self.assertNotIn("最近主播话术", director_prompt)
        self.assertNotIn("最近主播话术", host_prompt)

    def test_fallbacks_remain_product_specific(self) -> None:
        product = make_product()
        comment = ViewerComment(
            id="comment-1",
            user="用户",
            text="异地团队能用吗？",
            created_at=datetime.now(timezone.utc),
        )

        director = fallback_director_markdown(product, [comment])
        host = fallback_host_text(product, [comment])

        self.assertIn("先讲", director)
        self.assertIn("异地团队能用吗", director)
        self.assertIn(product.name, host)
        self.assertNotIn("DGX Spark", host)


if __name__ == "__main__":
    unittest.main()
