# 部署指南 · v2.0.0 前后端拆分

v2.0.0 把原来的「一个程序自带网页」拆成两块，可以放在两台机器上：

```
  浏览器 ──> 前端（Docker / nginx :8080） ──HTTP + API Key──> 后端（Windows 服务 :8765）
             只放静态页面，不碰数据                      行情 / 自动化 / OCR / 数据库 / 游戏
```

- **后端**：装在开游戏的那台 Windows 机器上，注册成服务、开机自启，默认监听 `0.0.0.0:8765`。
- **前端**：一个 nginx 容器，只托管静态页；浏览器打开它，它在页面上问你「后端地址 + API Key」，之后直接调后端接口。
- **认证**：API Key（请求头 `X-API-Key`；`<img>`/MJPEG 这类带不了头的用 `?key=`）。不再依赖 cookie 跨机。
- 同一台机器也可以这么拆；单机老用法（`install.bat` / `start.bat`）保持原样。

---

## 1. 后端（Windows，跑游戏的那台）

### 1.1 安装（MSI）

拿构建产物 `DeltaAmmoDesk-Setup-2.0.0.msi`，双击安装（需要管理员，会弹 UAC；中文向导，可改安装目录）。安装程序会：

1. 装到 `C:\Program Files\DeltaAmmoDesk`（免 Python，PyInstaller 已把运行时打进去）
2. 首次安装写入 `data\config\server.json`：`host=0.0.0.0`、`port=8765`、`serve_static=false`（已存在就跳过，升级不覆盖你改过的值）
3. 生成 API Key，装完在桌面弹窗显示（也可以之后从开始菜单看）
4. 加防火墙入站规则：TCP 8765（由 WiX 防火墙扩展管理，卸载时自动删）
5. 注册 Windows 服务 `DeltaAmmoDesk`（自动启动）并立即启动
6. 建开始菜单：显示 API Key / 重启后端服务 / 后端状态（JSON）

> 升级安装会保留已有的 `data\`（数据库、配置、Key、截图、标定档）。

静默安装（批量部署 / 无界面）：

```bat
msiexec /i DeltaAmmoDesk-Setup-2.0.0.msi /qn /l*v install.log
"C:\Program Files\DeltaAmmoDesk\DeltaAmmoDesk.exe" --show-key
```

静默装不会弹 Key 弹窗（弹窗只在交互安装时出现），装完用上面的 `--show-key` 取。

### 1.2 验证后端

本机浏览器打开 <http://127.0.0.1:8765/>，应看到一段 JSON（`"service": "Delta Ammo Desk backend"`）。

```bat
sc query DeltaAmmoDesk
```

服务状态应为 `RUNNING`。

### 1.3 服务管理

| 操作 | 命令 / 位置 |
| --- | --- |
| 停止 / 启动 / 重启 | `sc stop DeltaAmmoDesk`、`sc start DeltaAmmoDesk`，或开始菜单「重启后端服务」 |
| 看状态 | `sc query DeltaAmmoDesk` / 服务管理器 |
| 改端口 / Key | 改 `C:\Program Files\DeltaAmmoDesk\data\config\server.json`，重启服务 |
| 服务日志 | `C:\Program Files\DeltaAmmoDesk\data\logs\service.log` |
| 业务数据 | 同目录下 `data\bot.db`、`data\config\`、`data\shots\` |

改端口后记得同步防火墙：

```bat
netsh advfirewall firewall add rule name="Delta Ammo Desk Backend (TCP 9000)" dir=in action=allow protocol=TCP localport=9000
```

### 1.3.1 ⚠ 服务模式与「游戏自动化」的硬限制

Windows 服务跑在 **Session 0**，和登录后的桌面会话是隔离的：**截屏拿到黑屏、键鼠投递到不了游戏窗口**。所以：

- ✅ 服务模式下正常：行情抓取、看板/分析/预测、模拟盘、Web API、调度器、数据库。
- ❌ 服务模式下不正常：界面标定取图、OCR 读价、自动倒卖/制造的真机操作、远程画面。

如果你要的是「开机自启 + 无窗口 + 自动化能用」，就不要用服务，改成**登录时自启的桌面进程**：

1. 管理员 PowerShell：`sc stop DeltaAmmoDesk; sc delete DeltaAmmoDesk`（停掉服务）
2. 计划任务「登录时」运行 `DeltaAmmoDesk.exe --no-browser`，用 `wscript` 包一层隐藏控制台：

```bat
schtasks /Create /TN "DeltaAmmoDesk" /SC ONLOGON /RL HIGHEST /TR "wscript.exe //nologo \"C:\Program Files\DeltaAmmoDesk\run-hidden.vbs\"" /F
```

3. 开机登录后它就在你的桌面会话里跑，截图和键鼠都正常；关掉登录会话即停止。

两种模式共用同一份 `data\`，随时可以切换（服务停掉再起桌面进程即可，别同时开，端口会冲突）。

### 1.4 不装服务直接跑（调试用）

```bat
"C:\Program Files\DeltaAmmoDesk\DeltaAmmoDesk.exe" --show-key
"C:\Program Files\DeltaAmmoDesk\DeltaAmmoDesk.exe"        :: 前台起服务，关窗口即停
```

源码方式（仓库根）：

```bat
python -m app.main --no-browser
python -m app.main --show-key
```

### 1.5 卸载

「设置 → 应用」里找「Delta Ammo Desk 后端」卸载，或：

```bat
msiexec /x DeltaAmmoDesk-Setup-2.0.0.msi /qn
```

卸载会停服务、删防火墙规则、删快捷方式；运行期生成的 `data\`（数据库、配置、Key、截图、标定档）会保留，重装后接着用。要彻底清掉就再手动删 `C:\Program Files\DeltaAmmoDesk\data`。

---

## 2. 前端（Docker）

### 2.1 拉取镜像（推荐）

```bash
docker login ghcr.io           # 包目前是 private，需要 GitHub 账号（有 read:packages 权限）
docker pull ghcr.io/wangmou1406/delta-ammo-desk-web:2.0.0
```

固定到某次构建可用 digest：

```bash
docker pull ghcr.io/wangmou1406/delta-ammo-desk-web@sha256:2c23cd693dfc2b23df628876047bb164e31016f92120b7869064693b52537f3b
```

> 想让别人免登录拉取：GitHub 包页面 → `Package settings` → `Danger Zone` → `Change visibility` → Public（GitHub 没有改容器可见性的 API，只能网页操作）。

### 2.1.1 自己构建镜像

在仓库根目录（`frontend/Dockerfile` 的 context 必须是根，因为要拷 `static/`）：

```bash
docker build -f frontend/Dockerfile -t delta-ammo-desk-web:2.0.0 .
```

### 2.2 运行

```bash
docker run -d --name da-web -p 8080:80 \
  -e BACKEND_URL=http://192.168.1.20:8765 \
  -e API_KEY=dad_xxxxxxxxxxxxxxxx \
  ghcr.io/wangmou1406/delta-ammo-desk-web:2.0.0
