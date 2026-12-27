# Muse 注册通道

复刻 `muse.youbangai.cv/reg` 的功能，服务端对接原站同一套上游，
**关注目标换成你自己的 X 账号（默认 `@panguncleTAI`）**。

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/skyflybird86/muse-reg-clone)

---

## 一键上线（Render，10 分钟）

1. 点上面 **Deploy to Render** 按钮
   （或 Render Dashboard → New → Blueprint → 选 `skyflybird86/muse-reg-clone` → Apply）
2. Render 自动读仓库里的 `render.yaml`，**不用填任何字段**
3. 完成，拿到 `https://muse-reg-xxxx.onrender.com`

### 上线后要改的

| 要改什么 | 在哪改 |
|---|---|
| 关注账号 | Environment → `X_HANDLE` / `X_DISPLAY` → Save（自动重新部署）|
| 上游模式 | Environment → `UPSTREAM_MODE`（`relay` / `browser` / `http`）|
| 公告 / 广告位 | Environment → `NOTICE_TEXT` / `AD_LEFT_TEXT` 等 |
| 自己的域名 | Settings → Custom Domains |

改完 Environment 保存即自动重新部署，**不需要重新构建**。

### 免费版的两个限制

| 限制 | 影响 | 应对 |
|---|---|---|
| 15 分钟无访问会休眠，首个请求冷启动约 1 分钟 | 用户第一次打开会等一下 | 正常，注册流程本来就要填邮箱，冷启动时间正好被覆盖 |
| 磁盘临时，重启后 SQLite 清空 | 注册记录 / 邀请码池丢失 | 核心功能不受影响（会话是临时的，用户重走一遍即可）；要持久化见下方 Oracle |

> 想彻底摆脱这两个限制 → 用 Oracle Cloud（永久免费、不休眠、200GB 持久盘），
> 见 [`deploy/ORACLE.md`](deploy/ORACLE.md)。

### 部署完自检

```bash
curl https://muse-reg-xxxx.onrender.com/api/health
```

看到 `"upstream": {"ok": true, ...}` 就说明上游通了。

---

## 快速开始

```bash
cd muse-reg-clone
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env          # 按需修改 X_HANDLE 等
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend
```

打开 http://127.0.0.1:8000

改账号只需改环境变量：

```bash
X_HANDLE=你的账号 X_DISPLAY=@你的账号 .venv/bin/python -m uvicorn app.main:app --app-dir backend
```

---

## 部署到服务器

**推荐：Oracle Cloud Always Free** —— 永久免费、不休眠、200GB 持久盘
（SQLite 需要持久盘，这是硬需求）。

📖 **完整步骤见 [`deploy/ORACLE.md`](deploy/ORACLE.md)**，含抢不到 A1 容量时的应对。

速览：

```bash
# 1. 注册 Oracle 账号（需绑卡，只做 $1-3 临时授权，不真扣费）
#    https://www.oracle.com/cloud/free/
# 2. 控制台开实例：VM.Standard.A1.Flex / 2 OCPU / 12GB / Ubuntu / 分配公网 IP
# 3. 安全组放行 22 / 80 / 443
# 4. 传代码并部署
scp -r ./muse-reg-clone ubuntu@<IP>:/opt/
ssh ubuntu@<IP> && cd /opt/muse-reg-clone && bash deploy/oracle.sh

# 5. 自检（7 项）
bash deploy/check.sh
```

**其他选择：**

| 平台 | 成本 | 说明 |
|---|---|---|
| **Oracle A1** | 永久免费 | ✅ 唯一「免费+不休眠+持久盘」三者兼得 |
| Fly.io | ~$2.19/月 | `fly.toml` 已备好，需 `fly volumes create muse_data` |
| Render | 免费 | `render.yaml` 已备好，但免费版会休眠且无持久盘 |
| Hetzner/Vultr 等 | ~€3.79/月 | `deploy/vps.sh` 一键脚本，最省心 |

Docker 通用路径：

```bash
docker build -t muse-reg .
docker run -d -p 8000:8000 -v $(pwd)/data:/app/data \
  -e UPSTREAM_MODE=relay -e X_HANDLE=panguncleTAI muse-reg
```

