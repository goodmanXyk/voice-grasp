# TMS · 异构机器人任务管理系统

面向异构机器人/设备的任务管理系统（Task Management System），原创实现，功能借鉴经典 TMS 流程，界面风格对标现代控制台（极简卡片、圆角、淡边框、Geist 字体）。

## 技术栈

| 层 | 技术 |
|----|------|
| 后端 | FastAPI + SQLAlchemy 2.0 (async) + Uvicorn |
| 前端 | Next.js 14 + React 18 + Tailwind CSS 3 + TypeScript + Geist |
| 数据库 | MySQL（本机 3306，Navicat 可管理；也可切换 PostgreSQL） |
| 缓存/锁 | Redis 7（可选，未安装时自动降级为进程内锁） |
| 迁移 | Alembic |
| 部署 | Docker Compose |

## 目录结构

```
TMS/
├── backend/            # FastAPI 后端
│   ├── app/            # 应用代码（api/core/models/schemas/middleware）
│   ├── alembic/        # 数据库迁移
│   ├── tests/          # pytest 测试（36 个用例）
│   └── Dockerfile
├── frontend/           # Next.js 前端
│   ├── app/            # 页面（login / console 各模块）
│   ├── components/     # 轻量 UI 组件库
│   └── lib/            # API 客户端 / 认证 / WebSocket / 类型
├── deploy/             # 运维脚本（数据库备份等）
├── docker-compose.yml
└── .env.example
```

## 功能模块（v1）

- **场地管理**：场地（替代门店）分组，负责人/电话/地址/状态。
- **设备管理**：异构设备台账（类型/厂商/底盘/车辆/IP/MAC），心跳在线状态，启用/禁用。
- **站点管理**：导航目标点（坐标 x/y/r、变量名、库位、触发类型、站点类型）。
- **任务模板**：场地 + 有序站点步骤序列，可启停、可编辑步骤。
- **任务管理**：基于模板创建任务（自动生成子任务快照），状态机
  `created → queued → running → completed / failed / cancelled`，
  支持启动 / 取消 / 重试 / 删除，Redis 设备互斥锁保证单设备单任务，
  WebSocket 实时推送执行进度。

## 快速开始

### 方式一：PyCharm 一键启动（推荐，本机开发）

```bash
# 1. 在 PyCharm 创建虚拟环境并安装依赖
pip install -r backend/requirements.txt

# 2. 直接运行根目录 start.py
#    - 自动建库建表 + 写入演示数据（可在 Navicat 查看 tms 库）
#    - 自动启动后端 http://192.168.10.243:8100/docs
#    - 自动构建并启动前端 http://192.168.10.243:3100 （admin / 由本地配置）
```

数据库使用本机 MySQL（root / 由本地配置），Navicat 连接 localhost:3306 即可看到 `tms` 库。
Redis 可选：未安装时后端自动降级为进程内锁，不影响本地使用。

### 方式二：手动启动

```bash
# 后端（backend 目录）
python -m venv .venv
.venv\Scripts\activate
pip install -r backend/requirements.txt
python -m scripts.init_db     # 建库建表 + 演示数据（幂等）
python run.py --reload        # 或 python -m uvicorn app.main:app --reload

# 前端（frontend 目录）
pnpm install
pnpm dev -p 3100              # 本地 3000 常被 jasonxyk.cn 占用，故用 3100
```

### 方式三：Docker Compose（生产部署）

```bash
cp .env.example .env   # 修改 JWT_SECRET_KEY / SUPER_ADMIN_PASSWORD
docker compose up -d --build
docker compose exec backend alembic upgrade head
# 前端: http://192.168.10.243:3100   API: http://192.168.10.243:8100/docs
```

## 接口测试脚本（test_api.py）

根目录 	est_api.py 可用 Python 标准库直接测试接口，无需额外依赖：

`ash
python test_api.py login                                  # 登录
python test_api.py templates                              # 模板列表
python test_api.py devices                                # 设备列表
python test_api.py create --template 模板ID --device 设备ID --name 任务名 --status pending
python test_api.py create --template 模板ID --device 咖啡机ID --device LumiID --name 母任务   # 多设备
python test_api.py list --status pending                  # 任务列表
python test_api.py detail --task 任务ID                   # 任务详情/状态
python test_api.py pending --device 设备ID                # 设备轮询待领取
python test_api.py claim --task 任务ID --seq 0            # 领取（待领取->已领取）
python test_api.py start --task 任务ID --seq 0            # 开始执行（->正在执行）
python test_api.py complete --task 任务ID --seq 0         # 完成
python test_api.py fail --task 任务ID --seq 0 --message 原因
python test_api.py demo --template 模板ID --device 设备ID --name 演示   # 完整闭环
`

可用环境变量覆盖：TMS_BASE_URL / TMS_USERNAME / TMS_PASSWORD。

## 测试

```bash
cd backend
python -m pytest tests -q   # 36 个用例：认证/权限/四模块 CRUD/状态机/互斥锁/模拟器/重启恢复
```

## 24h 稳定运行设计

- 所有容器 `restart: unless-stopped` + 健康检查 + 依赖健康检查。
- 后端单进程 Uvicorn（WebSocket 简单可靠），Docker 日志轮转（20MB × 5）。
- 设备心跳超时（60s）自动置离线；服务重启时遗留正在执行的任务自动标记失败并清空设备锁。
- 数据库每日备份：`deploy/backup.sh`（建议 cron 每天 3 点执行，保留 7 天）。
- Redis 开启 AOF 持久化。

## 生产注意事项

- 修改 `.env` 中的 `JWT_SECRET_KEY`、`SUPER_ADMIN_PASSWORD`、`POSTGRES_PASSWORD`。
- 域名部署时设置 `CORS_ORIGINS` 与 `NEXT_PUBLIC_API_BASE`（构建期注入，需重新构建前端镜像）。
- 接真实设备：实现设备协议适配器并替换 `app/core/simulator.py` 的虚拟执行逻辑，任务下发/状态回传协议与模拟器保持一致。
