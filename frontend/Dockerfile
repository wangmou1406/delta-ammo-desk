# 前端镜像：nginx 只托管静态页，浏览器直接连另一台机器的后端（API Key 鉴权）。
# 构建（在仓库根目录执行，context 必须是根，因为要拷 static/）：
#   docker build -f frontend/Dockerfile -t delta-ammo-desk-web:2.0.0 .
FROM nginx:1.27-alpine

LABEL org.opencontainers.image.title="Delta Ammo Desk Web" \
      org.opencontainers.image.version="2.0.0"

# 运行时把环境变量写成 /config.js；nginx 配置与页面单独放
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY frontend/da-config.sh /docker-entrypoint.d/40-da-config.sh
RUN chmod +x /docker-entrypoint.d/40-da-config.sh

# 前端静态资源（页面在仓库根的 static/，与后端同源开发时也能用）
COPY static/ /usr/share/nginx/html/static/
COPY static/index.html /usr/share/nginx/html/index.html
COPY static/login.html /usr/share/nginx/html/login.html

# 默认留空：页面第一次打开会弹「连接后端」让你填；也可以部署时直接给值
ENV BACKEND_URL="" \
    API_KEY=""

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/healthz || exit 1
