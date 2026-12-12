# -*- coding: utf-8 -*-
"""倒卖决策引擎：从行情板挑标的、算仓位、定卖价、记账。

盈亏口径：买入按含滑点的成交价计成本；卖出扣交易行手续费（默认 5%）。
所有数字都写进 trades / positions，前端直接读，不重复计算。
"""
from __future__ import annotations

import time
from typing import Any

from . import config, db, hei, market


def _fee(amount: float) -> float:
    return amount * float(config.get("tax.sell_fee_pct", 5.0)) / 100.0


def scan(min_score: float = 60.0, cfg: dict | None = None) -> list[dict]:
    """返回候选标的，并按「打法」分开过滤。

    日抛（day）看现价到近 24h 最高价的空间，评分低也允许，因为赚的是当天的价差；
    囤货（hold）沿用原来的稳健门槛（评分、净利率、信号都要过）。
    打法判定见 app/strategy.py，规则来自 8 支倒子弹教学。
    """
    from . import predict, strategy

    cfg = cfg or config.load()
    f = cfg["flip"]
    fee = float(cfg["tax"]["sell_fee_pct"])
    board = market.quote_board(fee)
    try:
        preds = {r.get("item_id"): r for r in predict.board(7) if r.get("ok")}
    except Exception:
        preds = {}

    out = []
    for b in board:
        if b["qty"] > 0:
            continue
        grade = b["grade"] or 0
        if f["min_grade"] and grade < f["min_grade"]:
            continue
        if f["max_grade"] and grade > f["max_grade"]:
            continue
        pr = preds.get(b["id"]) or {}
        tag = strategy.judge(strategy.from_board(b, pr))
        style = tag["style"]
        if style == strategy.WATCH:
            continue
        if style == strategy.DAY:
            # 日抛：只要扣税后还有空间就参与，评分/信号不作为硬门槛
            if (b["net_pct"] or 0) < 5:
                continue
        else:
            if (b["score"] or 0) < min_score:
                continue
            if (b["net_pct"] or 0) < f["min_profit_pct"]:
                continue
            if f["only_signal_buy"] and b["signal"] not in ("buy", "strong_buy"):
                continue
        buy = b["buy_ref"] or b["price"]
        sell = tag["sell_price"] or b["sell_ref"] or b["price"] * 1.1
        if buy <= 0:
            continue
        unit_profit = sell - buy - _fee(sell)
        if unit_profit <= 0:
            continue
        if style == strategy.HOLD and unit_profit < f["min_profit_abs"]:
            continue
        cap = int(f["max_qty_per_item"])
        if style == strategy.DAY:
            qty = int(min(cap, tag["batch"] or 200, max(10, f["budget_per_cycle"] // 5 // buy)))
        else:
            qty = int(min(cap, max(10, f["budget_per_cycle"] // 5 // buy)))
        cost = buy * qty
        out.append({
            "id": b["id"],
            "item_id": b.get("item_id"),
            "name": b["name"],
            "grade": b["grade"],
            "caliber": b["caliber"],
            "price": b["price"],
            "buy_price": round(buy, 1),
            "sell_price": round(sell, 1),
            "qty": qty,
            "cost": round(cost, 0),
            "unit_profit": round(unit_profit, 1),
            "total_profit": round(unit_profit * qty, 0),
            "roi_pct": round(unit_profit / buy * 100, 1),
            "score": b["score"],
            "signal": b["signal"],
            "signal_label": b["signal_label"],
            "pctile30": b["pctile30"],
            "chg30": b.get("chg30"),
            "hi24": b.get("hi24"),
            "space_pct": tag["space_pct"],
            "style": style,
            "style_label": tag["style_label"],
            "batch": tag["batch"],
            "buy_window": tag["buy_window"],
            "sell_window": tag["sell_window"],
            "hold_days": tag["hold_days"],
            "in_buy_window": tag["in_buy_window"],
            "reasons": tag["reasons"],
        })
    # 按预期净利润排序，但给两种打法都留位置：日抛周转快、囤货吃超跌，
    # 全是日抛或全是囤货都不符合「按评分与预测自动分」的设定。
    out.sort(key=lambda x: -x["total_profit"])
    cap = int(f["max_items_per_cycle"])
    top = out[:cap]
    if cap >= 2 and top:
        has_hold = any(r["style"] == strategy.HOLD for r in top)
        has_day = any(r["style"] == strategy.DAY for r in top)
        if not has_hold:
            pool = [r for r in out[cap:] if r["style"] == strategy.HOLD]
            if pool:
                top[-1] = pool[0]
        elif not has_day:
            pool = [r for r in out[cap:] if r["style"] == strategy.DAY]
            if pool:
                top[-1] = pool[0]
    top.sort(key=lambda x: (0 if x["style"] == strategy.DAY else 1, -x["total_profit"]))
    return top


def buy(item_id: int, qty: int, price: float, target: float | None = None,
        broker: Any = None, note: str = "", style: str | None = None) -> dict:
    """下单买入：实盘由 broker 执行，模拟盘直接按价成交。"""
    allowed, why = hei.gate()
    if not allowed:
        db.add_run("flip", "fail", why)
        return {"ok": False, "error": why}
    mode = config.get("mode", "paper")
    if broker is not None:
        res = broker.buy(item_id, qty, price)
        if not res.get("ok"):
            db.add_run("flip", "fail", f"买入失败 {item_id}: {res.get('error')}")
            return res
        price = res.get("filled_price", price)
    fee = 0.0
    cost = price * qty + fee
    acc = db.account()
    if acc["balance"] < cost:
        return {"ok": False, "error": f"余额不足：需要 {cost:.0f}，可用 {acc['balance']:.0f}"}
    db.set_balance(acc["balance"] - cost)
    db.add_position(item_id, qty, price, target, style)
    db.add_trade(item_id, "buy", qty, price, fee, None, mode, note)
    db.add_run("flip", "ok", f"买入 {qty} 发 @ {price:.0f}")
    return {"ok": True, "filled_price": price, "cost": cost}


def sell(item_id: int, qty: int, price: float, broker: Any = None, note: str = "") -> dict:
    mode = config.get("mode", "paper")
    pos = db.position(item_id)
    if not pos or pos["qty"] < qty:
        return {"ok": False, "error": "持仓不足"}
    if broker is not None:
        res = broker.sell(item_id, qty, price)
        if not res.get("ok"):
            db.add_run("flip", "fail", f"卖出失败 {item_id}: {res.get('error')}")
            return res
        price = res.get("filled_price", price)
    gross = price * qty
    fee = _fee(gross)
    pnl = (price - pos["avg_cost"]) * qty - fee
    db.set_balance(db.account()["balance"] + gross - fee)
    db.reduce_position(item_id, qty)
    db.add_trade(item_id, "sell", qty, price, fee, pnl, mode, note)
    db.add_run("flip", "ok", f"卖出 {qty} 发 @ {price:.0f}，盈亏 {pnl:+.0f}")
    return {"ok": True, "filled_price": price, "pnl": pnl}


def manage_positions(cfg: dict | None = None, broker: Any = None) -> list[dict]:
    """持仓管理：日抛按当天的价差与隔夜时限走，囤货按目标价与宽止损走。

    日抛只在卖出时段（视频里 20–22 点成交最活跃）挂单，到价就走；过 max_hold_hours
    还没卖掉就按现价让 1% 离场——视频里「卖不掉第二天再卖」，不留成囤货。
    囤货不参与日内择时，到目标价止盈，跌破 stop_pct 止损。
    """
    from . import strategy

    cfg = cfg or config.load()
    f = cfg["flip"]
    sc = strategy.cfg()
    fee = float(cfg["tax"]["sell_fee_pct"])
    board = {b["id"]: b for b in market.quote_board(fee)}
    now = int(time.time())
    actions = []
    for p in db.positions():
        b = board.get(p["item_id"])
        if not b:
            continue
        price = b["price"] or 0
        qty = int(p["qty"])
        style = p.get("style") or strategy.HOLD
        avg = p["avg_cost"] or price
        target = p["target"] or b["sell_ref"] or price * 1.1
        held_h = (now - (p["opened_at"] or now)) / 3600.0
        if style == strategy.DAY:
            d = sc["day"]
            stop = avg * (1 - float(d["stop_pct"]) / 100.0)
            if price <= stop:
                actions.append(sell(p["item_id"], qty, price, broker,
                                    f"日抛止损（跌破成本 {d['stop_pct']:.0f}%）"))
            elif f["sell_on_target"] and price >= target * 0.98 and strategy.in_window(d["sell_window"]):
                actions.append(sell(p["item_id"], qty, max(price, target * 0.98), broker, "日抛到价卖出"))
            elif held_h >= float(d["max_hold_hours"]):
                actions.append(sell(p["item_id"], qty, price * 0.99, broker,
                                    f"日抛持有 {held_h:.0f} 小时没成交，让价离场"))
            continue
        h = sc["hold"]
        stop = avg * (1 - float(h["stop_pct"]) / 100.0)
        if f["sell_on_target"] and price >= target:
            actions.append(sell(p["item_id"], qty, price, broker, "到达目标价"))
        elif price <= stop:
            actions.append(sell(p["item_id"], qty, price, broker,
                                f"触发止损（跌破成本 {h['stop_pct']:.0f}%）"))
    return actions


def run_cycle(broker: Any = None, cfg: dict | None = None) -> dict:
    """一次完整的倒卖循环：先止盈/止损，再用剩余预算开新仓。"""
    cfg = cfg or config.load()
    if not cfg["flip"]["enabled"]:
        return {"ok": False, "error": "倒卖未启用"}
    closed = manage_positions(cfg, broker)

    budget = float(cfg["flip"]["budget_per_cycle"])
    opened = []
    for c in scan(cfg=cfg):
        if budget < c["cost"]:
            continue
        qty = min(c["qty"], int(budget // c["buy_price"]))
        if qty < 10:
            continue
        r = buy(c["id"], qty, c["buy_price"], c["sell_price"], broker, "自动开仓",
                style=c.get("style"))
        if r.get("ok"):
            opened.append({**c, "qty": qty})
            budget -= r.get("cost", 0)
    msg = f"平仓 {len(closed)} 笔，开仓 {len(opened)} 笔"
    db.add_run("flip", "ok", msg, {"opened": len(opened), "closed": len(closed)})
    return {"ok": True, "opened": opened, "closed": closed, "message": msg}


def run_watch(broker: Any = None) -> dict:
    """跑一遍「自动倒子弹」名单：到买入价建仓，到卖出价清仓。

    名单来自详情页点「加入自动倒子弹」，一条品种只有一行，重复加入只更新参数。
    """
    rows = db.watch_all()
    if not rows:
        return {"ok": True, "checked": 0, "actions": [], "message": "名单是空的"}
    fee_pct = config.get("tax.sell_fee_pct", 5.0)
    board = {b["id"]: b for b in market.quote_board(fee_pct)}
    pos = {p["item_id"]: p for p in db.positions()}
    acts: list[dict] = []
    for w in rows:
        if not w.get("enabled"):
            continue
        b = board.get(w["item_id"])
        if not b:
            continue
        px = float(b.get("price") or 0)
        if px <= 0:
            continue
        name = b.get("name") or str(w["item_id"])
        p = pos.get(w["item_id"])
        if p and p["qty"] > 0:
            target = float(w.get("sell") or 0)
            if target > 0 and px >= target * 0.995:
                res = sell(w["item_id"], p["qty"], px, broker, "自动倒子弹到价卖出")
                if res.get("ok"):
                    db.watch_touch(w["item_id"], f"已卖出 @{px:.0f}")
                acts.append({"name": name, "action": "sell", **res})
            continue
        buy_at = float(w.get("buy") or 0)
        if buy_at > 0 and px <= buy_at * 1.005:
            qty = int(w.get("qty") or 0) or 200
            res = buy(w["item_id"], qty, px, w.get("sell"), broker,
                      "自动倒子弹建仓", style=w.get("style"))
            if res.get("ok"):
                db.watch_touch(w["item_id"], f"已建仓 @{px:.0f}")
            acts.append({"name": name, "action": "buy", **res})
    msg = f"自动倒子弹检查 {len(rows)} 个品种，动作 {len(acts)} 笔"
    db.add_run("watch", "ok", msg, {"acts": acts[:20]})
    return {"ok": True, "checked": len(rows), "actions": acts, "message": msg}
