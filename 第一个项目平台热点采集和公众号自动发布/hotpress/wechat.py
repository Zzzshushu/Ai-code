"""微信公众平台适配器：配置存 platform_config，发布草稿/群发。"""
import json
import logging
import re
import struct
import time
import zlib

import requests
from sqlalchemy import create_engine

from hotpress.config import settings
from hotpress.errors import humanize_exception
from hotpress.repositories import config_repo

logger = logging.getLogger("hotpress.wechat")

_token_cache = {"access_token": None, "expires_at": 0.0}
TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/token"
DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/add"
DELETE_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/delete"
UPLOAD_MATERIAL_URL = "https://api.weixin.qq.com/cgi-bin/material/add_material"

_cover_cache = {"media_id": None, "app_id": None}


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", checksum)
    )


def _default_cover_png(width: int = 900, height: int = 500) -> bytes:
    rows = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            if x < 18 or y > height - 18:
                row.extend((37, 99, 235))
            elif x > width * 0.72 and y < height * 0.68:
                row.extend((14, 165, 233))
            else:
                row.extend((15, 23, 42))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
        )
        + _png_chunk(b"IDAT", zlib.compress(raw, 9))
        + _png_chunk(b"IEND", b"")
    )


def _truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _engine():
    return create_engine(settings.db_url, future=True)


def get_config() -> dict:
    with _engine().connect() as conn:
        row = config_repo.get_platform_config(conn, "wechat")

    if row:
        credential = row.get("credential")
        cred = {}
        if credential:
            raw = credential.decode("utf-8") if isinstance(credential, (bytes, bytearray)) else credential
            try:
                cred = json.loads(raw)
            except Exception:  # noqa: BLE001
                cred = {}
        extra = row.get("extra") or {}
        return {
            "app_id": cred.get("app_id") or settings.wechat_app_id,
            "app_secret": cred.get("app_secret") or settings.wechat_app_secret,
            "publish_mode": extra.get("publish_mode") or settings.wechat_publish_mode,
            "thumb_media_id": extra.get("thumb_media_id"),
            "enabled": bool(row.get("enabled", 1)),
        }

    return {
        "app_id": settings.wechat_app_id,
        "app_secret": settings.wechat_app_secret,
        "publish_mode": settings.wechat_publish_mode,
        "thumb_media_id": None,
        "enabled": True,
    }


def get_status() -> dict:
    cfg = get_config()
    return {
        "configured": bool(cfg["app_id"] and cfg["app_secret"]),
        "app_id": cfg["app_id"],
        "app_secret_set": bool(cfg["app_secret"]),
        "publish_mode": cfg["publish_mode"],
        "enabled": cfg["enabled"],
    }


def save_config(app_id: str | None = None, app_secret: str | None = None,
                publish_mode: str = "draft", enabled: bool = True) -> dict:
    app_id = (app_id or "").strip()
    publish_mode = publish_mode or "draft"
    current = get_config()
    secret = (app_secret or "").strip() or current.get("app_secret") or ""
    credential = json.dumps(
        {"app_id": app_id, "app_secret": secret}, ensure_ascii=False
    ).encode("utf-8")
    extra = {"publish_mode": publish_mode}
    if current.get("app_id") == app_id and current.get("thumb_media_id"):
        extra["thumb_media_id"] = current["thumb_media_id"]

    with _engine().begin() as conn:
        existing_id = config_repo.get_platform_config_id(conn, "wechat")
        if existing_id:
            config_repo.update_platform_config(
                conn, existing_id,
                enabled=1 if enabled else 0,
                credential=credential,
                extra=extra,
            )
        else:
            config_repo.insert_platform_config(
                conn, "wechat",
                enabled=1 if enabled else 0,
                schedule=None,
                credential=credential,
                extra=extra,
            )

    invalidate_token()
    return get_status()


def invalidate_token():
    _token_cache["access_token"] = None
    _token_cache["expires_at"] = 0.0


def _clear_cover_cache():
    _cover_cache["media_id"] = None
    _cover_cache["app_id"] = None


def _store_thumb_media_id(app_id: str, media_id: str):
    with _engine().begin() as conn:
        row = config_repo.get_platform_config(conn, "wechat")
        if not row:
            return
        extra = dict(row.get("extra") or {})
        extra["thumb_media_id"] = media_id
        config_repo.update_platform_extra(conn, row["id"], extra)
    _cover_cache["media_id"] = media_id
    _cover_cache["app_id"] = app_id


def _upload_cover_material(access_token: str, image_content: bytes | None = None) -> str:
    response = requests.post(
        UPLOAD_MATERIAL_URL,
        params={"access_token": access_token, "type": "image"},
        files={
            "media": (
                "hotpress-cover.png",
                image_content or _default_cover_png(),
                "image/png",
            )
        },
        timeout=settings.timeout,
    )
    response.raise_for_status()
    data = response.json()
    media_id = data.get("media_id")
    if not media_id:
        raise RuntimeError(_format_api_error("上传微信封面素材", data))
    return media_id


