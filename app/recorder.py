"""鼠标键盘录制。

网页上点「开始录制」后，用 pynput 在本机挂全局钩子，把真实操作记成事件流；
点「停止」时同时产出两份东西：

* steps    —— 可编辑的步骤列表（点击 / 按键 / 输入 / 等待），拖拽改参数就能复用
* timeline —— 原始时间轴（毫秒级），需要一模一样复现时用它精确回放

坐标统一换算成 1920×1080 基准并相对游戏窗口客户区，换分辨率也能按比例对上。
"""
from __future__ import annotations

import ctypes
import threading
import time

import win32gui

from . import vision

BASE_W, BASE_H = 1920, 1080
_SPECIAL = {
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc",
    "tab": "tab", "space": "space", "backspace": "backspace", "delete": "delete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "page_up": "pageup", "page_down": "pagedown",
}


def _clamp(v: float, hi: int) -> int:
    """换算结果夹进画面内，多显示器/DPI 缩放时鼠标可能在屏幕外。"""
    return max(0, min(hi, int(round(v))))


def screen_to_base(win: dict | None, sx: float, sy: float) -> tuple[int, int]:
    hwnd = (win or {}).get("hwnd")
    if hwnd and win32gui.IsWindow(hwnd):
        try:
            cx, cy = win32gui.ScreenToClient(hwnd, (int(sx), int(sy)))
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            w, h = max(1, right - left), max(1, bottom - top)
            return _clamp(cx * BASE_W / w, BASE_W), _clamp(cy * BASE_H / h, BASE_H)
        except Exception:
            pass
    sw = ctypes.windll.user32.GetSystemMetrics(0) or BASE_W
    sh = ctypes.windll.user32.GetSystemMetrics(1) or BASE_H
    return _clamp(sx * BASE_W / sw, BASE_W), _clamp(sy * BASE_H / sh, BASE_H)


class Recorder:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.on = False
        self.events: list[dict] = []
        self.t0 = 0.0
        self.win: dict | None = None
        self.buf = ""
        self.buf_ts = 0.0
        self._mouse = None
        self._key = None
        self.error = ""

    # ---------- 状态 ----------
    def status(self) -> dict:
        with self.lock:
            return {
                "recording": self.on,
                "count": len(self.events),
                "seconds": round(time.time() - self.t0, 1) if self.on and self.t0 else 0,
                "window": (self.win or {}).get("title") or "",
                "error": self.error,
            }

    # ---------- 记录 ----------
    def _push(self, kind: str, **data) -> None:
        now = time.time()
        with self.lock:
            if not self.on:
                return
            gap = now - (self.events[-1]["t"] if self.events else 0.0) / 1000.0 if self.events else 0
            self.events.append({"t": int((now - self.t0) * 1000), "kind": kind, **data})
            self.events[-1]["gap"] = round(gap, 3)

    def _flush_buffer(self) -> None:
        text, self.buf = self.buf, ""
        if text:
            with self.lock:
                if self.on:
                    self.events.append({"t": int((time.time() - self.t0) * 1000), "kind": "type",
                                        "text": text, "gap": 0})

    # ---------- 起停 ----------
    def start(self, win: dict | None = None) -> dict:
        with self.lock:
            if self.on:
                return {"ok": False, "error": "已经在录制了"}
            self.on = True
            self.events = []
            self.t0 = time.time()
            self.win = win or vision.find_window()
            self.buf = ""
            self.error = ""
        try:
            from pynput import keyboard, mouse
        except Exception as exc:
            with self.lock:
                self.on = False
                self.error = "缺少 pynput：%s" % exc
            return {"ok": False, "error": self.error}

        def on_move(x, y):
            self._push("move", x=screen_to_base(self.win, x, y)[0], y=screen_to_base(self.win, x, y)[1])

        def on_click(x, y, button, pressed):
            if not pressed:
                return
            self._flush_buffer()
            bx, by = screen_to_base(self.win, x, y)
            name = str(button).split(".")[-1]
            self._push("click", x=bx, y=by, button=name)

        def on_scroll(x, y, dx, dy):
            self._flush_buffer()
            bx, by = screen_to_base(self.win, x, y)
            self._push("scroll", x=bx, y=by, amount=int(dy))

        def on_press(key):
            # pynput 在 Windows 上偶尔会把鼠标事件送进键盘监听（表现为一串方向键），这里直接丢掉
            if type(key).__module__.startswith("pynput.mouse"):
                return
            name = None
            try:
                if key.char:
                    self.buf += key.char
                    return
            except Exception:
                pass
            name = getattr(key, "name", None)
            if name:
                self._flush_buffer()
                self._push("key", key=_SPECIAL.get(name, name))

        def on_release(key):
            return None

        self._mouse = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll)
        self._key = keyboard.Listener(on_press=on_press, on_release=on_release)
        try:
            self._mouse.start()
            self._key.start()
        except Exception as exc:
            self._stop_listeners()
            with self.lock:
                self.on = False
                self.error = "挂钩子失败：%s" % exc
            return {"ok": False, "error": self.error}
        return {"ok": True, "window": (self.win or {}).get("title") or "", "count": 0}

    def _stop_listeners(self) -> None:
        for lst in (self._mouse, self._key):
            try:
                if lst:
                    lst.stop()
            except Exception:
                pass
        self._mouse = self._key = None

    def stop(self) -> dict:
        self._flush_buffer()
        with self.lock:
            was_on = self.on
            self.on = False
            events = list(self.events)
        self._stop_listeners()
        if not was_on:
            return {"ok": False, "error": "当前没有在录制"}
        # 去掉「点开始录制」那一下：开头 0.5 秒内的点击都是网页按钮
        events = [e for e in events if not (e.get("kind") == "click" and e.get("t", 0) < 500)]
        # 去掉「点停止按钮」那一下：末尾 0.8 秒内的最后一次点击
        if events and events[-1]["kind"] == "click" and events[-1]["t"] > 0:
            tail = events[-1]["t"] - (events[-2]["t"] if len(events) > 1 else 0)
            if tail < 800:
                events = events[:-1]
        steps = build_steps(events)
        return {"ok": True, "steps": steps, "timeline": events, "count": len(events),
                "window": (self.win or {}).get("title") or ""}


