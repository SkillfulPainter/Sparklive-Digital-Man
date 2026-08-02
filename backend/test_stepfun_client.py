from __future__ import annotations

import unittest

from backend.stepfun_client import StepFunClient


class StepFunMessageTests(unittest.TestCase):
    def test_product_is_a_stable_prefix_before_the_append_only_history(self) -> None:
        messages = StepFunClient._build_messages(
            system_prompt="system",
            product_markdown="# 商品\n\n- 一句话概括：测试商品",
            history=[
                {"role": "user", "content": "第一轮输入"},
                {"role": "assistant", "content": "第一轮输出"},
            ],
            user_prompt="第二轮输入",
        )

        self.assertEqual(
            messages,
            [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "# 当前商品信息\n\n# 商品\n\n- 一句话概括：测试商品"},
                {"role": "user", "content": "第一轮输入"},
                {"role": "assistant", "content": "第一轮输出"},
                {"role": "user", "content": "第二轮输入"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
