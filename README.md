<div align="center">

# SparkLive Digital Man

**面向 AI 产品讲解与直播演示的智能体数字人工作台**

FastAPI + React + WebSocket + StepFun + Live2D

</div>

![管理工作台截图](./docs/images/admin-dashboard.png)

SparkLive Digital Man 将商品资料、直播编导、主播话术、语音合成和数字人播放串成一个可操作的直播流程。它既可以作为本地演示工具，也可以作为接入真实弹幕源、TTS 和数字人渲染服务的工程起点。

## 亮点

| 能力 | 说明 |
| --- | --- |
| 直播编导 | 根据商品、直播进度和弹幕生成下一段讲解方向，并保留商品级对话历史。 |
| 实时播控 | 支持开始、暂停、恢复、切换商品、插入弹幕和强制播报。 |
| 异步管线 | 话术规划、TTS、数字人渲染和播放队列可并行衔接，并通过缓冲控制保持连续播放。 |
| 多数字人后端 | 支持 FlashHead、MuseTalk、Live2D 与 mock；不可用时自动回退。 |
| 前端体验 | 直播间提供预加载、自动重连、进度租约、弹幕和浏览器语音兜底。 |
| 可管理数据 | 商品和音色在本地 `data/` 中持久化，避免把本地数据或音频提交到 Git。 |

## 当前音色配置

![当前音色配置截图](./docs/images/voice-config.png)

本地运行时可从管理页查看和切换音色。音色资料、样本与来源路径均不会纳入仓库。

> 截图来自本机调试环境。公开部署前，请只使用已获得授权的肖像、音色和训练素材。

## 架构

```mermaid
flowchart LR
  A[商品资料 / 弹幕] --> B[直播引擎]
  B --> C[导播 Agent]
  C --> D[主播 Agent]
  D --> E[TTS]
  E --> F[数字人渲染]
  F --> G[播放队列]
  G <--> H[React 直播间]
  I[管理页] <--> B
```

后端将每个商品维护为独立会话，商品资料始终是模型回答的事实边界。前端通过 WebSocket 接收状态和媒体队列，通过播放事件推进服务端时间线。

## 快速开始

### 环境要求

- Python 3.11+
- Node.js 20+
- npm
- `ffmpeg`，仅在使用音色克隆时需要
- StepFun API Key，真实生成话术和 TTS 时需要

### 安装与运行

```bash
cp .env.example .env
# 编辑 .env，填写 STEPFUN_API_KEY

make backend-install
make frontend-install
make frontend-build
make run
```

启动后访问：

| 页面 | 地址 |
| --- | --- |
| 直播间 | `http://localhost:8000/` |
| 管理页 | `http://localhost:8000/admin` |

前端开发模式可在另一个终端启动：

```bash
cd frontend
npm run dev
```

Vite 会将 `/api` 与 `/ws` 代理到 `http://127.0.0.1:8000`。

## 数字人模式

| `AVATAR_BACKEND` | 行为 |
| --- | --- |
| `auto` | 依次尝试 FlashHead、MuseTalk 和 Live2D。 |
| `flashhead` / `musetalk` | 需要配置 `SPARKLIVE_STUDIO_ROOT` 和相应模型权重。 |
| `live2d` | 使用前端 Live2D 资源，不生成视频文件。 |
| `mock` | 不依赖模型，用于验证直播流程和页面联调。 |

项目使用的 Live2D Core 和 Mao 示例模型为第三方资源。其授权范围见 [`NOTICE`](NOTICE)；商用、修改或二次分发前请自行确认适用条款。

## 配置与数据边界

完整变量见 [`.env.example`](.env.example)。以下内容只属于本地环境，已由 [`.gitignore`](.gitignore) 排除：

- `.env`：API Key、模型路径和其他私有配置
- `data/`：商品编辑记录、音色配置和音色样本
- `runtime/`：生成的音频、视频、肖像派生资源和缓存
- `frontend/node_modules/`、`frontend/dist/`：依赖和构建输出

## 验证

```bash
make test
make frontend-build
```

后端测试覆盖会话隔离、播放时间线、缓冲、音色切换、提示词和 StepFun 消息构造。

## 项目结构

```text
backend/                 FastAPI 路由、直播引擎、渲染适配与单元测试
docs/                    直播编排、提示词设计与 README 截图
frontend/                React + Vite 前端
frontend/public/         Live2D 运行时资源
data/                    本地持久化数据（运行时创建，不提交）
runtime/                 音视频缓存（运行时创建，不提交）
```

相关设计文档：[`docs/live-agent-logic.md`](docs/live-agent-logic.md) 和 [`docs/live-prompt-system.md`](docs/live-prompt-system.md)。
