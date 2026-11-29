# 本地 ComfyUI 离线美术资产生成与前端注入：设计规范与项目接入逻辑

> 本文件是一份**可移植的离线美术生产与前端视觉升级规格**，不绑定特定游戏题材、美术风格、后端语言或前端框架。
> 目标：在任意 2D 沙盘、策略推演、跑团 TRPG、卡牌桌游、互动叙事或 Web 应用项目中，指导开发者或 AI Agent 利用本地 ComfyUI 在**开发阶段**高效批量生成风格统一、体积轻量的静态美术资产，并以零运行时开销、可优雅回退的方式注入前端，实现项目观感的跨越式提升。
> 职责分工：本规范专注**开发期离线美术生产与静态注入层**，与 [2D手绘沙盘前端与交互布局的设计规范与项目接入逻辑.md](./2D手绘沙盘前端与交互布局的设计规范与项目接入逻辑.md) 构成原生互补。
> 文中所有实体名、场景名、画风词均为通用占位符（实体A / 场景X / 卡牌K），具体分辨率与体积数值均为参考基线。

---

## 0. 怎么用这份文档

### 0.1 按场景选读

| 项目现状 | 推荐阅读章节 |
|---|---|
| 已有纯程序化 Canvas / 素面 UI，想用本地 ComfyUI 一次性拉高整体观感 | 全读，按 §5 七步落地 |
| 担心生图与本地 LLM 抢显存、拖慢运行期体验 | §1.1、§1.3、§3.1 |
| 多次生图画风割裂、出现文字水印、贴在页面上像廉价拼贴 | §2.2、§2.3、§4.3 |
| 资产太大导致手机端/局域网加载慢、打包体积爆炸 | §2.4、§3.3 |
| 需要直接复用批生图脚本与前端加载器骨架 | 附录 A、附录 B |

