"""图片 Service：薄转发 `hotpress.imagegen`（生图适配器本轮不迁移）。"""
from hotpress import imagegen


def generate_cover(title, cache_key=None):
    return imagegen.generate_cover(title, cache_key=cache_key)