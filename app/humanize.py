# -*- coding: utf-8 -*-
"""拟人化输入层。

GTImaster 的做法是「截图 + OCR + 拟人键鼠」，不碰内存、不注入、不发协议包，
所以 ACE 在协议层拿不到特征。这里把它拆细成可调参数，让每次点击的
落点、加速度曲线、按压时长、停顿都带随机量，避免出现「机器指纹」：
连续 N 次点击间隔完全相同、每次落点像素级一致，才是真正容易被判定的特征。
"""
from __future__ import annotations

import math
import random
import time

try:
    import pyautogui
    pyautogui.FAILSAFE = True          # 鼠标甩到左上角立刻停，保命
    pyautogui.PAUSE = 0.0              # 停顿由本模块自己控制
except Exception:                       # 无显示器/未安装时仍可导入用于模拟盘
    pyautogui = None

from . import config


def _cfg() -> dict:
    return config.load().get("risk", {})


class Human:
    """一次会话内维护疲劳度：越到后面手越慢，和真人一致。"""

    def __init__(self) -> None:
        r = _cfg()
        self.jitter = float(r.get("jitter", 2.0))
        self.base_click_delay = float(r.get("human_click", 0.12))
        self.fatigue = float(r.get("fatigue", 0.02))
        self.energy = 1.0
        self.actions = 0
        self.session_start = time.time()
        self._last_move = (0, 0)

    # ---------- 基础拟人动作 ----------
    def _fatigue_scale(self) -> float:
        return 1.0 + (1.0 - self.energy) * 0.8 + self.fatigue * min(self.actions, 400) / 100.0

    def sleep(self, base: float, spread: float = 0.12) -> None:
        t = max(0.0, base * self._fatigue_scale() + random.uniform(0, spread))
        time.sleep(t)

    def move(self, x: int, y: int) -> None:
        """三段贝塞尔曲线，中途有轻微过冲，收尾做 1-3px 微调。"""
        if pyautogui is None:
            return
        sx, sy = self._last_move
        if sx == 0 and sy == 0:
            sx, sy = pyautogui.position()
        jx = x + random.randint(-int(self.jitter), int(self.jitter))
        jy = y + random.randint(-int(self.jitter), int(self.jitter))
        # 控制点：让轨迹带一点弧度，不是直线
        cx1 = sx + (jx - sx) * random.uniform(0.2, 0.4) + random.uniform(-60, 60)
        cy1 = sy + (jy - sy) * random.uniform(0.2, 0.4) + random.uniform(-60, 60)
        cx2 = sx + (jx - sx) * random.uniform(0.6, 0.8) + random.uniform(-30, 30)
        cy2 = sy + (jy - sy) * random.uniform(0.6, 0.8) + random.uniform(-30, 30)
        steps = random.randint(18, 34)
        duration = random.uniform(0.09, 0.26) * self._fatigue_scale()
        t0 = time.time()
        for i in range(1, steps + 1):
            t = i / steps
            e = t * t * (3 - 2 * t)          # smoothstep，起停更自然
            px = (1 - e) ** 3 * sx + 3 * (1 - e) ** 2 * e * cx1 + 3 * (1 - e) * e ** 2 * cx2 + e ** 3 * jx
            py = (1 - e) ** 3 * sy + 3 * (1 - e) ** 2 * e * cy1 + 3 * (1 - e) * e ** 2 * cy2 + e ** 3 * jy
            pyautogui.moveTo(int(px), int(py), _pause=False)
            target = duration * t
            drift = target - (time.time() - t0)
            if drift > 0:
                time.sleep(drift * random.uniform(0.6, 1.0))
        # 落点微调
        pyautogui.moveTo(jx + random.randint(-1, 1), jy + random.randint(-1, 1), _pause=False)
        self._last_move = (jx, jy)

    def click(self, x: int, y: int, double: bool = False, button: str = "left") -> None:
        if pyautogui is None:
            self.actions += 1
            return
        self.move(x, y)
        self.sleep(0.04, 0.06)                                   # 手停下再按
        hold = random.uniform(0.045, 0.115) * self._fatigue_scale()
        pyautogui.mouseDown(button=button)
        time.sleep(hold)
        pyautogui.mouseUp(button=button)
        self.actions += 1
        self.energy = max(0.55, self.energy - random.uniform(0.0008, 0.0022))
        if double:
            self.sleep(0.06, 0.05)
            pyautogui.click(button=button)
        self.sleep(self.base_click_delay, 0.1)

    def press(self, key: str, hold: float | None = None) -> None:
        if pyautogui is None:
            return
        pyautogui.keyDown(key)
        time.sleep(hold if hold is not None else random.uniform(0.04, 0.13))
        pyautogui.keyUp(key)
        self.actions += 1
        self.sleep(0.05, 0.08)

    def type_text(self, text: str) -> None:
        """逐字输入，字符间隔呈正态分布，偶尔多停一下像在确认。"""
        if pyautogui is None:
            return
        for ch in text:
            pyautogui.write(ch)
            d = abs(random.gauss(0.075, 0.035))
            time.sleep(max(0.02, min(0.3, d)))
            if random.random() < 0.06:
                time.sleep(random.uniform(0.15, 0.45))

    def wheel(self, amount: int) -> None:
        if pyautogui is None:
            return
        for _ in range(abs(amount)):
            pyautogui.scroll(1 if amount > 0 else -1)
            time.sleep(random.uniform(0.03, 0.09))

    # ---------- 人类行为特征 ----------
    def reading_pause(self, items: int = 3) -> None:
        """像在核对价格那样停一下，行数越多停越久。"""
        self.sleep(0.35 + items * random.uniform(0.18, 0.55), 0.4)

    def think_pause(self) -> None:
        """决策前的停顿：0.8-3.2 秒，偶尔更长。"""
        self.sleep(random.uniform(0.8, 3.2), 1.2)

    def micro_break(self) -> None:
        r = _cfg()
        lo, hi = (r.get("break_seconds") or [90, 420])[:2]
        time.sleep(random.uniform(float(lo), float(hi)))

    def rectify(self) -> None:
        """卡界面时用 esc/空格 复位，抄 GTImaster 的思路。"""
        if pyautogui is None:
            return
        pyautogui.press("esc")
        time.sleep(random.uniform(0.4, 0.9))
        pyautogui.press("space")
        time.sleep(random.uniform(0.3, 0.7))


_h: Human | None = None


def human() -> Human:
    global _h
    if _h is None:
        _h = Human()
    return _h


def reset() -> None:
    global _h
    _h = Human()