### 0.2 一页架构速览

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  [开发期 · 离线生产]  (确认本地 LLM 已停止，显存独占给 ComfyUI :8188)     │
│                                                                         │
│  实体/场景清单 ──► 统一画风模板(底模+加速LoRA+固定画风前缀+负向词)         │
│                          │                                              │
│                          ▼  HTTP /prompt -> /history -> /view           │
│                  离线批生图脚本 (断点续传 + 自动缩放 + WebP 压缩)          │
│                          │                                              │
│                          ▼  视觉抽样审图 (无文字/无畸变/风格一致)          │
│                  frontend/public/assets/{avatars,cards,maps,ui}/*.webp  │
└──────────────────────────────────┬──────────────────────────────────────┘
                                   │ 编译随静态产物交付（开发期结束即关 ComfyUI）
                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  [运行期 · 零显存开销]  (ComfyUI 完全离线，显存 100% 归本地 LLM)          │
│                                                                         │
│  ArtAssetBank 异步预加载 ──► 加载就绪触发画布/组件重绘                     │
│       ├─ 命中资产：渲染底图 / 肖像 / 卡牌（动态层仍由矢量 Canvas 叠加）    │
│       └─ 缺失资产：静默回退至程序化手绘色块/图标（零报错、不破坏换皮）     │
└─────────────────────────────────────────────────────────────────────────┘
```

核心原则：**生图归开发期，资产归静态层，动态归前端代码，回退保可移植**。

---

## 1. 核心定位、职责边界与引擎互斥铁律

### 1.1 为什么必须是「开发期离线预生成」

在本地工作站部署多智能体 / LLM 应用时，**严禁将 ComfyUI 作为运行期实时协同服务接入业务主链路**，原因有三：

1. **显存资源硬互斥**：本地推理引擎（如 llama.cpp / Strata `:8080`）与本地 ComfyUI（`:8188`）均重度占用显存，同时驻留极易触发 OOM 或系统卡死。
2. **延迟与容错不可控**：单张高质量出图耗时数秒至数十秒，且存在偶发畸变、多手、乱码文字等随机瑕疵，不适合直接暴露给终端用户。
3. **静态交付天然最优**：开发期一次性生成并人工/视觉抽检定稿的 WebP 资产，运行期加载仅需毫秒级，零算力成本，桌面端与移动端局域网体验完全一致。

### 1.2 职责越权表（禁止跨层耦合）

| 层次 | 负责什么 | 绝对禁止 |
|---|---|---|
| **离线批生图脚本** | 读取实体/场景清单、调 ComfyUI API、缩放压成 WebP、写入静态目录 | 放进后端运行期代码路径；在 Web 请求里实时调 `:8188` |
| **ComfyUI 静态资产** | 角色肖像、静态卡牌插画、场景/地图底图、无缝纹理、装饰图标 | 把动态文字、数值、地名、按钮边框画死在图片里 |
| **前端渲染层（Canvas / DOM）** | 异步加载资产、叠加动态文字/状态滤镜（如灰度/出局红叉/高亮环）、缺失回退 | 硬编码单题材图片路径导致换皮报错；图片加载前阻塞主界面渲染 |

### 1.3 数据与文件归属（四层隔离对齐）

| 产物 | 所属层级 | 进 Git / 进分发包 | 说明 |
|---|---|---|---|
| 最终审定压缩后的 `frontend/public/assets/**/*.webp` | **源码层（静态资产）** | 是 | 体量控制在 `1~3 MB` 内，随项目本体交付 |
| 一次性批生图脚本、Prompt 实验草稿 | **作者态数据层（或临时 scratch 目录）** | 否 | 不污染正式源码与测试目录 |
| ComfyUI 原始未压缩 PNG (`<ComfyUI_ROOT>/output/`) | **运行时态层** | 否 | 仅作中间产物，严禁直接塞进前端目录 |

---

## 2. 美术资产分层矩阵与视觉统一规范

### 2.1 四级资产优先级（按视觉 ROI 排序）

项目引入 ComfyUI 美术优化时，建议按 **P0 -> P1 -> P2 -> P3** 梯度推进，避免一次性铺太宽导致返工：

| 优先级 | 资产类型 | 典型数量 | 核心收益 |
|---|---|---|---|
| **P0（必做，ROI 最高）** | 实体/角色肖像 + 核心身份/道具卡面 | 6~16 张 | 瞬间赋予角色灵魂与辨识度；配合开局翻牌/详情卡大幅提升仪式感 |
| **P1（氛围跃升）** | 主场景/沙盘底图（支持昼夜/阵营/状态双态或多态） | 1~3 张 | 用插画级手绘笔触替代纯色渐变，保留前端矢量动态交互层 |
| **P2（戏剧张力）** | 关键节点过场插画（入夜/黎明/胜利/失败/大事件） | 2~4 张 | 在阶段切换与结局时制造轻量过场仪式感 |
| **P3（质感打磨，可选）** | 无缝材质底纹（羊皮纸/木纹/织物）+ 透明技能小图标 | 4~8 张 | 消除毛玻璃与按钮的纯色塑料感 |

### 2.2 视觉统一四件套（防廉价拼贴感）

多张资产拼在同一界面上最忌讳“像从不同素材网站凑的图”。必须在批生图脚本中锁死四项不变量：

1. **同一套底模 + 加速 LoRA**：整批资产使用同一个主模型（如本地 `Qwen Image 2.1 + 8step LoRA` 等原生中文理解强、出图快的组合），不中途混换底模。
2. **抽取公共画风前缀（Style Anchor）**：把媒介、笔触、色板、光影、背景晕染写成全局常量，拼在每条业务 Prompt 最前面：
   - 示例结构：`[媒介与笔触] + [题材年代/气质] + [低饱和主色板] + [构图与光线] + [无文字/无边框禁令]`
   - 必须与项目前端 CSS Design Tokens 的主色调严格对齐（例如羊皮纸前端就锁死暖米黄底 + 淡墨线稿 + 低饱和莫兰迪暖棕/青灰）。
3. **统一负向词（Negative Prompt）**：固定屏蔽 `text, watermark, signature, logo, letters, chinese characters, numbers, 3d render, cgi, neon colors, oversaturated, frame, border`（卡牌类如需雕版边框可移除 `frame, border`）。
4. **同种子多态生成（昼夜/状态切换无缝对齐）**：需要“同一场景的白天/黑夜”或“同一建筑的完好/破损”底图时，**锁定相同 `seed` 与相同构图描述**，仅替换光影与氛围词，确保切换时画面核心地标位置对齐不跳变。

### 2.3 严禁把动态信息画进图里

- **严禁生成文字、数字、地名、编号**：模型生成的文字易乱码且无法随语言/状态变化；所有姓名、编号、身份标签、地名必须由前端 Canvas/DOM 叠加渲染。
- **严禁为同一角色的静态状态重复生图**：角色出局/阵亡/冰冻/选中等状态，优先用 Canvas `ctx.filter = 'grayscale(90%) brightness(75%)'` + 矢量印章/光环实时绘制，省去 50% 以上资产体积。

### 2.4 分辨率、格式与体积预算表

为兼顾桌面端 HiDPI 锐度与移动端局域网秒开速度，**统一导出 WebP（`quality=85~88`, `method=6`）**，禁止直接放原尺寸 PNG：

| 资产类别 | ComfyUI 生成尺寸 | 压缩落盘尺寸 | 单张体积参考 | 说明 |
|---|---|---|---|---|
| 角色/实体圆形肖像 | `768 × 768` | `512 × 512` | `20 ~ 45 KB` | 居中半身像，头顶与四周留白防圆形裁切切头 |
| 身份/塔罗/道具卡面 | `640 × 960` | `440 × 660` | `60 ~ 100 KB` | 2:3 竖版构图 |
| 主沙盘/场景底图 | `1280 × 896`（按画布比例） | 与 `WORLD_WIDTH × WORLD_HEIGHT` 一致 | `100 ~ 220 KB` | 四周水彩自然晕染至与画布外围底色一致，防拖拽露硬边 |
| 过场插画 | `1024 × 576` | `960 × 540` | `70 ~ 140 KB` | 16:9 横版 |
| 无缝底纹 | `512 × 512` | `512 × 512` | `15 ~ 35 KB` | CSS `background-repeat: repeat` |

**总包体积红线**：中小型 Web 项目的全部离线美术资产合计建议控制在 **`1 ~ 3 MB`** 以内。

---

## 3. ComfyUI 离线批量生产管线规范

### 3.1 启动前资源互斥检查（铁律）

启动批生图前必须按顺序执行：
1. 检查本地 LLM 端口（如 `:8080`）与 ComfyUI 端口（`:8188`）监听状态；
2. 若本地 LLM 正在运行，**必须先停止并确认端口释放、显存清空**，再启动 ComfyUI；
3. 若本机 ComfyUI 已在 `:8188` 监听，直接复用，勿重复启动第二实例；
4. 全部资产生成并审图定稿后，若接下来需要运行本地 LLM 验收，务必先停止 ComfyUI 释放显存。

### 3.2 探测优先、确定性 API 批跑

1. **先探测再拼工作流**：调用 `GET /object_info/UnetLoaderGGUF`、`GET /object_info/UNETLoader`、`GET /object_info/CheckpointLoaderSimple` 确认本机实际存在的模型文件名，绝不盲猜硬编码。
2. **本地请求绕过系统代理**：Python `httpx.Client(trust_env=False)` 直连 `http://127.0.0.1:8188`，防止本机全局代理劫持导致 502。
3. **幂等断点续传**：批生图脚本在提交每项任务前检查目标 `.webp` 是否已存在且大于最小有效字节（如 `2 KB`），已存在则跳过；重画某张图只需删掉对应 `.webp` 重跑脚本即可。
4. **单张实时缩放压缩**：通过 `GET /view?filename=...` 拉回内存后直接用 Pillow `Image.Resampling.LANCZOS` 缩放到目标尺寸并保存为 WebP，不向前端目录写入任何巨型 PNG。

