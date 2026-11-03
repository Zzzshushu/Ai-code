# 电商热点采集与 AI 生图（HotShot）

采集电商热门商品 → 下载主图 → 多模态大模型看图提炼卖点与爆款共性 → 批量生成营销场景图 → 质量闸门 → 人工审核 → 对比报告 + 打包导出。
另有独立于管线的「热度快照」定时任务：按销量序反复采集同一批商品并落时序数据，用来判断「什么在火」。

## 快速开始

依赖：Python 3.10+，`requests`、`pillow`、`sqlalchemy`、`numpy`；根目录 `.env` 配好 `IMAGE_API_KEY`，
以及至少一个联盟数据源的 AppKey（京东联盟 / 淘宝客，参考 `.env.example`）。

```powershell
# 首次：建虚拟环境 + 装依赖（langgraph / opencv 可选，缺了会自动降级）
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # 填 IMAGE_API_KEY

# 全流程（逐商品生图）：采集 -> 图片 -> 视觉分析 -> 品类共性 -> 生图 -> 质检 -> 报告
python -X utf8 -m hotshot.cli --source jd_union --limit 5 --category 女鞋 --scenes home,studio

# 淘宝客（官方物料搜索：带到手价 / 年销量 / 佣金率，选品信息最全）
python -X utf8 -m hotshot.cli --source taobao_union --limit 5 --category 女鞋

# 借鉴式创作：给一句需求描述，整批参考图拼网格后按「描述 + 爆款共性」再创作
python -X utf8 -m hotshot.cli --source jd_union --limit 10 --category 女鞋 --style-desc "厚底休闲女鞋，ins 简约风"

# 强制重跑视觉分析（注意：会让生图缓存全部失效）
python -X utf8 -m hotshot.cli --source jd_union --limit 5 --reanalyze

# 重新检测并擦除参考图上的包装文字（换了擦除算法后用）
python -X utf8 -m hotshot.cli --source jd_union --limit 5 --reclean

# 按需开启擦字（默认关：借鉴式创作原图只作参考，不需要擦字；严格保真时才开）
python -X utf8 -m hotshot.cli --source jd_union --limit 5 --clean-text

# 断点续跑：上次中断的任务从断点继续（生图很贵，已生成的缓存会直接复用）
python -X utf8 -m hotshot.cli --resume last
```

`--source` 只能填**已注册**的数据源，注册表当前只有两个：`jd_union`、`taobao_union`
（`hotshot/sources/__init__.py` 的 `REGISTRY`）。不传 `source` 时用 `sources.DEFAULT_SOURCE`
兜底（当前 = `taobao_union`，因为它是注册表里唯一能按关键词出量的源）。
苏宁易购 2026-10-12 已彻底下线；`dangdang` / `selenium` / `pdd_union` / `csv` 的适配器代码
都还在，但没注册进去，现在从 CLI 和页面都选不到（见「已知限制」第 1 条）。

**热度快照没有 CLI 入口**：在「定时任务」页建一个「快照」类型的任务（或点它的「立即执行」），
按销量序采集并落 `product_snapshot`——攒够两轮，就能在「热度曲线」页看升温拐点。

产物：

| 路径 | 内容 |
|------|------|
| `output/report.html` | 左右对比报告（原图 / 生成图 / 卖点 / 提示词 / 质量分） |
| `output/products/<商品id>/` | 下载并归一化后的商品图 + 缩略图 |
| `output/gen/` | 生成图（含 `cache/` 缓存，命中不重复计费） |
| `hotshot.db` | SQLite：商品 / 图片资产 / 生图产物 / 时序快照 / 元素分析 / 阶段日志 |

场景可选：`home` 家居、`studio` 高级影棚、`white` 纯白底、`outdoor` 户外、`festival` 节日、`lifestyle` 生活方式。默认由视觉模型按商品图自动挑选（`--auto-scene` / 页面开关），关掉后可手动指定。
（这条提示词里带字面 JSON 示例，占位符替换走 `vlm._render_template()`，**不要改成 `str.format()`**：
`{}` 会和 JSON 花括号冲突，曾导致 `genimage` 整阶段失败、一张图都产不出来。坏了自己跑
`python -X utf8 mini/check_scene_choice.py` 看一眼。）

## 管线阶段

```
collect         images                  analyze            trend              genimage          review          report        export
数据源取商品 →  下载+校验+归一化+擦字 → 多模态看图写卖点 →  品类爆款共性分析 →  批量生图        →  质量闸门     →  对比页   →  打包已审核产物
(可插拔)        (落盘+指纹+干净参考图)  (结构化 JSON)      (同源塌缩 + VLM)   (缓存 / 质检)    (亮度/纯色)      (落库)       (zip+清单)
```

- 通用爬虫模块：`hotshot/crawler.py` —— 浏览器 UA 池随机轮换 / Cookie 注入 / 代理 IP 池 /
  按域名限速加抖动 / 指数退避重试（认 `Retry-After`）/ 风控页识别 / robots.txt 校验；
  数据源适配器只负责解析页面，不重复实现这些能力
- 可插拔数据源：`hotshot/sources/`，实现 `fetch(limit, category) -> list[NormalizedProduct]` 并注册即可
- LangGraph 编排：`hotshot/graph.py`，collect→images→analyze→trend→genimage→review→report→export 线性 DAG；单阶段失败记录后不中断（与顺序版一致），`pipeline.run(orchestrator=...)` 可切换
- 多 agent 编排：`hotshot/agents/`，`SupervisorAgent` 用文本模型规划并派发 8 个专职 worker agent（采集/图片/分析/趋势/生图/质检/报告/导出），worker 复用 `pipeline.stage_*` 并回报摘要；`--orchestrator agents` 启用，模型不可用时自动降级为顺序执行
- 爆款元素看板：`hotshot/elements.py` 逐图抽取 8 维元素（配色/鞋型/鞋头/鞋底/材质/装饰/穿脱/风格），聚合「爆款共同点」，并评估每个爆款元素是否适合加到某张原图上；页面入口在顶部导航「爆款元素」，提供「一键采集并分析」（自选采集数量，采集→下载图→逐图分析自动完成）
- 闸门回绕重生：质量闸门拦下产物时走 `review → regen → review`，按闸门给的原因改写提示词重出一版（旧产物标 `superseded` 不再展示），轮数由 `--max-rewind` 控制（默认 1）
- 断点续跑：每跑完一个阶段把 ctx 快照写入 `pipeline_checkpoint`；CLI `--resume last`、接口 `POST /pipeline/resume/{trace_id}`，原图页出现「↻ 续跑未完成」按钮
- 借鉴式创作出图：多张采集图自动拼成一张参考网格，`爆火共性 + 用户描述`合成一条「再创作」提示词；每轮按出稿数出总图，不再按商品逐个出图
- 生图缓存键：`sha256(模型 + 尺寸 + 提示词 + 参考图指纹)`，重复跑不再计费
- 有擦除版参考图时优先用它，缓存键额外加 `clean:` 前缀
  （感知哈希对小块文字不敏感，实测同一张图擦除前后 phash 相同，不加前缀会误命中旧产物）
- 视觉分析结果**默认复用**：模型输出每次都会漂移，重跑会导致提示词变化、缓存全失效
- 两条出图路径：**逐商品**（商品 × 场景 × 变体，默认）与**借鉴式创作**（给了 `--style-desc` 且 `--creative` 开时启用：整批参考图拼成一张网格，按「用户描述 + 爆款共性」出总图，不再逐商品出图）
- 运行可中止：原图页「停止采集/生图」给当前运行发取消令牌（`hotshot/cancellation.py`），当前阶段收尾后不再进入后续阶段；已产出内容与断点都保留，可续跑
- 热度快照不在这条链上：`hotshot/snapshot.py` 由定时任务单独驱动（采集 → 可选补价 → 落快照），不分析、不生图、不调模型
- 数据清理：`hotshot/cleanup.py` 删商品时连带删磁盘图片、快照、元素、已生成产物；删前先 preview 会删多少，文件路径必须落在工作区内才删
- 细分品类与性别：`hotshot/categories.py` 用关键词从标题识别鞋型（老爹鞋 / 乐福鞋 / 洞洞鞋…）与适用性别，原图页按此筛选；不用模型，快且不受抖动影响

## 当前状态

