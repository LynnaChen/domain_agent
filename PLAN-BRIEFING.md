# demo_5 专题简报（On-Demand Topic Synthesis）实施计划（v1 · 2026-12-11）

本文件是 `PLAN.md` 的 `0.6.0` 功能扩展计划。在保持现有 `0.5.1` 单篇深度研判稳定运行的基础上，新增 **“现输现看”的专题简报能力**：基于已有全库向量索引，输入 1～5 个关注词（不必同时出现）并自选时间范围，快速生成 1 篇带真实原文引文的精炼专题简报。

---

## 一、核心红线与范围边界

1. **只增不破，零波及既有核心**：
   - **完全不动**原单篇五问深度研判逻辑（`agent/business_agent.py`、`agent/business_flow.py`、`domain/business_types.py`、`domain/research_session.py`）；
   - **不动**主站前后端与代理、**不动** Connector（继续复用现有 Data Gateway 边界）、**不重跑**目标 Mac 现有的 1,704 篇向量索引；
   - **不另造**独立 AI Gateway 服务或新增容器，在 `demo_5` 同一容器内通过共享控制面（统一模型路由/故障切模、预算上限、引文核验、审计记录）承载双能力。
2. **严守 `demo_5` 核验与架构底线**：
   - 沿用 `demo_5` 严格分层（`api/ → agent/ → domain/ & retrieval/`），严禁 `import demo_4`，正式 4 层严禁依赖 `legacy/`（由 `tests/test_architecture.py` 自动守护）；
   - 严禁编造原文或跳过核验：简报中每条引用编号（`R-...`）必须来自本次真实召回并校验过的原文段落，保留 `TOOL_MARKUP`（`DSML` / `function_calls`）拦截与纯客套话安全提取；核验失败只留草稿不入正式历史。
3. **交付与安全边界**：
   - 先完成代码与全量离线回归；**严禁**未经确认自动调用付费模型、推送 Docker Hub 或操作目标 Mac。

---

## 二、已确认的产品口径（4 项）

1. **轻量中英文扩词**：用户输入中文关注词（如 `博通`、`液冷`）时，先做 1 次极轻模型扩词（如扩展 `Broadcom` / `AVGO`、`liquid cooling` / `cold plate`），提升中文查英文新闻的召回率；扩词失败或离线时自动退回原词检索。
2. **时间范围自选**：页面提供明确选项——**近 24 小时 / 近 7 天（默认）/ 近 30 天 / 全部**，由用户按需切换；时间窗内无相关文章时如实说明缺口，绝不强行拿无关旧闻凑数。
3. **复用 `demo_5` 既有研判模式**：延续 `demo_5` 的结构化契约、原文段落 `R-` 引文溯源、预检纠偏、核验落库纪律，保持证据与结论相称、不臆测未具名主体、明确标注信息缺口与待追踪问题；输出对象从“单篇五问长报告”收敛为面向所选主题的精炼专题简报。
4. **入口与防刷控制**：
   - 提供干净的独立页面 **`/briefing`**（仅包含关键词输入、时间选择、生成按钮、简报展示区和历史简报列表），同时在现有 **`/review`** 页面保留直达入口；
   - 沿用 `/review` 同站来源校验（`Origin` + 自定义头，免密码打开即用）；
   - 在数据库事务内做**同参数并发防重**（同组关键词 + 同时间窗正在生成时拦截重复请求）与**同条件结果复用**（附“强制重新生成”开关）。

---

## 三、数据流与模块落点

