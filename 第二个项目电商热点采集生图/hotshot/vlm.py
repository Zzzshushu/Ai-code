"""视觉理解：把商品图交给多模态模型，产出结构化分析（对应方案 7.2 卖点提炼）。

实测：Qwen3-VL 系列在硅基流动上可稳定返回 JSON，单张约 6~8 秒。
注意 desc 里不要出现包装文字：生图用的参考图会先擦掉文字，描述里若提到「印有品牌名」
会让生图模型凭空补字（实测擦除后模型会编造无意义文案）。
未配置 key 或调用失败时自动降级为空结构，流程不中断。
"""
import base64
import json
import logging
import re
from pathlib import Path

import requests

from hotshot.config import settings

logger = logging.getLogger("hotshot.vlm")

SYSTEM = "你是资深电商视觉策划，擅长观察商品图并提炼卖点与拍摄场景。"

USER_TEMPLATE = """看这张商品图，只输出 JSON（不要任何额外说明文字）：
{
  "name": "商品名（尽量还原图中文字，无文字则按外观命名）",
  "desc": "一句话客观外观描述：形状/颜色/材质/图案/结构（只描述商品本体，不要描述包装上印刷的文字或 logo，生图前会把这些文字擦掉）",
  "selling_points": ["卖点1", "卖点2", "卖点3"],
  "scene_hints": ["适合的拍摄场景关键词"]
}"""

EMPTY = {"name": "", "desc": "", "selling_points": [], "scene_hints": []}


def available() -> bool:
    """是否配置了多模态模型；未配置时上层降级为空结构，不报错。"""
    return bool(settings.api_key)