---

## 与原站的对应关系

| 原站 | 本站 | 说明 |
|---|---|---|
| `/reg/` 页面 | `/` | 三步流程 UI，布局与交互一致 |
| `@chenpuqi1` 关注门槛 | `@panguncleTAI` | **唯一需要改的地方** |
| `api/slot/claim` | `api/slot/claim` | 50 条通道池，占用 120 秒 |
| `api/send` / `api/verify` | 同名 | 发码 / 验码，走上游 |
| `api/waitlist/send` / `verify` | 同名 | 等候区激活 |
| `api/state` | `api/state` | 通道状态（relay 模式透传上游真实数据）|
| `api/notice` | `api/notice` | 公告条 + 左右广告位 |
| 分享喜悦按钮 | 同名 | 12 条随机文案 + 引用你的帖子 |
| 提交邀请码 | `api/invite/submit` | 用户回传邀请码进池子 |

**上游服务**（发码、验码、注册激活、等候区激活）默认 `relay` 模式，
直接复用原站后端 —— 即「服务也用它的一样」。原站通道满时自动排队，
排队位次会透传到前端提示里。

---

## 上游模式

| 模式 | 用途 | 配置 |
|---|---|---|
| `relay`（默认）| 复用原站后端 | `RELAY_BASE=https://muse.youbangai.cv/reg` |
| `browser` | 自建浏览器通道，能力自控 | `UPSTREAM_MODE=browser`，需 `pip install playwright` |
| `http` | 对接自建中转（自控 IP 池 / 打码）| `UPSTREAM_PROXY=https://your-proxy` |
| `sim` | 本地联调，验证码固定 `000000` | `UPSTREAM_MODE=sim` |

### relay vs browser：怎么选

| | relay | browser |
|---|---|---|
| 注册能力来自 | 原站（muse.youbangai.cv） | 自己的服务器 |
| 容量限制 | 受原站 50 条通道限制，常满 | 自控，可横向扩 |
| 部署要求 | 无 | 需 Chrome + playwright |
| 维护成本 | 低（原站挂了才受影响） | 中（浏览器通道要自己养）|
| 适合 | 快速上线、省心 | 想要完全自主、不受制于人 |

**建议**：先用 relay 上线跑通，要规模化或不想依赖原站时切 browser。

### Muse 注册接口（逆向结论，2026-12-27 实测）

Muse 注册走三个 JSON POST 接口：

```
POST /api/auth/native/restart      {}
    → 201 { csrf_token, flow_state, ... }

POST /api/auth/native/send-otp     { contact_point: "<邮箱>", region: "CN" }
    → 201 { registration_state: "otp_sent", ... }

POST /api/auth/native/confirm-otp  { otp_code: "<6位码>", remember_device: true,
                                     supports_muse_link_transparency: true,
                                     security_key_related_origins: true }
```

**但纯 HTTP 客户端一律 403 Forbidden。** 实测排除了两个常见猜测：
- ❌ 缺 CSRF header —— 不是，浏览器发 send-otp 时只有 `referer` + `content-type`
- ❌ 缺 cookie —— 不是，把浏览器完整 cookie（35 个）喂给 httpx 仍 403

真正原因是 **Meta 的 TLS/JA3 指纹 + JS 挑战校验**。必须真实浏览器。

> 这正是原站要维护 50 条「通道」的原因 —— 每条通道 = 一条独立浏览器会话
> （独立 cookie / 设备指纹 / IP）。

所以 `browser` 模式用 Playwright 驱动系统 Chrome 走真实 UI 流程，
`direct` 模式（纯 HTTP）保留在代码里作为参考实现，但**当前不可用**。

### 自建中转的接口契约

`http` 模式下上游需暴露四个 JSON 接口（语义与原站一致）：

```
POST /api/send              {"email","token"}  → {"ok":true,"message":"...","expires_in":300}
POST /api/verify            {"email","code","token"} → {"ok":true,"status":"success","account_id":"...","invite_result":{"code":"..."}}
POST /api/waitlist/send     {"email"}          → {"ok":true,"token":"..."}
POST /api/waitlist/verify   {"token","code"}   → {"ok":true,"own_code":"..."}
```

