# 多实体人格与记忆（SOUL & MEMORY）：设计规范与项目接入逻辑

> 本文件是一份**可移植的设计规格**，不绑定特定业务题材、编程语言或 Web 框架。
> 它与姊妹规范 [多实体LLM隔离与继承的设计规范与项目接入逻辑.md](./多实体LLM隔离与继承的设计规范与项目接入逻辑.md) 构成正交双层架构：
> - **模型路由层**（姊妹规范）：管「用哪个大脑」—— 命名档案池、主 LLM 继承、实体级模型与参数隔离。
> - **人格与记忆层**（本规范）：管「是谁 + 记得什么」—— 基于纯文本文件系统（`SOUL.md` / `MEMORY.md`）的多实体个性锚定、私有记忆隔离、生命周期管理与压缩演化。
>
> 两份规范既可独立按需引入，也可组合落地。文中所有实体名、目录名与预算数值均为参考基线。

---

## 0. 怎么用这份文档

### 0.1 按项目现状选读

| 项目现状 | 推荐阅读章节 |
|---|---|
| 从零设计多角色 / 多派系 / 多 Agent 长期个性与记忆系统 | 全读，按 §4 七步落地 |
| 已有固定角色卡，但跨会话/跨回合失忆、关系演进无法留存 | §1、§2.3、§3.2、§4 Step 2-4 |
| 多角色/多派系出现“全知视角穿帮”或人设越聊越像默认助手 | §1.2、§3.1、§3.3、§6.1 |
| 记忆不断追加导致 Token 爆炸、响应变慢或历史冲突 | §2.3、§3.2、§6.1 |
| 需要把记忆提炼无缝接入本地小模型/独立档案以省钱提速 | §3.2.3、姊妹规范 §5 |

### 0.2 一页架构速览

```
┌────────────────────────────────────────────────────────────────────┐
│  1. 公共基座层（所有实体只读继承）                                   │
│     WORLD.md（静态世界观/公共规则） + SHARED_MEMORY.md（公开历史）   │
└───────────────────────────────┬────────────────────────────────────┘
                                │ 公共背景注入
        ┌───────────────────────┴───────────────────────┐
        ▼                                               ▼
┌───────────────────────────┐             ┌──────────────────────────┐
│ 2. 实体灵魂层 (作者态资产) │             │ 3. 实体记忆层 (运行时态)  │
│    entities/实体A/SOUL.md │             │    .../实体A/MEMORY.md   │
│    entities/实体B/SOUL.md │             │    .../实体B/MEMORY.md   │
│                           │             │                          │
│    对 LLM 默认只读，防漂移 │             │    严格私密隔离，受控写入 │
└─────────────┬─────────────┘             └─────────────┬────────────┘
              └───────────────────┬─────────────────────┘
                                  ▼
┌────────────────────────────────────────────────────────────────────┐
│  4. 运行时认知装配器 (ContextAssembler)                             │
│     assemble(entity_id, save_id?) -> system_prompt + meta          │
└───────────────────────────────┬────────────────────────────────────┘
                                │ 每次调用独立装配，绝不跨实体串读
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│  5. 主对话/推演通道 ──(回合/会话结束，异步触发)──► 记忆提炼与压缩器   │
│                                                  (memory_summarizer)│
│                                                  可复用路由层小模型  │
└────────────────────────────────────────────────────────────────────┘
```

核心原则：**灵魂归静态资产，记忆归增量状态，装配归运行时**。

---

## 1. 核心概念与职责边界

### 1.1 四个核心概念

| 概念 | 一句话定义 | 它回答的问题 | 它**不**回答 |
|---|---|---|---|
| **公共基座** SharedBase | `WORLD.md` 与 `SHARED_MEMORY.md` | 所有实体共同知晓的世界设定、公共规则与公开大事件 | 单个实体的私密想法与偏见 |
| **实体灵魂** Soul (`SOUL.md`) | 实体的稳定人格定义文件 | 我是谁、我的价值观/立场、说话节奏、用词习惯、认知盲区与底线 | 随互动不断变化的近期事件 |
| **实体记忆** Memory (`MEMORY.md`) | 实体私有、随互动演化的长期记忆文件 | 在“我”的视角下发生过什么、我对他人的好感/怨恨、未兑现的承诺 | 其他实体私下密谋的事；模型连接参数 |
| **认知装配器** ContextAssembler | 纯函数式的 System Prompt 组装器 | 此刻调用实体 A，按什么顺序和预算把公共层 + 灵魂 + 记忆拼成上下文 | 底层请求发往哪个 URL/模型 |

