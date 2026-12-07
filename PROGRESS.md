# Radar 业务交付进度

2026-11-24 恢复。唯一实施依据为 PLAN.md。本轮在获准的本机交接站联调。三月与七月的真实报告均已取得 APPLIED，浏览器逐字核对已通过。

## 开始时的环境预检
- demo_5 已有业务入口、原生 Rubric、SQL 存储、网站合同、两张 Mermaid 图及中断前的离线测试；业务测试没有完整成功记录，先复验安装包。
- 当前进程没有设置模型、Connector、Radar PostgreSQL 连接或网站鉴权参数。上级项目配置存在模型相关键。只记录配置是否存在。
- Docker Desktop 引擎命名管道不可用，com.docker.service 停止，常见本机 PostgreSQL 和网站端口初次预检未连接。交接包的部署说明不构成正式网站已经运行的证据。
- 已集中询问可用正式端点与私有配置路径、文章 ID、模型调用限额和授权数据库范围。等待期间继续本地独立工作。

## 恢复
从本目录使用 .venv/Scripts/python.exe -I。测试安装包：设置 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1、LANGSMITH_TRACING=false；运行 python -I -m pytest --import-mode=importlib -q。勿将凭据输出到日志。先查看 evidence 中最新结果，再继续未验证部分。

## 专用本机联调
- 用户已确认复用项目配置，三月和七月各最多 20 次（含评审、修订），合计 40 次。未收到正式站文章编号，使用获批的本地交接版。ID 510301、510701；库 radar5_memory 与 radar5_site，仅监听回环地址。
- 65 项恢复测试通过，见 evidence/business-resume.xml。PostgreSQL 16.16 从 Maven 项目制品下载并校验校验和，位于 .radar5/postgres-bin；独立密码与数据位于限制 ACL 的 .radar5/private。
- 已实测模型端点可达、账号验证 HTTP 200。配置的 nex-agi/nex-n2.5-mini:free 没有可用端点，改用同账号支持工具调用的免费模型。demo_4/.env 缺失；关联 demo_3/.env 有 Tavily 格式配置。所有密钥仅在进程内读取。
- 已实现跨进程、按文章原子预留模型次数的硬限额，修复 Connector 历史搜索词语法，更新五问 Skill 工具说明。增加源关系建索引入口及本机网站运行脚本，页面复用交接版 ExpertAnalysis.tsx 和网站代理。
- 本机入口 http://127.0.0.1:18767/ 。从项目目录用 .venv/Scripts/python.exe -I scripts/local_radar.py status/start/stop 查询或启停，scripts/observe_local.py 查看实际模型次数、状态和事实数。恢复时先查询任务和额度，再决定是否重试。不要复位预算或更改原任务的交付内容。正在运行的在线任务以 PostgreSQL 中的状态为准。

## 现场结果
三月先因 HTTP 429 留草稿，随后成功。七月独立运行成功。两篇累计模型调用分别为 14 和 10，均含评审。页面证据见 evidence/live-website.json 和同目录两张截图。跨任务来源、幂等回写和最终安装包的验证结果见下节。

## 交付验证

