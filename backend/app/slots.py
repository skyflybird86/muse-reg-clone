"""通道池（slot pool）。

对应原站 /reg/api/state 与 /reg/api/slot/claim 的行为：

* 固定 N 条通道（默认 50），每条同一时刻只能被一个 token 占用。
* claim 成功返回 slot 编号、占用剩余秒数（expires_in）。
* 通道占用超时自动释放；也可显式 cancel。
* 全部占满时返回 queued 状态 + 排队位次，由前端轮询重试。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from .config import settings

IDLE = "idle"
EMAIL = "email"
PROCESSING = "processing"
WAITING_OTP = "waiting_otp"

SLOT_LABEL = {
    IDLE: "空闲",
    EMAIL: "填邮箱",
    PROCESSING: "处理中",
    WAITING_OTP: "等验证码",
}


@dataclass
class Slot:
    id: int
    status: str = IDLE
    token: Optional[str] = None
    email: str = ""
    expires_at: float = 0.0
    updated_at: float = field(default_factory=time.time)


class SlotPool:
    """线程安全的通道池。所有状态变更都在同一把锁里完成。"""

    def __init__(self, total: int | None = None) -> None:
        self.total = total or settings.total_slots
        self._lock = threading.RLock()
        self._slots: dict[int, Slot] = {i: Slot(id=i) for i in range(1, self.total + 1)}
        self._waiters: list[str] = []  # 排队中的 token
        self._counter_lock = threading.Lock()
        self._success = 0

    # ── 内部 ──────────────────────────────────────────────────
    def _reap(self) -> None:
        """回收超时占用的通道。"""
        t = time.time()
        for slot in self._slots.values():
            if slot.status != IDLE and slot.expires_at and slot.expires_at <= t:
                slot.status = IDLE
                slot.token = None
                slot.email = ""
                slot.expires_at = 0.0
                slot.updated_at = t

    def _owner_index(self, token: str) -> int | None:
        for slot in self._slots.values():
            if slot.token == token:
                return slot.id
        return None

    # ── 对外接口 ──────────────────────────────────────────────
    def state(self) -> dict:
        with self._lock:
            self._reap()
            slots = [
                {"id": s.id, "status": s.status}
                for s in sorted(self._slots.values(), key=lambda x: x.id)
            ]
            free = sum(1 for s in self._slots.values() if s.status == IDLE)
            return {
                "total": self.total,
                "free": free,
                "success": self._success,
                "slots": slots,
                "labels": SLOT_LABEL,
            }

    def claim(self, token: str, ttl: int | None = None) -> dict:
        """占用一条通道。已占用则复用同一条（幂等）。"""
        ttl = ttl or settings.slot_ttl_seconds
        with self._lock:
            self._reap()
            existing = self._owner_index(token)
            if existing is not None:
                slot = self._slots[existing]
                return {
                    "ok": True,
                    "slot": slot.id,
                    "status": slot.status,
                    "email": slot.email,
                    "expires_in": max(0, int(slot.expires_at - time.time())),
                    "reused": True,
                }

            for slot in self._slots.values():
                if slot.status == IDLE:
                    slot.status = EMAIL
                    slot.token = token
                    slot.email = ""
                    slot.expires_at = time.time() + ttl
                    slot.updated_at = time.time()
                    if token in self._waiters:
                        self._waiters.remove(token)
                    return {
                        "ok": True,
                        "slot": slot.id,
                        "status": slot.status,
                        "email": "",
                        "expires_in": ttl,
                    }

            # 全满 → 排队
            if token not in self._waiters:
                self._waiters.append(token)
            pos = self._waiters.index(token) + 1
            return {
                "ok": False,
                "queued": True,
                "position": pos,
                "free": 0,
                "total": self.total,
                "error": "通道已满，正在排队",
            }

    def cancel(self, token: str) -> dict:
        with self._lock:
            self._reap()
            idx = self._owner_index(token)
            if idx is not None:
                slot = self._slots[idx]
                slot.status = IDLE
                slot.token = None
                slot.email = ""
                slot.expires_at = 0.0
                slot.updated_at = time.time()
            if token in self._waiters:
                self._waiters.remove(token)
            return {"ok": True}

    def set_status(self, token: str, status: str, email: str = "") -> dict:
        """推进通道状态：填邮箱 → 处理中 → 等验证码。"""
        with self._lock:
            self._reap()
            idx = self._owner_index(token)
            if idx is None:
                return {"ok": False, "error": "通道未分配，请重新领取"}
            slot = self._slots[idx]
            slot.status = status
            if email:
                slot.email = email
            slot.expires_at = time.time() + settings.slot_ttl_seconds
            slot.updated_at = time.time()
            return {"ok": True, "slot": slot.id, "status": slot.status}

    def release(self, token: str) -> dict:
        """任务结束（成功或失败）后释放通道。"""
        with self._lock:
            idx = self._owner_index(token)
            if idx is not None:
                slot = self._slots[idx]
                slot.status = IDLE
                slot.token = None
                slot.email = ""
                slot.expires_at = 0.0
                slot.updated_at = time.time()
            if token in self._waiters:
                self._waiters.remove(token)
            return {"ok": True}

    def mark_success(self, token: str) -> None:
        with self._counter_lock:
            self._success += 1

    def queue_position(self, token: str) -> int:
        with self._lock:
            if token in self._waiters:
                return self._waiters.index(token) + 1
            return 0


pool = SlotPool()
