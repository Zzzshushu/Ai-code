# 部署与运维（HotShot）

面向「单机自用」的部署说明。方案里 M5 要求的部署文档就是这份；Dockerfile / docker-compose.yml /
requirements.txt 三个文件与本文档配套。开发与使用说明见根目录 `README.md`，设计细节见
`docs/specs/2026-09-27-ecommerce-hot-product-imagegen-design.md`。

## 1. 运行环境

| 项 | 要求 |
|----|------|
| Python | 3.10+（实测 3.12；代码用到 `X \| None`、`dict[str, dict]` 等 3.10 语法） |
| 数据库 | 默认 SQLite（`hotshot.db`，WAL 模式），可选 MySQL 8 |
| 网络 | 需要出网：生图/视觉模型网关（硅基流动）、数据源网关（京东联盟 `api.jd.com` / 淘宝客 `eco.taobao.com`）、商品图 CDN |
| 浏览器 | 不需要（页面是零依赖原生 HTML+JS，无构建步骤） |

本工具**没有登录鉴权**，默认监听 `0.0.0.0:8787`（方便本机与手机/局域网一起用）。
收窄成只监听本机：`.env` 里设 `WEB_HOST=127.0.0.1`。要对外提供访问必须先加反向代理 + 鉴权（见第 6 节）。
部署到云主机（阿里云 ECS 等）照第 12 节的清单走一遍即可，其中「先把时区定死」这一步别省。

## 2. 安装

```powershell
cd "E:\Ai code\第二个项目电商热点采集生图"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # 然后填 IMAGE_API_KEY
```

Linux：

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## 3. 配置项（`.env`）

配置读取顺序：**设置页保存的值（`app_setting` 表）> `.env` > 代码内置默认**。
所以 `.env` 里没写的项也能在页面上改；页面上没动过的项行为跟以前完全一致。

| 变量 | 必填 | 默认 | 说明 |
|------|------|------|------|
| `IMAGE_API_KEY` / `LLM_API_KEY` | ✅ | - | 模型网关 Key（硅基流动） |
| `IMAGE_BASE_URL` | | `https://api.siliconflow.cn/v1` | 生图/视觉共用网关地址 |
| `IMAGE_MODEL` | | `Qwen/Qwen-Image` | 生图模型。默认是文生图（实测 12~21 秒/张）；`Qwen-Image-Edit` 系列 2026-10-08 起在网关无响应，别填 |
| `VLM_MODEL` | | `Qwen/Qwen3-VL-30B-A3B-Instruct` | 看图写卖点/选场景 |
| `WEB_PORT` | | `8787` | API 端口 |
| `WEB_HOST` | | `0.0.0.0` | 监听地址；只给本机用可改 `127.0.0.1` |
| `TZ` | | 跟随系统 | 业务时区，进程启动时生效（Linux 下补 `tzset()`）。**调度按「本地时间」算每天 10:00 / 22:00，每日额度按「本地零点」切天**，而云主机默认 UTC，所以部署时写死 `TZ=Asia/Shanghai`；Windows 没有 `tzset`，跟随系统设置 |
| `OUTPUT_DIR` | | `output` | 产物根目录（相对项目根） |
| `HOTSHOT_DB` | | `sqlite:///hotshot.db` | 数据库连接串 |
| `IMAGE_DAILY_LIMIT` | | `200` | 每日计费生图张数上限（0=不限） |
| `IMAGE_DAILY_COST_LIMIT` | | `30` | 每日金额上限（元，0=不限） |
| `IMAGE_QPS` | | `1.0` | 生图全局 QPS 上限（0=不限速） |
| `IMAGE_BREAKER_THRESHOLD` | | `3` | 连续失败熔断阈值（HTTP 402 立即熔断） |
| `SCHEDULER_ENABLED` | | `1` | `0` = 不启动定时任务调度线程（页面仍可「立即执行」） |
| `SCHEDULER_POLL` | | `20` | 调度轮询间隔（秒，最小 5） |
| `JD_UNION_APP_KEY` / `_SECRET` | | - | 京东联盟开放平台；本应用只开通了 `jd.union.open.goods.rank.query`（实时热销榜），按关键词搜的 `goods.query` 仍是 `403 无访问权限` |
| `TAOBAO_UNION_APP_KEY` / `_SECRET` / `_ADZONE_ID` | | - | 淘宝客开放平台（权限包 `27939`，走升级版 `material.optional.upgrade`）；`adzone_id` 是推广位 ID，必填 |
| `PDD_UNION_CLIENT_ID` / `_SECRET` | | - | 多多进宝；适配器未注册进 `sources.REGISTRY`，当前取不到 |
| `SELENIUM_*` | | - | 已停用（未注册进 `sources.REGISTRY`），保留代码仅作参考 |
| `CRAWLER_*` | | - | 仍在用：淘宝客适配器与图片下载都走 `hotshot/crawler.py`（UA / Cookie / 代理池 / 限速 / robots） |

