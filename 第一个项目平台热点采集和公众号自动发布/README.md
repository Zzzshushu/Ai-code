# HotPress 平台热点采集与公众号自动发布

HotPress 是一套面向技术内容运营场景的自动化系统，覆盖“热点采集 → 标准化入库 → 选题分析 → 文章生成 → 质量与合规闸门 → 公众号发布”的完整链路。

系统从 GitHub、V2EX、B 站和知乎定时采集热点素材，结合账号定位画像完成分类、打分与去重，再调用大模型生成公众号图文，并通过敏感词检测、发布熔断和人工干预机制控制风险。

## 核心功能

- 多平台热点采集：GitHub、V2EX、B 站、知乎独立采集，单平台失败不影响其他平台。
- 素材标准化与去重：按平台、原始 ID 和采集日期幂等入库。
- 热点分析与选题：账号画像匹配、热度排序、历史选题相似度去重。
- 内容生成：基于提示词模板生成标题、正文、Markdown 和公众号 HTML。
- 质量与合规闸门：敏感词检测、拦截记录、失败重试与发布熔断。
- 公众号发布：支持草稿箱和群发模式，可选 AI 封面生成。
- 定时调度：采集每小时执行，分析、生成、闸门和发布按日调度。
- 可视化管理端：素材、选题、文章、发布记录、任务和系统配置管理。

## 技术栈

- 后端：Python 3.12、FastAPI、SQLAlchemy 2.0、Pydantic、PyJWT
- 采集与调度：Scrapy、APScheduler
- 业务编排：LangGraph、SQLite Checkpointer
- 数据库：SQLite（开发）/ MySQL 8（生产）
- 前端：Vue 3、TypeScript、Vite
- 部署：Docker Compose、Nginx

## 目录结构

```text
hotpress/              # 后端业务代码
  collectors/          # 四平台 Scrapy 采集器
  controllers/         # FastAPI 路由层
  services/            # 业务服务层
  repositories/        # 数据访问层
  graph/               # LangGraph 管线与检查点
  api.py               # FastAPI 应用入口
web/                   # Vue 3 管理端
tests/                 # 后端自动化测试
docs/                  # 设计、部署与接口文档
deploy/                # 生产部署示例
sql/                   # 数据库建表脚本
```

## 快速开始

### 环境要求

- Python 3.12+
- Node.js 20+
- Docker 与 Docker Compose（可选）
- MySQL 8（可选，本地开发默认使用 SQLite）

### 1. 启动后端

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m hotpress.db
uvicorn hotpress.api:app --reload
```

后端默认地址：`http://localhost:8000`  
Swagger 文档：`http://localhost:8000/docs`

### 2. 启动前端

```powershell
cd web
npm install
npm run dev
```

前端默认地址：`http://localhost:5173`

### 3. Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up -d --build
```

启动后访问前端 `http://localhost:5173`，后端 API 为 `http://localhost:8000`。

## 常用命令

```powershell
# 立即执行一轮四平台采集
python -m hotpress

# 执行热点分析与选题
python -m hotpress.analysis

# 执行生成、闸门与发布骨架
python -m hotpress.content

# 启动完整定时调度
python -m hotpress.scheduler

# 运行测试
python -m unittest discover -s tests -v
```

## 配置说明

配置统一通过 `.env` 注入，字段说明见 `.env.example`。

- 未配置 `LLM_API_KEY` 时，分析与文章生成会降级为规则或占位实现。
- 未配置微信公众号参数时，发布记录保持 `pending`，便于本地调试。
- AI 封面未单独配置图像密钥时，会复用 LLM 配置；生图失败时回退到默认封面。
- 开发环境默认登录账号为 `admin / admin123`，生产环境必须修改账号、密码和 `JWT_SECRET`。
- 数据库、`.env`、日志、采集输出和浏览器登录态均不会提交到仓库。

## 文档

- [项目报告](docs/项目报告.md)
- [前端接口契约](docs/frontend-api.md)
- [部署说明](docs/deployment.md)
- [云部署说明](docs/deploy-cloud.md)
- [后端模块说明](hotpress/README.md)
