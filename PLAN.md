# demo_5 Radar 业务实施定稿

本文件是 demo_5 后续开发的唯一实施依据。P0、P1 报告记录历史验证。交付目标是从老板网站选文开始，完成五方面研究、可回查引用、跨任务跟踪及带回执的网站更新。

## System Architecture

```mermaid
flowchart TB
  subgraph ext["外部基础设施 · 网站与数据层"]
    site["网站与交接代理"]
    conn["Connector HTTP v1"]
    siteDB[("网站 PostgreSQL<br/>原文、版本、展示决定、交付收据")]
    idxPipe["入库 / 更新增量索引流水线<br/>版本发现 · 分段对齐 · 全文与向量化 · 历史回填"]
    memDB[("Radar PostgreSQL<br/>版本化段落与向量索引 / 档案、事实、待查问题 / 来源关系、额度")]
    pub["公开搜索与资料"]
    conn <--> siteDB
    site -->|读取已应用的决定| siteDB
    siteDB -->|新增/更新/回填| idxPipe
    idxPipe -->|写入段落与向量索引| memDB
  end
  subgraph radar["Radar 业务代码（含 Retrieval Layer）"]
    api["网站任务 API"] --> flow["LangGraph 业务流程"]
    ctx["Research Session<br/>原文版本、正式政策、初始历史"]
    skill["radar-research 五方面 Skill<br/>含 Q1–Q5 检索策略指导"]
    tools["Agent Tools<br/>search_sources / graphrag_search / search_memory / read_source / external_search / read_policy"]
    ret["Retrieval Layer（普通业务模块）<br/>Hybrid Retrieval（全文 + 向量 + RRF） / 实体图检索 / 记忆过滤与语义召回"]
    guard["工具权限与共享预算"]
    rubric["五方面评审标准与只读取证工具"]
    gate["Python 来源、版本、权限核验"]
    save["事务保存与交付重试"]
    flow --> ctx
    tools --> ret
    gate --> save
  end
  subgraph sdk["Deep Agents 原生能力"]
    managed["Skill 加载与上下文管理"]
    agent["自主研究循环"]
    review["RubricMiddleware"]
    managed --> agent --> review
  end
  site --> api --> conn
  ctx --> memDB
  ctx --> agent
  skill --> managed
  agent --> guard --> tools
  ret --> conn
  ret --> memDB
  ret --> pub
  rubric --> review
  review -->|修订意见| agent
  review -->|最终候选及评审记录| gate
  save --> memDB
  save -->|固定结果| conn
```

## Research Data Flow

```mermaid
flowchart TD
  id["网站选文 · 提交文章 ID"] --> init["Connector 固定原文版本与反馈快照<br/>Radar 加载权威政策和相关历史"]
  init --> agent["Deep Agents 读取五方面 Skill，自主决定调查路径"]
  agent --> tools["搜索原文 / 图关系 / 历史研究 / 公开资料"]
  tools --> read["回读原文段落并登记引文，同源去重"] --> agent
  agent --> grade["候选五方面报告 → 原生 Rubric 只读评审"]
  grade -->|需要修订且有额度| agent
  grade -->|同版 satisfied| gate["Python 重查来源、版本、权限和引文"]
  grade -->|异常、未通过或超限| draft["保存草稿和原因"]
  gate -->|失败| draft
  gate -->|通过| commit["一次事务保存报告、事实、待查问题、关系与待交付结果"]
  commit --> send["Connector 按原 job_id 回写"]
  send -->|临时失败| retry["只重发已保存的内容"] --> send
  send -->|APPLIED| view["网站展示已应用判断和该任务的报告"]
  send -->|文章变化或人工决定优先| preserve["记录回执并保留站点决定"]
```

## 现有实现与替换边界

