# demo_5 深度研判稳定性排雷修复计划（v1 · 2026-12-07）

本文件是 `PLAN.md` 的专项缺陷修复计划，针对 `0.5.0-arm64` 在真实长篇英文新闻 + DeepSeek 深度研判中暴露及逐行代码审计发现的 **6 处稳定性隐患**进行一次性根治，避免反复打包试错。

## 一、核心红线与范围边界

1. **只改 Agent 后端与测试**：**不动 Connector、不动主站前端与代理、不重跑目标 Mac 现有的 1,704 篇向量索引**。
2. **绝不削弱核验安全底线**：
   - 主站文章（`kg:content:`）在 `verify()` 时必须继续实时复查 Connector 当前版本，防主站改稿；
   - 保留 `CandidatePreflight`、原生 `RubricMiddleware`、`ResearchSession.verify()` 全部引文真伪、政策归属与 `resolutions` 合法性检查；
   - 保留 `0.5.0` 的全部后端提速能力（Skill 预注入、Rubric 证据包、并行读来源、全库检索并发复核、Worker 并发与 `RADAR_GRADER_MODEL`）。
3. **打包同步**：同步检查并更新 `deploy/semantic/Dockerfile` 与 `deploy/semantic/Dockerfile.dockerignore`（版本标签升为 `0.5.1-arm64`），确保全部改动进入最终镜像。
4. **交付边界**：先完成代码修复与离线回归测试；**严禁**未经确认自动推送 Docker Hub、自动调用付费模型或直接操作目标 Mac。

---

## 二、6 项隐患精准修复清单

### 修复 1：打破修改阶段拔工具引发 DeepSeek 吐 `DSML` 乱码死循环
- **问题定位**：`src/radar5/business_agent.py`（`SharedBudget.ceilings`、`BusinessTools.wrap_model_call`、`CandidatePreflight.after_model`）
- **根因**：
  - `revision` 阶段预算偏紧（默认 `ceilings` 为 10 / 14 / 16 / 20），初审退回后常只剩 2 次调用；
  - `BusinessTools` 在 `remaining <= 2` 时就强行把 `tools=[]` 清空，导致想在修改阶段查证的 DeepSeek 模型将原始 `<｜DSML｜...>` 工具调用标记当纯文本吐出，`CandidatePreflight` 报非法 JSON 后死循环耗尽额度。
- **修复要求**：
  1. 在 `0.5.0` 评审已带证据包、仅需 1～2 轮的前提下，合理调整分阶段累计上限（例如 20 次总预算下为 `research` 留 ~10、`first_review` ~13、`revision` ~17、`final_review` 20，确保 `revision` 阶段至少留出实际查证与改稿空间，同时仍为 `final_review` 保留至少 2～3 次调用）。
  2. 将 `BusinessTools` 收起工具的阈值从 `remaining <= 2` 调整为 **`remaining <= 1`**，并在系统提示中明确声明：**“当前工具已关闭，严禁输出任何 `<｜DSML｜`、`<function_calls>` 或工具调用标记，只输出唯一合法 JSON 报告；无法核实处直接写明缺口或弃权。”**
  3. 在 `CandidatePreflight.after_model` 中专门检测 `DSML` / `function_calls` / `invoke` 等原始工具文本标记：若命中，返回明确纠偏指令（告知模型不要输出工具调用文本，若仍有工具额度请使用正式 tool call，若工具已关闭请直接输出纯 JSON 报告）。

### 修复 2：开场给全政策条款正文 + 查错编号直接返回合法清单
- **问题定位**：`src/radar5/business_agent.py`（`read_policy`、`check_policy`、`task["clauses"]`）
- **根因**：开场 `task["clauses"]` 将条款截断到 180 字符，且 `read_policy` / `check_policy` 遇到错拼 ID 仅返回 `"UNKNOWN_CLAUSE"`，诱发模型瞎猜或在修改阶段反复查错号。
- **修复要求**：
  1. 在初始 `task["clauses"]` 中直接提供完整的政策条款正文（如整体超长则设定合理上限如单条 1,200 字以上，确保常见条款不截断），减少中途不必要的 `read_policy` 调用。
  2. 当 `read_policy` 或 `check_policy` 收到未知 `clause_id` 时，返回清晰提示及当前冻结政策包的全部合法条款 ID 列表（例如 `UNKNOWN_CLAUSE: <id>. Valid clause_ids: [...]`），彻底消除盲猜。

### 修复 3：最终核验 `verify()` 不再对同任务刚抓取的公网网页重复发外网请求
- **问题定位**：`src/radar5/research_session.py`（`ResearchSession.authorize`、`ResearchSession.verify`）
- **根因**：研究阶段用 `read_source` 抓下来的公网网页（`web:...`），在评审通过进入 `verify()` 时又调用 `authorize()` 重新请求公网 URL。一旦外部站点限流、超时或动态广告变更 1 个字节导致正文哈希变化，整篇通过评审的报告会直接作废（`SOURCE_VERSION_CHANGED` 或网络异常）。
- **修复要求**：
  - 对主站数据库文章（`kg:content:`）：`verify()` 仍必须实时调用 `connector.article()` 校验最新版本，绝不放松。
  - 对本任务内已抓取并登记在 `self.sources` 中的公网来源（`web:...`）：在 `verify()` 时直接复核当前会话内存里保存的原文快照版本、段落 offset、`citation_id` 与逐字 `quote` 一致性，**不再重复发起公网 HTTP 重抓**。（注意：跨任务历史记忆回查 `memory()` 时若遇到外部 URL，保持原有审慎策略不变或按需复核。）

