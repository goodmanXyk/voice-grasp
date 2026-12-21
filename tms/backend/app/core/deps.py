"""认证与权限依赖。"""

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.database import get_db
from app.exceptions import ForbiddenError, UnauthorizedError
from app.models.enums import UserRole
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """解析 JWT 并返回当前用户。"""
    if credentials is None:
        raise UnauthorizedError()
    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedError()
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise UnauthorizedError("用户不存在或已禁用")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    """仅管理员可访问。"""
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("需要管理员权限")
    return user


__all__ = ["get_current_user", "require_admin"]