保留独立包、SDK Runtime 记录、五问 Skill、问题与引文契约、来源校验和原探针测试。业务入口直接加载 Skill 并暴露业务工具。P1 的 propose_move、H/C/M/G 配置及固定模型用例留作历史回归，业务研究由模型自主选路。复制 demo_4 的必要业务代码并改为包内引用。LangGraph 负责任务顺序，Radar PostgreSQL 保存结果与待交付状态，Worker 恢复交付，Deep Agents 管研究循环、Skills、摘要和工具结果处理。

## 业务契约

- 沿用网站的任务、结果、详情和重试协议。Connector 提供文章和反馈；正式政策来自 Radar 配置。Session 记录版本、预算、来源、报告和评审身份。相同请求 ID 对应同一任务。
- 工作记忆属于当前执行；程序性记忆使用 Skills。Episodic 档案记录本次研究和未决问题；Semantic 事实带公司、产品、条件、时间与原始来源。任务开始召回相关档案，过程中可继续查阅。合并以核验版本为基础，保留冲突；关闭问题需要绑定具体证据。Checkpoint 恢复与跨任务召回分别处理。
- 图检索按授权的版本化原文维护带出处的单跳关系，从实体或技术沿关系回读证据。Memory、图与搜索命中同一文档版本和段落共用引文，同篇文章只算一个来源。索引无匹配时仍可检索原文。
- 五方面评审核对可比先例、主体与阶段、参考总体、明确关系和正式政策。证据不足可以合格。原生 RubricMiddleware 使用只读工具，max_iterations=2。研究、评审、内部重试共享预算。只有当前候选报告取得有效 satisfied 且通过 Python 检查才允许提交；不得在通过后改写结论。
- 同一事务固定已核验报告、记忆变更和待交付内容。失败草稿留痕；正式事实和交付只消费已通过版本。回写重试复用同一内容；APPLIED、ARTICLE_CHANGED、HUMAN_DECISION_PRESERVED 分别展示。保持现有人工作出的决定。
- 验证三月送样与七月交付的连续研究，测试未指名、点名 A、提及 B 和仅有 B、引文错误、评审失败、额度耗尽、版本变化、同任务重试。区分本地固定模型、真实 SDK、真实模型、数据库和网站实际回执。

## Retrieval Design（检索与入库向量化补充规范）

本节补充 RAG、GraphRAG 与 Memory Retrieval 的实现方式及 Agent 工具使用规范，**不改变**现有 Radar Harness、LangGraph、Deep Agents、Skills、Middleware、Rubric、Python 核验与 Memory Consolidation 的总体架构。Retrieval Layer 仅为普通业务代码，不新增独立 Provider Registry、通用 RAG Framework 或额外检索微服务。

### 1. 检索能力与工具分工

沿用 `demo_5` 现有工具命名升级底层实现（如后续统一改名，须同步更新 Skill、System Prompt、测试与审计记录）：

| 能力 | 现有 Tool（对应规范名） | 解决的问题 | 底层检索要求 |
| --- | --- | --- | --- |
| Document Retrieval | `search_sources`（`search_documents`） | 发现相关技术文章、历史先例和可比案例 | 默认采用 **Hybrid Retrieval**：全文检索（BM25/FTS）+ 向量检索 + RRF Fusion（可选 Reranker）。支持自然语言查询、时间截断（`published_at < cutoff`）、主体过滤与 Top-K，返回片段、来源 ID、版本、段落位置及命中路径（`lexical` / `vector` / `lexical+vector`）。 |
| Graph Retrieval | `graphrag_search`（`search_graph`） | 沿着已知企业、产品、技术与事件关系深入调查 | 支持实体定位、关系类型、时间条件与有限多跳查询，返回关系、事件与原文引用。继续复用现有 `/review` 审核机制，不得把普通关键词匹配冒充完整 GraphRAG。 |
| Memory Retrieval | `search_memory`（`search_memory`） | 继承历史研究成果、已核验事实与未决问题 | 结合公司、产品、时间等结构化过滤与语义检索；区分 Episodic 档案与 Semantic 事实，可共用 PostgreSQL 与向量基础设施。 |
| Source Reading | `read_source`（`read_source`） | 阅读原文、附件与指定段落，登记可核验引文 | 按 Source ID、版本与偏移精确读取原文并生成 `R-` 引文，不以摘要替代原文。 |
| External Search | `external_search`（`search_web`） | 补充内部知识库覆盖不足的公开信息 | 保留公开来源、时间截断与可回查内容，读取后方可引用。 |
| Policy Reading | `read_policy` | 读取冻结的正式业务与决策政策条款 | 仅读冻结政策包，不使用网站人工反馈替代正式政策。 |

