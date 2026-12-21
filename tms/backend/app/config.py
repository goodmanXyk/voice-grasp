"""应用配置模块。使用 pydantic-settings 从环境变量 / .env 文件加载。"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置项。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---------- 应用 ----------
    APP_NAME: str = "TMS"
    APP_ENV: str = "development"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8100
    APP_DEBUG: bool = True
    APP_LOG_LEVEL: str = "DEBUG"
    CORS_ORIGINS: str = "*"

    # ---------- 数据库覆盖（测试/特殊环境用，如 sqlite+aiosqlite:///...） ----------
    DATABASE_URL: str | None = None

    # ---------- MySQL（默认，Navicat 可直接管理） ----------
    MYSQL_HOST: str = "127.0.0.1"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWORD: str = ''
    MYSQL_DB: str = "tms"
    MYSQL_CHARSET: str = "utf8mb4"

    # ---------- PostgreSQL（可选，切库时使用） ----------
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "tms"
    POSTGRES_PASSWORD: str = ''
    POSTGRES_DB: str = "tms"

    # ---------- Redis ----------
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_PASSWORD: str = ""

    # ---------- JWT ----------
    JWT_SECRET_KEY: str = 'replace-with-a-random-secret'
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # ---------- 超级管理员 ----------
    SUPER_ADMIN_USERNAME: str = "admin"
    SUPER_ADMIN_PASSWORD: str = 'change-me'
    SUPER_ADMIN_DISPLAY_NAME: str = "系统管理员"

    # ---------- 设备心跳 ----------
    DEVICE_HEARTBEAT_TIMEOUT_SECONDS: int = 60
    DEVICE_OFFLINE_SCAN_INTERVAL_SECONDS: int = 15


    # ---------- 分页 ----------
    DEFAULT_PAGE_SIZE: int = 10
    MAX_PAGE_SIZE: int = 200

    @property
    def database_url(self) -> str:
        """异步数据库连接串。优先 DATABASE_URL，其次 MySQL，最后 PostgreSQL。"""
        if self.DATABASE_URL:
            return self.DATABASE_URL
        return (
            f"mysql+aiomysql://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset={self.MYSQL_CHARSET}"
        )

    @property
    def sync_database_url(self) -> str:
        """同步数据库连接串 (Alembic 迁移用)。"""
        if self.DATABASE_URL:
            return (self.DATABASE_URL.replace("+aiosqlite", "+sqlite")
                    .replace("+aiomysql", "+pymysql")
                    .replace("+asyncpg", ""))
        return (
            f"mysql+pymysql://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset={self.MYSQL_CHARSET}"
        )

    @property
    def redis_url(self) -> str:
        """Redis 连接串。"""
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS 允许来源列表。"""
        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取全局配置单例。"""
    return Settings()


settings = get_settings()
