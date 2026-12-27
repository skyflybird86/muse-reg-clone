"""FastAPI 主应用。

接口与原站 /reg/api/* 保持同名同义，便于前端 1:1 替换；
新增 /api/auth/* 用于真实的 X 关注校验（服务端可读 follows 列表）。
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, settings
from .slots import EMAIL, PROCESSING, WAITING_OTP, pool
from .store import (
    bump,
    check_otp,
    counter,
    create_otp,
    get_session,
    mark_otp_sent,
    recent_registrations,
    save_registration,
    take_invite_code,
    upsert_session,
)
from .upstream import RelayUpstream, UpstreamError, get_upstream
from .utils import parse_tweet_id, valid_email

app = FastAPI(title="Muse 注册通道", docs_url=None, redoc_url=None, openapi_url=None)

STATIC_DIR = BASE_DIR / "static"


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg}, status_code=200)


def _ok(payload: dict[str, Any] | None = None) -> JSONResponse:
    data = {"ok": True}
    if payload:
        data.update(payload)
    return JSONResponse(data)


# ══════════════════════════════════════════════════════════════
# 页面
# ══════════════════════════════════════════════════════════════
@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico")
async def favicon() -> JSONResponse:
    return JSONResponse({}, status_code=204)


# ══════════════════════════════════════════════════════════════
# 状态 / 公告
# ══════════════════════════════════════════════════════════════
@app.get("/api/state")
async def api_state() -> JSONResponse:
    """通道状态。

    relay 模式下优先展示上游（原站）真实通道池 —— 与原站数据一致；
    上游不可用时回退到本站本地池。
    """
    up = get_upstream()
    if isinstance(up, RelayUpstream):
        try:
            remote = await up.fetch_state()
            if remote and remote.get("slots"):
                # 合并：上游总览 + 本站成功数
                local = pool.state()
                remote["success"] = max(remote.get("success") or 0, local.get("success") or 0)
                return JSONResponse(remote)
        except Exception:
            pass
    return JSONResponse(pool.state())


@app.get("/api/ping")
async def api_ping() -> JSONResponse:
    """轻量存活探针 —— 不触碰上游，毫秒级返回。

    给 Render / Fly 等平台的健康检查用。如果用 /api/health，
    每次探测都要连带请求上游，慢且可能拖垮探测。
    """
    return JSONResponse({"ok": True, "service": "muse-reg"})


@app.get("/api/health")
async def api_health() -> JSONResponse:
    """完整健康检查：本地状态 + 上游连通性。

    人工排查用（返回上游通道占用情况），不是给平台探测用的。
    """
    up = get_upstream()
    try:
        up_state = await up.health()
    except Exception as exc:
        up_state = {"ok": False, "error": str(exc)}
    return JSONResponse(
        {
            "ok": True,
            "site": settings.site_name,
            "handle": settings.x_display,
            "local": pool.state(),
            "upstream": up_state,
        }
    )


@app.get("/api/config")
async def api_config() -> JSONResponse:
    """前端启动时拉取站点配置（X 账号、要求帖子、分享文案）。"""
    from .xauth import x_enabled

    return JSONResponse(
        {
            "ok": True,
            "site_name": settings.site_name,
            "handle": settings.x_handle,
            "x_display": settings.x_display,
            "required_tweet_id": settings.required_tweet_id,
            "post_url": settings.share_quote_url,
            "share_texts": settings.share_texts,
            "x_oauth_enabled": x_enabled(),
        }
    )


@app.get("/api/notice")
async def api_notice() -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "text": settings.notice_text,
            "link": settings.notice_link,
            "link_text": settings.notice_link_text or settings.notice_link,
            "ad_left_text": settings.ad_left_text,
            "ad_left_link": settings.ad_left_link,
            "ad_right_text": settings.ad_right_text,
            "ad_right_link": settings.ad_right_link,
        }
    )


# ══════════════════════════════════════════════════════════════
# 关注门槛
# ══════════════════════════════════════════════════════════════
@app.post("/api/task/verify")
async def api_task_verify(request: Request) -> JSONResponse:
    """校验用户粘贴的帖子链接。

    服务端校验（不是只在前端比对）——原站这条完全在前端，属于可绕过的漏洞。
    """
    body = await request.json()
    token = str(body.get("token", ""))
    link = str(body.get("link", "")).strip()
    if not token:
        return _err("缺少 token")

    tweet_id = parse_tweet_id(link)
    if not tweet_id:
        return _err("链接格式不正确，请粘贴 X 帖子链接")

    if settings.required_tweet_id and tweet_id != settings.required_tweet_id:
        return _err("请粘贴指定帖子分享出来的链接")

    upsert_session(token, follow_state="link_ok", step="follow")
    return _ok({"tweet_id": tweet_id})


@app.post("/api/follow/start")
async def api_follow_start(request: Request) -> JSONResponse:
    """记录「用户点击了去关注」的时刻。

    与原站一致：软校验（点了链接 + 停留 N 秒即通过）。
    服务端只是记录状态，不做真实 X 关注判定。
    """
    body = await request.json()
    token = str(body.get("token", ""))
    if not token:
        return _err("缺少 token")
    upsert_session(token, follow_state="follow_opened")
    return _ok({"opened_at": asyncio.get_event_loop().time()})


@app.post("/api/follow/confirm")
async def api_follow_confirm(request: Request) -> JSONResponse:
    """确认已关注。

    与原站逻辑完全一致：
      1. 必须先点过「去关注」按钮
      2. 距离点击至少间隔 N 秒（默认 5 秒）
    """
    body = await request.json()
    token = str(body.get("token", ""))
    waited = float(body.get("waited", 0) or 0)
    if not token:
        return _err("缺少 token")

    sess = get_session(token)
    if not sess or sess.get("follow_state") != "follow_opened":
        return _err(f"请先点击「去关注 {settings.x_display}」，在 X 上关注后再回来")

    if waited < settings.follow_min_seconds:
        return _err(
            f"太快了：你 {max(1, int(waited))} 秒就回来了。"
            f"请先关注 {settings.x_display}，然后再回来这里"
        )
    upsert_session(token, follow_state="follow_ok", step="email")
    return _ok({"verified": "soft"})


# ══════════════════════════════════════════════════════════════
# 通道池
# ══════════════════════════════════════════════════════════════
@app.post("/api/slot/claim")
async def api_slot_claim(request: Request) -> JSONResponse:
    body = await request.json()
    token = str(body.get("token", ""))
    if not token:
        return _err("缺少 token")
    result = pool.claim(token)
    return JSONResponse(result)


@app.post("/api/cancel")
async def api_cancel(request: Request) -> JSONResponse:
    body = await request.json()
    token = str(body.get("token", ""))
    if token:
        pool.cancel(token)
        # relay 模式：同步释放原站占用的通道
        up = get_upstream()
        if isinstance(up, RelayUpstream):
            await up.cancel_slot(token)
    return _ok()


# ══════════════════════════════════════════════════════════════
# 注册主流程
# ══════════════════════════════════════════════════════════════
@app.post("/api/send")
async def api_send(request: Request) -> JSONResponse:
    body = await request.json()
    token = str(body.get("token", ""))
    email = str(body.get("email", "")).strip()

    if not token:
        return _err("缺少 token")
    sess = get_session(token)
    if not sess or sess.get("follow_state") != "follow_ok":
        return _err("请先完成关注验证再发送验证码")

    if not valid_email(email):
        return _err("请输入正确的邮箱地址")

    # 通道：没分配就分配一条
    claim = pool.claim(token)
    if not claim.get("ok"):
        return JSONResponse(claim)
    slot = claim.get("slot")

    # relay 模式：原站有独立的通道池，发码前必须先在原站占位，
    # 否则原站会因为「通道未分配」拒绝发码。
    # 若上游已满，上游会返回 queued，需要透传排队位次给前端。
    up = get_upstream()
    if isinstance(up, RelayUpstream):
        try:
            upstream_claim = await up.claim_slot(token)
        except UpstreamError as exc:
            pool.release(token)
            return _err(exc.message, exc.status_code)
        if not upstream_claim.get("ok"):
            pool.release(token)
            if upstream_claim.get("queued"):
                return JSONResponse(
                    {
                        "ok": False,
                        "queued": True,
                        "position": upstream_claim.get("position", 1),
                        "free": upstream_claim.get("free", 0),
                        "total": upstream_claim.get("total", pool.total),
                        "error": "上游通道已满，正在排队",
                    }
                )
            return _err(upstream_claim.get("error") or "上游通道分配失败")

    pool.set_status(token, PROCESSING, email)
    try:
        result = await up.send(email, token)
    except UpstreamError as exc:
        pool.set_status(token, EMAIL, email)
        return _err(exc.message, exc.status_code)

    if not result.get("ok"):
        pool.set_status(token, EMAIL, email)
        return _err(result.get("error") or "发送失败")

    # 上游返回 ok → 落库会话状态
    # 注意：验证码本体由上游掌握（真实模式是 Muse 发到用户邮箱），
    # 本地只记录「已发送」这一事实，不覆盖上游的真实验证码。
    # 仅在模拟模式（上游把验证码回传在 result 里）才写入本地用于自校验。
    upstream_code = str(result.get("code") or "")
    if upstream_code:
        create_otp(token, email, int(result.get("expires_in") or settings.otp_ttl_seconds),
                   code=upstream_code)
    else:
        mark_otp_sent(token, email, int(result.get("expires_in") or settings.otp_ttl_seconds))
    pool.set_status(token, WAITING_OTP, email)

    return _ok(
        {
            "message": result.get("message") or f"验证码已发送至 {email}",
            "slot": slot,
            "expires_in": int(result.get("expires_in") or settings.otp_ttl_seconds),
        }
    )


@app.post("/api/verify")
async def api_verify(request: Request) -> JSONResponse:
    body = await request.json()
    token = str(body.get("token", ""))
    code = str(body.get("code", "")).strip()
    if not token:
        return _err("缺少 token")
    if len(code) != 6 or not code.isdigit():
        return _err("请输入 6 位验证码")

    sess = get_session(token)
    if not sess or not sess.get("email"):
        return _err("任务不存在，请重新发送验证码")

    # 本地验证码先校验（仅当上游把验证码回传给了我们，即模拟/自建中转模式）
    local_otp = sess.get("otp")
    if local_otp:
        ok, msg = check_otp(token, code)
        if not ok:
            return _err(msg)

    email = sess["email"]
    up = get_upstream()
    try:
        result = await up.verify(email, code, token)
    except UpstreamError as exc:
        return _err(exc.message, exc.status_code)

    if not result.get("ok"):
        pool.set_status(token, EMAIL, email)
        return _err(result.get("error") or "验证失败")

    status = result.get("status") or "success"
    account_id = str(result.get("account_id") or "")
    invite = result.get("invite_result") or {}
    invite_code = str(invite.get("code") or result.get("invite_code") or "")
    message = str(result.get("message") or "")

    # 自动用邀请码激活（对应原站注册后自动兑换邀请码的动作）
    if status == "success" and settings.auto_redeem_invite and not invite_code:
        pooled = take_invite_code()
        if pooled:
            invite_code = pooled

    save_registration(email, status, account_id, invite_code, message)
    bump("registrations")
    if status == "success":
        pool.mark_success(token)
        pool.release(token)
    upsert_session(token, step="result", status=status)

    return _ok(
        {
            "status": status,
            "email": email,
            "account_id": account_id,
            "invite_result": {"code": invite_code} if invite_code else None,
            "message": message,
        }
    )


# ══════════════════════════════════════════════════════════════
# 等候区激活
# ══════════════════════════════════════════════════════════════
@app.post("/api/waitlist/send")
async def api_waitlist_send(request: Request) -> JSONResponse:
    body = await request.json()
    email = str(body.get("email", "")).strip()
    if not valid_email(email):
        return _err("请输入正确的邮箱地址")

    up = get_upstream()
    try:
        result = await up.waitlist_send(email)
    except UpstreamError as exc:
        return _err(exc.message, exc.status_code)

    if not result.get("ok"):
        return _err(result.get("error") or "发送失败")
    return _ok({"token": result.get("token", "")})


@app.post("/api/waitlist/verify")
async def api_waitlist_verify(request: Request) -> JSONResponse:
    body = await request.json()
    otp_token = str(body.get("token", ""))
    code = str(body.get("code", "")).strip()
    if not otp_token:
        return _err("请先发送验证码")
    if len(code) != 6 or not code.isdigit():
        return _err("请输入 6 位数字验证码")

    up = get_upstream()
    try:
        result = await up.waitlist_verify(otp_token, code)
    except UpstreamError as exc:
        return _err(exc.message, exc.status_code)

    if not result.get("ok"):
        return _err(result.get("error") or "激活失败")
    return _ok({"own_code": result.get("own_code", "")})


# ══════════════════════════════════════════════════════════════
# X OAuth（真实关注校验）
# ══════════════════════════════════════════════════════════════
@app.get("/api/auth/x/config")
async def api_x_config() -> JSONResponse:
    from .xauth import x_enabled

    return JSONResponse({"enabled": x_enabled(), "handle": settings.x_handle})


@app.get("/api/auth/x/start")
async def api_x_start(request: Request) -> Any:
    from .xauth import start_auth

    redirect_uri = os.getenv("X_REDIRECT_URI") or str(request.url_for("api_x_callback"))
    return await start_auth(redirect_uri, request.url.path)


@app.get("/api/auth/x/callback")
async def api_x_callback(request: Request) -> Any:
    from .xauth import finish_auth

    return await finish_auth(request)


# ══════════════════════════════════════════════════════════════
# 站长后台（简易）
# ══════════════════════════════════════════════════════════════
@app.get("/api/admin/stats")
async def api_admin_stats() -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "state": pool.state(),
            "registrations": counter("registrations"),
            "recent": recent_registrations(30),
        }
    )


@app.post("/api/admin/invite")
async def api_admin_invite(request: Request) -> JSONResponse:
    body = await request.json()
    code = str(body.get("code", "")).strip().upper()
    uses = int(body.get("uses", 0) or 0)
    note = str(body.get("note", ""))
    if not code:
        return _err("请填写邀请码")
    from .store import add_invite_code

    row = add_invite_code(code, uses, note=note)
    return _ok({"invite": row})


@app.get("/api/admin/invites")
async def api_admin_invites() -> JSONResponse:
    from .store import list_invite_codes

    return JSONResponse({"ok": True, "invites": list_invite_codes(active_only=False)})


@app.post("/api/invite/submit")
async def api_invite_submit(request: Request) -> JSONResponse:
    """用户回传自己新获得的邀请码 —— 接力链路的入口。"""
    body = await request.json()
    code = str(body.get("code", "")).strip().upper()
    if not code:
        return _err("请填写邀请码")
    from .store import add_invite_code

    # 回传的码默认可用 1 次；后续可在后台调整
    add_invite_code(code, 1, owner="user", note="用户回传")
    bump("invites_submitted")
    return _ok({"code": code})


# 静态资源（放在最后，避免覆盖 API 路由）
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