### 1.2 越权表（禁止跨层耦合）

| 层次 | 允许持有 / 读写 | 只读引用 | 绝对禁止 |
|---|---|---|---|
| `SOUL.md`（静态资产） | 人类作者或显式演化流程编辑 | 运行时装配器、记忆提炼器 | **禁止 LLM 在常规对话/摘要中直接改写**（防人设漂移） |
| `MEMORY.md`（运行期状态） | 仅本实体的记忆提炼管线 + 人类手动纠偏 | 本实体的装配器 | **禁止实体 A 读取实体 B 的 `MEMORY.md`**（防全知串台） |
| 公共基座（`WORLD.md` / `SHARED_MEMORY.md`） | 世界裁判/系统事件管线/人类作者 | 所有实体的装配器 | 写入本应属于某实体私密的秘密或内心独白 |
| 模型档案池（姊妹规范） | 连接参数、采样参数 | 无 | 写入 `SOUL.md`、`MEMORY.md` 内容或路径耦合 |

### 1.3 双生命周期模式（必须显式选型）

不同项目里 `MEMORY.md` 的归属周期截然不同，接入前必须明确二选一（禁止混用导致串档）：

| 生命周期模式 | 适用场景 | `SOUL.md` 归属 | `MEMORY.md` 归属 | 重开新局 / 清空会话时 |
|---|---|---|---|---|
| **模式 A：持久陪伴型** (`persistent`) | 个人助手、长期陪伴角色、持续协作 Agent 团队 | 项目资产目录 | 全局用户运行目录（跨会话累积） | 清空单次聊天窗口不删 `MEMORY.md`；需显式“遗忘”才重置 |
| **模式 B：存档绑定型** (`save_scoped`) | 策略沙盘、派系博弈、跑团 TRPG、多周目叙事 | 项目资产目录（跨局复用） | 绑定到具体存档 `saves/<save_id>/` | 开新局自动生成空白 `MEMORY.md`；读档时自动恢复对应快照 |

---

## 2. 文件树契约与不变量

### 2.1 物理隔离的标准目录树

严格区分「可入库的作者态资产」与「必须入 `.gitignore` 的运行时态记忆」：

```text
project_root/
├── entities/                          # [作者态资产，可纳入版本库]
│   ├── WORLD.md                       # 公共世界观与底层法则（可选）
│   ├── 实体A/
│   │   └── SOUL.md                    # 实体 A 稳定人格（对 LLM 只读）
│   └── 实体B/
│       └── SOUL.md                    # 实体 B 稳定人格（对 LLM 只读）
│
└── runtime_data/                      # [运行时态，必须加入 .gitignore]
    ├── persistent/                    # 模式 A：持久陪伴型
    │   ├── SHARED_MEMORY.md           # 公共公开历史（可选）
    │   ├── 实体A/
    │   │   ├── MEMORY.md              # 当前生效私有记忆
    │   │   └── .snapshots/            # 滚动历史快照（用于回滚）
    │   └── 实体B/
    │       └── MEMORY.md
    │
    └── saves/<save_id>/               # 模式 B：存档绑定型
        ├── SHARED_MEMORY.md
        ├── 实体A/
        │   └── MEMORY.md
        └── 实体B/
            └── MEMORY.md
```

### 2.2 `SOUL.md` 标准分节契约

推荐保持在 **300 ~ 1200 字**（约 500 ~ 1800 tokens），短小精悍、高信息密度，禁止堆砌流水账背景：

