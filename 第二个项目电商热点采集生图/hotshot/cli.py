"""命令行入口。

    python -m hotshot.cli --source taobao_union --limit 3 --category 女鞋
    python -m hotshot.cli --source jd_union --limit 3 --scenes white,studio
    python -m hotshot.cli --resume last        # 从最近一个未跑完的断点续跑
"""
import argparse
import logging

from hotshot import pipeline, prompts, settings_store
from hotshot.config import settings
from hotshot.db import get_engine
from hotshot.sources import DEFAULT_SOURCE, REGISTRY, source_status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="HotShot 管线：采集 -> 图片 -> 分析 -> 生图 -> 质量闸门 -> 报告"
    )
    parser.add_argument("--source", default=DEFAULT_SOURCE, choices=REGISTRY,
                        help=f"数据源（默认 {DEFAULT_SOURCE}）：jd_union(京东联盟实时热销榜，"
                             "品类按标题粗筛) / taobao_union(淘宝客物料搜索，按关键词出量)。"
                             "两者都要在 .env 里配好资质，未配置时会被拦截并说明原因。")
    parser.add_argument("--limit", type=int, default=3, help="处理商品数上限")
    parser.add_argument("--category", help="关键词/类目（如：女鞋），传给采集源搜索")
    parser.add_argument("--scenes", default=",".join(prompts.DEFAULT_SCENES),
                        help=f"场景列表，逗号分隔，可选：{', '.join(prompts.SCENE_LIBRARY)}")
    parser.add_argument("--scene-limit", type=int, default=2, help="每个商品最多生成几个场景")
    parser.add_argument("--model", help="生图模型，默认用 .env/配置里的；换模型不会覆盖旧产物（缓存键含模型）")
    parser.add_argument("--no-cache", action="store_true", help="忽略生图缓存（强制重新生成）")
    parser.add_argument("--reanalyze", action="store_true", help="强制重新跑视觉分析（会让生图缓存失效）")
    parser.add_argument("--clean-text", action=argparse.BooleanOptionalAction, default=False,
                        help="生成前擦除参考图上的包装文字（默认关：原图只作参考，交由模型自由生成；严格保真时才需要开）")
    parser.add_argument("--reclean", action="store_true",
                        help="重新检测并擦除参考图文字（默认已擦过就跳过）")
    parser.add_argument("--variants", type=int, default=1,
                        help="每个商品每个场景生成几版（不同镜头构图，第1版默认构图）")
    parser.add_argument("--trend", dest="trend_category", default=None,
                        help="品类爆款特点分析（如：女鞋），结果落盘 data/trends/ 并注入提示词")
    parser.add_argument("--trend-force", action="store_true", help="强制重跑品类分析")
    parser.add_argument("--style-desc", default=None,
                        help="用户需求描述（如：厚底休闲女鞋，ins 简约风）；填写后进入借鉴式创作：自动采集平台爆款参考图，结合描述生成新图")
    parser.add_argument("--creative", action=argparse.BooleanOptionalAction, default=True,
                        help="借鉴式创作：结合需求描述与采集的爆款参考图生成，不必复刻原图（默认开，配合 --style-desc 生效）")
    parser.add_argument("--orchestrator", choices=("auto", "langgraph", "sequential", "agents"),
                        default="auto",
                        help="编排方式：auto(默认，优先 LangGraph) / langgraph(强制) / "
                             "sequential(旧顺序执行) / agents(SupervisorAgent + 专职 worker agent)")
    parser.add_argument("--auto-scene", action=argparse.BooleanOptionalAction, default=True,
                        help="让视觉模型按商品图自动挑选拍摄场景（默认开；关掉用 --scenes 手动指定）")
    parser.add_argument("--brief", action=argparse.BooleanOptionalAction, default=True,
                        help="借鉴式创作：整批采集图只作参考（自动拼参考网格），按「爆火共性+用户描述」写提示词，每轮按出稿数出图，不按商品逐个出图")
    parser.add_argument("--gate", action=argparse.BooleanOptionalAction, default=True,
                        help="AI 合规质检闸门（默认开；--no-gate 直接输出，不质检不重试）")
    parser.add_argument("--max-rewind", type=int, default=1,
                        help="质量闸门拦截后最多回绕重生几轮（0=不回绕，默认 1）")
    parser.add_argument("--resume", metavar="TRACE_ID", default=None,
                        help="从断点续跑：传 trace_id，或传 last 用最近一个未跑完的任务")
    parser.add_argument("--trace-id", help="自定义 trace id")
    parser.add_argument("--verbose", action="store_true", help="输出调试日志")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
    )
    ok, reason = source_status(args.source)
    if not ok:
        print(f"数据源 {args.source} 不可用：{reason}")
        print(f"（可用数据源：{', '.join(REGISTRY)}）")
        return 2
    paused, pause_reason = settings_store.is_paused(get_engine(), args.source)
    if paused:
        print(f"数据源 {args.source} 已暂停：{pause_reason or '人工停用'}")
        print("（在「设置」页的数据源里恢复后重试，或换 --source）")
        return 2
    settings_store.prime(get_engine())
    scenes = [item.strip() for item in args.scenes.split(",") if item.strip()]
    print(f"数据源 {args.source} · 商品上限 {args.limit} · 场景 {','.join(scenes[: args.scene_limit])}")

    def on_stage(stage, outcome):
        print(f"  [{stage}] {outcome}")

    if args.resume:
        trace = None if args.resume in ("last", "-") else args.resume
        try:
            ctx = pipeline.resume(trace, on_stage=on_stage)
        except ValueError as exc:
            print(f"续跑失败：{exc}")
            return 2
        print(f"\n续跑完成 trace = {ctx['trace_id']}（从 {ctx.get('resumed_from') or '头'} 之后继续）")
        for stage, error in (ctx["errors"] or {}).items():
            print(f"  阶段 {stage} 出错：{error}")
        return 1 if ctx["errors"] else 0

    ctx = pipeline.run(
        source=args.source,
        limit=args.limit,
        category=args.category,
        scenes=scenes,
        scene_limit=args.scene_limit,
        use_cache=not args.no_cache,
        trace_id=args.trace_id,
        on_stage=on_stage,
        reanalyze=args.reanalyze,
        clean_text=args.clean_text,
        reclean=args.reclean,
        model=args.model,
        variants=args.variants,
        trend_category=args.trend_category,
        trend_force=args.trend_force,
        style_desc=args.style_desc,
        creative=args.creative,
        auto_scene=args.auto_scene,
        brief=args.brief,
        gate=args.gate,
        orchestrator=args.orchestrator,
        max_rewind=args.max_rewind,
    )

    print(f"\ntrace = {ctx['trace_id']}")
    for stage, error in (ctx["errors"] or {}).items():
        print(f"  阶段 {stage} 出错：{error}")
    print(f"数据库：{settings.db_path}")
    print(f"报告：  {settings.report_path}")
    return 1 if ctx["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
