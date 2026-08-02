from __future__ import annotations

import json
from pathlib import Path

from backend.config import PRODUCTS_FILE
from backend.schemas import PriceTier, Product


DEFAULT_PRODUCTS = [
    Product(
        id="dgx-spark",
        name="NVIDIA DGX Spark",
        category="AI 硬件",
        summary="桌面级 Grace Blackwell AI 超算，主打本地大模型开发、推理和微调。",
        detail=(
            "DGX Spark 是 NVIDIA 在 2025 年发布的桌面 AI 超算，核心是 GB10 Grace Blackwell Superchip。"
            "官方定位是把原本只在数据中心才能碰到的 Grace Blackwell 架构带到桌面，"
            "面向开发者、研究者、数据科学家和机器人方向用户。"
        ),
        highlights=[
            "GB10 Grace Blackwell Superchip，面向桌面形态优化",
            "最高 1,000 TOPS 级 AI 算力，适合推理与轻量微调",
            "128 GB 统一系统内存，利于大模型和多模态工作流",
            "NVLink-C2C 提供 CPU/GPU 一致性内存访问",
            "可在本地完成原型验证，也可平滑迁移到 DGX Cloud",
        ],
        use_cases=[
            "本地运行 20B 级别到更大的推理模型",
            "模型微调、Agent 工作流调试、RAG 和多模态原型",
            "机器人、视觉、语音、代码助手等桌面开发",
        ],
        audience=[
            "AI 开发者",
            "研究员",
            "想要本地算力的团队",
            "机器人和多模态项目负责人",
        ],
        cta="适合想把 AI 开发从云端拉回桌面的团队。",
        talk_minutes=15,
        talk_style="硬核但口语化，强调性能、桌面体验、迁移便利和场景价值。",
    ),
    Product(
        id="step-plan",
        name="阶跃星辰 Step Plan",
        category="AI 订阅",
        summary="面向 Coding 和 Agent 场景的一体化能力订阅方案，带标准接口、多模型智能路由和多模态能力。",
        detail=(
            "Step Plan 是阶跃星辰开放平台推出的智能体订阅方案，强调统一 Credit 额度体系、"
            "多模型智能路由、标准化接口和开箱即用的多模态能力。"
            "官方当前公开的四个档位是 Flash Mini、Flash Plus、Flash Pro、Flash Max。"
        ),
        highlights=[
            "统一 Credit 额度体系，按 Token 使用量换算",
            "支持所有旗舰模型和智能路由",
            "覆盖多款 MCP 工具",
            "多设备登录，适合团队共享",
            "最高档位可到 40000M Credits 月使用量",
        ],
        use_cases=[
            "Agent 编排、代码助手、工作流调度",
            "需要稳定模型配额的团队",
            "高频调用、多模型切换、多模态任务",
        ],
        audience=[
            "独立开发者",
            "日常重度用户",
            "专业团队",
            "企业或批量采购用户",
        ],
        price_tiers=[
            PriceTier(
                name="Flash Mini",
                badge="限时体验",
                credits="400M Credits / 月",
                notes=[
                    "新用户 15 天免费体验",
                    "支持所有旗舰模型和智能路由",
                    "更适合先试接口和验证工作流",
                ],
            ),
            PriceTier(
                name="Flash Plus",
                badge="主力日用",
                credits="1600M Credits / 月",
                notes=[
                    "适合日常开发和中等调用量",
                    "支持优先 API 速率",
                    "覆盖多款 MCP 工具",
                ],
            ),
            PriceTier(
                name="Flash Pro",
                badge="专业优选",
                credits="8000M Credits / 月",
                notes=[
                    "适合专业团队和高频 Agent 场景",
                    "多设备登录与优先技术支持",
                    "更宽裕的月度配额",
                ],
            ),
            PriceTier(
                name="Flash Max",
                badge="全能尊享",
                credits="40000M Credits / 月",
                notes=[
                    "适合高强度生产环境",
                    "高配额、多模型、多设备",
                    "更适合大型团队或企业级使用",
                ],
            ),
        ],
        cta="适合把 Coding 和 Agent 工程化落地的人群。",
        talk_minutes=15,
        talk_style="偏产品经理式讲法，强调场景、配额、路由和团队收益。",
    ),
]


def load_products() -> list[Product]:
    if PRODUCTS_FILE.exists():
        data = json.loads(PRODUCTS_FILE.read_text(encoding="utf-8"))
        return [Product.model_validate(item) for item in data["products"]]
    return DEFAULT_PRODUCTS.copy()


def save_products(products: list[Product]) -> None:
    PRODUCTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PRODUCTS_FILE.write_text(
        json.dumps({"products": [product.model_dump(mode="json") for product in products]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