### 2. 数据与索引层（入库即向量化，与研究及建图解耦）

索引构建与研究任务完全分离，Agent 研究时只查已建索引，不在查询时临时全库重算向量。

- **通道 A：文章入库 / 更新自动索引（全库覆盖，不依赖研判）**
  1. **版本发现与历史回填**：新增文章或正文版本更新时触发增量索引（事件推送或按游标增量拉取，视老板库/采集端现状决定），同时提供可断点续跑的存量历史回填任务。
  2. **分段与原文位置对齐**：切块规则必须与 `ResearchSession.read()`（`source.py:paragraphs()` 及 700 字符分片）保持精确可映射，确保向量召回的段落可直接回读原文并通过 Python 引文核验。
  3. **双索引持久化**：构建全文索引与向量索引，持久化绑定 `content_id`、`article_version`、`paragraph_id` / offset、`published_at`、`embedding_config_id` 与索引状态。正文更新时默认检索切换至新版本，重复投递或中断重试幂等不产生重复段落，历史报告仍可追溯旧版本。
- **通道 B：知识图谱抽取（独立批次与人工审核）**
  - 实体关系抽取与 `/review` 人工审核保持独立节奏，不阻塞文章入库向量化。
- **复用边界与基础设施**
  - 将 `demo_4/retrieval/embeddings.py`（模型配置标识、来源 `EMBED` 权限校验、预算控制、持久缓存、OpenAI 兼容 HTTP 客户端）与 `demo_4/retrieval/local.py`（RRF 融合逻辑）按需**复制并独立迁入 `demo_5`**，禁止 `demo_5` 直接 `import demo_4`。
  - 优先复用现有 PostgreSQL（若现场支持 `pgvector` 则直接保存向量索引），不额外引入不必要的数据库。

### 3. 五方面 Skill 的检索策略指导

在 `skills/radar-research`（`SKILL.md` 及 `methods/*.md`）中补充如下研究指导，由 Deep Agents 自主选择工具、改写 Query 与追问；**不得**重新引入 `propose_move` 或强制工具路由 Router：

| 研究维度 | 研究方法 | 优先使用的工具 |
| --- | --- | --- |
| Q1 新颖性 | 发现历史上语义相似的技术，比较技术差异 | `search_sources`（Document Retrieval） |
| Q2 技术发展 | 追踪同一企业、产品的发展阶段与未决问题 | `graphrag_search` + `search_memory` |
| Q3 稀缺性 | 发现不同企业的可比技术案例 | `search_sources` + `external_search` |
| Q4 技术关联 | 调查企业、产品、技术之间的具体关系 | `graphrag_search` |
| Q5 业务相关性 | 依据正式政策条款与技术证据判断价值 | `read_policy` + 必要的检索工具 |

### 4. 证据、去重与工程红线

- **统一 Source Reference**：所有检索结果必须携带可回查的 `content_id`、`article_version` 与段落位置，供 `read_source` 回读和 Python 核验。
- **时间截断防泄露**：所有历史检索（含向量检索）必须严格过滤 `published_at < cutoff`（及已核验时间上界）。
- **同源去重与线索定位**：GraphRAG 和 Memory 的历史判断仅作研究线索，引用前须回读原文；多路检索命中同一文章版本与段落时共用引文，同一篇文章的多个片段只计为一个独立来源。
- **真实检索底线**：Ranking、RRF Fusion、Reranking 属于 Retrieval Pipeline 内部逻辑，通过正常 Tool Response 进入 Deep Agents 上下文。不得用模拟向量结果或普通 SQL `LIKE` 冒充真实向量检索或 GraphRAG。

