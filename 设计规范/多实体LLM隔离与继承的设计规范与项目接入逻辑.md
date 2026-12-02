# 多实体 LLM 隔离与继承：设计规范与项目接入逻辑

> 本文件是一份**可移植的设计规格**，不绑定特定业务题材、编程语言或 Web 框架。
> 目标：任何开发者或 AI Agent 在任意多智能体/多角色/多职能项目中读到本规范，都能直接按图索骥，把「命名 LLM 档案池 + 主 LLM 继承 + 实体级独立覆盖与隔离」完整、安全地接入现有或新建项目。
> 职责分工：本规范专注**算力与模型路由层**（用哪个大脑）；实体级的人格锚定与长期记忆（`SOUL.md` / `MEMORY.md`）由姊妹规范 [多实体人格与记忆（SOUL & MEMORY）设计规范与项目接入逻辑.md](./多实体人格与记忆（SOUL%20%26%20MEMORY）设计规范与项目接入逻辑.md) 定义；本机桌面客户端登录态复用与多账号池化接入由姊妹规范 [本机客户端登录态复用与多账号LLM池化接入的设计规范与项目接入逻辑.md](./本机客户端登录态复用与多账号LLM池化接入的设计规范与项目接入逻辑.md) 定义，三者正交解耦、可独立或组合落地。
> 文中所有实体名、档案名、模型名均为占位符（实体A / 档案X / 模型M），具体数值均为参考基线。

---

## 0. 怎么用这份文档

### 0.1 按项目现状选读

| 项目现状 | 推荐阅读章节 |
|---|---|
| 从零设计多角色 / 多派系 / 多职能 LLM 应用 | 全读，按 §4 七步落地 |
| 已有单一全局 LLM 配置，想升级为多实体隔离且不破坏旧接口 | §1、§2.1、§2.5、§3、§4 Step 1-4 |
| 已有独立调用，但出现配置误覆盖、删错正在使用的模型或 API Key 泄漏 | §2.2、§2.3、§2.4、§6.1 |
| 同一模型下多实体风格同质化、视角串台或称呼错乱 | §3.2、§3.3、§6.1 |
| 评估该模式还能应用在哪些新业务形态 | §5 |

### 0.2 一页架构速览

```
┌────────────────────────────────────────────────────────────────────┐
│  1. 模型档案池 (ProfilePool)                                        │
│     命名连接与默认生成参数：{"默认": {...}, "本地小模型": {...}, ...} │
└───────────────────────────────┬────────────────────────────────────┘
                                │ 引用（仅存档案名，不复制连接参数）
        ┌───────────────────────┴───────────────────────┐
        ▼                                               ▼
┌───────────────────────────┐             ┌──────────────────────────┐
│ 2. 主 LLM 指针            │             │ 3. 实体绑定表            │
│    main_profile = "默认"  │◄───继承─────│    entities[实体A]:      │
│                           │ (same_llm   │      same_llm: true/false│
│    全局默认兜底与一键切换  │  = true)    │      profile: "档案X"    │
└─────────────┬─────────────┘             │      temperature: 可选覆写│
              │                           │      max_tokens:  可选覆写│
              └─────────────┬─────────────┴─────────────┘
                            ▼
┌────────────────────────────────────────────────────────────────────┐
│  4. 运行时解析器 (Resolver)                                         │
│     resolve(entity_id, override?) -> (effective_config, meta)      │
└───────────────────────────────┬────────────────────────────────────┘
                                │ 每次调用独立解析，绝不跨实体复用对象
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│  5. 独立 LLM 调用通道 + 独立视角上下文 + 带归因的流式输出与报错      │
└────────────────────────────────────────────────────────────────────┘
```

核心原则：**配置归档案，路由归实体，解析归运行时**。

---

## 1. 核心概念与职责边界

### 1.1 四个核心概念

| 概念 | 一句话定义 | 它回答的问题 | 它**不**回答 |
|---|---|---|---|
| **模型档案** Profile | 一组命名的 LLM 连接与默认生成参数 | 如何连接某个模型服务（地址、密钥、模型名、默认温度/长度/思考开关） | 哪个角色或模块在使用它 |
| **主 LLM 指针** MainPointer | 指向某个档案名的全局默认索引 | 当实体未指定独立模型、或配置失效回退时，系统默认走哪套档案 | 实体自身的个性化微调 |
| **实体绑定** EntityBinding | 业务实体（角色/派系/职能节点）到档案的映射及局部参数覆写 | 该实体是继承主 LLM 还是独立指定档案；是否单独覆写采样参数 | 连接地址与 API Key 细节 |
| **运行时解析器** Resolver | 纯函数式的最终配置合成器 | 此刻调用实体 A，实际发往哪个 URL、带什么 Key、用什么参数 | 业务对话历史与人设内容 |

