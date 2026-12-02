# 本机客户端登录态复用与多账号 LLM 池化接入：设计规范与项目接入逻辑

> 本文件是一份**可移植的设计规格**，提炼自 `dsh-connect-workbuddy` 的工程实践，不绑定特定业务题材、宿主框架或编程语言。
> 目标：任何开发者或 AI Agent 在任意需要复用本机已登录 AI 客户端（如 WorkBuddy 国内版/国际版或其他同类桌面端）来构建内置 LLM 池的项目中读到本规范，都能按图索骥，安全、合规、稳健地完成「只读凭据发现与静态解密 → 动态上游目录与倍率感知 → 多账号池排序与自动换号 → 标准 OpenAI 协议桥接」的完整接入。
> 职责分工：本规范专注**上游凭据复用、协议适配与账号池容灾层**；项目内部「多实体 → 命名档案」的路由与隔离由姊妹规范 [多实体LLM隔离与继承的设计规范与项目接入逻辑.md](./多实体LLM隔离与继承的设计规范与项目接入逻辑.md) 定义，两者正交解耦、天然对接。
> **开箱即用参考实现**：同目录随附完全业务无关的纯 Python 参考实现母版 [workbuddy_pool.py](./workbuddy_pool.py)（仅依赖 `httpx` + `cryptography`，零密钥、零项目硬编码）。新项目可直接将其原样拷贝至后端目录，跳过 §7 的 Step 1–3，仅补全 Step 4–6 的轻量胶水代码即可完成接入。
> 安全前提：本模式仅复用**用户本机已有登录态**，不提供账号、不共享凭据、不绕过计费；所有真实 Token 严禁落盘到项目配置文件、严禁进入前端或日志。

---

## 0. 怎么用这份文档

### 0.1 按项目现状选读

| 项目现状 | 推荐阅读章节 |
|---|---|
| 从零设计内置 LLM 池并复用本机桌面端登录态 | 全读，按 §7 七步落地 |
| 已有 `profiles` 多实体架构，想无缝接入本机 WorkBuddy 作为模型池 | §1、§2、§3、§5、§7 Step 1-5 |
| 多账号并存，需要自动选号、临期积分优先与限流自动换号 | §4 |
| Windows 出现加密凭据读不出、闪黑框或配置写入静默丢失 | §2.3、§6 |
| 上游接口报 `11128` 渠道校验或 `429` 限流分类不准 | §3.2、§4.3 |

### 0.2 一页架构速览

```
┌─────────────────────────────────────────────────────────────────────────┐
│  1. 凭据发现与只读隔离层 (CredentialStore + AtRestDecryptor)              │
│     • 只读扫描桌面端 auth 目录（多平台候选 + 环境变量覆写）                │
│     • 加密信封 ($wbEncrypted) 运行时向已安装 App 现取密钥并进程内缓存     │
│     • 按凭据域名严格划分区域栈（cn / global），零修改桌面端原始文件       │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ 内存态只读 Credential
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  2. 上游目录与能力发现层 (CatalogClient)                                 │
│     • 以 App 身份读 /v3/config：拉取模型列表、实时积分倍率、活动与窗口    │
│     • 失败时按区域安全降级，绝不写死过时模型名与费率                      │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ 动态模型元数据
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  3. 多账号池与故障转移层 (AccountPool + ErrorClassifier)                 │
│     • 成员显式授权；五级全序排序（可用→临期先花→高积分→晚过期→ID）        │
│     • 精细失败分类：账号级故障自动换号重试，请求级 400 立即止损           │
│     • 观测态（冷却/限流恢复时间）与用户草稿态物理隔离                     │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ 选定可用账号 + 规范化请求头/体
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  4. 协议桥接层 (Loopback Shim 或 进程内 Scheme 适配器)                   │
│     • 对下游暴露标准 OpenAI 协议（或 workbuddy://<region> 内部协议）      │
│     • 真实 Token 留在进程内存，配置档案零明文密钥                         │
└───────────────────────────────┬─────────────────────────────────────────┘
                                ▼
             对接姊妹规范《多实体 LLM 隔离与继承》的 ProfilePool
```