### 3.3 视觉抽样审图门禁（不可省略）

批量跑完后，**严禁不看图直接上线**。至少抽查以下代表样本（肖像男/女各 1+ 张、卡牌 2 张、场景底图全部）：
- [ ] 无多余文字、乱码字母、水印、签名；
- [ ] 肖像人脸居中，做圆形裁切时五官与头顶不被截断；
- [ ] 多张图色温、饱和度、线稿质感一致，与前端背景色无缝衔接；
- [ ] 昼夜/多状态底图核心地标对齐，切换时不发生剧烈位移；
- [ ] 单张与总包体积符合 §2.4 预算。

不达标的单张删除后微调 Prompt 或 `seed` 单独重跑，直至全数通过。

---

## 4. 前端零侵入注入与优雅回退规范

### 4.1 约定优于配置的资源命名

资产路径与实体/角色/场景的稳定主键（`id`）绑定，严禁使用中文显示名做文件名：

```text
frontend/public/assets/
├── avatars/<entity_id>.webp        # 如 seat_1.webp、faction_a.webp
├── roles/<role_code>.webp          # 如 card_a.webp、role_x.webp
├── maps/<scene_id>_day.webp        # 昼夜/多态底图
├── maps/<scene_id>_night.webp
└── ui/<icon_name>.webp             # 装饰图标与无缝纹理
```

