"""上游 Muse 注册服务适配层。

三种模式，按优先级由配置决定：

  1. relay  —— 直接复用原站（muse.youbangai.cv/reg）的后端服务。
               这是「服务也用它的一样」最忠实的实现：注册、发码、
               验码、等候区激活全部由原站那套已验证的通道池完成，
               本站只负责自己的界面、通道池展示与关注门槛。

  2. http   —— 对接自建中转服务（暴露 /api/send、/api/verify、
               /api/waitlist/send、/api/waitlist/verify 四个 JSON 接口）。
               想自己控 IP 池 / 打码时用这个。

  3. sim    —— 本地模拟，联调用。验证码固定 000000。

上游契约：
    send(email)              -> {ok, message, expires_in, code?}
    verify(email, code)      -> {ok, status, account_id, invite_code, message}
    waitlist_send(email)     -> {ok, token, error}
    waitlist_verify(tok,code)-> {ok, own_code, error}

status 语义：success / waitlist / card / incomplete
"""
from __future__ import annotations

import asyncio
import os
import random
from typing import Any, Optional

import httpx

from .config import settings
from .utils import jsonable


class UpstreamError(Exception):
    """上游返回了无法解析的结果。"""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class MuseUpstream:
    """Muse 上游客户端基类。"""

    async def send(self, email: str, token: str = "") -> dict:
        raise NotImplementedError

    async def verify(self, email: str, code: str, token: str = "") -> dict:
        raise NotImplementedError

    async def waitlist_send(self, email: str, token: str = "") -> dict:
        raise NotImplementedError

    async def waitlist_verify(self, otp_token: str, code: str, token: str = "") -> dict:
        raise NotImplementedError

    async def health(self) -> dict:
        return {"ok": True, "mode": "unknown"}


class HttpUpstream(MuseUpstream):
    """通用 HTTP 上游。

    relay 模式下 base 指向原站 /reg/，路径前缀加 /api；
    http 模式下 base 指向自建中转，路径就是 /api/xxx。
    """

    def __init__(self, base: str, path_prefix: str = "/api", timeout: float | None = None) -> None:
        self.base = base.rstrip("/")
        self.path_prefix = path_prefix.rstrip("/")
        self.timeout = timeout or settings.upstream_timeout

    async def _post(self, path: str, payload: dict) -> dict:
        url = f"{self.base}{self.path_prefix}{path}"
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            ) as client:
                resp = await client.post(url, json=payload)
        except httpx.TimeoutException:
            raise UpstreamError("上游服务超时，请稍后重试", 504)
        except httpx.HTTPError as exc:
            raise UpstreamError(f"上游服务连接失败：{exc}", 502)

        text = resp.text
        try:
            data = jsonable(resp.json())
        except Exception:
            if resp.status_code >= 500:
                raise UpstreamError(f"上游服务异常（{resp.status_code}），请稍后重试", 502)
            raise UpstreamError(f"上游返回异常（{resp.status_code}）", 502)
        if not isinstance(data, dict):
            data = {"ok": False, "error": "上游返回格式异常"}
        return data

    async def send(self, email: str, token: str = "") -> dict:
        return await self._post("/send", {"email": email, "token": token})

    async def claim_slot(self, token: str) -> dict:
        """在原站占一条通道（原站发码前要求已占位）。"""
        return await self._post("/slot/claim", {"token": token})

    async def cancel_slot(self, token: str) -> dict:
        try:
            return await self._post("/cancel", {"token": token})
        except Exception:
            return {"ok": True}

    async def fetch_state(self) -> dict:
        """拉取原站真实通道池状态。"""
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(f"{self.base}/api/state")
            return r.json()
        except Exception:
            return {}

    async def verify(self, email: str, code: str, token: str = "") -> dict:
        return await self._post("/verify", {"email": email, "code": code, "token": token})

    async def waitlist_send(self, email: str, token: str = "") -> dict:
        return await self._post("/waitlist/send", {"email": email, "token": token})

    async def waitlist_verify(self, otp_token: str, code: str, token: str = "") -> dict:
        return await self._post("/waitlist/verify", {"token": otp_token, "code": code})

    async def health(self) -> dict:
        return {"ok": True, "mode": "http", "base": self.base}


