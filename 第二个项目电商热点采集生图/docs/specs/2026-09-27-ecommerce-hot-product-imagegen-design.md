# 电商热点采集与 AI 生图系统（代号 HotShot）总体方案

> 版本：1.0 | 日期：2026-09-27 | 状态：待评审
> 关联项目：`E:\Ai code\第一个项目平台热点采集和公众号自动发布`（HotPress，本文简称「项目一」）

## 0. 摘要

本项目做两件事，串成一条自动流水线：

1. **采集**：抓取电商平台的**热门商品**（榜单 + 销量/价格/类目 + 商品主图大图），标准化入库；
2. **生图**：把商品主图 + 商品信息一起交给**多模态大模型**，批量生成营销场景图 / 白底图 / 氛围图，人工审核后导出投放素材。

与项目一的最大区别：**输入从纯文本变成「图片 + 文本」**，生成物从「文章 + 封面」变成「多张商品营销图」，因此新增了图片资产层、图像处理阶段和以「图生图」为主的生图阶段。

架构、分层、采集器抽象、LangGraph 编排、Vue 前端和部署方式**整体复用项目一**，只替换业务对象与新增图像相关模块，可以显著缩短工期。

---

## 1. 目标与范围

### 1.1 目标

| 编号 | 目标 | 衡量方式 |
|------|------|----------|
| G1 | 定时采集多平台热门商品榜单 | 每类目每日新增商品 ≥ 200 条，字段完整率 ≥ 95% |
| G2 | 抓取并清洗商品主图大图 | 图片下载成功率 ≥ 90%（公开图源），入库图均为有效位图 |
| G3 | 基于商品图 + 卖点批量生成营销图 | 单商品可产出 3~5 张候选图，生成成功率 ≥ 95% |
| G4 | 质量闸门 + 人工审核 | 不合格图自动拦截，审核状态可追溯 |
| G5 | 成本可控 | 单日生图张数/金额可配置上限，超限自动熔断并告警 |

### 1.2 范围内

- 电商榜单/KV 采集（公开接口优先，见第 3 节）
- 商品主图下载、校验、归一化、去重、缩略图、可选抠图
- 提示词工程（卖点提炼 + 场景模板）
- 文生图 / 图生图（参考图改款）两类生图调用
- 生成结果落库、审核、打包导出
- Web 管理界面（商品库 / 产物审核 / 模板 / 管线）

### 1.3 范围外（本期不做）

- 不绕过登录态、验证码、风控；不破解图片防盗链
- 不做店铺后台自动上架/自动发帖
- 不做模型训练/微调（只用现成推理接口）
- 不做真人模特肖像生成（合规风险高，留待评估）

### 1.4 从项目一复用 / 新增清单

| 类别 | 复用（改动很小） | 新增/改写 |
|------|------------------|-----------|
| 基础设施 | `config.py`、`db.py`、`errors.py`、`auth.py`、`circuit.py`、`scheduler.py` | 新增图片/生图相关配置项 |
| 采集 | `collectors/base.py`（限速/重试/熔断）、`services/collect_service.py` 框架 | 新的电商平台 Collector、`image_fetcher.py` |
| 数据 | `repositories/base.py`、`task_repo`、`config_repo`、`alert_log` | 商品/图片/产物三张新表与其 repo |
| 编排 | `graph/pipeline_graph.py`、`edges.py`、`checkpointer.py`、`events.py` | 新的 `stages.py`、`nodes.py`、扩展 `state.py` |
| 大模型 | `llm.py` 的 OpenAI 兼容调用与 JSON 解析、降级策略 | 多模态（图片输入）通道、`imagegen.py` 图生图与批量能力 |
| 前端 | 布局/路由/HTTP 封装/登录/管线视图骨架 | 商品墙、产物审核（左右对比）、模板管理视图 |
| 部署 | `Dockerfile`、`docker-compose.yml`、Caddy/Nginx 配置 | 对象存储或图片目录挂载 |

---

## 2. 业务链路总览

```
APScheduler（每小时的榜单采集 / 每日图片补拉）
   collect       →   images        →   analyze         →   genimage      →   review
   抓榜单商品        下载+清洗主图      选品打分+卖点       批量调生图        质量闸门+人工审核
   (文本+URL)       (落盘+图片指纹)    生成生图任务清单     执行任务+落盘      (拦截可回绕重生)
                                                                              ↓
                                                                            export
                                                                       打包/入库/导出
```

关键设计：`analyze` 阶段输出**生图任务清单**（商品 × 场景 × 模板矩阵），`genimage` 只负责执行，扩场景/扩模板不需要改编排代码。
---

## 3. 目标平台与合规边界

电商平台采集难度与风控强度远超内容平台，必须分级实施。

### 3.1 数据源分级

| 级别 | 数据源 | 获取方式 | 风险 | 优先级 |
|------|--------|----------|------|--------|
| A 官方开放平台 | 淘宝联盟/阿里妈妈、京东联盟（JOS）、拼多多开放平台、抖音精选联盟、1688 开放平台 | 申请资质后走官方 API 拿榜单、销量、价格、主图 URL | 低 | **首选** |
| B 公开榜单页 | 类目热销榜/飙升榜/新品榜的公开 HTML 或内嵌 JSON | 控频抓取 + 正常 UA，解析榜单条目 | 中 | 次选（先做） |
| C 商品详情页 | 商品详情/主图私有接口 | 需登录态或强风控 | 高 | **不做** |

实施建议：**先用 B 级公开榜单打通全链路**（不依赖资质，立刻能出数据），并行申请 A 级联盟账号；拿到资质后只替换 Collector 实现，服务层与编排层完全不变。

### 3.2 合规硬约束（写进代码与文档）

- 只采集**公开可访问**信息，不调用需要签名绕过的私有接口；站点要求登录才能看到公开搜索结果时，
  登录态 Cookie 由使用者主动提供（不代做自动登录、撞库或验证码绕过）；
- 遵守 `robots.txt` 与平台服务条款，非官方源请求频率 ≤ 1 次/分钟（复用 `RateLimiter`）；
- 图片只使用榜单页公开给出的 URL，不伪造 Referer、不绕过防盗链签名；
- 生图提示词硬约束：**不生成品牌 logo、商标、平台水印、任何文字**；
- 每条商品保留 `source_url` 溯源字段，产物可回溯到原商品；
- 生成图默认「待审核」，人工确认后才可导出投放。

---

## 4. 系统架构

沿用项目一的四层单向依赖（`scripts/check_layering.py` 可复用该约束）：

| 层 | 模块 | 职责 |
|----|------|------|
| 调度层 | `scheduler.py` | cron 触发采集轮 / 生图轮 |
| 控制层 | `controllers/*` | FastAPI 路由，只做参数校验与转发 |
| 服务层 | `services/*` | 业务编排（采集协调、图片处理、分析、生图、审核、导出） |
| 领域/基础设施层 | `collectors/*`、`imageops/*`、`llm.py`、`imagegen.py`、`graph/*`、`repositories/*` | 采集、图像处理、模型调用、状态图、持久化 |

约束：Controller 不写 SQL，Service 不直接拼 SQL，Repository 不感知业务语义。

### 4.1 生图调用形态

```
商品图(本地文件) + 提示词
   ├─ 图生图(i2i)：POST {image_base_url}/images/edits   multipart: image[, mask], prompt, size, n
   │               或 /images/generations 携带 image/image_url 参数（厂商差异见 7.5）
   └─ 文生图(t2i)：POST {image_base_url}/images/generations  JSON: prompt, size, n
        ↓
   返回 b64_json 或 url  →  落盘 output/gen/{date}/{asset_id}.png  →  写 generated_asset
```

---

## 5. 数据模型

新增 3 张主表，其余复用项目一（`task_run`、`platform_config`、`prompt_template`、`alert_log`、`circuit_breaker_state`、`sensitive_word`）。

### 5.1 product_item（商品素材）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int PK | |
| platform | str(20) | `taobao` / `jd` / `pdd` / `douyin` / `1688` / `rankpage:<站点>` |
| origin_id | str(64) | 平台商品 ID 或榜单条目 ID |
| title | str(512) | 商品标题 |
| price | numeric | 榜单展示价 |
| sales | int | 销量/热度值 |
| shop | str(128) | 店铺名 |
| category | str(64) | 类目 |
| rank | int | 榜单排名 |
| rank_type | str(16) | `hot` / `rising` / `new` |
| url | str(1024) | 商品/榜单原文链接（溯源） |
| heat_metrics | JSON | 原始热度指标（销量、评价数、收藏、榜单值等） |
| image_count | int | 已入库主图数 |
| match_score | numeric | 选品分 0-100（collect 落库即算，analyze 再补卖点因子；算式见 19.6。还没算过是 NULL，不是 0） |
| selection_detail | JSON | 选品分的分项明细（算式的依据、版本、缺什么数据；见 19.6） |
| analysis_detail | JSON | 卖点、目标人群、推荐场景 |
| collection_date | date | 自然日（按天唯一，与项目一一致） |
| collected_at / updated_at | datetime | |

唯一键 `(platform, origin_id, collection_date)`，沿用项目一 upsert（MySQL/SQLite 方言自适应）。
### 5.2 product_image（商品图资产）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int PK | |
| product_id | int FK | → product_item.id |
| role | str(16) | `main` / `gallery` / `detail` |
| source_url | str(1024) | 原图地址 |
| local_path | str(512) | 本地规范化图路径 |
| thumb_path | str(512) | 缩略图路径 |
| cutout_path | str(512) | 抠图白底图（可选） |
| width / height | int | 像素尺寸 |
| bytes | int | 文件大小 |
| phash | str(32) | 感知哈希（去重 + 生图缓存键） |
| status | str(16) | `pending` / `ok` / `failed` / `skipped` |
| error | str(255) | 失败原因 |

唯一键 `(product_id, source_url)` 的哈希，避免重复下载。

### 5.3 generated_asset（生图产物）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int PK | |
| product_id | int FK | |
| source_image_id | int FK | 参考图（i2i 必填） |
| template_id | int FK | 提示词模板 |
| mode | str(8) | `t2i` / `i2i` |
| model | str(64) | 模型标识 |
| scene | str(32) | 场景类型（家居/户外/纯色/节日…） |
| prompt | text | 最终提示词（留档复现） |
| size | str(16) | 如 `1024x1024` |
| local_path / thumb_path | str(512) | 产物路径 |
| status | str(16) | `pending` / `ok` / `failed` / `blocked` |
| review_status | str(16) | `pending` / `approved` / `rejected` |
| review_note | str(255) | 审核备注 |
| quality_score | numeric | 闸门打分（可多模态 LLM 打分） |
| cost | numeric | 单张成本（预算统计用） |
| cache_key | str(64) | `sha256(model+size+prompt+phash)` |
| error | str(255) | |
| created_at | datetime | |

---

## 6. 采集模块

### 6.1 采集器

复用 `collectors/base.py` 的 `BaseCollector`（限速 / 即时重试 / 连续失败熔断）与 `collect_service` 的并行 + upsert 框架，新增：

| 模块 | 说明 |
|------|------|
| `crawler.py` | 通用爬虫层（2026-10-05 新增）：UA 池随机轮换 / Cookie 注入 / 代理 IP 池 / 按域名限速加抖动 / 指数退避重试（认 `Retry-After`）/ 风控页识别 / robots.txt 校验。数据源适配器只负责解析页面 |
| `collectors/union_*.py` | 官方联盟 API 适配器（A 级，拿到资质后启用） |
| `collectors/rank_page.py` | 公开榜单页解析（B 级）：`fetch_rank(category, rank_type) -> list[RawProduct]` |
| `collectors/image_fetcher.py` | 图片下载器（见 6.3） |