核心原则：**桌面文件只读，密钥仅驻内存，目录实时拉取，故障按类换号，下游零感接入**。

---

## 1. 核心概念与职责边界

### 1.1 五个核心模块

| 模块 | 一句话定义 | 它回答的问题 | 它**不**回答 |
|---|---|---|---|
| **凭据发现器** CredentialStore | 只读扫描本机桌面端与私有凭据库，按域名分区 | 本机有哪些区域的已登录账号、凭据是否过期 | 本次请求该用哪个账号 |
| **静态解密器** AtRestDecryptor | 运行时向本机已安装桌面 App 询问字段密钥并解开 AES-256-GCM 信封 | 如何把加密字段还原为内存明文 | 密钥如何持久化（严禁持久化） |
| **目录客户端** CatalogClient | 按正确客户端身份拉取上游模型目录与实时积分倍率 | 当前区域有哪些可用模型、各自倍率与上下文上限 | 哪个业务实体绑定哪个模型 |
| **账号池调度器** AccountPool | 维护成员健康观测、全序排序与可重试故障的自动换号 | 此刻优先派单给哪个账号、失败后要不要换下一个 | 具体业务 Prompt 内容 |
| **协议桥接层** Bridge / Shim | 补齐上游必需请求头与消息约束，对外提供 OpenAI 兼容入口 | 如何把标准 OpenAI 请求安全转发到上游网关 | 多实体绑定关系与人设 |

### 1.2 越权表（禁止跨层耦合）

| 层次 | 允许持有 | 只读引用 | 绝对禁止 |
|---|---|---|---|
| 业务配置（`llm_config.json`） | 档案名、区域协议（如 `workbuddy://cn` 或回环 URL）、模型名、采样参数 | 无 | 写入真实 `accessToken` / `refreshToken` 或用户手机号 |
| 凭据发现器 | 候选路径表、内存解密结果、区域映射 | 桌面端 auth 文件 | 写入、覆盖或删除桌面端 App 自己的认证文件 |
| 静态解密器 | 进程内密钥缓存、失败冷却时间戳 | 本机 App 可执行路径 | 将字段密钥写入磁盘或打印到任何日志 |
| 账号池调度器 | 运行时健康观测（冷却截止时间、最近错误类）、排序策略 | 池成员列表与积分只读快照 | 自动修改用户的手动默认账号选择；对未勾选账号发起扣费操作 |
| 前端 UI | 脱敏账号标签（昵称/掩码 ID）、余额、冷却状态、模型与倍率 | 后端只读状态接口 | 接收、缓存或回显真实 Token |

---

## 2. 凭据发现、只读隔离与静态加密解包规范

### 2.1 双区域严格隔离

不同区域的网关、模型目录、计费账本与 Token **互不通用**（将国际版 Token 发往国内网关会直接返回 401）。必须按凭据中的 `domain` 严格分栈：

| 区域标识 | 匹配域名 | 对话网关基址 | 计费/配置基址 |
|---|---|---|---|
| `global`（国际版） | `workbuddy.ai`、`*.workbuddy.ai`、`codebuddy.ai`、`*.codebuddy.ai` | 按域名：`https://www.codebuddy.ai` 或 `https://www.workbuddy.ai` | 同对话网关 |
| `cn`（国内版） | `www.workbuddy.cn`、`www.codebuddy.cn` 及其他国内域（兜底） | `https://copilot.tencent.com` | `https://www.codebuddy.cn` |

- **严格导入门禁**：自动读取本机桌面文件时允许将未知域名兜底归入 `cn`；但外部导入凭据时必须使用严格域名白名单，无法识别的域名直接拒绝并计入「已跳过」。
- **单区可独立开关**：若某区域本机无账号或被用户显式关闭，该区域不暴露模型、启动时不发探测请求，避免无意义报错。

