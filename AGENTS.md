# demo_5 协作规则（AGENTS.md）

## 1. 先看哪两份文档
- **模块分层与排障入口**：[CODE-MAP.md](CODE-MAP.md)
- **本机启动、接口与核验命令**：[RUN.md](RUN.md)

## 2. 常用验证命令
- 运行全部离线回归（含架构边界检查）：
  ```powershell
  & ./.venv/Scripts/python.exe -I -m pytest --import-mode=importlib -q
  ```
- 修改 `src/radar5/` 后如测试依赖已安装 wheel，先重新构建/安装 wheel 再跑回归（见 `RUN.md`）。

## 3. 工作流要求
1. **先分析、后执行**：涉及修改代码、配置、数据库、批处理、构建镜像或外部服务调用前，先只读调查，复述目标并列出改动范围与验收标准，**等用户明确回复“开始执行”后再动手**。
2. **小步改动 + 及时存档**：一次只完成一个清晰子目标，不做顺手的大范围无关重构；验证通过后提醒或协助 `git commit`。
3. **先有证据，再给结论**：仅编译/改完文件不算完成，必须实际运行测试或服务核验并给出真实输出；未运行或结果不确定时明确说明“未验证/证据不足”。
4. **写审分离**：准备构建新版本 Docker 镜像前，建议新开干净对话基于 `git diff` 独立审查改动、核验底线与部署同步。
5. **问题沉淀**：重复踩坑的规则，优先补成 `tests/` 自动测试或检查脚本，而不只堆砌文字提醒。

## 4. 项目红线（不可违反）
- **外部操作禁区**：未经用户明确确认，严禁调用付费模型/外部付费 API、推送 Docker Hub、操作目标 Mac 或指向生产数据库。
- **隐私与凭据**：严禁提交或泄露 `.radar5/private`、`.env`、服务凭据或未脱敏运行日志。
- **核验底线**：严禁削弱 `CandidatePreflight`、`ResearchSession.verify()` 的安全核验，严禁通过删除或弱化测试断言来凑通过。
- **架构分层**：严守 `api/ → agent/ → domain/ & retrieval/` 分层；严禁 `import demo_4`，正式 4 层严禁依赖 `legacy/`（由 `tests/test_architecture.py` 自动守护）。
- **双路径同步**：修改 `src/radar5/` 后，必须核对 `deploy/field-preflight/compat/`、`deploy/graph-site/compat/` 和对应 `Dockerfile` 是否需要同步更新。
