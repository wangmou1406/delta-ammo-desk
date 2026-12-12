"""双模式输入后端：后台 PostMessage 注入 / 前台拟人输入。

后台思路参考 moligod/MoligodToolBox 的 crates/automation/src/background_mouse.rs：
用 PostMessageW 往目标窗口投递 WM_MOUSEMOVE / WM_LBUTTONDOWN / WM_LBUTTONUP，
lParam 走 MAKELPARAM 语义（低 16 位 x、高 16 位 y，客户区坐标）。
好处是不需要窗口在前台，也能在多开窗口里指定某一个窗口操作；
代价是走 RawInput 的引擎收不到，那种情况要退回前台拟人模式。
"""
from __future__ import annotations

import random
import time

import win32clipboard
import win32con
import win32gui

from . import humanize

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002

VK = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


class InputError(Exception):
    """输入失败的统一异常。"""


def to_lparam(x: int, y: int) -> int:
    if not (-32768 <= x <= 32767) or not (-32768 <= y <= 32767):
        raise InputError("后台鼠标坐标超出消息范围（客户区坐标需在 ±32767 内）")
    return (y << 16) | (x & 0xFFFF)


def vk_of(name: str) -> int:
    n = (name or "").strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        return ord(n.upper())
    raise InputError("不认识的按键：" + str(name))


def set_clipboard(text: str) -> None:
    for _ in range(6):
        try:
            win32clipboard.OpenClipboard()
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            win32clipboard.CloseClipboard()
            return
        except Exception:
            time.sleep(0.08)
    raise InputError("写入剪贴板失败")


