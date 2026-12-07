# demo_5 P1 验收报告

2026-11-23。P1 工程验收通过，满足进入 P2 的前置条件。本次交付止于 P1。

## 可以复核的结论

| 验证层级 | 验证对象 | 实测结果 |
|---|---|---|
| 领域 Provider 与离线 CLI | 预标注原文、两种 H 配置、三月和七月、五问正反例、局部修复及预算 | 33 项 P1 领域测试通过。CLI 使用已安装的 wheel；独立进程检查执行时没有加载 Deep Agents、LangGraph 或 LangChain |
| 真实 SDK 与本地固定模型 | LangGraph 外图 → Deep Agents → 领域 Hook → 回执 → 下一轮模型输入 | 6 项 P1 集成测试通过。两种 H 配置各实际派发 8 次模型请求。其余 4 项覆盖模型直接结束、禁止工具、一次提议多个动作和研究预算耗尽 |
| P0 回归 | Provider 切换、M/G 独立开关、工具拦截、完整模型请求、Skill 发现、checkpoint、安装隔离及基线 | 原有 17 项全部通过，原测试文件沿用 |
| 合并验收 | 项目内和项目外执行同一组已安装包测试 | 项目内 56 passed in 9.18s；从 D:/demo_4 执行 56 passed in 7.86s。两次均 0 failed、0 skipped。pip check 通过 |
| 研究假设 | 真实 LLM 是否因此找到更有价值的证据、提升五问质量 | 本阶段未测。固定模型的输出由脚本提供，未连接在线模型。H/C/M/G 的研究效果仍待受控实验 |

JUnit 原件为 [项目内结果](evidence/p1-pytest.xml) 和 [项目外结果](evidence/p1-isolated.xml)。[SDK 原始轨迹](evidence/p1-sdk.jsonl) 含 34 条事件。Deep Agents 0.7.41，LangGraph 1.2.24，LangChain 1.5.2，沿用 P0 环境和依赖锁。0.1.0 wheel SHA-256 为 `4F2ECA467F2BBA6936432464C0267834CF9E7B862FE2083E2414BE48CC409DA9`。

## 运行边界和实际接口

- `Profile.domain` 在组合入口绑定 H0 `generic` 或 H1 `five-dimension`。Consumer 调用同一个 `DomainCapability`。研究节点传入本次 `Session` 以走 P1 路径，原 P0 探针仍由原入口运行。
- LLM 通过 `propose_move(ResearchMove)` 提出假设、当前缺口、问题版本、查询或动作目标。支持检索、直读、提交、登记不足、改问和申请收尾。H1 向实际模型请求提供包内五方面方法，结合未读关键材料、失败回执、各问所缺证据及无命中检索产生建议。可先搜再读，也可直接读已知附件。H0 关闭专家方法与建议。两组保持同一输入材料、动作接口、来源权限、事实核验、预算和收尾门槛。
- Python 逐问审核 `ResearchMove`，维护 `DimensionCheck` 及独立问题修订号。每次返回 `DecisionEvent`，含提案、准入、原因、回执及动作前后 `TurnDirective`。原文以阅读返回的 R- 句柄解析，核对文档、版本、段落、字符范围后绑定 E-。提交先暂存绑定，错误产品归属和混入假引文不会把候选变为可交付事实。保留其他问题的结果和待修项。相同调用 ID 和提案可在同一 Session 重放，换提案复用 ID 会报错。
- 新颖性检查本次披露与可比、更早的历史材料；动态检查主体、事件、归属公司和批次；稀缺性区分同行实现与合格参考总体；技术关联要求具体关系及两个端点；业务相关性同时要求本次原文与适用的正式政策条款。原文或政策条件不足时保留缺口。未计算行业比例、未生成追踪或优先级业务标签。
- 复用五问契约与资源、`final_reservation`、引文验证及逐项提交回执。按最大模型调用数扣留收尾额度，检索次数、新读文档数和读取字符数另行准入。只有五问均已处理、有当前可用原文证据、关键附件已读且无待修项，才可交给终审。五问允许如实登记 `PARTIAL` 或 `INSUFFICIENT`。`FINALIZE` 表示研究阶段交卷，保留全部缺口；`CONTINUE` 表示拒绝此次收尾，仍可继续研究；`PARTIAL_STOP` 保留已有可用事实并说明中断原因。
- Deep Agents 运行自己的循环。`wrap_model_call` 注入本轮指令、筛选工具菜单、预留调用额度；P0 的 `RequestCapture` 在模型入口记录最终请求。同步工具 Hook 将提案交给 Provider 并返回 ToolMessage。在集成测试中，回调记录的完整消息、工具 schema 和控制参数逐次等于本地模型实际收到的内容。固定脚本的 8 轮分别为读七月、错误归属 A、改为甲公司、逐项登记其余四问不足、申请收尾。

## 案例结果与拒绝原因

以下为独立 CLI 的最终快照。每个案例在测试中都切换过 H0/H1，表中原件来自 H1。

