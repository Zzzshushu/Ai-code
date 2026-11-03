"""使用 OpenAI 兼容图像接口生成公众号文章封面。"""
import base64
import hashlib
import io
import logging
from pathlib import Path

import requests
from PIL import Image

from hotpress.config import settings

logger = logging.getLogger("hotpress.imagegen")

COVER_SIZE = (900, 383)


def available() -> bool:
    return bool((settings.image_api_key or settings.llm_api_key) and settings.image_model)


def _prompt(title: str) -> str:
    return (
        "Use case: ads-marketing\n"
        "Asset type: 微信公众号文章封面配图\n"
        f"Primary request: 根据文章标题创作一张能够准确表达主题的封面视觉：{title}\n"
        "Scene/backdrop: 与标题内容直接相关的现代编辑插画或电影感场景\n"
        "Style/medium: 高质量数字插画或精致 3D 视觉，科技媒体风格，画面干净，有新闻感\n"
        "Composition/framing: 横向宽幅，主体位于画面中央，保留适量负空间，适合作为文章封面\n"
        "Lighting/mood: 清晰、现代、有层次，避免昏暗和过度抽象\n"
        "Constraints: 只生成视觉画面，不生成任何文字、字母、数字、标题、水印、logo 或界面元素\n"
        "Avoid: 低清晰度、模糊、畸形人体、重复人物、杂乱排版、可识别的品牌标识"
    )


def _cache_path(title: str) -> Path:
    digest = hashlib.sha256(
        f"{settings.image_model}:{settings.image_size}:{title}".encode("utf-8")
    ).hexdigest()[:20]
    return Path(settings.image_output_dir) / f"{digest}.png"


def _normalize_cover(content: bytes) -> bytes:
    image = Image.open(io.BytesIO(content)).convert("RGB")
    target_ratio = COVER_SIZE[0] / COVER_SIZE[1]
    source_ratio = image.width / image.height
    if source_ratio > target_ratio:
        crop_width = round(image.height * target_ratio)
        left = (image.width - crop_width) // 2
        image = image.crop((left, 0, left + crop_width, image.height))
    else:
        crop_height = round(image.width / target_ratio)
        top = (image.height - crop_height) // 2
        image = image.crop((0, top, image.width, top + crop_height))
    image = image.resize(COVER_SIZE, Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _decode_image(data: dict) -> bytes | None:
    item = (data.get("data") or [{}])[0]
    b64 = item.get("b64_json")
    if b64:
        return base64.b64decode(b64)
    url = item.get("url")
    if url:
        response = requests.get(url, timeout=settings.image_timeout)
        response.raise_for_status()
        return response.content
    images = data.get("images") or []
    if images:
        image_url = images[0].get("url")
        if image_url:
            response = requests.get(image_url, timeout=settings.image_timeout)
            response.raise_for_status()
            return response.content
    return None


def generate_cover(title: str) -> bytes | None:
    if not available():
        return None

    cache_path = _cache_path(title)
    if cache_path.exists():
        return cache_path.read_bytes()

    base_url = (settings.image_base_url or settings.llm_base_url).rstrip("/")
    api_key = settings.image_api_key or settings.llm_api_key
    try:
        response = requests.post(
            f"{base_url}/images/generations",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.image_model,
                "prompt": _prompt(title),
                "size": settings.image_size,
                "n": 1,
            },
            timeout=settings.image_timeout,
        )
        response.raise_for_status()
        content = _decode_image(response.json())
        if not content:
            raise RuntimeError("图像接口没有返回图片数据")
        normalized = _normalize_cover(content)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(normalized)
        return normalized
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI 封面生成失败，将使用默认封面：%s", exc)
        return None