### 2.2 多平台凭据目录候选（只读）

优先级：`环境变量显式指定（如 WORKBUDDY_AUTH_FILE）` > `平台默认桌面端 auth 目录`（同级备份文件一并扫描）。

| 平台 | 默认候选目录（按顺序） |
|---|---|
| **Windows** | 优先 `%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth` 与 `%APPDATA%\CodeBuddyExtension\Data\Public\auth`；环境变量未设或为空白串时回落 `<home>\AppData\Local\...` 与 `<home>\AppData\Roaming\...` |
| **macOS** | `~/Library/Application Support/CodeBuddyExtension/Data/Public/auth` |
| **Linux** | `${XDG_CONFIG_HOME:-~/.config}/CodeBuddyExtension/Data/Public/auth` |

- **兼容两种 JSON 结构**：嵌套结构 `{"auth": {...}, "account": {...}}` 与扁平结构。
- **隐私裁剪**：只读取运行与展示必需字段（`accessToken`、`refreshToken`、`uid`、`domain`、`enterpriseId`、`nickname`、`expiresAt`），**绝不读取也不展示 `phoneNumber` 等敏感字段**。
- **扫描共享窗口**：页面打开或并发初始化时，为防止一次请求触发多次重复磁盘扫描，可引入短时间窗口（如 `1000ms`）复用同一次扫描结果；任何显式刷新或写入立即失效该窗口。

### 2.3 静态加密字段（`$wbEncrypted`）解包规范

新版桌面端（5.6.0 起）将 `accessToken`、`refreshToken`、`nickname` 包装为加密信封：

```json
{
  "$wbEncrypted": 1,
  "envelope": "<base64 编码的 JSON: {suite, keyId, nonce, authTag, ciphertext}>"
}
```

解包必须严格遵循以下协议（严禁内置硬编码密钥副本）：

1. **向本机已安装 App 现取载荷**：
   - 定位本机桌面端可执行文件：优先环境变量 `WORKBUDDY_APP_EXECUTABLE` → Windows 候选（`%LOCALAPPDATA%\Programs\WorkBuddy\WorkBuddy.exe`、`%LOCALAPPDATA%\WorkBuddy\WorkBuddy.exe`、`WorkBuddyAI` 对应路径、`Program Files`）→ Windows 卸载注册表回退（`HKCU`/`HKLM`/`WOW6432Node` 的 `Uninstall` 键 `DisplayIcon`/`InstallLocation`）；macOS 读 bundle `Info.plist` 的 `CFBundleExecutable`（真实值通常为 `Electron`，须校验 `CFBundleIdentifier` 防误启动）。
   - 以环境变量 `ELECTRON_RUN_AS_NODE=1`、无 stdin、硬超时（如 10s）、**Windows 必须隐藏控制台窗口**启动子进程，调用内置原生绑定 `process._linkedBinding('electron_browser_workbuddy_storage').loggerGet()` 获取 JSON 载荷。
2. **密钥与 `keyId` 派生**：
   - 取出载荷中的 `atRestSecretKey`（base64 字符串）。
   - `key = SHA256(utf8_bytes(atRestSecretKey))`（**必须哈希字符串本身，而非 base64 解码后的字节**）。
   - `keyId = hex(SHA256(key))[0:16]`。校验与信封 `keyId` 一致，不匹配直接报错，绝不降级输出残缺 Token。
3. **AES-256-GCM 认证解密**：
   - 构造字段级 AAD（`WB-AAD\0` + `0x01` + len_prefixed(`"WBEV1"`) + len_prefixed(`"sym-v1"`) + uint32_be(`suite`) + len_prefixed(`keyId`) + `0x02` + `0x00` + `0x00`，其中 `len_prefixed` 为 4 字节大端无符号长度 + UTF-8 字节）。
   - 使用 12 字节 `nonce`、16 字节 `authTag` 解密 `ciphertext` 得到 UTF-8 明文。
