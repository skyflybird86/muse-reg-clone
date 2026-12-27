#!/usr/bin/env bash
# Oracle Always Free 服务器自检
# 检查：服务状态、端口监听、健康接口、上游连通性、SQLite 持久化、防闲置回收
set -uo pipefail

PORT="${PORT:-8000}"
APP_DIR="${APP_DIR:-/opt/muse-reg-clone}"
OK=0; WARN=0; ERR=0

c_ok()   { echo "  ✅ $1"; OK=$((OK+1)); }
c_warn() { echo "  ⚠️  $1"; WARN=$((WARN+1)); }
c_err()  { echo "  ❌ $1"; ERR=$((ERR+1)); }

echo "════════ 部署自检 ════════"

# 1. systemd 服务
echo "[1/7] 服务状态"
if systemctl is-active --quiet muse 2>/dev/null; then
  c_ok "muse 服务运行中"
else
  c_err "muse 服务未运行 → systemctl status muse / journalctl -u muse -n 50"
fi

# 2. 端口监听
echo "[2/7] 端口监听"
if ss -ltnp 2>/dev/null | grep -q ":${PORT}"; then
  c_ok "端口 ${PORT} 已监听"
else
  c_err "端口 ${PORT} 未监听"
fi

# 3. 本地健康检查
echo "[3/7] 本地健康接口"
if H=$(curl -sf --max-time 10 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null); then
  c_ok "健康接口返回正常"
  echo "$H" | python3 -c "
import json,sys
d=json.load(sys.stdin)
u=d.get('upstream',{})
print(f\"      站点: {d.get('site')}  |  账号: {d.get('handle')}\")
print(f\"      上游: {u.get('mode')} @ {u.get('base','')} → {'连通' if u.get('ok') else '不通'}\")
print(f\"      上游通道: {u.get('upstream_free','?')}/{u.get('upstream_total','?')} 空闲, 累计成功 {u.get('upstream_success','?')}\")
" 2>/dev/null || echo "$H" | head -c 200
else
  c_err "健康接口无响应 → curl -v http://127.0.0.1:${PORT}/api/health"
fi

# 4. 上游连通
echo "[4/7] 上游可达性"
if curl -sf --max-time 15 "https://muse.youbangai.cv/reg/api/state" >/dev/null 2>&1; then
  c_ok "原站上游可达"
else
  c_warn "原站上游不可达（检查服务器出网 / DNS / 是否被墙）"
fi

# 5. SQLite 持久化
echo "[5/7] 数据持久化"
DB="${DB_PATH:-${APP_DIR}/data/muse.db}"
if [ -f "$DB" ]; then
  SZ=$(du -h "$DB" | cut -f1)
  c_ok "数据库存在 ${DB} (${SZ})"
  # 写入测试
  if python3 -c "
import sqlite3,sys
c=sqlite3.connect('$DB')
c.execute('CREATE TABLE IF NOT EXISTS _probe(x int)')
c.execute('INSERT INTO _probe VALUES (1)')
c.commit()
c.execute('DELETE FROM _probe')
c.commit()
c.close()
" 2>/dev/null; then
    c_ok "数据库可读写"
  else
    c_err "数据库不可写 → 检查权限与挂载"
  fi
else
  c_warn "数据库尚未创建（首次访问后生成）"
fi

# 6. 防闲置回收
echo "[6/7] 防闲置回收"
if [ -f /etc/cron.d/muse-keepalive ]; then
  if crontab -l 2>/dev/null | grep -q keepalive || [ -s /etc/cron.d/muse-keepalive ]; then
    c_ok "保活 cron 已配置"
  else
    c_warn "保活 cron 文件存在但可能未生效"
  fi
else
  c_err "未配置保活 cron → Oracle 会在连续 7 天低负载时回收实例"
  echo "      修复：echo '*/10 * * * * curl -sf http://127.0.0.1:${PORT}/api/health >/dev/null' | tee /etc/cron.d/muse-keepalive"
fi

# 7. 外网访问
echo "[7/7] 公网访问"
IP=$(curl -s --max-time 8 ifconfig.me 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')
if [ -n "$IP" ] && curl -sf --max-time 12 "http://${IP}:${PORT}/api/health" >/dev/null 2>&1; then
  c_ok "公网直连 ${IP}:${PORT} 可访问"
elif [ -n "$IP" ] && curl -sf --max-time 12 "http://${IP}/api/health" >/dev/null 2>&1; then
  c_ok "公网经 nginx 访问 http://${IP} 正常"
else
  c_warn "公网访问未验证（可能只监听 127.0.0.1，检查 nginx 配置与安全组 80/443 放行）"
fi

echo ""
echo "════════ 结果：${OK} 通过 / ${WARN} 警告 / ${ERR} 错误 ════════"
[ "$ERR" -eq 0 ] && echo "状态：可以对外提供服务" || echo "状态：存在错误，先修掉红色项"
