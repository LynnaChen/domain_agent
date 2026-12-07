# demo_5 代码地图与目录分层整理计划（v1 · 2026-12-07）

本文件是 `PLAN.md` 的代码可读性与目录整理补充计划。在 `0.5.1` 的 6 项稳定性修复已完成且 111 项回归测试全绿的基础上，分两步彻底解决 `src/radar5/` 文件平铺、新旧代码混杂、难以快速定位报错的问题。

## 一、核心原则（纯整理，零业务改动）

1. **绝不修改业务逻辑**：本次只做目录分层、import 路径调整、打包清单收口和可读性文档编写；**严禁**修改业务规则、预算、预检、Rubric 评审、核验逻辑或删减/削弱任何测试断言。
2. **线上零破坏兼容**：
   - 目标 Mac 既有的命令行入口（例如 `python -m radar5.index_sync backfill`）和 `deploy/graph-site/compat/`、`deploy/field-preflight/compat/` 的运行入口必须 100% 可用；
   - 不改动 Connector、不动主站前端、不改动数据库表结构与已有 1,704 篇向量数据。
3. **测试安全网**：每完成整理必须重装 `.venv` 正式 wheel 并跑通全部 **103 项核心回归 + 8 项现场与 `/review` 兼容回归（共 111 项全绿）**。
4. **交付边界**：仅在本机完成整理、文档和离线测试；**严禁**自动推送 Docker Hub、调用付费模型或直接操作目标 Mac。

---

## 二、分步实施清单

### 第一步：建立清晰的 4 层目录结构 + `legacy/` 历史归档（纯目录整理）

将 `src/radar5/` 下平铺的 30 余个 `.py` 文件按职责拆为 4 个核心业务子目录 + 1 个历史实验归档目录（`skills/` 留在 `src/radar5/skills/` 保持路径不变）：

```text
src/radar5/
├── api/                 # 第 1 层 · 入口与调度层
│   ├── business_api.py  # FastAPI 任务接口（/v1/jobs 等）
│   └── worker_lock.py   # 进程锁与有界并发 Worker 调度
├── agent/               # 第 2 层 · 编排与研究大脑层
│   ├── business_flow.py # LangGraph 五步业务流程（初始化→研究→核验→沉淀→交付）
│   └── business_agent.py# Deep Agents 研究循环、Skill 预加载、预算、预检与 Rubric 审稿
├── domain/              # 第 3 层 · 契约、模型与核验层
│   ├── business_types.py    # 正式报告 Pydantic 数据模型（Q1-Q5/facts/questions/resolutions）
│   ├── report_preflight.py  # 送审前硬预检（JSON/引文/政策/resolutions/DSML 拦截）
│   ├── research_session.py  # 单次研究会话、原文切段对齐、权限与最终 verify() 核验
│   ├── source.py            # 文本分段、URL 规范化、公网读取与 Tavily 外部搜索
│   ├── website_contracts.py # 文章/任务通用合同与摘要哈希 digest()
│   ├── contracts.py         # 基础严格模型与维度常量
│   └── radar_spec.json      # 已有领域规格数据（保留原位置）
├── retrieval/           # 第 4 层 · 存储、向量检索与外部数据层
│   ├── business_store.py    # RadarStore 与 PostgreSQL 业务表（jobs/facts/questions/relations）
│   ├── embeddings.py        # EmbeddingClient、缓存预算与本地轻量 ONNX E5 模型
│   ├── vector_index.py      # 全库版本化段落索引、pgvector/HNSW 初始化与后台监听
│   ├── index_sync.py        # 增量同步游标、失败重试队列与历史回填 CLI
│   ├── index_search.py      # 全库 Hybrid Retrieval（向量 + 全文 + RRF + 并发版本校验）
│   ├── graph_index.py       # 关系入库工具
│   └── connector.py         # Connector HTTP v1 客户端
├── legacy/              # 历史归档 · 早期 P0/P1 探针与离线原型（线上不运行，保留给历史回归）
│   ├── adapter.py
│   ├── baseline.py
│   ├── core.py
│   ├── domain_adapter.py
│   ├── domain_baseline.py
│   ├── domain_cases.py
│   ├── domain_cli.py
│   ├── domain_probe.py
│   ├── domain_types.py
│   ├── episode.py
│   ├── evaluation.py
│   ├── events.py
│   ├── harness.py
│   ├── probe.py
│   └── probe_model.py
└── skills/              # 五方面研究 Skill 文档（保持原位不动）
    └── radar-research/
```