```markdown
# SOUL: 实体A

## 身份锚点
- 名称与称谓：...
- 基础属性（防代词错认）：性别 / 阵营 / 职能

## 核心立场与价值观
- 最高优先级诉求：...
- 绝对底线 / 不可妥协项：...

## 表达习惯与语感
- 说话节奏与句长：...（如：惜字如金、偏爱反问、习惯用数据收尾）
- 高频口癖与禁词：...（明确列出“绝不会说的话”，防默认助手腔）

## 认知盲区与交互边界
- 信息边界：只了解自身职权/在场经历范围内的事，不具备上帝视角。
```

### 2.3 `MEMORY.md` 标准分节契约

严禁做成无结构的时间线流水账。必须带**元信息头 + 固定分节 + 硬字符预算**：

```markdown
---
entity_id: 实体A
save_id: default
updated_at: 2026-11-27T12:00:00+08:00
turn_count: 18
char_budget: 1800
---

## 核心关系与印象
- 对 [用户/实体B]：信任度偏低；曾在第 12 回合隐瞒物资缺口，目前保持警惕。

## 关键经历与主观事实
- [第 14 回合] 公开议会上否决了扩建提案，导致与派系 C 结怨。

## 未完承诺与当前执念
- 答应在下次寒潮前补齐燃料储备，尚未兑现。

## 近期交互摘要
- 最近一次沟通中同意暂缓表决，等待对方提交新方案。
```

字段与预算约束：
- `char_budget`：单实体 `MEMORY.md` 正文软上限（参考基线：`1200 ~ 2500` 中文字），超出 `80%` 时在下次提炼自动触发**压缩合并（Compaction）**，而不是无脑追加。
- **主观视角原则**：记忆条目必须记录**该实体视角下看到的事实与态度**，而非上帝视角的客观旁白。

### 2.4 安全、并发与隐私不变量

1. **原子写入 + 进程锁**：写入 `MEMORY.md` 时必须按 `(save_id, entity_id)` 加互斥锁，先写同目录临时文件 `MEMORY.md.tmp` 并刷盘，校验非空后再原子 `replace` 覆盖，防止程序崩溃写坏半截文件。
2. **滚动快照与非破坏性压缩**：
   - 每次覆写 `MEMORY.md` 前，将旧版备份至 `.snapshots/MEMORY.<timestamp>.md`（默认保留最近 `5 ~ 10` 份），一旦模型提炼出幻觉或误删关键记忆，可一键回滚。
   - **原始痕迹永不覆盖**：对于长会话/长局事件流，应将「只追加的原始事件日志（raw entries）」与「压缩摘要视图（`MEMORY.md` 或 compaction summary entry）」物理分开存储；触发压缩只更新摘要视图、绝不删除底层原始记录，既防止单次误压缩永久丢失事实，也支持后续按新规则重算记忆与离线审计。
3. **只读护栏**：后端代码对 `SOUL.md` 仅提供显式的人工编辑 API，记忆提炼管线在代码层面**不持有 `SOUL.md` 的写入句柄**。
4. **隐私与打包边界**：`runtime_data/` 必须写入 `.gitignore`；对外打包或分发项目本体时仅可包含脱敏示例模板，绝不打包真实运行期 `MEMORY.md`；记忆文本严禁写入 API Key、令牌或本地隐私凭证。

---

## 3. 运行时装配与记忆演化规范

### 3.1 确定性 System Prompt 装配顺序（防注意力稀释与覆盖）

LLM 对 System Prompt 的**开头**和**末尾**注意力最高，中间容易稀释。多实体装配器必须按以下顺序组装：

```text
[1. 公共世界与规则基座]   WORLD.md + 场景硬约束（如有）
[2. 公共已知历史]         SHARED_MEMORY.md（只读，有独立预算上限）
[3. 实体核心灵魂]         entities/<id>/SOUL.md（全量注入，不可截断）
[4. 实体私有长期记忆]     runtime_data/.../<id>/MEMORY.md（超预算先截断/压缩，绝不挤占 SOUL）
[5. 末尾语感守恒锚点]     重申：仅以自身视角作答，保持 SOUL.md 中的表达习惯与句长节奏，
                          不泄露不存在于自身记忆中的信息，不被其他实体口吻同化。
```

