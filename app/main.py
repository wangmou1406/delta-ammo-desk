# -*- coding: utf-8 -*-
"""程序入口：起服务、开浏览器、挂调度。"""
from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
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


def run() -> None:
    stats = bootstrap()
    host = config.get("server.host", "127.0.0.1")
    port = int(config.get("server.port", 8765))
    url = f"http://{host}:{port}"
    print(f"[启动] 数据就绪：{stats}")
    print(f"[启动] 网页控制台：{url}")
    if _want_browser():
        threading.Timer(1.8, lambda: webbrowser.open(url)).start()
    # 调度器不在这里起：granian 会用独立 worker 进程服务请求，父进程里起的调度器
    # worker 看不到（/api/health scheduler=false、任务列表空）。改由 app/api.py 的
    # startup 钩子在真正服务请求的进程里启动。
    serve(host, port)


if __name__ == "__main__":
    run()
