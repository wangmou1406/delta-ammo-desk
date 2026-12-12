# -*- coding: utf-8 -*-
"""打法引擎：把 8 支倒子弹教学里的规则，翻译成可执行的三件事——打标签、定卖价、定时段。

两种打法（用户选择「两种都要，按评分与预测自动分」）：

  day  日抛   吃「现价 → 近期最高价」这一段价差，当天买入、当晚挂卖。
              依据：moligod 日抛教程「只需看当前价格距离最高价是否有可观的利润空间，
              一般 1 发赚 100 以上才值得日抛」「买完直接设置好价格上架，尽量 200 发一组」；
              焚决「凌晨补货、价格 550 以下无脑入」；入门篇「晚上 20–22 点看机会卖，
              不要随便降档位卖，否则跟风砸价」。
  hold 囤货   只在超跌且预测转正时进，按成本上浮固定比例挂卖，拿几天到两周。
              依据：信息差「每天稳定 150–200 万，大仓位满仓也只能吃 800 万」；
              不进图「卖价按进货价 /0.87（约 +15%）挂」「建议周四下午两点开始卖」。

判定输入全部来自现有数据（现价、近 24h 最高、30 日分位与涨幅、净利率、评分、
7 日预测方向与置信度），不引入新的外部依赖。
"""
from __future__ import annotations

import time
from datetime import datetime, time as dtime
from typing import Any

from . import config

DAY = "day"
HOLD = "hold"
WATCH = "watch"

LABELS = {DAY: "日抛", HOLD: "囤货", WATCH: "—"}

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "day": {
        "min_space_pct": 15.0,      # 现价到 24h 最高的空间低于这个不做
        "min_unit_profit": 100,     # 单发绝对价差（哈夫币），视频里的经验门槛
        "min_grade": 2,
        "max_grade": 4,             # 5 级/金弹流动性差，不做日抛
        "batch": 200,               # 一组 200 发，正好占 200 格背包
        "buy_window": ["00:00", "09:00"],   # 凌晨补货时段
        "sell_window": ["20:00", "22:00"],  # 晚间成交高峰
        "sell_off_high_pct": 3.0,   # 挂价 = 近期最高价往下让 3%，不贴最高价排队
        "stop_pct": 8.0,            # 跌破成本 8% 就走，日抛不留过夜雷
        "max_hold_hours": 30,       # 视频里「卖不掉第二天再卖」，超 30 小时按现价让价离场
    },
    "hold": {
        "min_drop_pct": 12.0,       # 30 日跌幅门槛（超跌才囤）
        "min_net_pct": 16.0,        # 扣税后净利空间
        "min_grade": 3,
        "target_pct": 15.0,         # 成本上浮 15%（约等于 /0.87 挂单）
        "max_days": 15,
        "max_capital": 8000000,     # 满仓容量上限，超过就吃不下
        "sell_window": ["14:00", "22:00"],
        "stop_pct": 10.0,           # 囤货给更宽的止损，避免被日内噪声扫出去
    },
}


def cfg() -> dict:
    """取配置里的 strategy 段，缺项用 DEFAULTS 补齐。"""
    raw = config.get("strategy", {}) or {}
    out = {}
    for k, v in DEFAULTS.items():
        if isinstance(v, dict):
            merged = dict(v)
            merged.update(raw.get(k) or {})
            out[k] = merged
        else:
            out[k] = raw.get(k, v)
    return out


# ------------------------------------------------------------------ 小工具