def _data_uri(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def _parse_json(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    try:
        return json.loads(text)
    except Exception:
        repaired = _repair_json(text)
        if repaired is not None:
            return repaired
        raise


def _repair_json(text: str) -> dict | None:
    """轻量修复模型输出的常见 JSON 问题；修不好返回 None。"""
    candidate = re.sub(r",\s*([}\]])", r"\1", text)  # 去掉尾逗号
    try:
        return json.loads(candidate)
    except Exception:
        pass
    # 截断场景：依次尝试补一/多个右括号，能解析说明内容基本完整
    for closer in ("}", "]}", "}]}", "}]}}"):
        try:
            return json.loads(candidate + closer)
        except Exception:
            continue
    return None


def _normalize(data: dict, title: str) -> dict:
    result = dict(EMPTY)
    result["name"] = str(data.get("name") or title or "").strip()
    result["desc"] = str(data.get("desc") or "").strip()
    for key in ("selling_points", "scene_hints"):
        value = data.get(key) or []
        if isinstance(value, str):
            value = [value]
        result[key] = [str(item).strip() for item in value if str(item).strip()]
    return result


def ask_json(system: str, user_text: str, image_paths=None, max_tokens: int = 1000) -> dict:
    """通用 JSON 提问（可带多张图）：返回解析后的 dict，未配置或失败返回 {}。"""
    if not settings.api_key:
        return {}
    content = [{"type": "image_url", "image_url": {"url": _data_uri(Path(p))}}
               for p in (image_paths or [])]
    content.append({"type": "text", "text": user_text})
    body = {
        "model": settings.vlm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
    }
    try:
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body,
            timeout=settings.vlm_timeout + 60,
        )
        response.raise_for_status()
        content_text = response.json()["choices"][0]["message"]["content"]
        try:
            return _parse_json(content_text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("JSON 解析失败（前 200 字：%s）：%s",
                           str(content_text)[:200].replace("\n", " "), exc)
            return {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("JSON 提问失败：%s", exc)
        return {}


def analyze(image_path: Path, title: str = "") -> dict:
    """返回 {name, desc, selling_points, scene_hints}。"""
    if not settings.api_key:
        return {**EMPTY, "name": title}

    prompt = USER_TEMPLATE if not title else f"商品标题：{title}\n{USER_TEMPLATE}"
    body = {
        "model": settings.vlm_model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": _data_uri(image_path)}},
                    {"type": "text", "text": prompt},
                ],
            },
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 1200,
    }
    try:
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body,
            timeout=settings.vlm_timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return _normalize(_parse_json(content), title)
    except Exception as exc:  # noqa: BLE001
        logger.warning("视觉分析失败，降级为标题：%s", exc)
        return {**EMPTY, "name": title}


def verify_brief_image(image_path: Path) -> dict:
    """brief 产物合规质检：无人物/脚部、单双同款纯色、无男鞋、无文字。

    返回 {"ok": bool, "issues": [str]}；未配置 key 或调用失败时放行（ok=True）。
    """
    if not settings.api_key:
        return {"ok": True, "issues": []}
    body = {
        "model": settings.vlm_model,
        "messages": [
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": _data_uri(image_path)}},
                {"type": "text", "text": (
                    "看这张女鞋商品图，逐项检查，只输出 JSON（不要任何额外文字）："
                    '{"person":"是否出现人物/脚/腿/袜子/手，是或否",'
                    '"quantity":"鞋的数量：一双(两只同款)/多双/单只/看不清",'
                    '"on_tone":"鞋整体是否属于米色/奶油白/浅棕色系（允许鞋底同色系略深，如米白鞋面配浅棕鞋底），是或否",'
                    '"saturated":"画面是否出现高饱和异色或噪点（蓝/红/绿/紫/粉/黑等与米色系明显冲突的颜色），是或否",'
                    '"mens_shoe":"是否出现男鞋，是或否",'
                    '"text":"是否出现文字/水印/logo，是或否"}'
                )},
            ]},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 400,
    }
    last_error = ""
    for _attempt in range(2):
        try:
            response = requests.post(
                f"{settings.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.api_key}"},
                json=body,
                timeout=settings.vlm_timeout,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            data = _parse_json(content)
            issues = []
            if str(data.get("person", "")).strip() in ("是", "yes"):
                issues.append("画面出现人物/脚部")
            if str(data.get("quantity", "")).strip() in ("多双", "看不清") or "多双" in str(data.get("quantity", "")):
                issues.append(f"鞋数量异常：{data.get('quantity')}")
            if str(data.get("on_tone", "")).strip() in ("否", "no"):
                issues.append("非米色系")
            if str(data.get("saturated", "")).strip() in ("是", "yes"):
                issues.append("高饱和异色/噪点")
            if str(data.get("mens_shoe", "")).strip() in ("是", "yes"):
                issues.append("出现男鞋")
            if str(data.get("text", "")).strip() in ("是", "yes"):
                issues.append("出现文字/水印")
            return {"ok": not issues, "issues": issues}
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            logger.warning("brief 合规质检调用失败（重试中）：%s", exc)
    logger.warning("brief 合规质检最终失败，放行：%s", last_error)
    return {"ok": True, "issues": []}

SCENE_CHOICE_SYSTEM = "你是资深电商视觉策划，擅长根据商品特点挑选最高转化率的拍摄场景。"

SCENE_CHOICE_PROMPT = """根据这张商品图{desc_suffix}，从下面的候选场景里挑出最合适的 {limit} 个拍摄场景，
按匹配度从高到低排序，只输出 JSON（不要额外说明文字）：
{
  "scenes": ["场景key1", "场景key2"]
}
候选场景（key: 场景说明）：
{menu}
要求：必须使用候选列表里的 key，禁止自造场景。"""