> ⚠️ 采集源注册表当前只有 `jd_union` 与 `taobao_union` 两个，
> 不传 `source` 时用 `sources.DEFAULT_SOURCE` 兜底（当前 `taobao_union`）。
> 苏宁 2026-10-12 已彻底下线；`dangdang` / `selenium` / `pdd_union` / `csv` 虽然代码在，
> 但未注册，从 CLI 与页面都选不到。详见项目 README 的「已知限制」。

## 4. 启动

```powershell
# Web 工作台（原图 / 产图 / 爆款元素 / 热度曲线 / 提示词模板 / 定时任务 / 设置）
python -X utf8 -m hotshot.api          # http://127.0.0.1:8787

# 单次管线（CLI）
python -X utf8 -m hotshot.cli --source jd_union --limit 5 --category 女鞋 --scenes home,studio

# 续跑上次中断的任务
python -X utf8 -m hotshot.cli --resume last
```

后台常驻：

```powershell
# Windows：隐藏窗口起进程，日志重定向到文件
Start-Process 'C:\ProgramData\miniconda3\python.exe' `
  -ArgumentList '-X','utf8','-m','hotshot.api' `
  -WorkingDirectory 'E:\Ai code\第二个项目电商热点采集生图' -WindowStyle Hidden `
  -RedirectStandardOutput api.out.log -RedirectStandardError api.err.log
```

```bash
# Linux：systemd 单元
# /etc/systemd/system/hotshot.service
[Unit]
Description=HotShot 生图工作台
After=network-online.target
[Service]
WorkingDirectory=/opt/hotshot
ExecStart=/opt/hotshot/.venv/bin/python -X utf8 -m hotshot.api
Restart=on-failure
User=hotshot
Environment=PYTHONUNBUFFERED=1
Environment=TZ=Asia/Shanghai
[Install]
WantedBy=multi-user.target
```

定时任务（`schedule_job` 表）由 API 进程内的后台线程执行，**不需要额外的 cron**；
如果需要系统级定时，用 `SCHEDULER_ENABLED=0` 关掉内置调度，改由 cron 调 CLI，避免同一任务被执行两次。

## 5. 数据与备份

| 路径 | 内容 | 备份策略 |
|------|------|----------|
| `hotshot.db`（含 `-wal` / `-shm`） | 商品 / 图片 / 产物 / 任务 / 告警 / 设置 / 模板 / 定时任务 | **必须备份**；停进程后连同边车文件一起复制 |
| `output/products/` | 下载并归一化的商品图 | 可重建（要重爬） |
| `output/gen/` | 生图产物 + `cache/` 缓存 | 丢了要重新花钱生成 |
| `output/exports/` | 导出 zip | 可重建 |
| `data/trends/` | 品类爆款共性分析 | 可重建（要重跑分析） |

SQLite 建议：备份前先 `sqlite3 hotshot.db "PRAGMA wal_checkpoint(TRUNCATE);"`，或直接停掉 API 再复制。

## 6. 端口与反向代理

只监听本机时无需代理。需要外部访问时**必须加鉴权**（本工具自身没有登录）：

```caddy
# Caddyfile
hotshot.example.com {
    basic_auth {
        admin $2a$14$<bcrypt 哈希>
    }
    reverse_proxy 127.0.0.1:8787
}
```

```nginx
server {
    listen 443 ssl;
    server_name hotshot.example.com;
    auth_basic "hotshot";
    auth_basic_user_file /etc/nginx/.htpasswd;
    client_max_body_size 64m;
    location / {
        proxy_pass http://127.0.0.1:8787;
        proxy_set_header Host $host;
        proxy_read_timeout 600s;      # 导出大包 / 长任务
    }
}
```

## 7. 从 SQLite 切到 MySQL

1. `pip install pymysql`
2. 建库：`CREATE DATABASE hotshot CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;`
3. `.env`：`HOTSHOT_DB=mysql+pymysql://user:pass@127.0.0.1:3306/hotshot?charset=utf8mb4`
4. 表结构由 `db.get_engine()` 的 `metadata.create_all()` 自动创建；对**已存在**的表，
   `db.migrate_schema()` 会用 `ALTER TABLE ... ADD COLUMN` 补新增列（`EXTRA_COLUMNS`）。

