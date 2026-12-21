"""自定义异常体系。统一由异常处理器转换为 HTTP 响应。"""


class AppError(Exception):
    """业务异常基类。"""

    def __init__(self, message: str, code: str = "app_error", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class ValidationError(AppError):
    def __init__(self, message: str):
        super().__init__(message, code="validation_error", status_code=422)


class NotFoundError(AppError):
    def __init__(self, message: str):
        super().__init__(message, code="not_found", status_code=404)


class ConflictError(AppError):
    def __init__(self, message: str):
        super().__init__(message, code="conflict", status_code=409)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "未认证或凭证已失效"):
        super().__init__(message, code="unauthorized", status_code=401)


class ForbiddenError(AppError):
    def __init__(self, message: str = "没有权限执行此操作"):
        super().__init__(message, code="forbidden", status_code=403)


class BadRequestError(AppError):
    def __init__(self, message: str):
        super().__init__(message, code="bad_request", status_code=400)


__all__ = [
    "AppError",
    "ValidationError",
    "NotFoundError",
    "ConflictError",
    "UnauthorizedError",
    "ForbiddenError",
    "BadRequestError",
]