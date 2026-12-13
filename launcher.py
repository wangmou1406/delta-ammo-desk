# -*- coding: utf-8 -*-
"""PyInstaller 打包入口：双击 exe 起服务，与 python -m app.main 行为一致。

拆机部署用到的几个参数都从 app.main.cli() 分发：
  --show-key   打印（必要时生成）API Key，前端连接时填这个
  --service    由 Windows 服务管理器拉起时走服务分派器（安装包注册的服务命令带它）
"""
from app.main import cli

if __name__ == "__main__":
    cli()