注意差异：

- `PRAGMA journal_mode=WAL` / `busy_timeout` 只对 SQLite 生效，MySQL 下这两句是空操作，不影响启动
- 时间列统一存 UTC（`server_default=func.now()` 与 `clock.utcnow()` 同口径），展示时用
  `clock.to_local()` / `clock.local_iso()` 换成本地时间（见 12.10）
- 迁移历史数据时直接用 `sqlite3 .dump` 转 MySQL 容易踩 JSON 列与 `Numeric` 的坑，建议只导 `product_item` /
  `generated_asset` 这类业务表，`app_setting` / `prompt_template` / `schedule_job` 重新配一遍

## 8. 生产注意事项

1. **单实例运行**：调度线程、`settings_store` 的限流缓存、`RUN_STATE` 都在进程内，不要多开 API 进程
2. **无鉴权**：见第 6 节，务必用反代挡一层
3. **磁盘**：`output/gen` 长期增长（每张约 1~2MB，含缩略图），按需清理「未挑选 + 已驳回」的产物
4. **成本刹车口径**：额度统计来自本地库「当天 `status != 'failed'` 且 `cost > 0`」的产物，
   是自我刹车，不等于厂商账单；缓存命中不花钱也不占额度
5. **内容合规**：敏感词拦截 + 产物默认待审，导出默认只导人工审核通过的
6. **数据源风控**：采集报错命中「风控/访问频繁/验证码/403/429」会自动暂停该数据源并写告警，
   在「设置 → 数据源」里确认原因后手动恢复

## 9. 容器化（可选）

本机未安装 Docker，以下文件未经实机验证，**仅作起点**：

```bash
docker compose up -d --build      # -> http://127.0.0.1:8787
docker compose logs -f hotshot
```

- `Dockerfile`：`python:3.11-slim` + `requirements.txt`，`CMD python -X utf8 -m hotshot.api`
- `docker-compose.yml`：挂载 `./output`、`./data`、`./data-db`（SQLite 库），`.env` 通过 `env_file` 注入
- 镜像内 `HOTSHOT_DB=sqlite:////data/hotshot.db`（容器内绝对路径）
- 容器内时区由 `TZ=Asia/Shanghai` 指定（已在 Dockerfile / compose 里写好）；若基础镜像没带 `tzdata`，启动日志会警告「进程时区是 UTC」，此时在 Dockerfile 里补 `RUN apt-get update && apt-get install -y --no-install-recommends tzdata`
- 生产建议 PostgreSQL/MySQL 替代 SQLite，并按第 8 节单实例部署

## 10. 测试与验收

```powershell
# 单元测试（标准库 unittest，无需额外依赖；pytest 也能直接收集）
python -X utf8 -m unittest discover -s tests -t .
```

测试用例覆盖：设置存储与回退、预算/熔断/告警去重、提示词模板命中优先级、定时任务时间计算与执行记录、
内容安全拦截、产物查询与导出打包、管线风控自动暂停 / 暂停源拒绝 / 标题命中告警 / 提示词过滤 / 选品阈值。
用例全部使用临时目录 + 临时 SQLite，不会碰真实的 `hotshot.db` 与 `output/`。

部署自检（不进单测，因为要真连网关）：

```bash
python -X utf8 -m hotshot.selftest --skip-sources   # 只查本机，离线可用
```

