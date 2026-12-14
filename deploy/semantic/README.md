# Radar 专题简报、文章自动索引与原文搜索

目标镜像为 `lynnachen/radar-agent:0.6.1-arm64`，沿用 `lynnachen/radar-connector:1.1.0-arm64`。以下 `connector`、`agent` 代表实际 Compose 服务名，可用 `docker compose config --services` 查看。构建、发布、现场切换分别需要确认。

## 从 Agent 0.6.0 升级到 0.6.1

只更新 Agent。保留现有主站、Connector、网络、凭据、政策、数据库、索引卷和 E5 缓存。无需回填历史文章。下方双服务安装步骤仅供首次部署使用。

1. 镜像发布且获准升级后，记录旧标签、配置和卷，备份 Agent 库。确认 `RADAR_INDEX_MODE=all`，Agent 数据库用户有权首次创建 `radar5_briefings` 表和索引。只将 Compose 的 Agent 镜像改为 `lynnachen/radar-agent:0.6.1-arm64`，执行 `docker compose pull agent`。
2. 通过现场已授权的管理入口调用 `POST /v1/admin/drain`，轮询 `GET /v1/admin/drain`，等到 `safe_to_replace=true` 再执行 `docker compose up -d --no-deps agent`。从 0.6.0 起排空状态也计入正在生成的简报。
3. 确认 `GET /health` 返回 `version=0.6.1`。打开 Agent 的 `/review`，从“专题简报”进入 `/briefing`，确认脚本、历史列表和文章索引状态正常。以上检查无需生成简报。通过后调用 `POST /v1/admin/resume` 恢复接单。
4. 如需回滚，先排空，恢复旧 Agent 标签和配置，重新创建该服务。复核健康状态后恢复接单，保留新增简报表与原有卷。

## 使用专题简报

在原图谱站点打开 `/briefing`。页面免密码，能访问该页面的人可以查看历史并发起模型调用。请将站点限制在可信网络内。反向代理需保留同源访问，转发 `/briefing`、`/review/static/` 及 `/review/api/`。

