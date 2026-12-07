# 使用本机 Radar

本机交接版入口为 http://127.0.0.1:18767/ 。三月和七月两篇是隔离测试新闻。选择文章可查看数据库中网站实际应用的判断，点“查看分析”打开交接版 ExpertAnalysis 组件并读取对应任务报告。重新分析会创建新任务并占用该篇剩余模型额度。本轮累计限额为每篇 20 次。

## Windows 运行

在项目目录执行以下命令。start 仅启动本机 PostgreSQL、既有 Connector、Radar 服务和交接版网站，默认不提交研究。stop 通过各项目服务专有运行标记通知进程退出，最后停止专用 PostgreSQL。

```powershell
Set-Location 'D:/huawei/workflows/technology-radar/demo_5'
& ./.venv/Scripts/python.exe -I scripts/local_radar.py status
& ./.venv/Scripts/python.exe -I scripts/local_radar.py start
& ./.venv/Scripts/python.exe -I scripts/observe_local.py
& ./.venv/Scripts/python.exe -I scripts/local_radar.py stop
```

网站是 18767，业务 API 是 18765，Connector 是 18766；均绑定 127.0.0.1。网站代理代为附加服务鉴权。业务接口可通过本机交接网站调用：

```powershell
$base='http://127.0.0.1:18767/api/expert-agent'
Invoke-RestMethod "$base/articles/510701/results"
# 初次提交；相同 request_id 重放不会再次生成报告
$job = Invoke-RestMethod -Method Post -Uri "$base/jobs" -ContentType 'application/json' -Body '{"content_id":510701,"request_id":"demo5-live-510701"}'
Invoke-RestMethod "$base/jobs/$($job.id)"
Invoke-RestMethod "$base/jobs/$($job.id)/result"
# 对已完成、交付待定的任务，仅重发固定结果
Invoke-RestMethod -Method Post -Uri "$base/jobs/$($job.id)/retry-save"
```

## 数据和配置

本机目录 .radar5/private 使用当前 Windows 用户 ACL，包含专用数据库及随机服务凭据。55435 端口上的 radar5_site 存放测试站文章及 Connector 收据，radar5_memory 存放研究任务、事实、关系、问题和调用额度。保留该目录才能延续资料、交付记录与预算。stop/start 不清空它。不要复制该目录或服务原始日志到报告中。

本机脚本从获准的项目配置在进程内读取模型设置，从关联配置读取可用的外部搜索设置。正式政策由 AGENT_POLICY_DIR 指向的配置提供。独立业务服务工厂为 `uvicorn radar5.api.business_api:application --factory`，需要 RADAR_MEMORY_DATABASE_URL、RADAR_LLM_BASE_URL、RADAR_LLM_MODEL、RADAR_LLM_API_KEY、AGENT_POLICY_DIR、CONNECTOR_URL（以 /v1 结尾）、CONNECTOR_TOKEN、EXPERT_SHARED_TOKEN。AGENT_DELIVERY_ENABLED 控制网站交付，TAVILY_API_KEY 启用可选公开搜索。不得将测试脚本改为指向生产库。

## 维护与复验

独立安装使用本项目 wheel。离线回归使用 .venv/Scripts/python.exe -I -m pytest --import-mode=importlib -q。真实现场监控用 observe_local.py；页面与数据库判定的逐篇交叉验证用 scripts/verify_display.py，成功时生成站点截图和 JSON。模型限流或评审失败保留草稿；恢复前先检查剩余调用数。重试正式交付使用网站 retry-save，不能用“重新分析”替代。

## 已交付样例

| 文章 | 正式研究任务 | 页面 |
| --- | --- | --- |
| 三月 A 冷板送样 | expert-d61bc1facb0642e5b281a0543822e42b | http://127.0.0.1:18767/news/510301 |
| 七月 B 冷板商业交付 | expert-e267c323f4ac44bdaeae8614845b9226 | http://127.0.0.1:18767/news/510701 |

两份已保存报告随时可查看，查看不调用模型。三月已用 14/20 次，七月已用 10/20 次。“重新分析”会消耗新额度；仅需复查回写时使用 retry-save。页面核验可用本机 Edge；重放核验限定本机上述两篇，仅重发相同的已核验结果。

```powershell
& ./.venv/Scripts/python.exe -I scripts/verify_display.py 510301 510701
& ./.venv/Scripts/python.exe -I scripts/verify_delivery.py
```

本机安装含项目虚拟环境、已校验的独立 PostgreSQL 16.16 二进制、已构建的 local_site 页面，以及上级目录随交接提供的 Connector 和政策。业务 wheel 可独立安装，不导入 demo_4。安装本机操作脚本还需要项目的 handoff 可选依赖和 Edge。网站前端的锁定依赖和构建命令位于 local_site/package-lock.json 与 package.json。私有目录的 model-id.txt 保存本机模型选择；当前采用支持工具调用的免费模型，备用同档路由也计入该篇累计额度。首次配备的模型已无服务端点。