| 环节 | 状态 |
|------|------|
| 采集（京东联盟 `jd_union`） | ✅ **可用（当前注册表中的两个源之一）**：走已开通的 `jd.union.open.goods.rank.query` 联盟实时热销榜（`RankGoodsReq` 包装键首字母必须大写）。`rankId=200008`「时尚生活」实测含鞋（一页 20 条约 9 条），字段带到手价 / 基准价 / 评论数 / 好评率 / 佣金比例；品类按标题粗筛。注意：按关键词搜的 `jd.union.open.goods.query` 在本应用**未开通**（真网关 `403 无访问权限`，控制台列表里也没有），别再用它 |
| 采集（淘宝客 `taobao_union`） | ✅ **可用（当前注册表中的两个源之一）**：2026-10-09 权限包 `27939` 下发后实测跑通。关键坑：27939 覆盖的是**升级版**接口 `taobao.tbk.dg.material.optional.upgrade`，调旧版 `.optional` 仍返回 `code=11 isv.permission-api-package-limit`（别被这个码误导成「没权限」）。返回是嵌套结构（`item_basic_info` / `price_promotion_info` / `publish_info`），带到手价、`tk_total_sales`、`annual_vol`（年销量）、佣金率、推广链接；`item_id` **每次调用都变**，故身份用「标题+主图」哈希（`tb-…`） |
| 采集（其余 4 个适配器） | ⚪ **代码在、未注册**（2026-10-10 起）：`dangdang`（当当榜单，仅图书，封面 150×150 低于生图下限）、`selenium`（浏览器渲染，京东会强制登录）、`pdd_union`（骨架，缺多多进宝权限）、`csv`（商品清单，**唯一不需要任何资质**的兜底通道）。四者都不在 `REGISTRY` 里，`get_source()` 硬编码只认两个联盟源，因此 CLI / 页面一律回「未知或已下架数据源」——见「已知限制」第 1 条 |
| 采集（苏宁易购） | ⚫ **已彻底下线**（2026-10-10 移出 `REGISTRY` → 2026-10-12 清理完残留）：`hotshot/sources/suning_source.py` 与它的用例还在仓库里，但已不可达——默认值 / 借鉴式创作 / 调度任务 / 前端引用全部改完（见「已知限制」第 5 条） |
| 图片下载清洗 | ✅ 可用 |
| 多模态看图分析 | ✅ 可用（`Qwen/Qwen3-VL-30B-A3B-Instruct`，约 7 秒） |
| 批量生图 | ✅ 可用（默认 `Qwen/Qwen-Image` 文生图，约 12~21 秒/张；更快的备选 `Tongyi-MAI/Z-Image-Turbo` 约 4.5 秒）。**图生图 `Qwen-Image-Edit` 系列 2026-10-08 起在网关上完全无响应**，已从模型下拉剔除；参考图当前进不去生图模型，见下方实测结论 |
| 品类爆款共性（trend 阶段） | ✅ 可用：`trend.analyze_and_save()` 把一组同品类爆款图交给视觉模型提炼共性、落盘 `data/trends/trend_<品类>.json`，`trend.load()` 默认复用（`--trend-force` 重跑），结果注入生图提示词。⚠️ 这两个函数 2026-10-09 曾被整段冲掉（模块被改写成热度曲线），`stage_trend` 与 `GET /api/trend` 直接报 `AttributeError`；2026-10-12 已恢复并补回归用例 |
| 热度快照 / 热度曲线 | ✅ 可用（2026-10-12 真正跑通）：定时任务按 `snapshot` 类型采集（`hotshot/snapshot.py`，可选补价，落 `product_snapshot`），「热度曲线」页读快照算升温拐点（位次前进 ≥ 3 位 / 评价数上升 / 降价，三条可解释信号）。**位次信号此前是死的**：趋势只在两轮 `rank_basis` 一致时比位次，而两个联盟源都不写这个字段（历史上只有已下线的苏宁写过），于是只剩降价/评价数——已在写快照时用 `rank_type` 补上 |
| 借鉴式创作 | ✅ **可用**（2026-10-12 修好）：填了需求描述并勾选借鉴式创作时，参考图直接取自本轮选中的数据源（`pipeline.py` / `graph.py` / `agents/supervisor.py` 里原来那处强制 `source="suning"` 已删除），并用本轮爆款图重新提炼共性 |
| 包装文字擦除 | ⚪ 默认关闭：借鉴式创作下原图仅作参考，无需擦字；需要严格保真时用 `--clean-text` 开启 |
| 质量闸门 | ✅ 基础版（尺寸 / 亮度 / 纯色黑图检测） |
| 人工审核 / 导出 | ✅ 可用：产图页通过/驳回（带备注）+ 单张下载 + 按条件打包 zip（含清单与溯源链接） |
| 成本熔断与告警 | ✅ 可用：每日张数/金额上限（`IMAGE_DAILY_LIMIT` / `IMAGE_DAILY_COST_LIMIT`）+ 生图 QPS 限速 + 连续失败/402 熔断；原图页「预算与告警」面板可查看、确认、重置 |
| LangGraph 编排 / 多 agent | ✅ 已上：线性 DAG（`hotshot/graph.py`，阶段函数作节点）+ `SupervisorAgent` 与 8 个专职 worker（`hotshot/agents/`）；`--orchestrator` 可选 `auto` / `langgraph` / `sequential` / `agents`，依赖缺失自动回退顺序执行 |
| 闸门回绕重生 | ✅ 可用：质量闸门拦截 → 改写提示词重出一版（`review→regen→review`，默认 1 轮，`--max-rewind` 可调） |
| 断点续跑 | ✅ 可用：阶段级断点（`pipeline_checkpoint`），CLI `--resume`、`POST /pipeline/resume/{trace_id}`、页面一键续跑 |
| 运行取消 | ✅ 可用：原图页「停止采集/生图」发取消令牌（`hotshot/cancellation.py`），当前阶段收尾后不再进入后续阶段；已产出内容与断点保留 |
| 数据清理 | ✅ 可用：删单个商品（`DELETE /api/products/{id}`，先 `delete-preview` 看会删多少）与按类目 / 「没有图」批量清（`POST /api/products/purge`，必须 `confirm=true`）；DB 行与磁盘文件一起删，路径越界拒绝 |
| 原图页筛选 | ✅ 可用：品类 / 细分品类 / 性别 / 排序 / 只看有图；默认挡掉「只有榜单数据、没下载过图」的商品（快照任务会不断产生这类行） |
| 爆款元素看板 | ✅ 可用：逐图抽元素 + 聚合爆款共同点（`hotshot/elements.py`）+ 原图适配性评估（评分/理由/整体建议）；后台任务逐图分析，页面「爆款元素」入口 |
| 提示词模板 | ✅ 可用：`prompt_template` 表 + 模板页（增删改/启停/预览）；生图按「类目+场景 > 类目 > 场景 > 通用」命中并覆盖内置模板，未命中自动回退 |
| 定时任务 | ✅ 可用：间隔 / 每天定点，两类动作 —— `pipeline`（跑管线）与 `snapshot`（攒热度快照）；页面可启停、立即执行；`SCHEDULER_ENABLED=0` 关闭。**指向已下线数据源的任务**会被标红「源已下线」，启用与立即执行都会被拒绝并提示可选的源（见「已知限制」第 5 条） |
| 成本与缓存指标 | ✅ 可用：`GET /api/costs` 给出累计/今日花费、缓存命中率、按模型/场景花费、近 7 日走势，原图页侧栏卡片展示 |
| 设置页 / 平台开关 | ✅ 可用：数据源暂停与恢复（风控自动暂停也记在这里）、运行默认值、预算与限流、选品阈值、自定义敏感词；**设置页的值优先于 `.env`**，没动过的项自动回退 |
| 内容安全 | ✅ 可用：内置违禁词 + 自定义词；提示词命中 → 拦截该次生图（不调模型、不花钱）并告警，商品标题命中 → 只告警不丢商品 |
| 佣金接入（选品算账） | ✅ 新增（2026-10-12）：`hotshot/revenue.py` 把两个联盟源写进 `heat_metrics` 的佣金字段归一化成「单件佣金 / 佣金率 / 佣金规模」，原图页新增「佣金规模」「佣金率」两个排序并逐条显示算账明细。此前这些字段只有采集层与测试在读，产品层一处没用 |
| 选品分（可解释算式） | ✅ 新增（2026-10-12）：`hotshot/selection.py` 把「这件货值不值得投产能去推」算成 0-100 分 = `佣金规模(0.65) + 佣金率(0.20) + 卖点丰富度(0.15)`，再乘竞品密度折扣（同源同品类里 **±30% 价格带**内的候选越多越低；缺价的退回整个品类口径）。缺数据的因子**剔除并按比例摊回权重**（数据缺失 ≠ 货不好），分项与折扣全部落库 `selection_detail`。**旧算式 `60 + 8 × 卖点数` 已废弃**：它只数卖点、不看钱，且跟着模型输出漂移（同一件货重跑一次分就变） |
| 选品分不依赖视觉分析 | ✅ 新增（2026-10-12）：主因子（佣金规模 + 佣金率）在采集阶段就齐了，所以 `stage_collect` **落完库立刻算分**——选品结论不必等到「下载图片 / 调模型看图」之后。分析阶段再算一次，把卖点因子加进来。回填入口：「原图页」工具栏的**重算选品分**按钮 / `POST /api/selection/rescore`，纯读库算分、不调模型、不花钱、幂等 |
| 选品分展示 / 排序 | ✅ 新增（2026-10-12）：`GET /api/products` payload 带 `match_score` + `selection` 明细；原图页商品卡带蓝色徽标（悬停看分项依据），排序新增「选品分 高→低」；还没算过分的是 `None` 不是 0 分，排序时沉底 |
| 选品阈值 | ✅ 可用：`min_match_score`（设置页可改），选品分低于该阈值的商品直接跳过生图。库里 60 件实测分布：头部 ~65 分、中位 ~23 分、长尾 1 分以下（所以阈值建议从 20 起试，60 会把商品全筛掉） |
| 选品推荐（先筛后排） | ✅ 新增（2026-10-12）：`hotshot/recommend.py` + `GET /api/recommendations` + 「选品推荐」页（`/pick.html`）。选品分是连续量，直接按分排序会把「佣金缺失 / 规模小到主因子记 0 分 / 评论数代理销量 / 分析过但零卖点」四类顶到前面——分数在数学上没错，拿来分产能却是错的。所以先过 6 条硬门槛、再在组内排序：每条带「为什么推荐」，落选带与推荐线的分差，被换下带原因；按 (平台, 品类) 分组各自排（销量口径与价格带不同，跨组比分没有意义） |
| 测试 / 部署 | ✅ `tests/`（标准库 `unittest`，508 项全绿）+ `docs/DEPLOY.md` + `deploy/bootstrap.sh` + `requirements.txt` / `Dockerfile` / `docker-compose.yml` |