### 5. 分阶段实施与验收标准

执行前须先做只读现场核查：确认老板网站/采集端是否已有入库事件或增量接口、现场 PostgreSQL 是否支持 `pgvector`、Embedding 模型/维度/预算配置，以及线上镜像覆盖层（`deploy/field-preflight` 与 `deploy/graph-site`）的构建边界。涉及付费 API 批处理、全库回填或镜像部署前，须先列出范围并经人工确认。

- **阶段 1（当前优先）：入库向量化 + Document Hybrid Retrieval + Skill 补充**
  - 完成文章新增/更新自动分段与向量化、存量回填（幂等、失败可重试）、`search_sources` 升级为 Hybrid Retrieval、以及五方面 Skill 检索指导补充。
- **阶段 2（后续扩展）：Memory 语义化与 GraphRAG 深化**
  - 为 `search_memory` 补充语义检索；为 `graphrag_search` 扩展关系类型、时间过滤与有限多跳能力。

**阶段 1 验收（以一篇从未研判过的测试文章为准）**：
1. 文章从正常入口入库，不启动研究 Agent，可查到该版本的可检索段落数、向量模型标识与索引完成状态。
2. 用措辞不同的同义问题查询，记录**向量检索路径**实际返回的段落，通过 `read_source` 打开原文核对一致；混合检索输出能明确区分向量命中与关键词命中。
3. 修改正文后重新入库，默认检索命中新版本；重复投递同一版本或中断重试不产生重复段落；历史报告仍可追溯当时引用的旧版本。
4. 分开统计新增文章数、历史回填数、失败待重试数及实际 Embedding 调用量，与图谱候选/已批准关系统计独立。

## 实施状态

本机专用 PostgreSQL 和交接版网站已经完成两篇关联测试新闻的真实联调。研究工作流在进程内运行，重启遇到尚在研究中的任务会标记为 interrupted 并留草稿。已提交的交付可独立恢复。可选外部搜索经业务工具访问；本轮两份报告的正式引用均来自网站原文。

| 业务验收 | 本机实测结果 |
| --- | --- |
| 三月（510301） | 免费模型首次 429，2 次调用后留草稿，零正式事实和网站收据。再次研究 12 次调用，通过同版评审和引文核验，A 冷板确认送样。 |
| 七月（510701） | 10 次调用。初始召回三月的 3 条事实、5 个问题和研究档案。实际打开五方面方法、调用图检索和历史查询，正式报告引用 2 篇原文。公司交付与本批 B 冷板成立，A 的商业交付仍待查。 |
| 记忆与交付 | 两份报告均获 satisfied 和 APPLIED。已登记 7 条事实记录、11 条未决问题、7 条有出处的关系记录。浏览器实测与已保存报告逐字一致。原内容重发均返回 created=false，收据、网站元数据、事实与模型次数维持原值。 |

GraphRAG 当前在 PostgreSQL 查询带原文段落的一跳关系。多路检索共享同一原文引文标识。长期事实按结构及引文去重，跨文章改写相同事件仍可能形成多条记录。实际输入是两篇获准使用的测试新闻，正式老板站的部署需使用其端点、授权库和文章。模型证据见 evidence/live-business.json，页面证据见 evidence/live-website.json，操作见 RUN.md。

### 单篇入库检索试点（2026-11-30）

已实现 `RADAR_INDEX_ARTICLE_ID` 指定一篇公司新闻或行业媒体文章的独立监听。通过原有 Connector 读正文并校验版本，复用 `read_source` 的分段规则，在 Agent 库中事务性切换当前版本。全文与真正的向量检索按 RRF 合并，`search_sources` 的命中包含原文版本、offset 和两路的实际排名。公司或媒体公开原文由 Connector 限定；现场日期复核、报告核验和图谱审核仍沿用各自的入口。

