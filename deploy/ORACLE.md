# Oracle Cloud Always Free 部署手册

永久免费、无到期、无休眠、200GB 持久盘 —— 这个应用最省心的长期方案。

---

## 先看清楚：Oracle 免费额度

| 资源 | 额度 | 够不够 |
|---|---|---|
| **Ampere A1 (ARM)** | 2 OCPU + 12 GB 内存，1500 OCPU 小时/月 | 绰绰有余（这应用吃不到 1 核）|
| **AMD Micro** | 2 台 × 1/8 OCPU + 1 GB | 太小，只够跑 nginx |
| 块存储 | 200 GB 总量 | SQLite 数据几十 MB，占用极小 |
| 出站流量 | 10 TB/月 | 本应用流量极小 |

选 **A1 ARM**，不要选 AMD Micro（1GB 内存跑 FastAPI + SQLite 会 OOM）。

---

## 第 1 步：注册 Oracle 账号

1. 打开 <https://www.oracle.com/cloud/free/>
2. 填邮箱、国家（中国大陆可注册）
3. **必须绑信用卡或借记卡** —— 只做 $1–3 的临时授权，3–5 天内退还，**不会真扣钱**
   - 需要支持在线交易的 Visa / Mastercard
   - 不支持：仅 PIN 码的借记卡、虚拟卡、预付卡
   - 选「主区域 (Home Region)」时，**选你有把握的区域**（见下方建议）
4. 完成手机号验证，账号创建成功

> ⚠️ **一人一个账号**，开多个会被判定滥用并全部停权。

---

## 第 2 步：选区域（重要）

因为 A1 容量紧张，**区域选得好不好直接决定你能不能开出来**。

| 区域 | 容量情况 | 延迟（大陆） | 建议 |
|---|---|---|---|
| `ap-tokyo-1` 东京 | 相对充足 | ~70ms | ✅ 首选 |
| `ap-singapore-1` 新加坡 | 一般 | ~50ms | 备选 |
| `ap-mumbai-1` 孟买 | 紧张 | ~100ms | 兜底 |
| `us-ashburn-1` | 相对充足 | ~200ms | 也能用 |

**关于 Muse**：Muse 已开放 50 国 + 中国香港（日本、新加坡、美国都在名单内），
**中国大陆不在名单**。

但这不影响咱们 —— 因为默认是 `relay` 模式，**真正调用 Muse 注册的是原站的上游节点**，
咱们的服务器只负责界面和转发。IP 在哪都行。

> 只有将来你自建中转（`UPSTREAM_MODE=http`，自己用浏览器自动化跑 Muse 注册）
> 时，服务器才必须放在 Muse 支持区。

---

## 第 3 步：开一台 A1 实例

控制台 → Compute → Instances → Create instance

```
Shape:        VM.Standard.A1.Flex
OCPU:         2
Memory:       12 GB
Boot volume:  Ubuntu 22.04 (或 24.04)，默认 47GB 够用
Networking:   选默认 VCN → public subnet → 勾选 Assign a public IPv4 address
SSH keys:     上传你的公钥（没有就在本地 ssh-keygen -t rsa 生成）
```

### ⚠️ 抢不到实例怎么办（最常见的坑）

A1 常年缺货，报 `Out of host capacity` 是常态。**别放弃，换个姿势重试**：

```bash
# 在本地装 OCI CLI
brew install oci-cli          # macOS
mkdir -p ~/.oci && chmod 700 ~/.oci
oci setup config              # 填 tenancy / user / key / fingerprint / region
```

然后循环重试（**非高峰时段 UTC 凌晨 3-6 点成功率最高**）：

```bash
#!/bin/bash
# retry-a1.sh —— 自动重试创建 A1 实例
while true; do
  echo "=== $(date) 尝试创建 ==="
  oci compute instance launch \
    --availability-domain "$(oci compute availability-domain list --compartment-id "$(oci os ns get --query 'data' --raw-output)" --query 'data[0].name' --raw-output)" \
    --compartment-id "$(oci os ns get --query 'data' --raw-output)" \
    --shape "VM.Standard.A1.Flex" \
    --shape-config '{"ocpus":2,"memoryInGBs":12}' \
    --source-details '{"sourceType":"image","sourceId":"ocid1.image.oc1..latest.Ubuntu2204_Arm"}' \
    --display-name muse-reg 2>&1 | tee /tmp/a1.log
  if grep -q '"lifecycle-state": "RUNNING"' /tmp/a1.log; then
    echo "✅ 创建成功！"; break
  fi
  echo "--- 容量不足，90 秒后重试 ---"
  sleep 90
done
```

**其他技巧：**
- 换 availability domain（每个 region 有 3 个 AD）
- 换区域重新注册账号（换 Home Region 需要重新注册）
- 凌晨时段批量重试
- 社区有现成的开源重试脚本，搜 "OCI A1 auto create"

---

## 第 4 步：放行端口

OCI 控制台 → Networking → VCN → Security List 或 Subnet → Add Ingress Rules：

| 方向 | 源 | 协议/端口 | 用途 |
|---|---|---|---|
| Ingress | `0.0.0.0/0` | TCP 22 | SSH |
| Ingress | `0.0.0.0/0` | TCP 80 | HTTP |
| Ingress | `0.0.0.0/0` | TCP 443 | HTTPS |

---

## 第 5 步：上传并部署

```bash
# 本地
scp -r ./muse-reg-clone ubuntu@<服务器IP>:/opt/

# 服务器上
ssh ubuntu@<服务器IP>
cd /opt/muse-reg-clone
bash deploy/oracle.sh
```