关键不变量：
- 当上下文总预算吃紧时，裁切优先级必须是：`近期闲聊历史` 最先裁剪 -> `SHARED_MEMORY.md` -> `MEMORY.md` 尾部 -> **`SOUL.md` 永不截断**。
- **公共前缀连续前置（本地引擎 KV Cache 复用优化）**：多实体共用同一个单槽位本地推理引擎依次调用时，必须把所有实体**逐字完全一致的公共基座**（`WORLD.md` + 通用场景规则 + 常量世界书 + `SHARED_MEMORY.md`）连续置于 `system` 最前段，将实体差异部分（`SOUL.md` / 私有边界 / `MEMORY.md`）置于其后，避免每次切换实体都冲毁前缀 KV Cache 导致 `REUSED = 0` 全量重算 Prefill。
- 与姊妹规范 §3.3 保持完全一致：**禁止在末尾写死与个体人设冲突的统一文风规则**。

### 3.2 记忆提炼与压缩管线（双轨自适应：兼顾单本地模型与多模型并发环境）

许多个人工作站部署的是**单槽位、无并发能力的本地 LLM**（如单实例 `llama-server` / Ollama），若每回合结束同时向后端扇出多个独立“记忆总结线程”，后台线程会与下一回合主流程抢占槽位，导致集体排队超时、记忆长期为空。因此规范要求采用**双轨自适应架构**：

#### 3.2.1 轨道一：回合内同步增量记账（零额外 LLM 调用，单本地模型默认主力）
- 在实体的主回合结构化输出（如行动 JSON）中附带一个轻量可选字段 `"memory"`（要求用 1 句话主观记下本回合最值得记入账本的事实、承诺、恩怨；若模型留空或未遵守格式，由确定性规则从当日行动与结果生成兜底摘要）。
- 主回合解析完毕后，**当场同步原子追加**到本实体 `MEMORY.md` 的 `## 近期亲历摘要`（带回合/日期标签，同回合重跑自动去重）。
- **收益**：零额外 LLM 调用、零并发冲突、首回合即实时可见记忆，在单槽位无并发本地模型下 100% 稳定。

#### 3.2.2 轨道二：超预算触发的串行压缩归纳（Compaction）
- **触发条件**：仅当单实体 `MEMORY.md` 正文长度达到 `>= 85% * char_budget`（或人工点击「立即整理记忆」、或会话/大阶段结束）时触发整篇归纳重写，将散落的近期条目合并去重、归入四节结构并淘汰久远琐事。
- **输入隔离与校验**：
  1. 仅向提炼器提供「该实体当前的 `MEMORY.md`」+「自上次压缩以来、**该实体在场/可见**的增量日志」。
  2. 要求输出完整的四节结构化 Markdown 并严格遵守 `char_budget`。
  3. 落盘前校验非空、包含二级标题、未超过硬长度上限（如 `1.2 * char_budget`）；若校验失败，**直接丢弃本次提炼并保留旧版 `MEMORY.md`**，绝不阻断主流程。
- **串行防拥堵纪律**：后台压缩任务必须经过**串行互斥锁（或单 Worker 队列）**逐个执行，严禁同一时刻为 N 个实体并发扇出 N 条压缩请求把单槽位本地模型打死。

#### 3.2.3 与模型路由层的原生联动（多 LLM / 混合云端环境自动升级）
若项目同时接入了 [多实体LLM隔离与继承的设计规范与项目接入逻辑.md](./多实体LLM隔离与继承的设计规范与项目接入逻辑.md)：
- 将记忆压缩器注册为独立职能实体：`entity_id = "memory_summarizer"`，默认低温度（`temperature = 0.2 ~ 0.3`）、关闭深度思考（`think = "off"`）。
- **单本地模型环境**：`memory_summarizer` 继承主模型，依赖轨道一实现零开销实时记忆 + 轨道二低频串行压缩，互不阻塞。
- **多 LLM / 本地+云端混合环境**：将 `memory_summarizer` 绑定至与主通道物理隔离的独立后端（如云端高速低价 API 或另一台本地小模型），即可享受零抢槽的后台异步提炼与压缩。

### 3.3 防全知泄漏与幻觉污染规则

