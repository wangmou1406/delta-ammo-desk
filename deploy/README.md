# 前端 Docker 部署（3 步）

1. 准备环境变量：

   ```bash
   cp deploy/.env.example deploy/.env
   # 编辑 deploy/.env：BACKEND_URL 填后端机器 IP:8765，API_KEY 填后端显示的 Key
   ```

2. 启动：

   ```bash
   docker login ghcr.io     # 包目前 private，需要 GitHub 账号
   docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d
   ```

3. 打开 `http://<跑 Docker 那台机器的 IP>:8080`。

## 说明

- 不填环境变量也能用：页面首次打开会弹「连接后端」，手填地址 + Key 后存在浏览器里。
- 镜像：`ghcr.io/wangmou1406/delta-ammo-desk-web:2.0.0`（想免登录拉取，需把 GHCR 包可见性改成 Public）。
- 后端安装包：GitHub Release `v2.0.0` 里的 `DeltaAmmoDesk-Setup-2.0.0.msi`。
- 完整两机部署步骤见仓库根目录 `DEPLOY.md`。
