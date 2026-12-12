# -*- coding: utf-8 -*-
"""账号密码鉴权：pbkdf2 口令派生 + 服务端会话令牌（HttpOnly Cookie）。

全部标准库，不引入新依赖。口令只存 pbkdf2 摘要 + 每用户独立盐，
会话令牌只存 sha256 摘要：库里即使被看到也拿不到可用的登录凭据。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from . import db

COOKIE = "da_session"
SESSION_DAYS = 14
_ITER = 200_000
DEFAULT_USER = "admin"
DEFAULT_PASS = "admin123"


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               bytes.fromhex(salt), _ITER).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user(username: str, password: str, role: str = "admin",
                must_change: int = 0) -> int:
    salt = secrets.token_hex(16)
    return db.exec(
        "INSERT INTO users(username,pwhash,salt,role,must_change,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (username.strip(), _hash(password, salt), salt, role, int(must_change),
         int(time.time())),
    )


def ensure_default() -> None:
    """首次启动建一个默认管理员；已存在则不动。"""
    if db.q1("SELECT id FROM users LIMIT 1"):
        return
    try:
        create_user(DEFAULT_USER, DEFAULT_PASS, "admin", must_change=1)
        db.add_run("auth", "ok", "已创建默认管理员 admin/admin123（建议登录后修改密码）")
    except Exception as exc:  # 并发首启撞唯一键
        db.add_run("auth", "err", f"创建默认管理员失败：{exc}")


def verify(username: str, password: str):
    row = db.q1("SELECT * FROM users WHERE username=?", (username.strip(),))
    if not row:
        return None
    calc = _hash(password, row["salt"])
    if not hmac.compare_digest(calc, row["pwhash"]):
        return None
    db.exec("UPDATE users SET last_login=? WHERE id=?", (int(time.time()), row["id"]))
    return row


def issue(user_id: int, ua: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.exec("INSERT INTO sessions(token_hash,user_id,created_at,expires_at,ua) VALUES(?,?,?,?,?)",
            (_token_hash(token), user_id, now, now + SESSION_DAYS * 86400, (ua or "")[:180]))
    return token


def resolve(token: str | None):
    if not token:
        return None
    row = db.q1(
        "SELECT s.expires_at, u.id, u.username, u.role, u.must_change "
        "FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
        (_token_hash(token),),
    )
    if not row:
        return None
    if row["expires_at"] < time.time():
        db.exec("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "must_change": bool(row["must_change"])}


def revoke(token: str | None) -> None:
    if token:
        db.exec("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def purge_expired() -> int:
    return db.exec("DELETE FROM sessions WHERE expires_at<?", (int(time.time()),))


def change_password(user_id: int, old: str, new: str) -> tuple[bool, str]:
    row = db.q1("SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        return False, "账号不存在"
    if not hmac.compare_digest(_hash(old, row["salt"]), row["pwhash"]):
        return False, "原密码不正确"
    if len(new) < 6:
        return False, "新密码至少 6 位"
    salt = secrets.token_hex(16)
    db.exec("UPDATE users SET pwhash=?,salt=?,must_change=0 WHERE id=?",
            (_hash(new, salt), salt, user_id))
    # 改密码后踢掉其他会话，只留当前这条由调用方重新签发
    db.exec("DELETE FROM sessions WHERE user_id=?", (user_id,))
    return True, "密码已更新"


def user_count() -> int:
    row = db.q1("SELECT COUNT(*) AS n FROM users")
    return int(row["n"]) if row else 0
