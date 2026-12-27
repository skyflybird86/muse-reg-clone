"""共享的数据模型与工具函数。"""
from __future__ import annotations

import random
import re
import string
import time
from typing import Any

# 验证码
OTP_LEN = 6
OTP_TTL = 300  # 秒


def now() -> float:
    return time.time()


def gen_otp() -> str:
    return "".join(random.choice(string.digits) for _ in range(OTP_LEN))


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$")
# 只放行常见免费邮箱域，避免明显的垃圾域名
ALLOWED_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com",
    "163.com", "126.com", "qq.com", "vip.qq.com", "foxmail.com",
    "outlook.com", "hotmail.com", "live.com", "msn.com",
    "icloud.com", "me.com", "mac.com",
    "yahoo.com", "yahoo.com.cn",
    "sina.com", "sohu.com", "aliyun.com", "139.com",
}


def valid_email(email: str) -> bool:
    email = (email or "").strip()
    if not EMAIL_RE.match(email):
        return False
    return True


def email_domain(email: str) -> str:
    return (email or "").strip().lower().rsplit("@", 1)[-1]


def parse_tweet_id(raw: str) -> str:
    """从任意 X 链接里抽出 status id。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    if not re.match(r"^https?://", s, re.I):
        s = "https://" + s
    try:
        from urllib.parse import urlparse

        u = urlparse(s)
    except Exception:
        return ""
    host = (u.hostname or "").lower()
    if not (host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com")):
        return ""
    m = re.match(r"^/[^/]+/status/(\d+)", u.path)
    return m.group(1) if m else ""


def mask_email(email: str) -> str:
    e = (email or "").strip()
    if "@" not in e:
        return e
    name, domain = e.split("@", 1)
    if len(name) <= 2:
        masked = name[0] + "*" if name else "*"
    else:
        masked = name[0] + "*" * (len(name) - 2) + name[-1]
    return f"{masked}@{domain}"


def jsonable(obj: Any) -> Any:
    """把不可序列化的对象转成可 JSON 化的形式。"""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)
