"""TMS 应用入口：初始化日志/Redis/管理员/启动恢复/模拟器，注册中间件与路由。"""


from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.config import settings
from app.core.init_data import init_super_admin
from app.core.logger import logger, setup_logger
from app.core.recovery import startup_recovery
from app.database import engine
from app.middleware.exception_handler import register_exception_handlers
from app.middleware.request_logger import RequestLoggerMiddleware
from app.redis_client import close_redis, init_redis

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期管理。"""
    logger.info("TMS 启动中... | env={}", settings.APP_ENV)

    # 初始化 Redis（开发环境容错）
    try:
        await init_redis()
        logger.info("Redis 连接已建立")
    except Exception as e:
        if settings.APP_DEBUG:
            logger.warning("Redis 连接失败，开发环境跳过 | error={}", e)
        else:
            raise

    # 初始化超级管理员
    try:
        await init_super_admin()
    except Exception as e:
        logger.error("超级管理员初始化失败 | error={}", e)
        if not settings.APP_DEBUG:
            raise

    # 启动恢复：遗留 running 任务置失败 + 清空设备锁
    try:
        await startup_recovery()
    except Exception as e:
        logger.error("启动恢复失败 | error={}", e)

    yield

    await close_redis()
    await engine.dispose()
    logger.info("TMS 已停止")


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用实例。"""
    setup_logger()

    app = FastAPI(
        title=settings.APP_NAME,
        description="TMS - 异构机器人任务管理系统",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
        debug=settings.APP_DEBUG,
    )

    origins = settings.cors_origin_list
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False if "*" in origins else True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(RequestLoggerMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    async def root():
        """Root welcome page: avoids 404 when opening the API port directly."""
        return {
            "service": settings.APP_NAME,
            "message": "TMS API is running",
            "version": "1.0.0",
            "docs": "/docs",
            "frontend": "http://192.168.10.243:3100",
        }
    logger.info("FastAPI 应用已创建")
    return app


app = create_app()
