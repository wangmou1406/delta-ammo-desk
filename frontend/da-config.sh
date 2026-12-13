#!/bin/sh
# 把容器环境变量写成前端运行时配置（nginx entrypoint 自动执行 /docker-entrypoint.d/*.sh）。
# BACKEND_URL / API_KEY 留空也没关系：页面第一次打开会弹「连接后端」手填。
set -eu

json_escape() {
    printf "%s" "$1" | sed -e "s/\\\\/\\\\\\\\/g" -e "s/\"/\\\"/g"
}

BACKEND_JSON=$(json_escape "${BACKEND_URL:-}")
KEY_JSON=$(json_escape "${API_KEY:-}")

cat > /usr/share/nginx/html/config.js <<EOF
window.__DA_CONFIG__ = {
  mode: "remote",
  backend: "${BACKEND_JSON}",
  api_key: "${KEY_JSON}"
};
EOF

echo "[da] config.js -> backend=${BACKEND_URL:-<empty>} key=${API_KEY:+set}"
