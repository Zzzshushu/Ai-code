# HotPress 部署说明

## 一、Docker Compose 一键部署

```bash
docker compose up -d --build
```

启动后：

- Web 看板：http://localhost:5173
- API：http://localhost:8000
- 默认登录：`admin / admin123`

## 二、生产必改环境变量

部署前至少修改 `docker-compose.yml` 中的：

- `AUTH_USERNAME` / `AUTH_PASSWORD`
- `JWT_SECRET`
- `LLM_API_KEY`
- `WECHAT_APP_ID` / `WECHAT_APP_SECRET`
- `SERVERCHAN_SEND_KEY` 或 `WECOM_WEBHOOK`

## 三、数据库初始化

API 服务启动时会自动 `create_all` 建表；首次启动后建议执行种子初始化：

```bash
docker compose exec api python -m hotpress.db
```

已有数据库升级到每日素材快照结构时，API 启动会自动迁移
`source_item.collection_date` 和唯一键；也可手工执行
`sql/003_daily_material_snapshots.sql`。

## 四、验证

```bash
docker compose ps
docker compose logs -f api
```

## 五、安全与发布灰度

- 上线初期建议 `WECHAT_PUBLISH_MODE=draft`，先自动进草稿箱人工确认。
- 公众号群发接口要求已认证账号，认证后再切换为 `group`。
- 熔断恢复需人工调用 `hotpress.circuit.recover("publish")`，不会自动恢复。