数据源实现位置为 `hotshot/sources/`；已注册：`suning`（主力）、`dangdang`（仅验证解析）、
`jd_union`（京东联盟）、`taobao_union`（淘宝客）、`pdd_union`（多多进宝）（三者均为官方接口，待资质）、
`selenium`（真实浏览器渲染，默认站点京东）、`csv`（商品清单，无需资质的兜底通道，见 6.1.3）。

#### 6.1.3 商品清单兜底通道（`csv`，2026-10-07）

联盟资质（尤其淘宝客 `27939`）审批周期不可控，为不阻塞主流程，把 `sources/csv_source.py`
正式注册为数据源 `csv`（此前模块已存在但未进 `REGISTRY`，CLI 与 Web 下拉框都选不到）：

- 读 `data/products.csv`，表头 `category,title,price,image_url,url,shop,site`，之后每行一个商品；
  兼容 BOM（`utf-8-sig`），`origin_id` 取 `sha256(title|image_url)` 前 16 位，`rank_type=manual`，
  缺 `title` 或 `image_url` 的行自动跳过，`category` 支持子串过滤。
- `available()` 分三态：文件不存在 → 「未找到 …，首行写表头」；只有表头无数据行 → 「还没有商品行」；
  有数据行 → 可用。三种情况都能在 Web 下拉框与 CLI 看到中文原因，不会静默失败。
- 触发背景：淘宝客商品搜索卡在权限包 `27939`「申请中」；已授权的 `16516`「物料搜索」实测只覆盖
  `taobao.tbk.shop.get`，`16518`「物料精选」对应的 `taobao.tbk.dg.optimus.material` 同样被
  `isv.permission-api-package-limit` 拒绝。用清单通道可在无 API 权限时把全流程跑完。
- 配套工具 `mini/text_to_csv.py`：把从任意后台复制的一段文本转成清单行。识别三种输入——
  Tab 表格（有表头按表头认列，无表头按顺序猜）、按标题行/空行切块的分块文本、
  一行一个链接的纯图片列表；图片地址复用 `taobao_union_source.big_image()` 还原大图，
  站点按域名猜、类目按标题里的「女/男/童」猜，缺标题用「图片-序号」占位并提示。
  默认只预览，`--write` 才追加落盘并按 `(title, image_url)` 去重；`tests/test_text_to_csv.py` 覆盖 18 条用例。

#### 6.1.4 竞品调研台账与同源聚类（2026-10-07）

采集只解决「拿到图」，竞品调研真正要看的是**主图怎么表达卖点、详情图怎么设计转化链路**，
所以补一条可分析的产出，而不是只堆图片。新增 `hotshot/clustering.py` + `mini/build_ledger.py`，
导出 `output/ledger/` 下的两份 CSV（utf-8-sig，Excel 直接双开）：
`..._products.csv`（一行一商品）与 `..._images.csv`（一行一图），共用一列 `同源组ID`。

**指标口径（关键，写死在这里避免被读错）**——「同源组ID」是**三态**：

| 情况 | 含义 | 商业信号 |
|------|------|----------|
| 同源组ID 有值且组内跨 ≥2 个商品 | 同源铺货：多店共用同一套素材 | 同一供应链/分销体系，价格战风险高、无差异化 |
| 同源组ID 有值但组内只有本商品 | 同商品内重复图 | 采集/页面重复，不是竞品信号 |
| `未命中（不代表不同源）` | **算过了**，确实没组 | 同款各自拍摄本就不命中，需标题/属性文本聚类 |
| `未计算（文件缺失）` | 本地文件没了/打不开，指纹没算 | **不是「未命中」**；与 `assign_groups` 对 0 个 block 静默返回 `[]` 是同一类问题 |
| `无主图可算` | 该商品没有可用主图 | 同样不能被读成「未命中」 |

后两态是为了不让「未计算」静默退化成「未命中」：几百条记录之后（清理、路径变更会让文件缺失
变得常见）这两者的排查动作完全不同，混成一个值就是白花时间。

**指纹与阈值**：聚类用 `imageops.phash_dct()`（32×32 DCT 取左上 8×8 低频、去掉 DC，
63bit / 16 位十六进制）。`phash()`（8×8 aHash）保留给旧调用方。原因与标定见下。

**边界与取舍**：

- **只聚主图**（`role='main'` 且 `status='ok'` 且有指纹）。长条详情图会被 `phash_dct()` 内部的
  `resize((32, 32))` 压扁、宽高比信息全丢（旧 `phash()` 是 `resize((8, 8))`，更糟），
  直接算等于噪声，必须先按宽度切片（本期不做）。
- 组 ID 每次运行临时生成（`G01`…，按组内图片数降序），**不落库**，避免一次误判污染长期数据。
- 台账**不出 xlsx**：项目当前不依赖 openpyxl，CSV 已可被 Excel 打开；真要单文件多 sheet 再引依赖。
- 复杂度 O(n²)：本项目量级（几百~几千张主图）可接受，上万张需先按指纹前缀分桶。
- **空页面闸门**：苏宁搜索页解析到 0 个 `product-box` 时直接抛 `CrawlBlocked`，不再静默返回 `[]`
  （否则「页面结构变了 / 撞风控」会和「这个关键词没货」混成一件事）。判据是**结构**
  （解析不到商品块），不是**词法**（含登录/扫码字样）——实测搜索页导航里 `登录`/`login`/`扫码`/`passport`
  分别出现 7/9/2/8 次，按特征词判会把正常页面误杀。

**阈值标定（`mini/calibrate_phash.py`）**：`DEFAULT_THRESHOLD = 6` 只是 aHash 的保守起点，
**不是标定结果**。脚本用**合成正例**（9 种变换：JPEG q75 / 亮度 ±8% / 缩放 0.9·1.1 / WebP q80 /
裁剪 10% / 裁剪+水印 / 加白边重排版）+ **真实负例**（`--harvest` 从苏宁搜索页现采同类目主图，
只落 `output/calibration_samples/`、**不写库**）打距离分布，报告写到 `output/ledger/hash_calibration_*.md`。
（2026-10-07 标定完成：苏宁现采 40 张**同类目**女鞋真图 → 400 正例 / 780 负例，正例含裁剪/水印/重排版）

| 哈希 | 正例中位 | 负例中位 | 正例 max | 负例 min | AUC |
|------|---------|---------|---------|---------|-----|
| aHash（原 `phash()`） | 0 | 31 | **37** | 4 | 0.9846 |
| DCT-pHash（新增） | 0 | 30 | **24** | 12 | **0.9991** |

差距出在**正例长尾**：aHash 的难正例（裁剪/水印/重排版）距离能到 37，等于瞎猜；DCT 最高 24。
同样的误判预算（≤1%）下，aHash 召回只有 92.7%，DCT 有 95.8%。
值得记一笔的是：在**真实**商品图上 aHash 的负例中位是 31（接近随机的 32），并不像白底合成图上
那样塌到 10 —— 判别力差距主要体现在正例长尾，而不是负例塌缩，据此调阈值是调错方向。
（更完整的教训：曾用「纯白底 + 纯色块」的合成负例做出一个「负例塌缩到 10」的 artifact，
再给这个 artifact 编了一套机制解释。合成负例只能验证「机制能跑通」，不能推断真实分布特征。）

**结论：聚类改用 `imageops.phash_dct()`**（新增函数，与 `phash()` 并存，**不动后者**——它在
imagegen 缓存等别处有调用方）。`product_image.phash` 存的仍是 aHash，**不改库、不做迁移**：
DCT 在导出时从本地文件现算（`mini/build_ledger.py:attach_hash`），文件缺失的行标为
`未计算（文件缺失）`、不参与聚类。

**两个工作点按「各自能承受的误判预算」定，不是按同一个召回目标取两端。**
上一版两者都按「召回 ≥95%」推，结果两个值挤在紧端（14/16），参考图池等于没放松。

| 用途 | 误判预算 | 阈值 | 召回 | 误判（95%CI） |
|------|---------|------|------|--------------|
| 台账「同源组ID」`THRESHOLD_DCT_TIGHT` | 1% | **17** | 0.958 | 0.0064（0.0027~0.0149） |
| 参考图池塌缩 `THRESHOLD_DCT_LOOSE` | 5% | **23** | 0.998 | 0.0462 |

两个口径结论不同的区间是 **(18, 22)**，标成「待确认」而不强行二分类。
标定脚本输出 AUC + ROC + 两个工作点（含 Wilson CI）+ 召回下限体检（够不到就报冲突，
不静默按 `band=None` 糊过去）。

**统计限度（别把点估计当指标）**：40 张基准图只有 780 对负例，「误判 4/780 = 0.51%」的
Wilson 95% 上界是 1.31%——点估计会低报到 CI 上界的 1/2.6，所以文档里写「≤1.3%（95%CI 上界）」
而不是 0.5%。阈值是 in-sample 拟合的，CI 不含拟合偏差。

**跨域验证（`--holdout 40 --holdout-keywords 男鞋`，只验证不参与拟合）**：女鞋拟合出的阈值
直接套到男鞋（现采 24 张 → 240 正例 / 276 负例）：

| 哈希 | 工作点 | 阈值 | 召回（95%CI） | 误判（95%CI） |
|------|-------|------|--------------|--------------|
| DCT-pHash | 紧 | 17 | 0.963（0.930~0.980） | 0.007（0.002~0.026） |
| DCT-pHash | 松 | 23 | 0.992（0.970~0.998） | 0.033（0.017~0.061） |
| aHash | 紧 | 13 | 0.950（0.915~0.971） | 0.022（0.010~0.047） |

**换类目没有整体平移**，两档都落在 in-sample 的 CI 之内 → 阈值目前可跨同类目迁移；
但样本只有两个类目、同一个源，换源后要重跑 `--holdout`。台账新增「阈值版本」列
（如 `DCT-pHash t=17`）用于回溯每行是按哪一版阈值分组的。

**性能**：DCT 要读本地文件现算，随库增长线性变慢；指纹缓存在
`output/ledger/hash_cache.json`（失效判据：文件 mtime + size），`--no-cache` 强制重算。

**参考图池塌缩**：`clustering.collapse()` 接在 `pipeline.stage_trend`，
给 VLM 之前按指纹合并、每组只留一张 **medoid** 代表图——不用销量最高的那张，
因为销量最高往往正是促销叠字最狠/水印最大/裁剪最激进的版本，会让 VLM 把
「一家店的强营销处理」学成市场规律。组规模转成标题元数据带给模型
（「此图代表 N 个在售商品」），被广泛复制本身就是热度信号，不丢。
与台账用的 `assign_groups` 关键差别：**台账宁可漏标，参考池宁可多留**（指纹算不出的图原样保留）。

**增量导出**：`--since 7d`（或 `YYYY-MM-DD`）只导该窗口之后采集的商品，文件名带
`ledger_since_<窗口>` 前缀，日常例行导出不必重建全量。非法输入直接报错，不静默退化成全量。

单测：`tests/test_clustering.py`（距离/阈值边界/传递合并/缺失指纹/成组门槛/标签顺序/medoid 塌缩）、
`tests/test_ledger.py`（列映射/CSV 落盘/跨商品同源口径/三态空值/指纹 sidecar 缓存/`--since` 解析）、
`tests/test_calibrate_phash.py`（变换集合/AUC/ROC/Wilson CI/两个工作点与冲突判定/跨域验证渲染）、
`tests/test_pipeline_guards.py`（参考图池塌缩：同源合并、组规模元数据、坏图原样保留）。

#### 6.1.5 场景自动选择的模板渲染（2026-10-08）

**故障现象**：`genimage` 阶段瞬间失败（0.005s，远快于任何 API 调用）、`task_run.error`
只有 `'\n  "scenes"'` 这一小段，**一张图都产不出来**，产图页自然一直显示旧产物。

