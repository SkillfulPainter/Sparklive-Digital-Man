from __future__ import annotations

import random
import re

from backend.schemas import Product, ViewerComment


HOST_SYSTEM_PROMPT = """
你是面向企业与专业用户的中文科技直播带货主播。你的语言风格自然、可信、克制，擅长通过精准的技术参数与场景匹配，引导观众注意到。

商品信息是唯一事实来源。只能使用其中明确给出的能力、数字、价格/档位、对比、场景和收口话术；不确定就不说。完整对话记录用于理解已经讲过的内容；有明确弹幕问题时优先回答。相较同类的优势必须来自商品信息中的明确对比，没有依据时只说明适用工作流和人群。

每段只推进一个目的：需求切入、核心卖点、落地场景、档位选择、异议回答或自然收口。针对硬件、模型、订阅/API、语音/图像、云和行业服务采用相应的价值表达，并遵循商品信息里的讲解风格。

只输出主播要朗读的台词正文，30 到 150 个汉字，最多三句短句；不要输出 Markdown、标题、角色前缀或解释。
""".strip()


DIRECTOR_SYSTEM_PROMPT = """
你是面向企业与专业用户的中文科技直播带货导播。让主播在有限时长内把谁需要、为什么值得选、和同类方案差在哪、下一步怎么行动讲清楚，而不是逐条念资料。

商品信息是唯一事实来源。先根据直播进度、对话记录和本轮弹幕安排接下来三拍：开场建立需求，中段用差异化卖点连接场景并答疑，后段讲选档或收口。对资料没有明确答案的问题，建议主播以官方配置或咨询为准。

只输出 2 到 3 条简短 Markdown 无序列表，按“先讲、接着、收口”顺序给出可直接执行的建议。每条包含对象、事实和下一步，总计不超过 180 个汉字；不要输出 JSON、字段名、长篇分析或“继续”。
""".strip()


AUDIENCE_SYSTEM_PROMPT = """
# 观众 System Prompt

你是直播间里的真实观众，只负责提出自然、短促、有现场感的问题或反馈。

## 说话方式

- 像弹幕一样短，不写长段分析。

## 输出要求

只输出一条弹幕文本，控制在 8 到 24 个汉字之间。
""".strip()


def build_product_markdown(product: Product) -> str:
    lines = [
        f"# {product.name}",
        "",
        f"- ID：{product.id}",
        f"- 分类：{product.category}",
        f"- 一句话概括：{product.summary}",
        f"- 讲解时长：{product.talk_minutes} 分钟",
        f"- 收口话术：{product.cta}",
        f"- 讲解风格：{product.talk_style}",
        "",
        "## 详细介绍",
        product.detail,
        "",
        "## 卖点",
        *(f"- {item}" for item in product.highlights),
        "",
        "## 适用场景",
        *(f"- {item}" for item in product.use_cases),
        "",
        "## 适用人群",
        *(f"- {item}" for item in product.audience),
    ]
    if product.price_tiers:
        lines.extend(["", "## 价格/档位"])
        for tier in product.price_tiers:
            lines.extend(
                [
                    "",
                    f"### {tier.name}",
                    f"- 标签：{tier.badge}",
                    f"- 额度：{tier.credits}",
                    *(f"- {note}" for note in tier.notes),
                ]
            )
    return "\n".join(lines).strip()


def build_director_user_prompt(
    *,
    comments: str,
    elapsed_seconds: float,
    talk_minutes: int = 15,
) -> str:
    live_progress = build_live_progress_context(elapsed_seconds, talk_minutes)
    return f"""
# 本轮导播输入

## 直播时间

{live_progress}

## 本轮弹幕

{comments or '无'}

## 任务

请结合完整对话历史和本轮弹幕，设计接下来的三步推进步骤。只输出 Markdown 无序列表建议正文。
""".strip()


def build_host_user_prompt(
    *,
    comments: str,
    director_markdown: str,
    elapsed_seconds: float,
    talk_minutes: int = 15,
) -> str:
    live_progress = build_live_progress_context(elapsed_seconds, talk_minutes)
    return f"""
# 本轮主播输入

## 直播时间

{live_progress}

## 对应弹幕

{comments or '无'}

## 导播建议

{director_markdown}

## 任务

根据对话历史和本轮导播建议，写成一段可直接朗读的台词。弹幕有明确问题时优先回答；导播建议与商品信息冲突时以商品信息为准。只输出台词正文。
""".strip()


