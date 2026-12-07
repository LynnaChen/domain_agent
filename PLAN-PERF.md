# demo_5 Agent 后端提速优化计划（v1 · 2026-12-03）

本文件是 `PLAN.md` 的专项性能补充计划。**本版仅改造 Agent 后端（暂不做 SSE 与前端改造）**，目标是在不降低任何核验与安全红线的前提下，将单篇深度研判的真实总耗时显著压低，同时减少无谓的大模型与工具调用。

## 一、核心原则与不可退让红线

1. **绝不削弱核验**：完整保留 `CandidatePreflight`、原生 `RubricMiddleware`、`ResearchSession.verify()` 全部安全检查；完整保留 `0.4.1` 已修复的 `resolutions` 预检、长报告分段标记及政策条款说明。
2. **只改 Agent 后端，零波及其他组件**：**不动主站前端与后端代理、不动 Connector、不重跑目标 Mac 现有的 1,704 篇向量数据**。
3. **保持独立包与镜像同步**：禁止 `demo_5` 直接 `import demo_4`；所有改动模块必须同步检查并更新 `deploy/semantic/Dockerfile` 与 `deploy/semantic/Dockerfile.dockerignore` 白名单，确保修复进入最终 ARM64 镜像。
4. **交付边界**：本机仅改代码、跑离线回归与本地构建检查；**严禁**自动推送 Docker Hub、调用付费模型或直接操作目标 Mac。

---

## 二、后端改造清单（共 5 项）

### 1. Skill 静态预注入（消除开局 2～3 轮无效往返）
- **改动范围**：`src/radar5/business_agent.py`
- **做法**：保留 `skills/radar-research/` 下原有 7 个 `.md` 文件不变（维持目录结构整洁与原有 Skill 测试兼容），但在构造研究任务初始上下文时，由 Python 一次性拼入 7 份 Skill 全文（合计约 2.7 KB），并在任务提示中明示“五方面方法已预加载，无需开局执行 `ls` 与 `read_file` 重复读取”。
- **目标**：把开局默认的 `ls` + 7 次 `read_file` 降至 0 次，直接省去 2～3 轮大模型往返。

### 2. Rubric 评审单轮直出（确定性取证提前打包）
- **改动范围**：`src/radar5/business_agent.py`
- **做法**：
  - 候选报告通过 `CandidatePreflight` 后，在 `remember_candidate` 中由 Python 直接提取报告实际引用的所有 `R-` 原文片段（来自 `session.refs`），以及 `policy_clause_ids` 对应的完整冻结政策条款正文（来自 `session.clauses`），打包成只读核验附件随候选报告一同交给评审模型（每条消息严格控制在 3,500 字符以内，防 4,000 字符截断）。
  - 在 `RUBRIC` 中明示：若附带证据包已包含所需引文原文和政策全文，直接进行语义评审与打分，不必重复调用 `verify_citation` / `check_policy`（仍保留这两个只读工具作为兜底）。
- **目标**：将评审阶段从 2～4 轮（含 10～15 次重复工具调用）压缩为 1 轮直出。

### 3. 缩小 `read_source` 锁粒度（释放并行抓取能力）
- **改动范围**：`src/radar5/business_agent.py`、`src/radar5/research_session.py`
- **做法**：
  - 取消 `business_agent.py` 中包住整个 `session.read(source, offset)` 的粗粒度 `with session.lock:`。
  - 在 `ResearchSession.read()`（及现场 `compat/connector.py` 的 `Session.read()`）中，将耗时的网络 I/O（`page_reader` 抓网页 / `connector.article`）放到锁外并发执行；仅在读写 `self.sources`、`self.refs`、`self.links`、`self.unavailable_sources` 等共享内存字典时加短锁，保证并发安全。
- **目标**：大模型并行发出多个 `read_source` 调用时真正并发抓取，不再强制排队。

### 4. 优化全库检索的串行回查与冗余扫描
- **改动范围**：`src/radar5/index_search.py`、`src/radar5/research_session.py`
- **做法**：
  - 在 `index_search.py` 中，对排序后的候选文章向 Connector 复核当前版本与日期时，使用有界并发（如 `ThreadPoolExecutor(max_workers=4)`）替代逐篇串行 HTTP 往返，并在单次查询内缓存已核对的文章。
  - 在 `research_session.py` 的 `search_sources` 中，当全库索引（`index.article_id is None`，即 `mode == "all"`）处于正常工作状态时，不再重复调用旧的 `connector.search_history`（SQL `LIKE` 200 条扫表）；仅在未启用全库索引或单篇试点模式时保留旧路径回退。
- **目标**：显著降低每次 `search_sources` 工具调用的等待时间，且无需改动 Connector。

### 5. Worker 有界并发 + 评审模型独立分层配置
- **改动范围**：`src/radar5/business_api.py`、`deploy/graph-site/compat/app.py`（及启动配置入口与部署说明）
- **做法**：
  - 将后台单线程 `work()` 升级为有界线程池（通过环境变量 `RADAR_WORKER_CONCURRENCY` 控制，默认 `2`，允许范围 `1..4`），依赖现有 `store.claim()` 原子状态抢占防止同任务重复执行，保留原有 `ProcessLock` 进程锁与重启中断恢复逻辑。
  - 核查并完善评审模型 `grader` 的独立环境变量配置（如未显式支持则补齐 `RADAR_GRADER_MODEL`），使现场可为评审阶段单独指定响应更快的非深度思考模型，未配置时默认沿用研究主模型。
- **目标**：多篇文章同时发起深度研判时不互相阻塞，且支持研究用强模型、评审用快模型。

---

## 三、离线验证与验收标准

1. **隔离回归全绿**：在 `demo_5` 虚拟环境中重装正式 wheel 并以隔离模式（`python -I -m pytest --import-mode=importlib -q`）运行，原有 **72 项回归测试全部通过**。
2. **新增针对性回归用例（全部离线、0 付费调用）**：
   - **Skill 预注入验证**：确认初始任务上下文已包含 7 份 Skill 核心指引，固定模型不调 `read_file` 也能正常完成研究与核验。
   - **Rubric 证据包验证**：确认交给评审模型的消息包含报告引用的 `R-` 原文片段与完整政策条款正文，且每条分段消息均不超 3,500 字符，评审 1 轮不调工具即可给出 `satisfied`。
   - **`read_source` 并发验证**：模拟 2～3 个慢速来源（如各延迟 0.3 秒）并发读取，验证总耗时明显低于串行之和且 `self.refs` / `self.sources` 无数据竞争。
   - **全库搜索去冗余与并发复核验证**：`mode == "all"` 时 `search_sources` 不再触发多余的旧 `history/search` 扫表，且并发向 Connector 复核结果与顺序一致、严格遵守 `published_at < cutoff`。
   - **多 Worker 并发验证**：同时提交 2 个任务，验证并发执行无重复 `claim`、预算与入库事务均准确无冲突。
3. **交付物**：
   - 更新 `deploy/semantic/Dockerfile` 与 `Dockerfile.dockerignore`（版本标签建议升为 `0.5.0-arm64`），汇报改动文件清单、完整测试结果与简明升级步骤，等待人工确认后再构建上传与切换。
