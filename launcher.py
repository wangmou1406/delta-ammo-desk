# -*- coding: utf-8 -*-
"""PyInstaller 打包入口：双击 exe 起服务，与 python -m app.main 行为一致。

拆机部署用到的几个参数：
  --show-key   打印（必要时生成）API Key，前端连接时填这个
  --service    由 Windows 服务管理器拉起时走服务分派器（MSI 注册的服务命令带它）
"""
import sys


def _main() -> None:
    # 服务入口必须在 import app.main 之前分流：服务没有控制台，import 期任何
    # 「sys.stdout 一定存在」的假设都会在 SCM 连接前把进程打挂（安装报错误 1920）。
    if "--service" in sys.argv[1:]:
        from app.service import serve_service
        serve_service()
        return
    from app.main import cli
    cli()


if __name__ == "__main__":
    _main()
