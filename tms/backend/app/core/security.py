"""JWT 工具。"""

from datetime import datetime, timedelta, timezone

import jwt

from app.config import settings
from app.exceptions import UnauthorizedError


def create_access_token(user_id: str, role: str) -> str:
    """生成 JWT Access Token。"""
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {
        "sub": user_id,
        "role": role,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """解码并校验 JWT。"""
    try:
        return jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("凭证已过期，请重新登录")
    except jwt.InvalidTokenError:
        raise UnauthorizedError("凭证无效，请重新登录")


__all__ = ["create_access_token", "decode_access_token"]