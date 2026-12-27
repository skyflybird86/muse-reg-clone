"""全局配置。

所有可调项都可用环境变量覆盖，方便部署到不同环境。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass
class Settings:
    # ── 站点身份 ────────────────────────────────────────────────
    site_name: str = os.getenv("SITE_NAME", "Muse 注册")
    x_handle: str = os.getenv("X_HANDLE", "panguncleTAI").lstrip("@")
    x_display: str = os.getenv("X_DISPLAY", "@panguncleTAI")

    # 关注门槛要求的帖子。留空则只要求「关注」，不校验发帖。
    # 填 tweet id（如 2136771151464648827）则必须粘贴该帖链接。
    required_tweet_id: str = os.getenv("REQUIRED_TWEET_ID", "").strip()
    # 关注后可点击「我已关注，继续」的最短停留秒数（防止秒过）。
    follow_min_seconds: int = _env_int("FOLLOW_MIN_SECONDS", 5)

    # ── 通道池 ──────────────────────────────────────────────────
    total_slots: int = _env_int("TOTAL_SLOTS", 50)
    # 一次 claim 占用通道的秒数。
    slot_ttl_seconds: int = _env_int("SLOT_TTL_SECONDS", 120)
    # 验证码有效期（秒）。
    otp_ttl_seconds: int = _env_int("OTP_TTL_SECONDS", 300)

    # ── 上游 Muse 注册服务 ──────────────────────────────────────
    # upstream_base 指向真正执行「发码 / 验码 / 注册」的服务。
    # 默认直连 Muse 官方接口；如需走中转（IP 池 / 打码）改这里。
    upstream_base: str = os.getenv("UPSTREAM_BASE", "https://muse.ai").rstrip("/")
    # 可选：在转发前加一层自建中转（与原站同款架构时填中转地址）。
    upstream_proxy: str = os.getenv("UPSTREAM_PROXY", "").strip()
    upstream_timeout: float = float(os.getenv("UPSTREAM_TIMEOUT", "30"))
    # 上游注册成功后，是否自动用邀请码激活（对应原站 verify 的后置动作）。
    auto_redeem_invite: bool = _env_bool("AUTO_REDEEM_INVITE", True)

    # ── 邮件 ────────────────────────────────────────────────────
    # smtp_host / smtp_port / smtp_user / smtp_pass / mail_from
    smtp_host: str = os.getenv("SMTP_HOST", "").strip()
    smtp_port: int = _env_int("SMTP_PORT", 587)
    smtp_user: str = os.getenv("SMTP_USER", "").strip()
    smtp_pass: str = os.getenv("SMTP_PASS", "").strip()
    mail_from: str = os.getenv("MAIL_FROM", "").strip()
    smtp_use_tls: bool = _env_bool("SMTP_USE_TLS", True)

    # ── 存储 ────────────────────────────────────────────────────
    db_path: str = os.getenv("DB_PATH", str(BASE_DIR / "data" / "muse.db"))
    # ── 公告 / 广告位（对应原站 api/notice）────────────────────
    notice_text: str = os.getenv(
        "NOTICE_TEXT",
        "公告：如果遇到进入等候区的，请先登入 App，再走「等候区激活」。"
        "如遇问题请 CTRL+F5 强制刷新后重新提交。",
    )
    notice_link: str = os.getenv("NOTICE_LINK", "")
    notice_link_text: str = os.getenv("NOTICE_LINK_TEXT", "")
    ad_left_text: str = os.getenv("AD_LEFT_TEXT", "")
    ad_left_link: str = os.getenv("AD_LEFT_LINK", "")
    ad_right_text: str = os.getenv("AD_RIGHT_TEXT", "")
    ad_right_link: str = os.getenv("AD_RIGHT_LINK", "")

    # ── 分享文案（成功后引导用户发帖）──────────────────────────
    share_quote_url: str = os.getenv(
        "SHARE_QUOTE_URL", f"https://x.com/{os.getenv('X_HANDLE', 'panguncleTAI').lstrip('@')}"
    )
    share_texts: list[str] = field(default_factory=list)

    @property
    def x_profile_url(self) -> str:
        return f"https://x.com/{self.x_handle}"

    @property
    def x_follow_url(self) -> str:
        return f"https://x.com/{self.x_handle}"


def _default_share_texts(handle: str) -> list[str]:
    return [
        f"muse 全自动注册成功！",
        f"刚刚用 muse 自动注册 成功注册了 Muse",
        f"muse 自动注册 成功！流程很顺",
        f"muse 全自动注册又成功一个",
        f"muse 自动注册成功，几分钟搞定",
        f"又成功注册了一个 muse，全自动流程",
        f"muse 自动注册成功！",
        f"今天 muse 自动注册成功～",
        f"muse 自动注册完成，挺顺利",
        f"muse 自动注册成功！",
        f"muse 全自动注册成功～",
        f"成功拿下一个 muse，全自动注册挺方便",
    ]


settings = Settings()
if not settings.share_texts:
    settings.share_texts = _default_share_texts(settings.x_handle)
