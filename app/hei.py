"""防黑屋策略包。

参考 BV1q5Jg6GEwB 讲的「黑屋局」思路与本项目的风控闸门，把两类手段分成两层：

* 行为层（一直在跑，不可关）——不读内存、不注入、不发协议包；输入走 PostMessage 或拟人轨迹；
  动作间隔带随机；作息跟活跃时段；认不出界面就停。
* 额度层（可开关）——每日实现收益上限、每日成交笔数上限、单日在线时长，
  默认全关（用户要在面板里自己开），开了超限就不下单。

面板上的「异常指数」只是把今日行为分布摊开给人看，不是游戏内的判定。
"""
from __future__ import annotations

import datetime as dt
import time

from . import config, db

DAY = 86400


def _day_start(ts: float | None = None) -> int:
    ts = time.time() if ts is None else ts
    t = dt.datetime.fromtimestamp(ts)
    return int(t.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def limits() -> dict:
    cfg = config.get("hei") or {}
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "daily_profit_cap": float(cfg.get("daily_profit_cap") or 0),
        "daily_trade_cap": int(cfg.get("daily_trade_cap") or 0),
        "daily_minutes_cap": int(cfg.get("daily_minutes_cap") or 0),
        "preset": cfg.get("preset") or "standard",
    }


def stats() -> dict:
    start = _day_start()
    rows = db.q("SELECT side, qty, price, fee, pnl, ts FROM trades WHERE ts>=?", (start,))
    trades = len(rows)
    realized = sum(float(r["pnl"] or 0) for r in rows if r["side"] == "sell")
    fee = sum(float(r["fee"] or 0) for r in rows)
    hourly = [0] * 24
    for r in rows:
        h = dt.datetime.fromtimestamp(int(r["ts"])).hour
        hourly[h] += 1
    return {
        "trades": trades,
        "realized": round(realized, 2),
        "fee": round(fee, 2),
        "hourly": hourly,
        "start": start,
    }


def status() -> dict:
    lim = limits()
    st = stats()
    hit = []
    if lim["enabled"]:
        if lim["daily_profit_cap"] and st["realized"] >= lim["daily_profit_cap"]:
            hit.append("今日已赚 %.0f，达到上限 %.0f" % (st["realized"], lim["daily_profit_cap"]))
        if lim["daily_trade_cap"] and st["trades"] >= lim["daily_trade_cap"]:
            hit.append("今日成交 %d 笔，达到上限 %d" % (st["trades"], lim["daily_trade_cap"]))
    peak = max(st["hourly"]) if st["hourly"] else 0
    spread = sum(1 for v in st["hourly"] if v > 0)
    # 越集中在少数小时里猛干，越像脚本；这里只做提示，不拦
    score = 0
    if st["trades"]:
        score = min(100, int(peak * 100 / max(1, st["trades"]) * (1.0 if spread <= 1 else 0.6)))
    return {
        "limits": lim,
        "today": {k: st[k] for k in ("trades", "realized", "fee", "hourly")},
        "hit": hit,
        "blocked": bool(hit),
        "concentration": score,
        "advice": _advice(st, lim),
    }


def _advice(st: dict, lim: dict) -> list[str]:
    out = []
    if st["trades"] > 40:
        out.append("今天成交 %d 笔，节奏偏密，建议把倒卖间隔拉到 30 分钟以上" % st["trades"])
    busy = [i for i, v in enumerate(st["hourly"]) if v > 0]
    if busy and len(busy) <= 2 and st["trades"] > 10:
        out.append("动作集中在 %s 点，真人不会这么齐，建议把任务起跑时间随机错开" % "、".join(str(h) for h in busy))
    if not lim["enabled"]:
        out.append("收益与笔数上限现在是关的，想更稳就在上面打开")
    if not out:
        out.append("今天的节奏看着正常，继续保持")
    return out


def gate() -> tuple[bool, str]:
    """下单前的额度闸门。"""
    lim = limits()
    if not lim["enabled"]:
        return True, ""
    st = stats()
    if lim["daily_profit_cap"] and st["realized"] >= lim["daily_profit_cap"]:
        return False, "今日实现收益已达上限 %.0f，按防黑屋设置不再下单" % lim["daily_profit_cap"]
    if lim["daily_trade_cap"] and st["trades"] >= lim["daily_trade_cap"]:
        return False, "今日成交已达 %d 笔上限，按防黑屋设置不再下单" % lim["daily_trade_cap"]
    return True, ""


def patch(payload: dict) -> dict:
    cur = dict(config.get("hei") or {})
    for key in ("enabled", "daily_profit_cap", "daily_trade_cap", "daily_minutes_cap", "preset"):
        if key in payload:
            cur[key] = payload[key]
    config.patch({"hei": cur})
    return limits()