**具体执行要求：**
1. 各子目录补齐 `__init__.py`，统一将包内相对引用和 `tests/`、`scripts/`、`deploy/field-preflight/`、`deploy/graph-site/` 中的 import 路径更新到新分层路径。
2. 检查 `importlib.resources.files("radar5")` 的资源定位（`skills/radar-research` 与 `domain/radar_spec.json`）及 `pyproject.toml` 的打包配置，确保 wheel 安装后资源文件完整随包安装。
3. **保留关键 CLI 向后兼容入口**：保留 `src/radar5/index_sync.py` 作为极简薄转发入口（或在 `radar5/index_sync.py` 转发至 `radar5.retrieval.index_sync`），确保目标 Mac 既有的 `python -m radar5.index_sync backfill` 命令**无需修改即可继续运行**。
4. **简化镜像打包防漏文件**：更新 `deploy/semantic/Dockerfile` 与 `deploy/semantic/Dockerfile.dockerignore`，将原本逐个枚举 12 个散文件的 `COPY` 改为直接同步整个 `src/radar5/` 目录（或安装最新 wheel），版本号可延续 `0.5.1-arm64`（若此前未推送）或标为 `0.5.2-arm64`，避免以后改文件漏打进镜像。

---

### 第二步：编写 1 页纸的《`demo_5` 代码地图与报错速查手册》（`demo_5/CODE-MAP.md`）

在目录整理完成后，创建 `demo_5/CODE-MAP.md`，面向维护者做到 **10 分钟看懂全貌、3 秒定位报错**：
1. **全局 4 层架构图 + 核心文件清单**：只列真正线上运行的 4 层核心文件（每文件 1 句大白话职责 + 1～2 个最关键的类/方法名），明确标注 `legacy/` 文件夹为早期 P0/P1 历史测试代码、日常开发维护无需关注；
2. **线上现场入口说明**：清晰标出目标 Mac 实际启动点（`deploy/graph-site/compat/app.py`、`review.py` 与 `deploy/field-preflight/compat/connector.py`）和 `src/radar5/` 的调用关系；
3. **3 层排错指南与报错速查表**：
   - 第 1 层：主站弹窗 `stop_reason`；
   - 第 2 层：Docker `logging`（`docker compose logs`）；
   - 第 3 层：数据库黑匣子（`radar5_jobs.result` 与 `compat_review_audit`）；
   - **常见报错 → 精准文件、类名、方法名速查表**（覆盖 `PREFLIGHT_UNRESOLVED`、`RAW_TOOL_MARKUP`、`UNKNOWN_CLAUSE`、`UNKNOWN_RESOLUTION_BASIS`、`CITATION_NOT_READ`、`SOURCE_VERSION_CHANGED`、`ARTICLE_RESEARCH_IN_PROGRESS`、`MODEL_BUDGET_EXHAUSTED`、向量同步与 `/review` 异常）。

---

## 三、验收标准

1. **全量隔离回归 100% 通过**：重装 `.venv` 正式 wheel 后：
   - 核心离线回归（`python -I -m pytest --import-mode=importlib -q`）：**103 项全过，0 失败，0 跳过**；
   - 现场兼容与 `/review` 回归（`deploy/field-preflight` 与 `deploy/graph-site`）：**8 项全过，0 失败**。
2. **入口与打包自检**：
   - `python -I -m radar5.index_sync --help` 正常退出 0；
   - `CODE-MAP.md` 中列出的每个文件路径、类名和方法名与整理后的实际源码 100% 一致；
   - `deploy/semantic/Dockerfile` 与 `Dockerfile.dockerignore` 核对完整，确保整个 `src/radar5/` 分层结构都能正确进入 ARM64 镜像。
3. 完成后汇报：新目录树、111 项回归结果和 `CODE-MAP.md` 路径，**不推送 Docker Hub、不调用付费模型、不操作目标 Mac**。