- 输入 1～5 个关键词，任一主题命中即可入选。默认近 7 天，可选近 24 小时、近 30 天或全部。优先按带时区的发布日期精确筛选。若只有来源原始发布日期，保留原值。无时区时按 UTC−12 至 UTC+14 的可能时间范围与查询窗口是否相交筛选，只有日期时按当地整天估算。近 24 小时也可能包含跨日的边界文章。点击引文编号可回查对应段落和来源。
- 只有两种发布日期都缺失时，才用 `raw_fetch_date`（UTC 抓取时间）检索。抓取时间无法证明文章或事件发生在近期。日期均缺失或原始发布日期格式非法时，只有“全部”可命中。单篇研判仍使用原有严格时间条件。
- 打开页面、回看历史不调用模型。仅当同组关键词和时间窗最近完成的结果为 `verified` 且未满一小时才复用。`no_hits` 保留在历史中，再次生成自动重查。刚同步新文章时可勾选“强制重新生成”。生成请求最多调用模型 6 次，空窗也可能已调用扩词模型。
- 简报独立保存在 Agent 库，核验失败仅留草稿，主站标签和单篇报告保持原样。故障定位见 [代码地图](../../CODE-MAP.md#专题简报061)。

## 单篇研判配置

- `RADAR_WORKER_CONCURRENCY` 默认为 2，在单进程内允许 1 至 4 篇同时运行；设为 1 即串行。并发共享服务商吞吐额度，每篇预算仍独立计量。
- `RADAR_GRADER_MODEL` 可填写同一模型服务下的独立评审模型名，留空沿用 `RADAR_LLM_MODEL`。评审保留原来的调用预算和两轮上限，证据包充足时支持一次判定。

## Mac 首次部署

1. 在维护者发布两份镜像后，更新现场 Compose 对应的两个 `image`。保留 Connector 的正式源码启动命令，移除旧 `apply_patch.py` 构建/启动步骤，以及可能遮盖新源码的旧应用目录挂载。老板网站不需要升级。
2. Connector 设置 `CONNECTOR_WRITE_MODE=report_only`。原有 `CONNECTOR_DATABASE_URL` 连接网站库，`CONNECTOR_TOKEN` 用于授权。网站 ORM 以 UTC 写入无时区的变更时间，因此默认 `CONNECTOR_CHANGE_TIMEZONE=UTC`；`KG_SOURCE_TIMEZONE` 管的是文章发布日期，沿用现场值。
3. Agent 设置 `RADAR_INDEX_MODE=all`，清除旧 `RADAR_INDEX_ARTICLE_ID`。保留 `RADAR_MEMORY_DATABASE_URL` 指向 Agent 库 `radar_memory`、`CONNECTOR_URL` 指向该 Connector 的 `/v1`、`AGENT_DATA_DIR=/data` 以及原来的数据卷。采用 `RADAR_EMBEDDING_PROVIDER=local`。原有 `models/e5-761b726d` 缓存可直接复用；空卷会匿名下载固定版本并校验哈希，可用 `HF_ENDPOINT` 配置镜像源。模型文件不在应用镜像中。
4. 新镜像已发布并获准切换后，在原部署目录执行以下命令，避免重新创建网站或删除数据卷。

```sh
docker compose pull connector agent
docker compose up -d --no-deps connector
docker compose up -d --no-deps agent
docker compose ps connector agent
```

Agent 启动时在其专用数据库尝试 `CREATE EXTENSION IF NOT EXISTS vector`。已安装扩展文件且具备权限时，创建 `vector(384)` 列及 HNSW 索引，并迁入原试点的已有向量。状态页显示实际结果。若显示未启用，数据库仍能以真实向量做精确比较；需由该库所有者在 `radar_memory` 启用扩展并重启 Agent 才会切换至 pgvector。首次迁移会写 Agent 库，请为已有数据保留备份。

## 日常增量与历史回填

现场从原有方式打开 `/review`，选择 **文章搜索与索引**。新增的公司新闻和行业媒体文章可自动进入索引，无需指定文章 ID，也无需发起研判。默认每 60 秒扫描，每页 50 条，每轮回看 120 秒（`RADAR_INDEX_POLL_SECONDS`、`RADAR_INDEX_PAGE_SIZE`、`RADAR_INDEX_OVERLAP_SECONDS`）。首次连接以 Connector 数据库的当前时间为起点并回看重叠窗口。游标与待办队列在同一事务提交。超过重叠窗口才补写旧时间戳的数据，不能保证由增量扫描发现。

**历史回填单独启动。** 获准处理存量后，执行以下命令。命令向 Agent 数据库登记任务后退出；正在运行的全库 worker 负责扫描、计算及失败重试。容器重启可续跑，重复提交不会重置游标。

```sh
docker compose exec agent python -m radar5.index_sync backfill
```

状态页的“回填扫描完成”表示清单已读完；再核对待处理、待重试、已索引和活跃段落数。已索引数按 Agent 库已发布的当前版本统计。返回搜索结果前会再次向 Connector 检查原文是否仍可读取、版本是否一致。已移除或转为非公开的文章不会作为命中返回。状态计数可能暂时包含上次发布后在主站移除的文章。

搜索框可用中文提问。每条命中包含原文链接、正文片段、从零开始的 offset、版本、摘要标记及 `vector` / `lexical` 路径。缺发布日期的文章可在此查找，正式研判仍须满足 `published_at < cutoff`。状态页搜索使用本地模型，不发起研判、回填或图谱审核。向量调用统计取自 Agent 持久卷的预算账本；只读页面查询不写入该账本。需要暂停文章同步时设置 `RADAR_INDEX_MODE=off` 并重新创建 Agent。恢复原版须还原两份镜像标签和原模式配置，保留原卷。

## 本机复验

从 `technology-radar` 根目录构建。Agent 使用已有 0.3.0 ARM64 运行时及独立构建文件允许清单，Connector 直接使用正式源码。

```sh
docker buildx build --platform linux/arm64 --load --provenance=false -t lynnachen/radar-connector:1.1.0-arm64 connector
docker buildx build --platform linux/arm64 --load --provenance=false -f demo_5/deploy/semantic/Dockerfile -t lynnachen/radar-agent:0.6.1-arm64 demo_5
```

构建后先核对 ARM64 架构、版本标签、现场 `compat.app` 和 `/health`。检查 `/opt/radar/compat/static/` 下的 `briefing.html`、`briefing.js`，确认三个简报模块可导入、`python -I -m radar5.index_sync --help` 退出 0。构建清单检查不能代替容器内自检。

注意，旧的 [向量复验脚本](../../scripts/verify_corpus_images.ps1) 固定使用 `0.5.1-arm64`，其结果不能作为 0.6.1 镜像的验证记录。
