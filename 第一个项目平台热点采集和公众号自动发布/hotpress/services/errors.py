"""Service 领域错误：由 Controller 翻译为 HTTP 响应，避免 Service 依赖 FastAPI。"""


class ServiceError(Exception):
    """业务规则不满足时抛出。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class NotFoundError(ServiceError):
    """目标资源不存在。"""

    def __init__(self, message: str):
        super().__init__(message, status_code=404)