**根因**：`SCENE_CHOICE_PROMPT` 里带一个字面 JSON 示例（`{"scenes": [...]}`），
而 `vlm.choose_scenes()` 对它调 `str.format()` —— 花括号被当成占位符，
`{"scenes"` 被解析成字段名，抛 `KeyError: '\n  "scenes"'`。
场景自动选择是默认路径（`auto_scene=True`），所以正常跑管线必然踩到。

**为什么没被兜住**：渲染那行写在 `try` **之外**，而 `except` 里的「回退默认场景」
是这条路径唯一的容错——异常直接冒泡杀掉整个阶段。

**修复**（两处，缺一不可）：
1. 新增 `vlm._render_template()`：按 `{key}` 显式替换，**不用 `str.format()`**，
   模板里除占位符外的花括号原样保留。
2. 把渲染挪进 `try`，让模板问题退化成「回退默认场景」而不是整阶段失败。

**教训**：把含字面 JSON/代码片段的模板交给 `str.format()` 是一类固定坑
（`{}` 既是 JSON 语法又是 format 占位符），模板里的花括号必须只用一种语义。
已扫过其余 `.format()` 调用点，其余都是纯 URL 模板，无同类风险。

单测：`tests/test_vlm_scene.py`（字面 JSON 保留、只挑菜单内 key、模板异常降级为空、
无 key 不发请求、以及「换回 `str.format()` 就红」的护栏）。
诊断脚本：`mini/check_scene_choice.py`（用真实商品图跑一次 `choose_scenes`）。

#### 6.1.6 生图模型可用性与参考图通道（2026-10-08）

6.1.5 修好之后重跑，`genimage` 不再瞬间失败、提示词也正常生成了，但**产出仍然是 0**：
`genimage` 返回 `created=0 / failed=3 / blocked=2`，整批空转 19 分钟。逐层排下来是两个
互相独立的问题，都在网关侧。

**（一）`Qwen-Image-Edit` 系列当前不响应**

同一时刻、同一个 Key，逐个模型打 `/v1/images/generations`：

| 模型 | 带参考图 | 结果 |
| --- | --- | --- |
| `Qwen/Qwen-Image-Edit` | 无 | 读超时 120s |
| `Qwen/Qwen-Image-Edit` | 有 | 读超时 300s |
| `Qwen/Qwen-Image-Edit-2509` | 有 | 读超时 240s |
| `Qwen/Qwen-Image` | 无 | 200 / 12.1s |
| `Qwen/Qwen-Image` | 有 | 200 / 20.6s |

`GET /v1/models` 0.15s 返回、文生图十几秒出图——网关通，是这两个模型不响应。对照
`.env` 里 `IMAGE_MODEL=Qwen/Qwen-Image-Edit`，就能解释为什么每张都要等满 180s 超时
再重试一次、最后被熔断拦住。默认模型已改为 `Qwen/Qwen-Image`。

**（二）文生图模型会静默忽略 `image` 参数**

拿「品红三角 + 青绿底 + 底部黑条」当参考图，提示词要求原样复刻：`Qwen/Qwen-Image`
画成青绿多面体、`Tongyi-MAI/Z-Image-Turbo` 画成平面色块构成，两次都没有参考图的任何
元素。也就是说接口会把 `image` 收下、照常返回一张图，只是根本没看图。

**为什么这条必须治**：它不报错，但会让报告里的 `ref_variant` 说谎——`ref_variant`
原本只有 `raw` / `clean` 两态，含义是「这张产物参考了哪一版原图」。模型压根没看参考图
却标成「原图」，读报告的人会得出「参考图起作用了」这种错结论。

**落地**：

- `imagegen.REFERENCE_MODELS`：会真正读参考图的编辑模型白名单（当前两个），
  `supports_reference()` 供调用方判定；白名单外的模型**不再发 `image`**，省掉 base64
  传输，也消除上面那种错标注。
- `imagegen.UNAVAILABLE_MODELS`：当前网关调不通的模型（两个 Edit + 已下架的
  `baidu/ERNIE-Image-Turbo`）。`pricing.price_table(available_only=True)` 会过滤掉它们，
  UI 模型下拉不再展示；`IMAGE_PRICES` 保留它们，历史产物的成本照旧能算。
- `pipeline.stage_genimage`：i2i 路径遇上文生图模型时 `ref_variant="prompt"`；
  `pipeline._regen_reference` 对 `brief`/`prompt` 都不再附参考图。
- `report.REF_LABEL`：把 `brief` / `prompt` 两种「没有参考图进模型」的成因分开显示，
  修掉原先「只有 `clean` 特判、其余一律写原图」的分支。

单测：`tests/test_imagegen_models.py`（白名单判定、下拉过滤、参考图只在支持时发出、
`ref_variant` 如实落库、重生不带参考图、报告文案不再说谎）。

**教训**：`ref_variant` 这类「记录实际发生了什么」的字段，取值集合要跟着能力边界一起长。
原先的两态（`raw`/`clean`）隐含了「参考图一定会进模型」这个前提，前提一变，字段就
开始说假话——而这种假话不会报错，只会让人对着报告得出错误结论。

#### 6.1.2 官方联盟适配器（2026-10-06）

| 源 | 接口 | 签名 | 说明 |
|----|------|------|------|
| `jd_union` | `jd.union.open.goods.query` | MD5(secret+排序拼接+secret) | `/n1/`→`/n0/` 换原图；待开通接口权限 |
| `taobao_union` | `taobao.tbk.dg.material.optional` | TOP：MD5(secret+排序拼接+secret).upper() | 去 alicdn 压缩后缀还原原图；需 AppKey/AppSecret/`adzone_id`。申请入口是 **`aff-open.taobao.com`**（淘宝联盟开放平台，`open.alimama.com` 亦指向它），物料搜索挂在权限包「淘宝客【推广者】物料搜索」下；`open.taobao.com` 的「阿里生态API开放」应用不含该接口。`adzone_id` 用 `normalize_adzone_id()` 归一：填纯数字或整条 PID（`mm_成员ID_站点ID_推广位ID`）都接受，自动取最后一段，非数字则 `available()` 直接报中文原因 |
| `pdd_union` | `pdd.ddk.goods.search` | MD5(secret+排序拼接+secret).upper() | 价格字段单位为分；销量文案「已拼1.2万」可解析；需 client_id/client_secret |

三个源都：只走官方接口、翻页间隔 ≥0.5s、单次最多 2 页；未配置凭证时 `available()` 返回
中文原因，CLI / `POST /api/run` 前置拦截。淘宝客与多多进宝已用假凭证对真网关实测，
分别返回 `code=29 isv.appkey-not-exists`、`error_code=10016`（凭证错误而非参数错误），
说明请求构造与响应解析可用，配置资质后无需改代码。

#### 6.1.1 爬虫层能力与配置（`hotshot/crawler.py`）

| 能力 | 做法 | 配置 |
|------|------|------|
| 伪装 UA | 内置 Chrome/Edge 真实 UA 池随机轮换 | `CRAWLER_UA` / `SELENIUM_UA` 可固定 |
| Cookie | `"k=v; k=v"` / JSON 数组 / JSON 对象 | `CRAWLER_COOKIES` / `CRAWLER_COOKIE_FILE`（兼容 `SELENIUM_*`） |
| 代理 IP 池 | 轮换取用、失败换 IP、全部失败后重置再试 | `CRAWLER_PROXY` / `_LIST` / `_FILE`（兼容 `SELENIUM_*`） |
| 限速 | 按域名独立最小间隔 + 随机抖动 | `CRAWLER_MIN_INTERVAL`（默认 2.0s）/ `CRAWLER_JITTER`（默认 0.8s） |
| 重试 | 指数退避；429/503 先按 `Retry-After` 等待 | `CRAWLER_RETRIES`（默认 2）/ `CRAWLER_TIMEOUT`（默认 25s） |
| 错误分类 | `CrawlNetworkError` / `CrawlHttpError` / `CrawlBlocked` / `CrawlRobotsDenied` | `allow_block=True` 可拿原始响应排障 |
| 风控识别 | 命中「访问频繁 / 安全验证 / 验证码 / wpass」等特征即抛 `CrawlBlocked` | 管线据此自动暂停数据源并写 `risk` 告警 |
| robots.txt | 页面请求默认校验并按域名缓存：未声明规则按可访问处理，4xx 视为未声明、401/403 视为全站禁止；图片等静态直链跳过校验（方案 6.3：只按公开 URL 正常 UA 下载，不伪造 Referer、不绕防盗链） | `CRAWLER_ROBOTS=0` 关闭（需自行确认已获授权） |

排障接口：`GET /api/crawler/status` 返回 UA 池大小、代理池可用数、限速参数、robots 开关与最近风控记录，
设置页「数据源」区块下方同步展示。浏览器数据源（`--source selenium`）的懒加载滚动、显式等待、
登录墙等待等逻辑保留在 `sources/selenium_source.py`，其余通用能力全部复用爬虫层。
淘宝 / 拼多多因 robots 全站禁止，`selenium_source.available()` 直接返回不可用（合规约束）。

`normalize.py` 新增 `NORMALIZERS` 映射：`platform -> 标准化函数`，输出 `NormalizedProduct`（对应 5.1 字段 + `main_images: list[str]`）。

### 6.2 采集参数

- 类目配置化：`categories = "美妆,家居,数码,服饰"`（前端可改）
- 榜单类型：热销 / 飙升 / 新品；每类目取 Top N（默认 20）
- 单轮四类目并行，总耗时 ≤ 2 分钟；停机漏采由下一轮自然补齐（不设独立补采任务）

### 6.3 图片下载与清洗（新增 `imageops/`）

```
download(source_url)
  → HTTP GET（正常 UA、超时、大小上限 10MB、Content-Type 校验）
  → PIL 校验（可打开、最小边 ≥ 300px、排除 1x1 占位图）
  → 归一化（EXIF 旋转、转 RGB、去 alpha、等比缩放到最长边 1600）
  → 生成 phash + 200x200 缩略图
  → 落盘 output/product_images/{platform}/{origin_id}/{role}_{i}.jpg
  → 写 product_image（status=ok/failed）
```

要点：

- **不做绕过**：403/防盗链直接标 `failed` 并记录原因，不伪造 Referer；
- **去重**：同商品内 phash 相同只留一张；跨商品相同 phash 判为公共图/占位图，不作为生图参考；
- **可选抠图**：`rembg` 生成白底图，作为「白底改场景」的干净输入（增强项，非必需）；
- **幂等**：`local_path` 存在且文件有效则跳过下载。
---

## 7. 生图模块（核心）

### 7.1 两种生图模式

| 模式 | 输入 | 适用 | 风险 |
|------|------|------|------|
| **i2i 参考图改款（主力）** | 商品主图 + 场景提示词 | 换背景/换场景/加氛围/加道具，商品本体保真 | 中：需约束保真度，禁 logo |
| **t2i 文生图** | 标题 + 卖点 + 场景提示词 | 详情页氛围图、概念图、节日主题图 | 低：可能与实物不符，需标注为氛围素材 |

### 7.2 提示词工程

沿用项目一 `imagegen._prompt` 的结构化写法，扩展为带变量的模板，存 `prompt_template` 表（`type='gen_image'`）：

```
Use case: e-commerce marketing
Asset type: {scene_label}          例：家居场景主图 / 节日促销氛围图
Subject: {product_desc}            由多模态 LLM 看图+标题生成，要求商品外观/颜色/材质/结构完全一致
Scene/backdrop: {scene_desc}
Style/medium: {style}              例：高级感商业摄影 / 明亮清新家居风
Composition/framing: 商品居中或三分法，保留负空间便于后期加文案
Lighting/mood: {lighting}
Constraints: 只输出画面，不生成任何文字、字母、数字、水印、logo、品牌标识、包装文字
Preserve: 商品本体的形状/颜色/材质/图案/比例必须与原图一致，不改变商品结构
Avoid: 低清晰度、模糊、畸形、多余倒影、杂乱背景、可识别品牌标识
```

