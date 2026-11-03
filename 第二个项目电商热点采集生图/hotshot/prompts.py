"""提示词模板：场景库 + 拼装（对应方案 7.2）。

约束重点：
1) 商品本体必须保真（形状/颜色/材质/图案/比例）；
2) 不生成任何文字与 logo（实测：参考图自带文字会被重绘且出错）；
   参考图先经过文字擦除，blank_surface=True 时再补一句「保持空白表面」，
   否则模型会往空白的瓶身上编造无意义文案（实测会写出 Bnsemaertslics 这类假字）；
3) 明令要求明亮通透，避免出现暗调结果。
"""
SCENE_LIBRARY = {
    "home": {
        "label": "家居场景",
        "scene": "浅色原木桌面上，窗边自然光，背景是虚化的绿植与暖色墙面，干净明亮的居家氛围",
        "style": "高级商业摄影，柔和自然光，浅景深",
    },
    "outdoor": {
        "label": "户外自然场景",
        "scene": "户外石质台面，清晨柔光，背景是虚化的草地与树影",
        "style": "自然光商业摄影，通透干净",
    },
    "studio": {
        "label": "高级影棚",
        "scene": "浅灰渐变影棚背景，专业柔光箱布光，商品下方自然投影",
        "style": "高端电商广告摄影，质感细腻",
    },
    "festival": {
        "label": "节日促销氛围",
        "scene": "暖红与金色调的节日背景，柔和光斑与少量装饰元素虚化在后方",
        "style": "节日促销视觉，高级不杂乱",
    },
    "white": {
        "label": "纯白底主图",
        "scene": "纯白无缝背景，影棚柔光，商品下方有自然浅灰投影",
        "style": "电商白底主图，干净利落",
    },
    "lifestyle": {
        "label": "生活方式",
        "scene": "真实生活使用场景中的桌面一角，背景有虚化的日常物件与自然光",
        "style": "生活方式摄影，温暖治愈",
    },
}

DEFAULT_SCENES = ("home", "studio")

PROMPT_TEMPLATE = """Use case: e-commerce marketing
Asset type: 电商商品营销图（{label}）
Subject: {subject}
Scene/backdrop: {scene}
Style/medium: {style}
Composition/framing: 商品居中或三分法，主体完整不被裁切，四周保留少量留白
Preserve: 严格保持参考图中商品的形状、颜色、材质、图案、比例与结构不变，只替换背景、光线与氛围
Brightness: 整体明亮通透，避免昏暗、暗调、偏色
Constraints: 不生成任何文字、字母、数字、水印、logo、品牌标识；不改变商品结构；不添加第二个商品
Avoid: 低清晰度、模糊、畸形、杂乱背景、过曝、商品变形"""

# 文生图模型（不收参考图）专用：没有参考图可「保持」，改为按 Subject 文字描述精确还原。
PROMPT_TEMPLATE_T2I = """Use case: e-commerce marketing
Asset type: 电商商品营销图（{label}）
Subject: {subject}
Scene/backdrop: {scene}
Style/medium: {style}
Composition/framing: 商品居中或三分法，主体完整不被裁切，四周保留少量留白
Depict: 这是文生图，没有参考图；严格按上面的 Subject 描述还原唯一商品主体的形状、颜色、材质、图案、比例与结构，不得凭空改款或加款
Brightness: 整体明亮通透，避免昏暗、暗调、偏色
Constraints: 不生成任何文字、字母、数字、水印、logo、品牌标识；不改变商品结构；画面只出现一个商品主体
Avoid: 低清晰度、模糊、畸形、杂乱背景、过曝、商品变形、多余人体部位、多只商品、与描述不符的外观"""

# 借鉴式创作：用户输入需求描述 + 采集的爆款参考图，生成「复刻风格但不复刻原图」的新图
CREATIVE_PROMPT_TEMPLATE = """Use case: e-commerce marketing
Asset type: 电商商品营销图（{label}）
Style brief: {description}
Scene/backdrop: {scene}
Style/medium: {style}
Composition/framing: 商品居中或三分法，主体完整不被裁切，四周保留少量留白
Reference use: 参考图仅供风格、材质、配色与流行元素的借鉴，重新设计构图与造型，不必复刻参考图中的商品本体
Brightness: 整体明亮通透，画面清晰干净、层次分明
Photorealism: 真实摄影质感，保留自然材质纹理与细微光线变化；避免过度平滑、塑料感、磨皮、镜面感等 CG 渲染痕迹
Constraints: 不生成任何文字、字母、数字、水印、logo、品牌标识；不添加第二个商品；不出现违和元素
Avoid: 低清晰度、模糊、畸形、杂乱背景、过曝、商品变形、AI 感过重的合成质感"""