def _render_template(template: str, **values) -> str:
    """按 `{key}` 占位符替换，**不用 `str.format()`**。

    模板里带字面 JSON（`{"scenes": [...]}`），`str.format()` 会把花括号当占位符，
    直接把 `{"scenes"` 当字段名抛 `KeyError: '\\n  "scenes"'`。
    实测这个 KeyError 会让整个 genimage 阶段失败、一张图都产不出来（场景自动选择是默认路径），
    所以这里改成显式替换：模板里除占位符外的花括号原样保留。
    """
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def choose_scenes(image_path, scene_menu: dict, limit: int = 1, description: str = "") -> list[str]:
    """让视觉模型从 scene_menu 里挑选最适合的拍摄场景 key（按匹配度排序）。

    scene_menu 形如 prompts.SCENE_LIBRARY：{"home": {"label": ..., "scene": ..., "style": ...}}。
    未配置 key / 调用失败 / 返回的 key 都不在菜单里时返回空列表，由调用方回退默认场景。
    """
    if not settings.api_key:
        return []
    limit = max(1, limit)
    menu = "\n".join(
        f"- {key}: {info.get('label', key)}｜{info.get('scene', '')}｜{info.get('style', '')}"
        for key, info in scene_menu.items()
    )
    desc_suffix = f"（用户需求描述：{description}）" if description else ""
    try:
        prompt = _render_template(SCENE_CHOICE_PROMPT, limit=limit, menu=menu,
                                  desc_suffix=desc_suffix)
        body = {
            "model": settings.vlm_model,
            "messages": [
                {"role": "system", "content": SCENE_CHOICE_SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": _data_uri(Path(image_path))}},
                        {"type": "text", "text": prompt},
                    ],
                },
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 400,
        }
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body,
            timeout=settings.vlm_timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        data = _parse_json(content)
        raw = data.get("scenes") or []
        if isinstance(raw, str):
            raw = [raw]
        picked = [str(key).strip() for key in raw if str(key).strip() in scene_menu]
        return picked[:limit]
    except Exception as exc:  # noqa: BLE001
        logger.warning("场景自动选择失败，回退默认场景：%s", exc)
        return []


EMPTY_TREND = {
    "category": "",
    "summary": "",
    "common_style": [],
    "colors": [],
    "materials": [],
    "silhouette": [],
    "selling_patterns": [],
    "shot_style": [],
    "suggested_scene_hints": [],
}

TREND_SYSTEM = "你是资深电商品类分析师，擅长从多张爆款商品图中提炼共同的产品逻辑与高转化特征。"

TREND_PROMPT = """下面是同品类的一组爆款商品图。结合图片与商品标题，提炼它们的共同爆款特征，
只输出 JSON（不要额外说明文字）：
{
  "category": "品类名",
  "summary": "一句话总结这类爆款的共同产品逻辑（为什么卖得好）",
  "common_style": ["风格关键词，3-5 个"],
  "colors": ["常见配色，3-4 个"],
  "materials": ["常见材质/工艺，2-4 个"],
  "silhouette": ["鞋型特征，如跟高/鞋头/帮高，2-4 个"],
  "selling_patterns": ["常用卖点文案方向，3-5 个"],
  "shot_style": ["高转化拍摄特征，如45度侧视/白底/细节特写，2-4 个"],
  "suggested_scene_hints": ["适合的拍摄场景关键词，2-3 个"]
}"""


def analyze_trend(category: str, image_paths, title_hints=None) -> dict:
    """多图批量分析品类爆款共性。返回 EMPTY_TREND 结构的 dict。"""
    if not settings.api_key or not image_paths:
        return dict(EMPTY_TREND, category=category)
    title_hints = list(title_hints or [])
    content = [{"type": "image_url", "image_url": {"url": _data_uri(Path(p))}} for p in image_paths]
    text = TREND_PROMPT
    if title_hints:
        text = "商品标题：" + "；".join(str(h) for h in title_hints) + "\n" + text
    content.append({"type": "text", "text": text})
    body = {
        "model": settings.vlm_model,
        "messages": [
            {"role": "system", "content": TREND_SYSTEM},
            {"role": "user", "content": content},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 1500,
    }
    try:
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body,
            timeout=settings.vlm_timeout + 60,
        )
        response.raise_for_status()
        content_text = response.json()["choices"][0]["message"]["content"]
        data = _parse_json(content_text)
        result = dict(EMPTY_TREND, category=category)
        result["summary"] = str(data.get("summary") or "").strip()
        for key in ("common_style", "colors", "materials", "silhouette",
                    "selling_patterns", "shot_style", "suggested_scene_hints"):
            value = data.get(key) or []
            if isinstance(value, str):
                value = [value]
            result[key] = [str(item).strip() for item in value if str(item).strip()]
        return result
    except Exception as exc:  # noqa: BLE001
        logger.warning("品类爆款分析失败，降级为空：%s", exc)
        return dict(EMPTY_TREND, category=category)