### 4.2 异步预加载 + 订阅重绘 + 缺失静默回退

1. **永不阻塞首屏**：前端启动时不 `await` 全部图片加载，Canvas 先以程序化底图/色块秒开，后台 `ArtAssetBank` 异步预加载每张 WebP，每完成一张通过订阅回调触发轻量 `draw()` 重绘。
2. **双层静默回退（守护 B7 换皮不改代码总闸）**：
   - Canvas 层：`const img = bank.avatars.get(id); if (img) drawAvatar(...) else drawFallbackCircle(...)`。
   - DOM `<img>` 层：挂 `onError={(e) => { e.currentTarget.style.display = 'none'; }}`。
   - 当项目换用一套新剧本/新实体而尚未生成配套图片时，系统依然 100% 正常运转、零控制台报错。

### 4.3 画布与 UI 融合的三条实用技法

1. **底图四周无缝融入画布背景**：要求 ComfyUI 生成四周柔和晕染至纯羊皮纸/底色的底图，并将 Canvas 外层背景填充色精确吸取为底图边缘色，彻底消除拖拽或超宽屏时的生硬矩形边界。
2. **圆形肖像避让五官的铭牌布局**：头像圆盘绘制人物肖像后，编号/状态小胶囊贴于圆盘**正上方边缘**与**正下方边缘**，姓名书法字置于圆盘下方，绝不把文字横压在人物脸上。
3. **动态交互层始终由矢量代码掌控**：底图只管氛围和笔触，高亮光环、动态箭弧、连线、进度条、发言气泡、书法描边字全部保留在原生 Canvas 顶层绘制，确保缩放清晰与实时响应。

---

## 5. 项目接入逻辑（七步落地清单）

1. **Step 1：盘点美术需求清单**：按 §2.1 确定本轮迭代范围（建议首轮 P0 实体肖像 + 卡面，次轮 P1 场景底图），锁定每张图的 `entity_id`、输出路径与目标尺寸。
2. **Step 2：锁死画风模板**：根据项目前端 CSS 色板与题材，编写统一的 `STYLE_*` 前缀常量与 `NEGATIVE` 禁用词。
3. **Step 3：确认显存互斥并探测模型**：检查 `:8080` 已停，确认 ComfyUI `:8188` 就绪，查询本机可用 UNET/Checkpoint/LoRA 名称。
4. **Step 4：运行离线批生图脚本**：脚本置于临时/作者态目录（不进正式源码），启用断点续传，直接导出压缩 WebP 至 `frontend/public/assets/`。
5. **Step 5：视觉抽样审图**：实际查看生成的代表图，剔除含文字/构图偏斜/风格跑偏的图并定点重跑。
6. **Step 6：接入前端加载器与渲染层**：实现 `artAssets.ts` 预加载与订阅重绘，在 Canvas / 卡片 / 翻牌弹窗中接入图片并补全缺失回退。
7. **Step 7：构建验证、资产托管探测与安全打包**：执行 `tsc -b && vite build`，启动单进程服务实测静态 WebP 返回 `HTTP 200`，随后按安全打包规范提交定版（确认离线脚本与运行期数据未混入发布包）。

---

## 6. 反模式与验收自检清单

### 6.1 常见反模式（踩坑对照）

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 游戏运行期实时调 ComfyUI 生图 | 与本地 LLM 抢显存导致卡死；用户干等数十秒；偶发畸变直接穿帮 | 严格在开发期离线预生成并审定，运行期零调用 |
| 每张图单独手写不同风格词 | 头像、卡牌、地图画风割裂，像拼贴的盗版页游 | 全批共享同一套底模、LoRA 与 `STYLE_*` 画风锚定前缀 |
| 把角色名、地名、数值画进图里 | 模型写错字、换皮无法改名、高分屏模糊 | 负向词禁文字，全部文本由前端 Canvas/DOM 描边叠加 |
| 直接把 ComfyUI 原始 2~5 MB PNG 塞进前端 | 15 张图膨胀到 50 MB，手机局域网加载缓慢 | 统一 LANCZOS 缩放并转为 `WebP (quality=86)`，总包控在 1~3 MB |
| 场景底图四周是硬切矩形深色边 | 超宽屏或拖拽画布时露出丑陋接缝 | 生成四周自然晕染底图 + Canvas 外层填充色与边缘色对齐 |
| 图片加载失败直接显示裂图图标或抛异常 | 换皮接入新角色时满屏裂图 | Canvas 与 DOM 双层静默回退至程序化绘制 |
| 为角色死亡/高亮/选中分别生成多套图 | 资产量翻倍且难以保持同一张脸 | 用 Canvas 灰度滤镜 + 矢量边框/红叉实时合成状态 |