`deploy/oracle.sh` 会自动做完：装依赖 → 建 venv → 写 `.env` → 装 systemd → 配 nginx → 申请 SSL → 配保活 cron。

### 手动核对 `.env`

```bash
cat /opt/muse-reg-clone/.env
```

关键项：

```ini
UPSTREAM_MODE=relay
RELAY_BASE=https://muse.youbangai.cv/reg
X_HANDLE=panguncleTAI          # ← 你的 X 账号
X_DISPLAY=@panguncleTAI
DB_PATH=/opt/muse-reg-clone/data/muse.db
```

改完 `systemctl restart muse`。

---

## 第 6 步：自检

```bash
bash /opt/muse-reg-clone/deploy/check.sh
```

7 项全绿才算部署成功。特别注意这两个：

- **第 6 项 防闲置回收** —— 必须是 ✅
- **第 7 项 公网访问** —— 确认外网能打开

---

## 第 7 步：绑域名 + HTTPS

**免费域名方案：**

| 方案 | 说明 |
|---|---|
| Cloudflare Registrar | 域名按成本价（.com 约 $10/年），无 markup |
| `eu.org` | 完全免费，但审核要几周 |
| DuckDNS / No-IP | 免费二级域名（duckdns.org），5 分钟搞定 |

**Cloudflare 代理：**
1. 域名 DNS 托管到 Cloudflare
2. A 记录 `muse.你的域名` → 服务器 IP
3. SSL/TLS 模式设 **Full (strict)**
4. 服务器上跑 certbot：
   ```bash
   certbot --nginx -d muse.你的域名 --redirect
   ```

**Cloudflare Tunnel（不想暴露 IP 时用）：**
```bash
# 服务器上
curl -fsSL https://pkg.cloudflare.com/cloudflared/install.sh | sudo bash
cloudflared tunnel login
cloudflared tunnel create muse
cloudflared tunnel route dns muse muse.你的域名
cloudflared tunnel run --url http://localhost:8000
```
好处：不用开放 80/443、不暴露源站 IP、Cloudflare 自动给 HTTPS。

---

## 防闲置回收（必读）

Oracle 会回收**连续 7 天**满足以下全部条件的实例：
- CPU 利用率 P95 < 20%
- 网络利用率 < 20%

咱们这种低流量应用**刚好踩中红线**。保活 cron 已由部署脚本配好：

```
*/10 * * * * curl -sf http://127.0.0.1:8000/api/health > /dev/null
```

**手动确认它真的在跑：**
```bash
cat /etc/cron.d/muse-keepalive
# 看 cron 是否在跑
systemctl status cron
```

如果实例还是被回收了，加强保活（模拟真实用户行为）：
```bash
cat > /etc/cron.d/muse-keepalive <<'EOF'
*/10 * * * * curl -sf http://127.0.0.1:8000/api/health > /dev/null
*/7 * * * * curl -sf http://127.0.0.1:8000/ -o /dev/null
*/13 * * * * for i in $(seq 1 20); do curl -sf http://127.0.0.1:8000/api/state -o /dev/null; sleep 2; done
EOF
```

---

## 日常运维

```bash
# 看日志
journalctl -u muse -f

# 重启
systemctl restart muse

# 改配置后
vim /opt/muse-reg-clone/.env && systemctl restart muse

# 备份数据库
sqlite3 /opt/muse-reg-clone/data/muse.db ".backup /root/muse-backup.db"

# 看统计
curl -s http://127.0.0.1:8000/api/admin/stats | python3 -m json.tool
```

---

## 备选方案对比

| 平台 | 费用 | 休眠 | 持久盘 | 适合场景 |
|---|---|---|---|---|
| **Oracle A1** | 永久免费 | ❌ 不休眠 | ✅ 200GB | ✅ **长期跑，首选** |
| Fly.io | ~$2.19/月 | 会 suspend | 需挂卷 | 想按秒计费 |
| Render Free | 免费 | 15 分钟休眠 | 免费版无 | 演示够了 |
| Railway | $5 一次性额度 | 会睡 | 有 | 短期试用 |
| Google Cloud Run | 免费额度内 | 按需唤醒 | 需另配 | serverless |

**结论：Oracle Always Free 是唯一「免费 + 不休眠 + 有持久盘」三者兼得的方案。**
本应用需要 SQLite 持久化 + 长期在线，正好卡在 Render/Railway 的短板上。

---

## 常见问题

**Q: 抢不到 A1 怎么办？**
换区域重注册、换 AD、非高峰时段重试、找社区重试脚本。实在不行退回 Fly.io（$2.19/月，不算贵）。

**Q: 实例被回收了数据会丢吗？**
A1 的 200GB 块存储是独立资源，**实例回收不删盘**。重新用同一个块存储开实例就能恢复数据。

**Q: 国内访问慢吗？**
东京约 70ms、新加坡约 50ms，网页访问完全够用。relay 模式下真正的 Muse 注册请求是服务器 → 原站 → Muse，不走你这条链路。

**Q: 能蹭原站的通道池吗？**
relay 模式就是这么干的 —— 通道状态、注册能力全部来自原站。缺点是受原站容量限制（实测经常满，会排队）。
想彻底摆脱这个限制，就得自建中转（`UPSTREAM_MODE=http`），服务器放 Muse 支持区 + 浏览器自动化。

**Q: 需要备案吗？**
服务器在境外，不涉及中国大陆 ICP 备案。
