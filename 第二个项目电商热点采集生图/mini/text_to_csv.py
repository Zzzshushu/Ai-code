# -*- coding: utf-8 -*-
"""把「复制出来的一段文本」转成 data/products.csv 的商品清单行。

使用场景：官方联盟接口（淘宝客 27939 等）还在审批时，从任何后台把商品信息
复制出来，一条命令追加进商品清单，Web 选「商品清单」即可跑通
采集 -> 分析 -> 生图 -> 审核导出 全流程。

支持的输入形态
--------------
1) 表格（在网页表格里选中复制，列之间是 Tab）：
       商品标题        价格     主图链接                 商品链接
       真皮女鞋...     129.90   https://img.../a.jpg    https://item...
   有表头就按表头认列（标题/名称、价格/售价、图片/主图、链接/url、类目/分类），
   没有表头就按「先出现的图当主图、先出现的商品链接当 url」来猜。

2) 分块文本（每块一个商品，块之间空行分隔；没有空行时按标题行切块）：
       真皮女鞋春秋新款百搭休闲鞋
       ¥129.90
       https://item.taobao.com/item.htm?id=654321
       https://img.alicdn.com/imgextra/i1/xxx.jpg_430x430q90.jpg

3) 纯图片链接：只贴一串图片地址也能用，缺标题的会用「图片-序号」占位（会提示）。

图片地址会自动去掉 alicdn 压缩后缀还原成原图；站点按链接域名猜；
不指定 --category 时按标题里的「女/男/童」猜类目。

示例
----
    python -X utf8 mini/text_to_csv.py --clipboard            # 预览，不写文件
    python -X utf8 mini/text_to_csv.py --clipboard --write    # 追加进 data/products.csv
    python -X utf8 mini/text_to_csv.py --file paste.txt --write --category 女鞋
"""
import argparse
import csv
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hotshot.sources.taobao_union_source import big_image  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "products.csv"
COLUMNS = ("category", "title", "price", "image_url", "url", "shop", "site")
HEADER = ",".join(COLUMNS)

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".heic")
IMAGE_HOST_HINTS = ("alicdn.com", "tbcdn", "imgservice", "suning.cn", "pddpic",
                    "360buyimg", "dangdang", "img.", "/img/", "image")

SITE_BY_HOST = (
    ("taobao.com", "淘宝"), ("tmall.com", "天猫"), ("alicdn.com", "淘宝"),
    ("tbcdn", "淘宝"), ("jd.com", "京东"), ("360buyimg", "京东"),
    ("pinduoduo.com", "拼多多"), ("yangkeduo.com", "拼多多"), ("pddpic", "拼多多"),
    ("suning.com", "苏宁"), ("suning.cn", "苏宁"), ("dangdang.com", "当当"),
)

HEADER_FIELDS = (
    ("image_url", ("主图", "图片", "封面", "image", "img", "pic")),
    ("url", ("商品链接", "推广链接", "链接", "地址", "url", "link")),
    ("title", ("标题", "名称", "商品名", "宝贝名", "title", "name")),
    ("price", ("券后", "到手", "价格", "售价", "price")),
    ("category", ("类目", "分类", "category")),
    ("shop", ("店铺", "商家", "shop", "mall")),
)

_URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]，。；、）】]+")
_PRICE_PATTERNS = (
    re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)"),
    re.compile(r"(\d+(?:\.\d+)?)\s*元"),
    re.compile(r"^\s*(\d+\.\d{1,2})\s*$"),
    re.compile(r"^\s*(\d{1,6})\s*$"),
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _find_urls(text: str) -> list[str]:
    """按出现顺序取文本里的 http(s) 链接，去掉尾部的标点。"""
    urls = []
    for raw in _URL_RE.findall(text or ""):
        url = raw.rstrip(".,;:!?、，。；：！）)】]")
        if url and url not in urls:
            urls.append(url)
    return urls


def _normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    return url


def _is_image(url: str) -> bool:
    """判断链接是不是图片：看扩展名或常见图床域名。"""
    url = _normalize_url(url).lower()
    if not url:
        return False
    path = url.split("?")[0]
    if path.endswith(IMAGE_EXT):
        return True
    # xxx.jpg_430x430q90.jpg 这种带压缩后缀的也算
    if any(re.search(ext.replace(".", r"\.") + r"_", path) for ext in (".jpg", ".jpeg", ".png")):
        return True
    return any(hint in url for hint in IMAGE_HOST_HINTS)


def _parse_price(text: str) -> float | None:
    text = (text or "").strip()
    if not text or "://" in text:
        return None
    for pattern in _PRICE_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                value = float(match.group(1))
            except ValueError:
                continue
            if 0 < value < 10_000_000:
                return value
    return None


