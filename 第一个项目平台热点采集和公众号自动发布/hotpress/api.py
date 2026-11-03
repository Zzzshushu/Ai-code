"""FastAPI 应用装配层：CORS、异常处理器、路由挂载与兼容导出。

分层约定：Controller（`controllers/*`）→ Service（`services/*`）→
Repository（`repositories/*`）。本文件只做装配，不写业务逻辑与 SQL。
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from hotpress.controllers import (
    articles,
    auth,
    dashboard,
    materials,
    pipeline,
    profile,
    publishes,
    tasks,
    topics,
    wechat,
)
from hotpress.db import migrate_schema
from hotpress.errors import humanize_exception
from hotpress.models import metadata
from hotpress.repositories.base import get_engine
from hotpress.services.errors import ServiceError

# 兼容导出：既有测试与外部调用仍从 hotpress.api 导入这些符号。
from hotpress.services.pipeline_service import _expand_pipeline_steps  # noqa: F401

logger = logging.getLogger("hotpress.api")

app = FastAPI(title="HotPress API", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = get_engine()
metadata.create_all(engine)
migrate_schema(engine)

CONTROLLERS = (
    auth,
    wechat,
    pipeline,
    dashboard,
    materials,
    topics,
    articles,
    publishes,
    tasks,
    profile,
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    field_labels = {
        "username": "账号",
        "password": "密码",
        "page": "页码",
        "size": "每页数量",
        "date": "日期",
        "stages": "执行步骤",
        "limit": "采集数量",
        "top_n": "选题数量",
    }
    errors = exc.errors()
    first = errors[0] if errors else {}
    location = first.get("loc") or []
    field = next((
        item for item in location
        if isinstance(item, str) and item not in {"body", "query", "path", "header", "cookie"}
    ), "")
    label = field_labels.get(field, "提交内容")
    error_type = str(first.get("type") or "")
    if "missing" in error_type:
        message = f"请填写{label}。"
    elif "date" in error_type:
        message = f"{label}格式不正确，请重新选择。"
    elif "int" in error_type or "number" in error_type:
        message = f"{label}必须是有效数字。"
    elif "greater_than" in error_type or "less_than" in error_type:
        message = f"{label}超出允许范围，请重新填写。"
    else:
        message = f"{label}不正确，请检查后重试。"
    return JSONResponse(status_code=422, content={"detail": message})


@app.exception_handler(ServiceError)
async def service_error_handler(_request: Request, exc: ServiceError):
    """Service 领域错误 → 业务提示（400/404）。"""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception):
    logger.exception("接口处理失败")
    return JSONResponse(
        status_code=500,
        content={"detail": humanize_exception(exc, "服务器处理")},
    )


@app.get("/health")
def health():
    return {"status": "ok"}


for module in CONTROLLERS:
    app.include_router(module.router)