# -*- coding: utf-8 -*-
"""初始化 TMS 数据库：
1) 创建 MySQL 数据库（若不存在）
2) 建表（幂等）
3) 创建超级管理员

用法: python -m scripts.init_db   （在 backend 目录下执行）
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql

from app.config import settings
from app.core.init_data import init_super_admin
from app.core.logger import logger
from app.database import async_session_factory, engine
from app.models import Base


def ensure_database() -> None:
    """确保数据库存在（连接 MySQL 服务器创建）。"""
    if settings.DATABASE_URL:
        logger.info("使用 DATABASE_URL，跳过 MySQL 建库 | url={}", settings.DATABASE_URL)
        return
    conn = pymysql.connect(
        host=settings.MYSQL_HOST,
        port=settings.MYSQL_PORT,
        user=settings.MYSQL_USER,
        password=settings.MYSQL_PASSWORD,
        charset=settings.MYSQL_CHARSET,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{settings.MYSQL_DB}` "
                f"CHARACTER SET {settings.MYSQL_CHARSET} COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        logger.info("数据库就绪 | db={}", settings.MYSQL_DB)
    finally:
        conn.close()


async def create_tables() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("数据表已就绪")


async def main() -> None:
    ensure_database()
    await create_tables()
    await init_super_admin()
    await engine.dispose()
    print("\n[OK] TMS 数据库初始化完成，可在 Navicat 中查看 `tms` 库。")


if __name__ == "__main__":
    asyncio.run(main())