VARIANT_LIBRARY = {
    "default": "三分法侧视，商品主体完整入镜，四周少量留白",
    "v2": "45度前侧视角，鞋身微微侧转静置于地面，完整入镜，强调体积与立体感",
    "v3": "中近景特写，突出材质纹理与细节质感",
    "v4": "俯拍平铺（flat lay），商品平展于背景，视角新颖",
    "v5": "正面平视，居中对称构图，突出鞋头与整体轮廓",
    "v6": "侧后方视角，展示鞋跟与鞋底细节，浅景深",
}

# 品类爆款共性（trend 分析结果）注入：在保商品本体不变的前提下融入爆款元素
TREND_CLAUSE = (
    "\nTrend/style reference: 同类爆款商品的共性为「{summary}」；"
    "常见风格关键词：{styles}；常见配色：{colors}；"
    "常用卖点方向：{selling}；高转化镜头参考：{shot}。"
    "在严格保持参考图商品形状、颜色、材质、结构不变的前提下，"
    "把这些爆款元素自然融入构图、配色与光影，提升电商转化感"
)

# 文生图专用：没有参考图可「保持」，改成把爆款元素融入文字描述的商品外观里。
TREND_CLAUSE_T2I = (
    "\nTrend/style reference: 同类爆款商品的共性为「{summary}」；"
    "常见风格关键词：{styles}；常见配色：{colors}；"
    "常用卖点方向：{selling}；高转化镜头参考：{shot}。"
    "把这些爆款元素自然融入上面 Subject 描述的商品外观、构图、配色与光影，提升电商转化感"
)

# 借鉴式创作专用：爆款共性只作灵感参考，允许重新设计造型/构图，不必复刻参考图
CREATIVE_TREND_CLAUSE = (
    "\nTrend/style reference: 同类爆款商品的共性为「{summary}」；"
    "常见风格关键词：{styles}；常见配色：{colors}；"
    "常用卖点方向：{selling}；高转化镜头参考：{shot}。"
    "把上述爆款元素当作风格、配色与卖点灵感的参考，在满足用户需求描述的前提下"
    "重新设计造型与构图，不必复刻参考图中的商品本体"
)


def variant_choices(count: int) -> list[str]:
    """第 1 版用默认构图，第 2..N 版用 v2..vN 差异化构图。"""
    return ["default"] + [f"v{i}" for i in range(2, count + 1)]


def variant_text(key: str) -> str:
    return VARIANT_LIBRARY.get(key or "default", VARIANT_LIBRARY["default"])


BLANK_SURFACE_CLAUSE = (
    "\nBlank surface: 参考图中商品表面是洁净空白的，输出必须保持同样的空白，"
    "不要自行添加任何文字、字母、符号、图标或图案"
)


class _SafeDict(dict):
    """format_map 用：模板里出现未提供的占位符时原样保留，不抛 KeyError。"""

    def __missing__(self, key):  # noqa: D105
        return "{" + key + "}"


def render(content: str, **values) -> str:
    """渲染模板；未知占位符原样保留（用户自定义模板容错）。"""
    try:
        return content.format_map(_SafeDict(values))
    except (IndexError, ValueError):
        return content


def text_subject(analysis: dict | None, title: str = "", trend: dict | None = None) -> str:
    """文生图（模型不收参考图）时的商品外观描述。

    视觉模型的 desc 只是「一句话客观外观描述」，对文生图来说信息不够；这里再把
    trend 的鞋型/材质/配色与卖点拼进去，避免退化成「参考图中的商品本体」这种没有
    信息的占位，进而让模型凭空捏造型。
    """
    analysis = analysis or {}
    trend = trend or {}
    parts: list[str] = []
    desc = str(analysis.get("desc") or "").strip()
    if desc:
        parts.append(desc)
    for label, key in (("鞋型", "silhouette"), ("材质", "materials"), ("配色", "colors")):
        words = [str(w).strip() for w in (trend.get(key) or []) if isinstance(w, str)]
        if words:
            parts.append(f"{label}：" + "、".join(words[:3]))
    selling = [str(w).strip() for w in (analysis.get("selling_points") or [])
               if isinstance(w, str)]
    if selling:
        parts.append("卖点：" + "、".join(selling[:3]))
    if parts:
        return "；".join(parts)
    return str(title or "商品本体").strip() or "商品本体"


