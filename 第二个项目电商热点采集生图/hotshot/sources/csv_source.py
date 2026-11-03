"""清单数据源：从 data/products.csv 读取商品。

兜底通道——主流电商站点要么 JS 渲染、要么 robots 明确禁止抓取，官方联盟
接口需要资质审批。用「商品清单」可以在没有 API 权限的情况下把全流程跑通：
在联盟后台挑好货，把标题、价格、大图直链、推广链接填进 CSV 即可，上层不变。

CSV 列：category,title,price,image_url,url,shop,site（表头一行，之后每行一个商品）
其中 image_url 建议填「大图直链」——阿里系 CDN 的 `xxx.jpg_430x430q90.jpg`
这类尺寸后缀去掉后就是原图。
"""
import csv
import hashlib

from hotshot.config import settings
from hotshot.sources import NormalizedProduct

DEFAULT_FILE = "products.csv"
PLATFORM = "csv"


def available() -> tuple[bool, str]:
    """清单文件存在且至少有一行商品才可用，否则给出可照做的提示。"""
    file_path = settings.data_dir / DEFAULT_FILE
    if not file_path.exists():
        return False, (f"未找到 {file_path}；新建该文件，首行写表头 "
                       "category,title,price,image_url,url,shop,site")
    try:
        with file_path.open(encoding="utf-8-sig", newline="") as handle:
            for _ in csv.DictReader(handle):
                return True, ""
    except Exception as exc:
        return False, f"读取 {file_path} 失败：{exc}"
    return False, (f"{file_path} 里还没有商品行；按表头 "
                   "category,title,price,image_url,url,shop,site 逐行填写")


def fetch(limit: int = 10, category: str | None = None, path: str | None = None) -> list[NormalizedProduct]:
    file_path = settings.data_dir / (path or DEFAULT_FILE)
    if not file_path.exists():
        raise FileNotFoundError(f"商品清单不存在：{file_path}")

    items: list[NormalizedProduct] = []
    with file_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            title = (row.get("title") or "").strip()
            image_url = (row.get("image_url") or "").strip()
            if not title or not image_url:
                continue
            if category and category not in (row.get("category") or ""):
                continue
            price = (row.get("price") or "").strip()
            try:
                price_value = float(price) if price else None
            except ValueError:
                price_value = None
            items.append(
                NormalizedProduct(
                    platform=PLATFORM,
                    site=(row.get("site") or "").strip(),
                    origin_id=hashlib.sha256(f"{title}|{image_url}".encode()).hexdigest()[:16],
                    title=title,
                    image_urls=[image_url],
                    price=price_value,
                    shop=(row.get("shop") or "").strip(),
                    category=(row.get("category") or "").strip(),
                    rank=len(items) + 1,
                    rank_type="manual",
                    url=(row.get("url") or image_url).strip(),
                    heat_metrics={"source": "csv"},
                )
            )
    return items[:limit]
