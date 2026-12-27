"""浏览器通道路由器 —— 对应原站的「通道」概念。

逆向结论（2026-12-27 实测）：

Muse 注册的三个接口全部是 JSON POST，且不需要 CSRF header：

    POST /api/auth/native/restart      body: {}
        → 201，响应体带 csrf_token、flow_state
    POST /api/auth/native/send-otp     body: {"contact_point":"<邮箱>","region":"CN"}
        → 201，registration_state: otp_sent
    POST /api/auth/native/confirm-otp  body: {"otp_code":"<6位码>","remember_device":true,
                                              "supports_muse_link_transparency":true,
                                              "security_key_related_origins":true}

但是：裸 HTTP（curl / httpx）一律 403 Forbidden。
实测排除了两个常见猜测：
  · 缺 CSRF header → 不是。浏览器发 send-otp 时只有 referer + content-type
  · 缺 cookie → 不是。把浏览器完整 cookie（35 个）喂给 httpx 仍然 403
真正原因是 Meta 的 TLS/JA3 指纹 + JS 挑战校验，纯 HTTP 客户端过不去。

所以必须用真实浏览器跑。这也正是原站要维护 50 条「通道」的原因 ——
每条通道是一条独立的浏览器会话（独立 cookie / 设备指纹 / IP）。

本模块用 Playwright 驱动系统 Chrome（或 playwright 自带 chromium），
按需开浏览器、用完即关，避免长期占用内存。
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
from typing import Optional

from .config import settings


class BrowserUnavailable(RuntimeError):
    """浏览器不可用（未安装 / 启动失败）。"""


def _chrome_channel() -> Optional[str]:
    """优先用系统已装的 Chrome，省掉 playwright 浏览器下载。"""
    if os.getenv("MUSE_BROWSER_CHANNEL"):
        return os.getenv("MUSE_BROWSER_CHANNEL") or None
    for p in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if os.path.exists(p):
            return "chrome"
    return None


class BrowserChannel:
    """单条浏览器通道：一次 Playwright 会话，用完即释放。"""

    def __init__(self, region: str | None = None) -> None:
        self.region = region or os.getenv("MUSE_REGION", "CN")
        self.base = settings.upstream_base.rstrip("/")
        self._lock = threading.Lock()

    async def _run(self, fn):
        """在独立线程里跑同步 Playwright（避免和主事件循环打架）。"""
        return await asyncio.to_thread(self._sync_run, fn)

    def _sync_run(self, fn):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserUnavailable(
                "未安装 playwright，请执行：pip install playwright"
            ) from exc

        channel = _chrome_channel()
        try:
            with sync_playwright() as p:
                try:
                    browser = p.chromium.launch(
                        channel=channel,
                        headless=True,
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                        ],
                    )
                except Exception as exc:
                    raise BrowserUnavailable(
                        f"浏览器启动失败（channel={channel}）：{exc}"
                    ) from exc

                ctx = browser.new_context(
                    locale="zh-CN",
                    timezone_id=os.getenv("MUSE_TZ", "Asia/Shanghai"),
                    viewport={"width": 1280, "height": 800},
                )
                # 抹掉最明显的自动化指纹
                ctx.add_init_script(
                    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                )
                page = ctx.new_page()
                try:
                    return fn(page, ctx)
                finally:
                    ctx.close()
                    browser.close()
        except BrowserUnavailable:
            raise
        except Exception as exc:
            raise BrowserUnavailable(f"浏览器执行失败：{exc}") from exc

    # ── 具体动作 ──────────────────────────────────────────
    def _send_impl(self, page, ctx, email: str):
        page.goto(f"{self.base}/join", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(7000)

        # 走真实 UI 流程：填邮箱 → 点继续 → Muse 自己发码
        try:
            page.locator('input[aria-label="手机号或邮箱"]').first.fill(email)
        except Exception:
            page.locator("input[type=text]").first.fill(email)
        page.wait_for_timeout(400)
        page.get_by_role("button", name="继续").first.click()
        page.wait_for_timeout(9000)

        body = page.inner_text("body")[:200]
        if "验证码" in body:
            return {"ok": True, "message": "验证码已发送"}
        if "等候" in body or "候选" in body:
            return {"ok": True, "message": "已进入等候区，请走等候区激活"}
        return {"ok": False, "error": f"未进入验证码页：{body[:80]}"}

    def _verify_impl(self, page, ctx, email: str, code: str):
        # 先触发一次发码，让页面进入验证码状态
        page.goto(f"{self.base}/join", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(7000)
        try:
            page.locator('input[aria-label="手机号或邮箱"]').first.fill(email)
        except Exception:
            page.locator("input[type=text]").first.fill(email)
        page.wait_for_timeout(400)
        page.get_by_role("button", name="继续").first.click()
        page.wait_for_timeout(9000)

        body = page.inner_text("body")[:200]
        if "验证码" not in body:
            return {"ok": False, "error": f"未进入验证码页：{body[:80]}"}

        # 填验证码并提交
        try:
            page.locator('input[aria-label="6 位数安全码"]').first.fill(code)
        except Exception:
            page.locator("input[type=text]").first.fill(code)
        page.wait_for_timeout(400)
        try:
            page.get_by_role("button", name="确认").first.click()
        except Exception:
            page.locator("button[type=submit]").first.click()
        page.wait_for_timeout(9000)

        body = page.inner_text("body")[:300]
        if "验证码不正确" in body or "已过期" in body:
            return {"ok": False, "error": "验证码不正确或已过期"}
        if "等候" in body or "候选" in body:
            return {"ok": True, "status": "waitlist", "message": "已进入等候名单"}
        if "姓名" in body or "生日" in body or "出生" in body:
            return {"ok": True, "status": "success", "message": "注册成功（需补充身份信息）"}
        if "继续" in body or "开始使用" in body:
            return {"ok": True, "status": "success", "message": "注册并激活成功"}
        return {"ok": False, "error": f"验码后状态异常：{body[:100]}"}

    async def send(self, email: str) -> dict:
        def task(page, ctx):
            return self._send_impl(page, ctx, email)

        try:
            return await self._run(task)
        except BrowserUnavailable as exc:
            return {"ok": False, "error": str(exc)}

    async def verify(self, email: str, code: str) -> dict:
        def task(page, ctx):
            return self._verify_impl(page, ctx, email, code)

        try:
            return await self._run(task)
        except BrowserUnavailable as exc:
            return {"ok": False, "error": str(exc)}


# 模块级共享一个通道对象（每次调用内部开新浏览器，用完即关）
_channel: Optional[BrowserChannel] = None


def get_browser_channel() -> BrowserChannel:
    global _channel
    if _channel is None:
        _channel = BrowserChannel()
    return _channel