```

或：

```bash
docker compose -f frontend/docker-compose.yml up -d --build
```

浏览器打开 `http://<前端那台机器>:8080`。

### 2.3 两个环境变量

| 变量 | 作用 |
| --- | --- |
| `BACKEND_URL` | 后端地址，如 `http://192.168.1.20:8765`；留空则首次打开弹窗手填 |
| `API_KEY` | 后端「显示 API Key」里那串；留空则弹窗手填 |

留空完全可以用：页面第一次打开会显示「连接后端」，填完存在这台浏览器的 `localStorage`，下次直接进。

### 2.4 换后端 / 清连接信息

页面左下角常驻「连接设置」按钮，随时能改地址和 Key；侧栏「退出」在拆分模式下就是清掉连接信息并回到连接页。

### 2.5 放在反代 / HTTPS 后面

镜像只监听 80，可以套一层 Caddy / Nginx / Traefik 加 TLS。注意：**后端也要能被浏览器直接访问**（前端是在浏览器里直连后端，不经过容器转发），所以后端得有个浏览器可达的地址；如果只把前端放公网，后端仍要 VPN 或同为 HTTPS 域名。

---

## 3. 网络与安全

- 两台机器在同一网段（或路由可达），互相 `ping` 通；后端 8765、前端 8080 放行。
- 后端防火墙规则只放行 TCP 8765；Windows 网络类型是「公用」时同样生效。
- **API Key 就是口令**：拿到它就能调用全部接口（含实盘下单选品、远程画面、键鼠投递）。不要发群里/截图外传。
- 轮换 Key：改 `data\config\server.json` 的 `api_key`（随便一长串随机字符），重启服务，再去前端「连接设置」更新。
- CORS 默认放行 `*`：前端地址不固定时最省事；要收紧就把 `server.json` 的 `cors_origins` 改成 `http://your-web:8080`。
- 不要直接把 8765 暴露到公网；跨公网请用 VPN / 内网穿透 + HTTPS 反代。

---

