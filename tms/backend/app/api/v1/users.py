"""用户管理接口（管理员）。"""

from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import page_params
from app.core.deps import require_admin
from app.core.logger import logger
from app.core.password import hash_password
from app.database import get_db
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.user import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["用户"])


@router.get("", response_model=Page[UserOut])
async def list_users(
    keyword: str | None = Query(default=None, max_length=64),
    role: UserRole | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """用户列表。"""
    stmt = select(User)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(User.username.ilike(like), User.display_name.ilike(like))
        )
    if role:
        stmt = stmt.where(User.role == role)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(User.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[UserOut.model_validate(u) for u in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


@router.post("", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """创建用户。"""
    exists = await db.scalar(
        select(User.id).where(User.username == body.username)
    )
    if exists:
        raise ConflictError("用户名已存在")
    user = User(
        username=body.username,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        role=body.role,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    logger.info("用户创建成功 | user={}", user.username)
    return user


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: str,
    body: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """更新用户。"""
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("用户不存在")

    if body.is_active is False and user.id == current_user.id:
        raise ValidationError("不能禁用当前登录账号")
    if body.role is not None and body.role != user.role:
        if user.id == current_user.id and body.role != UserRole.ADMIN:
            raise ValidationError("不能降低当前账号权限")

    data = body.model_dump(exclude_unset=True)
    password = data.pop("password", None)
    if password:
        user.password_hash = hash_password(password)
    for field, value in data.items():
        setattr(user, field, value)
    db.add(user)
    await db.commit()
    logger.info("用户更新成功 | user={}", user.username)
    return user


@router.delete("/{user_id}", status_code=204)
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """删除用户。"""
    if user_id == current_user.id:
        raise ValidationError("不能删除当前登录账号")
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("用户不存在")

    if user.role == UserRole.ADMIN:
        admin_count = await db.scalar(
            select(func.count()).select_from(User).where(User.role == UserRole.ADMIN)
        )
        if admin_count <= 1:
            raise ConflictError("系统至少保留一名管理员")

    await db.delete(user)
    await db.commit()
    logger.info("用户删除成功 | user={}", user.username)


__all__ = ["router"]