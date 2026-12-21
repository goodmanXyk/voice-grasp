# -*- coding: utf-8 -*-
"""TMS 一键启动脚本。

在 PyCharm 中：
1. 创建虚拟环境并安装依赖:  pip install -r backend/requirements.txt
2. 直接运行本文件（start.py）
3. 浏览器自动打开 http://192.168.10.243:3100  （默认账号 admin / 由本地配置）

后端 API 文档: http://192.168.10.243:8100/docs
"""

import os
import subprocess
import sys
import time
import webbrowser
from shutil import which

ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(ROOT, "backend")
FRONTEND = os.path.join(ROOT, "frontend")
SERVICE_HOST = os.environ.get("SERVICE_HOST", "192.168.10.243")
BACKEND_PORT = int(os.environ.get("BACKEND_PORT", "8100"))
FRONTEND_PORT = int(os.environ.get("FRONTEND_PORT", "3100"))

# Node 候选路径（PATH 优先，其次 Codex 运行时，便于本机直接使用）
_NODE_CANDIDATES = [
    r"C:\Program Files\nodejs\node.exe",
    os.path.join(os.environ.get("USERPROFILE", ""), ".cache", "codex-runtimes", "codex-primary-runtime", "dependencies", "node", "bin", "node.exe"),
]

_PNPM_CANDIDATES = [
    os.path.join(os.environ.get("USERPROFILE", ""), ".cache", "codex-runtimes", "codex-primary-runtime", "dependencies", "bin", "fallback", "pnpm.cmd"),
]


def find_node():
    p = which("node")
    if p:
        return p
    for c in _NODE_CANDIDATES:
        if os.path.exists(c):
            return c
    return None


def find_pnpm():
    p = which("pnpm")
    if p:
        return p
    for c in _PNPM_CANDIDATES:
        if os.path.exists(c):
            return c
    return None


def run_pnpm(pnpm, *args):
    command = [pnpm, *args]
    if os.name == "nt" and pnpm.lower().endswith((".cmd", ".bat")):
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", pnpm, *args]
    subprocess.run(command, cwd=FRONTEND, check=True)


def ensure_dirs():
    os.makedirs(os.path.join(BACKEND, "logs"), exist_ok=True)
    os.makedirs(os.path.join(FRONTEND, "logs"), exist_ok=True)


def main():
    py = sys.executable
    node = find_node()
    pnpm = find_pnpm()

    # 0) 依赖自检（明确指出缺哪个包、当前用的是哪个解释器）
    required = ["fastapi", "sqlalchemy", "aiomysql", "pymysql", "uvicorn", "pydantic", "redis", "jwt", "bcrypt", "loguru", "httpx"]
    missing = []
    for mod in required:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)

    if missing:
        print("=" * 60)
        print("[!] 缺少 Python 依赖，无法启动。")
        print("    当前解释器: %s" % sys.executable)
        print("    缺少模块: %s" % ", ".join(missing))
        print("=" * 60)
        print("请检查 PyCharm 是否使用了正确的解释器（应为 conda 环境 tms）：")
        print("    File -> Settings -> Project: TMS -> Python Interpreter -> 选择 tms")
        print("    (解释器路径: C:\\Users\\16095\\miniconda3\\envs\\tms\\python.exe)")
        print("或在该解释器里执行：")
        print("    pip install -r backend/requirements.txt")
        sys.exit(1)

    ensure_dirs()

    # 1) 初始化数据库（建库/建表/管理员/演示数据，幂等）
    print("==> 初始化数据库 ...")
    subprocess.run([py, "-m", "scripts.init_db"], cwd=BACKEND, check=True)
    subprocess.run([py, "-m", "scripts.bootstrap_single_arm"], cwd=BACKEND, check=True)

    procs = []

    # 2) 前端：首次先构建，再以生产模式启动
    if node is None:
        print("[!] 未找到 Node.js，前端无法启动；后端仍将运行于 :%d" % BACKEND_PORT)
        print("    请安装 Node.js 或打开 frontend 目录执行 `pnpm dev -p %d`" % FRONTEND_PORT)
    else:
        if not os.path.exists(os.path.join(FRONTEND, "node_modules", "next")):
            if pnpm is None:
                raise RuntimeError("前端依赖不存在，且未找到 pnpm")
            print("==> 安装前端依赖 ...")
            run_pnpm(pnpm, "install", "--frozen-lockfile")
        if not os.path.exists(os.path.join(FRONTEND, ".next", "BUILD_ID")):
            print("==> 首次构建前端（约 1 分钟）...")
            # 必须在 frontend 目录内构建，否则 Tailwind 找不到配置导致页面无样式
            subprocess.run(
                [node, os.path.join("node_modules", "next", "dist", "bin", "next"), "build"],
                cwd=FRONTEND, check=True,
            )
        print("==> 启动前端  http://%s:%d" % (SERVICE_HOST, FRONTEND_PORT))
        fe = subprocess.Popen(
            [node, os.path.join("node_modules", "next", "dist", "bin", "next"),
             "start", "-H", SERVICE_HOST, "-p", str(FRONTEND_PORT)],
            cwd=FRONTEND,
            stdout=open(os.path.join(FRONTEND, "logs", "dev-frontend.log"), "a", encoding="utf-8"),
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        procs.append(fe)

    # 3) 后端
    print("==> 启动后端  http://%s:%d  (API 文档 /docs)" % (SERVICE_HOST, BACKEND_PORT))
    be = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--host", SERVICE_HOST, "--port", str(BACKEND_PORT)],
        cwd=BACKEND,
        stdout=open(os.path.join(BACKEND, "logs", "dev-backend.log"), "a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    procs.append(be)

    time.sleep(4)
    if node is not None:
        print("==> 打开浏览器 ...")
        try:
            webbrowser.open("http://%s:%d" % (SERVICE_HOST, FRONTEND_PORT))
        except Exception:
            pass

    print("\nTMS 已启动，按 Ctrl+C 停止。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 ...")
        for p in procs:
            p.terminate()
        sys.exit(0)


if __name__ == "__main__":
    main()
