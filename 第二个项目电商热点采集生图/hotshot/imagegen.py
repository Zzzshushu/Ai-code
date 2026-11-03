"""生图适配器：实测确认的接口形态（JSON + image(base64) + image_size + batch_size）。

    POST {base_url}/images/generations
    { "model": ..., "prompt": ..., "image": "data:image/jpeg;base64,...",
      "image_size": "1024x1024", "batch_size": 1 }

返回 {"images": [{"url": ...}]}，url 是临时签名地址（约 24 小时过期），
因此必须立刻下载落盘——这也是产物表只存本地路径的原因。

`image`（参考图）只有编辑型模型会真正读进去，文生图模型收到也会静默忽略，
见下面 REFERENCE_MODELS 的说明——所以只对支持的模型才把参考图发出去。
"""
import base64
import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from hotshot import settings_store
from hotshot.config import settings

logger = logging.getLogger("hotshot.imagegen")

# 会把 `image` 参考图真正吃进模型的编辑型模型白名单。
# 2026-10-08 实测：拿「品红三角 + 青绿底 + 底部黑条」当参考图，要求模型原样复刻，
# Qwen/Qwen-Image 与 Tongyi-MAI/Z-Image-Turbo 的产物里都没有这张图（一个画成青绿
# 多面体，一个画成平面色块），证明文生图模型会静默忽略 image。因此非白名单模型
# 不再传参考图：既避免报告里出现「参考图 原图」这种与实际不符的标注，也省掉
# base64 的传输开销。
REFERENCE_MODELS = frozenset({"Qwen/Qwen-Image-Edit", "Qwen/Qwen-Image-Edit-2509"})

# 当前不该再被选中发起新请求的模型（UI 模型下拉会过滤掉）：
#   Qwen/Qwen-Image-Edit / -2509 —— 2026-10-08 实测对任何请求都不返回，
#     120s / 240s / 300s 全部读超时；同一时刻 Qwen/Qwen-Image 12s 正常出图。
#   baidu/ERNIE-Image-Turbo —— 2026-10-08 查网关模型列表已不存在。
# 两者都留在价目表里，用于历史产物的成本显示。
UNAVAILABLE_MODELS = frozenset({
    "Qwen/Qwen-Image-Edit",
    "Qwen/Qwen-Image-Edit-2509",
    "baidu/ERNIE-Image-Turbo",
})


def supports_reference(model: str) -> bool:
    """该模型是否会把参考图喂进模型（决定要不要发 `image` 字段）。"""
    return (model or "") in REFERENCE_MODELS


@dataclass
class GenResult:
    images: list[bytes] = field(default_factory=list)
    error: str = ""
    cached: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.images)


def available() -> bool:
    return bool(settings.api_key and settings.image_model)


def cache_key(prompt: str, ref_path: Path | None, size: str, model: str, ref_phash: str = "",
              seed: int | None = None) -> str:
    """缓存键：模型 + 尺寸 + 提示词 + 参考图指纹，命中即复用，避免重复计费。

    ref_phash 传参考图指纹；用擦除文字后的参考图时约定加 "clean:" 前缀——感知哈希
    对小块文字不敏感（实测同一张图擦除前后 phash 相同），不加前缀会误命中旧产物。
    """
    fingerprint = f"{model}|{size}|{prompt}|{ref_phash or (ref_path.name if ref_path else '')}"
    if seed is not None:
        fingerprint += f"|seed={seed}"
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:32]


def seed_for(text: str, salt: str = "") -> int:
    """从文本推导稳定的随机种子（0..2^31-1）。

    同一请求永远得到同一 seed（缓存稳定、可复现）；不同场景/变体/描述得到不同
    seed，迫使生图模型换一套采样，避免同一句提示词每次撞出几乎一样的图。
    """
    digest = hashlib.sha256(f"{salt}|{text}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % (2 ** 31)


def _cache_path(key: str) -> Path:
    return settings.gen_dir / "cache" / f"{key}.png"


_qps_lock = threading.Lock()
_last_call_at = 0.0


def _throttle_qps() -> None:
    """生图全局 QPS 限制（默认 1 次/秒）：避免瞬时并发触发网关限流。

    只作用于真正调用模型的请求；缓存命中不等待。
    """
    global _last_call_at
    # 设置页改过的 QPS 优先（进程内缓存），否则回退 .env
    qps = settings_store.cached_limits().get("image_qps", settings.image_qps)
    if qps <= 0:
        return
    interval = 1.0 / qps
    with _qps_lock:
        delta = time.monotonic() - _last_call_at
        if delta < interval:
            time.sleep(interval - delta)
        _last_call_at = time.monotonic()


def _first_image(payload: dict, timeout: float) -> bytes | None:
    items = payload.get("images") or payload.get("data") or []
    if isinstance(items, dict):
        items = [items]
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            response = requests.get(item["url"], timeout=timeout)
            response.raise_for_status()
            return response.content
    return None


def generate(prompt: str, ref_path: Path | None = None, *, size: str | None = None,
             model: str | None = None, use_cache: bool = True, ref_phash: str = "",
             seed: int | None = None) -> GenResult:
    """生成一张图。命中缓存时不调用模型。"""
    if not available():
        return GenResult(error="未配置生图模型或 API Key")

    size = size or settings.image_size
    model = model or settings.image_model
    key = cache_key(prompt, ref_path, size, model, ref_phash, seed)
    cache_file = _cache_path(key)
    if use_cache and cache_file.exists():
        return GenResult(images=[cache_file.read_bytes()], cached=True)

    body: dict = {"model": model, "prompt": prompt, "image_size": size, "batch_size": 1}
    if seed is not None:
        body["seed"] = seed
    if ref_path is not None and supports_reference(model):
        body["image"] = "data:image/jpeg;base64," + base64.b64encode(ref_path.read_bytes()).decode()

    try:
        _throttle_qps()
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/images/generations",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body,
            timeout=settings.image_timeout,
        )
        if response.status_code != 200:
            return GenResult(error=f"HTTP {response.status_code} {response.text[:200]}")
        blob = _first_image(response.json(), settings.image_timeout)
        if not blob:
            return GenResult(error="接口返回中没有图片数据")
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(blob)
        return GenResult(images=[blob])
    except Exception as exc:  # noqa: BLE001
        logger.warning("生图失败：%s", exc)
        return GenResult(error=str(exc)[:200])
