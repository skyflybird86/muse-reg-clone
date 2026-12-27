#!/usr/bin/env bash
# Oracle Cloud Always Free 一键部署脚本（Ubuntu 22.04/24.04）
#
# 前提：已在 OCI 控制台创建好 VM.Standard.A1.Flex 实例（2 OCPU / 12GB），
#      并已配置好 SSH 密钥、防火墙放行 22/80/443。
#
# 用法：把本项目传到服务器后执行
#   bash deploy/oracle.sh

set -euo pipefail

APP_DIR=/opt/muse-reg-clone
REPO_URL="${REPO_URL:-}"

echo "==> 安装系统依赖"
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip nginx curl

if [ -z "$REPO_URL" ]; then
  echo "请先把项目传到 ${APP_DIR}，然后重跑本脚本"
  echo "  scp -r ./muse-reg-clone user@host:/opt/"
  exit 1
fi

echo "==> 拉取代码"
mkdir -p "$APP_DIR"
cd "$APP_DIR"
git clone "$REPO_URL" . 2>/dev/null || echo "（跳过 clone，假设代码已就位）"

echo "==> 创建虚拟环境"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> 写入环境配置"
if [ ! -f .env ]; then
  cat > .env <<'EOF'
UPSTREAM_MODE=relay
RELAY_BASE=https://muse.youbangai.cv/reg
X_HANDLE=panguncleTAI
X_DISPLAY=@panguncleTAI
SITE_NAME=Muse 注册
DB_PATH=/opt/muse-reg-clone/data/muse.db
EOF
  echo "已生成 .env，请按需修改后 systemctl restart muse"
fi
mkdir -p data

echo "==> 安装 systemd 服务"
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
User=root

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now muse
sleep 3
systemctl --no-pager status muse || true

echo "==> 配置 nginx"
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

echo "==> 配置 SSL（Let's Encrypt）"
apt-get install -y -qq certbot python3-certbot-nginx
certbot --nginx -d "${DOMAIN:-your-domain.com}" --redirect --agree-tos -m "${EMAIL:-you@example.com}" || \
  echo "SSL 配置跳过（请手动配置，或先用 HTTP 访问）"

echo "==> 防闲置回收：每 10 分钟打一次保活"
cat > /etc/cron.d/muse-keepalive <<EOF
*/10 * * * * curl -sf http://127.0.0.1:8000/api/health > /dev/null 2>&1
EOF
chmod 644 /etc/cron.d/muse-keepalive

echo ""
echo "==> 完成。访问 http://$(curl -s ifconfig.me 2>/dev/null || echo '<服务器IP>')"