模板变量：`{product_name}` `{category}` `{product_desc}` `{scene}` `{style}` `{lighting}` `{festival}`。

卖点提炼：`analyze` 阶段用多模态 LLM 看图 + 标题，产出 `product_desc`（一句话客观描述）、`selling_points`（3~5 条）、`recommended_scenes`（1~3 个）。

### 7.3 生图任务矩阵

```
选品分 ≥ min_match_score 的商品（取 top_n；选品分算式见 19.6，竞品密度口径见 19.8）
  × 推荐场景（每商品 1~3 个）
  × 每场景生成张数 n（默认 2）
  → 生图任务清单（单商品上限默认 ≤ 5 张，可配置）
```

### 7.4 缓存、并发与成本

- **缓存**：`cache_key = sha256(model + size + prompt + source_phash)`，命中直接复用本地文件，不再调模型；
- **并发**：线程池（默认 3）+ 全局 QPS 限制，避免触发厂商限流；
- **预算熔断**：`image_daily_limit`（张/天）、`image_daily_cost_limit`（元/天），超限停止生图并写 `alert_log` + `circuit_breaker_state`，人工恢复（复用项目一熔断恢复模式）；
- **统计**：Dashboard 展示今日生图数、缓存命中率、累计成本。

### 7.5 厂商接口差异（需实测确认）

`imagegen.py` 做「能力探测 + 多形状兼容」（项目一 `_decode_image` 已兼容 `b64_json` / `url` / `images[].url` 三种返回，直接复用）：

| 接口形态 | 典型模型 | 调用方式 |
|----------|----------|----------|
| `/images/edits`（multipart 参考图） | OpenAI gpt-image-1 及兼容网关 | `files={'image': open(path,'rb')}, data={prompt, size, n}` |
| `/images/generations` + `image` 参数 | 部分国产网关（Seedream / 万相 / Kolors 类） | JSON body 带图片 base64 或 image_url |
| `/images/generations` 纯文生图 | 全部 | JSON body |

配置项在项目一命名基础上新增：`image_mode`（`t2i` / `i2i` / `auto`）、`image_daily_limit`、`image_daily_cost_limit`、`image_unit_cost`、`image_concurrency`。
---

## 8. LangGraph 编排

### 8.1 阶段与节点

```python
CHAIN = ("collect", "images", "analyze", "genimage", "review", "export")
NODE_NAMES = {
    "collect": "collect_node", "images": "image_node", "analyze": "analyze_node",
    "genimage": "genimage_node", "review": "review_node", "export": "export_node",
}
```

| 节点 | 职责 | state.results 产出 |
|------|------|--------------------|
| collect_node | 拉取各平台榜单并 upsert `product_item` | `{platform: {status, rows}}` |
| image_node | 下载 + 清洗主图，写 `product_image` | `{downloaded, failed, skipped}` |
| analyze_node | 多模态选品打分 + 卖点/场景提炼 + 生成任务清单 | `{selected, tasks: [...]}` |
| genimage_node | 执行任务清单：查缓存 → 调模型 → 落盘 → 写 `generated_asset` | `{generated, cached, failed, cost}` |
| review_node | 质量闸门：文件有效性、尺寸、黑图/纯色图检测、品牌词检测、（可选）多模态 LLM 图文一致性打分 | `{blocked, approved, reasons}` |
| export_node | 通过审核的产物打包 zip / 推送素材库 | `{exported, package_path}` |

### 8.2 复用项目一的拓扑模式

- 图装配与条件边**照搬** `pipeline_graph.py` + `edges.py`：
  - `route_after_stage`：节点异常 → `fail_node`，否则进下一节点；
  - `route_after_review`（对应项目一 `route_after_gate`）：有拦截且 `allow_regenerate=True` 且未超轮数 → 回 `genimage_node`，否则进 `export`；
  - `route_after_fail`：`continue_on_error` 决定终止或沿主链续跑；
- `checkpointer.py`（SqliteSaver，`thread_id=job_id`）与 `POST /pipeline/resume/{job_id}` 续跑能力**直接复用**——生图耗时长，断点续跑价值高于项目一；
- `events.py` 进度事件复用，前端可实时显示「已生成 x/y 张」。

### 8.3 PipelineState 扩展

在项目一 `PipelineState` 基础上新增：

```python
    categories: list[str] | None     # 采集类目，None=全部
    rank_types: list[str] | None     # hot / rising / new
    image_limit: int                 # 每商品最多几张参考图
    gen_mode: str                    # t2i / i2i / auto
    gen_n: int                       # 每任务生成张数
    scenes: list[str] | None         # 指定场景，空=按分析结果
    budget_limit: float | None       # 本轮成本上限（元）
    products: list[dict]             # 采集结果
    image_tasks: list[dict]          # 生图任务清单
    assets: list[dict]               # 产物
```

---

### 8.4 实际落地（2026-10-05）

落地形态与上面计划的差异：

- 编排在 `hotshot/graph.py`：`StateGraph` + 阶段函数作节点，链路
  `START→collect→images→analyze→trend→genimage→review→report→export→END`；
  不可用时自动回退 `pipeline.run()` 顺序执行（复用同一批阶段函数）。
- **回绕边已实现**：`route_after_review` 读 review 的 `blocked` 数与已回绕轮数，
  有拦截且未超 `max_rewind`（默认 1，`--max-rewind` / 接口字段可调）→ 进 `regen` 节点
  （`stage_regen_blocked`：按闸门给的原因改写提示词重出一版，旧产物标 `superseded`
  并从报告/产物列表隐去，新旧可追溯）→ 回到 `review` 复查。
- **断点续跑已实现**：没有引入 LangGraph 的 SqliteSaver，而是阶段级断点表
  `pipeline_checkpoint`（`hotshot/checkpoint.py`）——每跑完一个阶段 upsert 一次
  ctx 快照 + 运行参数（dataclass / 时间 / Decimal 统一转 JSON 安全类型，恢复时把
  `products[].item` 还原成 `NormalizedProduct`）。`pipeline.resume(trace_id)` 定位断点、
  只跑剩余阶段（顺序执行同名阶段函数，与 LangGraph 语义一致），进度照常经 `on_stage` 上报。
- `PipelineState` 实际比计划精简：`ctx / outcomes / on_stage` + 运行参数 + `rewind / max_rewind`。

---

## 9. API 设计（Controller 层）

实现形态为 FastAPI（`hotshot/api.py`，`python -m hotshot.api`），业务接口统一 `/api` 前缀，
静态页与图片走根路径 `/files/{path}`（映射 `output/`）。「状态」列为 2026-10-05 实测结果。

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| POST | `/api/run` | 启动管线（数据源、类目、数量、场景、是否过闸门），后台线程执行 | 已实现 |
| GET | `/api/status` | 轮询进度（当前任务 + 各阶段进度） | 已实现 |
| GET | `/api/tasks` | 最近任务列表（`task_run`） | 已实现 |
| GET | `/api/summary` | 概览：商品/图片/产物数 + 今日用量/熔断/未确认告警/最近断点 | 已实现 |
| GET | `/api/products` | 商品列表（平台/类目/关键词筛选） | 已实现 |
| GET | `/api/trends`、`/api/trend` | 品类爆款共性（列表 / 详情） | 已实现 |
| GET | `/api/assets` | 产物列表（状态/审核状态/场景/模型/挑选/标题筛选） | 已实现 |
| POST | `/api/assets/{id}/review` | 审核通过 / 驳回 / 重置（带备注） | 已实现 |
| GET | `/api/assets/{id}/download` | 下载单张产物 | 已实现 |
| POST | `/api/assets/export` | 按筛选条件打包导出 zip（默认只导已通过，含 `manifest.json`） | 已实现 |
| POST | `/api/asset/{id}/pick` | 挑选 / 取消挑选产物 | 已实现 |
| GET | `/api/pricing` | 模型单价表 | 已实现 |
| GET | `/files/{path}` | 静态文件服务（报告、商品图、生成图、导出包） | 已实现 |
| POST | `/pipeline/resume/{trace_id}` | 从检查点续跑（trace_id 传 last 用最近未跑完的） | 已实现 |
| GET | `/api/checkpoints` | 断点列表（trace_id / 已跑到哪一阶段 / 状态） | 已实现 |
| GET/POST | `/api/prompts` | 提示词模板列表（首次自动落内置模板）/ 新建 | 已实现 |
| PUT/DELETE | `/api/prompts/{id}` | 模板更新（含启停）/ 删除 | 已实现 |
| POST | `/api/prompts/preview` | 用示例商品渲染模板，确认占位符效果（不落库不调模型） | 已实现 |
| GET/POST | `/api/schedules` | 定时任务列表（含下次/上次执行）/ 新建 | 已实现 |
| PUT/DELETE | `/api/schedules/{id}` | 定时任务更新（含启停）/ 删除 | 已实现 |
| POST | `/api/schedules/{id}/run` | 立即执行一次定时任务（不等排期） | 已实现 |
| GET | `/api/costs` | 成本与缓存指标：累计/今日、命中率、按模型与场景、近 N 日走势、审核分布 | 已实现 |
| GET | `/pipeline/platforms` | 数据源暂停状态（含风控自动暂停与人工停用，落 `app_setting`） | 已实现 |
| POST | `/pipeline/platforms` | 暂停 / 恢复数据源（`{name, action, reason}`） | 已实现 |
| GET/PUT | `/api/settings` | 运行期配置读写：预算限流、运行默认值、敏感词、平台开关 | 已实现 |

错误处理：`HTTPException` 一律中文提示（400 参数 / 404 资源 / 409 并发冲突），FastAPI 校验错误走默认 422。
---

## 10. 前端（实际为原生 HTML + JS，无构建步骤）

原计划复用项目一的 Vue 3 + Vite + TS 栈；实际 MVP 改为零依赖原生页面（`web/`，由 FastAPI 直接托管），
省掉前端构建链路。页面间通过 `web/common.js` 共享请求与格式化工具，`web/ui.css` 统一样式。

| 视图 | 说明 | 状态 |
|------|------|------|
| 原图页 `web/index.html` | 商品素材库：图墙 + 筛选 + 运行管线 + 阶段进度 + 品类爆款共性 + 价目表 + 最近任务 | 已实现 |
| 产图页 `web/gen.html` | 产物审核台：画廊 + 状态/审核/场景/挑选/标题筛选 + 大图与提示词 + 通过/驳回/下载/导出 | 已实现 |
| 提示词模板页 `web/prompts.html` | 模板列表 + 编辑器：按类型（爆款再创作/借鉴式创作/按场景）与类目/场景维护，启停、删除、预览渲染效果 | 已实现 |
| 定时任务页 `web/schedules.html` | 定时任务列表 + 编辑器：间隔/每天定点、数据源与品类、场景、启停、立即执行 | 已实现 |
| 成本卡片（原图页侧栏） | 累计/今日花费与张数、缓存命中率、按模型与场景花费、近 7 日柱状走势、审核分布 | 已实现 |
| 设置页 `web/settings.html` | 数据源暂停/恢复、运行默认值（数据源/类目/上限/模型/出稿数/场景）、预算与限流、选品阈值、自定义敏感词 | 已实现 |

原图页「运行管线」表单的初值来自设置页（`GET /api/settings` 的 `default_*`），数据源下拉框会标出
「已暂停」/「未配置」；设置页表里没存过的项自动回退 `.env`，不改就等于没动过。

