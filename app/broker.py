# -*- coding: utf-8 -*-
"""下单适配层：模拟盘和实盘同一套接口。

模拟盘按行情价加一点滑点成交，用来跑通全部逻辑、回测策略；
实盘把请求翻译成游戏内操作，全程受 guard 约束。
"""
from __future__ import annotations

import random

from . import config, db, market


class Broker:
    name = "base"

    def buy(self, item_id: int, qty: int, price: float) -> dict:
        raise NotImplementedError

    def sell(self, item_id: int, qty: int, price: float) -> dict:
        raise NotImplementedError

    def craft(self, recipe: dict) -> dict:
        raise NotImplementedError


class PaperBroker(Broker):
    """模拟盘：成交价带 0~0.5% 滑点，其余与实盘一致地记账。"""

    name = "paper"

    def _slip(self, price: float, side: str) -> float:
        k = random.uniform(0.0, 0.005)
        return round(price * (1 + k) if side == "buy" else price * (1 - k), 1)

    def buy(self, item_id: int, qty: int, price: float) -> dict:
        return {"ok": True, "filled_price": self._slip(price, "buy"), "broker": self.name}

    def sell(self, item_id: int, qty: int, price: float) -> dict:
        return {"ok": True, "filled_price": self._slip(price, "sell"), "broker": self.name}

    def craft(self, recipe: dict) -> dict:
        return {"ok": True, "broker": self.name}


class GameBroker(Broker):
    """实盘：转给 game 模块，异常一律 fail-closed。"""

    name = "game"

    def __init__(self) -> None:
        from . import game
        self.game = game
        self.client = game.client()

    def buy(self, item_id: int, qty: int, price: float) -> dict:
        row = db.q1("SELECT name FROM items WHERE id=?", (item_id,))
        if not row:
            return {"ok": False, "error": "未知物品"}
        try:
            return self.client.buy(row["name"], qty, price)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def sell(self, item_id: int, qty: int, price: float) -> dict:
        row = db.q1("SELECT name FROM items WHERE id=?", (item_id,))
        if not row:
            return {"ok": False, "error": "未知物品"}
        try:
            return self.client.sell(row["name"], qty, price)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def craft(self, recipe: dict) -> dict:
        try:
            return self.client.craft(recipe)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def get_broker() -> Broker | None:
    mode = config.get("mode", "paper")
    if mode == "live":
        return GameBroker()
    return PaperBroker()


def get_craft_broker() -> Broker | None:
    """特勤处单独开真机：界面标定好了就打开 craft.live，倒卖仍按全局 mode 走。"""
    if config.get("mode", "paper") == "live" or config.get("craft.live", False):
        return GameBroker()
    return PaperBroker()