### 6.2 必过验收自检清单

1. **资源体积验收**：`frontend/public/assets/` 下全部 WebP 体积总计符合预算（参考 `<= 3 MB`），无残留未压缩 PNG。
2. **视觉一致性验收**：抽样实看头像、卡牌与底图，无乱码文字水印、无切头、画风色板统一。
3. **静默回退验收**：临时改名某张头像后刷新页面，该席位自动回退为程序化圆盘，控制台零报错。
4. **单进程托管验收**：`vite build` 后通过后端单端口访问 `/assets/<path>.webp`，全部返回 `HTTP 200` 且桌面端/移动端均可流畅渲染。
5. **显存互斥验收**：离线生图完成后，若需启动本地 LLM 运行验收，已先停止 ComfyUI 并确认 `:8188` 释放。

---

## 附录 A：最小可移植 ComfyUI 批生成与 WebP 落盘骨架（Python 参考）

```python
from pathlib import Path
import io, time, urllib.parse
import httpx
from PIL import Image

COMFY_BASE = "http://127.0.0.1:8188"
NEGATIVE = "text, watermark, signature, logo, letters, numbers, 3d render, cgi, blurry, deformed"

def build_workflow(prompt: str, width: int, height: int, seed: int, prefix: str) -> dict:
    # 按本机 /object_info 实测可用的模型与加速 LoRA 填入
    return {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "qwen-image-2.1-Q4_K_M.gguf"}},
        "10": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1", 0], "lora_name": "p_qwen_image_2.1_8step_v0.1.safetensors", "strength_model": 1.0}},
        "2": {"class_type": "CLIPLoaderGGUF", "inputs": {
            "clip_name": "Qwen3-VL-8B-Instruct-Q4_K_M.gguf", "type": "qwen_image"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_2.1_vae_bf16.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["10", 0], "seed": seed, "steps": 8, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple",
            "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }

def generate_webp(client: httpx.Client, prompt: str, out_path: Path, gen_wh: tuple[int, int], out_wh: tuple[int, int], seed: int):
    if out_path.exists() and out_path.stat().st_size > 2048:
        return  # 幂等断点续传
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wf = build_workflow(prompt, gen_wh[0], gen_wh[1], seed, f"asset_{out_path.stem}")
    pid = client.post(f"{COMFY_BASE}/prompt", json={"prompt": wf, "client_id": "offline-art"}).json()["prompt_id"]
    while True:
        time.sleep(1.5)
        h = client.get(f"{COMFY_BASE}/history/{pid}").json()
        if pid in h:
            meta = h[pid]["outputs"]["9"]["images"][0]
            break
    q = urllib.parse.urlencode({"filename": meta["filename"], "subfolder": meta.get("subfolder", ""), "type": "output"})
    img_bytes = client.get(f"{COMFY_BASE}/view?{q}").content
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB").resize(out_wh, Image.Resampling.LANCZOS)
    im.save(out_path, format="WEBP", quality=86, method=6)
```

---

## 附录 B：前端异步资产加载器与优雅回退骨架（TypeScript 参考）

```ts
const avatars = new Map<string, HTMLImageElement>();
const listeners = new Set<() => void>();
let booted = false;

function loadAsync(url: string, onOk: (img: HTMLImageElement) => void) {
  const img = new Image();
  img.decoding = 'async';
  img.onload = () => {
    if (img.naturalWidth > 0) {
      onOk(img);
      listeners.forEach((fn) => fn());
    }
  };
  img.onerror = () => {}; // 缺失静默回退，不抛错
  img.src = url;
}

export function subscribeArtAssets(entityIds: string[], onUpdate: () => void): () => void {
  listeners.add(onUpdate);
  if (!booted) {
    booted = true;
    for (const id of entityIds) {
      loadAsync(`/assets/avatars/${id}.webp`, (img) => avatars.set(id, img));
    }
  }
  return () => listeners.delete(onUpdate);
}

export function getAvatarImage(entityId: string): HTMLImageElement | undefined {
  return avatars.get(entityId);
}
```
