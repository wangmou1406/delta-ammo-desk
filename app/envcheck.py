# -*- coding: utf-8 -*-
"""环境自检与自动配置。

两件事：
1. check()  —— 把「能不能跑起来」的条件一条条查出来（Python / 依赖 / OCR / 屏幕与窗口 /
                标定档 / 配置段 / 目录 / 数据库 / 端口 / 自启 / 客户端）。
2. fix()    —— 把能自己修的那部分修掉（补配置段、建目录、写默认标定、装缺的包、写自启），
                修不了的给一句可以直接照抄的指令。

原则：check 永不抛异常（任何一项查不动就记 warn），fix 只做幂等操作，重复点不会越修越乱。
"""
from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import threading
import time

from . import config, paths

# 依赖清单：(import 名, pip 名, 干什么用)
DEPS = [
    ("numpy", "numpy", "数值计算"),
    ("mss", "mss", "截屏"),
    ("cv2", "opencv-python", "图像处理"),
    ("win32gui", "pywin32", "窗口查找与激活"),
    ("pyautogui", "pyautogui", "键鼠"),
    ("pygetwindow", "pygetwindow", "窗口枚举"),
    ("fastapi", "fastapi", "Web 服务"),
    ("uvicorn", "uvicorn", "备用 ASGI 引擎"),
    ("httpx", "httpx", "抓行情"),
    ("apscheduler", "apscheduler", "定时任务"),
]

WRITE_DIRS = ["data", "data/shots", "data/download", "data/config", "profiles"]

_LOCK = threading.Lock()
_PIP = {"running": False, "last": "", "at": 0.0}


def _now() -> float:
    return time.time()


def _row(key, label, group, status, detail, fixable=False, hint="", extra=None):
    return {
        "key": key,
        "label": label,
        "group": group,
        "status": status,          # ok | warn | fail
        "detail": detail,
        "fixable": bool(fixable),
        "hint": hint,
        "extra": extra or {},
    }


def _root() -> str:
    return paths.app_dir()


# ---------------------------------------------------------------- 各项检查

def _check_python() -> dict:
    v = sys.version_info
    ver = "%d.%d.%d" % (v.major, v.minor, v.micro)
    frozen = paths.is_frozen()
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    ok = (v.major, v.minor) >= (3, 10)
    where = "打包版" if frozen else ("虚拟环境" if in_venv else "系统 Python")
    detail = "Python %s · %s · %s" % (ver, where, platform.architecture()[0])
    return _row("python", "Python 解释器", "运行", "ok" if ok else "fail", detail,
                hint="" if ok else "需要 3.10 以上，装一个新的再跑 install.bat")


def _check_deps() -> dict:
    missing = []
    for mod, pipname, why in DEPS:
        try:
            if importlib.util.find_spec(mod) is None:
                missing.append((pipname, why))
        except Exception:
            missing.append((pipname, why))
    total = len(DEPS)
    if not missing:
        return _row("deps", "依赖包", "运行", "ok", "%d 个依赖齐全" % total)
    names = "、".join(p for p, _ in missing)
    return _row("deps", "依赖包", "运行", "fail",
                "缺 %d/%d：%s" % (len(missing), total, names),
                fixable=True,
                hint="点修复会自动 pip 装（后台跑，装完重启本程序）",
                extra={"missing": [p for p, _ in missing]})


def _check_ocr() -> dict:
    has = importlib.util.find_spec("easyocr") is not None
    if has:
        return _row("ocr", "OCR 识别", "运行", "ok", "easyocr 已安装（首次识别会自动下模型，约 100MB）")
    return _row("ocr", "OCR 识别", "运行", "warn",
                "没装 easyocr：读价格/读倒计时会跳过，纯行情与模拟盘不受影响",
                fixable=True, hint="点修复装 easyocr+torch，体积较大（1GB 级），可先跳过")