## 4. 构建（开发者）

### 4.1 后端 exe + MSI

一次性前置（WiX 5）：

```powershell
dotnet tool install --global wix --version 5.0.2
```

> UI / Firewall 两个扩展（5.0.2）由构建脚本按需自动补，首次需要能访问 nuget.org。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1
```

- 产物：`dist\DeltaAmmoDesk\`（onedir，免 Python）+ `dist\DeltaAmmoDesk-Setup-2.0.0.msi`
- 只想要 exe：`-SkipMsi`
- 复用已有 dist、只重出 MSI：`-SkipPyInstaller`
- 指定解释器 / dist / WiX：`-Python ...`、`-DistDir ...`、`-WixExe ...`
- 版本号：`-Version 2.0.1`（MSI 的 ProductVersion 只取前三段）

脚本做的事：PyInstaller `--onedir` 打包 `launcher.py` → 扫描 dist 生成 `build\appfiles.generated.wxs`（每个文件一个组件，GUID 由路径确定性生成，升级/修补不会乱）→ `wix build` 带 `-culture zh-CN` 出 MSI。

安装时的动作：`--init-server`（写 server.json：0.0.0.0 / 关静态页）、`--ensure-key`（生成 API Key）、装完 `--show-key-ui`（弹窗展示 Key，静默安装时跳过）。

### 4.2 前端镜像

```bash
docker build -f frontend/Dockerfile -t delta-ammo-desk-web:2.0.0 .
```

容器启动时 `frontend/da-config.sh` 会把 `BACKEND_URL`/`API_KEY` 写成 `/config.js`；改这两个变量重启容器即可，不用重建镜像。

### 4.3 版本号改哪里

- `app/api.py` 的 `APP_VERSION`
- `static/index.html` 侧栏底部 `v2.0.0`（跑起来后会被 `/api/health` 的版本覆盖）
- `frontend/Dockerfile` / `frontend/docker-compose.yml` 的镜像 tag
- `packaging/build_backend.ps1` 的 `-Version` 默认值（MSI 的 ProductVersion 也用它）

---

## 5. 排错

| 现象 | 原因 / 处理 |
| --- | --- |
| 打开前端一直弹「连接后端」 | 正常：还没填地址/Key。填「后端机器 IP:8765」和 Key |
| 提示「连不上」 | 两台机器不同网段 / 后端服务没起 / 防火墙没放行 / 地址写错（不要写 127.0.0.1） |
| 提示「API Key 不对」 | Key 抄错或换过没同步；去开始菜单「显示 API Key」重新拿 |
| 后端本机 8765 打不开 | `sc query DeltaAmmoDesk`；看 `data\logs\service.log`；端口被占用就改端口 |
| 浏览器控制台 CORS 报错 | 后端 `cors_origins` 配窄了，改回 `*` 或加前端地址 |
| 页面样式/图标 404 | 镜像构建时 context 不是仓库根，`static/` 没进去 |
| 画面流（远程画面）不显示 | MJPEG 走 `?key=`，确认浏览器能直连后端；游戏窗口没开时本来就没画面 |
| 服务启动失败 | 查 `data\logs\service.log`；`server.json` 写坏（JSON 带 BOM 已兼容，语法错会回默认值） |
| 安装时弹「服务未能启动，请确认有足够权限启动系统服务」（1920） | v2.0.0 首版 MSI 的缺陷：服务没有控制台时 `sys.stdout` 为 `None`，进程在连接 SCM 前就退出。已修复并替换安装包，重新下载最新 `DeltaAmmoDesk-Setup-2.0.0.msi` 即可 |
| MSI 安装失败/回滚 | 用 `msiexec /i ... /l*v install.log` 复现，看日志末尾；常见是 8765 被占、无管理员权限 |
| 静默安装后没看到 Key | 正常：弹窗只在交互安装出现；用 `DeltaAmmoDesk.exe --show-key` |
| 同版本重装提示已安装 | MSI 的 MajorUpgrade 只处理升级；先卸载旧版再装 |

---

## 6. 从 1.1.0 迁过来

- 单机：1.1.0 的 `install.bat` / `start.bat` 照旧能跑（默认 `127.0.0.1:8765`、自带页面），不用动。
- 想拆分：先装 v2.0.0 后端（服务），再把旧的 `data\` 目录整体拷到 `C:\Program Files\DeltaAmmoDesk\data`（**先停服务**），重启服务；浏览器端用 Docker 前端连它。
- 旧 cookie 会话不跨机器：拆分后走 API Key，不依赖浏览器 cookie。