def build_prompt(scene_key: str, subject: str = "", scene_override: str = "",
                 blank_surface: bool = False, trend: dict | None = None,
                 variant: str | None = None, override_template: str | None = None,
                 has_reference: bool = True) -> str:
    """按场景拼装提示词；subject 来自视觉模型对商品的一句话描述。

    blank_surface=True 用于参考图已擦除文字的情况（实测能显著降低模型编造文字的概率）。
    override_template 为 prompt_template 表里命中的自定义模板，替换内置基础模板。
    has_reference=False 时用文生图模板：没有参考图可「保持」，提示词完全依赖文字描述。
    """
    item = SCENE_LIBRARY.get(scene_key)
    if item is None:
        item = {"label": scene_key, "scene": scene_override or "", "style": "商业摄影"}
    template = PROMPT_TEMPLATE if has_reference else PROMPT_TEMPLATE_T2I
    default_subject = "参考图中的商品本体" if has_reference else "商品本体"
    text = render(override_template or template,
        label=item["label"],
        subject=subject or default_subject,
        scene=scene_override or item["scene"],
        style=item["style"],
    )
    if trend:
        def _join(data, key, limit=6):
            values = data.get(key) or []
            return "、".join(str(item) for item in values[:limit])
        clause = TREND_CLAUSE if has_reference else TREND_CLAUSE_T2I
        text += clause.format(
            summary=trend.get("summary") or "整体质感好",
            styles=_join(trend, "common_style"),
            colors=_join(trend, "colors"),
            selling=_join(trend, "selling_patterns"),
            shot=_join(trend, "shot_style"),
        )
    if variant:
        text += f"\nVariant composition: {variant_text(variant)}"
    return text + BLANK_SURFACE_CLAUSE if blank_surface else text


CREATIVE_BRIEF_TEMPLATE = """电商商品主图（e-commerce product catalog image）
Mission: {description}
爆款共性（仅作一句设计灵感）: {style_hint}
{gender}
鞋款与配色（用户描述里有明确要求则按用户的）: 整体颜色要么为同一颜色、要么为和谐的同色系搭配（如米白鞋面+浅棕鞋底），颜色必须自然不违和——严禁黑白双色、强烈对比撞色、以及蓝/红/绿/紫/粉等大面积异色噪点
构图: {variant}
硬性要求（全部必须满足，缺一即失败）:
- 画面只出现一双鞋，左右两只必须一模一样（同款同色同细节的成对鞋），禁止出现两只款式/颜色/细节不一致的鞋
- 两只鞋颜色完全一致，整体为同色或和谐同色系搭配，禁止黑白双色等违和撞色、禁止蓝红绿紫粉等异色噪点
- 鞋跟、鞋底、车线均为素净同色，禁止任何渐变、光晕、彩色边缘或反光杂色
- 背景单一：纯白或浅灰，无道具、无人物、无其他鞋（含男鞋）、无杂项商品
- 画面不允许出现任何人物、手、脚、腿、袜子、裤脚或人体部位
- 不允许出现文字、字母、数字、水印、logo、品牌标识
- 真实商品摄影质感：清晰、明亮、自然光影，避免塑料感与过度磨皮
- 主体完整居中入镜，构图干净利落"""

BRIEF_HARD_OVERRIDE = (
    "\n\nABSOLUTE RULES —— 这是最终强制约束，全部必须满足："
    "画面是纯商品静物主图，绝对禁止出现任何人物、脚、袜子、腿、手或人体部位；"
    "左右两只鞋必须一模一样（同款同色同细节）；颜色为同一颜色或和谐同色系，严禁黑白双色与蓝红绿紫粉异色；"
    "鞋跟与鞋底素净，禁止渐变、光晕、彩色边缘噪色；"
    "背景纯白或浅灰且单一；无任何文字水印。"
)


