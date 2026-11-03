"""JWT 鉴权：单管理员账号，写接口受保护。"""
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hotpress.config import settings

bearer = HTTPBearer(auto_error=False)


def verify_credentials(username: str, password: str) -> bool:
    return (
        secrets.compare_digest(username, settings.auth_username)
        and secrets.compare_digest(password, settings.auth_password)
    )


def create_access_token(username: str) -> str:
    payload = {
        "sub": username,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供登录凭证",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=["HS256"],
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证无效或已过期",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if payload.get("sub") != settings.auth_username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录身份无效")
    return payload["sub"]
