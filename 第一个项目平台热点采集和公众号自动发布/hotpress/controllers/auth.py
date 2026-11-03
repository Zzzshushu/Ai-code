"""鉴权 Controller。"""
from fastapi import APIRouter, HTTPException

from hotpress.auth import create_access_token, verify_credentials
from hotpress.schemas import LoginIn

router = APIRouter(tags=["auth"])


@router.post("/auth/login")
def login(body: LoginIn):
    if not verify_credentials(body.username, body.password):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    return {
        "token": create_access_token(body.username),
        "token_type": "bearer",
    }