1. **可见性过滤（Visibility Gate）**：喂给实体 A 的增量日志，必须先按 `entity_id in event.visible_to` 过滤。实体 A 未参与的私聊、密谋、其他派系内部会议，**物理上绝不进入实体 A 的提炼输入**。
2. **压缩与转换期发言者归因守恒**：在多实体对话历史格式转换（如映射到模型 API `user`/`assistant` 角色）或执行记忆压缩（Compaction）时，**严禁剥离或模糊发言者归属前缀**（必须明确区分人类用户、本实体与其他各实体）。一旦压缩过程抹掉说话人标记，极易引发多实体角色混淆、把别人的承诺记到自己头上或答非所问。
3. **事实 vs 推测标记**：提炼 Prompt 应要求对未证实的猜测显式标注“怀疑/猜测”，避免下一回合被实体当成铁证复述。
4. **零记忆优雅降级**：新实体尚无 `MEMORY.md` 时，装配器直接跳过记忆区块，不报错、不强行塞入“暂无记忆”废话。

---

## 4. 项目接入逻辑（七步落地清单）

### Step 1：确定生命周期模式与目录布局
- 明确项目采用 `persistent`（陪伴/助手）还是 `save_scoped`（沙盘/跑团/多存档）。
- 建立 `entities/<entity_id>/SOUL.md` 资产目录，将 `runtime_data/` 加入 `.gitignore`。

### Step 2：落盘认知存储模块（`persona_memory_store`）
实现以下最小接口集：
- `load_world()` / `load_shared_memory(save_id)`
- `load_soul(entity_id)` / `save_soul(entity_id, content)`（仅人工管理接口调用）
- `load_memory(entity_id, save_id)` / `save_memory_atomic(entity_id, content, save_id)`（含锁 + 校验 + 滚动快照）
- `list_memory_snapshots(entity_id, save_id)` / `rollback_memory(entity_id, snapshot_name, save_id)`
- `reset_memory(entity_id, save_id)`

### Step 3：接入运行时认知装配器（`ContextAssembler`）
- 找到所有构造实体 System Prompt 的入口，用 `assemble_system_prompt(entity_id, save_id, scene_rules?)` 统一替换原先散落的硬编码字符串拼接。
- 返回 `(system_prompt, context_meta)`，其中 `context_meta` 记录命中的文件、字符占用、是否触发预算告警。

### Step 4：接入异步记忆提炼与压缩管线
- 实现 `MemoryCompactor`，在回合/会话边界异步收集该实体可见的增量记录，调用提炼 LLM 生成新版 `MEMORY.md`。
- 若接入了模型路由规范，通过 `resolve_entity_config(store, "memory_summarizer")` 获取独立模型配置。

### Step 5：暴露管理与观测 REST API

| 方法与路径 | 用途 | 关键状态码 |
|---|---|---|
| `GET /api/entities/<id>/soul` | 读取实体 `SOUL.md` 原文与元信息 | `200` / `404` |
| `PUT /api/entities/<id>/soul` | 人类作者更新 `SOUL.md`（带非空与长度校验） | `200` / `400` |
| `GET /api/entities/<id>/memory` | 读取指定 `save_id` 下的 `MEMORY.md`、预算占用与快照列表 | `200` |
| `PUT /api/entities/<id>/memory` | 人类手动纠偏 `MEMORY.md`（走原子写 + 自动快照） | `200` / `400` |
| `POST /api/entities/<id>/memory/compact` | 手动触发一次记忆提炼/压缩 | `200` / `202` |
| `POST /api/entities/<id>/memory/rollback` | 回滚至指定历史快照 `{snapshot}` | `200` / `404` |
| `DELETE /api/entities/<id>/memory` | 清空/遗忘指定存档下该实体的记忆（仍先做快照） | `200` |

### Step 6：前端轻量化观测与纠偏 UI
- 实体详情/卡片内提供两个只读优先、可编辑的折叠抽屉：「灵魂（SOUL）」与「记忆（MEMORY）」。
- 记忆抽屉顶部展示：`已用字数 / 预算上限` 进度条、`上次更新时间`、`立即整理记忆`、`回滚快照` 按钮。
- 允许用户像编辑普通 Markdown 笔记一样随时删改实体记错的事实（纯文本方案的最大优势）。

