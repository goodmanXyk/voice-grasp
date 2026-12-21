"""本地启动入口: python run.py [--reload]"""

import argparse

import uvicorn

from app.config import settings

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="TMS 后端启动")
    parser.add_argument("--reload", action="store_true", help="热重载模式")
    args = parser.parse_args()
    uvicorn.run(
        "app.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=args.reload,
    )