### 已知限制（2026-10-12 复核）

1. **注册表只剩两个联盟源，其余适配器整体不可达**。`hotshot/sources/__init__.py` 的
   `REGISTRY = ("jd_union", "taobao_union")`，而 `get_source()` 是硬编码的两分支 +
   `KeyError`，没有「注册即生效」的动态查找。后果是 `dangdang` / `selenium` /
   `pdd_union` / `csv` 的代码与测试都还在，却从 CLI、页面、调度任务里全都选不到。
   其中 `csv`（商品清单）曾是不需要任何资质的兜底通道，**2026-10-12 已确定不恢复**
   （采集统一走两个官方联盟源）；`selenium`（搜索页被风控时的备用采集方式）是否恢复仍待定。
2. **`sort` / `with_price` 两个参数现在是空转**：唯一实现 `fetch(sort=)` 与 `fill_prices()`
   的苏宁适配器已下线，两个联盟源都不支持。传了不报错，只是不生效
   （`hotshot/snapshot.py` 与 `sources.accepts_kwarg()` 的注释里都写明了）。
3. **生图只有文生图**：参考图进不去生图模型（`Qwen-Image-Edit` 系列在网关无响应），
   所以「保商品外观的换场景」目前只能靠提示词约束 + 人工审核兜底。
4. **`.env.example` 的 `IMAGE_MODEL` 曾指向不可用模型**（`Qwen/Qwen-Image-Edit-2509`），
   已改成 `Qwen/Qwen-Image`；`config.py` 的内置默认本来就是 `Qwen/Qwen-Image`。
5. **库里可能残留上线前存过的配置**：`app_setting.default_source` 一旦有值就会盖掉代码默认
   （2026-10-12 实测当前库里没有这条）。`schedule_job` 里那条 `source="suning"` 的
   `苏宁热度快照（女鞋 Top100）` **已于 2026-10-12 删除**；另一条名不副实的
   `淘宝奢侈品采集`（名字说奢侈品，参数却是淘宝客 + 缺 `category`，而且设成**每 5 分钟**跑一次）
   已同日更正为默认配置：`每日热度快照（女鞋 Top100）` / 淘宝客 / 女鞋 / limit 100 /
   每天 10:00 与 22:00，**保持停用（enabled=0）**，要不要按排期跑由使用者决定。
   若以后再有指向已下线源的任务，它不会再「静默失败」：「定时任务」页会标红「源已下线」，
   启用会被拒绝并提示可选的源，点「立即执行」也会在花请求之前就被拦住
   （`hotshot/scheduler.py::retired_source`）。

### 数据源合规结论（重要）

实测结论：**主流电商站点无法合规自动采集**，原因是 JS 渲染 + 反爬：

| 站点 | 结果 |
|------|------|
| 拼多多 `mobile.yangkeduo.com` | robots 全站 `Disallow: /` |
| 慢慢买 `manmanbuy.com` | robots `User-agent: *  Disallow: /` |
| 京东列表页 / 搜索页 | 纯 HTTP 返回风控验证页；改用 Selenium 自动化浏览器 + 登录 Cookie + 登录用户目录，2026-10-06 复测仍被弹回登录页 |
| 淘宝搜索 | 需登录 + 反爬 |
| 苏宁搜索页 `search.suning.com` | ⚫ **已下线**（2026-10-10 移出 `REGISTRY`，2026-10-12 清理完所有引用）。历史结论：服务端渲染、可稳定采集商品大图，2026-10-07 实测 5/5 出图（800×800，46KB~527KB，含斯凯奇/耐克）；详情页 `product.suning.com/...` 会撞登录墙，但采集只读 `search.suning.com/{关键词}/` 列表页，全程不碰详情页。适配器与用例仍在仓库里，仅作参考 |
另外补了「空页面」闸门：搜索页解析到 0 个 `product-box` 时 `fetch()` 直接抛 `CrawlBlocked`，不再静默返回空列表（否则页面结构变了或撞风控，会和「这个关键词没货」混为一谈）。判定依据是**解析不到商品块**，不是「页面含登录/扫码字样」——苏宁搜索页导航栏本来就有登录、扫码、passport（实测分别出现 7 / 2 / 8 次），按特征词判会把正常页面误杀。
| 什么值得买 / 中关村在线 | 页面均为 JS 渲染，静态 HTML 无商品图 |
| 当当榜单 | ✅ 服务端渲染，robots 未禁止（仅图书） |

**当前结论（2026-10-12 复核）**：可选采集通道只有两个官方联盟源——京东联盟与淘宝客。
它们不受网页反爬影响，字段也最全（到手价 / 销量 / 佣金比例 / 推广链接），
是现在唯一注册进 `REGISTRY` 的两个源（`sources/jd_union_source.py` 走 `api.jd.com/routerjson`，
MD5 签名已对真网关实测通过；`taobao_union_source.py` 走权限包 `27939` 的升级版物料搜索）。
代价是**必须有资质**：京东联盟这边本应用只开通了 `jd.union.open.goods.rank.query`（实时热销榜），
按关键词搜的 `jd.union.open.goods.query` 仍是 `code=403 无访问权限`。

网页 / 浏览器适配器（苏宁搜索页、当当榜单、Selenium 京东搜索页）现在**都不在注册表里**
（苏宁 2026-10-12 起更是彻底下线），连「不需要任何资质」的 `csv` 商品清单通道也不在 ——
也就是说**目前没有免资质的采集入口**，而这些适配器的代码与测试都还完整（详见「已知限制」第 1 条）。
多多进宝（`pdd_union`）已接代码但缺权限：真网关实测返回 `clientId不正确`，需 open.pinduoduo.com 的权限。

采集报错命中「风控 / 访问频繁 / 验证码 / 滑块 / 403 / 429」时，管线会**自动暂停该数据源**并写一条
`risk` 告警（避免反复撞风控），确认原因后到「设置 → 数据源」点「恢复」即可继续跑。

### 爬虫模块（`hotshot/crawler.py`）

采集层的通用能力集中在这里，数据源适配器只负责解析页面：

| 能力 | 做法 |
|------|------|
| 伪装 User-Agent | 内置 Chrome / Edge 真实 UA 池随机轮换（`CRAWLER_UA` / `SELENIUM_UA` 可固定） |
| Cookie | `CRAWLER_COOKIES` / `CRAWLER_COOKIE_FILE`（`"k=v; k=v"` 或 JSON），兼容旧 `SELENIUM_*` |
| 代理 IP 池 | `CRAWLER_PROXY` / `_LIST` / `_FILE`，轮换取用、失败自动换 IP，全部失败后重置再试 |
| 限速 | 按域名独立最小间隔（默认 2s）+ 随机抖动，模拟人工节奏而不是固定节拍 |
| 重试 | 指数退避；429 / 503 先按 `Retry-After` 等待再试 |
| 错误分类 | `CrawlNetworkError` / `CrawlHttpError` / `CrawlBlocked` / `CrawlRobotsDenied` |
| 风控识别 | 页面命中「访问频繁 / 安全验证 / 验证码」等特征即判被拦截，抛 `CrawlBlocked` → 管线自动暂停该数据源 |
| robots.txt | 页面请求默认校验并按域名缓存；站点未声明规则时按可访问处理（与历史上苏宁的处理一致）；图片等静态直链跳过校验 |

`GET /api/crawler/status` 返回当前策略与最近风控记录，设置页「数据源」区块下方有对应展示。
注册表里现在只有两个联盟源（走 HTTP API），但**图片下载（`imageops.py`）与淘宝客请求仍经过这一层**，
所以 UA / 限速 / robots 这些配置依然生效（`CRAWLER_*`）。

浏览器采集源（`--source selenium`）**已不在 `REGISTRY` 里**（2026-10-10 起），
原实现的行为留档备查：`jd` 会提示「自动化浏览器被强制登录」，
`taobao` / `pdd` 因 robots 全站禁止被 `available()` 直接拦截（合规约束：不用登录态绕过 robots）。

浏览器源取登录态的做法（当前选不到该数据源，同样留档备查）：

