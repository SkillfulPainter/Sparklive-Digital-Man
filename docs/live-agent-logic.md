# 当前 Agent 逻辑

本文档只描述 Agent 的编排和上下文管理，不描述四个 Prompt 模块的具体文案。Prompt 文案见 [`docs/live-prompt-system.md`](./live-prompt-system.md)。

当前实现参考 OpenAI Agents SDK 的 Session 思路：一次直播商品对应一个会话；每次运行读取该会话的完整历史，然后只追加本轮输入和输出；切换商品时清空会话。当前项目使用 StepFun 的 Chat Completions 接口，因此在 `LiveProductConversation` 中实现同样的会话语义，没有把模型输出改成 Agents SDK 的结构化字段。

相关代码：

- `backend/main.py`：HTTP/WebSocket 入口
- `backend/engine.py`：直播循环、预生成、播放时间线和 Agent 编排
- `backend/conversation.py`：商品级会话和消息投影
- `backend/stepfun_client.py`：导播、主播、观众、TTS、音色复刻调用
- `backend/prompts.py`：四个 Prompt 模块、商品 Markdown 和兜底信息
- `backend/schemas.py`：接口和运行时数据结构

## 核心对象

`LiveEngine` 只有一个当前商品会话：

```text
LiveEngine
  current_product
  LiveProductConversation
    committed turns
    pending turns for prefetched segments
    unassigned viewer comments
```

`LiveProductConversation` 保存的每一轮只有三部分：

```text
本轮弹幕 -> 导播 Markdown -> 主播台词
```

会话历史没有“最近 N 条”的模型输入限制。`runtime.recent_comments` 仍然只是前端状态展示用的有限队列，不参与 Agent 历史构造。

## 一轮生成

正常的一轮按以下顺序执行：

1. 读取当前商品和当前商品 Markdown。
2. 如果到达弹幕时间，先生成一条模拟弹幕；模型失败时使用观众兜底。
3. 把尚未分配的弹幕一次性绑定到本轮。之后产生的弹幕属于下一轮，不会被插入当前导播请求。
4. 读取完整商品会话，调用导播 Agent。
5. 把本轮弹幕和导播输出作为主播的当前输入，读取主播完整会话，调用主播 Agent。
6. 形成一条待提交会话轮次，并继续执行 TTS、数字人渲染和片段缓冲。
7. 片段真正发布播放时提交该轮；如果片段在播放前被取消，则丢弃该轮并归还它绑定的弹幕。

导播不再沿用旧建议，也不再按“每 3 段”刷新。每个正常主播片段都对应一轮新的导播建议和主播回复。

## 两个 Agent 的历史投影

导播和主播共享同一组轮次，但因为 System Prompt 不同，发送给模型的 Chat Completions 消息各自投影。

导播看到的历史是：

```text
system: 导播 System Prompt
user:   当前商品 Markdown（固定前缀）
user:   本轮弹幕
assistant: 导播建议
user:   主播本轮回复
user:   下一轮弹幕
assistant: 下一轮导播建议
...
user:   当前新一轮弹幕与任务
```

主播看到的历史是：

```text
system: 主播 System Prompt
user:   当前商品 Markdown（固定前缀）
user:   对应弹幕 + 导播建议
assistant: 主播台词
user:   下一轮对应弹幕 + 导播建议
assistant: 下一轮主播台词
...
user:   当前新一轮导播输入
```

商品 Markdown 不放进每轮历史，而是每次请求都作为 System Prompt 后的第一个固定 User 消息。历史只追加新消息，保持请求前缀稳定，便于模型服务端进行 Prompt Cache。

## 会话边界

只切换商品时清空已提交会话：

- 手动切换商品
- 商品讲解时间结束后自动切换商品
- 保存商品后当前商品 ID 发生变化

以下操作只重置播放时间线，不清空已提交 Agent 会话：

- 暂停和继续
- 切换数字人后端
- 切换音色
- 完成音色复刻
- 保存商品但当前商品 ID 未变化
- 清理或替换待播片段

播放时间线重置时会取消未完成生成、清空待播片段，并丢弃尚未播放的 pending turns。已提交的历史继续保留。

## 预生成与顺序

为了保证直播不断流，`_ensure_prefetching()` 可以并行启动多个生成任务。但 `_plan_segment()` 使用规划锁按生成顺序运行，所以同一商品的 Agent 对话顺序稳定。

预生成轮次有两个状态：

- `pending`：片段已经生成并可能在待播缓冲中，后续规划可以看到它。
- `committed`：片段已经发布给前端播放，轮次正式进入商品会话。

这避免了被时间线重置取消的预生成台词进入后续对话，同时不会因为预生成而退回固定条数历史。

## 弹幕归属

外部弹幕由 `POST /api/comments` 写入当前商品会话的待分配列表。观众 Agent 产生的模拟弹幕也走同一入口。

每次导播开始前，待分配弹幕全部绑定到当前轮次并从待分配列表移除。导播输出、主播输出和这些弹幕一起成为一个 `ConversationTurn`。因此弹幕跟随对应的导播论述，不依赖“最近 8 条弹幕”或“每次附带固定数量”。

## 低缓冲兜底

当初始缓冲不足时，系统仍可以跳过网络模型调用，使用当前商品的动态导播兜底和主播兜底立即生成片段。这个兜底轮次仍然写入商品会话，后续模型可以看到它已经发生过。

模型调用失败时：

- 导播使用 `fallback_director_from_prompt(...)`
- 主播使用 `fallback_host_from_prompt(...)`
- 观众使用 `fallback_audience_comment(product)`

兜底只基于当前商品 Markdown 和本轮输入，不回退到固定商品或固定 Step Plan 文案。

## 强制播报

入口：`POST /api/control/force-line`。

主播强制播报不调用导播或主播模型，管理员输入直接用于 TTS 和数字人渲染，并作为一轮主播回复进入当前商品会话。它不会消费尚未分配的弹幕；这些弹幕会留给下一次正常导播。

导播强制备注只更新当前 UI 状态，不生成片段，也不改变 Agent 会话。

## 播放和前端同步

前端通过 `/ws/live` 接收：

- `state`：完整状态快照
- `comment`：新弹幕
- `segment_ready`：后台预生成完成的片段
- `segment`：当前正式播放片段
- `timeline_reset`：播放时间线重置
- `error`：后端错误

前端通过 `/api/playback/events` 上报 `started`、`position`、`ended`。后端使用 `playback_controller_id` 避免多个直播页同时推进同一条时间线。

## 后续修改入口

修改 Prompt 文案：先改 [`docs/live-prompt-system.md`](./live-prompt-system.md)，再同步 `backend/prompts.py`。

修改上下文规则：优先改 `backend/conversation.py` 的轮次和消息投影，再改 `backend/engine.py` 的生成与提交边界，并补充会话测试。

修改 Agent 调度：改 `LiveEngine._plan_segment()`。需要保留商品切换清空、预生成 pending/committed 和弹幕轮次归属这三个边界，避免重新引入固定条数历史。
