# -*- coding: utf-8 -*-
"""积木式自动化流程：Scratch 风格的块序列 + 顺序执行引擎。

一个流程 = 一组有序的「积木」。每块读自己的参数，操作共享上下文 ctx，
返回 {ok, msg}；任何一块返回 ok=False 就中断整个流程并写 runs 日志。
积木目录（BLOCKS）同时是前端的渲染 schema：加新积木只改这里。
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from . import broker as broker_mod, config, craft, db, flipper, market, predict

# --------------------------------------------------------------------------
# 积木目录（前端按 group 分组、按 params 生成参数控件）
# --------------------------------------------------------------------------
BLOCKS: list[dict] = [
    {"type": "refresh_market", "group": "行情", "label": "抓取最新行情",
     "desc": "访问公开报价页刷新 62 个品种的价格，只发 HTTP 请求，不进游戏",
     "params": []},
    {"type": "scan", "group": "行情", "label": "筛选候选子弹",
     "desc": "按评分、净利率、预测方向挑出这一轮可以买的标的",
     "params": [
         {"k": "min_score", "t": "number", "label": "最低评分", "def": 70},
         {"k": "min_net_pct", "t": "number", "label": "最低净利率 %", "def": 8},
         {"k": "pred", "t": "select", "label": "预测方向", "def": "any",
          "opts": [["any", "不限"], ["up", "看涨"], ["down", "看跌"], ["flat", "震荡"]]},
         {"k": "grade_min", "t": "number", "label": "最低等级", "def": 1},
         {"k": "grade_max", "t": "number", "label": "最高等级", "def": 6},
         {"k": "limit", "t": "number", "label": "最多取几个", "def": 5},
     ]},
    {"type": "require", "group": "控制", "label": "继续的条件",
     "desc": "不满足就停下整个流程，不再往下执行",
     "params": [
         {"k": "kind", "t": "select", "label": "条件", "def": "has_items",
          "opts": [["has_items", "已有候选标的"], ["items_ge", "候选数量 ≥"],
                   ["balance_ge", "可用余额 ≥"], ["holdings_gt", "持仓品种数 >"]]},
         {"k": "value", "t": "number", "label": "数值", "def": 0},
     ]},
    {"type": "buy", "group": "交易", "label": "按预算买入",
     "desc": "对候选列表依次下单，受可用余额、倒卖开关和风控闸门约束。预算可以写死一个哈夫币数，也可以按执行当时的可用余额百分比算",
     "params": [
         {"k": "budget_mode", "t": "select", "label": "预算方式", "def": "fixed",
          "opts": [["fixed", "固定哈夫币"], ["ratio", "按可用余额比例"]]},
         {"k": "budget", "t": "number", "label": "本轮预算（哈夫币）", "def": 300000,
          "show_if": {"k": "budget_mode", "in": ["fixed"]}},
         {"k": "budget_ratio", "t": "number", "label": "占可用余额 %（1-100）", "def": 20,
          "show_if": {"k": "budget_mode", "in": ["ratio"]}},
         {"k": "max_items", "t": "number", "label": "最多买几个品种", "def": 3},
         {"k": "qty", "t": "select", "label": "每单数量", "def": "auto",
          "opts": [["auto", "按预算自动"], ["50", "50 发"], ["100", "100 发"], ["180", "180 发"]]},
     ]},
    {"type": "sell_rules", "group": "交易", "label": "持仓止盈止损",
     "desc": "到目标价止盈，跌破成本价止损",
     "params": [
         {"k": "take_profit_pct", "t": "number", "label": "止盈 +%（0 = 用目标价）", "def": 0},
         {"k": "stop_loss_pct", "t": "number", "label": "止损 -%", "def": 10},
     ]},
    {"type": "sell_all", "group": "交易", "label": "清仓卖出",
     "desc": "把满足盈利条件的持仓全部按现价卖掉",
     "params": [
         {"k": "min_profit_pct", "t": "number", "label": "至少盈利 %", "def": 0},
     ]},
    {"type": "craft_best", "group": "特勤处", "label": "排产最优配方",
     "desc": "按 ROI 从高到低挑配方开工，受空余槽位限制",
     "params": [
         {"k": "min_roi", "t": "number", "label": "最低 ROI %", "def": 18},
         {"k": "slots", "t": "number", "label": "同时最多几槽", "def": 2},
     ]},
    {"type": "craft_settle", "group": "特勤处", "label": "制造完工入仓",
     "desc": "把到时间的制造批次收进背包，成本价计入持仓",
     "params": []},
    {"type": "claim_daily", "group": "日常", "label": "领取每日奖励",
     "desc": "模拟盘只记录，实盘才会去游戏界面点领取",
     "params": []},
    {"type": "sleep", "group": "控制", "label": "等待若干秒",
     "desc": "让流程慢一点，最多 60 秒",
     "params": [{"k": "seconds", "t": "number", "label": "秒", "def": 5}]},
    {"type": "log", "group": "控制", "label": "写一条日志",
     "desc": "在运行记录里留一行备注，方便回看",
     "params": [{"k": "text", "t": "text", "label": "内容", "def": "检查完成"}]},
    {"type": "record_replay", "group": "录制", "label": "回放录制的操作",
     "desc": "把「自动任务」里录好的一段操作原样回放，默认后台投递、不抢鼠标",
     "params": [{"k": "script_id", "t": "number", "label": "录制任务 ID（0 = 还没录）", "def": 0}]},
]

# 触发方式与可用的触发条件：前端据此渲染下拉，tick() 据此判断
TRIGGERS = [
    {"k": "interval", "label": "固定间隔（每 N 分钟）"},
    {"k": "condition", "label": "条件满足时（到间隔才检查一次）"},
    {"k": "manual", "label": "只手动跑"},
]
CONDITIONS = [
    {"k": "candidates_ge", "label": "候选标的数 ≥", "value": 2},
    {"k": "net_pct_ge", "label": "最高净利率 % ≥", "value": 12},
    {"k": "balance_ge", "label": "可用余额 ≥", "value": 200000},
    {"k": "holdings_gt", "label": "持仓品种数 >", "value": 0},
    {"k": "pred_up_ge", "label": "7 日看涨品种数 ≥", "value": 5},
]

_LABEL = {b["type"]: b["label"] for b in BLOCKS}
_GROUP = {b["type"]: b["group"] for b in BLOCKS}


def catalog() -> dict:
    return {"blocks": BLOCKS, "groups": ["行情", "控制", "交易", "特勤处", "日常", "录制"],
            "triggers": TRIGGERS, "conditions": CONDITIONS}


# --------------------------------------------------------------------------
# 参数读取
# --------------------------------------------------------------------------
def _num(p: dict, k: str, default: float = 0.0) -> float:
    try:
        v = p.get(k, default)
        if v is None or v == "":
            return float(default)
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _int(p: dict, k: str, default: int = 0) -> int:
    return int(_num(p, k, default))


def _str(p: dict, k: str, default: str = "") -> str:
    v = p.get(k, default)
    return str(v if v is not None else default)


def _fee() -> float:
    return float(config.get("tax.sell_fee_pct", 5.0) or 5.0)


def _board_map() -> dict[int, dict]:
    try:
        return {int(b["id"]): b for b in market.quote_board(_fee())}
    except Exception:
        return {}


# --------------------------------------------------------------------------
# 动作实现
# --------------------------------------------------------------------------
def _a_refresh_market(p: dict, ctx: dict) -> dict:
    res = market.poll_once()
    n = 0
    if isinstance(res, dict):
        n = int(res.get("updated") or res.get("count") or res.get("items") or 0)
    return {"ok": True, "msg": f"行情已刷新{'（' + str(n) + ' 个品种）' if n else ''}"}


def _a_scan(p: dict, ctx: dict) -> dict:
    cfg = config.load()
    rows = flipper.scan(_num(p, "min_score", 70), cfg)

    min_net = _num(p, "min_net_pct", 8)
    gmin = _int(p, "grade_min", 1)
    gmax = _int(p, "grade_max", 6)
    want_pred = _str(p, "pred", "any")
    limit = max(1, _int(p, "limit", 5))

    pred_map: dict[int, dict] = {}
    if want_pred != "any":
        try:
            board = predict.board(7)
            for r in (board.get("rows") or []):
                pred_map[int(r["id"])] = r
        except Exception:
            pred_map = {}

    picked = []
    for it in rows:
        grade = it.get("grade") or 0
        if grade and not (gmin <= grade <= gmax):
            continue
        if min_net and (it.get("roi_pct") or 0) < min_net:
            continue
        if want_pred != "any":
            pr = pred_map.get(int(it["id"])) or {}
            if (pr.get("direction") or "flat") != want_pred:
                continue
        picked.append(it)
        if len(picked) >= limit:
            break

    ctx["items"] = picked
    if not picked:
        return {"ok": True, "msg": "本轮没有符合条件的机会"}
    names = "、".join(x["name"] for x in picked[:3])
    return {"ok": True, "msg": f"筛出 {len(picked)} 个：{names}" + ("…" if len(picked) > 3 else "")}


def _a_require(p: dict, ctx: dict) -> dict:
    kind = _str(p, "kind", "has_items")
    val = _num(p, "value", 0)
    items = ctx.get("items") or []
    if kind == "has_items":
        ok = len(items) > 0
        msg = f"候选 {len(items)} 个"
    elif kind == "items_ge":
        ok = len(items) >= val
        msg = f"候选 {len(items)} 个，要求 ≥ {val:g}"
    elif kind == "balance_ge":
        bal = db.account()["balance"]
        ok = bal >= val
        msg = f"余额 {bal:,.0f}，要求 ≥ {val:,.0f}"
    elif kind == "holdings_gt":
        n = len(db.positions())
        ok = n > val
        msg = f"持仓 {n} 个品种，要求 > {val:g}"
    else:
        return {"ok": False, "msg": f"未知条件 {kind}"}
    if not ok:
        return {"ok": False, "msg": "条件不满足，流程停止：" + msg}
    return {"ok": True, "msg": msg}


def _a_buy(p: dict, ctx: dict) -> dict:
    cfg = config.load()
    if not cfg["flip"]["enabled"]:
        return {"ok": False, "msg": "倒卖开关是关的，先到参数设置里打开"}
    items = ctx.get("items") or []
    if not items:
        return {"ok": False, "msg": "没有候选标的，先放一个「筛选候选子弹」"}

    acct = db.account()
    balance = float(acct.get("balance") or 0)
    mode = _str(p, "budget_mode", "fixed")
    if mode == "ratio":
        pct = max(1.0, min(100.0, _num(p, "budget_ratio", 20)))
        budget = balance * pct / 100.0
        budget_src = f"可用余额 {pct:.0f}% × {balance:,.0f}"
    else:
        budget = _num(p, "budget", 300000)
        budget_src = "固定预算"
    if balance > 0:
        budget = min(budget, balance)
    ctx["budget"] = {"mode": mode, "value": round(budget, 0), "src": budget_src}
    max_n = max(1, _int(p, "max_items", 3))
    qty_mode = _str(p, "qty", "auto")
    broker = broker_mod.get_broker()

    spent = 0.0
    bought = []
    errors = []
    for it in items[:max_n]:
        price = float(it.get("buy_price") or it.get("price") or 0)
        if price <= 0:
            continue
        left = budget - spent
        if left < price * 10:
            break
        if qty_mode == "auto":
            qty = int(min(it.get("qty") or 100, max(10, left // price)))
        else:
            qty = int(qty_mode)
            qty = min(qty, int(max(10, left // price)))
        if qty < 1:
            continue
        res = flipper.buy(int(it["id"]), qty, price,
                          it.get("sell_price"), broker=broker, note="流程买入")
        if res.get("ok"):
            cost = float(res.get("cost") or price * qty)
            spent += cost
            bought.append({"name": it["name"], "qty": qty, "cost": round(cost, 0)})
        else:
            errors.append(f"{it['name']}: {res.get('error')}")

    ctx["bought"] = bought
    if bought:
        msg = f"买入 {len(bought)} 笔，花掉 {spent:,.0f}（预算 {budget_src} = {budget:,.0f}）"
        if errors:
            msg += f"（{len(errors)} 笔失败）"
        return {"ok": True, "msg": msg}
    return {"ok": False, "msg": "一笔都没买成：" + ("；".join(errors[:2]) or "预算不足")}


def _a_sell_rules(p: dict, ctx: dict) -> dict:
    take = _num(p, "take_profit_pct", 0)
    stop = _num(p, "stop_loss_pct", 10)
    pos = db.positions()
    if not pos:
        return {"ok": True, "msg": "没有持仓"}
    board = _board_map()
    broker = broker_mod.get_broker()
    sold = []
    for raw in pos:
        pos_row = dict(raw)
        iid = int(pos_row["item_id"])
        price = float((board.get(iid) or {}).get("price") or db.last_price(iid) or 0)
        if price <= 0:
            continue
        avg = float(pos_row.get("avg_cost") or 0)
        target = pos_row.get("target")
        if take > 0 and avg > 0:
            target = avg * (1 + take / 100.0)
        if target and price >= float(target):
            r = flipper.sell(iid, pos_row["qty"], price, broker=broker, note="流程止盈")
            if r.get("ok"):
                sold.append(("止盈", pos_row.get("name") or iid, price))
            continue
        if stop > 0 and avg > 0 and price <= avg * (1 - stop / 100.0):
            r = flipper.sell(iid, pos_row["qty"], price, broker=broker, note="流程止损")
            if r.get("ok"):
                sold.append(("止损", pos_row.get("name") or iid, price))
    ctx["sold"] = sold
    if not sold:
        return {"ok": True, "msg": f"持仓 {len(pos)} 个，都没到止盈止损线"}
    return {"ok": True, "msg": "；".join(f"{k} {n} @ {pr:,.0f}" for k, n, pr in sold[:3])}


def _a_sell_all(p: dict, ctx: dict) -> dict:
    min_pct = _num(p, "min_profit_pct", 0)
    pos = db.positions()
    if not pos:
        return {"ok": True, "msg": "没有持仓"}
    board = _board_map()
    broker = broker_mod.get_broker()
    sold = 0
    for raw in pos:
        pos_row = dict(raw)
        iid = int(pos_row["item_id"])
        price = float((board.get(iid) or {}).get("price") or db.last_price(iid) or 0)
        avg = float(pos_row.get("avg_cost") or 0)
        if price <= 0 or avg <= 0:
            continue
        pct = (price - avg) / avg * 100
        if pct < min_pct:
            continue
        r = flipper.sell(iid, pos_row["qty"], price, broker=broker, note="流程清仓")
        if r.get("ok"):
            sold += 1
    if not sold:
        return {"ok": True, "msg": "没有满足盈利条件的持仓"}
    return {"ok": True, "msg": f"清仓 {sold} 个品种"}


def _a_craft_best(p: dict, ctx: dict) -> dict:
    cfg = config.load()
    if not cfg["craft"]["enabled"]:
        return {"ok": False, "msg": "特勤处制造开关是关的"}
    min_roi = _num(p, "min_roi", 18)
    slots = max(0, _int(p, "slots", 2))
    running = len([j for j in db.craft_jobs(active_only=True) if j.get("status") == "running"])
    free = max(0, slots - running)
    if free <= 0:
        return {"ok": True, "msg": f"槽位已满（在制 {running}）"}

    rows = [r for r in craft.evaluate()
            if r["roi_pct"] >= min_roi and not r["missing_materials"] and r["profit"] > 0]
    if not rows:
        return {"ok": True, "msg": f"没有 ROI ≥ {min_roi:g}% 的配方"}
    broker = broker_mod.get_broker()
    started = []
    for r in rows[:free]:
        res = craft.start(r["id"], r["suggested_qty"], broker)
        if res.get("ok"):
            started.append(r["name"])
    if not started:
        return {"ok": False, "msg": "排产失败，可能余额不足"}
    return {"ok": True, "msg": "排产：" + "、".join(started)}


def _a_craft_settle(p: dict, ctx: dict) -> dict:
    done = craft.settle_due()
    return {"ok": True, "msg": f"完工入仓 {len(done)} 批" if done else "没有到点的批次"}


def _a_claim_daily(p: dict, ctx: dict) -> dict:
    if config.get("mode", "paper") == "live":
        from . import game
        res = game.client().claim_daily()
        return {"ok": bool(res.get("ok")), "msg": "已在游戏内领取" if res.get("ok") else str(res.get("error"))}
    db.add_run("daily", "ok", "流程：模拟盘跳过游戏内领取")
    return {"ok": True, "msg": "模拟盘：已记录，实盘才会进游戏领取"}


def _a_sleep(p: dict, ctx: dict) -> dict:
    secs = max(0.0, min(60.0, _num(p, "seconds", 5)))
    if secs:
        time.sleep(secs)
    return {"ok": True, "msg": f"等待 {secs:g} 秒"}


def _a_log(p: dict, ctx: dict) -> dict:
    text = _str(p, "text", "").strip() or "（空备注）"
    return {"ok": True, "msg": text}


def _a_record_replay(p: dict, ctx: dict) -> dict:
    """回放「自动任务」里录好的操作序列（复用 taskengine，默认后台投递）。"""
    from . import taskengine

    sid = _int(p, "script_id", 0)
    if not sid:
        return {"ok": False, "msg": "还没指定录制：先在流程页点「录一段操作」"}
    script = taskengine.get(sid)
    if not script:
        return {"ok": False, "msg": f"录制任务 {sid} 不存在，可能被删了"}
    res = taskengine.run(script) or {}
    ok = bool(res.get("ok", res.get("status") == "ok"))
    return {"ok": ok, "msg": str(res.get("message") or res.get("error") or "")}


ACTIONS: dict[str, Callable[[dict, dict], dict]] = {
    "refresh_market": _a_refresh_market,
    "scan": _a_scan,
    "require": _a_require,
    "buy": _a_buy,
    "sell_rules": _a_sell_rules,
    "sell_all": _a_sell_all,
    "craft_best": _a_craft_best,
    "craft_settle": _a_craft_settle,
    "claim_daily": _a_claim_daily,
    "sleep": _a_sleep,
    "log": _a_log,
    "record_replay": _a_record_replay,
}


# --------------------------------------------------------------------------
# 存储
# --------------------------------------------------------------------------
def _row_to_flow(row) -> dict:
    d = dict(row)
    try:
        d["blocks"] = json.loads(d.get("blocks") or "[]")
    except Exception:
        d["blocks"] = []
    try:
        d["trigger_json"] = json.loads(d.get("trigger_json") or "{}")
    except Exception:
        d["trigger_json"] = {}
    d["trigger_kind"] = str(d.get("trigger_kind") or "interval")
    d["enabled"] = bool(d.get("enabled"))
    return d


def list_flows(enabled_only: bool = False) -> list[dict]:
    rows = [_row_to_flow(r) for r in db.q("SELECT * FROM flows ORDER BY id")]
    return [f for f in rows if f["enabled"]] if enabled_only else rows


def get(flow_id: int) -> dict | None:
    row = db.q1("SELECT * FROM flows WHERE id=?", (flow_id,))
    return _row_to_flow(row) if row else None


def _clean_blocks(blocks: Any) -> list[dict]:
    out = []
    for b in (blocks or []):
        if not isinstance(b, dict):
            continue
        t = str(b.get("type") or "")
        if t not in ACTIONS:
            continue
        params = b.get("params") if isinstance(b.get("params"), dict) else {}
        out.append({"type": t, "params": params})
    return out


def _clean_trigger(payload: dict, base: dict | None = None) -> tuple[str, dict]:
    """把前端传来的触发方式洗一遍：只认三种，条件只留已知项。"""
    kind = str(payload.get("trigger_kind") or (base or {}).get("trigger_kind") or "interval")
    if kind not in ("interval", "condition", "manual"):
        kind = "interval"
    tj = payload.get("trigger_json")
    if tj is None:
        tj = (base or {}).get("trigger_json") or {}
    if not isinstance(tj, dict):
        tj = {}
    if kind != "condition":
        return kind, {}
    valid = {c["k"] for c in CONDITIONS}
    ck = str(tj.get("kind") or "candidates_ge")
    try:
        val = float(tj.get("value") or 0)
    except (TypeError, ValueError):
        val = 0.0
    return kind, {"kind": ck if ck in valid else "candidates_ge", "value": val}


def check_trigger(f: dict) -> tuple[bool, str]:
    """条件触发：返回（是否满足, 人话原因）。"""
    from . import flipper, predict

    tj = f.get("trigger_json") or {}
    kind = str(tj.get("kind") or "candidates_ge")
    try:
        val = float(tj.get("value") or 0)
    except (TypeError, ValueError):
        val = 0.0
    try:
        if kind == "balance_ge":
            bal = float((db.account() or {}).get("balance") or 0)
            return bal >= val, "可用余额 %s" % f"{bal:,.0f}"
        if kind == "holdings_gt":
            n = len(db.positions() or [])
            return n > val, "持仓 %d 个品种" % n
        if kind == "pred_up_ge":
            rows = (predict.board(7) or {}).get("rows") or []
            n = sum(1 for r in rows if r.get("direction") == "up")
            return n >= val, "7 日看涨 %d 个" % n
        rows = flipper.scan(60.0, config.load()) or []
        if kind == "net_pct_ge":
            best = max([float(r.get("roi_pct") or 0) for r in rows], default=0.0)
            return best >= val, "最高净利率 %.1f%%" % best
        n = len(rows)
        return n >= val, "候选 %d 个" % n
    except Exception as e:
        return False, "条件判断失败：%s: %s" % (type(e).__name__, e)


def create(payload: dict) -> dict:
    name = str(payload.get("name") or "新流程").strip()[:40] or "新流程"
    interval = max(1, int(payload.get("interval_minutes") or 30))
    blocks = _clean_blocks(payload.get("blocks"))
    kind, tj = _clean_trigger(payload)
    now = int(time.time())
    nxt = None if kind == "manual" else now + interval * 60
    fid = db.exec(
        "INSERT INTO flows(name,enabled,interval_minutes,trigger_kind,trigger_json,blocks,"
        "last_status,next_run,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (name, 1 if payload.get("enabled", True) else 0, interval, kind,
         json.dumps(tj, ensure_ascii=False), json.dumps(blocks, ensure_ascii=False),
         "new", nxt, now))
    return get(fid)


def update(flow_id: int, payload: dict) -> dict | None:
    f = get(flow_id)
    if not f:
        return None
    name = f["name"]
    if "name" in payload:
        name = str(payload.get("name") or name).strip()[:40] or name
    interval = f["interval_minutes"]
    if "interval_minutes" in payload:
        interval = max(1, int(payload.get("interval_minutes") or interval))
    enabled = f["enabled"]
    if "enabled" in payload:
        enabled = bool(payload.get("enabled"))
    blocks = f["blocks"]
    if "blocks" in payload:
        blocks = _clean_blocks(payload.get("blocks"))
    kind, tj = _clean_trigger(payload, f)
    next_run = f.get("next_run")
    if ("interval_minutes" in payload or "enabled" in payload
            or "trigger_kind" in payload or "trigger_json" in payload):
        next_run = None if kind == "manual" else int(time.time()) + int(interval) * 60
    db.exec(
        "UPDATE flows SET name=?, enabled=?, interval_minutes=?, trigger_kind=?,"
        " trigger_json=?, blocks=?, next_run=? WHERE id=?",
        (name, 1 if enabled else 0, interval, kind,
         json.dumps(tj, ensure_ascii=False), json.dumps(blocks, ensure_ascii=False),
         next_run, flow_id))
    return get(flow_id)


def delete(flow_id: int) -> bool:
    if not get(flow_id):
        return False
    db.exec("DELETE FROM flows WHERE id=?", (flow_id,))
    return True


def runs_of(flow_id: int, limit: int = 30) -> list[dict]:
    rows = db.q("SELECT * FROM runs WHERE kind=? ORDER BY id DESC LIMIT ?",
                (f"flow:{flow_id}", limit))
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.get("payload") or "{}")
        except Exception:
            d["payload"] = {}
        out.append(d)
    return out


# --------------------------------------------------------------------------
# 执行
# --------------------------------------------------------------------------
def run(flow_id: int, trigger: str = "manual") -> dict:
    f = get(flow_id)
    if not f:
        return {"ok": False, "error": "流程不存在"}
    if trigger != "manual" and not f["enabled"]:
        return {"ok": False, "error": "流程已停用"}

    ctx: dict = {"items": [], "bought": [], "sold": [], "logs": []}
    t0 = time.time()
    status = "ok"
    message = ""
    steps: list[dict] = []

    blocks = f["blocks"] or []
    if not blocks:
        status, message = "fail", "流程是空的，先拖几块积木进来"
    for i, b in enumerate(blocks, 1):
        t = b.get("type") or ""
        label = _LABEL.get(t, t)
        fn = ACTIONS.get(t)
        if not fn:
            steps.append({"i": i, "type": t, "label": label, "ok": False, "msg": "未知积木"})
            status, message = "fail", f"第 {i} 块「{label}」不认识这个积木"
            break
        try:
            res = fn(b.get("params") or {}, ctx) or {}
        except Exception as e:  # 单块异常不炸整个服务
            res = {"ok": False, "msg": f"{type(e).__name__}: {e}"}
        ok = bool(res.get("ok", True))
        steps.append({"i": i, "type": t, "label": label, "ok": ok,
                      "msg": str(res.get("msg") or "")})
        if not ok:
            status = "fail"
            message = f"第 {i} 块「{label}」：{res.get('msg') or '执行失败'}"
            break

    ms = int((time.time() - t0) * 1000)
    if status == "ok":
        parts = [f"{len(steps)} 块全部完成"]
        if ctx["bought"]:
            parts.append(f"买入 {len(ctx['bought'])} 笔")
        if ctx["sold"]:
            parts.append(f"卖出 {len(ctx['sold'])} 笔")
        message = "，".join(parts)

    now = int(time.time())
    _kind = str(f.get("trigger_kind") or "interval")
    nxt = None if _kind == "manual" else now + max(1, int(f["interval_minutes"] or 30)) * 60
    db.exec("UPDATE flows SET last_run=?, last_status=?, last_message=?, next_run=? WHERE id=?",
            (now, status, message, nxt, flow_id))
    db.add_run(f"flow:{flow_id}", status, f"[{trigger}] {f['name']}：{message}",
               {"steps": steps, "ms": ms})

    return {"ok": status == "ok", "status": status, "message": message,
            "steps": steps, "ms": ms, "flow": get(flow_id)}


def tick() -> dict:
    """由调度器每 45 秒调用一次：到时间的流程按触发方式决定跑不跑。"""
    now = int(time.time())
    ran = []
    for f in list_flows(enabled_only=True):
        kind = str(f.get("trigger_kind") or "interval")
        if kind == "manual":
            continue
        nxt = f.get("next_run")
        if nxt and nxt > now:
            continue
        if not f.get("blocks"):
            db.exec("UPDATE flows SET next_run=? WHERE id=?",
                    (now + max(1, int(f["interval_minutes"] or 30)) * 60, f["id"]))
            continue
        if kind == "condition":
            ok, reason = check_trigger(f)
            if not ok:
                # 条件不满足：一分钟后再看，不消耗间隔
                db.exec("UPDATE flows SET next_run=?, last_message=? WHERE id=?",
                        (now + 60, "条件未满足：" + reason, f["id"]))
                ran.append({"id": f["id"], "name": f["name"], "ok": False,
                            "skipped": True, "message": "条件未满足：" + reason})
                continue
        res = run(f["id"], trigger="condition" if kind == "condition" else "schedule")
        ran.append({"id": f["id"], "name": f["name"], "ok": res.get("ok"),
                    "message": res.get("message")})
    return {"ok": True, "ran": ran}
