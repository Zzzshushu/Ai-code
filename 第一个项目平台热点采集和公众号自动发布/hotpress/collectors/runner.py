"""Scrapy 子进程运行器：隔离 Twisted reactor，并返回平台原始条目。"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from hotpress.config import settings


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ERROR_KEY = "__hotpress_error__"
STATUS_KEY = "__hotpress_status__"


class ScrapyRunError(RuntimeError):
    """Scrapy 采集失败；response.status_code 供统一错误提示识别 HTTP 状态。"""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.response = SimpleNamespace(status_code=status) if status is not None else None


def _tail(text: str, limit: int = 2000) -> str:
    text = (text or "").strip()
    return text[-limit:] if len(text) > limit else text


def _read_items(path: Path) -> list[dict]:
    if not path.exists():
        return []
    items = []
    with path.open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ScrapyRunError(
                    f"Scrapy 输出解析失败（第 {line_no} 行）：{exc}"
                ) from exc
    return items


def run_spider(spider_name: str, limit: int | None = None) -> list[dict]:
    """在独立进程中运行一个 Spider，返回 JSON Lines 中的原始条目。"""
    effective_limit = int(limit if limit is not None else settings.default_limit)
    with tempfile.TemporaryDirectory(prefix="hotpress_scrapy_") as tmp_dir:
        output_path = Path(tmp_dir) / "items.jsonl"
        command = [
            sys.executable,
            "-m",
            "scrapy.cmdline",
            "crawl",
            spider_name,
            "-a",
            f"limit={effective_limit}",
            "-O",
            output_path.as_uri(),
            "-s",
            "LOG_LEVEL=ERROR",
            "-s",
            "LOGSTATS_INTERVAL=0",
            "-s",
            "FEED_EXPORT_ENCODING=utf-8",
        ]
        env = os.environ.copy()
        env["SCRAPY_SETTINGS_MODULE"] = "hotpress.collectors.scrapy_settings"
        env["PYTHONIOENCODING"] = "utf-8"
        root = str(PROJECT_ROOT)
        existing_pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = (
            root if not existing_pythonpath
            else root + os.pathsep + existing_pythonpath
        )
        if settings.collector_proxy:
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[key] = settings.collector_proxy

        try:
            completed = subprocess.run(
                command,
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.collector_crawl_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ScrapyRunError(
                f"Scrapy 采集超时（>{settings.collector_crawl_timeout} 秒）"
            ) from exc
        except FileNotFoundError as exc:
            raise ScrapyRunError(f"Scrapy 启动失败：{exc}") from exc

        if completed.returncode != 0:
            detail = _tail(completed.stderr or completed.stdout)
            if "No module named 'scrapy'" in detail:
                raise ScrapyRunError("Scrapy 未安装，请先安装 requirements.txt 中的 scrapy 依赖")
            raise ScrapyRunError(
                f"Scrapy 采集进程退出码 {completed.returncode}：{detail}"
            )

        items = _read_items(output_path)

    for item in items:
        if isinstance(item, dict) and ERROR_KEY in item:
            status = item.get(STATUS_KEY)
            raise ScrapyRunError(
                str(item.get(ERROR_KEY) or "Scrapy 采集失败"),
                int(status) if status is not None else None,
            )
    return items
