"""X (Twitter) OAuth 2.0 集成 —— 真实关注校验。

为什么需要这一层：
原站 /reg/ 的「关注验证」只在前端做了 5 秒计时，没有服务端校验，
任何人改一下 localStorage 就能绕过。这个模块用 X OAuth 拿到用户的
follows 列表，在服务端判定是否真的关注了目标账号。

配置（环境变量）：
    X_CLIENT_ID      X 应用 Consumer Key
    X_CLIENT_SECRET  X 应用 Consumer Secret
    X_REDIRECT_URI   回调地址，需在 X 应用后台登记

未配置时 x_enabled() 返回 False，系统自动回退到弱校验模式。
"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from typing import Optional

import httpx
from fastapi.responses import JSONResponse, RedirectResponse

from .config import settings

AUTH_URL = "https://twitter.com/i/oauth2/authorize"
TOKEN_URL = "https://api.twitter.com/2/oauth2/token"
USERS_URL = "https://api.twitter.com/2/users/me"
FOLLOWS_URL = "https://api.twitter.com/2/users/{user_id}/following"

# 内存态：state → (client_token, code_verifier)
_pending: dict[str, tuple[str, str]] = {}
# 内存态：x_user_id → {follows: [handle...], at: ts}
_follow_cache: dict[str, dict] = {}
_FOLLOWS_TTL = 300  # 5 分钟缓存


def x_enabled() -> bool:
    return bool(os.getenv("X_CLIENT_ID") and os.getenv("X_CLIENT_SECRET"))


def _client_id() -> str:
    return os.getenv("X_CLIENT_ID", "").strip()


def _client_secret() -> str:
    return os.getenv("X_CLIENT_SECRET", "").strip()


def _scope() -> str:
    # tweet.read: 读帖子; users.read: 读用户; follows.read: 读关注列表
    return os.getenv("X_SCOPE", "tweet.read users.read follows.read").strip()


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:128]
    challenge = (
        __import__("base64").urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    return verifier, challenge


async def start_auth(redirect_uri: str, client_token: str = ""):
    """跳转 X 授权页。"""
    if not x_enabled():
        return JSONResponse(
            {"ok": False, "error": "未配置 X 应用，真实关注校验不可用"}, status_code=200
        )
    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce_pair()
    _pending[state] = (client_token, verifier)

    params = {
        "response_type": "code",
        "client_id": _client_id(),
        "redirect_uri": redirect_uri,
        "scope": _scope(),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    url = AUTH_URL + "?" + "&".join(f"{k}={_q(v)}" for k, v in params.items())
    return RedirectResponse(url, status_code=302)


def _q(v: str) -> str:
    from urllib.parse import quote

    return quote(str(v), safe="")


async def finish_auth(request):
    """处理 X 回调，换 token 并读取关注列表。"""
    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    if not code or not state:
        return JSONResponse({"ok": False, "error": "授权失败"}, status_code=200)

    entry = _pending.pop(state, None)
    if not entry:
        return JSONResponse({"ok": False, "error": "会话已过期，请重试"}, status_code=200)
    client_token, verifier = entry

    redirect_uri = os.getenv("X_REDIRECT_URI") or str(request.url_for("api_x_callback"))
    basic = __import__("base64").b64encode(
        f"{_client_id()}:{_client_secret()}".encode()
    ).decode()

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                    "client_id": _client_id(),
                },
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            tok = resp.json()
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"换取 token 失败：{exc}"}, status_code=200)

    access_token = tok.get("access_token")
    if not access_token:
        return JSONResponse(
            {"ok": False, "error": tok.get("error_description") or "换取 token 失败"}, status_code=200
        )

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            me = await client.get(
                USERS_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                params={"user.fields": "username,name"},
            )
            me_json = me.json()
    except Exception:
        me_json = {}

    x_user_id = str((me_json.get("data") or {}).get("id") or "")
    username = str((me_json.get("data") or {}).get("username") or "")

    # 拉取关注列表
    follows: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                FOLLOWS_URL.format(user_id=x_user_id),
                headers={"Authorization": f"Bearer {access_token}"},
                params={"max_results": 100, "user.fields": "username"},
            )
            data = r.json()
            for u in data.get("data") or []:
                uhn = str(u.get("username") or "")
                if uhn:
                    follows.append(uhn.lower())
                if len(follows) >= 1000:
                    break
    except Exception:
        pass

    if x_user_id:
        _follow_cache[x_user_id] = {"follows": follows, "at": time.time()}

    # 绑定到注册会话
    from .store import upsert_session

    if client_token:
        upsert_session(client_token, x_user_id=x_user_id, x_username=username, step="follow")

    return JSONResponse(
        {
            "ok": True,
            "x_user_id": x_user_id,
            "username": username,
            "following": len(follows),
            "followed_target": settings.x_handle.lower() in follows,
        }
    )


async def verify_follow(x_user_id: str, target_handle: str) -> tuple[bool, str]:
    """校验 x_user_id 是否关注了 target_handle。

    返回 (是否通过, 失败原因)。缓存 5 分钟避免频繁打 X API。
    """
    if not x_user_id:
        return False, "缺少 X 授权信息"

    cache = _follow_cache.get(x_user_id)
    if cache and time.time() - cache["at"] < _FOLLOWS_TTL:
        follows = cache["follows"]
    else:
        follows = await _fetch_follows(x_user_id)
        if follows is None:
            return False, "无法读取 X 关注列表，请重新授权"
        _follow_cache[x_user_id] = {"follows": follows, "at": time.time()}

    if target_handle.lower() in follows:
        return True, ""
    return False, f"还没有关注 {settings.x_display}，关注后再回来点击继续"


async def _fetch_follows(x_user_id: str) -> Optional[list[str]]:
    """用 refresh token 重新拉关注列表（需要保存 refresh token）。"""
    refresh = os.getenv("X_REFRESH_TOKEN", "").strip()
    if not refresh:
        return None
    basic = __import__("base64").b64encode(
        f"{_client_id()}:{_client_secret()}".encode()
    ).decode()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            tok = await client.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                    "client_id": _client_id(),
                },
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            access_token = tok.json().get("access_token")
            if not access_token:
                return None
            r = await client.get(
                FOLLOWS_URL.format(user_id=x_user_id),
                headers={"Authorization": f"Bearer {access_token}"},
                params={"max_results": 100, "user.fields": "username"},
            )
            follows: list[str] = []
            for u in r.json().get("data") or []:
                uhn = str(u.get("username") or "")
                if uhn:
                    follows.append(uhn.lower())
            return follows
    except Exception:
        return None
