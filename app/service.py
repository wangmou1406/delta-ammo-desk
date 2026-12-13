# -*- coding: utf-8 -*-
r"""把后端注册成 Windows 服务（无窗口、开机自启）。

安装包用这条命令注册（由 NSIS 安装器执行）：
    sc create DeltaAmmoDesk binPath= "\"<安装目录>\DeltaAmmoDesk.exe\" --service" start= auto
SCM 拉起时带着 --service，主入口走 serve_service() 进服务分派器。

服务里固定用 uvicorn 而不是 granian：服务停止时需要一个可控的优雅退出信号，
granian 的进程内 worker 不好收；granian 只在源码 start.bat 那条路上用。
"""
from __future__ import annotations

import os
import socket
import threading
import time

SERVICE_NAME = "DeltaAmmoDesk"
SERVICE_DISPLAY = "Delta Ammo Desk Backend"


def serve_service() -> None:
    """入口：--service 时调用，跑 Service Control Dispatcher（会阻塞）。"""
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil

    class BackendService(win32serviceutil.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = SERVICE_DISPLAY
        _svc_description_ = "倒子弹助手后端：行情/倒卖/游戏自动化与 HTTP API（前端用 Docker 版连接）"

        def __init__(self, args):
            win32serviceutil.ServiceFramework.__init__(self, args)
            self._stop = win32event.CreateEvent(None, 0, 0, None)
            self._server = None
            self._thread = None

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            try:
                if self._server is not None:
                    self._server.should_exit = True
            except Exception:
                pass
            win32event.SetEvent(self._stop)

        def SvcDoRun(self):
            servicemanager.LogInfoMsg("%s starting" % SERVICE_NAME)
            try:
                self._start_server()
            except Exception as exc:
                import traceback
                servicemanager.LogErrorMsg("%s 启动失败：%s" % (SERVICE_NAME, exc))
                self._log_traceback(traceback.format_exc())
                return
            win32event.WaitForSingleObject(self._stop, win32event.INFINITE)
            if self._thread is not None:
                self._thread.join(timeout=20)
            servicemanager.LogInfoMsg("%s stopped" % SERVICE_NAME)

        def _log_traceback(self, text: str) -> None:
            try:
                from . import paths
                d = os.path.join(paths.app_dir(), "data", "logs")
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "service.log"), "a", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + text + "\n")
            except Exception:
                pass

        def _start_server(self):
            import logging
            import sys

            from . import config, paths

            log_dir = os.path.join(paths.app_dir(), "data", "logs")
            try:
                os.makedirs(log_dir, exist_ok=True)
                # 服务没有控制台，sys.stdout 可能是 None；把 print 重定向进日志，避免打印把服务打挂
                sys.stdout = open(os.path.join(log_dir, "service.stdout.log"),
                                  "a", encoding="utf-8", buffering=1)
                sys.stderr = sys.stdout
            except Exception:
                pass
            try:
                logging.basicConfig(
                    filename=os.path.join(log_dir, "service.log"),
                    level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s",
                )
            except Exception:
                pass

            # 建库、灌种子、建默认账号：和源码启动走同一套
            from .main import bootstrap, ensure_remote_key
            bootstrap()

            import uvicorn

            from .api import app

            host = str(config.get("server.host", "0.0.0.0") or "0.0.0.0")
            port = int(config.get("server.port", 8765) or 8765)
            ensure_remote_key(host)
            cfg = uvicorn.Config(app, host=host, port=port, log_level="warning",
                                 access_log=False, log_config=None)
            self._server = uvicorn.Server(cfg)
            self._thread = threading.Thread(target=self._server.run, name="uvicorn", daemon=True)
            self._thread.start()
            deadline = time.time() + 30
            while time.time() < deadline:
                s = socket.socket()
                s.settimeout(0.5)
                try:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        servicemanager.LogInfoMsg("%s listening on %s:%s" % (SERVICE_NAME, host, port))
                        return
                finally:
                    s.close()
                if not self._thread.is_alive():
                    raise RuntimeError("uvicorn 线程已退出，检查 data/logs/service.log")
                time.sleep(0.3)
            raise RuntimeError("30 秒内端口 %s 没有就绪" % port)

    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(BackendService)
    try:
        servicemanager.StartServiceCtrlDispatcher()
    except Exception as exc:  # 直接双击 exe 带 --service 时会报 1063，给一句人话
        raise SystemExit("DeltaAmmoDesk --service 只应由 Windows 服务管理器启动：%s" % exc)
