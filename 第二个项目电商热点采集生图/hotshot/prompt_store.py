# -*- coding: utf-8 -*-
"""提示词模板仓库：用户在「提示词模板」页维护，生图时按 类目/场景 命中并覆盖内置模板。

匹配优先级（越具体越优先）：
    类目+场景 > 类目 > 场景 > 通用（都不限）
未命中或读取失败时返回 None，管线自动回退 prompts.py 的内置模板——模板坏了不会中断生图。
占位符与内置模板一致：
    brief    {description} {gender} {style_hint} {variant}
    creative {label} {description} {scene} {style} {variant}
    scene    {label} {subject} {scene} {style} {variant}
"""
import logging

from sqlalchemy import select

from hotshot import clock, prompts
from hotshot.models import prompt_template

logger = logging.getLogger("hotshot.prompt_store")

KINDS = {"brief": "爆款再创作", "creative": "借鉴式创作", "scene": "按场景生图"}

# 页面上的占位符说明（渲染时未知占位符会原样保留，便于发现拼写错误）
PLACEHOLDERS = {
    "brief": "{description} 用户需求 · {gender} 性别约束 · {style_hint} 爆款共性 · {variant} 构图",
    "creative": "{label} 场景名 · {description} 用户需求 · {scene} 场景描述 · {style} 风格 · {variant} 构图",
    "scene": "{label} 场景名 · {subject} 商品描述 · {scene} 场景描述 · {style} 风格 · {variant} 构图",
}

# 首次使用时把内置模板落库，用户可直接改而不是只能新增
SEEDS = (
    {"name": "内置 · 爆款再创作", "kind": "brief", "category": "", "scene": "brief",
     "content": prompts.CREATIVE_BRIEF_TEMPLATE,
     "note": "占位符：{description} {gender} {style_hint} {variant}"},
    {"name": "内置 · 借鉴式创作", "kind": "creative", "category": "", "scene": "",
     "content": prompts.CREATIVE_PROMPT_TEMPLATE,
     "note": "占位符：{label} {description} {scene} {style} {variant}"},
    {"name": "内置 · 按场景生图", "kind": "scene", "category": "", "scene": "",
     "content": prompts.PROMPT_TEMPLATE,
     "note": "占位符：{label} {subject} {scene} {style} {variant}"},
)


def list_templates(engine, kind: str | None = None,
                   enabled: bool | None = None) -> list[dict]:
    stmt = select(prompt_template)
    if kind:
        stmt = stmt.where(prompt_template.c.kind == kind)
    if enabled is not None:
        stmt = stmt.where(prompt_template.c.enabled == (1 if enabled else 0))
    stmt = stmt.order_by(prompt_template.c.id)
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(stmt).mappings()]


def get_template(engine, template_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(
            select(prompt_template).where(prompt_template.c.id == template_id)
        ).mappings().first()
    return dict(row) if row else None


def create_template(engine, *, name: str, kind: str, content: str,
                    category: str = "", scene: str = "", note: str = "",
                    enabled: bool = True) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("模板名不能为空")
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}，可用：{', '.join(KINDS)}")
    if not (content or "").strip():
        raise ValueError("模板内容不能为空")
    with engine.begin() as conn:
        exists = conn.execute(
            select(prompt_template.c.id).where(prompt_template.c.name == name)
        ).scalar()
        if exists:
            raise ValueError(f"模板名已存在：{name}")
        return conn.execute(prompt_template.insert().values(
            name=name, kind=kind, content=content, category=(category or "").strip(),
            scene=(scene or "").strip(), note=(note or "").strip(),
            enabled=1 if enabled else 0, updated_at=clock.utcnow(),
        )).inserted_primary_key[0]


_EDITABLE = ("name", "kind", "content", "category", "scene", "note")


def update_template(engine, template_id: int, **fields) -> bool:
    values = {k: v for k, v in fields.items() if k in _EDITABLE and v is not None}
    if "kind" in values and values["kind"] not in KINDS:
        raise ValueError(f"unknown kind {values['kind']!r}")
    if "name" in values:
        values["name"] = str(values["name"]).strip()
        if not values["name"]:
            raise ValueError("模板名不能为空")
    for key in ("category", "scene", "note"):
        if key in values:
            values[key] = str(values[key]).strip()
    if "enabled" in fields and fields["enabled"] is not None:
        values["enabled"] = 1 if fields["enabled"] else 0
    if not values:
        return False
    values["updated_at"] = clock.utcnow()
    with engine.begin() as conn:
        row = conn.execute(select(prompt_template.c.id).where(
            prompt_template.c.id == template_id)).scalar()
        if row is None:
            return False
        if "name" in values:
            dup = conn.execute(select(prompt_template.c.id).where(
                (prompt_template.c.name == values["name"])
                & (prompt_template.c.id != template_id))).scalar()
            if dup:
                raise ValueError(f"模板名已存在：{values['name']}")
        conn.execute(prompt_template.update().where(
            prompt_template.c.id == template_id).values(**values))
    return True


def delete_template(engine, template_id: int) -> bool:
    with engine.begin() as conn:
        result = conn.execute(prompt_template.delete().where(
            prompt_template.c.id == template_id))
    return bool(result.rowcount)


def resolve(engine, kind: str, category: str | None = None,
            scene: str | None = None) -> dict | None:
    """按优先级挑一条启用的模板；未命中或读取失败返回 None（调用方回退内置）。"""
    try:
        rows = list_templates(engine, kind=kind, enabled=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取提示词模板失败，回退内置模板：%s", exc)
        return None
    category, scene = (category or "").strip(), (scene or "").strip()
    best, best_score = None, -1
    for row in rows:
        row_category = (row.get("category") or "").strip()
        row_scene = (row.get("scene") or "").strip()
        if row_category and row_category != category:
            continue
        if row_scene and row_scene != scene:
            continue
        score = (2 if row_category else 0) + (1 if row_scene else 0)
        if score > best_score:
            best, best_score = row, score
    return best


def ensure_seed(engine) -> int:
    """把内置模板补充进库（已存在同名则跳过），返回新增条数。"""
    added = 0
    try:
        with engine.begin() as conn:
            for seed in SEEDS:
                exists = conn.execute(select(prompt_template.c.id).where(
                    prompt_template.c.name == seed["name"])).scalar()
                if exists:
                    continue
                conn.execute(prompt_template.insert().values(
                    **seed, enabled=1, updated_at=clock.utcnow()))
                added += 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("初始化内置提示词模板失败：%s", exc)
    return added


# ---------------------------------------------------------------- 预览
SAMPLE_TREND = {"common_style": ["休闲", "百搭"], "silhouette": ["厚底"],
                "colors": ["米白", "浅棕"], "selling_patterns": ["轻便舒适"]}


def sample_values(kind: str) -> dict:
    """模板预览用的示例取值。"""
    if kind == "brief":
        return prompts.brief_prompt_values("示例需求：厚底休闲女鞋，简约百搭",
                                           SAMPLE_TREND, "default")
    item = prompts.SCENE_LIBRARY["studio"]
    if kind == "creative":
        return {"label": item["label"], "description": "示例需求：厚底休闲女鞋",
                "scene": item["scene"], "style": item["style"],
                "variant": prompts.variant_text("default")}
    return {"label": item["label"], "subject": "示例商品：白色厚底休闲女鞋",
            "scene": item["scene"], "style": item["style"],
            "variant": prompts.variant_text("default")}


def preview(kind: str, content: str) -> str:
    return prompts.render(content or "", **sample_values(kind if kind in KINDS else "brief"))