4. **内存缓存与失败冷却（防子进程风暴）**：
   - 派生后的 `key` 仅缓存于进程内存，**绝不落盘、绝不打印日志**。
   - **同时缓存失败结果**（如 TTL 30s~60s）：当目标机器未安装桌面端时，严禁在逐文件扫描期间重复派生注册表查询或 Electron 子进程。

---

## 3. 上游网关协议对齐与目录发现

### 3.1 通道身份分离（目录 vs 对话）

上游网关按 `User-Agent` 区分客户端通道，返回内容存在实质差异：

| 请求类型 | 端点 | 必需 `User-Agent` | 关键原因 |
|---|---|---|---|
| **模型目录与活动** | `GET /v3/config`（国内失败降级 `/v2/enterprises/personal/models`） | **App 身份**：`WorkBuddy/<app> WorkBuddy/<app> CLI/<cli>` | CLI 身份返回的是严格子集，缺失活动促销与部分完整模型元数据 |
| **对话推理** | `POST /v2/chat/completions` | **CLI 身份**：`CLI/<cli> CodeBuddy/<cli>` | 会话身份三元组、计费与限流规则绑定在 CLI 通道上 |
| **Token 刷新** | `POST /v2/plugin/auth/token/refresh` | CLI 身份 + `X-Refresh-Token` + `X-Auth-Refresh-Source: workbuddy` | `X-Refresh-Token` 仅允许出现在刷新接口 |
| **余额查询（只读）** | `POST /v2/billing/meter/get-user-resource` | `Authorization: Bearer <token>` + `X-User-Id` / `X-Domain` | 只读不扣费；企业席位需带 `X-Enterprise-Id` / `X-Tenant-Id` |

### 3.2 对话接口门禁与必需请求头

向 `/v2/chat/completions` 发起请求必须同时满足两道门禁，否则会触发 `HTTP 400 / 业务码 11128`：

1. **会话身份三元组（每请求现生成、互不相同）**：
   - `X-Conversation-ID`
   - `X-Conversation-Request-ID`
   - `X-Conversation-Message-ID`
   - 同步携带基础身份头：`Authorization: Bearer <accessToken>`、`X-Product: SaaS`、`X-Requested-With: XMLHttpRequest`、`Origin` / `Referer`；用户/企业/域三连缺失时显式发送 `X-No-User-Id: 1` / `X-No-Enterprise-Id: 1` / `X-No-Department-Info: 1`。
2. **首条消息必须为 `system`**：
   - 若调用方传入的 `messages` 列表为空或首条不是 `role: "system"`，桥接层必须自动在头部补一条极简占位 `{"role": "system", "content": "You are a helpful assistant."}`，避免被网关安全策略拦截。
   - 避免在 `system` 开头出现第三方竞品客户端的固定自我介绍指纹。
3. **强制流式传输（`stream: true`）**：
   - WorkBuddy 网关不支持非流式对话请求（传入 `stream: false` 会直接返回 `HTTP 400 / code 11101: Non-stream chat request is currently not supported`）。
   - 即使下游调用方需要同步完整文本，桥接层也必须向网关发送 `stream: true`，再在桥接层消费 SSE 事件流并拼装 `delta.content` / `delta.reasoning_content` / `finish_reason` 返回。

### 3.3 动态目录解析原则

