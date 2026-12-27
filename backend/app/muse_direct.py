"""自建中转：直接对接 Muse 官方注册接口（无需浏览器）。

逆向结论（2026-12-27 实测）：

Muse 注册走三个接口，全部是 JSON POST：

    POST /api/auth/native/restart      body: {}
    POST /api/auth/native/send-otp     body: {"contact_point":"<邮箱>","region":"CN"}
    POST /api/auth/native/confirm-otp  body: {"otp_code":"<6位码>","remember_device":true,
                                              "supports_muse_link_transparency":true,
                                              "security_key_related_origins":true}

关键点：裸 HTTP 直调会返回 403 Forbidden，因为缺少 Meta 的 hatch 会话 cookie。
必须先 GET /join 让服务器下发这四个 cookie：

    hatch_native_auth_csrf     ← CSRF 令牌
    hatch_native_auth_temp     ← 会话票据
    hatch_native_auth_state    ← 会话状态
    hatch_native_auth_device   ← 设备标识

拿到之后 restart → send-otp → confirm-otp 全程带 cookie 即可。

另外：send-otp 的 body 带 region 字段（"CN" 等），由前端根据访问来源地区带出，
非支持地区会被导向等候区。这正是原站「等候区激活」流程存在的原因。
"""
from __future__ import annotations

import asyncio
import os
import random
import re
import string
import time
from typing import Any, Optional

import httpx

from .config import settings
from .utils import jsonable


class MuseDirectUpstream:
    """直连 Muse 官方接口的发码/验码实现。

    每个并发任务持有一条独立的 hatch 会话（对应原站的「通道」概念），
    互不干扰 —— 这也是原站为什么有 50 条通道。
    """

    def __init__(self, region: str | None = None, timeout: float | None = None) -> None:
        self.base = settings.upstream_base.rstrip("/")
        self.region = region or os.getenv("MUSE_REGION", "CN")
        self.timeout = timeout or settings.upstream_timeout
        self._sessions: dict[str, dict] = {}  # token -> {cookies, csrf}

    # ── 会话管理 ──────────────────────────────────────────
    async def _bootstrap(self, client: httpx.AsyncClient, token: str) -> dict:
        """建会话：GET /join 拿 hatch cookie → restart 换 csrf/state。"""
        sess = self._sessions.get(token)
        if sess and time.time() - sess["at"] < 900:
            return sess

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": self.base,
            "Referer": f"{self.base}/join",
        }
        # 第一步：GET /join，让服务器下发 hatch_* cookie
        try:
            await client.get(f"{self.base}/join", headers=headers, timeout=self.timeout)
        except Exception:
            pass

        # 第二步：restart 建立会话
        r = await client.post(
            f"{self.base}/api/auth/native/restart",
            headers={**headers, "Content-Type": "application/json"},
            json={},
            timeout=self.timeout,
        )
        cookies = {c.name: c.value for c in r.cookies.jar}
        csrf = cookies.get("hatch_native_auth_csrf", "")
        sess = {
            "cookies": cookies,
            "csrf": csrf,
            "at": time.time(),
        }
        self._sessions[token] = sess
        return sess

    def _merge_cookies(self, client: httpx.AsyncClient, sess: dict) -> None:
        for k, v in sess["cookies"].items():
            client.cookies.set(k, v, domain="muse.ai", path="/")

    # ── 对外接口 ──────────────────────────────────────────
    async def send(self, email: str, token: str = "") -> dict:
        token = token or f"t_{random.randint(10**8, 10**9)}"
        async with httpx.AsyncClient(
            timeout=self.timeout, follow_redirects=True, http2=False
        ) as client:
            sess = await self._bootstrap(client, token)
            self._merge_cookies(client, sess)
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "Origin": self.base,
                "Referer": f"{self.base}/join",
            }
            r = await client.post(
                f"{self.base}/api/auth/native/send-otp",
                headers=headers,
                json={"contact_point": email, "region": self.region},
                timeout=self.timeout,
            )
            data = self._parse(r)
            if not data.get("ok"):
                return {
                    "ok": False,
                    "error": data.get("error") or data.get("message") or f"发码失败（{r.status_code}）",
                }
            return {
                "ok": True,
                "message": f"验证码已发送至 {email}",
                "expires_in": 300,
            }

    async def verify(self, email: str, code: str, token: str = "") -> dict:
        token = token or f"t_{random.randint(10**8, 10**9)}"
        async with httpx.AsyncClient(
            timeout=self.timeout, follow_redirects=True, http2=False
        ) as client:
            sess = await self._bootstrap(client, token)
            self._merge_cookies(client, sess)
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "Origin": self.base,
                "Referer": f"{self.base}/join",
            }
            r = await client.post(
                f"{self.base}/api/auth/native/confirm-otp",
                headers=headers,
                json={
                    "otp_code": code,
                    "remember_device": True,
                    "supports_muse_link_transparency": True,
                    "security_key_related_origins": True,
                },
                timeout=self.timeout,
            )
            data = self._parse(r)
            if not data.get("ok"):
                msg = data.get("error") or data.get("message") or "验证码不正确或已过期"
                return {"ok": False, "error": msg}
            # 验码成功 → 会话已建立
            return {
                "ok": True,
                "status": "success",
                "email": email,
                "account_id": str(data.get("user_id") or data.get("id") or ""),
                "message": "注册并激活成功",
            }

    # ── 工具 ──────────────────────────────────────────────
    @staticmethod
    def _parse(r: httpx.Response) -> dict:
        try:
            d = jsonable(r.json())
        except Exception:
            return {"ok": False, "error": f"返回异常（{r.status_code}）"}
        if not isinstance(d, dict):
            return {"ok": False, "error": "返回格式异常"}
        d["ok"] = d.get("ok", r.status_code == 200)
        return d

    async def waitlist_send(self, email: str, token: str = "") -> dict:
        """等候区账号：Muse 对已加入等候名单的邮箱有单独流程。

        实测原站的判定方式是「该邮箱是不是 Muse 等候区账号」，
        具体走的是哪个接口取决于 Muse 侧实现。这里先返回未支持，
        需要时按实际抓包补齐。
        """
        return {
            "ok": False,
            "error": "直连模式暂不支持等候区激活，请用 relay 模式或自建中转",
        }

    async def waitlist_verify(self, otp_token: str, code: str, token: str = "") -> dict:
        return {"ok": False, "error": "直连模式暂不支持等候区激活"}

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(f"{self.base}/join")
            return {
                "ok": r.status_code == 200,
                "mode": "direct",
                "base": self.base,
                "region": self.region,
            }
        except Exception as exc:
            return {"ok": False, "mode": "direct", "base": self.base, "error": str(exc)}
