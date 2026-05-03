"""
安全工具函数
"""
import bcrypt
import hashlib
import hmac
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from app.config import get_settings

settings = get_settings()

_BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")
_LONG_PASSWORD_PREFIX = "bcrypt_sha256$"


def _ensure_bytes(password: str) -> bytes:
    return str(password or "").encode("utf-8")


def _prepare_password_bytes(password: str, *, force_digest: bool = False) -> bytes:
    """
    bcrypt 只能稳定处理 72 字节以内的输入。

    旧实现依赖 passlib + bcrypt，在当前 bcrypt 5.x 环境下会在后端自检阶段直接抛错，
    导致注册成功后的账号入库失败。这里改成直接使用 bcrypt，并对超长密码做
    sha256 预处理，避免再次触发同类问题。
    """
    raw = _ensure_bytes(password)
    if force_digest or len(raw) > 72:
        return hashlib.sha256(raw).hexdigest().encode("ascii")
    return raw


def hash_password(password: str) -> str:
    """
    哈希密码

    Args:
        password: 明文密码

    Returns:
        哈希后的密码
    """
    prepared = _prepare_password_bytes(password)
    hashed = bcrypt.hashpw(prepared, bcrypt.gensalt()).decode("utf-8")
    if len(_ensure_bytes(password)) > 72:
        return f"{_LONG_PASSWORD_PREFIX}{hashed}"
    return hashed


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    验证密码

    Args:
        plain_password: 明文密码
        hashed_password: 哈希密码

    Returns:
        是否匹配
    """
    hashed = str(hashed_password or "")
    if not hashed:
        return False

    if hashed.startswith(_LONG_PASSWORD_PREFIX):
        target_hash = hashed[len(_LONG_PASSWORD_PREFIX):]
        prepared = _prepare_password_bytes(plain_password, force_digest=True)
    elif hashed.startswith(_BCRYPT_PREFIXES):
        target_hash = hashed
        prepared = _prepare_password_bytes(plain_password)
    else:
        return hmac.compare_digest(str(plain_password or ""), hashed)

    try:
        return bcrypt.checkpw(prepared, target_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    创建访问令牌

    Args:
        data: 要编码的数据
        expires_delta: 过期时间增量

    Returns:
        JWT令牌
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

    return encoded_jwt


def decode_access_token(token: str) -> Optional[dict]:
    """
    解码访问令牌

    Args:
        token: JWT令牌

    Returns:
        解码后的数据，失败返回None
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError:
        return None
