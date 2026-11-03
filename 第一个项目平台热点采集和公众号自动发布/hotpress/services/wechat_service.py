"""微信公众平台 Service：配置读写与连通性测试（薄封装）。"""
from hotpress import wechat


def get_status() -> dict:
    return wechat.get_status()


def save_config(app_id=None, app_secret=None, publish_mode="draft", enabled=True) -> dict:
    return wechat.save_config(
        app_id=app_id,
        app_secret=app_secret,
        publish_mode=publish_mode,
        enabled=enabled,
    )


def test_connection() -> dict:
    return wechat.test_connection()