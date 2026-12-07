# Radar 文章自动索引与原文搜索（阶段 1B）

交付镜像为 `lynnachen/radar-connector:1.1.0-arm64` 和 `lynnachen/radar-agent:0.5.0-arm64`。升级前记录现有服务名、镜像标签与挂载卷；沿用原来的数据库、网络、模型缓存和研究凭据。以下 `connector`、`agent` 代表实际 Compose 服务名，可用 `docker compose config --services` 查看。

## 从 Agent 0.4.1 升级到 0.5.0

本次交付只更新 Agent。待确认并发布镜像后，沿用现有 Connector、策略、模型缓存、数据库与索引卷。只把 Compose 的 Agent 标签改为 `lynnachen/radar-agent:0.5.0-arm64`。升级前沿用现场排空入口，等待 `safe_to_replace=true`；执行 `docker compose pull agent`、`docker compose up -d --no-deps agent` 后核对 `/health` 版本，再沿用现场恢复接单入口。回滚时同样排空并恢复旧 Agent 标签与原配置。

- `RADAR_WORKER_CONCURRENCY` 默认为 2，在单进程内允许 1 至 4 篇同时运行；设为 1 即串行。并发共享服务商吞吐额度，每篇预算仍独立计量。
- `RADAR_GRADER_MODEL` 可填写同一模型服务下的独立评审模型名，留空沿用 `RADAR_LLM_MODEL`。评审保留原来的调用预算和两轮上限，证据包充足时支持一次判定。
- 本次升级复用已有索引，无需执行历史回填。下文的双服务安装和回填命令用于首次部署。

## Mac 部署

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
docker buildx build --platform linux/arm64 --load --provenance=false -f demo_5/deploy/semantic/Dockerfile -t lynnachen/radar-agent:0.5.0-arm64 demo_5
```

在 Windows 本机，从 `demo_5` 运行 `scripts/verify_corpus_images.ps1 -ModelDirectory <已缓存的models目录>`。脚本使用独立的 Docker 内部网络、两份业务镜像、一次性 PostgreSQL 双库和只读权重挂载；退出时清理本次数据库容器和网络。加 `-WithoutPgvector` 可对照普通 PostgreSQL。检索测试和现场样本均可与 [原单篇试点记录](../../evidence/semantic-pilot.json) 对照。