```text
[/briefing 独立干净页 / /review 直达入口]
          │  keywords (1~5 个，OR 语义) + window (1d / 7d / 30d / all)
          ▼
① 轻量扩词（可选 1 次快速调用，如 博通 → Broadcom；失败安全降级）
          │
          ▼
② retrieval/index_search.py → search_topics()
   · 每个主题词独立执行现有混合检索（pgvector + FTS + RRF + Connector 实时版本复核）
   · 按 article.published_at 做时间窗过滤
   · 跨主题 OR 合并去重（多词同时命中加权），每篇文章限段落配额，收敛为 Top 8~12 篇原文段落
          │
          ▼
③ agent/briefing_agent.py（硬预算上限 ≤ 6 次模型调用，共用 SharedBudget / ModelAvailability）
   · 登记本次召回的 R- 引文表（复用 canonical_url + digest 规则）
   · 生成严格符合 domain/briefing_types.py 的 JSON 专题简报
   · 走本地预检（DSML 拦截 + Schema + R- 引文存在性校验，不通过自动纠偏 1 次）
   · 终检校验（复核召回来源与引文逐字一致，失败仅存草稿）
          │
          ▼
④ retrieval/briefing_store.py → radar5_briefings 表落库 & 历史回看
```

---

## 四、分步实施清单（改动范围）

### 第 1 步：检索扩展与后端核心（纯后端 + 离线测试）

| 文件 | 类型 | 改动内容 |
|---|---|---|
| `src/radar5/retrieval/index_search.py` | 小改 | 新增 `search_topics(index, topic_queries, *, days=None, max_articles=12, per_article=2)`：按每个关注词（含扩展词）分别调用现有混合检索做 OR 宽召回，按文章 `published_at` 过滤时间窗口，多词同时命中加权，去重后返回带完整原文段落、标题、URL、发布日期、版本的 Top 证据包（单篇文章最多取 `per_article` 段，避免长文霸屏）。 |
| `src/radar5/domain/briefing_types.py` | 新增 | 定义严格模型 `TopicBriefing`（`StrictModel`）：含 `summary`（核心总览）、`highlights`（3～5 条关键信号，每条含 `topic`/`statement`/`citations`）、`topic_sections`（按关注词分组动态，含 `topic`/`status`/`findings`/`gap`/`citations`）、`cross_article_synthesis`（跨文章关联与趋势观察）、`recommended_articles`（推荐原文列表）、`open_questions`（待追踪问题）；提供 `parse_briefing()`（复用 `report_preflight` 的 `TOOL_MARKUP` 拦截与纯客套话安全提取）及 `briefing_issues()` / `verify_briefing()`（核对所有 `R-` 引文必须来自本次真实召回段落、禁止空依据下结论）。 |
| `src/radar5/retrieval/briefing_store.py` | 新增 | 在现有 `radar_memory` 库新增 1 张表 `radar5_briefings`（`id`, `signature`, `keywords`, `days`, `state`, `created_at`, `input`, `result`）；复用事务锁实现同 `signature` 并发防重（存在 `queued`/`running` 时返回 409 `BRIEFING_IN_PROGRESS`）、同条件最近已完成结果的缓存复用（支持 `force=True` 重新生成）与历史列表查询。 |
| `src/radar5/agent/briefing_agent.py` | 新增 | 轻量化编排：复用 `SharedBudget`（单次硬上限 `max_calls=6`）与 `ModelAvailability`（备用模型容错）；① 轻量中英文扩词（1 次调用，异常或非法格式直接降级为原词）；② 调用 `search_topics()` 召回并登记 `R-` 引文表（若时间窗内 0 命中，直接输出确定性“无命中”简报，0 生成浪费）；③ 调用模型生成 `TopicBriefing`，经 `briefing_issues()` 预检（不通过时自动纠偏 1 次）与 `verify_briefing()` 终检后落库；复用现有 `markdown` 摘要渲染方便展示。 |
| `tests/test_briefing.py` | 新增 | 全离线回归测试（0 付费调用）：① 多关键词 OR 宽召回（不要求同时出现）与多词命中加权；② `1d / 7d / 30d / all` 时间窗精确过滤；③ 扩词正常与降级回退；④ 0 命中时诚实返回空窗提示且不瞎编；⑤ `DSML` 拦截、客套话包裹提取、伪造 `R-` 引文被预检与终检双拦截；⑥ 同参数并发防重与缓存复用/`force=True` 重跑。 |

