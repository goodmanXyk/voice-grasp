"""时间工具：统一使用东八区本地时间（Asia/Shanghai）。

数据库存储本地时间的朴素 datetime（无时区后缀），前端/接口直接按本地时间解析，
避免 UTC 存储导致显示偏差 8 小时。
"""

from datetime import datetime, timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=8))  # Asia/Shanghai


def now_local() -> datetime:
    """当前东八区本地时间（朴素 datetime，无时区信息）。"""
    return datetime.now(LOCAL_TZ).replace(tzinfo=None)


__all__ = ["LOCAL_TZ", "now_local"]