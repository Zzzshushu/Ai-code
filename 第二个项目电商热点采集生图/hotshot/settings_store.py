# -*- coding: utf-8 -*-
"""运行期可改的配置（设置页）：平台开关 / 人工恢复、默认值、预算上限、敏感词。

优先级：`app_setting` 表里的值 > `.env` / 内置默认。表里没有的键就回退，
所以「设置页没动过的项」行为跟以前完全一致，也不会因为设置页被清空而丢配置。

存储形态是 JSON，读取时按类型转换；非法值一律回退默认，不抛异常打断管线。
"""
import logging

from sqlalchemy import select

from hotshot import clock
from hotshot.config import get as env_get
from hotshot.models import app_setting
from hotshot.sources import DEFAULT_SOURCE

logger = logging.getLogger("hotshot.settings_store")

# 预算与限流的默认值（与 .env.example 一致）
LIMIT_KEYS = {
    "daily_limit": ("IMAGE_DAILY_LIMIT", 200, int),
    "daily_cost_limit": ("IMAGE_DAILY_COST_LIMIT", 30.0, float),
    "image_qps": ("IMAGE_QPS", 1.0, float),
    "breaker_threshold": ("IMAGE_BREAKER_THRESHOLD", 3, int),
    "min_match_score": (None, 0.0, float),      # 选品阈值，0 = 不筛
}

DEFAULT_KEYS = {
    "default_source": ("DEFAULT_SOURCE", DEFAULT_SOURCE, str),
    "default_category": ("DEFAULT_CATEGORY", "女鞋", str),
    "default_limit": (None, 3, int),
    "default_model": ("IMAGE_MODEL", "", str),   # 空 = 用 settings.image_model
    "default_variants": (None, 2, int),
    "auto_scene": (None, True, bool),
}

PLATFORM_KEY = "platforms"

# 内置违禁/高风险词（广告法极限词不在此列：它会命中正常文案，噪音太大）
BUILTIN_SENSITIVE = (
    "迷药", "枪支", "弹药", "毒品", "冰毒", "摇头丸", "假币", "假证",
    "壮阳", "催情", "处方药", "管制刀具", "仿真枪", "窃听", "开锁工具",
)


# ---------------------------------------------------------------- 读写

def get_raw(engine, key, default=None):
    try:
        with engine.connect() as conn:
            row = conn.execute(select(app_setting.c.value).where(
                app_setting.c.key == key)).scalar()
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取配置 %s 失败，用默认值：%s", key, exc)
        return default
    return default if row is None else row


def set_raw(engine, key, value):
    now = clock.utcnow()
    with engine.begin() as conn:
        exists = conn.execute(select(app_setting.c.key).where(
            app_setting.c.key == key)).scalar()
        if exists:
            conn.execute(app_setting.update().where(
                app_setting.c.key == key).values(value=value, updated_at=now))
        else:
            conn.execute(app_setting.insert().values(key=key, value=value, updated_at=now))
    return value


def all_raw(engine):
    try:
        with engine.connect() as conn:
            return {row["key"]: row["value"] for row in conn.execute(
                select(app_setting)).mappings()}
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取全部配置失败：%s", exc)
        return {}


def _coerce(value, caster, fallback):
    if value is None:
        return fallback
    try:
        if caster is bool:
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        return caster(value)
    except (TypeError, ValueError):
        return fallback


def _resolve(engine, key, table):
    env_name, fallback, caster = table[key]
    # 注意：env_get 对「没配」返回空串，不能直接交给 str 转换（否则默认值会被空串顶掉）
    raw_env = env_get(env_name) if env_name else ""
    default = _coerce(raw_env, caster, fallback) if raw_env else fallback
    return _coerce(get_raw(engine, key), caster, default)


def _clean_list(value):
    """把列表 / 逗号（中英文）或换行分隔的字符串整理成去空、去重的字符串列表。"""
    if isinstance(value, str):
        value = value.replace("，", ",").replace("\n", ",").split(",")
    if not isinstance(value, (list, tuple, set)):
        return []
    seen, result = set(), []
    for item in value:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