| 输入或故障 | 观察到的事实或拒绝 | 研究阶段 |
|---|---|---|
| [七月只提甲公司](evidence/p1-case-company.json) | A 的三月送样、甲公司七月交付均保留。直接用七月正文提交 A 交付被拒绝，修复后 Q2 为 PARTIAL | FINALIZE |
| [附件确认 A](evidence/p1-case-a.json) | 读到本批次 A 的具名证据后才登记 A 交付，Q2 为 ANSWERED | FINALIZE |
| [附件明确本批唯一型号为 B](evidence/p1-case-b.json) | 登记 B 交付，反证作用域是甲公司七月这一批。A 的送样仍成立。另一个测试把附件改为仅提到 B，此时输出没有排除 A 的断言 | FINALIZE，保留 A 未确认 |
| [关键附件未读](evidence/p1-case-unread.json) | 已核验公司交付，仍以 UNREAD_CRITICAL_MATERIAL 拒绝收尾 | CONTINUE |
| [五问均缺原文依据](evidence/p1-case-insufficient.json) | 无已登记原文证据，单靠填写五个不足无法过关 | CONTINUE |
| [错误引文](evidence/p1-case-bad-citation.json) | BAD_CITATION 拒绝后 Q2 仍待修，其他已接受事实保留。控制错误独立于公开证据缺口 | CONTINUE |
| [模型预算耗尽](evidence/p1-case-budget.json) | 配额 3 次，预留 2 次。只执行 1 次研究调用，后续读操作在执行前被阻断 | PARTIAL_STOP |

只有受控脚本属于固定路径。附加回归覆盖同名产品跨公司或跨批次、撤销已接受引文、旧问题或文档版本、虚构编号、超额阅读、无权限和超截止资料、模型自由文本自称完成。最终测试中无意外失败。

## 实际文件改动

| 位置 | 内容 |
|---|---|
| `src/radar5/domain_types.py`，`harness.py` | 新增提案、决策、指令、来源及目标数据结构，Session、DomainPolicy、CoverageEvaluator、DomainHarness |
| `src/radar5/domain_baseline.py` | 从旧项目复制版本验证、expose/resolve、bind_citations、证据合并、submission_receipt 及 finalization_readiness，改用包内引用 |
| `src/radar5/core.py`，`adapter.py` | 扩展 Provider 配置和协议，接入 P1 研究 Session，保留 P0 路径 |
| `src/radar5/domain_adapter.py` | 新增同步 SDK Hook、模型请求注入、动作派发与中断输出 |
| `src/radar5/domain_cases.py`，`domain_cli.py`，`domain_probe.py` | 七个离线案例、可输入自定义动作的 CLI、真实 SDK 的本地固定模型探针 |
| `tests/test_domain.py`，`tests/test_domain_sdk.py` | 新增 39 项 P1 用例 |
| `pyproject.toml`，`PLAN.md`，`P1-REPORT.md` | 包版本升级为 0.1.0，更新阶段状态，记录验收 |
| `dist/`，`evidence/` | 新 wheel、7 个案例 JSON、1 个同步 SDK JSONL、2 个 JUnit XML。构建同时刷新本地 build、egg-info 和虚拟环境中已安装的本包 |

## 复现

PowerShell，在 demo_5 下使用 P0 的独立虚拟环境。JUnit 默认可重写，探针日志需使用新的文件名。

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:LANGCHAIN_TRACING_V2 = 'false'
$env:LANGSMITH_TRACING = 'false'
$project = (Get-Location).Path
$runner = Join-Path $project '.venv/Scripts/python.exe'
& $runner -I -m build --wheel --no-isolation
& $runner -I -m pip install --no-index --no-deps --force-reinstall ./dist/radar_demo5-0.1.0-py3-none-any.whl
& $runner -I -m pip check
& $runner -I -m pytest --import-mode=importlib -q --tb=short --junitxml=evidence/p1-pytest.xml
& $runner -I -m radar5.domain_cli --domain five-dimension --case b
& $runner -I -m radar5.domain_cli --domain generic --case b
$trace = Join-Path $project ('evidence/probe-' + [guid]::NewGuid().ToString('N') + '.jsonl')
& $runner -I -m radar5.domain_probe $trace
Push-Location 'D:/demo_4'
try {
    & $runner -I -m pytest --import-mode=importlib -q --tb=short "$project/tests" "--junitxml=$project/evidence/p1-isolated.xml"
} finally {
    Pop-Location
}
```

## 适用范围与 P2 准入

P1 证据输入是受信任、预标注、单段的测试材料。公司、批次、明确排他性、关系、可比条件和总体资格由材料提供，领域规则据此判定；这些结果没有验证从任意网页自动抽取正确标签的能力。固定检索仅在传入的试验语料中匹配文本。三月材料被作为可读旧原文提供，本轮没有测跨任务 Memory 召回。

同步路径每轮接受一个研究动作，多动作同轮会在执行前逐条记录拒绝并结束为部分结果。Session、幂等回执和额度属单次进程内研究；JSONL 提供可检查轨迹。长文分页、跨进程恢复、异步流、生产语料、在线模型质量和完整消融仍无 P1 实测结果。P2 可以在这个边界接版本化检索与 Context，届时应使用同一套错误归属、失效引用和关键附件用例检查新 Provider。