- **零硬编码模型名与倍率**：每次刷新从 `/v3/config` 的 `data.models`（结合 `data.agents` 中 `name == "cli"` 的清单，剔除 `auto` 等路由占位 ID）动态提取模型 `id`、显示名、积分倍率（兼容 `"x0.29"` / `"x0"` 字符串与数值形态）、上下文上限、最大输出，以及同文档内附带的 `modelPromotions` / `modelTiers` 只读活动标签（如 `[限时免费]`、`[夜间折扣]`、`[订阅优先]`）。
- **保留已选模型**：刷新目录时若用户当前绑定的模型被上游从默认列表摘除但文档仍存在，应保留该条目避免运行中会话突然断裂。
- **能力不猜原则**：原生多模态图片输入、可关闭思考（`off`）等能力以实测核验表为准；上游未明确或实测拒绝的选项默认关闭，不盲目放行。

---

## 4. 多账号池排序、显式授权与故障自动换号规范

### 4.1 显式授权与状态隔离

- **显式入池**：本机存在登录态不等于授权扣费。批量动作（测试/签到）对空池必须直接拒绝，绝不退化为「对全部账号执行」。
- **手动选择不被改写**：开启账号池时，请求路由由运行时排序覆盖决定，**不覆盖**用户保存的手动默认账号；关闭账号池后，用户原选账号立即恢复生效。
- **草稿态与观测态物理分离**：用户编辑的目录勾选/池成员属于草稿态（点保存才落盘，且写入失败不得丢弃草稿）；账号的限流冷却、可用性探测结果属于高频观测态，独立存储，防止保存草稿时把最新限流观测回退覆盖。

### 4.2 五级全序排序算法（开启账号池后生效）

每次派单按以下严格顺序确定候选队列，保证顺序确定、可复现、不抖动：

1. **可用优先**：处于限流冷却期、凭据失效、积分耗尽或被上游限制的账号排到队尾，不参与正常选号；从未测过的账号按「默认可用」参与。
2. **临期积分先花**：存在 3 天内到期积分的账号优先，到期越早越靠前；同为临期时临期积分多者优先（避免临期积分过期浪费）。
3. **总积分高者优先**：仅使用新鲜缓存读数（如 10 分钟内有效），**严禁在请求热路径上为了排序去实时轮询 N 个账号的余额接口**。
4. **凭据更晚过期者优先**：降低请求中途遭遇 Token 过期的概率。
5. **账号 ID 字典序收尾**：确保全序稳定。

### 4.3 失败分类、换号边界与回池策略

上游非 2xx 响应必须先经过结构化错误分类，再决定是否换号与如何回池：

| 失败类别 | 典型特征 | 是否自动换号 | 出池与回池规则 |
|---|---|---|---|
| `soft_rate`（限流） | HTTP 429 | **是** | 暂时出池；优先从响应体解析重置时间戳（如 `将在 YYYY-MM-DD HH:mm:ss UTC+8 重置`），无则兜底 30 分钟后自动回池（**不借用月包刷新时间，不编造倒计时**） |
| `hard_credit`（积分耗尽） | HTTP 402 / `14018` / `credits exhausted` | **是** | 出池；按月度积分包刷新时间或人工复测回池 |
| `session_dead`（凭据失效） | HTTP 401 / 登录过期 | **是**（先尝试 Token 刷新） | 出池；等待无法自愈，需重新登录或手动测试回池 |
| `account_restricted`（账号受限） | 业务码 `11140` / 异常行为限制 | **是** | 停权出池；仅人工解除并手动测试通过后回池 |
| `server`（上游 5xx / 网络抖动） | HTTP 5xx / 超时 / 传输中断 | **是** | 暂时出池；短冷却（如 5~30 分钟）后自动回池 |
| `model_queue`（平台级排队） | 业务码 `6020` / `6021` / `6022` | **否** | 不出池、不自动重试；直接回报排队位次交由用户决定 |
| `channel_reject` / `policy_reject` / `client` | HTTP 400 / `11128` / 内容审查 | **否** | 请求本身问题，换号仍会 400 且白烧额度；不记为账号故障 |
| **流式传输中途断开** | 已向客户端输出字节后中断 | **否** | 严禁重放重试，防止输出拼接错乱 |

---

## 5. 本地安全桥接与多实体档案池无缝对接

