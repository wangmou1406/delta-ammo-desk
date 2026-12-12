# -*- coding: utf-8 -*-
"""风控守卫：所有要动游戏的操作都必须先过这一关。

守三条线：
1) 时间线——只在你设定的时段里动，单次会话不超过上限，到点强制休息；
2) 频次线——滑动窗口限每小时动作数、每 N 个动作强制长休息、每日总量封顶；
3) 异常线——遇到认不出的界面立刻停手并记录，不硬撞（撞错比不做危险得多）。
状态落 data/guard.json，进程重启后计数继续，不会被「重启清空」绕过。
"""
from __future__ import annotations

import json
import os
import random
import time
from collections import deque

from . import config

STATE_PATH = os.path.join(config.DATA_DIR, "guard.json")


def _now() -> float:
    return time.time()


def _today() -> str:
    return time.strftime("%Y-%m-%d")


class Guard:
    def __init__(self) -> None:
        self.state = {
            "enabled": True,
            "day": _today(),
            "actions_today": 0,
            "actions_in_window": [],
            "since_break": 0,
            "session_start": _now(),
            "cooldown_until": 0,
            "stopped_reason": "",
            "last_error": "",
            "history": [],
        }
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        if os.path.exists(STATE_PATH):
            try:
                with open(STATE_PATH, "r", encoding="utf-8") as f:
                    self.state.update(json.load(f))
            except Exception:
                pass
        self._roll_day()
        self.state["actions_in_window"] = [t for t in self.state.get("actions_in_window", []) if _now() - t < 3600]

    def _save(self) -> None:
        try:
            with open(STATE_PATH, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _roll_day(self) -> None:
        if self.state.get("day") != _today():
            self.state["day"] = _today()
            self.state["actions_today"] = 0
            self.state["stopped_reason"] = ""

    # ---------- 判定 ----------
    def _in_hours(self, r: dict) -> bool:
        # ignore_active_hours=True 时全天放行（默认），设成 False 才按时段拦
        if r.get("ignore_active_hours", True):
            return True
        hrs = r.get("active_hours") or ["00:00", "23:59"]
        cur = time.strftime("%H:%M")
        return hrs[0] <= cur <= hrs[1]

    def check(self) -> tuple[bool, str]:
        r = config.load().get("risk", {})
        self._roll_day()
        if not self.state.get("enabled", True):
            return False, "风控开关已关闭（手动停机）"
        if self.state.get("stopped_reason"):
            return False, f"已停机：{self.state['stopped_reason']}"
        if _now() < self.state.get("cooldown_until", 0):
            left = int(self.state["cooldown_until"] - _now())
            return False, f"冷却中，还需 {left} 秒"
        if not self._in_hours(r):
            return False, f"不在活跃时段 {r.get('active_hours')}"
        if self.state["actions_today"] >= int(r.get("daily_action_budget", 800)):
            return False, "今日动作预算已用完"
        win = [t for t in self.state["actions_in_window"] if _now() - t < 3600]
        if len(win) >= int(r.get("max_actions_per_hour", 110)):
            return False, "本小时动作数已达上限"
        if self.state["since_break"] >= int(r.get("break_every_n", 45)):
            return False, "需要长休息"
        if (_now() - self.state["session_start"]) / 60.0 >= float(r.get("session_max_minutes", 150)):
            return False, "本次会话时长到上限"
        return True, "ok"

    def note_action(self) -> None:
        self.state["actions_today"] += 1
        self.state["since_break"] += 1
        self.state["actions_in_window"].append(_now())
        self.state["actions_in_window"] = [t for t in self.state["actions_in_window"] if _now() - t < 3600]
        self._save()

    def needs_break(self) -> bool:
        r = config.load().get("risk", {})
        return self.state["since_break"] >= int(r.get("break_every_n", 45))

    def take_break(self) -> int:
        r = config.load().get("risk", {})
        lo, hi = (r.get("break_seconds") or [90, 420])[:2]
        secs = random.randint(int(lo), int(hi))
        self.state["since_break"] = 0
        self.state["history"].append({"ts": _now(), "kind": "break", "secs": secs})
        self.state["history"] = self.state["history"][-50:]
        self._save()
        return secs

    def end_session(self) -> None:
        r = config.load().get("risk", {})
        lo, hi = (r.get("cooldown_after_session") or [600, 1500])[:2]
        self.state["cooldown_until"] = _now() + random.randint(int(lo), int(hi))
        self.state["session_start"] = _now()
        self.state["since_break"] = 0
        self._save()

    def stop(self, reason: str) -> None:
        self.state["stopped_reason"] = reason
        self.state["last_error"] = reason
        self.state["history"].append({"ts": _now(), "kind": "stop", "reason": reason})
        self.state["history"] = self.state["history"][-50:]
        self._save()

    def resume(self) -> None:
        self.state["stopped_reason"] = ""
        self.state["cooldown_until"] = 0
        self.state["session_start"] = _now()
        self.state["since_break"] = 0
        self._save()

    def status(self) -> dict:
        r = config.load().get("risk", {})
        ok, reason = self.check()
        return {
            "ok": ok,
            "reason": reason,
            "enabled": self.state.get("enabled", True),
            "actions_today": self.state["actions_today"],
            "daily_budget": int(r.get("daily_action_budget", 800)),
            "actions_last_hour": len([t for t in self.state["actions_in_window"] if _now() - t < 3600]),
            "hourly_cap": int(r.get("max_actions_per_hour", 110)),
            "since_break": self.state["since_break"],
            "break_every_n": int(r.get("break_every_n", 45)),
            "session_minutes": round((_now() - self.state["session_start"]) / 60.0, 1),
            "session_max_minutes": float(r.get("session_max_minutes", 150)),
            "cooldown_left": max(0, int(self.state.get("cooldown_until", 0) - _now())),
            "stopped_reason": self.state.get("stopped_reason", ""),
            "active_hours": r.get("active_hours"),
            "ignore_active_hours": bool(r.get("ignore_active_hours", True)),
        }


_g: Guard | None = None


def guard() -> Guard:
    global _g
    if _g is None:
        _g = Guard()
    return _g