### 修复 4：加固评审附件 `EvidenceAttachments` 的边界标记与容错兜底
- **问题定位**：`src/radar5/business_agent.py`（`EvidenceAttachments`、`remember_candidate`）
- **根因**：`EvidenceAttachments.marker` 在单次 `research()` 内固定不变，且 `wrap_model_call` 找不到或重复匹配到 `marker` 时直接 `raise ValueError("GRADER_EVIDENCE_BOUNDARY_MISSING")` 导致整篇评审失败。
- **修复要求**：
  1. 每次进入 `remember_candidate` 时刷新一个全新的 `uuid4().hex` marker，并将 `marker` 置于 `note` 文本最开头（避免被尾部截断）。
  2. 在 `EvidenceAttachments.wrap_model_call` 中：查找包含 `self.marker` 的目标消息进行替换展开；若在极端长对话下 `self.marker` 未出现在截断窗口中，改为安全兜底——将 `self.parts` 证据附件安全插入/追加在评审输入之后，同时记录审计日志，**绝不因 marker 丢失而直接炸毁评审**。

### 修复 5：放宽纯 JSON 客套话包裹的容错提取（严防误放 `DSML`）
- **问题定位**：`src/radar5/report_preflight.py`（`parse_report`）
- **根因**：当前仅剥离标准 ```` ```json ... ``` ```` 代码围栏；若模型在合法 JSON 前后多写了诸如“好的，修正后的报告如下：”之类的短说明，会直接触发格式失败浪费修改次数。
- **修复要求**：
  - 若文本包含 `DSML` / `<function_calls>` 等工具调用残留标记，直接拒绝解析并交由预检拦截纠偏；
  - 若直接解析和去代码围栏失败，在确保文本中存在**唯一**完整的顶层 JSON 对象（使用 `json.JSONDecoder().raw_decode` 扫描验证，拒绝存在多个歧义顶层 JSON 对象的情况）时，安全提取该 JSON 对象进行严格 Pydantic 校验；同时确保 `business_agent.py` 最终保存与提交的 `final` / `review["candidate"]` 与评审通过的规范 JSON 哈希保持严格一致（不破坏 `candidate_hash` 绑定）。

### 修复 6：防止同一篇文章并发运行多个重复深度研判任务
- **问题定位**：`src/radar5/business_api.py`、`deploy/graph-site/compat/app.py`（以及 `business_store.py` / `compat/store.py`）
- **根因**：后端目前仅按 `request_id` 幂等去重，若前端因重复点击或刷新使用不同 `request_id` 对同一 `article_id` 提交请求，2 并发 Worker 会同时跑同一篇文章，互相争抢单篇调用额度并产生冗余调用。
- **修复要求**：
  - 在 `POST /v1/jobs` 提交（或 `store.submit`）时检查同一 `article_id` 是否已存在状态为 `queued` 或 `running` 的活跃任务：
    - 若已存在活跃任务，直接返回 `409 Conflict`（或返回已有活跃任务并明确提示正在分析中，与前端既有行为对齐，且不新增重复 `queued` 行），避免同一篇文章并发抢占额度。
  - 确保该检查在数据库事务内安全执行，兼容现有按 `request_id` 的幂等语义（同 `request_id` 重放仍返回原任务 `created=False`）。

---

## 三、验证与防返工流程

1. **离线全量隔离回归（必过，0 付费调用）**：
   - 重装 `.venv` 正式 wheel，运行 `python -I -m pytest --import-mode=importlib -q`，确保原有 **79 项**核心测试 + `deploy/field-preflight` 与 `deploy/graph-site` **7 项**现场兼容测试全部通过。
   - **新增针对这 6 项修复的专项回归用例**：
     1. 模拟 DeepSeek 在 `revision` 阶段吐出 `<｜DSML｜...>` 标记 → 预检精准识别并纠偏，且 `remaining == 2` 时仍保留工具、`remaining <= 1` 才收起工具，最终修改通过入库；
     2. 模拟 `read_policy` / `check_policy` 查错条款 ID → 返回合法条款 ID 清单，且开场任务包含完整政策正文；
     3. 模拟外部 `web:` 网页在研究时可读、到 `verify()` 时公网变动/抛错 → `verify()` 复用本次任务快照正常通过，而主站 `kg:content:` 版本变化仍被严格拦截为 `SOURCE_VERSION_CHANGED`；
     4. 模拟 `EvidenceAttachments` 多轮送审及 `marker` 意外缺失 → 仍能安全附带证据包不抛 `GRADER_EVIDENCE_BOUNDARY_MISSING`；
     5. 模拟模型在合法 JSON 前后附带一句中文说明 → 正常提取且 `candidate_hash` 与评审绑定一致；含 `DSML` 时仍严格拒绝；
     6. 模拟同一 `article_id` 用两个不同 `request_id` 并发提交 → 拦截重复并发任务，同 `request_id` 重放仍保持幂等。
2. **打包前本地真实模型单篇验证（经人工确认后执行，彻底避免盲打 Docker）**：
   - 离线回归全绿后，由执行者先汇报改动清单与离线测试结果，**等待人工确认**；
   - 确认后可在本地用真实 DeepSeek 对 1 篇真实英文长文章跑一次隔离端到端验证（不连主站），亲眼确认通过核验出正式报告，再构建并由人工上传 `lynnachen/radar-agent:0.5.1-arm64`。
