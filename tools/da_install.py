#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""安装副作用管家（纯标准库）：开机自启 + Windows 优化项的写入与还原。

install.cmd / uninstall.cmd 只负责流程，注册表、电源计划、状态文件这些
容易在 cmd 里踩引号坑的活儿都交给这里。

    python tools/da_install.py apply   --root <项目根> --port 8765 --optimize 1 --autostart 1
    python tools/da_install.py restore --root <项目根>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

try:
    import winreg
except ImportError:  # 非 Windows
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DeltaAmmoDesk"

# (HKCU 子键, 值名, 状态文件里的键名)
TWEAKS = [
    (r"System\GameConfigStore", "GameDVR_Enabled", "GameConfigStore/GameDVR_Enabled", "关闭后台录制（GameDVR）", "gamedvr:off"),
    (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", "GameDVR/AppCaptureEnabled", "关闭游戏栏截图", "gamedvr:off"),
    (
        r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
        "SubscribedContent-338389Enabled",
        "ContentDeliveryManager/SubscribedContent-338389Enabled",
        "关闭系统提示推送",
        "tips:off",
    ),
]


def ok(msg: str) -> None:
    print("  [OK]  " + msg)


def warn(msg: str) -> None:
    print("  [!]   " + msg)


# ---------- 注册表 ----------

def set_run(value: str) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, value)


def del_run() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
            return True
    except OSError:
        return False


def read_dword(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return int(value)
    except OSError:
        return None


def write_dword(path: str, name: str, value: int) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)


def del_value(path: str, name: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


# ---------- 电源计划 ----------

def active_scheme():
    """取当前电源方案 GUID。不解析本地化文字，只认 8-4-4-4-12 形状。"""
    try:
        out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, errors="ignore").stdout
    except OSError:
        return None
    for token in out.replace(":", " ").split():
        token = token.strip()
        if len(token) == 36 and token.count("-") == 4:
            return token.lower()
    return None


def set_scheme(guid: str) -> bool:
    try:
        return subprocess.run(["powercfg", "/setactive", guid], capture_output=True).returncode == 0
    except OSError:
        return False


# ---------- 自启脚本 ----------

def write_vbs(root: Path) -> Path:
    vbs = root / "tools" / "run-hidden.vbs"
    vbs.parent.mkdir(parents=True, exist_ok=True)
    pyw = root / ".venv" / "Scripts" / "pythonw.exe"
    lines = [
        "Option Explicit",
        "Dim sh, root",
        'Set sh = CreateObject("WScript.Shell")',
        'root = "' + str(root) + '"',
        "sh.CurrentDirectory = root",
        'sh.Run """' + str(pyw) + '"" -m app.main --no-browser", 0, False',
    ]
    vbs.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return vbs


# ---------- 子命令 ----------

def cmd_apply(args) -> int:
    root = Path(args.root).resolve()
    state = {
        "installedAt": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "root": str(root),
        "port": int(args.port),
        "autostart": "on" if args.autostart else "off",
        "optimize": bool(args.optimize),
        "powerBefore": None,
        "regBefore": {},
        "applied": [],
    }

    if args.autostart:
        vbs = write_vbs(root)
        ok("静默启动脚本：" + str(vbs))
        set_run('wscript.exe "' + str(vbs) + '"')
        ok("开机自启已写入 HKCU\\...\\Run\\" + RUN_NAME)
    else:
        warn("按 -NoAutostart 跳过开机自启")

    if args.optimize:
        if winreg is None:
            warn("非 Windows 环境，跳过系统优化")
        else:
            before = active_scheme()
            state["powerBefore"] = before
            if set_scheme("SCHEME_MIN"):
                ok("电源计划 → 高性能")
                state["applied"].append("power:high")
            else:
                warn("电源计划切换失败（可能需要管理员），已跳过")

            for path, name, key, label, tag in TWEAKS:
                old = read_dword(path, name)
                state["regBefore"][key] = old
                try:
                    write_dword(path, name, 0)
                    ok(label)
                    if tag not in state["applied"]:
                        state["applied"].append(tag)
                except OSError as exc:
                    warn(label + " 失败：" + str(exc))
    else:
        warn("按 -NoOptimize 跳过系统优化")

    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    state_path = data_dir / "install-state.json"
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    ok("安装状态已记录：" + str(state_path))
    return 0


def cmd_restore(args) -> int:
    root = Path(args.root).resolve()
    state_path = root / "data" / "install-state.json"
    state = None
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text("utf-8"))
        except Exception as exc:
            warn("install-state.json 读不出来，只能做通用清理（" + str(exc) + "）")
    else:
        warn("没找到 install-state.json，只能做通用清理（自启项仍会删）")

    if del_run():
        ok("已删除开机自启")
    else:
        warn("没有找到开机自启项")

    if state and state.get("powerBefore"):
        if set_scheme(state["powerBefore"]):
            ok("电源计划已还原：" + state["powerBefore"])
        else:
            warn("电源计划还原失败（可能需要管理员）")

    if winreg is not None:
        saved = (state or {}).get("regBefore", {}) or {}
        for path, name, key, label, _tag in TWEAKS:
            if key not in saved:
                warn("没记录原值，跳过：" + name)
                continue
            old = saved[key]
            if old is None:
                del_value(path, name)
                ok("已删除注册表值 " + name)
            else:
                write_dword(path, name, int(old))
                ok("已还原 " + name + " = " + str(old))

    # 卸载后状态文件要与现状一致，否则下次看 install-state.json 会以为自启还开着
    if state_path.exists():
        state = state or {}
        state["uninstalledAt"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        state["autostart"] = "off"
        state["optimize"] = False
        state["applied"] = []
        try:
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            ok("安装状态已更新：标记为已卸载")
        except OSError as exc:
            warn("状态文件写不回去：" + str(exc))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="倒子弹助手：自启与系统优化")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_apply = sub.add_parser("apply", help="写自启、做优化、记录原值")
    p_apply.add_argument("--root", required=True)
    p_apply.add_argument("--port", default="8765")
    p_apply.add_argument("--optimize", type=int, default=1)
    p_apply.add_argument("--autostart", type=int, default=1)
    p_apply.set_defaults(func=cmd_apply)

    p_restore = sub.add_parser("restore", help="删自启、还原电源与注册表")
    p_restore.add_argument("--root", required=True)
    p_restore.set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