### 1.2 越权表（禁止跨层耦合）

| 层次 | 允许持有 | 只读引用 | 绝对禁止 |
|---|---|---|---|
| 业务实体定义（角色卡/派系表/流程节点） | 实体 ID、人设、规则、Prompt 模板 | 解析后的 `meta`（用于展示当前模型） | 硬编码 `base_url`、`api_key` 或具体模型名 |
| 模型档案池 | 连接参数、生成默认参数、扩展请求体 | 无 | 写入业务人设、System Prompt、实体列表 |
| 实体绑定表 | `same_llm`、`profile` 名称、允许覆写的生成参数 | 档案池中的有效档案名集合 | 复制存储 `base_url` / `api_key`（会导致改一处漏十处） |
| 对话/执行引擎 | 会话上下文、调度顺序、调用解析器 | `effective_config`、`meta` | 在多实体循环外缓存单一 `config` 共用 |

### 1.3 数据所有权与生命周期

| 数据类型 | 生命周期 | 修改者 | 隔离要求 |
|---|---|---|---|
| 模型档案池 | 跨会话/跨局持久保留，属于环境级资产 | 使用者 | 与业务存档物理隔离，清空会话或重开对局绝不影响档案 |
| 实体绑定表 | 跨会话持久保留，与实体 ID 弱关联 | 使用者 | 实体被移除时允许残留惰性记录；新增实体自动走默认继承，无需手动初始化 |
| 运行时有效配置 | 单次 LLM 调用生命周期 | 解析器即时生成 | 每次调用生成新字典副本，禁止就地修改缓存对象 |

---

## 2. 数据契约与不变量

### 2.1 存储介质选型

本模式与底层存储解耦，按项目体量二选一即可：

| 方案 | 适用场景 | 优点 | 注意事项 |
|---|---|---|---|
| **单 JSON 文件**（如 `llm_config.json`） | 轻中量应用、实体数 <= 50、零额外依赖偏好 | 直观易读、备份简单、天然兼容旧版 JSON | 必须加进程内线程锁（`RLock`），写入采用规范化全量覆写 |
| **SQLite 单库**（如 `config.db`） | 多并发、需强事务/审计时间戳、配置与引擎参数多表并存 | 天然原子事务、可按表物理隔离（`llm_profiles` / `entity_bindings` / `engine_settings`） | 需把 `.db` 加入 `.gitignore`，测试环境支持通过环境变量覆写库路径 |

### 2.2 标准数据结构（Schema v2）

```json
{
  "version": 2,
  "main_profile": "默认",
  "profiles": {
    "默认": {
      "base_url": "http://127.0.0.1:8080/v1",
      "api_key": "sk-no-key-required",
      "model": "local-model",
      "temperature": 0.8,
      "max_tokens": 1024
    },
    "云端推理": {
      "base_url": "https://api.example.com/v1",
      "api_key": "sk-xxxxxxxx",
      "model": "model-pro",
      "temperature": 0.6,
      "max_tokens": 2048
    }
  },
  "entities": {
    "实体A": {
      "same_llm": true,
      "profile": "默认",
      "temperature": null,
      "max_tokens": null
    },
    "实体B": {
      "same_llm": false,
      "profile": "云端推理",
      "temperature": 0.4,
      "max_tokens": null
    }
  }
}
```

