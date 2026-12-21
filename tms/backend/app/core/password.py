"""密码哈希工具。使用 bcrypt。"""

import bcrypt


def hash_password(password: str) -> str:
    """生成密码哈希。"""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """校验密码。"""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


__all__ = ["hash_password", "verify_password"]