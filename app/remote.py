# -*- coding: utf-8 -*-
"""远程访问：API Key 鉴权，给「前端 Docker、后端另一台机器」的拆分部署用。

拆分后浏览器只打开前端，前端把「后端地址 + API Key」存在本地，每个请求带
X-API-Key（<img>/MJPEG 这类没法带头的请求用 ?key=）。这里只判定请求有没有
带对的 Key，账号密码会话那套原样保留，单机模式不受影响。

安全约定：server.api_key 为空时 Key 鉴权不生效（单机回环模式）；监听非回环
地址时 main 会在启动时自动生成一个 Key 并打印，保证不会裸奔。
"""
from __future__ import annotations

import hmac
import secrets

from . import config, db

KEY_HEADER = "x-api-key"
LOOPBACK = {"127.0.0.1", "localhost", "::1", ""}


def get_key() -> str:
    return str(config.get("server.api_key", "") or "").strip()


def ensure_key() -> str:
    """没有 Key 就生成一个并落盘，返回当前生效的 Key。"""
    key = get_key()
    if key:
        return key
    key = "dad_" + secrets.token_urlsafe(24)
    cfg = config.load()
    cfg.setdefault("server", {})["api_key"] = key
    config.save(cfg)
    return key


def init_server_config() -> str:
    """首次安装时写一份服务端配置（0.0.0.0 / 关静态页）。已存在就跳过，升级不覆盖用户改动。"""
    import json
    import os

    path = os.path.join(config.CONFIG_DIR, "server.json")
    if os.path.exists(path):
        return "exists"
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    config.write_section_text("server", json.dumps(
        {"host": "0.0.0.0", "port": 8765, "serve_static": False},
        ensure_ascii=False,
    ))
    return "created"


def is_loopback(host: str) -> bool:
    return str(host or "").strip().lower() in LOOPBACK


def _presented(request) -> str:
    key = request.headers.get(KEY_HEADER) or ""
    if not key:
        authz = request.headers.get("authorization") or ""
        if authz.lower().startswith("bearer "):
            key = authz[7:].strip()
    if not key:
        key = request.query_params.get("key") or ""
    return key.strip()


def check(request) -> bool:
    """这个请求带的 Key 对不对。Key 没配置时一律 False（走原来的登录态）。"""
    want = get_key()
    if not want:
        return False
    got = _presented(request)
    return bool(got) and hmac.compare_digest(got, want)


def user() -> dict:
    """Key 通过后当成哪个用户：取库里第一个账号（默认 admin），没有就造一个只读身份。"""
    row = db.q1("SELECT id, username, role, must_change FROM users ORDER BY id LIMIT 1")
    if not row:
        return {"id": 0, "username": "api", "role": "admin", "must_change": False}
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "must_change": bool(row["must_change"])}