1. `python -X utf8 mini/export_cookies.py --site jd` → 弹出真实浏览器，手动登录（验证码/扫码）后回终端按回车；
2. 脚本把该域 Cookie 写到 `data/cookies/jd.json`（已加进 `.gitignore`），并打印可粘贴的 `k1=v1; k2=v2` 一行；
3. `.env` 里填 `SELENIUM_COOKIE_FILE=data/cookies/jd.json`，或把那一行贴给 `SELENIUM_COOKIES=`。

不导 Cookie 也行：`SELENIUM_HEADLESS=0` + `SELENIUM_USER_DATA_DIR=.selenium_profile` 登录一次，
登录态留在浏览器用户目录里，后续直接复用。
**关于 `pt_key` / `pt_pin`**：那是老版京东的登录 Cookie；2024 年后新账号发的是
`thor` / `flash` / `light_key` / `pin`，浏览器里根本没有 `pt_pin` —— 导出脚本已兼容两代命名。
（京东搜索页对自动化浏览器仍会强制登录，Cookie 对此无效，见「数据源合规结论」。）

### 商品清单通道（`csv`，不需要任何资质）——已确定不启用

联盟接口（淘宝客 `27939`「商品物料获取」等）审批周期不可控时，原本的兜底思路是用清单把全流程跑通：

1. 在任意后台挑好货，选中复制 → `python -X utf8 mini/text_to_csv.py --clipboard` **预览**，
   确认无误后加 `--write` 追加进 `data/products.csv`（自动跳过重复行）；
2. 也支持 `--file 粘贴.txt`、`--text "…"`，或直接把内容粘到标准输入；
3. 输入形态随便：Tab 分隔的表格（有表头按表头认列，没表头按顺序猜）、
   每块一个商品的分块文本、或者一行一个图片链接的纯图片列表；
4. 图片地址会自动去掉 alicdn 压缩后缀还原成大图，站点按域名猜，
   类目按标题里的「女 / 男 / 童」猜（都可用 `--category` / `--out` 覆盖）。

表头：`category,title,price,image_url,url,shop,site`。文件不存在 / 只有表头 / 没有数据行，
Web 下拉框与 CLI 都会给出可直接照做的中文原因，不会静默失败。原本的用法是
写完把数据源选成「商品清单」（`--source csv`）试跑——

> ⚠️ **已确定不启用**（2026-10-10 移出 `REGISTRY`；2026-10-12 确认不恢复）：
> `csv` 不会再注册回去，`--source csv` 与页面下拉框都取不到它，采集统一走两个官方联盟源。
> 上面这套说明与 `mini/text_to_csv.py`、`data/products.csv` 仍留在仓库里（清单文件当前只有表头），
> 但不再作为管线的采集入口——另外它也拿不到佣金 / 销量字段，撑不起「算账选品」（见「已知限制」第 1 条）。

### 佣金接入与选品算账（`hotshot/revenue.py`）

两个联盟源在采集时就把佣金字段写进了 `product_item.heat_metrics`（JSON 列），
但在此之前**全项目只有采集层与测试在读它**，产品层（排序 / 看板 / 报表）一处没用——
等于佣金白采了。2026-10-12 起 `hotshot/revenue.py` 是唯一读取点：

| 指标 | 淘宝客 `taobao_tbk_upgrade` | 京东联盟 `jd_union_rank` |
|------|------------------------------|---------------------------|
| 单件佣金（元） | `commission_amount` | `commission` |
| 销量代理 | `annual_vol_num`（年销量，「6万+」解析而来） | `comments`（累计评论数） |
| 佣金率 | `commission_rate` **÷100** 才是百分比 | `commission_share` 本身就是百分比 |

- **佣金率的单位是反算出来的，不是猜的**：用库里全部 32 条商品校验
  「单件佣金 ÷ 价格 × 100 == 归一化佣金率」，淘宝客 26/26、京东 6/6 全部吻合，
  最大偏差 < 0.05 个百分点（来自金额四舍五入到分）。换算表是 `RATE_DIVISORS`，
  改它之前请重跑同样的校验。
- **原图页新增两种排序**：`revenue_desc`（佣金规模 = 单件佣金 × 销量代理）与
  `rate_desc`（佣金率，不依赖销量字段，所以能排的商品更多）。
- **落到三处出口**：原图页（排序 + 每条明细）、报告页商品卡（`report._commission_text`）、
  竞品台账 CSV（`exporter.REVENUE_LEDGER_COLUMNS`）。台账那列由 `build_ledger_rows`
  从 `heat_metrics` 自动摊平，`mini/build_ledger.py` 只负责多查一列。
- **原图页可按平台筛选**（`/api/platforms` + `platform=` 参数）：佣金规模只在同源内可比，
  所以这个筛选是用对那个排序的前提。
- **⚠️ 跨源别直接混排**：京东不返回销量，只有累计评论数，乘出来的是代理估计值
  （实测 adidas 一条：5 万评论 × ¥6.38 = ¥31.9 万，看着像年收入但并不是）。
  所以每条都带 `volume_basis` 与 `scale_is_proxy`，页面会把这种情况标成「代理口径」，
  排序项也注明「同源内可比」。
- **⚠️ JSON 列经裸 SQL 出来是字符串**：`mini/build_ledger.py` 用 `text()` 查数据，SQLAlchemy
  不会替它反序列化，`heat_metrics` 到手是 str——而 `revenue` 最初只认 dict，于是**台账的佣金列
  一直整列空白**（页面正常、测试全绿，只有导出的 Excel 是空的）。2026-10-12 已在 `_as_dict()`
  补上解析，并在 `tests/test_ledger.py` 锁「文本与 dict 两种输入结果一致」。

### 选品分：可解释、可复现（`hotshot/selection.py`）

`min_match_score` 阈值需要一个分，但这个分以前是 `pipeline` 里的一行
`60 + 8 × 卖点个数`：它只回答「模型从图里数出了几个卖点」，跟「推这件货能不能赚钱」无关，
而且卖点条数跟着模型每次输出漂移——等于拿一个会飘的值去卡一条固定的线。
更糟的是 `match_score` 从没出现在前端，**那个阈值一直是盲设的**。现在：

```
选品分 = 100 × Σ(权重 × 因子分) ÷ Σ(权重) × 竞品密度折扣
         佣金规模 0.65   单件佣金 × 销量代理；log 饱和：100 元记 0 分、10 万元记满分
         佣金率   0.20   归一化后的百分比；log 饱和：0% 记 0 分、20% 记满分
         卖点丰富度 0.15 条数 ÷ 5（沿用旧算法的上限，但降权为次因子）
         竞品密度折扣 = 1 ÷ (1 + log10(同价位竞品数))      1 件 → 1.0，10 件 → 0.5
```

- **只用确定性字段**：同一件货重算分数不变（`selection.score()` 是纯函数，无 IO、无模型）。
- **算分时机**：`stage_collect`（含快照任务）落完库立刻算一次——选品结论必须在「下载图片 /
  调模型看图」**之前**就拿到，否则就是拿最贵的一步去决定一件本来用佣金就能算清楚的事；
  `stage_analyze` 再算一次，把卖点因子加进来。
- **写在两列**：`match_score`（分数，供排序与阈值）+ `selection_detail`（分项明细，供 UI）。
  明细没有塞进 `analysis_detail`：选品分不是视觉分析的子字段，采集完就该有分，而那时
  `analysis_detail` 还是空的。产品层读的是新列（`_product_out().selection`）。
- **回填是幂等的**：`POST /api/selection/rescore`（原图页工具栏「重算选品分」按钮）走全表重算，
  分数没变不写库；明细缺失的老数据即使分数没变也会补写，所以「跑一次按钮」就等于迁移。
- **缺数据剔除而不计 0**：某因子没输入（源不返回佣金 / 这件货还没分析）时，该因子从加权里剔除、
  权重按比例摊回其余因子——数据缺失不等于货不好。被剔除的因子名进 `missing`，页面会显示。
  `selling_points=None`（没分析过）与 `[]`（分析过但没提炼出卖点）严格区分。
- **竞品密度按「同源同品类 ±30% 价格带」数，不是整个品类**：一次采集通常只跑一个品类
  （`--category 女鞋`），若按整个品类计数，同一次采集里**每一件**都拿到同一个折扣、对
  「同品类里挑最值得做的几件」零区分度。收窄到价格带后才真正随商品变化（缺价的商品退回
  品类口径，明细里 `inputs.crowding_basis` 会写明用的是哪种）。它仍是全篇最弱的代理指标：
  衡量的是「我们候选池」的拥挤度而非市场份额，跨品类比总分没意义，将来有真实竞争度数据应优先替换。
- **分项带版本**：`selection_detail.version` 标明用的是哪版算式，原图页商品卡悬停可见、
  报告卡与台账 CSV 都带。
- **实测分布**（库里 60 件真实商品）：头部 ~65 分、中位 ~23 分、长尾 0.3 分。
  所以设置页提示的建议阈值是「从 20 起试」——填 60 会把所有商品都筛掉。
