"""模型单价表（元），用于把花费写进产物表并在报告里显示。

价格来源：硅基流动定价页 https://siliconflow.cn/pricing（2026-09-27 抓取）。
换厂商 / 加模型时只改这里。注意电商场景需要「保商品外观」，只有图生图（i2i）
模型能直接替换——网关上 i2i 目前只有 Qwen-Image-Edit 系列，都是 ¥0.30/张。
「网关现在能不能调通」「模型收不收参考图」不放这里，由 imagegen.REFERENCE_MODELS /
imagegen.UNAVAILABLE_MODELS 判定：价格是账面数据，可用性是当下实测的结果。
"""
# 按张计价（image_size 不影响单价）
IMAGE_PRICES = {
    "Kwai-Kolors/Kolors": 0.0,          # 文生图，免费
    "Tongyi-MAI/Z-Image-Turbo": 0.10,   # 文生图，快
    "baidu/ERNIE-Image-Turbo": 0.11,    # 文生图，快（2026-10-08 查网关模型列表已下架）
    "Tongyi-MAI/Z-Image": 0.30,         # 文生图
    "Qwen/Qwen-Image": 0.30,            # 文生图
    "Qwen/Qwen-Image-Edit": 0.30,       # 图生图（2026-10-08 起网关不响应）
    "Qwen/Qwen-Image-Edit-2509": 0.30,  # 图生图（2026-10-08 起网关不响应）
}

# 建模图/理解模型用于估算：按每百万 token 计价
TEXT_PRICES = {
    "Qwen/Qwen3-VL-30B-A3B-Instruct": (0.0, 0.0),
}


def image_price(model: str) -> float:
    """模型的单张价格。未知模型返回 0——不猜价格，免得报告里出现假数字。"""
    return IMAGE_PRICES.get(model or "", 0.0)


def total_price(model: str, count: int) -> float:
    return image_price(model) * max(0, count)


def price_table(available_only: bool = False) -> list[tuple[str, float]]:
    """按价格从低到高返回价目表，便于 CLI / 文档展示。

    available_only=True 时剔除当前网关调不通的模型，供 UI 的模型下拉使用——
    下拉里留一个选中就会挂死半小时的模型，比少一个选项代价大得多。
    """
    from hotshot.imagegen import UNAVAILABLE_MODELS   # 延迟导入，保持 pricing 无第三方依赖
    items = [(model, price) for model, price in IMAGE_PRICES.items()
             if not (available_only and model in UNAVAILABLE_MODELS)]
    return sorted(items, key=lambda item: (item[1], item[0]))