为了让业务层与姊妹规范《多实体 LLM 隔离与继承》零侵入融合，桥接层支持两种等价接入形态：

### 形态 A：独立进程/跨语言 —— 安全 Loopback Shim
- 每个区域在 `127.0.0.1:0` 绑定随机端口，并在进程内生成一次性随机 `Bearer Secret`。
- 对外提供标准 `/v1/chat/completions` 与 `/v1/models` 接口；业务侧的 `profiles` 只需填入 `http://127.0.0.1:<port>/v1` 与临时 Secret，真实 WorkBuddy Token 绝不离开 Shim 进程。

### 形态 B：同进程后端（如 Python FastAPI）—— 内部协议 Scheme 适配
- 档案的 `base_url` 使用受控内部协议（如 `workbuddy://cn`、`workbuddy://global`），`api_key` 留空或写非敏感占位符（如 `workbuddy-local-session`）。
- 运行时 `llm_client` 识别到 `workbuddy://` 时，直接调用进程内 `workbuddy_pool` 执行选号、协议头拼装、上游转发与自动换号；`POST /api/config/models` 识别到该协议时直接拉取实时 `/v3/config` 模型目录。
- **优势**：零额外监听端口、零防火墙/沙箱跨进程通信问题、配置文件天然零密钥，同时 100% 兼容原有的 `profiles`、多实体独立绑定、参数覆写与 `fallback_profiles`（例如云端 WorkBuddy 池失败时自动回退到本地 `strata-local`）。

### 自带 LLM 池的推荐结构：单区域单接入点 + 实体级模型覆写

同一网关/区域下的所有模型共享同一套鉴权、账号池与目录接口。**严禁为同一个接入点复制多个冗余档案（例如把 `workbuddy://cn` 拆成 `-main` / `-fast` / `-flash` 三个档案）**，应采用「**接入点唯一，模型在实体级自由切换**」的清晰分层：

| 层次 | 职责 | 典型配置 |
|---|---|---|
| **配置档案（接入点）** | 每个区域仅保留 **1 个主接入点档案**（如 `workbuddy-cn`、`workbuddy-global`）外加本地离线兜底（如 `strata-local`） | `workbuddy-cn`：`base_url: "workbuddy://cn"`，默认模型选主力档，`fallback_profiles: ["strata-local"]` |
| **实体绑定（模型覆写）** | 实体绑定表支持可选的 `model` 覆写字段（留空即继承接入点默认模型）；即使 `same_llm: true`，也可在「实体 LLM 分配」页直接从该接入点的实时模型下拉列表（含名称、积分倍率、活动标签）中逐实体切换 | `judge`（语义裁判）：`same_llm: true`, `model: "<免费模型ID>"`, `temperature: 0.0`, `think: "off"`；各业务角色按需点选任意模型 |

---

## 6. Windows 一等平台约束与证据分级

Windows 存在多类 POSIX 上永远不会复现的静默缺陷，实现时必须强制守卫：

1. **隐藏子进程控制台（防闪黑框）**：在无控制台的 GUI/后台服务进程中调用 `WorkBuddy.exe`、`reg.exe` 或 `powershell.exe` 时，必须传入 `windowsHide: true`（Node）或 `creationflags=subprocess.CREATE_NO_WINDOW`（Python）。
2. **环境变量与路径规范**：优先读取 `%LOCALAPPDATA%` / `%APPDATA%` 且同时处理「未设置」与「空白串」两种回落，兼容 OneDrive/企业重定向目录；拼接 Windows 路径不得硬编码 POSIX 分隔符。
3. **原子写与文件占用容错**：Windows 上杀毒软件或同步盘可能瞬时锁定目标配置文件导致 `rename` 抛出 `EPERM`/`EBUSY`/`EACCES`。原子写应具备退避重试预算（如总计约 1.1s），关键配置写入后做回读校验，失败时保留草稿并明确报错，绝不静默丢弃。
4. **证据分级口径**：
   - **A 档（真机取证）** / **B 档（跨平台 CI 实测）**：可作为默认行为上线。
   - **C 档（约定推导）**：涉及修改默认请求字节的行为必须做成默认关闭的可选开关，不得强加给所有用户。

