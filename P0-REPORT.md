# demo_5 P0 验收报告

结论：P0 通过，满足进入 P1 的技术条件；本次交付止于 P0。Windows、独立 CPython 3.12.10 虚拟环境，include-system-site-packages=false。Deep Agents 0.7.41，LangChain 1.5.2、langchain-core 1.8.4、LangGraph 1.2.24、pytest 9.2.0。完整解析结果见 requirements-p0.lock，wheel 哈希见 evidence/wheel.sha256。

## 实测记录

| 证据等级 | 对象 | 结果 |
|---|---|---|
| 设计合同 | 已冻结 H/C/M/G、Provider/Consumer、Skills、核验、工作流和提交边界 | PLAN.md 写明 P0–P5。P0 只实现 Runtime、Recall/Retrieval、受控 Context/工具拦截和日志的最小切面 |
| Mock / 基线 | 6 个能力/回放测试，2 个五问、预算及引文测试，1 个移植的盲评测试，3 个隔离、情节记忆、外图 checkpoint 测试 | 验证禁用一个 Provider 不影响另一项，图/文本样例切换、未知配置拒绝、同一来源过滤、拒绝旧版本和杜撰引文、状态可重开；checkpoint 用真实 LangGraph InMemorySaver 和回放 Runtime，不是跨进程恢复 |
| 真实 SDK + 本地模型 | 4 个 Memory × Retrieval 组合穿过外图与 create_deep_agent；另 1 个原生 Skill 发现测试 | 每个组合 3 次模型调用、2 次工具提议。逐次比对 callback 和 _generate 看到的完整消息、绑定工具 schema、生成参数（含 stop、temperature 等）。允许工具执行一次；禁止工具返回错误 ToolMessage、函数体执行零次。Skill 验证原生发现而非研究质量 |
| 安装与复验 | 基于 wheel 的 pytest；再从空的 D:/demo_4 目录执行 python -I，对已安装包运行同一组测试 | 项目内 17 passed in 21.45s；项目外 17 passed in 4.99s；0 failed，0 skipped；不是 34 个不同用例。pip check 无损坏依赖 |
| 未运行 | 在线模型、提供商 HTTP 序列化、async/stream、完整 H/C/M/G 研究质量、GraphRAG、真实数据库与网站写回 | 这些能力没有 P0 实测结论。text/graph/dossier 是带不同返回值的确定性 fixture；本轮没有实现正式检索器、领域决策器或记忆整合 |

第一轮 13/13 通过，但取得证据时还发现额外的 SDK 默认工具，因此继续加固再验收。初始与最终模型上下文分别见 evidence/initial.jsonl 和 evidence/sdk-final.jsonl。JUnit 文件为 evidence/pytest.xml（项目内）及 evidence/isolated.xml（项目外）。验收测试拒绝 socket connect/connect_ex 和导入旧包，检查安装包定位在虚拟环境 site-packages、同级旧包在当前搜索路径不可发现。

## 实际顺序和 Adapter 差异

最终轨迹共 12 条：
1. research.opened — 固定样例、Provider 绑定
2. hook.before_model → model.request_prepared — Context 投影，实际模型请求
3. decision.recorded → tool.settled — read_fixture 获准，执行一次
4. hook.before_model → model.request_prepared — 含上次工具结果
5. decision.recorded → tool.settled — commit_archive 拒绝，函数体不执行
6. hook.before_model → model.request_prepared — 错误 ToolMessage 对模型可见
7. research.settled — 研究节点按纯字符串草稿返回

- 旧包依赖锁中的 LangChain 1.3.18 / LangGraph 1.2.11 与此次 Deep Agents 的最低要求不符，采用独立虚拟环境和依赖锁。
- create_deep_agent(tools=...) 的实际模型请求初次带有 ls/read_file/write_file/edit_file/delete/glob/grep/task 等默认工具。Adapter 在 wrap_model_call 的 request.override 中筛选工具菜单；在 wrap_tool_call 对业务操作再作准入。最终请求只见 read_fixture 和用于验证拒绝路径的 commit_archive。此结果覆盖同步脚本用例，未测试任意伪造的 SDK 内部调用路径。
- 模型调用前 middleware 用于选择数据。on_chat_model_start 用于记录模型入口消息、已绑定工具及生成控制参数，再由独立的本地模型 _generate 捕获进行对账。未把 middleware 的中间快照称为最终请求，未将本地模型边界等同于真实供应商 HTTP。
- 外图以 research(subject) → str 调用实际或回放运行时。业务服务只接收普通 Python 值。这里的字符串是最小 P0 草稿，结构化业务报告与完整失败状态后续按 PLAN.md 落实。
- JSONL 为单 run 同步探针，一文件一次创建，拒绝覆盖，同一 run 的序列单调。不作为生产 outbox、跨进程并发日志或审计脱敏实现。

## 实际文件及来源

- 规划与打包：PLAN.md、P0-REPORT.md、pyproject.toml、requirements-p0.lock、.gitignore。
- src/radar5：__init__.py、core.py（协议/Provider/配置）、adapter.py（外图和 SDK Hook）、events.py、probe_model.py、probe.py。
- 复制基线：contracts.py、evaluation.py、episode.py（demo_4/memory/types/episodic.py）、domain/radar_spec.json；baseline.py 从 demo_4/validation/evidence.py 复制引文定位与验证，从 verification_plan.py 复制 final_reservation。所有引用改为包内路径。
- Skill：skills/radar-research/SKILL.md 加 methods/ 下 business_relevance.md、common.md、connections.md、dynamics.md、novelty.md、rarity.md 六个从 demo_4 复制的资源。
- tests：conftest.py、test_baseline.py、test_capabilities.py、test_isolation.py、test_native_skill.py、test_sdk.py、test_question_eval.py。最后一项从 demo_4 移植并调整 import。
- 产物：dist/radar_demo5-0.0.1-py3-none-any.whl，evidence/ 下的两个 JSONL、两个 XML 和 wheel.sha256。虚拟环境、build 目录、缓存及 egg-info 为生成文件。

## 复现命令（PowerShell，从项目目录执行）

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
# 新环境先使用 Python 3.12 创建 .venv；安装依赖锁后即可离线打包、测试。
& ./.venv/Scripts/python.exe -m pip install -r requirements-p0.lock
& ./.venv/Scripts/python.exe -I -m build --wheel --no-isolation
& ./.venv/Scripts/python.exe -I -m pip install --no-deps --no-index --force-reinstall ./dist/radar_demo5-0.0.1-py3-none-any.whl
& ./.venv/Scripts/python.exe -I -m pip check
& ./.venv/Scripts/python.exe -I -m pytest --import-mode=importlib -q
# 探针要求新的日志路径，可多次运行。
$trace = Join-Path 'evidence' ('probe-' + [guid]::NewGuid().ToString('N') + '.jsonl')
& ./.venv/Scripts/python.exe -I -m radar5.probe $trace --retrieval text --memory dossier
```

P1 可在这个同步 Adapter 上实现真正的领域动作和五问状态。在启用其他调用模式、远端模型或正式写入以前，分别增加相应边界的验证；本次没有启动 P1。