字段约束说明：
- `profiles`：非空字典，键为档案名（去首尾空白、非空、建议上限 `40` 字符）。按项目需要可扩展 `think`、`timeout`、`retries`、`extra_body`、`fallback_profiles`（可选有序容灾回退档案名列表，仅在网络异常、限流或 5xx 故障时依次切换）等模型级参数。
- `main_profile`：必须存在于 `profiles` 的键集合中；若配置损坏导致不存在，读取时自动回退为 `profiles` 的第一个键。
- `entities[id]`（可按业务命名为 `characters`、`factions`、`agents` 等）：
  - **多剧本命名空间防撞车**：若项目支持多剧本/多场景切换，动态角色实体 ID 必须带剧本命名空间（如 `char:<scenario_id>:<char_id>`），而跨剧本固定职能节点（如 `narrator`、`chronicler`、`memory_summarizer`）使用全局键名；前端「实体 LLM 分配」页应将两者显式分两区展示，避免不同剧本生成同名 `char_1` 时互相覆盖绑定。
  - **可选能力槽位显式关闭**：对于非核心的辅助职能或扩展能力槽位（如联网检索、语音合成、多模态生图等），允许通过 `enabled: false`（或槽位显式置 `null`）关闭；运行时解析器返回禁用态，上游编排层必须据此**动态裁剪对应工具定义**，避免把不可用的空壳工具暴露给模型导致无效调用与报错循环。
  - `same_llm`：布尔值，**默认 `true`**。为 `true` 时无条件继承 `main_profile` 的连接与默认参数。
  - `profile`：字符串。仅在 `same_llm == false` 时生效；若指向已不存在的档案，运行时安全回退至 `main_profile`。
  - 可选覆写字段（如 `model`、`temperature`、`max_tokens`、`think`）：值为 `null` 或空串时表示**继承所属档案的值**；有值时做合法范围钳制（如 `temperature in [0.0, 2.0]`，`max_tokens in [1, 131072]`）并仅覆盖该字段。
  - **关键设计**：即使 `same_llm == true`（继承主接入点连接），仍允许对该实体单独覆写 `model` / `temperature` / `max_tokens` / `think`。这样单模型部署时可按实体调温，接入聚合网关或本机多模型池（如 `workbuddy://cn`）时，**每个区域只需保留 1 个主接入点档案**，不同实体即可直接通过 `model` 覆写自由切换该接入点下的全部上游模型，无需复制多个冗余档案。

### 2.3 安全与防误操作不变量

1. **新建防覆盖**：创建档案永远校验重名，重名直接拒绝（HTTP `409`），强制显式区分「更新已有档案」与「另存为新档案」。
2. **使用中锁定（防悬空引用）**：
   - 计算每个档案的占用列表 `usage[profile_name]`：包含 `"主 LLM"` 以及所有 `same_llm == false && profile == profile_name` 的实体名。
   - **删除保护**：`usage[name]` 非空时拒绝删除（HTTP `409`），并明确提示被谁占用；当档案总数 `<= 1` 时拒绝删除（HTTP `400`）。
   - **可选严格锁定**（高稳定性场景，如沙盘模拟）：正在使用中的档案同时禁止直接覆写，强制「另存为新档案 -> 一键切换」，彻底杜绝改坏线上/常用配置。
3. **密钥与隐私边界**：
   - 本地配置文件（`llm_config.json` / `config.db`）必须写入 `.gitignore`，禁止进入版本库。
   - **环境变量插值与静态加密**：配置档案中的 `api_key` 推荐支持 `${ENV_VAR}` 环境变量插值（配置文件零明文密钥）；若支持通过 Web UI 动态录入并持久化密钥，建议引入独立的实例密钥（优先读环境变量，未配置时首次启动自动生成并独立存放于运行数据目录如 `instance-secret.key`）对落盘密钥做静态加密，防止配置文件被误拷贝或备份时泄露明文。
   - 若前端无需回显明文 Key，公开读取接口应将非空 `api_key` 脱敏为占位掩码（如 `"••••••••"`）；保存接口收到掩码时保持原库中密钥不变，不覆盖为掩码字符串。
   - 日志、报错事件与前端可观测性标签中**严禁打印 `api_key`**。

### 2.4 平滑迁移与向后兼容契约

若项目原本只有一份扁平配置 `{base_url, api_key, model, temperature, max_tokens}`：
1. **读时自动升级**：加载时检测是否存在非空 `profiles` 字段；若不存在，自动将原扁平配置包装为 `{"version": 2, "main_profile": "默认", "profiles": {"默认": normalized_raw}, "entities": {}}`，无需人工跑迁移脚本。
2. **接口向下兼容**：
   - `GET /api/config` 在顶层保留主档案的扁平字段（`base_url`、`model`、`temperature`、`max_tokens` 等），同时附带 `version`、`main_profile`、`profiles`、`entities`、`resolved`、`usage`、`locked`。
   - `POST /api/config` 收到旧版扁平请求体时，仅更新当前 `main_profile` 对应档案，不破坏已有 `entities` 的独立绑定。