- **四个出口**：`GET /api/products`（payload 带 `match_score` + `selection` 明细，另加
  `sort=score_desc`）、原图页商品卡徽标（悬停看分项依据）、报告卡（`report._selection_text`）、
  竞品台账 CSV（`exporter.SELECTION_LEDGER_COLUMNS`：选品分 + 选品分说明，说明列透传缺数据口径）。
  还没算过分的是空值而不是 0 分，排序时沉底。
- **阈值不再盲设**：`GET /api/selection/distribution?threshold=` 给分布（min/p25/中位/p75/max + 8 档直方图、
  以及算式常量 `weights` / `band_pct` / `scale_range` / `rate_ceil`）与阈值预览（「这个阈值会保留几件」）。
  设置页在阈值输入框下面直接显示「当前阈值 20 会保留 N/M 件（xx%）」，改数字即时重算；
  原图页工具栏也有「选品分 ≥」筛选（`/api/products?min_score=`，0 = 不筛），
  没算过分的不算达标——和生图阶段的跳过判定一致。

### 选品推荐：先筛后排（`hotshot/recommend.py`）

选品分回答「这件货值多少分」，推荐回答「那今天先做哪几件」。差别在**先筛后排**：
分数是连续量，直接 `ORDER BY match_score DESC LIMIT 10` 会把四类候选顶到前面——
它们的分数在数学上没错，但拿来分产能是错的：

| 硬门槛 | 挡掉的是什么 |
|--------|--------------|
| `unscored` | 还没算过分（缺数据，不是 0 分） |
| `no_commission` | 单件佣金或销量代理缺一个，主因子算不出来，剩下的分只由次要因子摊回 |
| `scale_too_small` | 佣金规模 < ¥100（`selection.SCALE_FLOOR`）：主因子按定义就记 0 分，分数只剩佣金率/卖点撑着 |
| `proxy_volume` | 销量用累计评论数代理（京东），跟年销量不是一个量纲；要保留得显式开 `include_proxy` |
| `below_floor` | 选品分低于门槛（默认跟随设置页 `min_match_score`，可用 `min_score` 覆盖） |
| `no_selling_points` | 分析过但一个卖点都没提炼出来（`selling_points == []`）：文案写不出，不值得占产能 |

- **按 (平台, 品类) 分组、各组各自排序**：销量口径（年销量 vs 累计评论数）与价格带都不同，
  跨组比总分没有意义。传 `category` + `platform` 收窄到一组时，`items` 会额外给一份扁平清单，
  脚本/看板/导出直接用。
- **三段输出**：`items`（推荐，选品分降序，同分先做佣金率高的）、`dropped`（过了门槛但没进前 N，
  带与推荐线最后一名的分差 `gap_to_cut`——想「换下一件」就看这里）、`excluded`（被门槛挡掉的，
  每条带 reason 代码 + 人话说明，代码表随响应一起给）。
- **每条推荐都带理由**：由 `selection_detail` 的分项翻成人话（佣金规模约多少、佣金率多少、
  同价位几件竞品打了几折），缺数据与代理口径另给 `warnings`。
- **纯读库**：不联网、不调模型、不写库（页面每次打开都会调它），同一份库重跑结果完全一致。
- 入口：`GET /api/recommendations?limit=&category=&platform=&min_score=&include_proxy=`；
  页面是「选品推荐」（`/pick.html`）——左侧清单，右侧算式与真实分布（权重与满档线取自
  `/api/selection/distribution`，不在前端硬编码，免得两处对不上）。

库里 60 件实测：`taobao/女鞋` 候选 45 → 推荐 10（另 33 件可用但落选、2 件规模太小被换下）；
`taobao/奢侈品女鞋` 9 → 2（7 件年销量 0~29，规模太小）；`jd/女鞋` 6 → 0（5 件代理口径 + 1 件规模太小）。
注意最后一条正是这个模块的价值：不加门槛的话，京东那几件 50 分上下的会排在淘客头部前面，
而它们的「规模」是评论数乘出来的。

### 热度快照与热度曲线（`hotshot/snapshot.py` + `hotshot/trend.py`）

管线负责出图，快照负责**看趋势**，两条链互不依赖：

- **采集**：在「定时任务」页建一个「快照」类型任务（`action="snapshot"`），按**销量序**采集同一品类的一批商品，
  落 `product_snapshot`（价格 / 评价数 / 位次 / 类目 / 来源，外加 `extra` JSON）；可选补价（`with_price`），
  补价失败只告警，评价数与位次照常落库。不分析、不生图、不调模型。
- **为什么盯销量序位次**：平台页面没有销量数字，而**销量榜位次的前进**是「火起来」最可靠的代理信号。
- **三条可解释的升温信号**：位次前进 ≥ 3 位、评价数上升、降价。阈值取 3 位是有实测依据的——
  一轮里 16 个商品只动了 1 位，那是「有商品进出 Top100」造成的整段位移，不是单品变热；真信号长这样：+11 位。
- **跨口径不比位次**：综合序会被广告位 / 个性化打乱，只有前后两轮 `rank_basis` 一致时才比较位次；
  口径未知（早期快照没记）就宁可不报，也不放假信号。
- **`rank_basis` 由快照自己记**：写库时把商品的 `rank_type`（`union_hot` / `union_rank`）记进快照的
  `extra`（已带 `rank_basis` 的源优先，不被覆盖）。**这是位次信号能工作的前提**：两个联盟源都不在
  `heat_metrics` 里写这个字段，不补的话「位次前进」永远不会触发，看板只剩降价与评价数两条腿。
- **默认快照任务只在「一个快照任务都没有」时创建**：判据是动作而不是任务名——按名字判断的话，
  用户自己建的快照任务挡不住它（启动一次多一个重复任务，两个都去采女鞋），
  而把默认任务改名或删掉，下次启动又会被重建（`scheduler.ensure_default_snapshot_job`）。
- **看板**：`GET /api/trend/curves?category=女鞋` → 「热度曲线」页（SVG 曲线 + 升温原因），有升温信号的排最前。
  至少两轮快照才能算增量，积累越久越准。

### 竞品调研台账（`mini/build_ledger.py`，带同源聚类）

把库里的商品 + 主图导成两份 CSV 到 `output/ledger/`（utf-8-sig，Excel 双击直接打开）：

```bash
python -X utf8 mini/build_ledger.py                  # 默认 DCT-pHash + 标定紧点 t=17
python -X utf8 mini/build_ledger.py --threshold 16   # 并组更保守
python -X utf8 mini/build_ledger.py --hash ahash     # 切回 aHash（未标定兜底，别当指标引用）
python -X utf8 mini/build_ledger.py --since 7d       # 增量：只导最近 7 天采集的（YYYY-MM-DD 也行）
python -X utf8 mini/build_ledger.py --no-cache       # 忽略指纹缓存，全部重算
```

`--since` 只出新增、不重建全量，文件名会带 `ledger_since_<窗口>` 前缀。
DCT 指纹要读本地文件现算（库里只有 aHash），结果缓存在 `output/ledger/hash_cache.json`，
失效判据是文件 `mtime + size`，不动库、不做迁移。

- `..._products.csv`：一行一商品（平台/站点/商品ID/标题/价格/销量/**单件佣金/佣金率/销量代理/佣金规模/佣金规模口径**/店铺/类目/链接/图片数/同源组ID/同源组内商品数/阈值版本/同源说明）
- `..._images.csv`：一行一图（角色/宽高/字节/哈希算法/指纹/阈值版本/同源组ID/同源说明/本地路径/源图URL）

**「同源组ID」是三态，不是两态（别读成「同款」）**

| 情况 | 含义 | 商业信号 |
|------|------|----------|
| 有值，组内跨 ≥2 个商品 | **同源铺货**：几家店共用同一套素材 | 同一供应链 / 分销体系，价格战风险高、无差异化 |
| 有值，组内只有本商品自己 | 同商品内重复图 | 采集/页面重复，不是竞品信号 |
| `未命中（不代表不同源）` | 算过了，确实没组 | 同款各自拍摄本来就不命中，那种「同款不同图」要靠标题/属性文本聚类 |
| `未计算（文件缺失）` | 本地文件没了/打不开，指纹压根没算 | **不是「未命中」**：「算过没组」和「没算」是两件事 |
| `无主图可算` | 该商品没有可用主图 | 同样不能被读成「未命中」 |

三种空值都写明原因，是为了不让「未计算」静默退化成「未命中」——几百条记录之后
（清理、路径变更）这两者的排查动作完全不同，混成一个值就是白花时间。

实现要点与坑：

- 指纹默认用 `hotshot/imageops.phash_dct()`（32×32 DCT 取左上 8×8 低频、去掉 DC，63bit / 16 位十六进制）；
  `phash()`（8×8 aHash）保留给旧调用方，聚类不再用它（原因见下面的标定）。
- `--threshold` 默认取标定紧点，**不要凭感觉改**：阈值是用途决定的，不是数据决定的。
- **只聚主图**：长条详情图会被 phash 内部的 `resize((8, 8))` 压扁，宽高比信息全丢，
  直接算等于噪声；详情图要先按宽度切片再逐段算（本期不做）。
- 组 ID 每次运行临时生成、**不落库**，避免一次误判污染长期数据。
- 故意不出 xlsx：项目不依赖 openpyxl，CSV 已能被 Excel 直接打开；真需要多 sheet 时再引依赖。

