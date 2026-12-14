# demo_5 代码地图

**现场从哪里看**　Mac 容器以 `uvicorn compat.app:application --factory` 启动。[app.py](deploy/graph-site/compat/app.py) 的 `application` 装配模型、库和 Connector，`create_app` 接收任务，启动 worker，把现场 `Session` 和交付函数接到研究流程。[connector.py](deploy/field-preflight/compat/connector.py) 的 `Session` 记录证据和预检草稿，`deliver` 检查网站的 `STORED_RESEARCH` 回执。[review.py](deploy/graph-site/compat/review.py) 的 `install_review` 挂载图谱审核页和文章索引查询。

```text
① 入口与调度 api/ ──任务──→ ② 研究编排 agent/ ──草稿和引文──→ ③ 业务契约与核验 domain/
                               │                                   │
                               └──────── ④ 数据与检索 retrieval/ ───┘
                                           数据库、原文 Connector、索引
```

| 层 | 核心文件与维护入口 |
|---|---|
| ① 入口 | [business_api.py](src/radar5/api/business_api.py) 的 `application`、`create_app` 提供独立服务入口。现场与它共用 [worker_lock.py](src/radar5/api/worker_lock.py) 的 `ProcessLock` 和 `work_queue`，控制单进程持锁及并发领任务。 |
| ② 编排 | [business_flow.py](src/radar5/agent/business_flow.py) 的 `business_graph` 串起初始化、研究、核验、保存与交付。[business_agent.py](src/radar5/agent/business_agent.py) 的 `research` 装配 Skill、工具和 Rubric，`CandidatePreflight` 在送审前检查草稿。 |
| ③ 报告与证据 | [business_types.py](src/radar5/domain/business_types.py) 用 `ReportDraft`、`Report` 定义草稿和正式报告。[report_preflight.py](src/radar5/domain/report_preflight.py) 的 `parse_report`、`report_issues` 定位结构、引文和历史问题编号错误。[research_session.py](src/radar5/domain/research_session.py) 用 `ResearchSession.read` 登记原文，用 `verify` 复核最终结论。 |
| ③ 原文与契约 | [source.py](src/radar5/domain/source.py) 的 `paragraphs`、`read_public` 处理分段和公网读取。[website_contracts.py](src/radar5/domain/website_contracts.py) 定义 `ArticleInput` 和摘要函数 `digest`。[contracts.py](src/radar5/domain/contracts.py) 提供 `StrictModel` 与五问常量 `QUESTION_DIMENSIONS`。 |
| ④ 存储与原文 | [business_store.py](src/radar5/retrieval/business_store.py) 的 `RadarStore` 管理任务、事实和待查问题。[connector.py](src/radar5/retrieval/connector.py) 的 `ConnectorClient` 读主站原文并提交交付请求。[graph_index.py](src/radar5/retrieval/graph_index.py) 的 `index_relation` 是按原文引句录入关系的工具，现场审核入口见上方 `review.py`。 |
| ④ 向量与搜索 | [embeddings.py](src/radar5/retrieval/embeddings.py) 的 `EmbeddingClient` 管缓存与预算，`LocalE5` 做本地推理。[vector_index.py](src/radar5/retrieval/vector_index.py) 的 `ArticleIndex` 管段落索引，`watch_index` 启动后台同步。[index_sync.py](src/radar5/retrieval/index_sync.py) 的 `Coordinator.tick` 推进增量与重试，`request_backfill` 登记回填。[index_search.py](src/radar5/retrieval/index_search.py) 的 `search` 融合词面与向量命中，复核来源版本。 |

**资源与兼容**　[研究 Skill](src/radar5/skills/radar-research/SKILL.md) 和 [领域规格](src/radar5/domain/radar_spec.json) 随 wheel 安装。[legacy/](src/radar5/legacy/) 保存 P0/P1 探针和历史回归，日常排障从上表开始。包根的 `index_sync.py` 保留现场命令 `python -m radar5.index_sync backfill`。同级四个导入兼容文件供继承的现场适配器使用，业务实现都在分层目录。

## 专题简报（0.6.1）