未实现登录/JWT（本地单机工具，默认只监听本机）。

---

## 11. 成本、限流与合规控制

「状态」列为 2026-10-05 实测结果。

| 控制项 | 实现 | 状态 |
|--------|------|------|
| 请求限速 | 采集走 `hotshot/crawler.py` 按域名统一限速（默认 2s/请求 + 0.8s 抖动；`net.get` 为其兼容入口）；生图全局 QPS 限制（`IMAGE_QPS`，默认 1 次/秒） | 已实现 |
| 重试与熔断 | 生图瞬时错误（超时 / 5xx / 429）重试 1 次；连续失败 3 次或 HTTP 402（余额不足）立即熔断，人工重置后恢复 | 已实现 |
| 成本上限 | `IMAGE_DAILY_LIMIT` / `IMAGE_DAILY_COST_LIMIT`（默认 200 张 / ¥30），超限拒绝继续生图并写 `alert_log` | 已实现 |
| 缓存 | `cache_key` 去重；缓存命中计费列写 0，不占额度 | 已实现（命中率指标见待办 5） |
| 内容安全 | 内置违禁词 + 设置页自定义词（`hotshot/moderation.py`）：**提示词**命中 → 拦截本次生图（不调模型、不花钱）并写告警；**商品标题**命中 → 只告警、不丢商品 | 已实现 |
| 平台开关 | 采集报错命中「风控/访问频繁/验证码/403/429」自动暂停该数据源并写 `risk` 告警，设置页可人工恢复 | 已实现 |
| 侵权防护 | 产物默认待审核，人工确认后方可导出；每张图保留来源商品链接 | 已实现 |
| 可观测 | 结构化日志 + `trace_id` 串联；`task_run` 记各阶段耗时与数量；`alert_log` 记超限/熔断 | 已实现 |

实现位置：`hotshot/guard.py`（用量统计 / 熔断 / 告警）+ `hotshot/imagegen.py`（QPS 限速）。
接口：`GET /api/guard`（用量 + 熔断 + 未确认告警数）、`GET /api/alerts`、`POST /api/alerts/{id}/ack`、
`POST /api/breaker/reset`；`POST /api/run` 启动前先做一次熔断/预算检查，命中直接 409 并说明原因。
前端在原图页顶部状态条与「预算与告警」面板展示今日用量、进度条、告警列表与熔断重置按钮。

计数口径：本地库当天 `status != 'failed'` 且 `cost > 0` 的产物（缓存命中既不花钱也不占额度）；
SQLite 存 UTC，所以「当天」按本地时区换算后比较。该口径是「自我刹车」，不等于厂商账单。

---

## 12. 目录结构（拟）

```
第二个项目电商热点采集生图/
├─ hotshot/                      # 主包（沿用项目一分层）
│  ├─ collectors/                # 榜单采集器 + image_fetcher
│  ├─ imageops/                  # 图片下载/清洗/指纹/抠图
│  ├─ controllers/               # FastAPI 路由
│  ├─ services/                  # 采集/图片/分析/生图/审核/导出 服务
│  ├─ repositories/              # product / image / asset / prompt 仓储
│  ├─ graph/                     # state/nodes/edges/stages/pipeline_graph/checkpointer
│  ├─ models.py  db.py  config.py  llm.py  imagegen.py  normalize.py  api.py
│  └─ scheduler.py
├─ web/                          # Vue3 前端
├─ docs/specs/                   # 设计文档（本文件）
├─ output/                       # product_images/  gen/  packages/
├─ sql/                          # 建表脚本
├─ scripts/                      # check_layering.py 等
├─ tests/
└─ requirements.txt  Dockerfile  docker-compose.yml
```

---

## 13. 里程碑

| 阶段 | 交付 | 工期 |
|------|------|------|
| M1 骨架与采集 | 项目骨架 + 表结构 + 1 个榜单 Collector + 图片下载落盘 + 基础 API | 4~5 天 |
| M2 单链打通 | 图片清洗 + 多模态卖点提炼 + 提示词模板 + 单张 i2i 生图跑通 | 4~5 天 |
| M3 批量与闸门 | 任务矩阵批量生图 + 缓存 + 质量闸门 + LangGraph 全链 + 断点续跑 | 4~5 天 |
| M4 前端与导出 | 商品库/审核台/模板页 + 打包导出 + Dashboard 成本指标 | 4~5 天 |
| M5 加固 | 预算熔断 + 告警 + 测试 + 部署文档 + 官方 API 切换 | 3~4 天 |

进度（2026-10-05）：M1~M4 与 M5 的「预算熔断 + 告警 + 测试 + 部署文档」已完成；
M5 的「官方 API 切换」已落地代码与签名，卡在京东联盟接口权限（见 17.4-1）。

---

## 14. 验收对照

- [ ] 定时采集 ≥ 2 个数据源的热门商品，字段完整率 ≥ 95%（G1）
      ⚠ 定时采集已实现（`schedule_job` + 后台调度线程）；数据源现状见 17.2：苏宁可用（主力）、
      当当仅图书且封面实测 150×150 低于生图输入下限、京东联盟待开通接口权限、淘宝客/多多客未接入
      （2026-10-07 实测：`suning` 采到的图 800×800、下载正常，是当前唯一能拿到可用商品大图的源）
- [x] 主图下载成功率 ≥ 90%，无效图全部标 failed 且不进入生图（G2）
- [x] 单商品可批量生成 ≥ 3 张营销图，成功率 ≥ 95%（G3）
- [x] 生图前自动查缓存，相同 prompt 不重复计费（G5）
- [x] 闸门可拦截黑图/纯色图/含文字图/品牌词，支持回绕重生（G4）
- [x] 全部产物带溯源链接，审核状态可查（合规）
- [x] 超预算自动熔断并告警，人工可恢复（G5）
- [x] 管线中断后可 `resume` 续跑，且不重复生图（编排）

复核方式：`python -X utf8 -m unittest discover -s tests -t .`（覆盖预算/熔断、模板优先级、调度、
设置回退、内容安全、导出打包、管线风控与选品阈值），其余项为实机跑通记录（见第 16/17 节）。

---

## 15. 待决策点（需确认）

1. **数据源路线**：先做 B 级公开榜单打通链路，还是等 A 级联盟资质？是否已有淘宝联盟/京东联盟账号？
2. **生图模型**：用哪家（OpenAI 兼容 / 即梦 Seedream / 通义万相 / Kolors / Qwen-Image-Edit）？是否已有支持**参考图输入**的 `base_url + key`？
3. **生图目标**：以「换场景/换背景」（i2i 保真）为主，还是「详情页氛围图」（t2i 概念）为主？是否需要白底图（要引入抠图）？
4. **目标类目**：先做哪几个（美妆/家居/数码/服饰…）？
5. **前端范围**：本期必须做 Web 界面，还是先出脚本 + 结果报告？
6. **投放出口**：只需打包 zip 下载，还是要对接对象存储/CDN？

确认后即可进入 M1：搭骨架，并把项目一的采集器抽象、LangGraph 编排、前端骨架整体搬过来。
---

## 16. 最小可行性验证记录（2026-09-27）

先用 `mini/gen_preview.py` 做了最小链路验证（商品图 → 模型 → 对比页），结论如下。

### 16.1 已确认

| 项 | 结论 |
|----|------|
| 接口形态 | 硅基流动 `/images/generations` + JSON：`image`(base64 data URI) + `image_size` + `batch_size`（记为 `sf_json`，脚本会自动记住） |
| 模型 | `Qwen/Qwen-Image-Edit` 可用，约 **31 秒/张**（1024×1024） |
| 商品保真 | 形状、颜色、材质、比例保持良好，背景替换干净；家居/户外场景效果自然 |
| 输入图质量 | 真实白底商品图 >> 合成/插画图（合成图容易出暗图或崩坏） |

### 16.2 发现的问题与对策

| 问题 | 现象 | 对策 |
|------|------|------|
| 包装文字被重绘出错 | 参考图上的「精华霜」被生成成「精华霸」，英文单词拼写错 | 生成前先擦除包装文字（局部重绘/mask），或审核环节强制对照原图校对文字 |
| 复杂场景可能出暗调 | 合成图 + 家居提示词产出暗棕色调 | 提示词显式约束「整体明亮通透，避免昏暗、暗调、偏色」 |
| 厂商字段名不一致 | 项目一 `imagegen.py` 用的是 `size`/`n` | 新项目按 `sf_json` 形态实现，并保留多形态回退 |

### 16.3 对总体方案的影响

- 提示词模板需增加「亮度/色调」约束项（并入 7.2 的模板）；
- 审核闸门增加「包装文字与原图一致性」检查项（7.4 / review_node）；
- 图片资产阶段可选增加「文字区域检测 + 擦除」前置处理（`imageops/` 的增强项）。
---

## 17. MVP 全流程打通记录（2026-09-27）

已按 `hotshot/` 包实现六阶段管线并端到端跑通，与第 8 节设计一致（暂用顺序编排，函数已按阶段拆分，可直接搬进 LangGraph 节点）。

### 17.1 各阶段实现与实测

| 阶段 | 模块 | 实测结果 |
|------|------|----------|
| collect | `sources/csv_source.py` / `dangdang_source.py` / `union_source.py` | 清单源可用；当当榜单实测解析 20 条/页（排名/标题/价格/评论/图片全部正确） |
| images | `imageops.py` | 下载 + EXIF 纠正 + RGB 归一化 + 最长边 1600 + 缩略图 + phash 指纹 |
| analyze | `vlm.py` | `Qwen/Qwen3-VL-30B-A3B-Instruct` 看图输出 JSON（名称/外观描述/卖点/场景），约 7 秒/张 |
| genimage | `imagegen.py` | `Qwen/Qwen-Image-Edit-2509`，JSON + base64 参考图，约 31 秒/张，带缓存 |
| review | `pipeline.stage_review` | 尺寸/亮度/纯色黑图检测，输出质量分与拦截原因 |
| report | `report.py` | 左右对比报告（原图/生成图/卖点/提示词/质量分） |

实测一轮 5 商品 × 2 场景 = 10 张图，全部通过闸门；重跑时缓存全命中（0 次模型调用）。

### 17.2 数据源合规结论（重要，影响 M1 计划）

逐个实测后的结论是：**主流电商站点无法合规自动采集**。

| 站点 | 实测结果 |
|------|----------|
| 拼多多 `mobile.yangkeduo.com` | robots.txt 全站 `User-agent: *  Disallow: /` |
| 慢慢买 `manmanbuy.com` | robots.txt `User-agent: *  Disallow: /` |
| 京东列表页 / 搜索页 | 纯 HTTP 请求返回风控验证页（2.7KB），HTML 内无商品数据；Selenium 自动化浏览器（2026-10-06 复测）即使注入登录 Cookie + 复用已登录浏览器用户目录，仍被强制跳登录页 → 京东只保留官方联盟接口路线 |
| 淘宝搜索 | 需登录 + 反爬 |
| 苏宁 / 什么值得买 / 中关村在线 / ZOL 排行榜 | 页面 JS 渲染，静态 HTML 无商品图 |
| 当当榜单 | ✅ 服务端渲染，robots 未禁止（但仅图书类目） |

因此原方案第 3 节的「B 级公开榜单」路线，对**非图书类目**实际上不可行。合规稳定来源只剩官方开放平台：

- 淘宝客 / 京东联盟 / 多多客 / 抖音精选联盟 —— 均需资质与 AppKey。
  其中京东联盟已落地代码（`sources/jd_union_source.py`，注册名 `jd_union`），
  待应用开通 `jd.union.open.goods.query` 权限后即可实采，见 17.4-1。

过渡方案（已落地）：商品清单驱动（`data/products.csv`，支持图片直链或本地路径），`sources/union_source.py` 预留官方接口位置，拿到资质后只替换该文件，上层流程不变。