def _check_screen() -> dict:
    try:
        u = ctypes.windll.user32
        w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
        except Exception:
            dpi = 96
        scale = round(dpi / 96.0 * 100)
        ratio = round(w / h, 3) if h else 0
        ok = abs(ratio - 16 / 9) < 0.05
        detail = "%dx%d · 缩放 %d%% · 比例 %s" % (w, h, scale, ratio)
        return _row("screen", "屏幕", "画面", "ok" if ok else "warn", detail,
                    hint="" if ok else "游戏建议 16:9 全屏窗口，否则锚点会偏")
    except Exception as e:
        return _row("screen", "屏幕", "画面", "warn", "读不到分辨率：%s" % e)


def _check_window() -> dict:
    try:
        from . import vision as v
        win = v.find_window()
        if not win:
            return _row("window", "游戏窗口", "画面", "warn",
                        "没找到三角洲窗口（没开游戏，或不是无边框窗口）",
                        hint="打开游戏、画面设「无边框窗口」，再点重新检测")
        ratio = win["w"] / max(1, win["h"])
        ok = abs(ratio - 16 / 9) < 0.04
        d = "%s · %dx%d · 比例 %.2f" % (win.get("title", "")[:18], win["w"], win["h"], ratio)
        return _row("window", "游戏窗口", "画面", "ok" if ok else "warn", d,
                    hint="" if ok else "不是 16:9，锚点换算会偏，建议 1920x1080 无边框")
    except Exception as e:
        return _row("window", "游戏窗口", "画面", "warn", "查不动：%s" % e)


def _check_profile() -> dict:
    try:
        from . import vision as v
        prof = v.load_profile()
        anchors = prof.get("anchors") or {}
        n = len(anchors)
        defaults = v.DEFAULT_ANCHORS
        custom = [k for k, val in anchors.items() if defaults.get(k) != list(val)]
        if n == 0:
            return _row("profile", "界面标定", "画面", "warn", "标定档里一个锚点都没有，自动操作会全部走默认值",
                        fixable=True, hint="点修复写入 1920x1080 通用默认锚点，之后再逐个校正")
        if not custom:
            return _row("profile", "界面标定", "画面", "warn",
                        "%d 个锚点全是通用默认值（未按你的机器校过）" % n,
                        hint="去「界面标定」抓一张当前画面，逐个点一遍准头更好")
        return _row("profile", "界面标定", "画面", "ok",
                    "%d 个锚点，其中 %d 个是你校过的" % (n, len(custom)))
    except Exception as e:
        return _row("profile", "界面标定", "画面", "warn", "查不动：%s" % e)


def _check_config() -> dict:
    try:
        cfg = config.load()
        want = set(config.DEFAULTS.keys())
        have = set(cfg.keys())
        miss = sorted(want - have)
        if miss:
            return _row("config", "配置结构", "配置", "warn",
                        "缺 %d 段：%s" % (len(miss), "、".join(miss[:6])),
                        fixable=True, hint="点修复按默认值补齐，你已改过的段不会被覆盖")
        return _row("config", "配置结构", "配置", "ok", "%d 段齐全（%s）" % (len(have), config.CONFIG_PATH))
    except Exception as e:
        return _row("config", "配置结构", "配置", "fail", "读配置失败：%s" % e,
                    fixable=True, hint="点修复会重建 data/config.json（原有段尽量保留）")


def _check_dirs() -> dict:
    bad = []
    for d in WRITE_DIRS:
        p = os.path.join(_root(), d.replace("/", os.sep))
        try:
            os.makedirs(p, exist_ok=True)
            probe = os.path.join(p, ".write_test")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
        except Exception:
            bad.append(d)
    if bad:
        return _row("dirs", "数据目录", "配置", "fail", "不可写：%s" % "、".join(bad),
                    fixable=True, hint="点修复会重建目录；还不行就是权限问题（别放 Program Files）")
    return _row("dirs", "数据目录", "配置", "ok", "%d 个目录可写（%s）" % (len(WRITE_DIRS), os.path.join(_root(), "data")))


def _check_db() -> dict:
    try:
        from . import db
        items = len(db.all_items())
        ticks = db.tick_count()
        return _row("db", "数据库", "配置", "ok", "%d 个品种 · %d 条 tick" % (items, ticks))
    except Exception as e:
        try:
            p = os.path.join(_root(), "data", "bot.db")
            con = sqlite3.connect(p, timeout=2)
            con.execute("select 1")
            con.close()
            return _row("db", "数据库", "配置", "warn", "库能打开，但应用层读失败：%s" % e)
        except Exception as e2:
            return _row("db", "数据库", "配置", "fail", "打不开 data/bot.db：%s" % e2,
                        hint="到 data 目录删掉 bot.db 会重建（历史记账会丢）")


