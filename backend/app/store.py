"""SQLite 持久化：任务会话、验证码、邀请码、注册结果。

用 SQLite 而非内存，是为了让服务重启后任务/邀请码不丢，
同时方便站长在后台查数据。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import settings
from .utils import gen_otp, mask_email, now

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None


def _db() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(settings.db_path, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _init(_conn)
        return _conn


def _init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token        TEXT PRIMARY KEY,
            email        TEXT,
            otp          TEXT,
            otp_expires  REAL,
            slot         INTEGER,
            step         TEXT,
            status       TEXT,
            payload      TEXT,
            follow_state TEXT,
            x_user_id    TEXT,
            x_username   TEXT,
            created_at   REAL,
            updated_at   REAL
        );
        CREATE TABLE IF NOT EXISTS registrations (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            email        TEXT,
            email_masked TEXT,
            account_id   TEXT,
            invite_code  TEXT,
            status       TEXT,
            message      TEXT,
            created_at   REAL
        );
        CREATE TABLE IF NOT EXISTS invite_codes (
            code        TEXT PRIMARY KEY,
            uses_left   INTEGER DEFAULT 0,
            total_uses  INTEGER DEFAULT 0,
            owner        TEXT,
            note        TEXT,
            active      INTEGER DEFAULT 1,
            created_at  REAL
        );
        CREATE TABLE IF NOT EXISTS counters (
            key   TEXT PRIMARY KEY,
            value INTEGER DEFAULT 0
        );
        """
    )
    conn.commit()


def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict]:
    return dict(row) if row else None


# ── 任务会话 ─────────────────────────────────────────────────
def upsert_session(token: str, **fields: Any) -> dict:
    with _lock:
        conn = _db()
        row = conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO sessions (token, created_at, updated_at) VALUES (?,?,?)",
                (token, now(), now()),
            )
        for k, v in fields.items():
            if v is None:
                continue
            conn.execute(
                f"UPDATE sessions SET {k}=?, updated_at=? WHERE token=?",
                (v if isinstance(v, str) or v is None else json.dumps(v, ensure_ascii=False),
                 now(), token),
            )
        conn.commit()
        return _row_to_dict(conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone())


def get_session(token: str) -> Optional[dict]:
    with _lock:
        conn = _db()
        return _row_to_dict(conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone())


def create_otp(token: str, email: str, ttl: int, code: str = "") -> str:
    """记录「验证码已发送」。

    code 传入时用该值（模拟上游会把验证码回传）；
    不传则本地随机生成一个，仅用于本地自校验。
    """
    if not code:
        code = gen_otp()
    upsert_session(
        token,
        email=email,
        otp=code,
        otp_expires=now() + ttl,
        step="otp",
        status="waiting_otp",
    )
    return code


def mark_otp_sent(token: str, email: str, ttl: int) -> None:
    """仅标记已发送，不记录验证码本体（真实模式由上游校验）。"""
    upsert_session(
        token,
        email=email,
        otp_expires=now() + ttl,
        step="otp",
        status="waiting_otp",
    )


def check_otp(token: str, code: str) -> tuple[bool, str]:
    sess = get_session(token)
    if not sess or not sess.get("otp"):
        return False, "任务不存在或已失效，请重新发送验证码"
    if sess.get("otp_expires", 0) < now():
        return False, "验证码已过期，请重新发送"
    if str(sess.get("otp")) != str(code).strip():
        return False, "验证码错误"
    return True, ""


def bump(key: str, delta: int = 1) -> int:
    with _lock:
        conn = _db()
        conn.execute(
            "INSERT INTO counters (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=value+?",
            (key, delta, delta),
        )
        conn.commit()
        row = conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()
        return row["value"] if row else 0


def counter(key: str) -> int:
    with _lock:
        conn = _db()
        row = conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()
        return row["value"] if row else 0


# ── 注册结果 ─────────────────────────────────────────────────
def save_registration(
    email: str,
    status: str,
    account_id: str = "",
    invite_code: str = "",
    message: str = "",
) -> int:
    with _lock:
        conn = _db()
        cur = conn.execute(
            "INSERT INTO registrations (email,email_masked,account_id,invite_code,status,message,created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (email, mask_email(email), account_id, invite_code, status, message, now()),
        )
        conn.commit()
        return int(cur.lastrowid)


def recent_registrations(limit: int = 50) -> list[dict]:
    with _lock:
        conn = _db()
        rows = conn.execute(
            "SELECT * FROM registrations ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── 邀请码池 ─────────────────────────────────────────────────
def add_invite_code(code: str, total_uses: int = 0, owner: str = "", note: str = "") -> dict:
    code = (code or "").strip().upper()
    with _lock:
        conn = _db()
        conn.execute(
            "INSERT INTO invite_codes (code,uses_left,total_uses,owner,note,active,created_at)"
            " VALUES (?,?,?,?,?,1,?)"
            " ON CONFLICT(code) DO UPDATE SET uses_left=excluded.uses_left,"
            " total_uses=excluded.total_uses, owner=excluded.owner, note=excluded.note, active=1",
            (code, total_uses, total_uses, owner, note, now()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM invite_codes WHERE code=?", (code,)).fetchone()
        return dict(row) if row else {}


def list_invite_codes(active_only: bool = True) -> list[dict]:
    with _lock:
        conn = _db()
        sql = "SELECT * FROM invite_codes"
        if active_only:
            sql += " WHERE active=1"
        sql += " ORDER BY created_at DESC"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def take_invite_code() -> Optional[str]:
    """取一枚还有可用次数的邀请码。"""
    with _lock:
        conn = _db()
        row = conn.execute(
            "SELECT code FROM invite_codes WHERE active=1 AND uses_left>0 ORDER BY uses_left ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        code = row["code"]
        conn.execute("UPDATE invite_codes SET uses_left=uses_left-1 WHERE code=?", (code,))
        conn.commit()
        return code