### 17.3 实测性能与成本要点

- 视觉分析约 7 秒/张，生图约 31 秒/张；5 商品 × 2 场景 ≈ 4 分钟
- **必须复用视觉分析结果**：模型输出每次都会漂移，重跑分析会让提示词变化、生图缓存全部失效（实测一次重跑多花 10 张图）
- 缓存键：`sha256(模型 + 尺寸 + 提示词 + 参考图指纹)`
- 硅基流动返回的 `images[].url` 是约 24 小时过期的临时签名地址 → 产物必须落盘，数据库只存本地路径

### 17.4 后续待办

1. **数据源**：京东联盟已接入代码（2026-10-05）。`sources/jd_union_source.py` 实现 `jd.union.open.goods.query`
   （热销排序 30 天销量降序、`/n1/`→`/n0/` 换大图、`platform+origin_id` 去重、翻页间隔 0.5s、最多 2 页），
   已注册进 `REGISTRY` 并接入 CLI / `POST /api/run` 的可用性前置校验（未配置时给中文原因，CLI 退出码 2）。
   签名实现已对真网关实测：错 secret → `无效签名(12)`、错 app_key → `key 信息无效(21)`、正确凭证 → 过鉴权层。
   **当前阻塞**：应用尚未在 union.jd.com 开通 `jd.union.open.goods.query` 权限，网关返回 `code=403 无访问权限`；
   开通后即可实采，无需改代码。稳定非官方源仍只有苏宁（低频）与当当（仅图书）；淘宝客 / 多多客待接入。
   （2026-10-05 补充）通用爬虫层 `hotshot/crawler.py` 落地，`selenium` 源重新注册进 `REGISTRY`
   （默认站点京东，真实浏览器渲染 + 懒加载滚动 + 显式等待）；淘宝 / 拼多多仍因 robots 禁止被拦截。
    （2026-10-06 复核）`s.taobao.com` 与 `mobile.yangkeduo.com` 的 robots.txt 仍为全站 `Disallow: /`；
    （2026-10-07 补测商品详情页 robots）`https://item.taobao.com/robots.txt` 实测为 `User-agent: *` + `Disallow: /`，
    即**商品详情页同样全站禁止抓取**（禁令不只在 `s.taobao.com`）；`www.taobao.com` 禁 `/*?*`。
    图片 CDN `img.alicdn.com` / `gw.alicdn.com` 的 robots.txt 实测 404（未声明规则，不构成 robots 禁令），
    所以「CDN 主图直连下载」没有 robots 障碍，但「用登录态打开商品详情页抓图」在 robots 层面即被否决，
    不因用途是“内部分析”而改变——用途边界管的是著作权/反不正当竞争，管不了 robots 与服务条款。
    两个官方适配器 `taobao_union` / `pdd_union` 已接入并注册，等资质到位即可实采。
    （2026-10-07 复核）淘宝客 API 的申请入口确认是 `aff-open.taobao.com`（淘宝联盟·开放平台，
    从 `open.alimama.com` 进入会 302 到这里），能力地图的「商品/店铺搜索」页明确写出权限包
    「淘宝客【推广者】物料搜索」含 `taobao.tbk.dg.material.optional` 与 `taobao.tbk.shop.get`；
    `open.taobao.com` 上个人能创建的「阿里生态API开放」应用属于另一套体系，没有该接口。
    推广位已配置（PID `mm_10817147945_3438000371_116324550399` → `116324550399`）。
    （2026-10-07 验签）AppKey `35414220` + AppSecret 写入 `.env` 后对真网关实测，返回
    `code=11 sub_code=isv.permission-api-package-limit msg=scope ids is 381 11680 11687 11741 11773 16516`——
    说明 **AppKey 存在、TOP 签名正确**，仅应用尚未被授予该权限包；等 aff-open 的「申请接入」审核通过即可实采。
    报错提示已同步区分 `isv.permission-api-package-limit` 与 `isv.permission-denied` 两种情形。
    （2026-10-07 权限包溯源）逐接口探测后确认：已获得的 `16516`「淘宝客【推广者】物料搜索」
    **只覆盖店铺搜索**——`taobao.tbk.shop.get` 实测返回 `tbk_shop_get_response`（过鉴权），
    而 `taobao.tbk.dg.material.optional`、`taobao.tbk.dg.optimus.material`、
    `taobao.tbk.dg.material.optional.upgrade` 均报 `isv.permission-api-package-limit`，
    即商品搜索接口不在这批已授权权限包里。已授权包里也没有可替代的关键词商品搜索接口
    （`taobao.tbk.dg.newuser.order.get`、`taobao.tbk.dg.vegas.tlj.create` 能过鉴权但用途不符；
    `taobao.tbk.dg.material.id.list`、`taobao.tbk.uatm.favorites.item.get` 返回「不合法ApiName」）。
    （2026-10-07 商品ID路线排除）用户提供真实商品链接（`item.taobao.com/item.htm?id=779526460034`）复测：
    `taobao.tbk.item.info.get` 过鉴权（返回业务错而非权限错），但对淘宝/天猫**商品ID**始终返回
    `code=15 sub_code=50001 无结果`（补 `platform` / `adzone_id` / `ip` 参数均无效）。该接口要求传的是
    **淘宝客商品ID**，需由 `taobao.tbk.item.convert` 转换，而后者实测同样报
    `code=11 isv.permission-api-package-limit`。**结论：想按商品 ID 直取大图的旁路也被堵死**，
    淘宝商品图目前只能等 `27939`。
    **唯一阻塞**：能力页提示的物料搜索权限包已与线上授权不一致，实际需等 `27939`
    「淘宝客【推广者】商品物料获取」（后台状态：申请中）审核通过；批下来后 `fetch()` 无需改动。
    作为并行兜底，同日把 `csv` 商品清单通道注册为正式数据源（见 6.1.3），
    等审批期间也能用人工挑货 + 大图直连把全流程跑通。
2. ~~**人工审核 + 导出**~~：已落地（2026-10-05）。`/api/assets/*` 审核与打包导出，
   前端产物审核台 `web/gen.html`；只导 `review_status='approved'`，zip 内含 `manifest.json`（标题/来源/模型/提示词/成本）
3. ~~**编排**~~：已落地（2026-10-05）。LangGraph 线性 DAG + `review→regen→review` 回绕边；
   阶段级断点续跑（`pipeline_checkpoint` + `pipeline.resume` / `POST /pipeline/resume/{trace_id}`）；
   质量闸门拦截后最多回绕重生 1 轮（`--max-rewind` 可调），详见 8.4
4. ~~**包装文字处理**~~：已落地，见第 18 节（大跨度文字的涂抹问题待解）
5. ~~**提示词模板 / 定时调度 / 成本指标**~~：已落地（2026-10-05）。
   模板：`prompt_template` 表 + `prompt_store.resolve`（命中优先级 类目+场景 > 类目 > 场景 > 通用，
   未命中或读取失败自动回退 `prompts.py` 内置模板），页面 `web/prompts.html` 增删改启停 + 预览；
   生图时命中的模板覆盖内置基础模板（brief / creative / scene 三类，占位符与内置一致）。
   调度：`schedule_job` 表 + `hotshot/scheduler.py`（间隔 / 每天定点，取最近一次），
   API 进程内后台线程每 20 秒轮询到点执行，与页面「开始运行」共用同一条管线且互斥（忙则顺延 5 分钟）；
   页面 `web/schedules.html` 可启停与立即执行；`SCHEDULER_ENABLED=0` 可整体关闭。
   成本：`GET /api/costs` 给出累计/今日花费与张数、缓存命中率（cost=0 且未失败）、
   按模型与场景花费、近 N 日走势、审核分布，原图页侧栏「成本与缓存」卡片展示。
   设置页（`web/settings.html`）、产物 `thumb_path`/`template_id`、选品 `min_match_score`
   阈值、敏感词拦截均已落地（2026-10-05，见第 10/11 节）。
6. ~~**成本熔断与告警**~~：已落地（2026-10-05）。每日张数/金额上限 + 连续失败熔断（402 立即熔断）
   + `alert_log` 与页面告警面板，详见第 11 节
7. ~~**测试 + 部署文档（M5）**~~：已落地（2026-10-05）。`tests/`（标准库 `unittest`，覆盖设置回退、
   预算/熔断/告警去重、模板命中优先级、调度时间计算、内容安全、产物查询导出、管线风控暂停与选品阈值；
   用例走临时目录 + 临时 SQLite，不碰真实库）；`requirements.txt` + `docs/DEPLOY.md`（含反向代理、
   SQLite→MySQL、备份、容器化）。

仍待办（外部条件限制，非代码缺失）：

- 淘宝客 / 多多客数据源接入（需联盟资质，且风控强）
- 京东联盟 `jd.union.open.goods.query` 权限开通后实采（见 17.4-1）
- 大跨度文字的擦除质量（见 18.6）

## 18. 包装文字擦除（2026-09-27，MVP 质量修复）

第 17 节遗留的「产物出现错别字」问题的落地修复。

### 18.1 问题

参考图上的包装文字会被生图模型**重绘且出错**（实测「光感美白修护焕能精华霜」→「…焕能框华霜」）。
在提示词里禁止生成文字是无效的——文字本来就印在输入图里，模型只是照抄并抄错。

### 18.2 方案：生成前把文字擦掉（`hotshot/textclean.py`）

纯本地算力，只有检测需要调模型：

| 步骤 | 做法 | 实测依据 |
|------|------|----------|
| 检测 | Qwen3-VL 逐行框出包装文字，跑 2 轮按 IoU 去重 | 「逐行/不要遗漏」版提示词 3 行全中且多次一致；简短版会漏 |
| 外扩 | 框向外扩到紧邻一圈不再压到笔画 | 视觉模型给的框常常刚好切掉笔画：OLAY 的 logo 擦完留一块残影 |
| 填充 | **按列**线性插值 + 孔洞内 200 轮 Jacobi 松弛，锚点先过 5 点中值滤波 | 文字带上下边界只有几像素、左右却有几百像素；按行插值对横跨瓶身的大字会把背景色拖进商品 |
| 闸门 | 同时算一遍按行插值，两者平均差 > 40 判定填充不可信，放弃擦除改用原图 | 偏差 3~4 肉眼不可见；> 25 说明孔洞横跨了商品轮廓 |

两个踩过坑的关键设计点：

- **列优先**：按列插值时上下锚点就在文字带外侧几个像素，误差最小。最初按行插值，
  横跨三个瓶身的英文大字（`MEIRONGDAO`）会在瓶身上留下大片横向白带
- **残留笔画 vs 真实边界**：靠「该侧偏离中位色的像素占比」区分——笔画只占少数像素（4%~35%），
  真实边界会把整条线劈成两大块（> 35% 不扩）。最早的判据是「拿更外圈的颜色做参照」，
  结果把木盖与瓶身的分界线误判成笔画，框被一路撑大、可信度反而恶化（偏差 3 → 52）

### 18.3 实测效果

| 商品 | 文字框 | 可信度偏差 | 擦除效果 |
|------|--------|------------|----------|
| 谷雨面霜（瓶身小字） | 4 | 4.1 | 干净无痕 |
| OLAY 面霜（含 logo） | 5 | 8.3 | 干净，logo 靠自动外扩补全 |
| 洗发水（横跨三个瓶身的大字） | 17 | 25.0 | 可用；瓶身轮廓处有轻微涂抹 |
| 保温杯 / 马克杯（图上无文字） | 0 | - | 直接跳过，不产生额外调用 |

### 18.4 必须配套的两处提示词修改（否则比不擦更糟）

擦完之后模型会往空白瓶身上**编造**文案，因此：