---

## 3. 运行时解析与调用隔离规范

### 3.1 确定性解析算法 `resolve(store, entity_id, binding_override=None)`

解析器必须遵循以下严格顺序，且无副作用：

1. 确定主档案名 `main_name`（若缺失则取 `profiles` 首项）。
2. 获取实体绑定 `binding`：
   - 若传入 `binding_override`（用于前端「测试未保存草稿」），优先规范化并使用它；
   - 否则从 `store.entities[entity_id]` 读取；
   - 若未配置，默认 `{same_llm: true, profile: main_name, temperature: null, max_tokens: null}`。
3. 计算生效档案名 `effective_profile`：
   - 若 `binding.same_llm` 为真，取 `main_name`；
   - 否则取 `binding.profile`；若该档案不在 `profiles` 中，强制回退为 `main_name` 并标记 `inherited = true`。
4. 浅拷贝 `profiles[effective_profile]` 作为 `effective_config`。
5. 遍历允许实体覆写的生成参数（`temperature`、`max_tokens` 等）：非 `null` 则覆写进 `effective_config`，并置 `has_param_override = true`。
6. 返回二元组 `(effective_config, meta)`，其中 `meta` 包含：
   `entity_id`、`same_llm`、`profile`、`main_profile`、`inherited`、`model`、`base_url`、`temperature`、`max_tokens`、`has_param_override`。

### 3.2 调用期隔离与可观测性

1. **禁止循环外复用配置**：多实体依次发言或并发执行时，必须在每个实体的执行体内部调用 `resolve(store, entity_id)`。
2. **事件与日志携带模型归因**：
   - 流式协议（SSE / WebSocket）的 `meta` 事件及持久化消息记录中，附带实际命中的 `profile`、`model`、`inherited`（若触发了容灾回退，须同时附带 `fallback_from` 标明原目标档案，禁止静默切模型）。
   - 调用失败抛出的 `error` 事件必须标明出错归属：`[实体名 / 档案名] 错误原因`，避免多实体混跑时无法定位是哪个模型挂了。
   - **容灾回退边界**：若档案声明了 `fallback_profiles`，仅允许在网络超时、上游限流（HTTP `429`）或服务端 `5xx` 时按序切换；业务校验失败、JSON 格式错误或客户端 `4xx` 鉴权/参数错误严禁触发盲目回退，以免掩盖真实配置缺陷。
3. **本地引擎自动绕过系统代理**：当 `base_url` 的主机名为 `localhost`、`127.*`、`::1` 或 `0.*` 时，HTTP 客户端应显式禁用系统代理，避免本机全局代理把本地模型（llama.cpp / Ollama / vLLM / LM Studio）请求劫持导致 502。
4. **单槽位/无并发模型兼容纪律**：本地单卡推理引擎往往不支持并发请求。当主交互实体与后台职能实体（如 `memory_summarizer`、`chronicle`）解析到**同一个本地 `base_url`** 时：
   - 严禁在同一回合结束后并发扇出多个后台 LLM 请求与主通道抢槽；
   - 后台职能任务必须通过**串行锁或单 Worker 队列**执行，且优先采用主回合顺带产出（零额外请求）或低频预算触发，确保既能在“本地 + 云端多 LLM”环境火力全开，也能在“单本地无并发 LLM”环境稳健运行。
5. **本地引擎思考开关协议对齐（防 `think="off"` 静默失效）**：
   - llama.cpp / Strata 等主流本地推理引擎通过请求体内的 `chat_template_kwargs: {"enable_thinking": false}` 控制思考链，**不识别顶层 `enable_thinking` 字段**；
   - 若直接传顶层字段，后台记账/摘要等工具实体即使配置了 `think="off"` 仍会输出上千 token 的思考链导致耗时暴涨；实体分配卡片应暴露 `think (auto/on/off)` 开关并按职能预填推荐 `temperature` / `max_tokens`（含思考链的交互实体建议 `max_tokens >= 4096` 防截断）。

### 3.3 多实体场景的上下文与语感隔离（防同化规范）

即使底层模型已物理隔离（或单模型多实体共用），如果上下文组织不当，仍会出现“所有实体说话像同一个人”的问题。必须同时满足：

