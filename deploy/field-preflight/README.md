# Marvell 单篇候选 · 老板机本地构建

此包用于已运行现场兼容版的 Apple 芯片 Mac。包内为四个经过本机回归的 Python 模块与 Dockerfile；模型密钥、草稿、数据库连接串及文章内容均由原现场环境保管。仅在现场本地构建，不需要推送 Docker Hub。

## 构建

在解压目录运行整个命令块。先确认基础镜像 ID 与现场导出的运行记录一致，再创建新标签。原服务、镜像与 Compose 在构建期间仍使用原配置。

```sh
(
  set -eu
  shasum -a 256 -c SHA256SUMS
  base=radar-agent-local:0.2.0-multi-compat-reader-fix
  expected=sha256:f22f52eee82e5f1bbcae4cbefa9eed700749f10ffc5e426bca9171ef010f3094
  test "$(docker image inspect --format '{{.Id}}' "$base")" = "$expected"
  docker build --pull=false --platform linux/arm64 -t radar-agent-local:0.2.0-marvell-preflight-rc1 .
)
```

## 仅放行一次验证

由现场执行者核实实际 Compose 项目、服务名、当前排空状态和待交付队列。使用现场现有的维护窗口，仅切换 Agent 到新标签；沿用原 Connector、独立记忆库、审阅页、策略及认证配置。启动后核对实际镜像 ID、健康状态及 Connector 的 report_only 能力。每日更新与批量图转换继续关闭。

检查文章 7948 的版本及三次历史任务。第 3 次记录的文章版本为 10c3f5a674a69880467210c21a192cd2413df557861ab2c4863fa40f49d31487。若版本变化、没有单篇隔离窗口或累计账本不足，记录差异并暂停。经现场授权的本次任务最多 20 次模型调用，保留历史账本；新 request_id 用于第 4 次，重发沿用该 ID。仅提交这一篇后恢复排空。避免执行旧的恢复锁脚本。

通过条件为同版 satisfied、Python 核验通过、正式报告持久化，并在现场审阅界面打开、查回争议引文。兼容 Connector 使用 STORED_RESEARCH 回执。核对 phase_calls 总和与 model_calls，保留镜像 ID 与任务 ID。失败只留草稿，不自动重试或开第 5 次。

每个正常大小的最终候选会在原独立库 compat_review_audit 表留下 action=candidate_preflight、target=该 job_id 的记录。details 包含候选原文、摘要、阶段、当时的引文登记和发现的问题；政策版本及快照仍在同一任务记录。按 created_at 读取，对照评审 candidate_hash。恢复旧版时切回原标签，保留所有研究数据和审计记录。