1. 生成提示词补一句「参考图中商品表面是洁净空白的，输出必须保持同样的空白」
   （`prompts.BLANK_SURFACE_CLAUSE`，仅在使用擦除版参考图时追加）。
   不加这句时模型写出了 `Bnsemaertslics` 这类无意义假字
2. 视觉分析的 `desc` 不能出现「印有黑色品牌名和产品信息」这类描述——模型会照着描述把字加回来。
   `vlm.py` 已明确要求只描述商品本体（形状/颜色/材质/图案/结构）

### 18.5 工程细节

- `product_image` 增列 `clean_path` / `clean_phash` / `text_boxes`（`db.migrate_schema` 自动补列）
- `generated_asset` 增列 `ref_variant`（`raw` / `clean`），报告里标注每张产物用的是哪种参考图
- **感知哈希对小块文字不敏感**：实测同一张图擦除前后 `phash` 相同（文字区只占约 2.5%），
  所以擦除版的缓存键强制加 `clean:` 前缀，否则会误命中旧产物
- 开关：`--no-clean-text` 关闭擦除（每张省 2 次视觉调用）、`--reclean` 强制重新检测擦除
  （去掉 `--reclean` 时，已有 `clean_path` 的图片直接跳过，不重复花钱）
- 报告新增「擦除文字后的参考图」figure，并展示命中的文字框数量

### 18.6 未解决 / 下一步

- 大跨度文字（横跨多个瓶身的英文大字）擦除后，商品轮廓处仍有轻微涂抹；
  更彻底的做法是让生图模型做局部重绘（inpaint），需先确认接口是否支持 mask
- 检测仍依赖视觉模型：每张 2 次调用（约 15 秒），且框的松紧有随机性；
  可考虑换专用 OCR（实测 PaddleOCR-VL 在该网关输出乱码，暂不可用）
- 擦除后产物没有任何包装文字，若要「保留正确文字」需要人工排版叠加，属于导出环节

---

## 19. 落地现状复核（2026-10-12）

本节不是新设计，而是把设计稿与实际代码的偏差记下来，免得后来的读者照着一份过时的文档排查问题。
**口径以 README 的「当前状态 / 已知限制」为准。**

### 19.1 与设计稿的主要偏差

| 设计稿（2026-09-27） | 落地现状（2026-10-12） |
|----------------------|------------------------|
| 第 3 节把 B 级公开榜单 / 搜索页当打通链路的主力，苏宁搜索页是唯一稳定出图源 | 采集已切到 A 级官方联盟：`REGISTRY = ("jd_union", "taobao_union")`（2026-10-10 移出苏宁，2026-10-12 把默认值与借鉴式创作的残留清完，见 19.4）。dangdang / selenium / pdd_union / csv 代码都在但未注册，CLI 与页面都取不到 |
| 第 7 节假设 i2i（参考图改款）为主力模式 | 图生图 `Qwen-Image-Edit` 系列在网关无响应，当前只有文生图 `Qwen/Qwen-Image` 可用；参考图进不去生成模型 |
| 第 12 节「目录结构（拟）」按 collectors / services / repositories 分层，前端写 Vue3 | 实际是单层 `hotshot/*.py` + 原生 HTML/JS（无构建步骤），文件名与设计稿不同 |
| 第 2 节链路 collect → images → analyze → genimage → review → report → export | 实际 8 阶段，中间多了 `trend`（品类爆款共性）；另有两条设计稿未涉及的链路：借鉴式创作、热度快照 |
| 未涉及 | 新增：时序快照与热度曲线（`snapshot.py` + `trend.py`）、数据清理（`cleanup.py`）、细分品类与性别识别（`categories.py`）、运行取消（`cancellation.py`）、爆款元素看板（`elements.py`） |
| 第 15 节「待决策点」6 问 | 大体已定：数据源走官方联盟（1）；生图模型用 `Qwen/Qwen-Image` 文生图（2）；先做女鞋（4）；Web 界面已做（5）；导出为 zip（6）。第 3 问「i2i 保真 vs t2i 氛围」被网关现实逼成了 t2i |

### 19.2 已修复的回归：trend 模块被整段冲掉

`hotshot/trend.py` 在 2026-10-09 17:43 被改写成「热度拐点与时间序列曲线」时，
把原来的 `load()` 与 `analyze_and_save()`（品类爆款共性：落盘 / 读取 `data/trends/trend_<品类>.json`）整段丢了。
两个调用方随即报错：

- `hotshot/pipeline.py` 的 `stage_trend` —— 生产日志实锤：`task_run` #80（2026-10-10 10:51）
  `trend` 阶段 `failed`，`error: module 'hotshot.trend' has no attribute 'load'`
- `hotshot/api.py` 的 `GET /api/trend` 同样抛 `AttributeError`

没有任何用例覆盖这两条调用路径，所以 `unittest` 仍然全绿 —— **测试全过不等于功能没坏**。
2026-10-12 已把两个函数恢复进 `trend.py`（视觉分析本身没坏，`vlm.analyze_trend()` 一直在），
并补了 `tests/test_trend.py::CategoryTrendTest` 的 6 项回归用例，其中一项直接跑 `pipeline.stage_trend`
验证「已有结果直接复用」这条路径。

### 19.3 待确认（未擅自改动）

1. 注册表收缩到两个联盟源后，`csv` 商品清单通道（唯一免资质）与 `selenium`（备用采集）都不可达。
   **2026-10-12 已定**：`csv` 不恢复（用户确认不需要这条免资质通道，采集统一走两个官方联盟源）；
   `selenium` 是否恢复仍待定。

### 19.4 苏宁易购彻底下线（2026-10-12）

用户明确不再需要苏宁数据，于是把「移出注册表」之后剩下的残留一次清干净：

| 位置 | 改动 |
|------|------|
| `pipeline.py` / `graph.py` / `agents/supervisor.py` | 删掉借鉴式创作里那处强制 `source="suning"`（三份编排各自复制了同一段漏改），参考图改为取自本轮选中的数据源 |
| `sources/__init__.py` | 新增 `DEFAULT_SOURCE = "taobao_union"`（注册表里唯一能按关键词出量的源），作为全局兜底 |
| `pipeline.run` / `graph.run_graph` / `snapshot.capture` / `agents.supervisor.run_agents` / `cli --source` / `RunRequest.source` / `ElementPipelineRequest.source` / `settings_store.DEFAULT_KEYS` / `_run_snapshot_job` 回退值 | 默认值一律改指向 `sources.DEFAULT_SOURCE` |
| `scheduler.DEFAULT_SNAPSHOT_JOB` | 改名「每日热度快照」，`source` 改 `DEFAULT_SOURCE` |
| `web/common.js` / `schedules.js` / `index.html` / `elements.js` | 去掉苏宁的平台名、排序项、搜索链接与硬编码回退值（改为回退到当前可用源） |
| `.env.example` | 数据源说明更新，并补 `DEFAULT_SOURCE` 示例 |

`suning_source.py` 与 `tests/test_suning_source.py` 保留在仓库里（不可达，仅作参考）。
副产品：`sort` / `with_price` 彻底变成空转参数（唯一实现方已下线），
已在 `snapshot.capture()` 与 `sources.accepts_kwarg()` 的注释里注明。

### 19.5 佣金接入选品（2026-10-12）

设计稿没有这条链路，它补的是一个**价值错配**：两个联盟源在采集时就把佣金写进了
`heat_metrics`，但产品层从来没读过——排序、看板、报表全都不用它。

新增 `hotshot/revenue.py` 作为唯一读取点，归一化出「单件佣金 / 佣金率 / 佣金规模」，
并接到三处出口：

- `GET /api/products`（`sort=revenue_desc` / `rate_desc` / `platform=` 筛选）与原图页展示；
- 报告页商品卡（`report._commission_text`）；
- 竞品台账 CSV（`exporter.REVENUE_LEDGER_COLUMNS`，由 `build_ledger_rows` 从 `heat_metrics` 自动摊平）。

两个关键判断（都有实测依据，别凭直觉改）：

1. **佣金率单位靠反算确定**：淘客 `commission_rate` 要 ÷100 才是百分比
   （135 → 1.35%），京东 `commission_share` 本身就是百分比。校验方式：库里 32 条商品全部
   满足「单件佣金 ÷ 价格 × 100 == 归一化佣金率」，26/26 + 6/6 吻合。
2. **跨源不可直接混排**：京东不返回销量，只有累计评论数，所以它的「规模」是代理估计值。
   返回值必须带 `volume_basis` / `scale_is_proxy`，否则「5 万评论 × ¥6.38 = ¥31.9 万」
   会被误读成年收入。

**2026-10-12 补修：台账的佣金列一直是空的。** `mini/build_ledger.py` 用裸 SQL（`text()`）查数据，
SQLAlchemy 不会替它反序列化 JSON 列，`heat_metrics` 到手是个**字符串**；而 `revenue._as_dict()`
当时只认 dict，于是整列静默落空——测试全绿、页面正常，只有导出的 Excel 是空白。
修法是在 `_as_dict()` 里补一条 `json.loads` 分支（解析失败 / 非对象一律当空，不抛异常打断导出），
并在 `tests/test_ledger.py` 里锁「文本与 dict 两种输入结果一致」。**教训**：JSON 列一旦经过裸 SQL，
类型就不再是 dict——任何读 JSON 列的模块都得自己兜住这一层。

### 19.6 选品分：把「数卖点」换成可解释算式（2026-10-12）

设计稿 7.3 只写了「选品打分 ≥ min_match_score」，没定义分怎么来。落地时的实现是
`pipeline.stage_analyze` 里的一行 `60 + 8 × len(selling_points)`，两个问题：

1. **答非所问**：它只回答「视觉模型从图里数出了几个卖点」，跟「推这件货能不能赚钱」无关；
   一件能赚 10 万的款和一件只能赚 50 元的款，只要卖点一样多就拿同一个分。
2. **不可复现**：卖点条数本身跟着模型每次输出漂移，同一件货重跑一次分数就变，
   而 `min_match_score` 是个固定阈值——等于用一个会飘的值去卡一条固定的线。

另外 `_product_out()` 从来没暴露过 `match_score`，前端只有设置页一个输入框，
**这个阈值一直是盲设的**（设置页那句「先看原图页商品卡片的分」当时是空头支票）。

新增 `hotshot/selection.py`（纯函数，无 IO）：

```
选品分 = 100 × Σ(权重 × 因子分) ÷ Σ(权重) × 竞品密度折扣
         佣金规模 0.65（单件佣金 × 销量代理，log 饱和：100 元记 0 分、10 万记满分）
         佣金率   0.20（归一化后 log 饱和：0% 记 0 分、20% 记满分）
         卖点丰富度 0.15（条数 / 5，沿用旧算法的上限，但降权为次因子）
         竞品密度折扣 = 1 / (1 + log10(同价位竞品数))       # 1 件 → 1.0，10 件 → 0.5（口径见 19.8）
```

三个刻意的设计：

- **取对数**：佣金规模实测跨 5 个数量级（0 ~ 32 万元）、佣金率跨 2 个（0.09% ~ 15%），
  线性归一会让极少数头部把其余商品全压成 0 分。
- **缺数据剔除而不计 0**：某因子没输入（源不返回佣金、或这件货还没分析）时，
  该因子从加权里剔除、权重按比例摊回其余因子——数据缺失不等于货不好。
  被剔除的因子名写进 `missing`，UI 必须显示，免得用户拿一个只由卖点算出的分去跟佣金比。
  `selling_points=None`（没分析过）与 `[]`（分析过但没提炼出卖点）严格区分。
