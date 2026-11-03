"""微信公众平台配置 Controller。"""
from fastapi import APIRouter, Depends

from hotpress.auth import get_current_user
from hotpress.schemas import WechatConfigIn
from hotpress.services import wechat_service

router = APIRouter(tags=["wechat"])


@router.get("/wechat/config")
def get_wechat_config(_user: str = Depends(get_current_user)):
    return wechat_service.get_status()


@router.put("/wechat/config")
def update_wechat_config(body: WechatConfigIn, _user: str = Depends(get_current_user)):
    return wechat_service.save_config(
        app_id=body.app_id,
        app_secret=body.app_secret,
        publish_mode=body.publish_mode,
        enabled=body.enabled,
    )


@router.post("/wechat/test")
def test_wechat(_user: str = Depends(get_current_user)):
    return wechat_service.test_connection()