1. **视角转换**：构造发给 `实体A` 的消息历史时：
   - `实体A` 自己的历史输出 -> `assistant`；
   - 其他实体的历史输出 -> `user`（带 `实体B：内容` 前缀），并合并连续同 `role` 消息以兼容严格 API。
2. **基础身份锚点**：在群组/多方场景的 System Prompt 中，列出其他成员时应附带防错认的基础标签（如性别、身份/派系），避免模型瞎猜人称代词并在上下文中集体传染。
3. **禁止末尾硬规则覆盖人设**：System Prompt 末尾具有最高注意力权重。切忌在群组公共规则里写死与个体人设冲突的风格指令（例如统一要求所有人“简短一两句”或“互相调侃”），应改为：**保持自身人设的说话方式、用词习惯与句长节奏，不要被其他成员的口吻同化**。
4. **人格与私有记忆装配联动**：若项目需要跨会话/跨回合保留实体个性与私有记忆，由认知层按 [多实体人格与记忆（SOUL & MEMORY）设计规范与项目接入逻辑.md](./多实体人格与记忆（SOUL%20%26%20MEMORY）设计规范与项目接入逻辑.md) 注入本实体的 `SOUL.md` 与 `MEMORY.md`，本路由层不感知具体文本内容。

---

## 4. 项目接入逻辑（七步落地清单）

### Step 1：明确项目中的「实体」边界
确定本项目中谁需要独立 LLM（单选或多选）：
- 角色（`characters`）
- 派系/团体（`factions`）
- 职能节点（`roles` / `stages`，如 `planner`、`writer`、`reviewer`）
- 统一在配置模块中抽象为 `entity_id`。

### Step 2：落盘配置存储模块（`config_store`）
实现以下最小接口集：
- `load_store()` / `save_store(store)`（含旧版扁平配置自动迁移 + 线程锁）
- `create_profile(name, config, set_main=False)`
- `update_profile(name, config)`
- `delete_profile(name)`（含锁定校验与至少保留 1 个档案校验）
- `set_main_profile(name)`
- `set_entity_binding(entity_id, binding)`
- `resolve_entity_config(store, entity_id, binding_override=None)`
- `build_public_config(store, entity_ids)`

### Step 3：接入后端调用链
- 找到所有发起 LLM 请求的入口（对话流、回合引擎、重新生成、后台总结任务）。
- 将 `cfg = load_config()` 替换为 `store = load_store()`，并在每个实体调用前执行 `cfg, meta = resolve_entity_config(store, entity_id)`。
- 将 `meta.profile` 与 `meta.model` 注入流式 `meta` 事件、错误归因消息与日志。

### Step 4：暴露管理与探测 REST API

| 方法与路径 | 用途 | 关键状态码 |
|---|---|---|
| `GET /api/config` | 获取完整视图（顶层兼容主档案扁平字段 + `profiles` + `entities` + `resolved` + `usage` + `locked`） | `200` |
| `POST /api/config` | 兼容旧版扁平更新主档案（或全量恢复） | `200` / `400` |
| `POST /api/config/profiles` | 新建命名档案 `{name, config, set_main?}` | `200` / `400` / `409`（重名） |
| `PUT /api/config/profiles/<name>` | 更新指定档案 `{config}` | `200` / `400` / `403`（若启用严格锁定） / `404` |
| `DELETE /api/config/profiles/<name>` | 删除未绑定档案 | `200` / `400`（仅剩 1 个） / `404` / `409`（使用中） |
| `POST /api/config/main` | 切换主 LLM 档案 `{name}` | `200` / `404` |
| `PUT /api/config/entities/<id>` | 保存实体绑定与覆写 `{same_llm, profile, model, temperature, max_tokens, think}` | `200` / `400` / `404` |
| `POST /api/config/test` | 三模式测连：按实体（支持草稿 `override`）/ 按档案（支持表单草稿）/ 扁平直测 | `200`（返回 `{ok, message, effective}`） |
| `POST /api/config/models` | 拉取端点在线可用模型列表（收到脱敏掩码时自动还原原库密钥，支持「拉取→选中→保存」） | `200`（返回 `{ok, models, message}`） |