- **拥挤度是「我们候选池」的拥挤度，不是市场份额**：它衡量同源同品类的候选密度，
  所以跨品类比总分没有意义；它的作用是「同样 3% 佣金，候选池里堆得多的，不如堆得少的值得先做」。
  这是全篇最弱的一个代理指标，19.8 把它的口径从「整个品类」收窄到「同价位价格带」以恢复区分度。

**算分时机（19.6 补，同日）：**算式的主因子（佣金规模 + 佣金率）在采集阶段就齐了，
所以 `stage_collect` / 快照任务落完库**立刻算一次**，`stage_analyze` 再算一次把卖点因子加进来。
最初只放在 analyze 阶段是错的：那等于用最贵的一步（下载图片 + 调视觉模型）去决定一件
本来用佣金就能算清楚的事，而且库里 32 条商品一条分析都没有 → 一个分都没有，
刚做出来的选品分在界面上全是「未评分」。

落库与出口：分数与分项**分开两列**——`match_score`（供排序 / 阈值）与 `selection_detail`
（分项明细 + `version`，供 UI 展示依据）。明细**没有**塞进 `analysis_detail`：
选品分不是视觉分析的子字段，采集完就该有分，而那时 `analysis_detail` 还是空的。
落库走唯一的入口 `selection.apply()`（`product_ids=None` 即全表）：
分数没变且明细在库里的行不写，明细缺失的行即使分数没变也补写——所以回填是幂等且自愈的，
`POST /api/selection/rescore`（原图页工具栏「重算选品分」按钮）跑一次就等于完成迁移。
`_product_out()` 暴露 `match_score` + `selection`；原图页商品卡带分数徽标（悬停看分项依据）；
`GET /api/products?sort=score_desc` 按分排序，没算过分的沉底。
另两个出口：报告商品卡（`report._selection_text`）与竞品台账 CSV
（`exporter.SELECTION_LEDGER_COLUMNS`：选品分 + 选品分说明，说明列优先透传打分时记的 `note`，
免得分析师把「只由卖点算出的分」当成完整口径去比佣金）。

库内实测分布（32 条真实商品，回填后只带佣金口径）：头部 53 分、中位 22 分、长尾 0.7 分——
所以设置页提示里的建议阈值是「从 20 起试」，填 60 会把所有商品都筛掉。
（19.8 改口径前的旧分布是头 47.8 / 中位 17.0 / 长尾 0.3。）

### 19.7 已下线数据源的任务不再「静默失败」（2026-10-12）

苏宁下线（19.4）留下一类尾巴：`schedule_job` 表里 `params.source="suning"` 的**停用**任务。
它平时不跑，可一旦有人启用就会按排期反复失败，错误只落在 `last_error` 里——
列表上看不出「这个任务已经不可能成功了」。

`scheduler.retired_source(params)` / `check_source(params)` 两条规则：

- **不允许把任务启用到一个已下线/不存在的源上**（`create_job` 与 `update_job` 都校验，
  `ValueError` 里给出现在可选的源）；停用的任务允许留着老参数——改名字 / 停用 / 删除不该被卡住，
  否则连清理都做不了。
- **列表与「立即执行」都提前拦住**：`/api/schedules` 每条带 `retired_source`，页面标红
  「源已下线」；`POST /api/schedules/{id}/run` 直接 409 并说明怎么改，而不是发一次注定失败的请求。

这一条不是「顺手加的防御」：它修的是**同一个根因的第二个出口**——下线一个数据源时，
要同时清掉「默认值、前端引用、调度任务」三处引用，19.4 清了前两处，第三处只能靠这种兜底。

**后续（同日）：那条苏宁任务已从库里删除**（按 `retired_source()` 命中删除，不硬编码 id）。
当前 `schedule_job` 只剩一个停用的 `淘宝奢侈品采集`（`taobao_union`，参数缺 `category`，
跑起来会落到默认「女鞋」）。`retired_source` / `check_source` 这两条规则保留——它们防的是
「下一次下线数据源」时的同一类尾巴，不依赖这一条历史数据。

### 19.8 竞品密度：从「整个品类」收窄到「同价位价格带」（2026-10-12）

19.6 的拥挤度折扣按 (平台, 品类) 分组计数。问题出在真实工作流：一次采集通常只跑一个品类
（`--category 女鞋 --limit 20`），于是**同一次采集里每一件都拿到同一个折扣**——
折扣对「同品类里挑最值得做的几件」零区分度，而 19.6 自己也写明「跨品类比总分没有意义」，
等于这个因子在设计上就用不上。

改法：`selection.crowding_counts()` 改为数**同源、同品类、价格在 ±30% 内**的候选数
（`BAND_PCT`，含自己、最小 1）。价格缺失或 ≤0 的候选退回「同源同品类候选总数」口径
（信息更粗，但不会因为缺价就免折扣），明细里用 `inputs.crowding_basis`（`price_band` / `category`）
标明用了哪种口径，`inputs.category_candidates` 同时给出品类总数便于对照。`VERSION` 随之升到 3。

两个附带修正：

- **`apply()` 现在按 `VERSION` 判断是否重写明细**：以前只比分数，公式换了但分数恰好没变的行
  会一直留着旧版依据（`version` 字段形同虚设）。现在旧版本明细即使分数没变也重写。
- 同一 origin_id 跨天重采只算一件（取 collection_date 最新的一行），这条语义 19.6 就有，继续保留。

库内实测（32 条）：全部走 `price_band` 口径；分数中位从 17.0 升到 22.1、头部 53.0、长尾 0.7。
同一品类里价格带不同的商品现在分数不同（此前必然相同）。

### 19.9 阈值不再盲设：选品分分布 + 预览（2026-10-12）

19.6 把选品分做出来了，但消费它的 `min_match_score` 仍然只能盲设——19.6 自己也写
「设置页那句『先看原图页商品卡片的分』当时是空头支票」，那里只补上了「每张卡片有分」，
没回答「那我该填几」。填 60（旧算式的量级）在新算式下会把**所有**商品筛掉，
而这一步不报错，只是安静地一张图都不生。

补三件事：

- `selection.distribution(engine, threshold=None)`：按 (平台, origin_id) 去重取最新一行
  （与原图页列表口径一致），给出 min / p25 / 中位 / p75 / max / 均值、8 档直方图，
  以及可选的阈值预览「保留几件 / 占比」——保留数按全部商品算，因为没打分的商品同样会被跳过。
- `GET /api/selection/distribution?threshold=`：设置页读它；改阈值输入框时防抖重算，
  直接显示「当前阈值 20 会保留 20/32 件（63%）」。
- 原图页工具栏加「选品分 ≥」筛选（`GET /api/products?min_score=`，0 = 不筛），
  让分不再只是个展示用的徽标。

库内实测（32 条）：中位 22.8、p25 10.1、p75 30.2；阈值 20 保留 20 件（62.5%），阈值 50 只留 3 件。

### 19.10 热度快照真正跑通：位次口径此前是死的（2026-10-12）

19.6/19.9 都在选品侧。这一条补的是「什么在火」那条链：`product_snapshot` 库里是 **0 条**，
而把它打开后发现位次信号**结构性地永远不会触发**。

根因：`trend.make_points` 只在前后两轮 `rank_basis` 一致时才比较位次（刻意的，防榜单抖动），
而 `rank_basis` 只有已下线的苏宁适配器写过（`suning_source` 的 `heat_metrics`）；
现在在用的两个联盟源都只写各自的 `rank_type`（`union_hot` / `union_rank`），从没写进快照。
后果是三条升温信号里「位次前进」（文档自称「最可靠的代理」）恒不触发，看板只剩降价与评价数——
而看板的标题统计恰恰写着「位次门槛 ↑3」。

改法：写快照时由商品自己的 `rank_type` 补出 `rank_basis` 落进 `extra`
（源已自带 `rank_basis` 时用 `setdefault` 保留，苏宁的历史语义不变）。趋势模块不动——
「口径未知就不比位次」这条安全语义继续保留。

顺带修掉 `scheduler.ensure_default_snapshot_job` 与它自己 docstring 的矛盾：
docstring 说「已有任意快照任务就跳过」，代码却按**任务名**判断。按名字判断的两种坏结果都真实存在：
用户自己建的快照任务挡不住它（每次启动多一个重复任务，两个都去采女鞋），
而把默认任务改名或删掉，下次启动又会被重建。改成按**动作**判断。

实测（2026-10-12，淘宝客真实采集两轮）：落 39 条快照 / 29 个商品，全部 `rank_basis="union_hot"`；
`/api/trend/curves?category=女鞋` 返回 29 个商品、其中 10 个已有 ≥2 轮可算增量，
位次增量不再恒为 None（两轮相隔 2 秒、榜单自身抖出 ±3 位，也印证了 `MIN_RANK_GAIN=3` 这个门槛的必要性）。

### 19.11 选品推荐：先筛后排（2026-10-12）

19.6 之后选品分有了、19.9 之后有了分布与阈值，但**没有任何一处消费它去做取舍**——
分只是原图页上的一个徽标和一个筛选框。而选品分是连续量，真要回答「今天先做哪几件」不能
直接 `ORDER BY match_score DESC LIMIT 10`：库里实测排在前面的会是
京东那几条 50 分上下的商品，而它们的「佣金规模」是**累计评论数**乘出来的代理值；
奢侈品女鞋里 7 件年销量 0~29 的也都在 10 分上下，那是主因子按定义就记 0 分、
分数只剩佣金率撑着的商品。这些分在数学上没错，拿来分产能是错的。

所以新增 `hotshot/recommend.py` + `GET /api/recommendations` + 「选品推荐」页（`/pick.html`），
核心是**先过硬门槛、再在组内排序**：

| 硬门槛 | 挡掉的是什么 |
|--------|--------------|
| `unscored` | 还没算过分（缺数据，不是 0 分） |
| `no_commission` | 单件佣金或销量代理缺一个，主因子算不出来 |
| `scale_too_small` | 佣金规模 < `selection.SCALE_FLOOR`（¥100）= 主因子记 0 分 |
| `proxy_volume` | 销量用累计评论数代理（`revenue.scale_is_proxy`），与年销量不同量纲 |
| `below_floor` | 低于门槛（默认跟随设置页 `min_match_score`，`min_score` 可覆盖） |
| `no_selling_points` | 分析过但 `selling_points == []`：写不出文案 |

分组键是 **(平台, 品类)**，各组各自排序：两个源的销量口径不同，品类不同则价格带不同，
跨组比总分没有意义（这一点前端也直说，而不是假装能排）。输出三段：`items` 推荐、
`dropped` 落选（带与推荐线最后一名的分差 `gap_to_cut`，对应「换下一件」）、
`excluded` 被换下（每条带 reason + 人话说明）。

顺带把算式常量透出：`selection.distribution()` 现在一并返回 `weights` / `band_pct` /
`scale_range` / `rate_ceil` / `points_full`，选品推荐页的算式卡直接用它们渲染，
免得权重改了前端还显示旧值。

库内实测（60 件）：`taobao/女鞋` 45 → 10（33 件可用但落选、2 件规模太小）、
`taobao/奢侈品女鞋` 9 → 2、`jd/女鞋` 6 → 0（5 件代理口径 + 1 件规模太小）。

### 19.12 复核方式

```powershell
python -X utf8 -m unittest discover -s tests -t .   # 473 项，2026-10-12 全绿
```

选品推荐的回归用例在 `tests/test_recommend.py`（六条门槛各自分支、分组与不混排、
落选分差、重跑一致、只读不写库、空库与非法 limit、接口形状）。

新增回归用例 `tests/test_crawler.py::RegistryTest::test_no_module_defaults_to_a_retired_source`：
断言 `DEFAULT_SOURCE`、各编排入口与请求模型的 `source` 默认值、调度默认任务全部收敛到
`sources.DEFAULT_SOURCE`——防止再有人把某个已下线平台写回默认值。
