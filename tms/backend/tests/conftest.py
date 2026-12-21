"""pytest 公共夹具：SQLite 文件库 + fakeredis + TestClient。"""

import asyncio
import os
import tempfile

# 必须在导入 app 前设置环境变量
_tmp_db = os.path.join(tempfile.mkdtemp(prefix="tms_test_"), "tms_test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp_db}"
os.environ["APP_DEBUG"] = "true"
os.environ["JWT_SECRET_KEY"] = "test-secret-key"

import pytest
from fakeredis import FakeAsyncRedis

import app.redis_client as redis_client
from app.core.password import hash_password
from app.database import async_session_factory, engine
from app.main import app
from app.models import Base
from app.models.enums import UserRole
from app.models.user import User
import sys

from loguru import logger as _loguru

# 测试环境禁用 Loguru 异步队列，避免跨事件循环崩溃
_loguru.remove()
_loguru.add(sys.stderr, level="WARNING", format="<level>{level}</level> {message}")


@pytest.fixture(scope="session", autouse=True)
def _prepare_db():
    """会话级：建表与清理。"""
    async def _create():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create())
    yield

    async def _drop():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()

    asyncio.run(_drop())


@pytest.fixture(autouse=True)
def _clean_tables(_prepare_db):
    """每个测试前清空数据表，保证隔离。"""
    async def _clean():
        async with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                await conn.execute(table.delete())

    asyncio.run(_clean())


@pytest.fixture()
def fake_redis():
    """为每个测试注入 fakeredis。"""
    r = FakeAsyncRedis(decode_responses=True)
    redis_client._redis = r
    redis_client._pool = None
    yield r
    redis_client._redis = None
    redis_client._pool = None


@pytest.fixture()
def client(fake_redis):
    """TestClient 上下文模式（单事件循环，保证 fakeredis 跨请求稳定）。"""
    from fastapi.testclient import TestClient

    import app.main as main_module

    async def _fake_init_redis():
        return fake_redis

    main_module.init_redis = _fake_init_redis

    with TestClient(app) as c:
        yield c


async def _create_user(db, username, role, password="test123456"):
    user = User(
        username=username,
        password_hash=hash_password(password),
        display_name=username,
        role=role,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    return user


@pytest.fixture()
def admin_user():
    """同步夹具：内部跑事件循环创建管理员。"""
    async def _run():
        async with async_session_factory() as db:
            return await _create_user(db, "admin_t", UserRole.ADMIN)
    return asyncio.run(_run())


@pytest.fixture()
def operator_user():
    async def _run():
        async with async_session_factory() as db:
            return await _create_user(db, "operator_t", UserRole.OPERATOR)
    return asyncio.run(_run())


def _login(client, username, password="test123456"):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


@pytest.fixture()
def admin_headers(admin_user, client):
    token = _login(client, "admin_t")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def operator_headers(operator_user, client):
    token = _login(client, "operator_t")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def seeded_data(client, admin_headers):
    """预置：场地 + 2 站点 + 设备 + 模板。"""
    site = client.post(
        "/api/v1/sites",
        json={
            "name": "东京仓库",
            "code": "SITE-001",
            "address": "日本东京",
            "manager": "张三",
            "phone": "13800000000",
        },
        headers=admin_headers,
    ).json()
    st1 = client.post(
        "/api/v1/stations",
        json={
            "site_id": site["id"],
            "name": "拣选点A",
            "code": "A1",
            "x": 1.0,
            "y": 2.0,
            "r": 0.0,
            "slot_no": "1",
            "station_type": "work",
        },
        headers=admin_headers,
    ).json()
    st2 = client.post(
        "/api/v1/stations",
        json={
            "site_id": site["id"],
            "name": "拣选点B",
            "code": "B1",
            "x": 3.0,
            "y": 4.0,
            "r": 90.0,
            "slot_no": "2",
            "station_type": "work",
        },
        headers=admin_headers,
    ).json()
    dev = client.post(
        "/api/v1/devices",
        json={
            "site_id": site["id"],
            "name": "机器人01",
            "code": "ROB-01",
            "device_type": "chassis",
            "vendor": "JAKA",
            "ip": "192.168.10.100",
            "mac": "48:b0:2d:39:f8:50",
        },
        headers=admin_headers,
    ).json()
    tpl = client.post(
        "/api/v1/templates",
        json={
            "site_id": site["id"],
            "name": "货架拣选模板",
            "code": "TPL-001",
            "template_type": "货架",
            "steps": [
                {"station_id": st1["id"], "action": "navigate"},
                {"station_id": st2["id"], "action": "navigate"},
            ],
        },
        headers=admin_headers,
    ).json()
    return {"site": site, "st1": st1, "st2": st2, "device": dev, "template": tpl}