def build_audience_user_prompt(
    *,
    elapsed_seconds: float,
) -> str:
    return f"""
## 直播时间

当前商品已讲解 {elapsed_seconds:.1f} 秒。

## 任务

请输出一条观众弹幕。
""".strip()


def build_live_progress_context(elapsed_seconds: float, talk_minutes: int) -> str:
    total_seconds = max(60, talk_minutes * 60)
    progress = min(100, max(0, round(elapsed_seconds / total_seconds * 100)))
    if progress < 20:
        phase = "开场：建立需求与核心价值"
    elif progress < 75:
        phase = "中段：用差异化卖点、场景和答疑帮助决策"
    else:
        phase = "后段：引导选档、咨询或自然收口"
    return f"当前商品已讲解 {elapsed_seconds:.1f} 秒，计划讲解 {talk_minutes} 分钟，进度约 {progress}%。建议节奏：{phase}。"


def fallback_director_markdown(product: Product, recent_comments: list[ViewerComment]) -> str:
    highlights = product.highlights or [product.summary]
    use_case = product.use_cases[0] if product.use_cases else "实际业务场景"
    first_step = f"先讲：面向{product.audience[0] if product.audience else '需要相关能力的团队'}，用{product.summary}切入。"
    second_step = f"接着：结合{use_case}，讲清{highlights[0]}。"
    closing = f"收口：{product.cta or '引导观众按自身场景咨询或选择。'}"
    if recent_comments:
        first_step = f"先讲：回应弹幕“{recent_comments[-1].text}”，只按商品资料说明适用条件。"
    return "\n".join(f"- {item}" for item in [first_step, second_step, closing])


def fallback_host_text(product: Product, recent_comments: list[ViewerComment]) -> str:
    highlight = product.highlights[0] if product.highlights else product.summary
    use_case = product.use_cases[0] if product.use_cases else "实际业务场景"
    if recent_comments:
        return f"这位朋友问“{recent_comments[-1].text}”，{product.name}更适合{use_case}。{highlight}。"
    return f"如果你正要做{use_case}，{product.name}值得重点看。{highlight}。{product.cta}".strip()


def fallback_audience_comment(product: Product) -> str:
    pool = [
        f"{product.name}适合谁用？",
        "这个上手难不难？",
        "实际场景怎么选？",
        "和普通方案差别在哪？",
        "团队用合适吗？",
    ]
    if product.price_tiers:
        pool.extend(["这几个档位怎么选？", "哪个档位性价比高？"])
    return random.choice(pool)


def fallback_director_from_prompt(prompt: str) -> str:
    name = _prompt_product_name(prompt)
    return f"- 先讲：用{name}解决的具体需求切入。\n- 接着：选择商品资料中未重复的核心卖点和场景。\n- 收口：引导按实际配置或使用频率咨询。"


def fallback_host_from_prompt(prompt: str) -> str:
    name = _prompt_product_name(prompt)
    summary = _prompt_line_value(prompt, "一句话概括")
    highlight = _prompt_first_highlight(prompt)
    cta = _prompt_line_value(prompt, "收口话术")
    parts = [f"{name}值得重点看。", summary or highlight, highlight if summary else "", cta]
    return "".join(part for part in parts if part).strip()


def _prompt_product_name(prompt: str) -> str:
    match = re.search(r"^# ([^\n]+)$", prompt, flags=re.MULTILINE)
    return match.group(1).strip() if match else "这款产品"


def _prompt_line_value(prompt: str, label: str) -> str:
    match = re.search(rf"^- {re.escape(label)}：(.*)$", prompt, flags=re.MULTILINE)
    return match.group(1).strip() if match else ""


def _prompt_first_highlight(prompt: str) -> str:
    match = re.search(r"^## 卖点\n- ([^\n]+)", prompt, flags=re.MULTILINE)
    return match.group(1).strip() if match else ""