### 第 2 步：独立简报页 `/briefing` 与现场接口挂载

| 文件 | 类型 | 改动内容 |
|---|---|---|
| `deploy/graph-site/compat/app.py` | 小改 | `Store.initialize()` 顺带初始化 `radar5_briefings` 表；将模型实例与简报执行能力注入 `install_review()`（不启动新容器、不影响原有单篇 worker 锁与队列）。 |
| `deploy/graph-site/compat/review.py` | 小改 | 新增独立页路由 `GET /briefing`（返回极简干净页面，沿用 CSP / `no-store` 安全响应头）；新增受 `same_site_action` 保护的 `POST /review/api/briefings`（提交/生成简报，未启用索引时返回 503，并发冲突返回 409）以及只读 `GET /review/api/briefings`（历史列表）、`GET /review/api/briefings/{id}`（简报详情）。 |
| `deploy/graph-site/compat/static/` | 小改 | 新增极简干净的 `briefing.html` / `briefing.js`（支持输入 1～5 个关键词标签、点选 `近 24 小时 / 近 7 天 / 近 30 天 / 全部`、一键生成/强制重跑、展示带可点击原文引文的简报及历史列表）；在现有 `index.html` 顶部增加 1 个直达 `/briefing` 的入口链接。 |
| `deploy/graph-site/test_graph_site.py` | 小改 | 新增 `/briefing` 页面路由、安全头、同站校验拦截（403）、索引未启用（503）及简报生成/历史查询的离线兼容测试。 |

### 第 3 步：文档同步与 `0.6.0-arm64` 打包核对

| 文件 | 类型 | 改动内容 |
|---|---|---|
| `pyproject.toml` | 小改 | 版本号升为 `0.6.0`（无新增第三方依赖）。 |
| `deploy/graph-site/compat/app.py` | 小改 | `/health` 返回版本号升为 `0.6.0`。 |
| `deploy/semantic/Dockerfile` & `Dockerfile.dockerignore` | 小改/核对 | 镜像标签升为 `0.6.0-arm64`；确认 `src/radar5/` 全目录与 `deploy/graph-site/compat/static/**`（含新 `briefing.html`/`briefing.js`）完整进入镜像。 |
| `CODE-MAP.md` & `deploy/semantic/README.md` | 小改 | 补充专题简报 4 层模块入口、排障项及 `0.6.0-arm64` 升级说明。 |

---

## 五、验收标准与防返工流程

1. **全量离线回归 100% 通过（0 付费调用）**：
   - 重装 `.venv` 正式 wheel 后运行 `& ./.venv/Scripts/python.exe -I -m pytest --import-mode=importlib -q`：原有 **106 项核心回归** + 新增 `tests/test_briefing.py` 全部通过（0 失败，0 跳过），`tests/test_architecture.py` 分层检查通过；
   - 现场兼容叠加测试（`deploy/field-preflight` + `deploy/graph-site`）：原有 **8 项** + 新增 `/briefing` 兼容测试全部通过；
   - `python -I -m radar5.index_sync --help` 正常退出 0。
2. **单次本机隔离真机样稿验证（经人工确认后执行）**：
   - 离线回归全绿后，先向用户汇报并等确认；
   - 确认后用本机 DeepSeek（`max_calls=6`，预计 2～3 次调用、约 ¥0.05～¥0.15）对多篇模拟中英文新闻跑 1 次隔离端到端专题简报，确认耗时、引文防伪核验、扩词召回及可读性达标。
3. **写审分离 & 镜像打包**：
   - 经独立审查 `git diff` 核验底线与双路径同步后，本机按 `deploy/semantic/Dockerfile` 构建 `lynnachen/radar-agent:0.6.0-arm64` 并做容器内离线自检；
   - **由人工确认后再推送 Docker Hub 与切换目标 Mac**（原有数据库、1,704 篇向量数据与本地 E5 权重缓存卷全部直接复用）。