方案第 14 节的验收项对照见设计文档 `docs/specs/2026-09-27-ecommerce-hot-product-imagegen-design.md`。

## 11. 常见问题

| 现象 | 原因 / 处理 |
|------|-------------|
| 局域网/手机打不开页面 | `WEB_HOST` 设成了 `127.0.0.1`；改成 `0.0.0.0` 并放行系统防火墙的 `WEB_PORT` |
| 生图报 `HTTP 402` | 模型网关余额不足；产物记 `failed`，断路器立即打开，充值后在原图页「重置」 |
| 运行管线 409「生图已熔断」 | 连续失败到阈值；先排错再点「重置」，否则会继续失败 |
| 运行管线 409「数据源已暂停」 | 风控自动暂停或人工停用；到「设置 → 数据源」恢复 |
| 下拉框显示「未配置」 | 该数据源缺凭证（如京东联盟未配 AppKey / 未开通接口权限） |
| 端口被占用 | 改 `WEB_PORT`，或按 `netstat -ano \| findstr :8787` 找到旧进程结束掉 |
| 页面能开但图片 404 | `output/` 目录被移动或删了；产物需要重跑（缓存命中不花钱） |
| 定时任务没跑 | `SCHEDULER_ENABLED=0`，或任务被禁用 / 已有任务在跑（会顺延 5 分钟） |
| 自检报「时区 UTC+0」 | 云主机默认 UTC：`.env` 补 `TZ=Asia/Shanghai`（或 `timedatectl set-timezone Asia/Shanghai`）后重启服务 |
| 自检报「没有任何数据源取到数据」 | key 没填 / 联盟权限包没开通 / 出网被安全组挡了；看该行的具体报错 |
| 自检报「依赖与模型」未通过 | `.env` 里 `IMAGE_API_KEY` / `LLM_API_KEY` 还是空的（或设置页里没配） |

## 12. 阿里云 ECS 落地清单

目标形态：一台 ECS 常驻跑 API（调度线程在进程内，**不要多开**），安全组只放 22，
8787 不对公网，外部访问走 nginx/Caddy + 鉴权。按顺序走一遍即可。

**一键脚本**：把项目传到服务器后，在项目根目录执行 `sudo bash deploy/bootstrap.sh`
（12.2-12.6 都串好了，幂等、可重复跑，不会动 `/opt/hotshot` 下已有的库与产物）。
下面的 12.2-12.6 是它做的事，出问题时照着手工重来。

### 12.1 选机器

| 项 | 建议 | 说明 |
|----|------|------|
| 实例 | 2 核 4G 起，40G 系统盘 | 生图在云端，这台机器只做采集 + 落库 + 出图；Python 是单进程，CPU 不是瓶颈；4G 够跑，试用里同价就直接选 8G |
| 镜像 | Ubuntu 22.04 LTS 64 位 | 自带 Python 3.10；Debian 12 同样可以 |
| 预装应用 | **不预装**（别选宝塔 / WordPress / LNMP） | 本项目直接 venv 跑，装面板只多一堆要维护的服务 |
| 带宽 | 按使用流量计费 | 本项目大部分时间空闲，按固定带宽是在白花钱 |
| 安全组 | 只放 22（源 IP 限成自己的） | 8787 一律不对公网；要域名访问才放 80/443 |
| 数据盘 | 先用系统盘 | `output/gen` 涨得快（单张 1~2MB）再挂盘 |

地域选国内的（华北 / 华东）：调淘宝客、京东联盟网关都在国内，跨区会明显变慢并更容易超时。
代价是国内地域公网免费流量只有 20GB/月，非中国内地（香港）有 200GB/月。而免费试用实例
**不支持备案**，所以「国内 IP + 国内域名 + 443」本来也走不通，实际只有两条路：

- 自己用（推荐）：内地地域 + `WEB_HOST=127.0.0.1` + SSH 隧道，不碰域名与备案
- 要给别人看：选香港地域（免备案、流量多 10 倍），代价是访问国内电商站点与联盟网关延迟略高

**免费试用（300 元额度）怎么勾**：