def gender_clause(text: str = "") -> str:
    """根据用户输入判定性别约束：女鞋→女性化，男鞋→男性化，含男女→中性。"""
    t = text or ""
    male = any(k in t for k in ("男鞋", "男款", "男士", "男生", "男性"))
    female = any(k in t for k in ("女鞋", "女款", "女士", "女生", "女性"))
    if male and female:
        return "商品风格：男女同款中性风格，鞋型简洁大气，保持百搭"
    if male:
        return ("商品为男鞋：鞋楦硬朗大气、线条利落、配色沉稳（黑/棕/深灰等均可），"
                "呈现男性气质；如有穿着展示必须为男性脚踝与小腿，严禁蝴蝶结、亮钻、粉色等女性化装饰")
    if female:
        return ("商品为女鞋：鞋楦秀气精致、轮廓柔美小巧、鞋码为女码，配色柔和（米白/奶油/裸色/浅棕等）；"
                "如有穿着展示必须为女性脚踝与小腿，严禁男鞋、中性粗犷鞋型、男性脚部或腿部")
    return "商品风格：简洁大气，跟随用户描述"


def build_brief_prompt(description: str = "", trend: dict | None = None,
                       variant: str | None = None, gender_hint: str = "",
                       override_template: str | None = None) -> str:
    """爆款再创作提示词：用户需求 + 「爆火原因总结」（趋势分析结果），参考图只作灵感。

    override_template 为 prompt_template 表里命中的自定义模板（占位符同内置模板）。
    """
    values = brief_prompt_values(description, trend, variant, gender_hint)
    return render(override_template or CREATIVE_BRIEF_TEMPLATE, **values)


def brief_prompt_values(description: str = "", trend: dict | None = None,
                        variant: str | None = None, gender_hint: str = "") -> dict:
    """爆款再创作模板的占位符取值（自定义模板复用同一套取值，保证变量一致）。"""
    SAFE_STYLE_WORDS = ("休闲", "简约", "百搭", "舒适", "时尚", "优雅", "复古", "温柔", "ins", "韩系", "通勤", "日常")
    SAFE_SILHOUETTE_WORDS = ("厚底", "圆头", "低帮", "平跟", "尖头", "方头", "浅口")
    trend = trend or {}
    styles = [w for w in (trend.get("common_style") or []) if isinstance(w, str) and w in SAFE_STYLE_WORDS][:3]
    silhouette = [w for w in (trend.get("silhouette") or []) if isinstance(w, str) and w in SAFE_SILHOUETTE_WORDS][:3]
    style_hint = "、".join(dict.fromkeys(styles + silhouette)) or "简约百搭"
    return {
        "description": description or "设计一款电商爆款风格新品",
        "gender": gender_hint or gender_clause(description),
        "style_hint": style_hint,
        "variant": variant_text(variant) if variant else "45 度前侧视角，商品完整居中入镜",
    }


def build_creative_prompt(description: str = "", scene_key: str = "studio",
                          scene_override: str = "", blank_surface: bool = False,
                          trend: dict | None = None, variant: str | None = None,
                          override_template: str | None = None) -> str:
    """借鉴式生图：用户需求描述 + 爆款元素 -> 生成「借鉴风格、不复刻原图」的提示词。

    description 为用户输入（如「厚底休闲女鞋，ins 简约风」）；
    trend 为视觉模型对采集到的爆款参考图提炼的共性（风格/配色/卖点/机位）。
    """
    item = SCENE_LIBRARY.get(scene_key)
    if item is None:
        item = {"label": scene_key, "scene": scene_override or "", "style": "商业摄影"}
    text = render(override_template or CREATIVE_PROMPT_TEMPLATE,
        label=item["label"],
        description=description or "参考图中的商品风格",
        scene=scene_override or item["scene"],
        style=item["style"],
    )
    if trend:
        def _join(data, key, limit=6):
            values = data.get(key) or []
            return "、".join(str(item) for item in values[:limit])
        text += CREATIVE_TREND_CLAUSE.format(
            summary=trend.get("summary") or "整体质感好",
            styles=_join(trend, "common_style"),
            colors=_join(trend, "colors"),
            selling=_join(trend, "selling_patterns"),
            shot=_join(trend, "shot_style"),
        )
    if variant:
        text += f"\nVariant composition: {variant_text(variant)}"
    return text + BLANK_SURFACE_CLAUSE if blank_surface else text


def scene_label(scene_key: str) -> str:
    item = SCENE_LIBRARY.get(scene_key)
    return item["label"] if item else scene_key
