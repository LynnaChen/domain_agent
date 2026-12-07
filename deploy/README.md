# Radar demo_5 Docker 试装
解压整个包。目标机器需要 Linux 容器模式的 Docker、Docker Compose、已运行的 Radar Connector，以及能调用工具的模型服务。首次在线构建需要访问镜像仓库和 Python 包索引。

1. 将 .env.example 复制为 .env。填写老板网站后端的 EXPERT_SHARED_TOKEN（至少 24 位）、现有 Connector 的 CONNECTOR_TOKEN、模型地址、密钥和名称。为独立记忆库生成至少 32 位随机字母数字密码。保留 .env 在目标机上。
2. 用 docker network ls 核对 Connector 所在网络，将实际网络名填入 CONNECTOR_NETWORK。原交接配置默认 radar-pilot_radar，Connector 地址为 http://connector:8080/v1。空网络无法访问现有 Connector。
3. 在解压目录运行以下命令。

```sh
docker compose config --quiet
docker compose build radar5
docker compose up -d --wait --no-build
docker compose ps
```

用浏览器访问 http://127.0.0.1:18768/health 。Radar 使用新的本机端口，可与旧 Agent 并行。网站后端在宿主机时，将其 EXPERT_AGENT_URL 设为 http://127.0.0.1:18768 并重载网站后端；若网站后端在相同 Docker 网络，使用 http://radar5:8765。记录原地址以便切回。现有 Connector 继续读网站数据库；本包提供另一个 PostgreSQL 容器保存研究历史和图关系。首次启动是空研究库。

在网站选择获准试用的文章并提交一次。查看对应任务 /v1/jobs/{id}/result，检查五方面报告和引文。AGENT_DELIVERY_ENABLED=false 时报告可读，网站判定不会更新。启用回写会处理库内已有的已完成待交付任务；先核实这些文章也在授权范围，或用单独 Compose 项目及新的数据卷做正式试点，再设为 true 并重新运行 docker compose up -d。检查回执 APPLIED 并打开原网站确认显示。

## 将预构建镜像带到另一台电脑
在相同 CPU 架构的构建机成功构建后运行以下命令，把生成的 tar 和本压缩包一同交付。
```sh
docker pull postgres:16
docker save -o radar-demo5-images.tar radar-demo5:0.2.0 postgres:16
```
在目标机解压本包、填写 .env 后运行 docker load -i radar-demo5-images.tar，再运行 docker compose up -d --wait --no-build --pull never。使用 docker compose stop 停止，docker compose start 重新启动。保留 memory 与 worker 卷。还原原网站后端地址即可切回旧 Agent。


## Docker Hub 私有仓库安装
镜像发布后，在 .env 的 RADAR_IMAGE 填入完整仓库名和已发布的版本标签。保留解压目录下的 policies。目标电脑执行以下命令，并使用具有仓库读取权限的账号登录。

```sh
docker login
docker compose pull
docker compose up -d --no-build --wait
```