`status` 取值：`success` / `waitlist` / `card` / `incomplete`。

---

## 目录结构

```
muse-reg-clone/
├── backend/
│   ├── app/
│   │   ├── config.py     # 全局配置（环境变量覆盖）
│   │   ├── main.py       # FastAPI 主应用，所有接口
│   │   ├── slots.py      # 通道池（claim/cancel/排队）
│   │   ├── store.py      # SQLite：会话/验证码/邀请码/注册记录
│   │   ├── upstream.py   # 上游适配层（relay / http / sim）
│   │   ├── xauth.py      # X OAuth（可选的强校验）
│   │   └── utils.py      # 工具函数
│   └── static/
│       ├── index.html    # 页面
│       ├── style.css     # 样式
│       └── app.js        # 前端逻辑
├── data/muse.db          # SQLite 数据文件（自动创建）
└── .env.example
```

---

## 接口一览

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/` | 主页面 |
| GET | `/api/config` | 站点配置（X 账号、分享文案）|
| GET | `/api/state` | 通道状态 |
| GET | `/api/health` | 健康检查（含上游连通性）|
| GET | `/api/notice` | 公告 + 广告位 |
| POST | `/api/task/verify` | 校验帖子链接 |
| POST | `/api/follow/start` | 记录点击关注 |
| POST | `/api/follow/confirm` | 确认关注（软校验）|
| POST | `/api/slot/claim` | 占用通道 |
| POST | `/api/cancel` | 释放通道 |
| POST | `/api/send` | 发送验证码 |
| POST | `/api/verify` | 提交验证码并注册 |
| POST | `/api/waitlist/send` | 等候区发码 |
| POST | `/api/waitlist/verify` | 等候区激活 |
| POST | `/api/invite/submit` | 用户回传邀请码 |
| GET | `/api/admin/stats` | 后台统计 |
| GET/POST | `/api/admin/invite(s)` | 邀请码池管理 |

---

## 关于「关注验证」

原站的关注校验**只在前端**：点了「去关注」按钮、过了 5 秒就放行，
没有服务端核对。本站默认沿用同一逻辑（`FOLLOW_MIN_SECONDS=5`），
行为与原站完全一致。

如果你想要**真的核对**是否关注了，配置 X 应用即可自动升级为强校验
（服务端读 X 的 follows 列表）：

```bash
X_CLIENT_ID=xxx
X_CLIENT_SECRET=xxx
X_REDIRECT_URI=https://your-domain/api/auth/x/callback
```

配好后用户点「去关注」会弹出 OAuth 授权窗口，
授权后服务端核对关注列表，没关注就拒绝放行。

---

## 部署（Linux + nginx）

```bash
# systemd
sudo tee /etc/systemd/system/muse.service > /dev/null <<'EOF'
[Unit]
Description=Muse Register
After=network.target

[Service]
WorkingDirectory=/opt/muse-reg-clone
Environment="UPSTREAM_MODE=relay"
Environment="X_HANDLE=panguncleTAI"
ExecStart=/opt/muse-reg-clone/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend
Restart=always

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable --now muse
```

nginx：

```nginx
server {
    listen 443 ssl http2;
    server_name your-domain;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

---

## 数据与隐私

- 邮箱在数据库中以脱敏形式存储（`f***l@gmail.com`），但 `email` 字段保留明文供发码使用
- 验证码只在会话存活期内有效（默认 5 分钟）
- 关注门槛、通道占用状态都存在 SQLite，服务重启不丢
- 管理员接口 `/api/admin/*` 目前**没有鉴权**，公网部署前请自行加一层 Basic Auth 或 IP 白名单

---

## 已知限制

1. **上游容量**：relay 模式受原站通道池限制，满时会排队（实测原站 50 条通道经常满）
2. **原站可用性**：relay 依赖 `muse.youbangai.cv/reg` 持续在线，上游挂了本站发码也会失败
3. **软校验可绕过**：与原站一致，关注校验只是流程约束不是安全边界

---

## 免责

本项目为技术学习与个人使用性质。请遵守 Muse (Meta)、X (Twitter) 的服务条款，
不要用于批量注册、账号交易或任何违反平台规则的行为。
