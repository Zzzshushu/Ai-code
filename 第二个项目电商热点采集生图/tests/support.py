# -*- coding: utf-8 -*-
"""测试公共设施：每个用例一套临时数据库 + 临时输出根目录。

settings 是模块级单例、db.get_engine() 有进程内缓存，所以用例必须显式改
settings 属性并清掉 db._engine，否则测试会连到真实 hotshot.db。
"""
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from hotshot import db
from hotshot.config import settings
from hotshot.models import generated_asset, product_image, product_item

_TEMP_KEYS = ("root", "db_url", "out_dir", "data_dir")


class TempEnvMixin:
    """混入 unittest.TestCase：setUp 时把 settings 指向临时目录。"""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="hotshot_test_"))
        self._orig = {key: getattr(settings, key) for key in _TEMP_KEYS}
        settings.root = self.tmp
        settings.out_dir = self.tmp / "output"
        settings.data_dir = self.tmp / "data"
        settings.db_url = f"sqlite:///{(self.tmp / 'test.db').as_posix()}"
        db._engine = None
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        engine = db._engine
        if engine is not None:
            engine.dispose()
        db._engine = None
        for key, value in self._orig.items():
            setattr(settings, key, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @property
    def engine(self):
        return db.get_engine()


def add_product(engine, origin_id="p1", title="测试商品", platform="suning",
                match_score=None, **extra):
    """写一条 product_item，返回主键。"""
    values = {
        "platform": platform, "origin_id": origin_id, "title": title,
        "site": "测试站", "category": "女鞋", "match_score": match_score,
        "collected_at": datetime.now(), "updated_at": datetime.now(),
    }
    values.update(extra)
    with engine.begin() as conn:
        return conn.execute(product_item.insert().values(**values)).inserted_primary_key[0]


def make_png(path: Path, size=(512, 512), color=(210, 200, 190)) -> Path:
    """造一张非纯色的真实 PNG（闸门会拦纯色/黑图）。"""
    from PIL import Image, ImageDraw

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    draw.ellipse((size[0] * 0.22, size[1] * 0.18, size[0] * 0.78, size[1] * 0.82),
                 fill=(58, 68, 92))
    draw.rectangle((size[0] * 0.1, size[1] * 0.85, size[0] * 0.9, size[1] * 0.95),
                   fill=(150, 120, 100))
    image.save(path)
    return path


def add_image(engine, product_id, rel_path, phash="phash-0001", status="ok", **extra):
    """写一条 product_image（local_path 为相对 settings.root 的路径）。"""
    values = {
        "product_id": product_id, "role": "main",
        "source_url": f"http://example.test/{rel_path}",
        "local_path": rel_path, "status": status, "phash": phash,
        "width": 512, "height": 512,
    }
    values.update(extra)
    with engine.begin() as conn:
        return conn.execute(product_image.insert().values(**values)).inserted_primary_key[0]


def add_asset(engine, product_id, **extra):
    """写一条 generated_asset，返回主键。"""
    values = {
        "product_id": product_id, "mode": "i2i", "model": "Qwen/Qwen-Image-Edit-2509",
        "scene": "home", "status": "ok", "review_status": "pending", "cost": 0,
    }
    values.update(extra)
    with engine.begin() as conn:
        return conn.execute(generated_asset.insert().values(**values)).inserted_primary_key[0]


def utcnow() -> datetime:
    """UTC 当前时间（naive），与库里 CURRENT_TIMESTAMP 的口径一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)
