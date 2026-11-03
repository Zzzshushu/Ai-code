# HotPress 小程序管理端（本地联调版）

原生微信小程序，对接现有 FastAPI 后端全部接口，用于移动端管理：
仪表盘、管线（运行/轮询/平台恢复）、选题（收录/不感兴趣/回退/删除）、
文章（列表/详情/富文本）、素材、发布记录、任务记录、账号定位、公众号配置。

## 本地运行步骤

1. 启动后端（保持 8000 端口）：
   ```bash
   uvicorn hotpress.api:app --reload --port 8000
   ```
2. 打开微信开发者工具 → 导入项目 → 选择本目录 `miniprogram/`
   （AppID 可先用「测试号」或游客模式 `touristappid`）。
3. 在「详情 → 本地设置」勾选 **「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」**。
4. 编译运行，用后端账号登录（默认 `admin / admin123`）。

## 环境切换

`utils/request.js` 顶部：

```js
const ENV = 'local'   // local = http://127.0.0.1:8000
                      // prod  = https://your-domain.com（正式发布必填）
```

开发期用 `local`；上线前改成 `prod` 并填入你的备案 HTTPS 域名。

## 结构

```
miniprogram/
  app.js / app.json / app.wxss    全局配置与登录态
  utils/request.js                wx.request 封装（JWT、401、错误提示）
  utils/auth.js                   token 存取
  utils/api.js                    后端接口一一对应的封装（对照 web/src/api/endpoints.ts）
  pages/
    login/                        账号密码登录
    dashboard/                    仪表盘（统计 + 入口 + 近30天动态）
    pipeline/                     管线（步骤选择、启动、2s 轮询进度、平台状态/恢复）
    topics/                       选题（状态筛选、反馈、删除、分页）
    articles/ + articles/detail/  文章列表与富文本详情
    materials/                    素材库（平台筛选、删除）
    publishes/                    发布记录
    tasks/                        任务记录
    profile/                      账号定位（查看/编辑/AI 建议/版本回滚）
    wechat/                       公众号配置（查看/编辑/测试连接）
```

## 说明与限制

- 「不校验合法域名」仅限开发期；**正式发布版必须**后端部署到公网
  HTTPS + 备案域名，并把 `ENV` 切到 `prod`。
- 真机预览时手机访问不到电脑的 `127.0.0.1`：同一 Wi-Fi 下改用电脑局域网 IP
  （如 `http://192.168.x.x:8000`），或使用内网穿透。
- 长耗时接口（`/pipeline/run`）为异步 202 返回，前端已按 `job_id` 每 2 秒轮询
  `/pipeline/status/{job_id}`，与 Web 端行为一致。
- 后端 CORS 白名单无需修改：小程序 `wx.request` 不受浏览器 CORS 限制。