### Step 5：构建双标签配置 UI
将原先单一的「LLM 设置」弹窗拆分为两个职责清晰的标签页：
1. **标签 1「主 LLM 与配置档案」**
   - 档案选择器下拉框 + 使用中状态角标（列出主 LLM / 绑定实体）+ `设为主 LLM` + `删除`（占用中自动置灰禁用）；
   - 另存为新档案输入行（名称输入框 + `存后设为主 LLM` 勾选框 + `另存为新档案` 按钮）；
   - 连接与默认生成参数表单 + `测试此档案连接` + `保存此档案`。
2. **标签 2「实体 LLM 分配」**
   - 顶部提供「刷新模型目录」按钮，进入标签时自动按各接入点档案加载可用模型列表；
   - 每个实体一张紧凑卡片：实体标识 + 当前生效模式角标（`主接入点：档案名` 或 `独立接入点：档案名`）+ 生效模型名；
   - 勾选框：`继承主接入点`（勾选时禁用接入点档案下拉框）；
   - 「选用模型」下拉框（无论是否继承主接入点均可独立选择）：首项为 `跟随接入点默认`，其余列出当前生效接入点下的实时模型目录（可附积分倍率与活动标签）；
   - 参数覆写输入：`Temperature（留空继承）`、`Max Tokens（留空继承）`、`思考模式`；
   - 卡片内联操作：`测试连接`（发送草稿 `override`，保存前即可验证通路）+ `保存`。

### Step 6：前端主界面轻量化可观测性
- 全局底栏/顶栏：展示 `主 LLM: <main_profile> (<model>)`。
- 实体列表：对使用独立档案的实体显示简洁角标；继承主 LLM 的实体保持干净不喧宾夺主。
- 会话/执行头部与消息气泡：展示实际命中的 `profile · model`，并提供一键直达「实体 LLM 分配」标签的快捷按钮。

### Step 7：编写零端口隔离测试并验收
使用测试客户端 + Mock 拦截 LLM 调用函数，覆盖 §6.2 的全部验收条目（无需依赖真实外网或本地模型即可在 1 秒内完成回归）。

---

## 5. 泛用场景映射表

只要把「实体」替换为对应业务概念，整套设计与代码可原样复用：

| 应用场景 | 主 LLM 承担职责 | 独立实体（Entity） | 典型隔离收益 |
|---|---|---|---|
| **多角色社交 / 群聊** | 默认聊天模型 | 每个角色 | 不同人物走不同模型或温度，文风天然分化 |
| **策略沙盘 / 派系博弈** | 领袖 / 主决策者 | 派系整体或各独立派系 | 领袖用强推理模型，派系用高速低成本模型 |
| **跑团 TRPG / 互动叙事** | 世界裁判 / 旁白（GM） | 各 NPC / 阵营 | GM 低温严谨守规则，NPC 高温生动有个性 |
| **表里人格 / 心理博弈** | 公开台词通道 | 内心独白 / 隐藏动机通道 | 同一角色稳定演出口是心非的层次感 |
| **多模型红蓝评审团** | 主笔 / 总结裁判 | 架构、安全、体验、反方席位 | 跨模型家族互审，打破单模型同源盲区 |
| **Agent 职能流水线** | 核心规划节点 | 摘要、记忆压缩（如 `memory_summarizer`）、格式化、翻译节点 | 高频低难度节点切本地小模型，显著降本提速（天然承接姊妹规范的后台记忆提炼） |
| **混合隐私边界系统** | 通用云端强模型 | 涉及私密记忆/未公开创作的实体 | 敏感实体锁定本地离线档案，数据不出本机 |
| **模型 A/B 竞技场** | 基线对比模型 | 多个同人设不同档案的分身 | 同一输入并发/依次输出，直观盲测模型表现 |

---

## 6. 反模式与验收自检清单