**阈值必须先标定（`mini/calibrate_phash.py`）**

**哈希已标定，聚类默认用 DCT-pHash**（`--hash dct`，可切回 `--hash ahash`）。标定命令：

```bash
python -X utf8 mini/calibrate_phash.py --harvest 40        # 现采 40 张同类目主图当负例
python -X utf8 mini/calibrate_phash.py --images "output/products/*/main_*.jpg"
```

2026-10-07 用 40 张苏宁女鞋真图（400 正例 / 780 负例，正例含裁剪/水印/重排版）实测：

| 哈希 | 正例中位 | 负例中位 | 正例 max | 负例 min | AUC |
|------|---------|---------|---------|---------|-----|
| `phash()`（aHash） | 0 | 31 | **37** | 4 | 0.9846 |
| `phash_dct()`（DCT） | 0 | 30 | **24** | 12 | **0.9991** |

差距在**正例长尾**：aHash 的难正例距离能到 37（等于瞎猜），DCT 最高 24；同样 1% 误判预算下
aHash 召回 92.7%、DCT 95.8%。所以聚类改用 `imageops.phash_dct()` —— **不动 `phash()`**
（它在 imagegen 缓存等别处有调用方），库表里的 `phash` 列也不动，DCT 指纹在导出时从本地文件现算。

**两个工作点按「各自能承受的误判预算」定，不是按同一个召回目标取两端**
（上一版两者都按「召回 ≥95%」推，结果两个值挤在紧端 14/16，参考图池等于没放松）：

| 用途 | 误判预算 | 阈值 | 实测召回 | 实测误判 |
|------|---------|------|---------|---------|
| 台账「同源组ID」（`THRESHOLD_DCT_TIGHT`） | 1% | **17** | 0.958 | 0.0064（95%CI 0.0027~0.0149） |
| 参考图池塌缩（`THRESHOLD_DCT_LOOSE`） | 5% | **23** | 0.998 | 0.0462 |

两个口径结论不同的区间是 **(18, 22)**：参考池会并、台账不会。这段不强行二分类，
标成「待确认」；参考图池多并进 ~4% 的无关配对，换来正例长尾少漏 4 个百分点，是划算的。

**必须带置信区间读这些数**：40 张基准图只有 780 对负例，「误判 4/780 = 0.51%」的
Wilson 95% 上界是 1.31%——点估计会低报到 CI 上界的 1/2.6。文档里不要把 CI 下端当指标。

**跨域验证（`--holdout`，只验证不参与拟合）**：用女鞋拟合出的阈值，直接套到**男鞋**上
（现采 24 张 → 240 正例 / 276 负例）：

| 哈希 | 工作点 | 阈值 | 召回（95%CI） | 误判（95%CI） |
|------|-------|------|--------------|--------------|
| DCT-pHash | 紧 | 17 | 0.963（0.930~0.980） | 0.007（0.002~0.026） |
| DCT-pHash | 松 | 23 | 0.992（0.970~0.998） | 0.033（0.017~0.061） |
| aHash | 紧 | 13 | 0.950（0.915~0.971） | 0.022（0.010~0.047） |

**换类目没有整体平移**，两档都在 in-sample 的 CI 之内 → 阈值目前可跨同类目迁移。
但样本仍只有两个类目、同一个源（苏宁），换源后要重跑 `--holdout`。
台账里的「阈值版本」列（如 `DCT-pHash t=17`）就是给回溯用的。

- 正例是**合成**的（9 种变换）：重压缩 q75 / 亮度 ±8% / 缩放 0.9·1.1 / 转 WebP q80
  / 裁剪 10% / 裁剪+水印 / 加白边重排版——同源素材在平台间流转受到的正是这类再加工，
  后三种是「难正例」，aHash 正是在这里丢分。
- 负例必须是**真图、且同类目**：默认 `--harvest` 从苏宁搜索页现采（只落 `output/calibration_samples/`，
  **不写库**）。跨类目负例太容易，会把结论做乐观。
- 输出 AUC + ROC 表 + 两个工作点（含 Wilson CI）+ 跨域验证段，报告写到 `output/ledger/hash_calibration_*.md`。
- `--dct-method mean|median` 可切 DCT 阈值方式（默认 median；AUC 已 0.9991，两者差异大概率落在噪声里）。
- **口径提醒**：合成正例仍覆盖不了真实的重设计/换背景，所以召回是**下界参考**，
  不能当「真实同源一定命中」的证明；阈值是 in-sample 拟合的，CI 不含拟合偏差。
- 若分布无谷底、最优阈值错误率仍高，**不要硬调阈值**，换哈希（这就是 aHash → `phash_dct()` 的来路）。

**参考图池塌缩（`clustering.collapse`，接在 `pipeline.stage_trend`）**

20 家店用同一套素材时全量丢给 VLM，它会把「某一家供应商的修图风格」总结成市场规律——
这是参考池最大的偏差来源。所以给 VLM 之前先按指纹合并，每组只留一张代表图：

- 代表图取 **medoid**（组内到其余成员距离之和最小），**不取销量最高**：销量最高的那张
  往往正是促销叠字最狠、水印最大、裁剪最激进的版本，把它当代表会让 VLM 学到
  「爆款要加满促销字」——那是这家店的选择，不是市场规律。
- **组规模转成元数据**带给模型（「此图代表 N 个在售商品，同一素材被多家店铺复用」）：
  被广泛复制本身就是热度信号，塌缩时不该连信号一起丢。
- 与台账用的 `assign_groups` 关键差别在未命中怎么处理：**台账宁可漏标，参考池宁可多留**——
  指纹算不出来的图原样保留，不因为算不出指纹就丢掉有效参考图。

## 包装文字擦除（解决生图错别字）

参考图上的包装文字会被生图模型**重绘且出错**（实测「光感美白修护焕能精华霜」→「…焕能框华霜」），
在提示词里禁止生成文字是无效的——文字本来就印在输入图里。所以改成**生成前把文字擦掉**
（`hotshot/textclean.py`，纯本地算力，只有检测要调模型）：

| 步骤 | 做法 |
|------|------|
| 检测 | `Qwen3-VL` 逐行框出包装文字，跑 2 轮按 IoU 去重（「逐行/不要遗漏」版提示词实测稳定，简短版会漏） |
| 外扩 | 框向外扩到紧邻一圈不再压到笔画（视觉模型给的框常常刚好切掉笔画，实测 OLAY 的 logo 擦完留残影） |
| 填充 | 默认 **OpenCV Telea 修复**：先按「与框外一圈中位色的差异」把掩膜收缩到文字笔画本身（表面纹理保留），再修复；没有 OpenCV 时退回按列插值+松弛 |
| 闸门 | ① 两种插值方向平均差 > 40 ② 擦后文字区纹理保留率 < 25%（擦糊了）——任一命中就放弃擦除、改用原图，避免把糊块喂给生图模型 |

实测（2026-09-27，5 个商品）：

| 商品 | 文字框 | 可信度偏差 | 效果 |
|------|--------|------------|------|
| 谷雨面霜（瓶身小字） | 4 | 4.1 | 干净无痕 |
| OLAY 面霜（含 logo） | 5 | 8.3 | 干净，logo 靠自动外扩补全 |
| 洗发水（横跨三个瓶身的大字） | 17 | 25.0 | 可用，瓶身轮廓处有轻微涂抹 |
| 保温杯 / 马克杯（图上无文字） | 0 | - | 直接跳过，不产生额外调用 |

**只擦文字是不够的**，必须配套两处提示词修改，否则模型会往空白瓶身上**编造**假字：

- 生成提示词补一句「参考图中商品表面是洁净空白的，输出必须保持同样的空白」
  （`prompts.BLANK_SURFACE_CLAUSE`，仅用擦除版参考图时追加）。不加这句实测会写出 `Bnsemaertslics` 这类假字
- 视觉分析的 `desc` 不能出现「印有黑色品牌名和产品信息」这类描述，模型会照着描述把字加回来

相关开关：`--no-clean-text`（关掉擦除，每张省 2 次视觉调用）、`--reclean`（强制重新检测擦除）。
报告里每张商品图旁会多一张「擦除文字后的参考图」，产物标注用的参考图版本（`原图` / `已擦字`）。

## 最小生图试验（先看效果）

不跑管线，只验证单张商品图的生图效果：

```powershell
python -X utf8 mini/gen_preview.py --image "https://商品图.jpg" --scene home --scene studio
python -X utf8 mini/gen_preview.py --images-file mini/images.txt --max-images 3
python -X utf8 mini/gen_preview.py --image "https://商品图.jpg" --dry-run   # 不花钱
```

对比页：`output/mini/report.html`（多次运行累积展示）。

## 实测结论（2026-09-27）