### Step 7：编写零模型依赖的隔离测试并验收
使用 Mock 提炼函数与临时目录，1 秒内跑完 §6.2 全部验收条目。

---

## 5. 泛用场景映射表

| 应用场景 | 生命周期模式 | `WORLD.md` / `SHARED_MEMORY.md` | `SOUL.md` | `MEMORY.md` |
|---|---|---|---|---|
| **多角色社交 / 群聊** | `persistent` | 群规与群聊公开大事件 | 每个角色的性格、语癖、三观 | 每个角色对用户与其他角色的私密印象与约定 |
| **策略沙盘 / 派系博弈** | `save_scoped` | 时代背景、资源法则与公开议会决议 | 各派系意识形态、核心诉求、发言风格 | 各派系单局内的结盟账本、仇恨值与历史博弈记录 |
| **跑团 TRPG / 互动叙事** | `save_scoped` | 模组世界观与已公开线索 | NPC 性格、动机与秘密底线 | NPC 亲眼见过的玩家行为与好感演化 |
| **表里人格 / 心理博弈** | `persistent` 或 `save_scoped` | 共同经历的外部事实 | 表人格社交面具 vs 里人格真实动机 | 表人格记录体面措辞，里人格记录真实算计 |
| **多职能 Agent 团队** | `persistent` | 项目规范与架构决策日志（ADR） | 架构师/审计/文案各自的审查偏好与标准 | 各职能 Agent 沉淀的项目踩坑经验与用户偏好 |

---

## 6. 反模式与验收自检清单

### 6.1 常见反模式（踩坑对照）

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 允许 LLM 在对话后直接修改 `SOUL.md` | 跑十几轮后人设被默认安全腔/迎合腔稀释，性格崩坏 | `SOUL.md` 对 LLM 物理只读；只更新 `MEMORY.md` |
| 所有实体共用一份 `MEMORY.md` | 实体 A 脱口而出实体 B 的私密心理或密谋，全知穿帮 | 按 `entity_id` 物理分文件 + 增量输入做 `visible_to` 过滤 |
| 沙盘/游戏类项目把记忆做成全局持久化 | 重开新局后，派系还记着上一局的血海深仇 | 采用 `save_scoped` 模式，记忆目录强绑定 `save_id` |
| 每次对话结束无脑 append 追加，不做压缩 | 几十轮后 `MEMORY.md` 暴涨上万字，撑爆上下文并拖慢推理 | 设定 `char_budget` + 结构化分节 + 超限触发 Compaction |
| 提炼直接覆盖原文件且不做备份/校验 | 模型某次抽风输出空串或乱码，把几个月积累的记忆清零 | 落盘前做结构校验 + 先留 `.snapshots/` + 临时文件原子替换 |
| 把额外提炼 LLM 请求同步塞在主回复链路里 | 用户发完消息要等两次 LLM 调用，交互卡顿 | 常态在主输出附带 `memory` 字段零开销同步记账；独立压缩放后台 |
| 回合结束为 N 个实体同时开后台线程调 LLM 提炼 | 在单槽位无并发能力的本地 LLM 上与主流程抢槽超时，记忆长期为空 | 常态同步附带记账 + 仅超预算 85% 时走串行锁队列做 Compaction |
| 历史转换或压缩摘要时剥离发言者前缀标记 | 多实体混淆“谁说了什么”，把他人台词或用户指令错归到自身，引发角色串台 | 历史转换与压缩全程保留显式发言者归因（人类用户 / 本实体 / 实体名），绝不折叠为匿名流水账 |
| 触发记忆压缩时直接删除底层原始会话/事件记录 | 一旦压缩模型漏提关键事实，信息永久不可恢复、无法重算或审计 | 原始事件流保持 append-only 留存，压缩仅更新摘要视图并保留快照 |

### 6.2 必过验收测试清单

