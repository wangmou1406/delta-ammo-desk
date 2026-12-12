# -*- coding: utf-8 -*-
"""路径解析：开发态与 PyInstaller 打包态都能正确找到资源与可写目录。

- bundle_dir(): 只读资源根。开发时是项目根；打包后是临时解包目录（_MEIPASS）。
- app_dir():     可写根。开发时是项目根；打包后是 exe 所在目录，
                 这样配置/数据库/截图/标定档都留在 exe 旁边，换机器拷目录就能用。
"""
from __future__ import annotations

import os
import shutil
import sys


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> str:
    if is_frozen():
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def app_dir() -> str:
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource(*parts: str) -> str:
    return os.path.join(bundle_dir(), *parts)


def ensure_seed(name: str) -> str:
    """把内置数据文件（bullets.json / recipes.json）复制到可写目录。

    已存在就不动——用户的改动（比如改过配方）优先，绝不被覆盖。
    """
    dst = os.path.join(app_dir(), "data", name)
    if os.path.exists(dst):
        return dst
    src = resource("data", name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(src):
        try:
            shutil.copy2(src, dst)
        except Exception:
            pass
    return dst
