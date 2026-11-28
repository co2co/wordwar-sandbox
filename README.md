# 沧澜域：LLM 国战沙盘推演

一款纯上帝视角 + 可选天命干预的季度制 LLM 国战沙盘推演 WebGame。每局可在 1–2 秒内程序化生成包含大陆、边缘海、主岛与海峡跳板岛的 2D 手绘羊皮纸战区地图，由独立隔离的 LLM 国主统治各国，处理内政、粮草、征兵、外交与陆海征服。

## 目录结构（四层生命周期隔离）

本项目遵循四层物理隔离规范：

| 生命周期层 | 目录 | 职责说明 | 进 git | 进分发包 |
|---|---|---|---|---|
| **源码层** | `backend/` | Python FastAPI 后端（2D 约束引导地图生成、季度结算引擎、多实体 LLM 路由、SOUL/MEMORY 与世界书装配） | 是 | 是 |
| **源码层** | `frontend/` | React + TypeScript + Vite 前端（多层 HTML5 Canvas 手绘羊皮纸渲染、图层切换、季度时间轴、配置与天命面板） | 是 | 是 |
| **源码层** | `seed/` | 随包分发的官方默认国主灵魂模板、通用世界观与示例配置 | 是 | 是 |
| **源码层** | `test/` | 正式自动化测试套件（地图生成、规则结算、路由隔离与 G1–G8 门禁） | 是 | 是 |
| **交付物层** | `dist/`、`report/` | 构建成品、发布包、导出的编年史与审计报告 | 否 | 否 |
| **作者态数据层** | `authoring/`、`script/` | 个人私有创作剧本/世界书/角色卡，以及一次性探针/压测脚本 | 否 | 否 |
| **运行时态层** | `runtime/`、`backup/` | 本地模型配置（含 API Key）、各存档 `saves/<save_id>/` 状态快照与 `MEMORY.md`、日志及统一备份 | 否 | 否 |

*(注：`设计规范/` 为本项目参考的通用设计规范文档。)*

## 快速启动

### 后端
```powershell
pip install -r backend/requirements.txt
uvicorn backend.app.main:app --reload --port 8000
```

### 前端
```powershell
cd frontend
npm install
npm run dev
```