def _check_port() -> dict:
    port = int(config.get("server.port", 8765) or 8765)
    listening = False
    try:
        s = socket.socket()
        s.settimeout(0.4)
        listening = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
    except Exception:
        pass
    taken = False
    try:
        s2 = socket.socket()
        s2.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s2.bind(("127.0.0.1", port))
        s2.close()
    except Exception:
        taken = True
    if listening:
        return _row("port", "服务端口", "系统接入", "ok", "%d 正在监听（http://127.0.0.1:%d）" % (port, port),
                    extra={"port": port})
    if taken:
        return _row("port", "服务端口", "系统接入", "warn", "%d 被别的程序占了" % port,
                    hint="去「全部参数 → 服务」改成 8766 之类，重启生效")
    return _row("port", "服务端口", "系统接入", "warn", "%d 没有监听（可能用了别的端口）" % port)


def _check_autostart() -> dict:
    if os.name != "nt":
        return _row("autostart", "开机自启", "系统接入", "warn", "非 Windows，跳过")
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
        try:
            val, _ = winreg.QueryValueEx(key, "DeltaAmmoDesk")
            return _row("autostart", "开机自启", "系统接入", "ok", "已登记：%s" % val[:70])
        except FileNotFoundError:
            return _row("autostart", "开机自启", "系统接入", "warn", "没登记，重启后要自己开",
                        fixable=True, hint="点修复会写 HKCU\\...\\Run（不需要管理员）")
        finally:
            winreg.CloseKey(key)
    except Exception as e:
        return _row("autostart", "开机自启", "系统接入", "warn", "查不动：%s" % e)


def _check_game() -> dict:
    try:
        from . import boot
        st = boot.status() or {}
        stage = st.get("stage") or st.get("status") or "unknown"
        exe = st.get("exe") or st.get("exe_path") or ""
        if stage in ("installed", "logged_in", "ready") or exe:
            return _row("game", "游戏客户端", "系统接入", "ok", "已识别：%s" % (exe or stage))
        if stage == "not_installed":
            return _row("game", "游戏客户端", "系统接入", "warn", "没检测到客户端",
                        hint="到「远程画面」填安装包地址或客户端路径，工具能代装（约 720MB）")
        return _row("game", "游戏客户端", "系统接入", "warn", "状态：%s" % stage,
                    hint="在「远程画面」点检测/一键装好就能用真机模式")
    except Exception as e:
        return _row("game", "游戏客户端", "系统接入", "warn", "查不动：%s" % e)


CHECKS = [_check_python, _check_deps, _check_ocr, _check_screen, _check_window,
          _check_profile, _check_config, _check_dirs, _check_db, _check_port,
          _check_autostart, _check_game]