| 选项 | 选什么 | 为什么 |
|------|--------|--------|
| 规格 | 2 核 8G 通用算力型 u1（≈626 小时） | 与「4 核 8G 经济型 e」同价，但通用算力型性能有保证；经济型 e 是共享资源、性能会抖，采集超时与生图熔断的误判概率更高 |
| 别选 | 4 核 8G 通用算力型 u1（≈410 小时） | 同样 300 元只够 410 小时，白少半个月 |
| 操作系统 | Ubuntu 22.04 64 位 | 与 12.2 起的命令逐条对得上（CentOS 7.9 已停止维护，别选） |
| 公网流量 | **勾选**「开通 ECS 访问公网流量免费权益」 | 不勾的话访问模型网关 / 联盟接口的流量要自己掏钱 |
| 到期 | 626 小时 ≈ 26 天，额度用尽后**会继续按量扣费** | 在控制台设余额提醒，或在第 24 天决定续费 / 释放 |

### 12.2 系统准备（先把时区定死）

```bash
sudo timedatectl set-timezone Asia/Shanghai     # 云主机默认 UTC，不改定时任务会错 8 小时
sudo apt update && sudo apt install -y python3-venv python3-pip sqlite3 nginx
python3 -V                                      # 3.10 以上即可
```

系统时区 + `.env` 里的 `TZ=Asia/Shanghai` 两道一起配，省得以后换机器时忘一处。

### 12.3 放代码、装依赖

```bash
sudo useradd -r -m -d /opt/hotshot -s /bin/bash hotshot
sudo -u hotshot git clone <你的仓库地址> /opt/hotshot      # 或 rsync 上传
cd /opt/hotshot
sudo -u hotshot python3 -m venv .venv
sudo -u hotshot .venv/bin/pip install -r requirements.txt opencv-python-headless
```

`opencv-python-headless` 是可选的擦字增强，装不上也不影响，代码会自动退回插值填充。

> 国内 ECS 先在系统级挂一个 PyPI 镜像再装依赖，否则全球源经常只有几十 KB/s：
> `printf '[global]\nindex-url = https://mirrors.aliyun.com/pypi/simple/\n' | sudo tee /etc/pip.conf`
>
> 通过 Workbench 的「上传文件」传包时注意落点：它落在**文件面板当前浏览的目录**，
> 有时是 `/` 而不是 `/root`。传完先 `find / -name "*.tgz" 2>/dev/null` 找一下再解包。

### 12.4 填 `.env`

把本机 `.env` 里的凭证搬过来（或重新申请），至少要有
`IMAGE_API_KEY` / `LLM_API_KEY` / `JD_UNION_APP_KEY` / `JD_UNION_APP_SECRET` /
`TAOBAO_UNION_APP_KEY` / `TAOBAO_UNION_APP_SECRET` / `TAOBAO_UNION_ADZONE_ID`，
再加一行 `TZ=Asia/Shanghai`。`.env` 是能直接花钱的钥匙，权限收紧：

```bash
cd /opt/hotshot && sudo -u hotshot cp .env.example .env
sudo -u hotshot nano .env
sudo chmod 600 /opt/hotshot/.env
```

### 12.5 先自检，再上常驻

```bash
cd /opt/hotshot
sudo -u hotshot env PYTHONPATH=/opt/hotshot .venv/bin/python -X utf8 -m hotshot.selftest
```

自检查四件事：时区、依赖与模型配置、库能不能读、每个数据源能不能取到数。
数据源探活只调采集接口（各拉 1 条），**不写库、不调模型、不生图，所以不花钱**；
全过返回 0，有失败返回 1 并逐条列出 `[✗]`，修好再起服务。

- 想额外验一次真实生图：加 `--image`（会计费，约几分钱一张）
- 离线机器只看本机：加 `--skip-sources`

> ⚠️ 别拿 `python -m hotshot.cli --limit 2` 当冒烟测试：CLI 会跑完整管线，
> 包括真生图（默认每个商品 2 个场景），那是要花钱的。

自检通过后起一次 API，日志里应当出现「业务时区：UTC+8」；打出 UTC+0 的警告就回去补 `TZ`。

### 12.6 常驻（systemd）