默认在 Agent 容器内使用 ONNX Runtime、Tokenizers 和量化 multilingual-E5-small（384 维）。匿名首次下载的固定版本权重缓存在 Agent 数据卷，可指定 `HF_ENDPOINT`。保留显式启用的 OpenAI 兼容接口。单篇范围采用精确相似度，数据库支持 pgvector 时可使用其余弦运算符。全库变更清单、规模化向量索引和历史回填尚待后续接入。该试点不能作为全站自动索引或现场部署成功的证据。

可复制的部署与复验步骤见 [单篇试点说明](deploy/semantic/README.md)，实际返回的两个版本、引用、数据库和 ARM64 检查见 [验收记录](evidence/semantic-pilot.json)。

### 阶段 1B 实施定稿：全库自动入库向量化、Connector 收口与 `/review` 搜索页（2026-12-01）

#### 已确认的现场基线
- **单篇语义验收已通过**：文章 `8649` 在目标 Mac 实测中，纯中文意译问题（0 关键词命中）通过向量路径精准召回 3 段英文原文，验证了本地免费模型（`Xenova/multilingual-e5-small`，384 维，存数据卷不入镜像）跨语种语义召回有效。
- **主站数据规模**：`monitored_site` 322 篇 + `media_brief_site` 1,382 篇，合计 **1,704 篇**（含 530 篇 `feed_summary` 摘要与 36 篇缺发布日期的公司新闻）。
- **数据库扩展现状**：主站库 `knowledge_graph` 已启用 `pgvector 0.8.6`；Agent 库 `radar_memory` 已有 `pgvector` 扩展文件，待启用。
- **Connector 补丁现状**：目标 Mac 原 Connector 在 `1.0.0` 镜像上通过 `apply_patch.py` 注入了 `/v1/capabilities` 与 `report_only`（写入 `STORED_RESEARCH`，不更新 `content` 表）。

#### 架构收口原则（告别两头打补丁）
- 将 `apply_patch.py` 的 `report_only` 写模式与 `/v1/capabilities` **正式合入 `connector/connector_app/app.py`**，通过环境变量 `CONNECTOR_WRITE_MODE`（默认或配置为 `report_only`）切换，彻底淘汰补丁脚本。
- 统一在本机源码修改并构建 ARM64 正式版镜像（`lynnachen/radar-connector:1.1.0-arm64` 与 `lynnachen/radar-agent:0.4.0-arm64`），本机测试与目标 Mac 部署共用同一套镜像与源码，仅通过环境变量区分配置。

#### 具体改造清单
1. **Connector（`connector/connector_app/`）**
   - 合入 `/v1/capabilities` 与 `CONNECTOR_WRITE_MODE=report_only` 逻辑，确保 `report_only` 下绝不执行 `UPDATE content`。
   - 新增只读增量列表接口（如 `GET /v1/articles/changes`），按 `content.created_at` / `content.updated_at` / `source.updated_at` + `content.id` 分页返回 `monitored_site` 与 `media_brief_site` 的文章清单（含 `content_id`、`version`、时间戳等），供增量扫描与全量回填复用。
   - 在 `adapter.py` 中确保 `feed_summary` 正确标记 `body_kind="excerpt"`；继续以 `version`（标题 + URL + 正文哈希）判定正文是否变更。
2. **Agent 全库自动索引、历史回填与 `pgvector`（`demo_5/src/radar5/`）**
   - 在 PostgreSQL `radar_memory` 启用 `pgvector`（`CREATE EXTENSION IF NOT EXISTS vector;`），保存真实 `vector(384)` 向量列用于全库高效检索（同时保留 SQLite / 无 `pgvector` 的本地离线回退以支持单元测试）。
   - 将 `vector_index.py` 从单篇 `RADAR_INDEX_ARTICLE_ID` 升级为**全库多文章索引与混合检索（全文 + 向量 + RRF）**：后台定时调用 Connector 增量列表接口（保留重叠扫描窗口与游标持久化），自动发现新增与正文变更文章、切段对齐 `source_spans()`、计算向量并事务性切换版本（同时向后兼容单篇试点模式）。
   - 提供可断点续跑、幂等去重的存量回填入口，用于免费补跑存量 1,704 篇，分开统计新增数、回填数、失败待重试数与实际 Embedding 次数。
   - 坚守原有红线：缺 `published_at` 的文章照常入索引，但正式研判 `search_sources` 仍严格执行 `published_at < cutoff` 与权限/版本校验；不把模型文件打进 Docker 镜像。