---

## 7. 项目接入逻辑（七步落地清单）

> **快速复用路径（推荐）**：Python 项目无需从零重写 Step 1–3，直接将同目录的 [workbuddy_pool.py](./workbuddy_pool.py) 拷贝至新项目后端（如 `backend/workbuddy_pool.py`），安装 `httpx` 与 `cryptography` 即可直接调用以下核心导出接口，从 **Step 4** 开始补全业务胶水代码：
>
> | 导出符号 | 用途 |
> |---|---|
> | `parse_workbuddy_region(base_url)` | 识别 `workbuddy://cn` / `workbuddy://global`，返回区域名或 `None` |
> | `pool.chat_completion(region, model=..., messages=..., temperature=..., max_tokens=..., timeout=...)` | 带五级全序选号、SSE 解析与按类自动换号的对话入口 |
> | `pool.fetch_models(region)` | 拉取上游实时模型目录（含 `credit_multiplier` 积分倍率与 `promo_badge` 活动标签） |
> | `pool.status_summary(force_scan=False)` | 返回脱敏后的双区账号数、可用/冷却状态与缓存目录（零 Token） |
> | `recommend_pool_profiles(models, region, fallback_profiles=...)` | 按「单区域单接入点」原则生成 `workbuddy-<region>` 档案模板 |
> | `pick_free_or_cheapest_model(models)` | 选出免费（`x0`）或最低倍率模型 ID，供裁判/摘要等高频实体默认覆写 |
>
> **母版同步约定**：后续若 WorkBuddy 上游协议或加密信封发生变化，优先更新 [workbuddy_pool.py](./workbuddy_pool.py) 母版并同步到各使用项目的副本，避免多处漂移。

### Step 1：落盘凭据发现与静态解密模块（Python 项目可直接复用 `workbuddy_pool.py`）
实现多平台只读扫描 + `$wbEncrypted` AES-256-GCM 解密 + 进程内密钥/失败双缓存；编写单元测试覆盖明文与加密信封、错误 `keyId` 拒绝、失败缓存命中。

### Step 2：落盘上游目录与对话客户端
实现 App 身份 `/v3/config` 目录拉取（含国内降级回退）与 CLI 身份 `/v2/chat/completions` 请求封装（强制会话 UUID 三元组 + 首条 `system` 消息守卫 + 失败分类器）。

### Step 3：实现多账号池调度与自动换号
实现按区域隔离的账号池、五级全序排序、冷却时间解析（从 429 响应体提取重置时刻）、可换号错误自动顺延重试与不可换号错误立即止损。

### Step 4：桥接至项目 `config_store` 与 `llm_client`
扩展 `config_store` 支持受控协议（如 `workbuddy://cn` / `workbuddy://global`）或回环 Shim 地址；在 `llm_client` 与 `/api/config/models`、`/api/config/test` 中接入桥接通路，确保与 `fallback_profiles` 协同工作。

### Step 5：暴露只读诊断与单接入点同步接口
提供 `GET /api/workbuddy/status`（脱敏账号列表、区域状态、冷却原因、可用模型概览）与 `POST /api/workbuddy/sync`（刷新实时目录、为该区域创建/更新**唯一主接入点档案**如 `workbuddy-cn`，保留用户已有默认模型与独立实体绑定；可选将裁判等高频轻量实体的 `model` 覆写为当前目录免费模型）。

### Step 6：初始化项目单接入点与实体级模型覆写
调用真实目录刷新，在 `llm_config.json` 中落盘 `workbuddy-<region>` 单接入点与 `strata-local` 本地兜底（零真实 Token），并在前端「实体 LLM 分配」页自动加载接入点模型目录，让每个实体直接通过下拉框切换该接入点下的任意模型。

