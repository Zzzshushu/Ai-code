"""图片处理：下载 / 校验 / 归一化 / 缩略图 / 指纹。

对应方案 6.3：不做任何绕过，失败即标记；输出统一为 RGB JPEG。
"""
import io
import logging
from pathlib import Path

from PIL import Image, ImageOps

from hotshot import net
from hotshot.config import settings

logger = logging.getLogger("hotshot.imageops")


def fetch_bytes(source: str) -> bytes:
    """支持 http(s) 直链与本地路径。"""
    if source.startswith(("http://", "https://")):
        return net.get(source, timeout=30).content
    return Path(source).read_bytes()


def load_image(raw: bytes, min_side: int | None = None) -> Image.Image:
    """打开图片并做基础校验（可打开、尺寸达标、统一 RGB）。"""
    image = Image.open(io.BytesIO(raw))
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        background = Image.new("RGB", image.size, (255, 255, 255))
        rgba = image.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        image = background
    else:
        image = image.convert("RGB")
    if min(image.size) < (min_side or settings.min_image_side):
        raise ValueError(f"图片尺寸过小：{image.size}")
    return image


def make_reference_grid(paths, out_path, cols=2, cell=512) -> Path | None:
    """把多张参考图拼成一张方格图（借鉴式创作：参考图池 -> 单张输入）。

    返回 out_path；没有可用图时返回 None。空白区域用白色填充，统一为 RGB。
    """
    images = []
    for raw in list(paths)[: max(1, cols) * max(1, cols)]:
        path = Path(raw)
        if not path.exists():
            continue
        try:
            im = Image.open(path)
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((cell, cell))
            canvas = Image.new("RGB", (cell, cell), (255, 255, 255))
            canvas.paste(im, ((cell - im.width) // 2, (cell - im.height) // 2))
            images.append(canvas)
        except Exception:  # noqa: BLE001
            logger.warning("参考图拼接失败，跳过：%s", path)
            continue
    if not images:
        return None
    cols_used = min(max(1, cols), len(images))
    rows = (len(images) + cols_used - 1) // cols_used
    grid = Image.new("RGB", (cols_used * cell, rows * cell), (255, 255, 255))
    for index, im in enumerate(images):
        grid.paste(im, ((index % cols_used) * cell, (index // cols_used) * cell))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    grid.save(out_path, quality=92)
    return out_path


def normalize(image: Image.Image, max_side: int | None = None) -> Image.Image:
    max_side = max_side or settings.image_max_side
    if max(image.size) > max_side:
        scale = max_side / max(image.size)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    return image


def save_jpeg(image: Image.Image, path: Path, quality: int = 92) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="JPEG", quality=quality)
    return path


def make_thumb(image: Image.Image, path: Path, size: tuple[int, int] = (240, 240)) -> Path:
    thumb = image.copy()
    thumb.thumbnail(size, Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(path, format="JPEG", quality=85)
    return path


def phash(image: Image.Image, hash_size: int = 8) -> str:
    """感知哈希（不引第三方库）：用于跨商品图片去重。"""
    small = image.convert("L").resize((hash_size, hash_size), Image.Resampling.LANCZOS)
    pixels = list(small.getdata())
    average = sum(pixels) / len(pixels)
    bits = "".join("1" if value > average else "0" for value in pixels)
    return f"{int(bits, 2):0{hash_size * hash_size // 4}x}"


def phash_dct(image: Image.Image, size: int = 32, keep: int = 8,
              method: str = "median") -> str:
    """DCT 感知哈希（丢掉 DC、只用低频交流分量）——**聚类专用**，不要替换 `phash()`。

    为什么需要它：`phash()` 是 aHash，拿**全图均值**当阈值。白底商品图里大面积接近
    255 的区域会把均值拉高，导致绝大多数像素低于均值、大量 bit 恒为 0，于是不同商品
    的哈希系统性趋同（实测负例距离中位数被压到 10 上下，而纯随机理论值是 32）——
    判别力是被这个机制吃掉的，调阈值救不回来。DCT 版本丢掉 DC 项，负例距离回到接近
    随机的水平，同源/非同源的分离度明显更好。

    返回 63bit 的 16 位十六进制串（最高位恒为 0），长度与 `phash()` 一致，
    可直接喂给 `clustering.distance()`。`method` 取 `median` 或 `mean`，
    两者都可用，标定时应当都测（median 对离群系数更稳）。
    """
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - numpy 在 requirements 里
        raise RuntimeError("phash_dct 需要 numpy（requirements.txt 已声明）") from exc

    gray = np.asarray(image.convert("L").resize((size, size), Image.Resampling.LANCZOS),
                      dtype=float)
    axis = np.arange(size)
    basis = np.cos(np.pi * (2 * axis[None, :] + 1) * axis[:, None] / (2 * size))
    coeffs = basis @ gray @ basis.T
    ac = coeffs[:keep, :keep].flatten()[1:]          # 丢掉 DC
    threshold = float(np.median(ac)) if method == "median" else float(ac.mean())
    bits = "".join("1" if value > threshold else "0" for value in ac)
    return f"{int(bits, 2):0{keep * keep // 4}x}"


def brightness(image: Image.Image) -> float:
    """0~255 平均亮度。"""
    small = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    data = list(small.getdata())
    return sum(data) / len(data)


def is_near_solid(image: Image.Image, tolerance: float = 6.0) -> bool:
    """是否接近纯色（黑图/白图/崩坏图）——质量闸门用。"""
    small = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    data = list(small.getdata())
    average = sum(data) / len(data)
    std = (sum((value - average) ** 2 for value in data) / len(data)) ** 0.5
    return std < tolerance


def ingest(source: str, dest_dir: Path, stem: str) -> dict:
    """下载 -> 校验 -> 归一化 -> 落盘 + 缩略图 + 指纹，返回元数据。"""
    raw = fetch_bytes(source)
    image = normalize(load_image(raw))
    path = save_jpeg(image, dest_dir / f"{stem}.jpg")
    thumb = make_thumb(image, dest_dir / f"{stem}_thumb.jpg")
    return {
        "local_path": str(path.relative_to(settings.root)).replace("\\", "/"),
        "thumb_path": str(thumb.relative_to(settings.root)).replace("\\", "/"),
        "width": image.width,
        "height": image.height,
        "bytes": path.stat().st_size,
        "phash": phash(image),
    }


def thumb_from_file(src: Path, dest: Path, size: tuple[int, int] = (320, 320)) -> Path | None:
    """给已落盘的图（生图产物）补一张缩略图；失败返回 None，不影响主流程。"""
    try:
        image = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        logger.warning("生成缩略图失败 %s：%s", src, exc)
        return None
    return make_thumb(image, dest, size)