def _f(x, default=0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if v == v and abs(v) != float("inf") else default


def _hm(s: str) -> dtime:
    try:
        h, m = str(s).split(":")
        return dtime(int(h), int(m))
    except Exception:
        return dtime(0, 0)


def in_window(win, ts: int | None = None) -> bool:
    """判断时刻是否落在 [起, 止] 窗口内，支持跨夜（如 22:00–02:00）。"""
    if not win or len(win) != 2:
        return True
    now = datetime.fromtimestamp(ts or time.time()).time()
    a, b = _hm(win[0]), _hm(win[1])
    if a <= b:
        return a <= now <= b
    return now >= a or now <= b


def _window_label(win) -> str:
    if not win or len(win) != 2:
        return "全天"
    return f"{win[0]}–{win[1]}"


# ------------------------------------------------------------------ 判定

def from_board(b: dict, pred: dict | None = None) -> dict:
    """把行情板一行 + 预测结果拼成 judge 的入参。

    scan（选品）与 /api/board（看板列）都走这里，避免两处字段口径不一。
    """
    pr = pred or {}
    return {
        "price": b.get("price"),
        "hi24": b.get("hi24"),
        "hi_ref": b.get("hi_ref"),
        "pctile30": b.get("pctile30"),
        "chg30": b.get("chg30"),
        "grade": b.get("grade") or 0,
        "net_pct": b.get("net_pct"),
        "score": b.get("score"),
        "pred_dir": pr.get("direction"),
        "pred_exp": pr.get("exp_pct"),
        "pred_conf": pr.get("confidence"),
        "safe_sell": b.get("sell_ref"),
        "worth_buy": b.get("buy_ref"),
    }


def judge(v: dict, c: dict | None = None) -> dict:
    """给一个品种打打法标签。

    v 需要的键：price, hi24, pctile30, chg30, grade, net_pct, score,
                pred_dir, pred_exp, pred_conf, safe_sell, worth_buy
    返回：style / style_label / reasons / buy_price / sell_price / batch / 时段提示
    """
    c = c or cfg()
    d, h = c["day"], c["hold"]

    price = _f(v.get("price"))
    # 空间基准：调用方给的 hi_ref（近期最高）优先，没有就退到近 24h 最高
    hi24 = _f(v.get("hi_ref")) or _f(v.get("hi24")) or price
    grade = int(_f(v.get("grade"), 0))
    net = _f(v.get("net_pct"))
    chg30 = _f(v.get("chg30"))
    pct = _f(v.get("pctile30"), 50)
    pred_dir = str(v.get("pred_dir") or "flat")
    pred_exp = _f(v.get("pred_exp"))
    pred_conf = _f(v.get("pred_conf"))
    safe_sell = _f(v.get("safe_sell"))

    space_abs = max(0.0, hi24 - price)
    space_pct = (space_abs / price * 100.0) if price > 0 else 0.0

    day_hit, day_why = False, []
    if price <= 0:
        day_why.append("没有有效现价")
    else:
        if grade and not (int(d["min_grade"]) <= grade <= int(d["max_grade"])):
            day_why.append(f"{grade} 级不在日抛区间（{d['min_grade']}–{d['max_grade']} 级）")
        elif space_pct < float(d["min_space_pct"]):
            day_why.append(f"离近期最高只有 {space_pct:.1f}%，不到 {d['min_space_pct']:.0f}%")
        elif space_abs < float(d["min_unit_profit"]):
            day_why.append(f"单发只差 {space_abs:.0f}，不到 {d['min_unit_profit']:.0f}")
        elif net < 5:
            day_why.append("扣税后几乎没空间")
        else:
            day_hit = True
            day_why.append(f"离近期最高 {space_pct:.1f}%（单发 {space_abs:.0f}）")

    hold_hit, hold_why = False, []
    if chg30 > -float(h["min_drop_pct"]):
        hold_why.append(f"30 日只跌 {abs(chg30):.1f}%，没到 {h['min_drop_pct']:.0f}% 的超跌线")
    elif net < float(h["min_net_pct"]):
        hold_why.append(f"净利空间 {net:.1f}%，不到 {h['min_net_pct']:.0f}%")
    elif grade and grade < int(h["min_grade"]):
        hold_why.append(f"{grade} 级太低，囤货只做 {h['min_grade']} 级以上")
    elif pred_dir == "down" and pred_conf >= 40:
        hold_why.append("预测还在往下走，先不接")
    else:
        hold_hit = True
        hold_why.append(f"30 日跌 {abs(chg30):.1f}%、净利 {net:.1f}%、预测{pred_dir}")

    if not c.get("enabled", True):
        return _result(WATCH, "打法已关闭", ["设置里关掉了双打法"], price, v, c, space_pct)

    style = WATCH
    if day_hit and hold_hit:
        # 两个都成立：短期预测向上就做周转更快的日抛，否则按超跌深度做囤货
        style = DAY if (pred_dir == "up" or pred_exp > 0) else HOLD
    elif day_hit:
        style = DAY
    elif hold_hit:
        style = HOLD

    reasons = (day_why if style == DAY else hold_why) if style != WATCH else (day_why + hold_why)
    return _result(style, None, reasons, price, v, c, space_pct, hi24, space_abs)


def _result(style, note, reasons, price, v, c, space_pct, hi24=None, space_abs=0.0) -> dict:
    d, h = c["day"], c["hold"]
    hi24 = hi24 if hi24 else _f(v.get("hi_ref")) or _f(v.get("hi24")) or price
    safe_sell = _f(v.get("safe_sell"))
    buy = price
    batch = 0
    sell = 0.0
    if style == DAY:
        batch = int(d["batch"])
        # 挂价：从近期最高往下让 1–2 档，但不低于现价（砸价会引来跟风抛售）
        raw = hi24 * (1 - float(d["sell_off_high_pct"]) / 100.0)
        sell = max(price * 1.03, raw)
        # 稳妥卖价通常比近期最高还高，只有它落在「现价之上、让价之后」才采用，
        # 否则等于把单子挂在最高价，等不到人接。
        if safe_sell and price * 1.03 < safe_sell < raw:
            sell = safe_sell
        sell = min(sell, hi24)
    elif style == HOLD:
        batch = int(h.get("batch") or 200)
        sell = buy * (1 + float(h["target_pct"]) / 100.0)
        if safe_sell > sell:
            sell = safe_sell
    return {
        "style": style,
        "style_label": LABELS.get(style, "—"),
        "style_note": note or "",
        "reasons": [r for r in reasons if r][:4],
        "space_pct": round(space_pct, 1),
        "space_abs": round(space_abs, 1),
        "hi24": round(hi24, 1),
        "hi_ref": round(hi24, 1),
        "buy_price": round(buy, 1),
        "sell_price": round(sell, 1) if sell else 0.0,
        "batch": batch,
        "buy_window": list(d["buy_window"]) if style == DAY else ["00:00", "24:00"],
        "buy_window_label": _window_label(d["buy_window"]) if style == DAY else "全天",
        "sell_window": list(d["sell_window"] if style == DAY else h["sell_window"]),
        "sell_window_label": _window_label(d["sell_window"] if style == DAY else h["sell_window"]),
        "hold_days": int(h["max_days"]) if style == HOLD else 0,
        "in_buy_window": in_window(d["buy_window"]) if style == DAY else True,
        "in_sell_window": in_window(d["sell_window"] if style == DAY else h["sell_window"]),
        "target_pct": float(h["target_pct"]) if style == HOLD else None,
    }


def summary(rows: list[dict]) -> dict:
    """把一批已打标签的行汇总成看板统计。"""
    day = [r for r in rows if r.get("style") == DAY]
    hold = [r for r in rows if r.get("style") == HOLD]
    space = [r.get("space_pct") or 0 for r in day]
    return {
        "day": len(day),
        "hold": len(hold),
        "watch": len([r for r in rows if r.get("style") == WATCH]),
        "avg_space": round(sum(space) / len(space), 1) if space else 0.0,
        "best": sorted(day, key=lambda x: -(x.get("space_pct") or 0))[:3],
    }