def guess_site(*urls: str) -> str:
    for url in urls:
        lowered = (url or "").lower()
        for host, site in SITE_BY_HOST:
            if host in lowered:
                return site
    return ""


def guess_category(title: str) -> str:
    if "童" in title:
        return "童鞋"
    if "女" in title:
        return "女鞋"
    if "男" in title:
        return "男鞋"
    return ""


def _is_titleish(line: str) -> bool:
    """像商品标题的行：有中文、够长、不是链接、不是价格/销量。"""
    line = line.strip()
    if len(line) < 6 or "://" in line:
        return False
    if not _CJK_RE.search(line):
        return False
    return _parse_price(line) is None


def _is_standalone_image_line(line: str) -> bool:
    """整行只有一个图片链接（纯图片列表的典型形态）。"""
    line = line.strip()
    urls = _find_urls(line)
    return len(urls) == 1 and line == urls[0] and _is_image(urls[0])


def _map_header(cells: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    used: set[str] = set()
    for idx, cell in enumerate(cells):
        text = (cell or "").strip().lower()
        if not text:
            continue
        for field, keywords in HEADER_FIELDS:
            if field in used:
                continue
            if any(keyword.lower() in text for keyword in keywords):
                mapping[idx] = field
                used.add(field)
                break
    return mapping


def _looks_like_header(cells: list[str]) -> bool:
    if not cells or any("://" in cell for cell in cells):
        return False
    return bool(_map_header(cells))


def _cells_to_record(cells: list[str], mapping: dict[int, str] | None = None) -> dict:
    cells = [(cell or "").strip() for cell in cells]
    record = {key: "" for key in COLUMNS}
    record["price"] = None
    mapped: set[int] = set()

    for idx, field in (mapping or {}).items():
        if idx >= len(cells) or not cells[idx]:
            continue
        raw = cells[idx]
        if field == "price":
            value = _parse_price(raw)
            if value is None:
                continue
            record["price"] = value
        elif field in ("image_url", "url"):
            record[field] = _normalize_url(raw)
        else:
            record[field] = raw
        mapped.add(idx)

    rest = [cell for idx, cell in enumerate(cells) if idx not in mapped]
    urls = _find_urls(" ".join(rest))
    images = [url for url in urls if _is_image(url)]
    others = [url for url in urls if not _is_image(url)]
    if not record["image_url"] and images:
        record["image_url"] = images[0]
    if not record["url"]:
        record["url"] = others[0] if others else ""

    if record["price"] is None:
        for cell in rest:
            value = _parse_price(cell)
            if value is not None:
                record["price"] = value
                break

    if not record["title"]:
        candidates = [c for c in rest if c and "://" not in c and _parse_price(c) is None]
        if candidates:
            record["title"] = max(candidates, key=len)

    if record["url"] and not _is_image(record["url"]):
        record["url"] = _normalize_url(record["url"])
    if record["image_url"]:
        record["image_url"] = big_image(record["image_url"])
    if not record["url"]:
        # 没有商品链接时退回主图（此时 image_url 已还原成大图）
        record["url"] = record["image_url"]
    if not record["site"]:
        record["site"] = guess_site(record["url"], record["image_url"])
    return record


def _split_blocks(lines: list[str]) -> list[list[str]]:
    """按空行切块；块内若出现多个标题行，再按标题行切开。"""
    chunks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line:
            current.append(line)
        elif current:
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)

    blocks: list[list[str]] = []
    for chunk in chunks:
        titles = [i for i, line in enumerate(chunk) if _is_titleish(line)]
        if len(titles) <= 1:
            # 整块都是「一行一个图片链接」时，一行一个商品（纯图片列表）
            if not titles and len(chunk) > 1 and all(_is_standalone_image_line(line) for line in chunk):
                blocks.extend([line] for line in chunk)
            else:
                blocks.append(chunk)
            continue
        for pos, start in enumerate(titles):
            end = titles[pos + 1] if pos + 1 < len(titles) else len(chunk)
            blocks.append(chunk[start:end])
    return blocks