- **接口形态**：硅基流动 `/images/generations` + JSON（`image` base64 + `image_size` + `batch_size`）；返回 `images[].url` 是约 24 小时过期的临时签名地址，必须立刻落盘
- **商品保真良好**：形状、颜色、材质、比例稳定；`Qwen-Image-Edit-2509` 明显优于旧版 `Qwen-Image-Edit`（⚠️ 2026-10-08 起该系列在网关上不响应，见下节）
- **错别字问题已修复**：包装文字会被模型**重绘并出错**（「精华霜」→「框华霜」）。已落地「生成前擦除包装文字 + 空白表面约束」（见上节），产物不再出现错别字
- **账户余额**：硅基流动余额不足时接口返回 `HTTP 402`，对应产物落库标记为 `failed`（2026-09-27 复现一次）
- **输入图质量决定上限**：真实白底商品图效果稳定；合成/插画图容易出暗图
- **成本控制**：必须复用视觉分析结果，否则提示词漂移会让生图缓存全部失效

## 实测结论（2026-10-08）：生图模型可用性 + 参考图通道

排查「产图页一直不变」时测出来的两条，都在网关侧、不是本项目代码的问题，记在这里免得再踩。

**1. `Qwen-Image-Edit` 系列当前不可用。** 同一时刻、同一个 Key 发请求：

| 模型 | 带参考图 | 结果 |
| --- | --- | --- |
| `Qwen/Qwen-Image-Edit` | 无 | **读超时 120s** |
| `Qwen/Qwen-Image-Edit` | 有 | **读超时 300s** |
| `Qwen/Qwen-Image-Edit-2509` | 有 | **读超时 240s** |
| `Qwen/Qwen-Image` | 无 | 200 / 12.1s |
| `Qwen/Qwen-Image` | 有 | 200 / 20.6s |

`GET /v1/models` 0.15s 就返回、`Qwen/Qwen-Image` 十几秒出图，说明网关本身是通的，是这两个
模型不响应。实测代价：一次 `--limit 5` 的跑批在生图阶段空转 **19 分钟**（每张 180s 超时
外加 1 次重试），最后 **0 张产出、3 条 `failed`**，第 4 张起被熔断拦住。现在这两个模型加上
已从网关下架的 `baidu/ERNIE-Image-Turbo` 都进了 `imagegen.UNAVAILABLE_MODELS`，
`price_table(available_only=True)` 会把它们从 UI 模型下拉里剔掉——价目表仍然保留它们，
历史产物的成本照旧能算对。

**2. 参考图进不去生图模型。** 拿「品红三角 + 青绿底 + 底部黑条」当参考图，提示词要求
「原样复刻参考图里的形状和颜色」：

- `Qwen/Qwen-Image` → 画成青绿多面体（颜色、形状都不对）
- `Tongyi-MAI/Z-Image-Turbo` → 画成平面色块构成

两次的产物里都没有那张参考图的任何元素，说明**文生图模型会静默忽略 `image` 参数**：接口
收下参数、照常返回一张图，只是根本没看。改造后：

- `imagegen.REFERENCE_MODELS` 白名单（当前只有两个 Edit 模型）之外的模型**不再发 `image`**：
  省掉 base64 传输，也免得报告把 `ref_variant` 标成「原图」误导判断
- i2i 路径遇上文生图模型时把 `ref_variant` 记成 `prompt`，报告显示「无（模型不收参考图）」，
  重生阶段同样不再附加参考图（`pipeline._regen_reference`）

**对产品方向的影响**：现在真正跑得通的通路是「VLM 看采集图 → 总结爆款共性 + 写提示词 →
文生图出图」，也就是「原图只作参考、重点在写提示词」。反过来说，指望生图模型直接照着
采集图改一版（保商品外观的 i2i）**当前做不到**，得等 Edit 模型在网关侧恢复。

## Web 工作台

轻量可视化界面，分八个页面（顶部导航切换）：

- **原图页**（`/index.html`）：采集商品墙（品类 / 细分品类 / 性别 / 排序 / 只看有图 可筛，可删单个商品或按条件批量清）+
  原图与擦字参考图（商品卡带选品分徽标，悬停看打分依据）、「重算选品分」按钮，
  右侧运行管线（触发同一个 `pipeline.run`，可「停止采集/生图」）、
  品类爆款特点、预算与告警、成本与缓存、最近任务；表单初值来自「设置」页的默认值
- **选品推荐页**（`/pick.html`）：今天先做哪几件。按平台 / 品类 / 件数 / 门槛 / 是否保留代理口径筛选，
  每组列出推荐清单（每条带「为什么推荐」与佣金算账）、可折叠的落选清单（带分差）、
  以及被硬门槛换下的清单（带原因）；右侧显示算式、满档线、真实分布与阈值预览，附「重算选品分」按钮
- **产图页**（`/gen.html`）：AI 产物画廊，按 状态/审核/场景/挑选/标题 筛选，支持点开看大图与提示词、
  人工审核（✓ 通过 / ✕ 驳回带备注）、单张下载、按筛选结果打包导出 zip（默认只导已通过的，
  含 `manifest.json`：商品标题、来源链接、模型、提示词、成本、审核状态）
- **爆款元素页**（`/elements.html`）：鞋类 / 奢侈品两套模板的维度分布看板（占比 + 代表图 + 一句话总结），
  可导出 CSV / JSON；「一键采集并分析」把采集 → 下载图 → 逐图分析串起来；右侧按原图评估热门元素的适配性
- **热度曲线页**（`/trend.html`）：按品类看价格 / 热度时间序列与升温拐点（数据来自「快照」定时任务）
- **提示词模板页**（`/prompts.html`）：按类型（爆款再创作 / 借鉴式创作 / 按场景）与类目、场景维护模板，
  可启停、删除、用示例商品预览渲染效果
- **定时任务页**（`/schedules.html`）：间隔 / 每天定点自动跑**管线**或**快照**，可启停与「立即执行」；
  指向已下线数据源的任务会标红「源已下线」，启用 / 立即执行都会被拒绝并说明怎么改
- **设置页**（`/settings.html`）：数据源暂停恢复 + 爬虫层状态（UA 池 / 代理池 / 限速 / robots / 最近风控）、
  运行默认值、预算与限流、选品阈值、自定义敏感词

```powershell
python -X utf8 -m hotshot.api          # 启动 http://127.0.0.1:8787
```

- 读取用只读 API，运行用后台线程 + 实时阶段进度（前端轮询 `/api/status`）
- 图片经 `/files/<path>` 提供（映射到 `output/`）
- 导出产物落 `output/exports/`，同样经 `/files/` 下载
- 数据库已开 WAL，读写并发不锁
- 端口可用 `WEB_PORT` 环境变量覆盖；生成产物缓存复用规则与 CLI 一致
- 单机自用、无登录鉴权：默认监听 `0.0.0.0:8787`（手机/局域网也能开），只给本机用可设 `WEB_HOST=127.0.0.1`；
  对公网开放请先按 `docs/DEPLOY.md` 加反向代理与鉴权
- 部署到阿里云 ECS 照 `docs/DEPLOY.md` 第 12 节的清单走；其中时区必须显式指定
  （`TZ=Asia/Shanghai`，云主机默认 UTC，否则定时任务与每日额度都按 UTC 结算）
- 服务器上可以一条命令落地：`sudo bash deploy/bootstrap.sh`（装依赖 → 建 .env → 部署自检 → systemd 常驻）；
  自检 `python -X utf8 -m hotshot.selftest` 只探活不花钱，返回码非 0 就别起服务

### 时间口径：库里 UTC、页面本地（`hotshot/clock.py`）

时间只有两种用途，别再混：**写库一律 UTC**（`clock.utcnow()`，与 `server_default=func.now()` 同口径），
**给人看和本地业务规则用本地时间**（`clock.now()`：页面显示、导出文件名、调度里的「每天 10:00」）。
`clock.py` 是唯一换算入口，别在业务代码里再写 `datetime.now()` 落库。

统一之前这里是真错的：2026-10-13 之前代码写入的时间列存本地时间，而 `server_default` 的列存 UTC，
同一个事件在两个表里能差 8 小时（`product_item.collected_at` 10:05 vs
`product_snapshot.created_at` 02:05）——「快照时间」与「采集时间」对不上，换个时区的机器读同一份库再错一次。

- 写入：`clock.utcnow()`；本地时间要先 `clock.to_utc()`。调度内部仍按本地算，只在读写库的边界换算
- 读出来展示：`clock.to_local()` / `clock.local_iso()`；`collection_date` 这类「给人看的日期」保持本地
- 历史数据：`db.migrate_local_timestamps()` 首次连库时搬一次，清单是照现网数据逐列核对的
  （`server_default` 的列与 `circuit_breaker` / `alert_log` 本来就在 UTC，**一列都不能动**），
  靠 `app_setting` 里的标记保证只跑一次

## 测试

```powershell
python -X utf8 -m unittest discover -s tests -t .
```

规模：**508 项，2026-10-13 全绿**（`Ran 508 tests in 11.5s`）。