# ---------------------------------------------------------------- 预算 / 默认值

def limits(engine):
    """预算与限流（设置页优先，未设置回退 .env）。"""
    return {key: _resolve(engine, key, LIMIT_KEYS) for key in LIMIT_KEYS}


def defaults(engine):
    """运行管线表单的默认值。"""
    values = {key: _resolve(engine, key, DEFAULT_KEYS) for key in DEFAULT_KEYS}
    values["default_scenes"] = _clean_list(get_raw(engine, "default_scenes")) or ["home", "studio"]
    return values


def editable(engine):
    """设置页需要的全部可编辑项（一次性返回，省得前端拼请求）。"""
    return {**limits(engine), **defaults(engine),
            # sensitive_words 只回「用户自定义词」，否则页面会把内置词回写进自定义列表；
            # 生效词表（内置 + 自定义）单独放 sensitive_words_effective
            "sensitive_words": custom_sensitive_words(engine),
            "sensitive_words_effective": sensitive_words(engine),
            "platforms": paused_map(engine)}


_EDITABLE_KEYS = tuple(LIMIT_KEYS) + tuple(DEFAULT_KEYS)

_LIMIT_CACHE: dict = {}


def prime(engine):
    """把限流值缓存到进程内，给没有 engine 的模块读（如 imagegen 的全局 QPS 限速）。"""
    try:
        _LIMIT_CACHE.update(limits(engine))
    except Exception as exc:  # noqa: BLE001
        logger.warning("缓存限流配置失败：%s", exc)
    return dict(_LIMIT_CACHE)


def cached_limits():
    return dict(_LIMIT_CACHE)


def save(engine, payload):
    """保存设置页提交的字段，返回实际写入的键。"""
    written = []
    for key in _EDITABLE_KEYS:
        if key not in payload or payload[key] is None:
            continue
        caster = (LIMIT_KEYS.get(key) or DEFAULT_KEYS.get(key) or (None, None, None))[2] or str
        value = _coerce(payload[key], caster, payload[key])
        set_raw(engine, key, value)
        written.append(key)
    if payload.get("default_scenes") is not None:
        # 多值项必须存成 JSON 数组，不能走上面的 str 转换（否则会存成 "['home']"）
        set_raw(engine, "default_scenes",
                _clean_list(payload["default_scenes"]) or ["home", "studio"])
        written.append("default_scenes")
    if payload.get("sensitive_words") is not None:
        set_raw(engine, "sensitive_words", _clean_list(payload["sensitive_words"]))
        written.append("sensitive_words")
    prime(engine)
    return written


# ---------------------------------------------------------------- 敏感词

def sensitive_words(engine):
    """生效词表 = 内置违禁词 + 设置页自定义词。"""
    return sorted(set(BUILTIN_SENSITIVE) | set(custom_sensitive_words(engine)))


def custom_sensitive_words(engine):
    """设置页里用户自己填的词（不含内置词）。"""
    return _clean_list(get_raw(engine, "sensitive_words"))


# ---------------------------------------------------------------- 平台开关 / 人工恢复

def paused_map(engine):
    data = get_raw(engine, PLATFORM_KEY, {}) or {}
    return data if isinstance(data, dict) else {}


def is_paused(engine, name):
    entry = paused_map(engine).get(name) or {}
    return bool(entry.get("paused")), str(entry.get("reason") or "")


def pause(engine, name, reason="", manual=True):
    """暂停一个数据源（风控自动暂停或设置页手动停用），写回 app_setting。"""
    data = dict(paused_map(engine))
    data[name] = {"paused": True, "reason": str(reason)[:200],
                  "manual": bool(manual),
                  "at": clock.now().isoformat(timespec="seconds")}
    set_raw(engine, PLATFORM_KEY, data)
    return data[name]


def resume(engine, name):
    data = dict(paused_map(engine))
    removed = data.pop(name, None)
    set_raw(engine, PLATFORM_KEY, data)
    return bool(removed)
