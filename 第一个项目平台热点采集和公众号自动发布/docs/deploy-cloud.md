# HotPress 云部署指南

把后端部署到公网，供微信小程序 / Web 使用。

两种路线：
- **方案 A（推荐）**：云服务器 + Docker Compose，项目已备好 `docker-compose.yml`（mysql + api + scheduler + web）
- **方案 B**：微信云托管，省去自己备案域名（云托管默认 HTTPS 域名可直接配为小程序合法域名）

---

## 方案 A：云服务器 + Docker Compose

### 1. 前置条件
- 云服务器（建议 2 核 2G 起步，阿里云/腾讯云轻量均可）+ 64 位 Linux
- 一个已备案域名（小程序 request 合法域名必须 ICP 备案；国内服务器 80/443 也要求备案）
- 服务器安装 Docker 与 Compose 插件：
  ```bash
  curl -fsSL https://get.docker.com | sh
  docker compose version   # 需 ≥ 2.x
  ```

### 2. 上传代码
```bash
# 方式一：git 拉取（推荐，后续更新方便）
git clone <你的仓库地址> hotpress && cd hotpress
# 方式二：从本机打包上传
tar czf hotpress.tar.gz --exclude=.git --exclude=web/node_modules --exclude=web/dist --exclude=data --exclude=output .
scp hotpress.tar.gz root@<服务器IP>:/root/ && ssh root@<服务器IP> "cd /root && tar xzf hotpress.tar.gz"
```

### 3. 配置服务器环境变量
```bash
cp .env.example .env
# 按 deploy/.env.prod.example 的注释逐项修改：
#   AUTH_PASSWORD / JWT_SECRET / LLM_API_KEY / WECHAT_APP_ID / WECHAT_APP_SECRET ...
#   LLM_BASE_URL：国内服务器访问 openai.com 常不通，请填国内可达的兼容端点
#   采集受限时配置 COLLECTOR_PROXY
```
> 不要改 `DB_URL`：compose 已固定连容器内 MySQL（`mysql+pymysql://hotpress:hotpress@db:3306/hotpress`）。
> 数据库密码如需修改，同时改 `docker-compose.yml` 中 db 服务与 api/scheduler 的 `DB_URL`。

### 4. 构建并启动
```bash
docker compose up -d --build
docker compose ps          # db/api/scheduler/web 四个服务都应为 running/healthy
docker compose logs -f api # 查看 API 启动日志（首次启动自动建表并写入种子数据）
```

### 5. 域名解析 + HTTPS
域名解析 A 记录指向服务器 IP。HTTPS 用 Caddy 最省事：

```bash
cp deploy/Caddyfile.example Caddyfile   # 把 hotpress.example.com 改成你的域名
docker run -d --name caddy --restart unless-stopped \
  -p 80:80 -p 443:443 \
  -v $PWD/Caddyfile:/etc/caddy/Caddyfile:ro \
  -v caddy_data:/data -v caddy_config:/config \
  --network <项目名>_default \
  caddy:2
```
（`<项目名>_default` 是 compose 网络名，可用 `docker network ls` 查看；Caddy 会自动签发并续期证书。）

然后在云控制台**安全组**放行 `80` 和 `443`（不要放行 3306/8000 到公网）。

### 6. 接入小程序 / Web
- Web 端：直接访问 `https://你的域名`（Vue 页面 + `/api` 反代都在 web 容器里）
- 小程序端：`miniprogram/utils/request.js` 改为
  ```js
  const ENV = 'prod'
  const BASE_URLS = { local: 'http://127.0.0.1:8000', prod: 'https://你的域名/api' }
  ```
  注意 `prod` 带 `/api` 后缀（走 web 容器的 `/api` 反代到后端，见 `web/nginx.conf`）；然后在 mp.weixin.qq.com 后台把 `https://你的域名` 加入「开发管理 → 服务器域名 → request 合法域名」。

### 7. 定时任务
`scheduler` 服务已包含在 compose 中（采集每小时；分析 05:00、生成 05:10、闸门 05:20、发布 08:00），与手动 `/pipeline/run` 共用同一张 LangGraph 与检查点文件，直接看日志：
```bash
docker compose logs -f scheduler
```

### 8. 验证清单
```bash
curl https://你的域名/api/health                    # → {"status":"ok"}
curl -X POST https://你的域名/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"你的密码"}'    # → {"token":"..."}
```
再在小程序里执行一次管线运行，观察 `/pipeline/status/{job_id}` 轮询到 `completed`。

### 9. 备份（建议挂 crontab 每日）
```bash
docker exec <db容器名> mysqldump -uhotpress -photpress hotpress > backup_$(date +%F).sql
```

---

## 方案 B：微信云托管（省备案域名）

1. 小程序后台 → 云开发 → 云托管，开通并创建服务
2. 服务类型选「容器」，上传方式选「代码包」（把项目打包 zip，含 `Dockerfile`），或推送镜像到云托管镜像仓库
3. 配置环境变量（同 `deploy/.env.prod.example`，但 `DB_URL` 改为云托管提供的 MySQL 地址，或先不配走内置 SQLite 调试）
4. 启动命令（因为要同时跑 API 和定时调度）：
   ```
   sh -c "python -m hotpress.scheduler & uvicorn hotpress.api:app --host 0.0.0.0 --port 8000"
   ```
5. 部署完成后拿到云托管默认 HTTPS 域名（如 `xxx.ap-shanghai.run.tcloudbase.com`），在云托管控制台一键配置为小程序 request 合法域名（该域名无需自行备案）
6. 小程序 `BASE_URLS.prod` 填该域名（**不带** `/api` 前缀，云托管直接暴露后端）

> 云托管的 MySQL 也需要在控制台单独开通；数据卷/检查点建议用云托管「持久化存储」挂载到 `/app/data`。

---

## 常见坑

- **多 worker 陷阱**：`docker-compose.yml` 的 api 必须保持**单进程 uvicorn**。`_PIPELINE_JOBS` 快照在进程内存，加 `--workers` 后 `/pipeline/status` 轮询会失效。
- **检查点持久化**：`data/graph_checkpoints.sqlite`（`resume_job` 依赖）已通过 `hotpress_data` 卷持久化，不要删卷。
- **国内网络**：`api.openai.com` 在国内服务器常连不通，`LLM_BASE_URL` 换国内可达的 OpenAI 兼容端点；GitHub/B站/知乎采集受限时配置 `COLLECTOR_PROXY`。
- **安全**：务必改 `AUTH_PASSWORD` 和 `JWT_SECRET`；MySQL 只允许容器网络访问（不要向公网暴露 3306）；停用默认的 `admin123`。
- **镜像构建慢**：`requirements.txt` 含 langgraph 等较大依赖，首次 build 需要几分钟，属正常。
- **磁盘**：`output/imagegen/covers` 是封面缓存，无持久化，可接受重建。