def _get_thumb_media_id(access_token: str, force_refresh: bool = False) -> str:
    cfg = get_config()
    app_id = cfg["app_id"]
    if not force_refresh:
        if _cover_cache["media_id"] and _cover_cache["app_id"] == app_id:
            return _cover_cache["media_id"]
        if cfg.get("thumb_media_id"):
            _cover_cache["media_id"] = cfg["thumb_media_id"]
            _cover_cache["app_id"] = app_id
            return cfg["thumb_media_id"]

    media_id = _upload_cover_material(access_token)
    _store_thumb_media_id(app_id, media_id)
    return media_id


def _format_api_error(action: str, data: dict) -> str:
    errcode = data.get("errcode")
    errmsg = str(data.get("errmsg") or "")
    if errcode == 40164:
        match = re.search(r"invalid ip\s+([^\s,]+)", errmsg, flags=re.IGNORECASE)
        ip = match.group(1) if match else "当前服务器出口 IP"
        return (
            f"{action}失败：出口 IP {ip} 未加入公众号 IP 白名单。"
            "请登录微信公众平台，进入“设置与开发 -> 基本配置 -> IP 白名单”，"
            f"添加 {ip} 后重新测试。"
        )
    if errcode == 40125:
        return f"{action}失败：AppSecret 无效，请在微信公众平台重置后重新保存。"
    if errcode == 40001:
        return f"{action}失败：凭证校验失败，请检查 AppID 与 AppSecret 是否匹配。"
    if errcode == 40007:
        return f"{action}失败：封面素材无效，请重新保存微信配置后再试。"
    if errcode == 45003:
        return f"{action}失败：标题或摘要超过微信长度限制，系统将自动截断后重试。"
    return f"{action}失败：{data}"


def _post_json_utf8(url: str, access_token: str, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    response = requests.post(
        url,
        params={"access_token": access_token},
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=settings.timeout,
    )
    response.raise_for_status()
    raw = getattr(response, "content", None)
    if isinstance(raw, (bytes, bytearray)):
        return json.loads(bytes(raw).decode("utf-8"))
    return response.json()


def available() -> bool:
    cfg = get_config()
    return bool(cfg["enabled"] and cfg["app_id"] and cfg["app_secret"])


def _get_access_token():
    cfg = get_config()
    if not available():
        raise RuntimeError("未配置微信 AppID/AppSecret，或已禁用")

    now = time.time()
    if _token_cache["access_token"] and _token_cache["expires_at"] > now:
        return _token_cache["access_token"]

    response = requests.get(
        TOKEN_URL,
        params={
            "grant_type": "client_credential",
            "appid": cfg["app_id"],
            "secret": cfg["app_secret"],
        },
        timeout=settings.timeout,
    )
    response.raise_for_status()
    data = response.json()
    if "access_token" not in data:
        raise RuntimeError(_format_api_error("获取微信 access_token", data))

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = now + int(data.get("expires_in", 7200)) - 300
    return _token_cache["access_token"]


def test_connection() -> dict:
    try:
        _get_access_token()
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        logger.warning("微信连接测试失败：%s", exc)
        return {"ok": False, "reason": humanize_exception(exc, "微信连接测试")}


def add_draft(
    title: str,
    content_html: str,
    cover_image: bytes | None = None,
) -> dict:
    if not available():
        return {"ok": False, "reason": "未配置微信凭证"}

    try:
        token = _get_access_token()
        thumb_media_id = (
            _upload_cover_material(token, cover_image)
            if cover_image
            else _get_thumb_media_id(token)
        )
        data = {}
        for attempt in range(2):
            data = _post_json_utf8(
                DRAFT_URL,
                token,
                {
                    "articles": [{
                        "title": _truncate_utf8(title, 64),
                        "content": content_html,
                        "author": "HotPress",
                        "digest": "",
                        "content_source_url": "",
                        "thumb_media_id": thumb_media_id,
                    }]
                },
            )
            if data.get("errcode") == 40007 and attempt == 0:
                thumb_media_id = _get_thumb_media_id(token, force_refresh=True)
                continue
            break
        media_id = data.get("media_id")
        if not media_id:
            return {"ok": False, "reason": _format_api_error("草稿创建", data)}
        return {"ok": True, "msg_id": media_id, "action": "draft"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("微信草稿提交失败：%s", exc)
        return {"ok": False, "reason": humanize_exception(exc, "微信草稿提交")}


def delete_draft(media_id: str) -> dict:
    if not media_id:
        return {"ok": True, "skipped": True}
    try:
        token = _get_access_token()
        data = _post_json_utf8(
            DELETE_DRAFT_URL,
            token,
            {"media_id": media_id},
        )
        errcode = data.get("errcode")
        if errcode not in (None, 0):
            return {"ok": False, "reason": _format_api_error("删除微信草稿", data)}
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        logger.warning("微信草稿删除失败：%s", exc)
        return {"ok": False, "reason": humanize_exception(exc, "删除微信草稿")}


def submit(
    title: str,
    content_html: str,
    cover_image: bytes | None = None,
) -> dict:
    cfg = get_config()
    if cfg["publish_mode"] == "group":
        return {"ok": False, "reason": "群发接口需认证服务号，当前仅支持草稿箱"}
    return add_draft(title, content_html, cover_image)
