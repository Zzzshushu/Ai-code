"""产物查询：跨 product_item 取产物 + 商品信息（导出 / API / 报表复用）。"""
from sqlalchemy import select

from hotshot.models import generated_asset, product_item


def asset_stmt(ids=None, product_ids=None, status=None, review_status=None,
               scene=None, model=None, picked=None, product_title_like=None):
    """构造产物 + 商品信息查询；返回列名唯一（产物 id 别名为 asset_id）。"""
    stmt = select(
        generated_asset.c.id.label("asset_id"),
        generated_asset.c.product_id,
        generated_asset.c.source_image_id,
        generated_asset.c.mode,
        generated_asset.c.ref_variant,
        generated_asset.c.model,
        generated_asset.c.scene,
        generated_asset.c.scene_label,
        generated_asset.c.variant,
        generated_asset.c.prompt,
        generated_asset.c.size,
        generated_asset.c.local_path,
        generated_asset.c.status,
        generated_asset.c.review_status,
        generated_asset.c.review_note,
        generated_asset.c.quality_score,
        generated_asset.c.pick,
        generated_asset.c.template_id,
        generated_asset.c.cost,
        generated_asset.c.thumb_path,
        generated_asset.c.created_at,
        product_item.c.title,
        product_item.c.url,
        product_item.c.platform,
        product_item.c.site,
        product_item.c.category,
        product_item.c.rank,
    ).join(product_item, product_item.c.id == generated_asset.c.product_id)

    if ids:
        stmt = stmt.where(generated_asset.c.id.in_(tuple(ids)))
    if product_ids:
        stmt = stmt.where(generated_asset.c.product_id.in_(tuple(product_ids)))
    if status:
        stmt = stmt.where(generated_asset.c.status == status)
    else:
        # 默认不展示被「闸门回绕重生」替换掉的旧产物
        stmt = stmt.where(generated_asset.c.status != "superseded")
    if review_status:
        stmt = stmt.where(generated_asset.c.review_status == review_status)
    if scene:
        stmt = stmt.where(generated_asset.c.scene == scene)
    if model:
        stmt = stmt.where(generated_asset.c.model == model)
    if picked:
        stmt = stmt.where(generated_asset.c.pick == 1)
    if product_title_like:
        stmt = stmt.where(product_item.c.title.like(f"%{product_title_like}%"))
    return stmt.order_by(generated_asset.c.pick.desc(), generated_asset.c.id.desc())


def fetch_assets(engine, limit: int = 500, **filters) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(asset_stmt(**filters).limit(limit)).mappings().all()
    return [dict(row) for row in rows]