1. **入口**　现场 [review.py](deploy/graph-site/compat/review.py) 的 `install_review` 挂载 [简报页](deploy/graph-site/compat/static/briefing.html)。[briefing.js](deploy/graph-site/compat/static/briefing.js) 向 `/review/api/briefings` 提交 POST，同一路径用 GET 查历史，追加 `/{briefing_id}` 查详情。[app.py](deploy/graph-site/compat/app.py) 的 `run_briefing` 同步执行并参与排空。独立 `business_api` 不挂载此页。
2. **编排**　[briefing_agent.py](src/radar5/agent/briefing_agent.py) 的 `generate_briefing` 先查缓存，再扩词、检索、生成和核验。扩词失败用原词，预检可纠偏一次，共用 6 次调用上限。
3. **契约与核验**　[briefing_types.py](src/radar5/domain/briefing_types.py) 定义 `TopicBriefing`。`parse_briefing` 拦截 DSML，`briefing_issues` 检查主题和引文，`verify_briefing` 终检本次召回的 `R-` 段落与原文。
4. **检索与存储**　[index_search.py](src/radar5/retrieval/index_search.py) 的 `search_topics` 使用 `domain/briefing_types.py` 的 `briefing_date` 筛选时间并在终检时复核同一日期依据。[briefing_store.py](src/radar5/retrieval/briefing_store.py) 的 `BriefingStore` 管理 `radar5_briefings`，仅展示已完成记录。简报不写入单篇任务、长期事实或主站。

**简报排障**　404 先核对现场入口及 `/review/static/briefing.js`。409 表示同条件正在生成，503 查索引、模型和排空状态。502 按关键词与提交时间查 `radar5_briefings.result.stop_reason`。正常返回 `no_hits` 时先核对日期和索引，优先查 `published_at`、`raw_publish_date`，两者缺失才按 `raw_fetch_date`（UTC 抓取时间）筛选。`no_hits` 不复用，旧记录可以回看。

## 遇到一篇失败任务，从哪里查

1. **主站弹窗**　记下任务 ID 和 `stop_reason`。现场接口 `GET /v1/jobs/{job_id}/result` 的 `result.stop_reason` 给出停止原因，`delivery.status` 单独表示交付状态。
2. **容器日志**　运行 `docker compose logs --since 30m agent`（按现场服务名替换 `agent`），按时间、任务 ID 或索引错误查 worker 异常。索引问题先看 `/review/api/index/status`。
3. **Agent 数据库**　按任务 ID 查 `radar5_jobs.id` 的 `result`。要看哪一版草稿被拦，查 `compat_review_audit.target` 等于该 ID、`action = 'candidate_preflight'` 的记录，按 `created_at` 对照草稿、引用和版本。

| 可见错误 | 先定位这里 |
|---|---|
| `PREFLIGHT_UNRESOLVED` / `RAW_TOOL_MARKUP` | `agent/business_agent.py → CandidatePreflight.after_model` 决定停止；`domain/report_preflight.py → parse_report` 识别草稿中的 DSML 等工具标记。 |
| `UNKNOWN_CLAUSE` | `agent/business_agent.py → research → policy_text`。对照本任务冻结政策的条款 ID。 |
| `UNKNOWN_RESOLUTION_BASIS` / `CITATION_NOT_READ` | 送审前查 `domain/report_preflight.py → report_issues`，终检查 `domain/research_session.py → ResearchSession.verify`。编号错误对照已召回问题和事实下标，引文错误对照本任务已读记录。 |
| `SOURCE_VERSION_CHANGED` | `domain/research_session.py → ResearchSession.authorize / verify_source`。对照引用登记版本与复核时版本。 |
| `ARTICLE_RESEARCH_IN_PROGRESS` | 现场走 [store.py](deploy/graph-site/compat/store.py) 的 `Store.submit`；独立服务走 `retrieval/business_store.py → RadarStore.submit`。查同篇文章的 queued/running 任务。 |
| `MODEL_BUDGET_EXHAUSTED` | `agent/business_agent.py → SharedBudget.on_chat_model_start`。错误后缀标明耗尽额度的阶段。 |
| 向量停更、重试增加 / 搜索页 503、审核 403 | 查 `retrieval/index_sync.py → Coordinator.tick` 和状态页的 `streams`、`retry`。503 查 `review.py → install_review → current_index` 的索引挂载，403 查同处 `same_site_action` 的来源校验。 |