用第 4 节的 unit（已含 `Environment=TZ=Asia/Shanghai`）：

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now hotshot
sudo systemctl status hotshot
journalctl -u hotshot -n 50 --no-pager
```

### 12.7 外部访问（可选）

不开公网：`.env` 里设 `WEB_HOST=127.0.0.1`，用 SSH 隧道
`ssh -L 8787:127.0.0.1:8787 hotshot@<公网IP>`，本机浏览器开 `http://127.0.0.1:8787`。

要域名：按第 6 节配 nginx + Basic Auth（`client_max_body_size 64m` 别漏，导出大包要它），
域名解析到弹性公网 IP，证书用阿里云「数字证书管理服务」的免费证书，把证书路径填进
`listen 443 ssl` 段。**鉴权必须加**，本工具自身没有登录。

### 12.8 备份与省钱

```bash
# 每天 03:00 备份库：SQLite 必须先 checkpoint，否则 WAL 里的新数据会漏
0 3 * * * cd /opt/hotshot && sqlite3 hotshot.db "PRAGMA wal_checkpoint(TRUNCATE);" && cp hotshot.db /opt/backup/hotshot-$(date +\%F).db
```

- `output/gen/` 是花了钱的，建议同步到 OSS：`ossutil sync output/gen oss://<bucket>/hotshot/gen`
- 只跑采集不看历史，可以把 `IMAGE_DAILY_LIMIT` / `IMAGE_DAILY_COST_LIMIT` 比本地调小一档；
  额度是本地自我刹车，不等于厂商账单（见第 8 节第 4 条）
- 服务器上不需要 DevTools / 浏览器：页面是零依赖原生 HTML+JS，装 venv 就够了

### 12.9 容器方案（可选）

就按第 9 节的 Dockerfile / docker-compose.yml 走，两个前提：

- 容器里必须带上 `TZ=Asia/Shanghai`（两个文件里已经写好），否则调度与每日额度按 UTC 结算
- 基础镜像缺 `tzdata` 时，启动日志会警告「进程时区是 UTC」；此时在 Dockerfile 里补
  `RUN apt-get update && apt-get install -y --no-install-recommends tzdata`

本机没装 Docker，这两个文件本身没在真实容器里验证过；一键脚本走的是 venv + systemd，
那条路已经实测跑通。

### 12.10 时间口径：库里 UTC、页面本地（含一次性迁移）

时间列统一存 UTC，给人看时换成本地：**写库走 `clock.utcnow()`**（与 `server_default=func.now()`
同口径），**展示走 `clock.to_local()` / `clock.local_iso()`**；调度里的「每天 10:00」仍是本地语义，
`hotshot/scheduler.py` 只在读写库的边界换算。`hotshot/clock.py` 是唯一换算入口。

2026-10-13 之前不是这样：代码写入的时间列存本地时间，`server_default` 的列存 UTC，同一个事件
在两个表里能差 8 小时（`product_item.collected_at` 10:05 vs `product_snapshot.created_at` 02:05）。
所以新版首次连库时会自动跑一次 `db.migrate_local_timestamps()`：

- 只搬「代码写入、存的确实是本地时间」的那些列。`server_default` 的 `created_at`、`circuit_breaker`、
  `alert_log` 本来就在 UTC，**一列都不动**（重复平移 8 小时比不搬更糟）
- `pipeline_checkpoint.updated_at` 是混合列（只有 `abandon()` 写过的那几行是本地时间），只搬那几行
- 干完写一条 `app_setting` 标记 `migration_local_time_to_utc_v1`，重复启动幂等
- 机器本来就是 UTC（偏移为 0）时直接跳过，不动历史值

**升级步骤**（现有库必须先备份，迁移是就地改写）：

```bash
sqlite3 /opt/hotshot/hotshot.db ".backup /root/hotshot-$(date +%F).db"   # 备份
# 上传新代码后
sudo systemctl restart hotshot
journalctl -u hotshot -n 50 | grep 时间列迁移
```

日志里必须出现 `时间列迁移：N 行本地时间 -> UTC（偏移 480 分钟）`——出现这一行才说明搬过了；
偏移是 0 或不出这行，都等于「没搬」。搬完照 12.5 节再自检一次即可：自检看的是进程时区，
不是库里的口径，两者互不替代。