### 6.1 常见反模式（踩坑对照）

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 在实体表里直接复制一份 `base_url` / `api_key` | 换一次 Key 或端口要逐个修改所有角色，极易漏改 | 实体只存 `profile` 名称指针，连接信息唯一真相源在 `profiles` |
| 允许删除正在被实体引用的档案 | 聊天/推演中途报配置缺失，或静默切错模型 | 删除前校验 `usage`，非空拒绝返回 `409`；解析器仍保留回退兜底 |
| 整轮多实体循环前只读一次 `config` | 所有角色实际共用主配置，隔离形同虚设 | 循环体内按 `entity_id` 逐个 `resolve_entity_config` |
| 测试连接只测全局配置，不测实体草稿 | 角色配置错参数要保存后发消息才报错 | `/api/config/test` 支持 `{entity, override}`，保存前即可实测 |
| 群聊末尾规则硬塞统一文风限制 | 覆盖角色卡人设，多模型也像同一个人 | 末尾强调保持各自人设的表达习惯与句长，显式对抗风格同化 |
| 多实体共用单槽位本地模型时并发扇出后台任务 | 后台摘要/观察线程与主流程抢占唯一槽位，集体排队超时丢结果 | 共享本地端点时后台任务强制串行排队，常态记忆随主回合零额外请求落盘 |
| 传顶层 `enable_thinking: false` 试图关闭本地模型思考 | llama.cpp / Strata 忽略顶层字段，后台工具实体仍狂吐上千思考 token，单回合拖慢数倍 | 使用 `chat_template_kwargs: {"enable_thinking": false}`，并在实体卡片暴露 `think` 开关 |
| 多剧本项目中用裸 `char:<id>` 存实体绑定 | 不同剧本均生成 `char_1` 时互相覆盖独立模型绑定 | 动态角色键名必须带剧本命名空间 `char:<scenario_id>:<char_id>`，UI 区分全局职能与当前剧本角色 |
| 辅助能力未配置或已禁用时仍向模型注册对应工具 | 模型反复尝试调用不可用工具并连续报错，浪费回合与 token | 解析器对禁用槽位返回关闭态，编排层动态裁剪对应工具定义 |
| 在配置文件或数据库中以纯明文存储 Web UI 录入的密钥 | 备份存档或迁移配置目录时极易造成 API Key 泄露 | 优先支持 `${ENV_VAR}` 插值；UI 动态录入的密钥使用独立实例密钥静态加密落盘 |

### 6.2 必过验收测试清单

1. **旧配置迁移**：仅存在旧版扁平配置时，读取自动升级为 `默认` 档案，顶层旧字段仍兼容，所有实体默认继承主 LLM。
2. **档案 CRUD 与保护**：新建档案成功；重名返回 `409`；正在被主 LLM 或独立实体使用的档案删除返回 `409`；解除引用后可正常删除；仅剩 1 个档案时拒绝删除。
3. **主档案切换联动与隔离**：切换 `main_profile` 后，所有 `same_llm=true` 实体自动跟随新主档案（且保留其自身 `temperature`/`max_tokens` 覆写）；`same_llm=false` 的独立实体不受任何影响。
4. **同轮多实体真实路由隔离**：同一轮调用中，实体 A（继承主 LLM）与实体 B（独立档案 + 覆写参数）实际发出的请求参数完全分离，且返回的 `meta` 事件准确标注各自 `profile` 与 `model`。
5. **草稿测连**：传入未保存的 `override` 测连，命中草稿解析后的目标模型，不污染磁盘配置。
6. **异常归因**：某独立实体连接失败时，错误事件准确携带该实体名与档案名，不误报主档案。

---

## 附录 A：最小可移植核心解析骨架（Python 参考）

```python
def resolve_entity_config(store, entity_id=None, binding_override=None):
    """确定性解析单个实体的最终有效 LLM 配置与元信息。"""
    profiles = store["profiles"]
    main_name = store["main_profile"]
    if main_name not in profiles:
        main_name = next(iter(profiles))

    if binding_override is not None:
        binding = binding_override
    elif entity_id and entity_id in store.get("entities", {}):
        binding = store["entities"][entity_id]
    else:
        binding = {"same_llm": True, "profile": main_name, "temperature": None, "max_tokens": None}

    same_llm = bool(binding.get("same_llm", True))
    target_profile = main_name if same_llm else (binding.get("profile") or main_name)
    if target_profile not in profiles:
        target_profile = main_name
        same_llm = True

    effective = dict(profiles[target_profile])
    has_override = False
    for key in ("temperature", "max_tokens"):
        val = binding.get(key)
        if val is not None and val != "":
            effective[key] = val
            has_override = True

    meta = {
        "entity_id": entity_id,
        "same_llm": same_llm,
        "profile": target_profile,
        "main_profile": main_name,
        "inherited": same_llm,
        "model": effective.get("model", ""),
        "base_url": effective.get("base_url", ""),
        "has_param_override": has_override,
    }
    return effective, meta
```