- 三月成功任务 expert-d61bc1facb0642e5b281a0543822e42b。失败尝试 expert-fe8d0a4d1240405ebca6e4f2992ac5b2 留草稿，没有事实、问题或回写收据。七月成功任务 expert-e267c323f4ac44bdaeae8614845b9226，初始上下文包含三月的 3 条事实、5 个未决问题和档案。七月读 Skill 的七个文件，调用 GraphRAG、原文检索、历史查询、来源读取和政策工具。
- 两份正式报告首次原生评审即 satisfied。需要修订再通过的分支由真实 SDK 配固定模型回归覆盖。7 条事实记录包含跨任务重述；事件数不能直接用行数替代。
- scripts/verify_delivery.py 比较两库已提交结果、草稿隔离、真实重放前后账本与网站记录。两个 PUT 返回 created=false，结果内容、时间戳和网页元数据相同，未再次触发研究。scripts/verify_display.py 用 Edge 点击查看分析，两页报告文本和任务结果完全一致。证据在 evidence/live-business.json、live-website.json 和 live-site-*.png。
- 修改覆盖 src/radar5 中的研究 Agent、Research Session、业务流程、数据库存储、任务 API、Connector 客户端、图关系索引和五问 Skill。交接页面在 local_site，启动与复验入口在 scripts，配套依赖在 pyproject.toml，业务回归在 tests。PLAN.md 和 RUN.md 与本机交付对应。
- 恢复套件 65 项通过；最终打包时发现迁移后的共通 Skill 遗漏原 P1 回归所检查的时间线说明，恢复该说明并保留原测试。新增跨实例并发预算测试。最终 wheel 安装后 pip check 通过，完整回归 66 项通过，见 evidence/business-final.xml 和 business-final.log。
- 研究中断处理为保存 interrupted 草稿；已提交报告的交付可独立恢复。真实现场没有消耗额外模型额度强制诱发评审修订。此次使用本机交接站和专用 PostgreSQL，正式线上部署不在授权范围。
- 已实测 stop/start。PostgreSQL、Connector、Radar API、交接站四项健康检查全部通过，服务保持运行。重启后再次验证持久化、完全相同的 Connector 重放及两张网页截图，均通过。已测 wheel 校验值见 evidence/business-final-wheel.sha256。

## Marvell 修复候选 · 2026-11-27

本机候选实现了送审前引文登记与显式政策编号检查。在研究模型产出候选后、Rubric 开始前运行；发现问题就把字段路径和问题返回研究模型，重审前同样执行。条款是否语义适用和原文是否足以支持判断仍交给 Rubric。核验后的正文仍需通过既有最终来源检查。实际模型请求按阶段计数，20 次额度的累计上限为 10、14、16、20，节余向后结转。审计在 review.trace、phase_calls、phase_ceilings，失败记录停止阶段。

候选包独立安装在 .radar5/preflight-candidate/venv。完整离线回归 68 项通过，见 evidence/preflight-regression.xml。真实 SDK 搭配固定模型走过预检退修、原生评审退修再通过，以及超阶段预算保存草稿。合成样本的回放 CLI 分别以退出码 1、0 报告修复前和修复后的结果，均消耗 0 次模型调用。

收到现场同次原始草稿、完整引文登记（按引文 ID 建索引的 JSON 对象）与冻结政策包后，在 demo_5 目录执行：

```powershell
& ./.radar5/preflight-candidate/venv/Scripts/python.exe -I scripts/replay_preflight.py candidate.txt references.json policy.json
```

需取得老板机实际部署的 compat-0.2.0 补丁、对应测试和镜像摘要，合并并复验后才可安排一次 Marvell 单篇真实试跑。此条进度只记录本机候选，尚未发布或执行该次现场试跑。

## 现场兼容候选 rc1 · 2026-11-27

已收到且核验交接 ZIP 清单内 36 个文件；导出记录标识现场平台 linux/arm64、基础标签 radar-agent-local:0.2.0-multi-compat-reader-fix。现场依赖 report_only Connector 及 STORED_RESEARCH 回执，部署应沿用现场版本。
在独立候选环境中，原 demo_5 测试 68 项、交接版 Python 测试 40 项、新增现场接线测试 2 项全部通过。两项 PostgreSQL 测试使用新的临时实例。详见 evidence/preflight-regression.xml 和 evidence/field-preflight.xml。测试用了固定模型及模拟 Connector；没有调用现场模型、提交文章或更改老板机。
新增持久审计记录每次候选与同次引文登记，使用原 compat_review_audit 表。合并构建材料见 dist/marvell-field-preflight-rc1.zip。该 ZIP 为现场基础镜像的增量构建包；尚待老板机 ARM64 构建、切换及 7948 单篇验证。