def check() -> dict:
    items = []
    for fn in CHECKS:
        try:
            items.append(fn())
        except Exception as e:
            items.append(_row(fn.__name__, fn.__name__, "其它", "warn", "检查本身出错：%s" % e))
    c = {"ok": 0, "warn": 0, "fail": 0}
    for it in items:
        c[it["status"]] = c.get(it["status"], 0) + 1
    port = int(config.get("server.port", 8765) or 8765)
    return {
        "items": items,
        "summary": c,
        "env": {
            "root": _root(),
            "data_dir": os.path.join(_root(), "data"),
            "python": "%d.%d.%d" % sys.version_info[:3],
            "executable": sys.executable,
            "frozen": paths.is_frozen(),
            "port": port,
            "platform": platform.platform(),
            "pip": dict(_PIP),
        },
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------- 修复

def _fix_config():
    try:
        cfg = config.load()
        config.save(cfg)
        config.ensure_files()
        return True, "配置段已按默认值补齐"
    except Exception as e:
        return False, "补配置失败：%s" % e


def _fix_dirs():
    done = []
    for d in WRITE_DIRS:
        p = os.path.join(_root(), d.replace("/", os.sep))
        try:
            os.makedirs(p, exist_ok=True)
            done.append(d)
        except Exception:
            pass
    return (len(done) == len(WRITE_DIRS)), "目录就绪 %d/%d" % (len(done), len(WRITE_DIRS))


def _fix_profile():
    try:
        from . import vision as v
        prof = v.load_profile()
        if not (prof.get("anchors") or {}):
            prof["anchors"] = {k: list(val) for k, val in v.DEFAULT_ANCHORS.items()}
            v.save_profile(prof)
            return True, "写入 %d 个通用默认锚点（1920x1080）" % len(prof["anchors"])
        return True, "标定档已有 %d 个锚点，没动它" % len(prof["anchors"])
    except Exception as e:
        return False, "写标定失败：%s" % e


def _fix_deps():
    with _LOCK:
        if _PIP["running"]:
            return True, "上一轮 pip 还在跑，等它结束"
        missing = []
        for mod, pipname, _ in DEPS:
            try:
                if importlib.util.find_spec(mod) is None:
                    missing.append(pipname)
            except Exception:
                missing.append(pipname)
        if not missing:
            return True, "依赖本来就是齐的"
        _PIP.update(running=True, last="正在装：" + " ".join(missing), at=_now())

    def worker():
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"] + missing
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ok = p.returncode == 0
            tail = (p.stdout or p.stderr or "").strip().splitlines()[-1:] or [""]
            with _LOCK:
                _PIP.update(running=False, last=(("装完：" if ok else "失败：") + tail[0][:120]), at=_now())
        except Exception as e:
            with _LOCK:
                _PIP.update(running=False, last="装失败：%s" % e, at=_now())

    threading.Thread(target=worker, daemon=True).start()
    return True, "已开始后台装：%s（完成后要重启本程序）" % " ".join(missing)


def _fix_autostart():
    try:
        import winreg
        root = _root()
        # 优先生成静默启动脚本（有 pythonw 才能不弹黑框）
        vbs = os.path.join(root, "tools", "run-hidden.vbs")
        pyw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        os.makedirs(os.path.dirname(vbs), exist_ok=True)
        with open(vbs, "w", encoding="utf-8") as f:
            f.write('Option Explicit\r\n')
            f.write('Dim sh, root, cmd\r\n')
            f.write('Set sh = CreateObject("WScript.Shell")\r\n')
            f.write('root = "%s"\r\n' % root.replace('"', '""'))
            f.write('sh.CurrentDirectory = root\r\n')
            f.write('cmd = """" & "%s" & """ -m app.main --no-browser"\r\n' % exe.replace('"', '""'))
            f.write('sh.Run cmd, 0, False\r\n')
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\CurrentVersion\Run")
        try:
            winreg.SetValueEx(key, "DeltaAmmoDesk", 0, winreg.REG_SZ, 'wscript.exe "%s"' % vbs)
        finally:
            winreg.CloseKey(key)
        return True, "自启已写：%s" % exe
    except Exception as e:
        return False, "写自启失败：%s" % e


FIXERS = {
    "config": _fix_config,
    "dirs": _fix_dirs,
    "profile": _fix_profile,
    "deps": _fix_deps,
    "autostart": _fix_autostart,
}

# 「一键配置」只做结构类：建目录 / 补配置 / 写默认标定 / 登记自启。
# 依赖安装（deps）单独触发——它要下几百 MB，不该塞进「一键」里。
AUTOCONFIG_ORDER = ["dirs", "config", "profile", "autostart"]
FIX_ALL_ORDER = ["dirs", "config", "profile", "autostart", "deps"]


def fix(keys=None) -> dict:
    keys = list(keys or FIX_ALL_ORDER)
    results = []
    for k in keys:
        fn = FIXERS.get(k)
        if not fn:
            results.append({"key": k, "ok": False, "msg": "这一项没有自动修复"})
            continue
        try:
            ok, msg = fn()
        except Exception as e:
            ok, msg = False, "修复出错：%s" % e
        results.append({"key": k, "ok": bool(ok), "msg": msg})
    return {"results": results, "pip": dict(_PIP)}
