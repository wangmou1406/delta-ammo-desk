# -*- coding: utf-8 -*-
"""程序入口：起服务、开浏览器、挂调度。"""
from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser

# 无控制台环境（Windows 服务 / pythonw / wscript 隐藏启动）下 sys.stdout 可能是 None。
# 这里必须容忍：否则 import 阶段就 AttributeError，服务进程连 SCM 都连不上，
# 安装器会报「服务未能启动，请确认有足够权限启动系统服务」（错误 1920）。
_stdout = getattr(sys, "stdout", None)
if _stdout is not None and getattr(_stdout, "encoding", None) and _stdout.encoding.lower() != "utf-8":
    try:
        _stdout.reconfigure(encoding="utf-8")
        _stderr = getattr(sys, "stderr", None)
        if _stderr is not None:
            _stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from . import auth, config, db, market, paths, scheduler  # noqa: E402


def bootstrap() -> dict:
    config.load()
    stats = market.ensure_seeded()
    from . import craft
    craft.ensure_materials()
    auth.ensure_default()
    auth.purge_expired()
    return stats


def _granian_opts() -> dict:
    """把 server 段里跟引擎有关的键整理成 Granian 参数。

    granian 的 ASGI/RSGI 接口明确禁止 blocking_threads > 1（传了直接抛
    ConfigurationError('blocking_threads')），所以这里不传它；并发靠
    runtime_threads（Rust 运行时线程）和 anyio 默认线程池（40）来吃同步 sqlite 查询。
    """
    out: dict = {
        "workers": max(1, int(config.get("server.workers", 1) or 1)),
        "runtime_threads": max(1, int(config.get("server.runtime_threads", 4) or 4)),
        "backlog": max(1, int(config.get("server.backlog", 4096) or 4096)),
    }
    rbt = int(config.get("server.runtime_blocking_threads", 0) or 0)
    if rbt > 0:
        out["runtime_blocking_threads"] = rbt
    if os.name == "nt" and out["workers"] > 1:
        # granian 在 Windows 会自己降回 1，这里提前说明，免得用户以为配错了
        print("[启动] Windows 上 granian 不支持多 worker，按 1 个进程 + 多线程运行")
        out["workers"] = 1
    mode = str(config.get("server.runtime_mode", "mt") or "mt").strip().lower()
    try:
        from granian.constants import RuntimeModes

        out["runtime_mode"] = RuntimeModes(mode)
    except Exception:
        pass
    return out


def serve(host: str, port: int) -> None:
    """起 ASGI 服务：默认 granian（Rust 事件循环），不可用或无该模块时退回 uvicorn。

    打包后的 exe 里 granian 的 worker 子进程会反复崩（PyInstaller 冻结环境下
    OpenBLAS 起线程池拿不到内存），因此 frozen 时直接用 uvicorn，即使配置写了
    granian 也不启用 —— 否则用户双击 exe 只会看到窗口一闪就退出。
    """
    engine = str(config.get("server.engine", "auto") or "auto").strip().lower()
    if paths.is_frozen():
        if engine == "granian":
            print("[启动] 打包环境不支持 granian 的多进程 worker，改用 uvicorn")
        engine = "uvicorn"
    if engine in ("auto", "granian"):
        try:
            from granian import Granian
            from granian.constants import Interfaces
        except Exception as exc:
            if engine == "granian":
                raise
            print(f"[启动] granian 不可用（{exc}），改用 uvicorn")
        else:
            opts = _granian_opts()
            try:
                srv = Granian(
                    target="app.api:app",
                    address=host,
                    port=port,
                    interface=Interfaces.ASGI,
                    respawn_failed_workers=True,
                    log_level="warning",
                    **opts,
                )
            except Exception as exc:
                if engine == "granian":
                    raise
                print(f"[启动] granian 起不来（{exc}），改用 uvicorn")
            else:
                print(
                    "[启动] 引擎：granian %s（workers=%s，runtime=%s/%s 线程，runtime阻塞=%s，backlog=%s）"
                    % (
                        __import__("granian").__version__ if hasattr(__import__("granian"), "__version__") else "",
                        opts.get("workers"),
                        opts.get("runtime_mode", "auto"),
                        opts.get("runtime_threads"),
                        opts.get("runtime_blocking_threads", "auto"),
                        opts.get("backlog"),
                    )
                )
                srv.serve()
                return

    import uvicorn
    from .api import app

    print("[启动] 引擎：uvicorn（ASGI）")
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)


def _want_browser() -> bool:
    """要不要自动开默认浏览器。

    用户双击 exe 时希望直接看到界面，所以默认开；但开发/脚本里反复重启服务会把
    浏览器标签叠成一堆，所以支持两种关闭方式：
      - 环境变量 DA_NO_BROWSER=1
      - 启动参数 --no-browser
    """
    if "--no-browser" in sys.argv:
        return False
    if str(os.environ.get("DA_NO_BROWSER", "")).strip().lower() in ("1", "true", "yes", "on"):
        return False
    return bool(config.get("server.open_browser", True))


def ensure_remote_key(host: str) -> None:
    """监听非回环地址却没配 Key 时自动生成一个：后端一暴露就不能裸奔。"""
    from . import remote
    if remote.is_loopback(host) or remote.get_key():
        return
    key = remote.ensure_key()
    print("[启动] 检测到监听 %s（非本机回环），已生成 API Key：%s" % (host, key), flush=True)
    print("[启动] 前端连接时填这个 Key；随时可用 --show-key 再查", flush=True)


def run() -> None:
    stats = bootstrap()
    host = config.get("server.host", "127.0.0.1")
    port = int(config.get("server.port", 8765))
    ensure_remote_key(host)
    url = f"http://{host}:{port}"
    print(f"[启动] 数据就绪：{stats}")
    print(f"[启动] 网页控制台：{url}")
    if _want_browser():
        threading.Timer(1.8, lambda: webbrowser.open(url)).start()
    # 调度器不在这里起：granian 会用独立 worker 进程服务请求，父进程里起的调度器
    # worker 看不到（/api/health scheduler=false、任务列表空）。改由 app/api.py 的
    # startup 钩子在真正服务请求的进程里启动。
    serve(host, port)


def _show_key_ui() -> str:
    """弹一个原生消息框显示 API Key（MSI 安装完由安装器调用）。返回 Key。"""
    from . import remote
    key = remote.ensure_key()
    text = ("前端连接要填的 API Key：\n\n%s\n\n"
            "以后可在 开始菜单 → Delta Ammo Desk → 显示 API Key 再查。\n"
            "监听地址：0.0.0.0:8765（本机 http://127.0.0.1:8765）。" % key)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Delta Ammo Desk 后端已安装", 0x40)
    except Exception:
        print(key)
    return key


def cli() -> None:
    """命令入口：普通启动 / 服务模式 / 取 Key。安装包与快捷方式都走这里。"""
    argv = sys.argv[1:]
    if "--service" in argv:
        from .service import serve_service
        serve_service()  # 会被 SCM 阻塞住，不返回
        return
    if "--show-key-ui" in argv:
        _show_key_ui()
        return
    if "--init-server" in argv:
        from . import remote
        print(remote.init_server_config())
        return
    if "--show-key" in argv or "--ensure-key" in argv:
        from . import remote
        print(remote.ensure_key())
        return
    run()


if __name__ == "__main__":
    cli()