class Backend:
    """对一个窗口句柄的输入通道，模式 background / foreground。"""

    def __init__(self, hwnd: int, mode: str = "background", base=(1920, 1080), human=None) -> None:
        if not hwnd or not win32gui.IsWindow(hwnd):
            raise InputError("窗口句柄无效，先把游戏窗口打开")
        self.hwnd = hwnd
        self.mode = mode if mode in ("background", "foreground") else "background"
        self.base = (int(base[0]) or 1920, int(base[1]) or 1080)
        self.h = human or humanize.human()
        self._last = (0, 0)

    # ---------- 坐标换算 ----------
    def client_size(self):
        left, top, right, bottom = win32gui.GetClientRect(self.hwnd)
        return max(1, right - left), max(1, bottom - top)

    def to_client(self, bx: float, by: float):
        w, h = self.client_size()
        bw, bh = self.base
        return int(round(float(bx) * w / bw)), int(round(float(by) * h / bh))

    def to_screen(self, cx: int, cy: int):
        return win32gui.ClientToScreen(self.hwnd, (int(cx), int(cy)))

    def ratio(self) -> float:
        w, h = self.client_size()
        return w / float(self.base[0])

    # ---------- 后台投递 ----------
    def _post(self, msg: int, wp: int = 0, lp: int = 0) -> None:
        try:
            win32gui.PostMessage(self.hwnd, msg, wp, lp)
        except Exception as exc:  # pywintypes.error
            raise InputError("后台消息发送失败，请检查目标窗口权限（游戏可能是管理员身份）") from exc

    def _focus_if_needed(self) -> None:
        if self.mode != "foreground":
            return
        try:
            if win32gui.GetForegroundWindow() != self.hwnd:
                win32gui.SetForegroundWindow(self.hwnd)
                self.h.sleep(0.18, 0.08)
        except Exception:
            pass

    # ---------- 原子动作 ----------
    def move(self, bx: float, by: float) -> None:
        cx, cy = self.to_client(bx, by)
        cx += random_jitter()
        cy += random_jitter()
        self._last = (cx, cy)
        if self.mode == "background":
            self._post(WM_MOUSEMOVE, 0, to_lparam(cx, cy))
            self.h.sleep(0.06, 0.05)
            return
        self._focus_if_needed()
        sx, sy = self.to_screen(cx, cy)
        self.h.move(sx, sy)

    def click(self, bx: float, by: float, button: str = "left", double: bool = False) -> None:
        self.move(bx, by)
        if self.mode == "background":
            down = WM_LBUTTONDOWN if button == "left" else WM_RBUTTONDOWN
            up = WM_LBUTTONUP if button == "left" else WM_RBUTTONUP
            flag = MK_LBUTTON if button == "left" else MK_RBUTTON
            cx, cy = self._last
            lp = to_lparam(cx, cy)
            for _ in range(2 if double else 1):
                self._post(down, flag, lp)
                time.sleep(0.045 + 0.04 * random.random())
                self._post(up, 0, lp)
                if double:
                    time.sleep(0.06 + 0.05 * random.random())
            return
        self._focus_if_needed()
        sx, sy = self.to_screen(*self._last)
        self.h.click(sx, sy, double=double, button=button)

    def wheel(self, bx: float, by: float, amount: int) -> None:
        """amount > 0 向上滚，一格 = 120。"""
        self.move(bx, by)
        delta = int(amount * 120)
        if self.mode == "background":
            # WM_MOUSEWHEEL 的 lParam 是屏幕坐标，这点和鼠标键消息不同
            cx, cy = self._last
            sx, sy = self.to_screen(cx, cy)
            lp = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
            self._post(WM_MOUSEWHEEL, ((delta & 0xFFFF) << 16), lp)
            return
        self._focus_if_needed()
        import pyautogui

        pyautogui.scroll(int(amount * 3))

    def key(self, name: str) -> None:
        vk = vk_of(name)
        if self.mode == "background":
            self._post(WM_KEYDOWN, vk, 0x00000001)
            time.sleep(0.04 + 0.03 * random.random())
            self._post(WM_KEYUP, vk, 0xC0000001)
            return
        self._focus_if_needed()
        self.h.key(name)

    def hotkey(self, combo) -> None:
        """组合键：接受 "ctrl+a" 或 ["ctrl", "shift", "a"]。"""
        names = combo.split("+") if isinstance(combo, str) else list(combo)
        names = [str(n).strip().lower() for n in names if str(n).strip()]
        if not names:
            return
        if self.mode == "background":
            vks = [vk_of(n) for n in names]
            for vk in vks:
                self._post(WM_KEYDOWN, vk, 0x00000001)
                time.sleep(0.02 + 0.02 * random.random())
            for vk in reversed(vks):
                self._post(WM_KEYUP, vk, 0xC0000001)
                time.sleep(0.02 + 0.02 * random.random())
            return
        self._focus_if_needed()
        import pyautogui

        pyautogui.hotkey(*names)

    def clear_and_type(self, text: str, size: int | None = None) -> None:
        """后台模式清空输入框再打字：PostMessage 改不了真实修饰键状态，Ctrl+A 不可靠，用退格。"""
        n = int(size or max(8, len(text) + 6))
        for _ in range(n):
            self.key("backspace")
        if text:
            self.type_text(text)

    def type_text(self, text: str) -> None:
        if not text:
            return
        if self.mode == "background":
            for ch in text:
                if ord(ch) > 127:
                    raise InputError("后台模式发不了中文，把任务改成前台模式，或改用粘贴")
                self._post(WM_CHAR, ord(ch), 0x00000001)
                time.sleep(0.03 + 0.02 * random.random())
            return
        self._focus_if_needed()
        self.h.type_text(text)

    def paste(self, text: str) -> None:
        """剪贴板粘贴：中文搜索词走这条路最稳。"""
        set_clipboard(text)
        if self.mode == "background":
            self._post(WM_KEYDOWN, 0x11, 0)      # Ctrl 按下
            self._post(WM_KEYDOWN, 0x56, 0)      # V
            time.sleep(0.05)
            self._post(WM_KEYUP, 0x56, 0)
            self._post(WM_KEYUP, 0x11, 0xC0000001)
            return
        self._focus_if_needed()
        import pyautogui

        pyautogui.hotkey("ctrl", "v")

    # ---------- 组合动作 ----------
    def drag(self, bx1: float, by1: float, bx2: float, by2: float, steps: int = 8) -> None:
        self.move(bx1, by1)
        cx1, cy1 = self._last
        cx2, cy2 = self.to_client(bx2, by2)
        if self.mode == "background":
            self._post(WM_LBUTTONDOWN, MK_LBUTTON, to_lparam(cx1, cy1))
            for i in range(1, steps + 1):
                x = int(cx1 + (cx2 - cx1) * i / steps)
                y = int(cy1 + (cy2 - cy1) * i / steps)
                self._post(WM_MOUSEMOVE, MK_LBUTTON, to_lparam(x, y))
                time.sleep(0.02 + 0.01 * random.random())
            self._post(WM_LBUTTONUP, 0, to_lparam(cx2, cy2))
            return
        self._focus_if_needed()
        import pyautogui

        sx1, sy1 = self.to_screen(cx1, cy1)
        sx2, sy2 = self.to_screen(cx2, cy2)
        self.h.move(sx1, sy1)
        pyautogui.mouseDown()
        self.h.move(sx2, sy2)
        pyautogui.mouseUp()


def random_jitter() -> int:
    r = random.random()
    if r < 0.55:
        return 0
    return 1 if r < 0.78 else -1


def for_window(win: dict, mode: str = "background", base=(1920, 1080), human=None) -> Backend:
    if not win or not win.get("hwnd"):
        raise InputError("没有找到游戏窗口")
    return Backend(win["hwnd"], mode=mode, base=base, human=human)
