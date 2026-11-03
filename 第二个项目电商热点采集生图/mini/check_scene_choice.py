# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"E:\Ai code\第二个项目电商热点采集生图")

from sqlalchemy import text
from hotshot import db, prompts, vlm
from hotshot.config import settings

with db.get_engine().connect() as conn:
    row = conn.execute(text(
        "select id, local_path from product_image where status='ok' order by id limit 1"
    )).mappings().first()
print("参考图:", dict(row))

path = settings.root / row["local_path"]
print("文件存在:", path.exists(), "| api_key 已配置:", bool(settings.api_key))

picked = vlm.choose_scenes(path, prompts.SCENE_LIBRARY, limit=2, description="休闲风女鞋")
print("choose_scenes 返回:", picked)
print("是否都在菜单里:", all(k in prompts.SCENE_LIBRARY for k in picked))