def parse_text(text: str) -> list[dict]:
    """把一段文本解析成商品记录（可能含字段不全的项，由调用方过滤）。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    lines = [line.strip() for line in text.split("\n")]
    filled = [line for line in lines if line]
    if not filled:
        return []

    tabbed = [line for line in filled if "\t" in line]
    if tabbed and len(tabbed) >= max(1, int(len(filled) * 0.6)):
        rows = [line.split("\t") for line in filled]
        mapping = _map_header(rows[0]) if _looks_like_header(rows[0]) else None
        if mapping:
            rows = rows[1:]
        return [_cells_to_record(row, mapping) for row in rows]

    return [_cells_to_record(block) for block in _split_blocks(lines)]


def _finalize(records: list[dict], category: str) -> tuple[list[dict], list[dict], int]:
    """补齐类目/占位标题，分成「可用」和「字段不全」两拨。"""
    good: list[dict] = []
    bad: list[dict] = []
    for record in records:
        if not record.get("image_url"):
            bad.append(record)
            continue
        if not record.get("category"):
            record["category"] = category or guess_category(record.get("title") or "")
        if not record.get("url"):
            record["url"] = record["image_url"]
        good.append(record)

    for index, record in enumerate(good, start=1):
        if not record.get("title"):
            record["title"] = f"图片-{index}"
    return good, bad, len(bad)


def read_existing_keys(path: Path) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    if not path.exists():
        return keys
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                title = (row.get("title") or "").strip()
                image = (row.get("image_url") or "").strip()
                if title or image:
                    keys.add((title, image))
    except Exception:
        return keys
    return keys


def write_rows(path: Path, records: list[dict], mode: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "overwrite" or not path.exists():
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            handle.write(HEADER + "\n")
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COLUMNS), extrasaction="ignore")
        for record in records:
            row = dict(record)
            row["price"] = "" if row.get("price") in (None, "") else row["price"]
            writer.writerow({key: row.get(key, "") for key in COLUMNS})


def read_clipboard() -> str:
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        text = root.clipboard_get()
        root.destroy()
        return text
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True, text=True, timeout=20,
        )
        if result.returncode == 0:
            return result.stdout
    except Exception:
        pass
    raise RuntimeError("读取剪贴板失败：改用 --file / --text，或把内容直接粘到标准输入")


def _read_input(args) -> str:
    if args.clipboard:
        return read_clipboard()
    if args.file:
        return Path(args.file).read_text(encoding="utf-8-sig")
    if args.text:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise RuntimeError("没有输入：用 --clipboard / --file / --text，或把内容粘到标准输入")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把复制出来的商品文本转成 data/products.csv（默认只预览，加 --write 才落盘）",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--clipboard", action="store_true", help="从剪贴板读取")
    source.add_argument("--file", help="从文本文件读取")
    source.add_argument("--text", help="直接把文本写在参数里")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 CSV，默认 data/products.csv")
    parser.add_argument("--category", default="", help="统一指定类目；不填则按标题猜（女/男/童）")
    parser.add_argument("--mode", choices=("append", "overwrite"), default="append",
                        help="append 追加（默认，自动跳过重复）/ overwrite 覆盖")
    parser.add_argument("--write", action="store_true", help="真正写入；不加则只预览")
    args = parser.parse_args(argv)

    try:
        text = _read_input(args)
    except Exception as exc:
        print(f"[错误] {exc}")
        return 2

    records = parse_text(text)
    if not records:
        print("[提示] 没解析出内容，检查一下复制的是不是商品信息")
        return 1

    good, bad, bad_count = _finalize(records, args.category)
    out_path = Path(args.out)
    existing = read_existing_keys(out_path) if args.mode == "append" else set()

    fresh: list[dict] = []
    duplicates = 0
    for record in good:
        key = (record["title"], record["image_url"])
        if key in existing:
            duplicates += 1
            continue
        existing.add(key)
        fresh.append(record)

    print(f"解析 {len(records)} 条 -> 可用 {len(good)} 条，其中新增 {len(fresh)} 条，"
          f"重复跳过 {duplicates} 条，缺主图跳过 {bad_count} 条")
    for index, record in enumerate(fresh, start=1):
        price = record["price"] if record["price"] not in (None, "") else "-"
        placeholder = "  [标题是占位，建议改一下]" if record["title"].startswith("图片-") else ""
        print(f"\n[{index}] {record['title']}{placeholder}")
        print(f"    类目={record['category'] or '-'}  价格={price}  站点={record['site'] or '-'}")
        print(f"    主图={record['image_url']}")
        print(f"    链接={record['url']}")

    if bad_count:
        print(f"\n[提示] 有 {bad_count} 条没有图片链接，已跳过：图片是生图的必需输入")

    if not args.write:
        print(f"\n（预览模式，未写入 {out_path}。确认无误后加 --write 落盘）")
        return 0
    if not fresh:
        print("\n没有新增内容，文件未改动")
        return 0

    write_rows(out_path, fresh, args.mode)
    print(f"\n已写入 {out_path}（{args.mode}）")
    print(f"下一步：Web 里把数据源选成「商品清单」即可开跑，或用 "
          f"python -m hotshot.cli --source csv --limit {len(fresh)} 试跑")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
