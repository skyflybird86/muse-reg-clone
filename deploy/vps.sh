#!/usr/bin/env bash
# 备选部署：Hetzner / Vultr / DigitalOcean 等按量付费 VPS
# 成本约 €3.79/月（Hetzner CX22，是最便宜的口碑之选）
#
# 用法：ssh 到服务器后执行
#   bash deploy/vps.sh

set -euo pipefail

APP_DIR=/opt/muse-reg-clone

echo "==> 安装系统依赖"
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq && apt-get install -y -qq python3-venv python3-pip nginx curl
  OPENSSL_BIN=$(command -v openssl)
else
  dnf install -y -qq python3 python3-pip nginx curl || yum install -y -qq python3 python3-pip nginx curl
  OPENSSL_BIN=$(command -v openssl)
fi

echo "==> 创建应用目录与虚拟环境"
mkdir -p "$APP_DIR"
cd "$APP_DIR"
# 代码需提前上传到 /opt/muse-reg-clone
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> 环境配置"
if [ ! -f .env ]; then
  cat > .env <<EOF
UPSTREAM_MODE=relay
RELAY_BASE=https://muse.youbangai.cv/reg
X_HANDLE=panguncleTAI
X_DISPLAY=@panguncleTAI
SITE_NAME=Muse 注册
DB_PATH=${APP_DIR}/data/muse.db
EOF
  echo "已生成 .env"
fi
mkdir -p data

echo "==> systemd 服务"
cat > /etc/systemd/system/muse.service <<EOF
[Unit]
Description=Muse Register
After=network.target

[Service]
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now muse

echo "==> nginx"
cat > /etc/nginx/sites-available/muse <<'EOF'
server {
    listen 80;
    server_name _;
    client_max_body_size 2m;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
EOF
ln -sf /etc/nginx/sites-available/muse /etc/nginx/sites-enabled/muse
nginx -t && systemctl reload nginx

echo "==> 自检"
bash "$APP_DIR/deploy/check.sh" || true

echo ""
echo "==> 完成。公网地址：http://$(curl -s ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')"