1. **私有隔离验收**：实体 A 与实体 B 分别写入不同 `MEMORY.md`；调用 `assemble(A)` 的输出包含 A 的灵魂与记忆，且**绝不包含** B 的任何记忆片段。
2. **只读保护验收**：运行记忆提炼与压缩管线后，校验 `SOUL.md` 的内容哈希与修改时间完全不变。
3. **存档隔离验收**（`save_scoped` 模式）：在 `save_1` 写入记忆后切换至 `save_2`，`save_2` 读取为空且互不污染；切回 `save_1` 记忆完整保留。
4. **原子写入与异常保底验收**：模拟提炼器返回空串或超长损坏文本时，旧版 `MEMORY.md` 毫发无损，不抛未捕获异常阻塞主流程。
5. **快照回滚验收**：连续更新两次 `MEMORY.md` 后调用 `rollback_memory`，内容精确恢复到上一版本。
6. **装配优先级验收**：当 `SOUL.md` 存在且 `MEMORY.md` 缺失时正常装配不报错；当记忆接近上限时，装配元数据正确上报预算占用率且永不截断 `SOUL.md`。

---

## 附录 A：最小可移植核心装配与原子写入骨架（Python 参考）

```python
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import threading

_FILE_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _get_lock(key: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _FILE_LOCKS[key] = lock
        return lock


def save_memory_atomic(
    memory_path: Path,
    new_content: str,
    max_snapshots: int = 8,
    min_chars: int = 10,
) -> bool:
    """校验、滚动快照并原子覆写单个实体的 MEMORY.md。"""
    text = (new_content or "").strip()
    if len(text) < min_chars:
        return False

    lock = _get_lock(str(memory_path.resolve()))
    with lock:
        memory_path.parent.mkdir(parents=True, exist_ok=True)
        if memory_path.exists():
            snap_dir = memory_path.parent / ".snapshots"
            snap_dir.mkdir(exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            shutil.copy2(memory_path, snap_dir / f"MEMORY.{ts}.md")
            snaps = sorted(snap_dir.glob("MEMORY.*.md"))
            for old in snaps[:-max_snapshots]:
                old.unlink(missing_ok=True)

        tmp_path = memory_path.with_suffix(".md.tmp")
        tmp_path.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp_path, memory_path)
        return True


def assemble_system_prompt(
    entity_id: str,
    entities_dir: Path,
    runtime_dir: Path,
    save_id: str | None = None,
    scene_rules: str = "",
    memory_char_budget: int = 2000,
) -> tuple[str, dict]:
    """按确定性优先级装配单个实体的 System Prompt，确保 SOUL 永不截断、实体间绝不串读。"""
    base_runtime = (runtime_dir / "saves" / save_id) if save_id else (runtime_dir / "persistent")

    world_text = _read_optional(entities_dir / "WORLD.md")
    shared_mem = _read_optional(base_runtime / "SHARED_MEMORY.md")
    soul_text = _read_optional(entities_dir / entity_id / "SOUL.md")
    private_mem = _read_optional(base_runtime / entity_id / "MEMORY.md")

    mem_truncated = False
    if len(private_mem) > memory_char_budget:
        private_mem = private_mem[:memory_char_budget].rstrip() + "\n...(记忆已达预算上限，待压缩)"
        mem_truncated = True

    sections: list[str] = []
    if world_text:
        sections.append(f"## 世界与公共背景\n{world_text}")
    if scene_rules.strip():
        sections.append(f"## 当前场景规则\n{scene_rules.strip()}")
    if shared_mem:
        sections.append(f"## 公共已知历史\n{shared_mem}")
    if soul_text:
        sections.append(f"## 你的核心身份与灵魂（最高准则）\n{soul_text}")
    if private_mem:
        sections.append(f"## 你的私人长期记忆（仅你所知）\n{private_mem}")

    sections.append(
        "## 表达与视角守恒\n"
        "请严格以自身视角与口吻回应：保持你的核心身份中的用词习惯、态度立场与句长节奏；"
        "只使用你已知或亲历的信息，不要被其他实体的语气同化。"
    )

    meta = {
        "entity_id": entity_id,
        "save_id": save_id,
        "has_soul": bool(soul_text),
        "memory_chars": len(private_mem),
        "memory_budget": memory_char_budget,
        "memory_truncated": mem_truncated,
    }
    return "\n\n".join(sections), meta


def _read_optional(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""