### Step 7：编写零外网单测 + 真机连通性验收
用 Mock 覆盖 §8.2 全部核心不变量，再在本机实测一次目录拉取与对话连通性。

---

## 8. 反模式与验收自检清单

### 8.1 常见反模式

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 为同一接入点创建多个仅 `model` 不同的冗余档案 | 档案下拉充斥重复入口，且拉取到的其实是同一份模型目录，增加维护负担 | 每个区域只保留 1 个主接入点档案（如 `workbuddy-cn`），实体绑定支持 `model` 覆写并在实体页直接下拉切换模型 |
| 业务侧对默认带思考链的网关模型传过小 `max_tokens`（如 256/512） | 模型把全部预算耗在 `reasoning_content` 中导致正文为空、频繁触发回退 | 调用层对 `think != "off"` 或 WorkBuddy 网关（部分模型不可关闭思考）自动保底 `max_tokens >= 2048` |
| 把解密后的 `accessToken` 写入 `llm_config.json` 或前端状态 | 备份、提交或分享配置时立即泄露个人账号 | 配置文件仅存 `workbuddy://<region>` 或回环占位符，真实 Token 永不落盘 |
| 写死模型名与积分倍率 | 上游随时调价或下线模型，导致误花高倍积分或 404 | 每次刷新动态读 `/v3/config`，免费模型按实时 `multiplier == 0` 筛选 |
| 未安装桌面端时逐文件重跑注册表与子进程探测 | 页面打开卡顿数十秒（百次 `reg query` 风暴） | 密钥探测成功与失败均做内存缓存（失败带 TTL） |
| 对 HTTP 400 / 渠道校验失败执行账号池自动换号 | 同一非法请求把池里所有账号白白撞一遍 | 严格区分账号级错误与请求级错误，400/11128 立即停止换号 |
| 200 响应里的 `Retry-After` 被当成限流冷却写入 | 刚测通的账号被误标冷却到下个月 1 号 | 仅在 429 失败时解析响应体重置时间；200 成功即清除冷却 |
| 在请求热路径为排序去实时查所有账号余额 | 一次对话放大成 N+1 次上游请求，极易触发风控 | 排序只消费新鲜缓存快照，余额仅在面板打开或低频刷新时拉取 |
| Windows 后台服务中 spawn 子进程不隐藏窗口 | 每次后台探测都在用户桌面闪出黑色命令行窗口 | 强制传入 `windowsHide: true` / `CREATE_NO_WINDOW` |

### 8.2 必过验收测试清单

1. **只读与零密钥落盘**：扫描并解密本机凭据后，桌面端原始 auth 文件修改时间与内容零变化；`llm_config.json` 与 `/api/config` 公开响应中绝不包含真实 Token。
2. **AES-256-GCM 向量与拒绝**：正确 `key` + `AAD` 可解开加密信封；错误 `keyId` 或篡改密文/tag 时显式抛错，绝不返回残缺字符串。
3. **协议门禁守卫**：发往 `/v2/chat/completions` 的请求必含 `X-Conversation-ID` / `X-Conversation-Request-ID` / `X-Conversation-Message-ID` 且每次请求不同；无 `system` 首条消息时自动补齐。
4. **账号池排序与换号边界**：验证五级全序（临期积分先于高总积分）；模拟 429/401/502 时自动切换下一可用账号并记录失败账号冷却；模拟 400 / `11128` 时绝不换号直接返回。
5. **与多实体隔离体系协同**：验证单接入点 `workbuddy-cn` 下不同实体可通过 `model` 覆写各自选用不同上游模型（同时共享主接入点连接与容灾链），且在 WorkBuddy 全部不可用时按 `fallback_profiles` 安全回退至 `strata-local` 并带 `fallback_from` 归因。