3. **`/review` 只读语义搜索与索引状态页（`deploy/graph-site/` 或收口后的现场应用）**
   - 在现有 `/review` 页面增加只读标签页（不改动主站菜单和页面），遵循现有安全响应头与免密只读约定：
     - **索引状态概览**：展示全库已索引文章数、活跃段落数、待重试/失败数、最近同步时间、模型及 `pgvector` 启用状态；
     - **只读语义搜索框**：支持输入自然语言查询，调用全库 Hybrid Retrieval（可切换/展示 `vector` 与 `lexical` 命中路径、文章标题、段落 offset、版本号、摘要标记及原文片段，不触发研判、不修改数据）。
4. **验证与交付边界**
   - 完成 Connector 单测、Agent 全库增量/回填/混合检索回归、`/review` 新页面回归以及原有 68 项与图谱页回归。
   - 本机构建并本地校验 `lynnachen/radar-connector:1.1.0-arm64` 与 `lynnachen/radar-agent:0.4.0-arm64` 镜像及部署说明；Docker Hub `push`、目标 Mac 切换与全库 1,704 篇回填执行须在人工确认后操作。

### 专项性能优化补充（2026-12-03）

Agent 后端提速计划（v1，暂不做 SSE 与前端改造；涵盖 Skill 预注入、Rubric 证据包单轮评审、放开 `read_source` 锁粒度、全库检索并发校验与去冗余扫描、Worker 有界并发与评审模型分层）独立维护于 [PLAN-PERF.md](PLAN-PERF.md)。

### 稳定性排雷修复补充（2026-12-07）

针对 `0.5.0` 真实长篇英文新闻 + DeepSeek 研判实测与逐行代码审计发现的 6 项稳定性隐患（修改阶段拔工具致 `DSML` 死循环、开场政策截断与 `UNKNOWN_CLAUSE`、`verify()` 重爬公网网页、评审附件 marker 容错、JSON 前后客套话兼容、同文章并发防重）的专项修复计划独立维护于 [PLAN-FIX.md](PLAN-FIX.md)。

### 代码地图与目录分层整理补充（2026-12-07）

在 `0.5.1` 稳定性修复及 111 项回归全绿后，将 `src/radar5/` 按 `api / agent / domain / retrieval / legacy` 分层整理、简化 Docker 打包清单并配套产出 1 页纸《代码地图与报错速查手册》（`CODE-MAP.md`）的纯整理计划独立维护于 [PLAN-CLEANUP.md](PLAN-CLEANUP.md)。

#### 阶段 1B 本机实施记录（2026-12-01）

- Connector 正式源码支持默认 `report_only` 和鉴权的 `GET /v1/articles/changes`。以变更微秒、文章 ID 为游标，每轮固定上界。正文权限与版本仍由单篇原文接口校验。
- Agent 全库 worker 自动发现公司新闻、行业媒体；独立回填命令登记持久任务。每页清单与待办队列事务提交，逐篇失败可重试。研判复用全库排名和原文 offset；`/review` 的“文章搜索与索引”支持只读搜索、状态与来源链接。
- 本地合成样本验收覆盖同一时间戳分页、两篇增量与一篇历史回填、恢复游标、正文更新、失败恢复、缺日期摘要及原文版本核对。实际测试了 PostgreSQL 的 `vector(384)`、无扩展回退、SQLite 和浏览器标签页。字段及具体返回见 [验收记录](evidence/corpus-release.json)，两份镜像的服务配置与回填操作见 [部署说明](deploy/semantic/README.md)。
- 现场 1,704 篇是部署规划中的存量规模，本机数据与回填数量单独统计。