REC = Recorder()


# ---------- 事件流 -> 步骤 ----------
def build_steps(events: list[dict]) -> list[dict]:
    steps: list[dict] = []
    last_t = 0
    for ev in events:
        gap = (ev.get("t", 0) - last_t) / 1000.0
        last_t = ev.get("t", 0)
        if gap >= 0.9 and steps:
            steps.append({"type": "wait", "seconds": round(min(3.0, max(0.4, gap * 0.55)), 2)})
        kind = ev.get("kind")
        if kind == "click":
            steps.append({"type": "click", "x": ev.get("x", 0), "y": ev.get("y", 0),
                          "button": ev.get("button") or "left"})
        elif kind == "scroll":
            steps.append({"type": "scroll", "x": ev.get("x", 0), "y": ev.get("y", 0),
                          "amount": ev.get("amount", -1)})
        elif kind == "key":
            steps.append({"type": "key", "key": ev.get("key") or "enter"})
        elif kind == "type":
            text = ev.get("text") or ""
            if not text:
                continue
            ascii_only = all(ord(c) < 128 for c in text)
            steps.append({"type": "type" if ascii_only else "paste", "text": text})
        elif kind == "move":
            # 移动只在两秒没被点击覆盖时才留，避免步骤被裸移动刷屏
            if not steps or steps[-1]["type"] != "move":
                steps.append({"type": "move", "x": ev.get("x", 0), "y": ev.get("y", 0)})
            else:
                steps[-1]["x"] = ev.get("x", 0)
                steps[-1]["y"] = ev.get("y", 0)
    # 收起落在点击紧前面的裸移动，点击本身已经带坐标
    cleaned: list[dict] = []
    for st in steps:
        t = st["type"]
        # 点完跟着的移动没有信息量
        if t == "move" and cleaned and cleaned[-1]["type"] == "click":
            continue
        # 点击前那段裸移动也不要，点击本身已经带坐标
        if t == "click" and cleaned and cleaned[-1]["type"] == "move":
            cleaned.pop()
        cleaned.append(st)
    return cleaned
