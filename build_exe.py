# -*- coding: utf-8 -*-
""" PyInstaller 打包脚本。用 Python 驱动，避免 .bat 在 GBK 代码页下把中文名弄坏。"""
import os, shutil, sys
sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
NAME = '倒子弹助手'

import PyInstaller.__main__ as pi
pi.run([
    '--noconfirm', '--clean', '--onedir',
    '--name', NAME,
    '--add-data', 'static;static',
    '--add-data', 'data/recipes.json;data',
    '--add-data', 'data/bullets.json;data',
    '--collect-submodules', 'app',
    '--collect-all', 'granian',
    'launcher.py',
])

dist = os.path.join(ROOT, 'dist', NAME)
dst_data = os.path.join(dist, 'data')
os.makedirs(dst_data, exist_ok=True)
for fn in ('recipes.json', 'bullets.json'):
    src = os.path.join(ROOT, 'data', fn)
    if os.path.exists(src) and not os.path.exists(os.path.join(dst_data, fn)):
        shutil.copy2(src, dst_data)
# 不把开发期的数据库/风控状态/配置带进发布包
for fn in os.listdir(dst_data):
    if fn.endswith('.db') or fn.endswith('.db-wal') or fn.endswith('.db-shm') or fn == 'guard.json' or fn == 'config.json':
        try:
            os.remove(os.path.join(dst_data, fn))
        except OSError:
            pass
print('BUILD OK ->', os.path.join(dist, NAME + '.exe'))