覆盖：设置存储与回退、预算/熔断/告警去重、提示词模板命中优先级、内容安全拦截、
业务时区（`.env` 的 `TZ` / `HOTSHOT_TZ` 落到进程时区 / 未指定时区给 UTC 提示）、
产物查询与导出打包、爆款元素抽取与看板、热度拐点（序列点 / 升温信号 / `curves` 聚合）与品类共性落盘、
热度快照（含 `rank_basis` 落库、**两轮快照 → 位次前进 → 热度曲线升温**的闭环、
默认快照任务不重复创建）、数据清理、运行取消、管线风控自动暂停 / 暂停源拒绝 / 标题命中告警 / 提示词过滤 / 选品阈值、
数据源适配器（联盟签名与解析 / CSV 清单 / 历史适配器解析）、原图页接口筛选、
佣金口径（单位换算 / 缺字段不补 0 / 排序沉底 / 代理口径标记 / 台账列 / 报告行 / 平台筛选）、
选品分（因子权重 / 缺数据剔除并摊回 / 卖点 None 与空列表之别 / 竞品密度折扣 /
同价位价格带计数与缺价退回品类口径 / 同品类不同价位不再同分 / 落库与四个出口 /
采集即出分 / 回填幂等、明细自愈与旧版本明细重写 / 分布与阈值预览 / 按分筛选 / 空库不炸）、
选品推荐（六条硬门槛各自的分支 / 组内按分排序与落选分差 / 跨平台跨品类分组且不混排 /
多组时不给扁平清单 / 推荐理由与 warnings 非空 / 同分定位确定 / 重跑结果一致 / 只读不写库 /
空库与非法 limit 不炸 / 接口返回分组与门槛计数）、
部署自检（时区是 UTC 要拦下 / 东八区放行 / 数据源取数失败与空结果都算失败 /
未配置源只提示不算失败 / 单项异常不掩盖其他项 / 返回码 0 与 1 对应「能不能起服务」）、
定时任务（区间与定点计算 / 到点判定 / 记录与顺延 / **已下线数据源的启用拒绝、列表标记与执行拦截**）、
时间口径（UTC 存库与本地展示的来回换算 / 偏移取整到秒 / 一次性迁移的幂等、零偏移跳过、
**该搬的搬、server_default 的列一列都不动**）、
爬虫层（UA 伪装 / Cookie 解析 / 代理池轮换与失败剔除 / 限速间隔 / 重试与 `Retry-After` /
风控页识别 / robots 缓存 / 数据源注册与合规拦截）。

同源聚类与标定部分另有专测：`tests/test_clustering.py`（距离 / 阈值边界 / 传递合并 /
缺失指纹 / 成组门槛 / medoid 塌缩 / 未命中保留）、`tests/test_ledger.py`
（列映射 / CSV 落盘 / 三态空值 / 指纹 sidecar 缓存 / `--since` 解析）、
`tests/test_calibrate_phash.py`（变换集合 / AUC / ROC / Wilson CI / 两个工作点与冲突判定 /
跨域验证渲染）、`tests/test_pipeline_guards.py`（参考图池塌缩）。
用例使用临时目录 + 临时 SQLite，不会碰真实的 `hotshot.db` 与 `output/`。

## 目录结构

```
hotshot/           主包
  crawler.py       通用爬虫层（UA 池 / Cookie / 代理池 / 限速 / 重试 / 风控识别 / robots）
  cancellation.py  运行取消令牌（当前阶段收尾后不再进入后续阶段）
  clock.py         时间口径（库里 UTC / 展示用本地，唯一换算入口）
  categories.py    细分品类与性别识别（关键词匹配，不用模型）
  cleanup.py       删除采集数据（商品 + 图片文件 + 快照 + 元素 + 产物，删前可 preview）
  sources/         数据源适配器（已注册：jd_union / taobao_union；未注册：dangdang / pdd_union /
                   selenium / csv；suning_source.py 为已下线适配器，仅作参考）
                   ⚠️ 注册表当前只有 jd_union / taobao_union，其余取不到（见「已知限制」）
  imageops.py      图片下载、校验、归一化、指纹
  textclean.py     包装文字擦除（视觉检测 + 本地填充 + 可信度闸门）
  vlm.py           多模态看图分析
  trend.py         热度拐点与曲线（读 product_snapshot）+ 品类爆款共性（调 VLM，落 data/trends/）
  snapshot.py      热度快照采集（定时任务驱动，落 product_snapshot，不分析不生图）
  revenue.py       佣金接入（heat_metrics -> 单件佣金 / 佣金率 / 佣金规模，选品排序用）
  selection.py     选品分（可解释算式：佣金规模/佣金率/卖点 + 竞品密度折扣）
  recommend.py     选品推荐（先过硬门槛再组内排序，给「今天做哪几件」与理由）
  selftest.py      部署自检（时区 / 依赖与模型 / 库 / 数据源探活；默认不生图不花钱）
  imagegen.py      生图调用 + 缓存
  guard.py         成本熔断与告警（每日额度 / 连续失败熔断 / alert_log）
  moderation.py    内容安全（提示词拦截 / 商品标题告警，词表 = 内置 + 设置页）
  settings_store.py 运行期配置（平台开关 / 默认值 / 预算上限 / 敏感词，优先于 .env）
  checkpoint.py    阶段级断点存储（ctx 快照 + 运行参数，供续跑）
  prompt_store.py  提示词模板仓库（CRUD + 按类目/场景命中 + 内置模板回退）
  scheduler.py     定时任务（间隔 / 每天定点 + 下次执行时间计算）
  assets.py        产物查询（审核 / 导出 / API 共用）
  exporter.py      审核通过的产物打包 zip（含 manifest 清单）
  pipeline.py      八阶段编排（LangGraph 优先，顺序回退）+ 落库 + 闸门回绕重生 + 续跑
  graph.py         LangGraph DAG 编排（collect→…→export，含 review→regen 回绕边）
  elements.py      爆款元素分析（逐图抽取 / 看板聚合 / 原图适配性评估）
  agents/          多 agent 编排层（Supervisor 规划 + 8 个专职 worker agent）
  report.py        对比报告
  cli.py           命令行入口
  api.py           Web API（FastAPI，`python -m hotshot.api`）
  pricing.py       模型单价表（写进产物与报告）
  composite.py     本地合成实验（路线 A，仅演示用）
mini/gen_preview.py  最小试验脚本
mini/compare_models.py 多模型横向对比（同一参考图跑多个模型）
mini/composite_demo.py 路线 A 演示（程序化背景 + 本地抠图合成）
mini/export_cookies.py 导出登录态 Cookie（京东 pt_key / pt_pin 等，写 data/cookies/）
mini/text_to_csv.py  把复制出来的一段商品文本转成 data/products.csv（预览 / --write 落盘）
mini/check_taobao_union.py 一条命令实测淘宝客现在能不能跑（打印 scope 与缺失的权限包）
mini/check_scene_choice.py 用真实商品图跑一次场景自动选择（模板渲染/接口/返回 key 是否合法）
mini/build_ledger.py 导出竞品调研台账（商品级 + 图片级 CSV，含同源组 ID 三态与阈值版本）
mini/calibrate_phash.py 标定同源聚类哈希（aHash vs DCT-pHash；真负例 + 合成正例，
                      输出 AUC + ROC + 两个工作点与 Wilson CI，`--holdout` 做跨类目验证）
web/index.html    生图工作台页面（原生 HTML+JS，无外部依赖）
web/gen.html      产物审核台（筛选 / 通过驳回 / 下载 / 导出 zip）
web/elements.html 爆款元素看板（维度分布 / 一键采集并分析 / 适配性评估 / 导出 CSV·JSON）
web/pick.html     选品推荐（推荐清单 + 落选分差 + 被换下原因 + 算式与分布）
web/trend.html    热度曲线（价格与热度时间序列 / 升温拐点）
web/prompts.html  提示词模板页（按类型与类目/场景维护，可预览）
web/schedules.html 定时任务页（间隔 / 每天定点，可启停与立即执行）
web/settings.html 设置页（数据源开关 / 默认值 / 预算限流 / 敏感词）
web/common.js    页面共享工具（请求 / 转义 / 金额 / 图片 URL / 缩放）
data/products.csv      商品清单（`csv` 数据源的输入；入口当前未注册，见「已知限制」）
data/trends/           品类爆款共性分析（管线 trend 阶段生成，按品类一个 JSON）
tests/               单元测试（标准库 unittest，见「测试」）
docs/specs/          方案文档
docs/DEPLOY.md       部署与运维（依赖 / 配置 / 端口 / 备份 / 反代 / MySQL / 容器 / 阿里云 ECS 清单）
deploy/bootstrap.sh  一键落地脚本（阿里云 ECS / Ubuntu：时区 / venv / .env / 自检 / systemd）
requirements.txt     运行依赖
Dockerfile           docker-compose.yml   可选容器化（未实机验证）
```

## 文档

- 总体方案：[`docs/specs/2026-09-27-ecommerce-hot-product-imagegen-design.md`](docs/specs/2026-09-27-ecommerce-hot-product-imagegen-design.md)
- 部署与运维：[`docs/DEPLOY.md`](docs/DEPLOY.md)

> 落地复核（2026-10-12）：总体方案是 2026-09-27 的设计稿，文中「目录结构」「苏宁为主力源」等
> 描述已按实际落地情况在第 19 节做了偏差说明；**以本 README 的「当前状态」与「已知限制」为准**。