class RelayUpstream(HttpUpstream):
    """直连原站后端。

    原站的接口路径是 /reg/api/*，且有自己的 slot 池（api/slot/claim 等）。
    本站自带通道池用于展示与排队，真正发码/验码走原站。
    """

    def __init__(self, base: str | None = None, timeout: float | None = None) -> None:
        base = base or os.getenv("RELAY_BASE", "https://muse.youbangai.cv/reg")
        super().__init__(base, path_prefix="/api", timeout=timeout)

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(f"{self.base}/api/state")
            data = r.json()
            return {
                "ok": True,
                "mode": "relay",
                "base": self.base,
                "upstream_total": data.get("total"),
                "upstream_free": data.get("free"),
                "upstream_success": data.get("success"),
            }
        except Exception as exc:
            return {"ok": False, "mode": "relay", "base": self.base, "error": str(exc)}


class SimulatedUpstream(MuseUpstream):
    """本地模拟上游，用于联调。验证码固定 000000。"""

    def __init__(self) -> None:
        self._sent: dict[str, str] = {}

    async def send(self, email: str, token: str = "") -> dict:
        await asyncio.sleep(0.3)
        self._sent[email.lower()] = "000000"
        return {
            "ok": True,
            "message": f"验证码已发送至 {email}",
            "expires_in": 300,
            "code": "000000",
        }

    async def verify(self, email: str, code: str, token: str = "") -> dict:
        await asyncio.sleep(0.5)
        expected = self._sent.get(email.lower())
        if expected and code.strip() != expected:
            return {"ok": False, "error": "验证码错误"}
        return {
            "ok": True,
            "status": "success",
            "email": email,
            "account_id": f"sim_{abs(hash(email)) % 10**10}",
            "invite_result": {"code": "SIM" + "".join(random.choices("0123456789", k=4))},
            "message": "注册并激活成功",
        }

    async def waitlist_send(self, email: str, token: str = "") -> dict:
        await asyncio.sleep(0.3)
        return {"ok": True, "token": f"wl_{abs(hash(email)) % 10**10}"}

    async def waitlist_verify(self, otp_token: str, code: str, token: str = "") -> dict:
        await asyncio.sleep(0.4)
        return {"ok": True, "own_code": "SIM" + "".join(random.choices("0123456789", k=4))}

    async def health(self) -> dict:
        return {"ok": True, "mode": "sim"}


class BrowserUpstream(MuseUpstream):
    """浏览器通道上游 —— 自建中转的真正可用方案。

    Muse 的注册接口对纯 HTTP 客户端一律 403（TLS/JA3 指纹 + JS 挑战），
    必须真实浏览器跑。每条通道 = 一个独立浏览器会话。

    与 relay 模式的区别：
      relay   → 借用原站（muse.youbangai.cv）的通道池，注册能力来自对方
      browser → 自己跑浏览器，能力完全自控，不受原站容量限制
    """

    def __init__(self) -> None:
        from .browser_channel import get_browser_channel

        self.channel = get_browser_channel()

    async def send(self, email: str, token: str = "") -> dict:
        return await self.channel.send(email)

    async def verify(self, email: str, code: str, token: str = "") -> dict:
        return await self.channel.verify(email, code)

    async def waitlist_send(self, email: str, token: str = "") -> dict:
        return {
            "ok": False,
            "error": "浏览器模式暂未实现等候区激活（需先在 App 加入等候名单后单独处理）",
        }

    async def waitlist_verify(self, otp_token: str, code: str, token: str = "") -> dict:
        return {"ok": False, "error": "浏览器模式暂未实现等候区激活"}

    async def health(self) -> dict:
        from .browser_channel import _chrome_channel

        return {
            "ok": True,
            "mode": "browser",
            "base": self.channel.base,
            "chrome": _chrome_channel() or "playwright-chromium",
            "region": self.channel.region,
        }


_upstream: Optional[MuseUpstream] = None


def get_upstream() -> MuseUpstream:
    """按 UPSTREAM_MODE 选择上游实现。

    relay   （默认）：复用原站后端 —— 「服务也用它的一样」
    browser         ：自建浏览器通道，能力自控
    http            ：对接自建中转
    sim             ：本地模拟联调
    """
    global _upstream
    if _upstream is not None:
        return _upstream

    mode = os.getenv("UPSTREAM_MODE", "relay").strip().lower()
    if mode == "sim":
        _upstream = SimulatedUpstream()
    elif mode == "browser":
        _upstream = BrowserUpstream()
    elif mode == "direct":
        from .muse_direct import MuseDirectUpstream

        _upstream = MuseDirectUpstream()
    elif mode == "http":
        base = os.getenv("UPSTREAM_PROXY") or settings.upstream_proxy or settings.upstream_base
        _upstream = HttpUpstream(base, path_prefix="/api")
    else:  # relay
        _upstream = RelayUpstream()
    return _upstream


def set_upstream(up: Optional[MuseUpstream]) -> None:
    global _upstream
    _upstream = up
