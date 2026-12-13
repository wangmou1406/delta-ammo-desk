# -*- coding: utf-8 -*-
"""HTTP 接口。前端全部走这些路由，页面本身不含业务逻辑。"""
from __future__ import annotations

import base64
import json
import os
import threading
import time

from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (FileResponse, JSONResponse, RedirectResponse, Response,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles

from . import (analysis, auth, boot as boot_mod, broker as broker_mod, config, craft, db,
               flipper, flows, guard as guard_mod, hei, market, predict, recommend,
               recorder, remote as remote_mod, scheduler, strategy, taskengine, vault,
               vision, wininput)

APP_VERSION = "2.0.0"
app = FastAPI(title="三角洲行动 · 倒子弹助手", version=APP_VERSION)

# 前端静态页（单机模式）。拆分部署时由 Docker 前端托管，后端只留 API。
STATIC_DIR = os.path.join(config.APP_DIR, "static")
_SERVE_STATIC = bool(config.get("server.serve_static", True)) and os.path.isdir(STATIC_DIR)

# 前端直连后端是跨源的（Docker 首页一个端口、后端一个端口），必须放行 CORS。
# 认证靠 API Key 请求头，不用 cookie，所以 allow_credentials 保持 False。
_CORS_ORIGINS = [o.strip() for o in str(config.get("server.cors_origins", "*") or "*").split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)


@app.on_event("startup")
def _boot_scheduler() -> None:
    """在「服务这个 app 的进程」里起调度器。

    granian 用字符串 target 起独立 worker 进程：以前 main.run() 里先
    scheduler.start() 再 serve()，调度器跑在父进程，worker 里 _sched 是 None，
    于是 /api/health 报 scheduler=false、/api/tasks 返回空、任务页「内置周期任务」
    整块消失。放到 startup 里，uvicorn 和 granian worker 都会自己起一份；
    scheduler.start() 本身幂等（已在跑直接返回 False），重复触发也安全。
    """
    try:
        if scheduler.start():
            print("[启动] 调度器已在 API 进程内启动")
    except Exception as exc:  # 调度器起不来不该拦着服务
        db.add_run("system", "fail", f"调度器启动失败：{type(exc).__name__}: {exc}")


_sched_boot = {"tried": False, "ts": 0.0}


def _ensure_scheduler() -> None:
    """懒启动调度器（granian 2.x 不跑 ASGI lifespan，startup 钩子不会触发）。

    granian 用字符串 target 起独立 worker，父进程里的 scheduler 对 worker 不可见；
    而 granian 2.8 的 Granian() 已经没有 lifespan 参数，startup 事件根本不会执行，
    于是 /api/health 一直报 scheduler=false、任务页整块消失。这里在第一个请求进来
    时把它拉起来：worker 内 start() 幂等，同一个进程里后续请求直接复用。

    多 worker 时每个 worker 会各起一份调度器、任务会重复跑，所以只在 workers<=1
    时懒启动（Windows 上 granian 本来就会被压成 1 个进程）。
    """
    if _sched_boot["tried"] or scheduler.running():
        _sched_boot["tried"] = True
        return
    try:
        workers = int(config.get("server.workers", 1) or 1)
    except Exception:
        workers = 1
    if workers > 1:
        _sched_boot["tried"] = True
        db.add_run("system", "warn", f"workers={workers}，跳过进程内调度器（避免任务重复执行）")
        return
    now = time.time()
    if now - _sched_boot["ts"] < 10:
        return
    _sched_boot["ts"] = now
    try:
        if scheduler.start():
            print("[启动] 调度器已在 API 进程内启动（懒启动）", flush=True)
        _sched_boot["tried"] = True
    except Exception as exc:
        db.add_run("system", "fail", f"调度器懒启动失败：{type(exc).__name__}: {exc}")


_BOARD_TTL = 3.0
_board_cache: dict = {"ts": 0.0, "fee": None, "rows": None}
_board_lock = threading.Lock()


def _board(fee: float | None = None) -> list[dict]:
    """行情原始行。

    62 个品种每轮都要重算技术指标，单次约 140ms；并发时全压在 GIL 上排队，
    一个看板刷新就能把其它接口拖住。这里加 3 秒缓存 + 单飞：
    同一时刻只有一个人在算，其余请求直接拿上次结果（各拿一份拷贝，
    因为调用方会就地写 style 字段、就地排序）。
    """
    fee = fee if fee is not None else float(config.get("tax.sell_fee_pct", 5.0))
    cache = _board_cache
    if cache["rows"] is not None and cache["fee"] == fee and time.time() - cache["ts"] < _BOARD_TTL:
        return [dict(r) for r in cache["rows"]]
    with _board_lock:
        if cache["rows"] is not None and cache["fee"] == fee and time.time() - cache["ts"] < _BOARD_TTL:
            return [dict(r) for r in cache["rows"]]
        rows = market.quote_board(fee)
        cache["rows"], cache["fee"], cache["ts"] = rows, fee, time.time()
        return [dict(r) for r in rows]


_style_cache: dict = {"ts": 0.0, "fee": None, "rows": None}


def _board_styled(fee: float | None = None) -> list[dict]:
    """带打法的行情行（同样缓存 3 秒）。

    打法是 62 次判定、首算 80ms 上下，比取行情还贵；看板、详情、推荐都读它，
    缓存一份整行结果，命中时只做拷贝。
    """
    fee = fee if fee is not None else float(config.get("tax.sell_fee_pct", 5.0))
    cache = _style_cache
    if cache["rows"] is not None and cache["fee"] == fee and time.time() - cache["ts"] < _BOARD_TTL:
        return [dict(r) for r in cache["rows"]]
    rows = _with_style(_board(fee))
    with _board_lock:
        cache["rows"], cache["fee"], cache["ts"] = rows, fee, time.time()
    return [dict(r) for r in rows]


def _board_drop() -> None:
    """行情刷新后丢掉缓存，别让人接着看旧价。"""
    with _board_lock:
        _board_cache["ts"] = 0.0
        _style_cache["ts"] = 0.0


def _worth(style: str | None, space: float, net: float, score: float) -> tuple[str, str, str]:
    """一句话结论：这品种现在值不值得倒。"""
    if style == "day":
        return "yes", "值得倒", "离近期高点还有空间，买完当天挂高价卖掉"
    if style == "hold":
        return "yes", "值得倒", "跌到低位、净利够，接了等回到目标价"
    if space >= 10 and net >= 8 and score >= 55:
        return "maybe", "可以小仓试", "价差有，但还没到日抛/囤货的门槛，小仓试水"
    if net >= 12 and score >= 60:
        return "maybe", "可以小仓试", "利润空间够，位置不算好，小仓试水"
    bits = []
    if space < 10:
        bits.append(f"离近期最高只有 {space:.1f}%")
    if net < 8:
        bits.append(f"扣税净利仅 {net:.1f}%")
    if score < 55:
        bits.append(f"评分 {score:.0f} 偏低")
    return "no", "不值得", "；".join(bits) or "价差和位置都不够"


def _with_style(rows: list[dict]) -> list[dict]:
    """给行情行补「打法」（日抛/囤货/观望）与对应价位，看板直接用。"""
    try:
        preds = {r.get("item_id"): r for r in predict.board(7) if r.get("ok")}
    except Exception:
        preds = {}
    for r in rows:
        t = strategy.judge(strategy.from_board(r, preds.get(r.get("id"))))
        r["style"] = t.get("style")
        r["style_label"] = t.get("style_label")
        r["style_note"] = t.get("style_note")
        r["space_pct"] = t.get("space_pct")
        r["batch"] = t.get("batch")
        r["buy_window"] = t.get("buy_window")
        r["sell_window"] = t.get("sell_window")
        r["buy_window_label"] = t.get("buy_window_label")
        r["sell_window_label"] = t.get("sell_window_label")
        r["style_sell"] = t.get("sell_price")
        r["style_buy"] = t.get("buy_price")
        r["style_reasons"] = (t.get("reasons") or [])[:4]
        r["hold_days"] = t.get("hold_days")
        w = _worth(t.get("style"), float(t.get("space_pct") or 0),
                   float(r.get("net_pct") or 0), float(r.get("score") or 0))
        r["worth"], r["worth_label"], r["worth_note"] = w
    return rows


# ---------------- 登录闸门 ----------------
PUBLIC_PATHS = {"/login", "/api/auth/login", "/favicon.ico", "/favicon.svg", "/config.js"}
PUBLIC_PREFIXES = ("/static/",)
if not _SERVE_STATIC:
    # API 模式：根路径给一个 JSON 说明，不需要登录
    PUBLIC_PATHS = set(PUBLIC_PATHS) | {"/"}
_login_fails: dict[str, list] = {}


def _client_key(request: Request) -> str:
    return (request.client.host if request.client else "local") or "local"


def _login_locked(key: str) -> int:
    rec = _login_fails.get(key)
    if not rec:
        return 0
    ts, n = rec
    if time.time() - ts > 300:
        _login_fails.pop(key, None)
        return 0
    return 60 if n >= 6 else 0


def _login_fail(key: str) -> None:
    ts, n = _login_fails.get(key, (time.time(), 0))
    _login_fails[key] = (time.time(), n + 1)


@app.middleware("http")
async def gate(request: Request, call_next):
    """未登录一律拦到 /login（接口回 401）；顺手给静态资源加 no-store。"""
    _ensure_scheduler()
    # CORS 预检不带业务凭据，必须直接交给内层的 CORSMiddleware 回 200，否则前端跨源调用全被 401 挡住
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    public = path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
    user = None
    if not public:
        # 1) 带对 API Key 的（跨机前端）直接放行；2) 否则回到 cookie 会话（单机模式）
        if remote_mod.check(request):
            user = remote_mod.user()
        else:
            user = auth.resolve(request.cookies.get(auth.COOKIE))
        if not user:
            if path.startswith("/api/"):
                return JSONResponse({"error": "未登录", "code": "auth_required"}, status_code=401)
            return RedirectResponse("/login?next=" + quote(path, safe=""))
    request.state.user = user
    resp = await call_next(request)
    if path.startswith("/static") or path in ("/", "/login"):
        resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp


@app.get("/api/health")
def health():
    from . import vision as v
    return {
        "ok": True,
        "version": APP_VERSION,
        "mode": config.get("mode", "paper"),
        "items": len(db.all_items()),
        "ticks": db.tick_count(),
        "scheduler": scheduler.running(),
        "guard": guard_mod.guard().status(),
        "vision": v.health(),
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------- 环境自检 / 自动配置 ----------------
@app.get("/api/env/check")
def env_check():
    """一次把「能不能真跑」的条件全查一遍：Python、依赖、OCR、屏幕、窗口、标定、
    配置段、目录、数据库、端口、自启、客户端。每项带 status 与可修的 key。"""
    from . import envcheck as ec
    return ec.check()


@app.post("/api/env/fix")
def env_fix(payload: dict = Body(default=None)):
    """只修指定的几项（不传就修全部可修项）。修复都是幂等的，重复点不会越修越乱。"""
    from . import envcheck as ec
    keys = (payload or {}).get("keys")
    out = ec.fix(keys)
    out["ok"] = all(r.get("ok") for r in out.get("results", []))
    return out


@app.post("/api/env/autoconfig")
def env_autoconfig():
    """一键配置环境：建目录 → 补配置段 → 写默认标定 → 登记自启 → 缺的依赖后台装。
    返回修复结果 + 重新检测的完整报告，前端不用再拉一次。"""
    from . import envcheck as ec
    out = ec.fix(ec.AUTOCONFIG_ORDER)
    out["check"] = ec.check()
    out["ok"] = all(r.get("ok") for r in out.get("results", []))
    return out


# ---------------- 行情 ----------------
@app.get("/api/board")
def board(sort: str = "score", only: str = "", limit: int = 0):
    # limit 传 0 表示用 config.ui.board_limit（默认 200）
    try:
        maxn = int(limit or config.get("ui.board_limit", 200) or 200)
    except Exception:
        maxn = 200
    rows = _board_styled()
    styles = {
        "day": sum(1 for r in rows if r["style"] == strategy.DAY),
        "hold": sum(1 for r in rows if r["style"] == strategy.HOLD),
        "watch": sum(1 for r in rows if r["style"] == strategy.WATCH),
    }
    if only == "buyable":
        rows = [r for r in rows if r["signal"] in ("buy", "strong_buy")]
    elif only == "holding":
        rows = [r for r in rows if r["qty"] > 0]
    elif only in (strategy.DAY, strategy.HOLD):
        rows = [r for r in rows if r["style"] == only]
    key = {
        "score": lambda r: -(r["score"] or 0),
        "price": lambda r: -(r["price"] or 0),
        "net": lambda r: -(r["net_pct"] or 0),
        "chg": lambda r: -(r["chg30"] or 0),
        "name": lambda r: r["name"],
        "grade": lambda r: -(r["grade"] or 0),
    }.get(sort, lambda r: -(r["score"] or 0))
    rows.sort(key=key)
    return {"server_time": time.strftime("%H:%M:%S"), "count": len(rows), "rows": rows[:max(1, maxn)],
            "styles": styles,
            "summary": {
                "strong_buy": sum(1 for r in rows if r["signal"] == "strong_buy"),
                "buy": sum(1 for r in rows if r["signal"] == "buy"),
                "hold": sum(1 for r in rows if r["signal"] == "hold"),
                "sell": sum(1 for r in rows if r["signal"] == "sell"),
                "avoid": sum(1 for r in rows if r["signal"] == "avoid"),
            }}


@app.get("/api/items/{item_id}")
def item_detail(item_id: int, days: int = 30, bucket: int = 3600):
    row = db.q1("SELECT * FROM items WHERE id=?", (item_id,))
    if not row:
        raise HTTPException(404, "品种不存在")
    fee = float(config.get("tax.sell_fee_pct", 5.0))
    since = int(time.time()) - days * 86400
    candles = db.candles(item_id, bucket, since)
    try:
        ext = json.loads(row["meta"] or "{}")
    except Exception:
        ext = {}
    a = analysis.analyze(candles, fee, ext) if candles else {}
    b = next((x for x in _board_styled(fee) if x["id"] == item_id), None)
    if b:
        _with_style([b])
    return {"item": dict(row), "analysis": a, "candles": candles, "board": b}


# ---------------- 账户 ----------------
@app.get("/api/account")
def account():
    acc = db.account()
    rows = _board()
    by_id = {r["id"]: r for r in rows}
    pos = []
    float_pnl = 0.0
    market_value = 0.0
    # 在制批次占用的成本也算资产，否则排产瞬间总资产会「凭空蒸发」
    wip_cost = sum(j.get("cost") or 0 for j in db.craft_jobs() if j.get("status") == "running")
    for p in db.positions():
        b = by_id.get(p["item_id"], {})
        price = b.get("price") or p["avg_cost"]
        pnl = (price - p["avg_cost"]) * p["qty"]
        float_pnl += pnl
        market_value += price * p["qty"]
        pos.append({**p, "name": b.get("name", "?"), "price": price,
                    "float_pnl": round(pnl, 0),
                    "pnl_pct": round(pnl / max(1, p["avg_cost"] * p["qty"]) * 100, 2),
                    "target": p["target"] or b.get("sell_ref"),
                    "signal": b.get("signal"), "score": b.get("score")})
    return {
        "balance": round(acc["balance"], 0),
        "start_balance": round(acc["start_balance"], 0),
        # 总权益 = 现金 + 持仓市值（不是现金 + 浮盈，否则开仓会把成本算丢）
        "equity": round(acc["balance"] + market_value + wip_cost, 0),
        "position_value": round(market_value, 0),
        "wip_cost": round(wip_cost, 0),
        "float_pnl": round(float_pnl, 0),
        "realized_pnl": round(db.realized_pnl(), 0),
        "total_pnl": round(acc["balance"] + market_value + wip_cost - acc["start_balance"], 0),
        "positions": pos,
    }


@app.get("/api/trades")
def trades(limit: int = 100, since: int = 0):
    return {"rows": db.trades(limit, since)}


# ---------------- 出手 ----------------
@app.get("/api/plan/flip")
def plan_flip(min_score: float = 60):
    return {"rows": flipper.scan(min_score)}


@app.post("/api/flip/run")
def run_flip():
    return scheduler.job_flip()


@app.post("/api/flip/buy")
def flip_buy(payload: dict = Body(...)):
    return flipper.buy(int(payload["item_id"]), int(payload["qty"]), float(payload["price"]),
                       float(payload["target"]) if payload.get("target") else None,
                       broker_mod.get_broker(), payload.get("note", "手动开仓"),
                       style=payload.get("style"))


@app.post("/api/flip/sell")
def flip_sell(payload: dict = Body(...)):
    return flipper.sell(int(payload["item_id"]), int(payload["qty"]), float(payload["price"]),
                        broker_mod.get_broker(), payload.get("note", "手动卖出"))


# ---------------- 自动倒子弹名单 ----------------
@app.get("/api/watch")
def watch_list():
    rows = db.watch_all()
    board = {b["id"]: b for b in _board()}
    held = {}
    for p in db.positions():
        held[p["item_id"]] = held.get(p["item_id"], 0) + int(p.get("qty") or 0)
    out = []
    for w in rows:
        b = board.get(w["item_id"]) or {}
        px = float(b.get("price") or 0)
        buy_at = float(w.get("buy") or 0)
        sell_at = float(w.get("sell") or 0)
        out.append({
            "item_id": w["item_id"],
            "name": b.get("name") or "#%s" % w["item_id"],
            "item_key": b.get("item_id"),
            "grade": b.get("grade"),
            "price": px,
            "style": w.get("style"),
            "buy": w.get("buy"),
            "sell": w.get("sell"),
            "qty": int(w.get("qty") or 0),
            "enabled": bool(w.get("enabled")),
            "created_at": w.get("created_at"),
            "last_action": w.get("last_action"),
            "note": w.get("note"),
            "to_buy": bool(px and buy_at and px <= buy_at * 1.005),
            "to_sell": bool(px and sell_at and px >= sell_at * 0.995),
            "holding": held.get(w["item_id"], 0),
            "net_pct": b.get("net_pct"),
            "worth_label": b.get("worth_label"),
        })
    return {"rows": out, "count": len(out)}


@app.get("/api/watch/{item_id}/script")
def watch_script(item_id: int):
    """某个品种在自动倒子弹里到底怎么跑：每一步都带真实参数。"""
    w = next((x for x in db.watch_all() if int(x["item_id"]) == item_id), None)
    if not w:
        return {"ok": False, "error": "这个品种不在名单里"}
    b = next((x for x in _board_styled() if int(x["id"]) == item_id), None) or {}
    sc = strategy.cfg()
    day = sc.get("day") or {}
    hold = sc.get("hold") or {}
    style = w.get("style") or b.get("style") or strategy.DAY
    is_day = style == strategy.DAY
    rule = day if is_day else hold
    label = strategy.LABELS.get(style, style)
    px = float(b.get("price") or 0)
    buy = float(w.get("buy") or 0)
    sell = float(w.get("sell") or 0)
    qty = int(w.get("qty") or 0)
    held = sum(int(p.get("qty") or 0) for p in db.positions() if int(p["item_id"]) == item_id)
    win = "–".join(rule.get("sell_window") or ["—", "—"])
    if is_day:
        stop = float(day.get("stop_pct") or 8)
        hours = int(day.get("max_hold_hours") or 30)
        off = float(day.get("sell_off_high_pct") or 3)
        steps = [
            "每 60 秒跑一轮「自动倒子弹」，先读现价与买入价",
            "现价 %.0f ≤ 买入价 ×1.005 = %.0f 时，用可用余额买入 %d 发；余额不够就跳过这轮" % (px, buy * 1.005, qty),
            "买入后按 %.0f 挂卖（比近期最高让 %.0f%%，且不低于成本 +3%%）" % (sell, off),
            "只在这段时段卖出：%s；现价 ≥ 卖出价 ×0.98 = %.0f 就卖掉 %d 发" % (win, sell * 0.98, qty),
            "风控：跌破成本 %.0f%% 止损；持仓超过 %d 小时还没成交，让价 1%% 离场" % (stop, hours),
        ]
        rule_lines = [
            "空间门槛：离近期最高 ≥ %.0f%%" % float(day.get("min_space_pct") or 15),
            "单发利润 ≥ %.0f 哈夫币，等级 %d–%d" % (float(day.get("min_unit_profit") or 100),
                                            int(day.get("min_grade") or 2), int(day.get("max_grade") or 4)),
            "批量 %d 发一组，卖出时段 %s" % (int(day.get("batch") or 200), win),
        ]
        trigger = "行情每 60 秒刷新一次；到价建仓，买入即挂卖"
    else:
        stop = float(hold.get("stop_pct") or 10)
        days = int(hold.get("max_days") or 15)
        steps = [
            "每 60 秒跑一轮「自动倒子弹」，先读现价与买入价",
            "现价 %.0f ≤ 买入价 ×1.005 = %.0f 时，买入 %d 发（这个品种 30 日跌幅要 ≥ %.0f%% 才进囤货）"
            % (px, buy * 1.005, qty, float(hold.get("min_drop_pct") or 12)),
            "挂着等回到 %.0f 再卖（目标 +%.0f%%，或稳妥卖价更高时按稳妥卖价）"
            % (sell, float(hold.get("target_pct") or 15)),
            "卖出时段 %s，其余时间只挂着不追价" % win,
            "风控：跌破成本 %.0f%% 止损；最长持有 %d 天" % (stop, days),
        ]
        rule_lines = [
            "跌幅门槛：30 日跌幅 ≥ %.0f%%" % float(hold.get("min_drop_pct") or 12),
            "净利门槛 ≥ %.0f%%，等级 ≥ %d" % (float(hold.get("min_net_pct") or 16), int(hold.get("min_grade") or 3)),
            "目标 +%.0f%%，止损 %.0f%%，最长 %d 天" % (float(hold.get("target_pct") or 15), stop, days),
        ]
        trigger = "行情每 60 秒刷新一次；跌到位分批接，回到目标价再出"
    if held > 0 and px and sell:
        state = "已持仓 %d 发，现价 %.0f，离卖出价还差 %+.1f%%" % (held, px, (sell / px - 1) * 100)
    elif px and buy:
        gap = (px / buy - 1) * 100
        state = ("现价 %.0f，比买入价高 %.1f%%，等回落到 %.0f" % (px, gap, buy) if gap > 0
                 else "现价 %.0f 已在买入价附近，下一轮就会动手" % px)
    else:
        state = "参数不全，先去名单里补买卖价"
    params = [
        "买入 %.0f" % buy, "卖出 %.0f" % sell, "数量 %d 发" % qty, "打法 %s" % label,
        "卖出时段 %s" % win, "止损 %.0f%%" % stop,
        "净利 %s%%" % (b.get("net_pct") if b.get("net_pct") is not None else "—"),
    ]
    return {"ok": True, "item_id": item_id,
            "name": b.get("name") or f"#{item_id}", "style": style, "style_label": label,
            "trigger": trigger, "steps": steps, "params": params,
            "rule_lines": rule_lines, "state": state, "last_action": w.get("last_action") or ""}


def _watch_add(payload: dict, board: list | None = None) -> dict:
    """加入自动倒子弹：同一品种只留一条，重复调用就是更新参数。"""
    try:
        item_id = int(payload.get("item_id") or 0)
    except (TypeError, ValueError):
        item_id = 0
    if not item_id:
        return {"ok": False, "item_id": item_id, "error": "缺少 item_id"}
    rows = board if board is not None else _board()
    b = next((x for x in rows if x["id"] == item_id), None)
    if not b:
        return {"ok": False, "error": "没有这个品种"}
    _with_style([b])
    px = float(b.get("price") or 0)
    buy_at = payload.get("buy")
    sell_at = payload.get("sell")
    qty = payload.get("qty")
    style = payload.get("style") or b.get("style")
    buy_at = float(buy_at) if buy_at else float(b.get("style_buy") or b.get("buy_ref") or px)
    sell_at = float(sell_at) if sell_at else float(b.get("style_sell") or b.get("sell_ref") or px * 1.15)
    if not qty:
        qty = int(b.get("batch") or 200)
    if sell_at <= buy_at:
        return {"ok": False, "error": "卖出价要高于买入价"}
    w = db.watch_upsert(item_id, style=style, buy=round(buy_at, 1), sell=round(sell_at, 1),
                        qty=int(qty), note=payload.get("note") or "详情页加入")
    db.add_run("watch", "ok", f"加入自动倒子弹：{b.get('name')}", {"item_id": item_id})
    return {"ok": True, "item": w, "name": b.get("name"),
            "message": f"已加入自动倒子弹：{b.get('name')} 买 {buy_at:,.0f} 卖 {sell_at:,.0f} × {int(qty)}"}


@app.post("/api/watch")
def watch_add(payload: dict = Body(...)):
    """加入自动倒子弹（单个）。"""
    return _watch_add(payload)


@app.post("/api/watch/batch")
def watch_batch(payload: dict = Body(...)):
    """批量加入：一次勾几个品种，按各自打法算好买卖价再写名单。"""
    raw = payload.get("item_ids") or payload.get("ids") or []
    if isinstance(raw, (int, str)):
        raw = [raw]
    ids = []
    for x in raw:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {"ok": False, "error": "先勾几个品种"}
    board = _board()
    added, skipped = [], []
    for iid in ids[:40]:
        r = _watch_add({"item_id": iid, "style": payload.get("style"),
                        "note": payload.get("note") or "批量加入"}, board)
        if r.get("ok"):
            added.append(r.get("name"))
        else:
            skipped.append({"item_id": iid, "error": r.get("error")})
    msg = f"加入 {len(added)} 个品种"
    if skipped:
        msg += f"，{len(skipped)} 个跳过"
    return {"ok": True, "added": added, "skipped": skipped,
            "count": len(db.watch_all()), "message": msg}


@app.delete("/api/watch/{item_id}")
def watch_remove(item_id: int):
    db.watch_delete(item_id)
    return {"ok": True}


@app.post("/api/watch/run")
def watch_run():
    return flipper.run_watch(broker_mod.get_broker())


@app.get("/api/recommend")
def recommend_list():
    """视频推荐清单：型号 + 视频给的价位 + 现价是否到价。"""
    return recommend.rows()


@app.post("/api/recommend/reset")
def recommend_reset():
    return recommend.reset()


@app.get("/api/recommend/picks")
def recommend_picks(limit: int = 0):
    """每日推荐：按评分、净利与 7 日预测综合排序，只出判为日抛/囤货且净利为正的品种。"""
    return recommend.picks(limit)


@app.post("/api/strategy/pick")
def strategy_pick(payload: dict = Body(...)):
    """图上点选某一天 → 以那天的波幅为样本，自动配置日抛的空间门槛。"""
    item_id = int(payload.get("item_id") or 0)
    buy = float(payload.get("buy") or 0)
    sell = float(payload.get("sell") or 0)
    qty = int(payload.get("qty") or 0)
    pct_v = float(payload.get("pct") or 0)
    ts = int(payload.get("ts") or 0)
    if buy <= 0 or sell <= buy:
        return {"ok": False, "error": "买卖价不成立"}
    fee = float(config.get("tax.sell_fee_pct", 5.0))
    gross = (sell - buy) / buy * 100
    net = gross - fee
    space = round(max(8.0, min(80.0, pct_v if pct_v > 0 else gross)), 1)
    config.patch({"strategy": {"day": {"min_space_pct": space}}})
    row = db.q1("SELECT name FROM items WHERE id=?", (item_id,))
    name = row["name"] if row else f"#{item_id}"
    db.add_run("pick", "ok", f"{name} 点选配置：日抛空间门槛 {space}%",
               {"item_id": item_id, "ts": ts, "buy": buy, "sell": sell,
                "qty": qty, "gross_pct": round(gross, 2), "net_pct": round(net, 2)})
    return {"ok": True, "name": name, "buy": buy, "sell": sell,
            "gross_pct": round(gross, 2), "net_pct": round(net, 2),
            "space_pct": space, "saved": "strategy.day.min_space_pct"}


# ---------------- 特勤处 ----------------
@app.get("/api/craft")
def craft_board():
    craft.ensure_materials()
    slots = craft.slots()
    return {"rows": craft.evaluate(), "jobs": db.craft_jobs(),
            "depts": craft.depts(), "slots": slots,
            "slot_count": craft.slot_count(), "free_slots": craft.free_slots(),
            "exclude": sorted(craft.excluded()),
            "auto_fill": bool(config.get("craft.auto_fill", True)),
            "materials": db.materials(),
            "live": bool(config.get("craft.live", False)) or config.get("mode") == "live",
            "plan": [p["id"] for p in craft.plan()]}


@app.post("/api/craft/start")
def craft_start(payload: dict = Body(...)):
    return craft.start(payload["recipe_id"], payload.get("qty"),
                       broker_mod.get_craft_broker(),
                       payload.get("dept"), payload.get("slot"))


@app.post("/api/craft/exclude")
def craft_exclude(payload: dict = Body(...)):
    rid = str(payload.get("recipe_id") or "")
    if not rid:
        return {"ok": False, "error": "缺少 recipe_id"}
    on = bool(payload.get("on", True))
    cur = craft.set_excluded(rid, on)
    db.add_run("craft", "ok", f"{'排除' if on else '恢复'}配方 {rid}，现在排除 {len(cur)} 个")
    return {"ok": True, "exclude": cur}


@app.post("/api/craft/run")
def craft_run():
    return scheduler.job_craft()


@app.get("/api/craft/recipes")
def recipes():
    return {"rows": craft.load_recipes()}


@app.post("/api/craft/recipes")
def save_recipes(payload: dict = Body(...)):
    rows = payload.get("rows") or []
    craft.save_recipes(rows)
    return {"ok": True, "count": len(rows)}


@app.post("/api/materials")
def set_material(payload: dict = Body(...)):
    db.upsert_material(payload["name"], float(payload["unit_price"]))
    return {"ok": True}


# ---------------- 任务与设置 ----------------
@app.get("/api/tasks")
def tasks():
    return {"rows": db.list_tasks(), "scheduler": scheduler.status()}


@app.post("/api/tasks")
def task_add(payload: dict = Body(...)):
    tid = db.add_task(payload["name"], payload.get("kind", "flip"),
                      payload.get("schedule", "*/15 * * * *"), payload.get("payload") or {})
    return {"ok": True, "id": tid}


@app.patch("/api/tasks/{task_id}")
def task_patch(task_id: int, payload: dict = Body(...)):
    db.update_task(task_id, **payload)
    return {"ok": True}


@app.delete("/api/tasks/{task_id}")
def task_del(task_id: int):
    db.delete_task(task_id)
    return {"ok": True}


@app.post("/api/jobs/{kind}/run")
def run_job_now(kind: str):
    """手动触发一个周期任务（与 UI 上「立即运行」对应）。"""
    from . import scheduler as sched
    res = sched.run_now(kind)
    return res if isinstance(res, dict) else {"ok": True, "result": res}


@app.get("/api/settings")
def settings():
    cfg = config.load()
    return {"config": cfg, "mode": cfg.get("mode", "paper")}


@app.patch("/api/settings")
def settings_patch(payload: dict = Body(...)):
    # 先套一套预设，再用 payload 里的具体数值覆盖（用户手改优先）
    preset = (payload.get("risk") or {}).get("preset")
    if preset:
        config.apply_risk_preset(preset)
    # 只有深色：任何来源（老配置 / 前端残留 / 外部调用）想写 light 或 system 都改回 dark
    appr = payload.get("appearance")
    if isinstance(appr, dict):
        appr["mode"] = "dark"
    cfg = config.patch(payload)
    return {"ok": True, "config": cfg}



# ---------------- 配置目录：所有选项都能改（data/config/*.json） ----------------
@app.get("/api/config/dir")
def config_dir():
    """配置目录位置 + 每一段的键数与修改时间 + 可改键的默认值清单。"""
    config.ensure_files()
    return {
        "dir": config.CONFIG_DIR,
        "root": config.CONFIG_PATH,
        "sections": config.sections_info(),
        "schema": {name: {k: {"type": type(v).__name__, "default": v} for k, v in (config.DEFAULTS.get(name) or {}).items()}
                   for name in config.sections()},
    }


@app.get("/api/config/file/{name}")
def config_file(name: str):
    try:
        text = config.read_section_text(name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "name": name, "path": config.section_path(name), "text": text,
            "defaults": config.DEFAULTS.get(name) or {}}


@app.put("/api/config/file/{name}")
def config_file_save(name: str, payload: dict = Body(...)):
    text = payload.get("text") or ""
    try:
        data = config.write_section_text(name, text)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    db.add_run("config", "ok", "改写配置段 %s（%d 个键）" % (name, len(data)))
    return {"ok": True, "name": name, "data": data,
            "note": "已保存并生效；调度间隔类改动需要重启程序"}


@app.post("/api/config/open")
def config_open():
    """在资源管理器里打开配置目录（本地单机工具）。"""
    config.ensure_files()
    try:
        if os.name == "nt":
            os.startfile(config.CONFIG_DIR)  # noqa: S606
        else:
            import subprocess
            subprocess.Popen(["xdg-open", config.CONFIG_DIR])
    except Exception as exc:
        return {"ok": False, "error": str(exc), "dir": config.CONFIG_DIR}
    return {"ok": True, "dir": config.CONFIG_DIR}


# ---------------- 自定义背景图（用户自己上传，落 data/bg） ----------------
BG_DIR = os.path.join(config.DATA_DIR, "bg")


def _bg_max_bytes() -> int:
    """背景图大小上限：读 config.ui.bg_max_mb（默认 8MB），1~64MB 之间。"""
    try:
        mb = float(config.get("ui.bg_max_mb", 8))
    except Exception:
        mb = 8.0
    mb = max(1.0, min(64.0, mb))
    return int(mb * 1024 * 1024)
_BG_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}


def _bg_ext(raw: bytes) -> str:
    """按文件头判类型，不信前端给的扩展名。"""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw.startswith(b"GIF8"):
        return "gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return ""


def _bg_path() -> str:
    """当前自定义背景图路径，没有就返回空串。"""
    if not os.path.isdir(BG_DIR):
        return ""
    for name in sorted(os.listdir(BG_DIR)):
        if name.startswith("custom."):
            return os.path.join(BG_DIR, name)
    return ""


@app.post("/api/appearance/background")
def bg_upload(payload: dict = Body(...)):
    data = str(payload.get("data") or "")
    if data.startswith("data:") and "," in data:
        data = data.split(",", 1)[1]
    if not data:
        raise HTTPException(400, "没有收到图片数据")
    try:
        raw = base64.b64decode(data)
    except Exception:
        raise HTTPException(400, "图片数据解不开，重新选一张试试")
    _max_bg = _bg_max_bytes()
    if len(raw) > _max_bg:
        raise HTTPException(413, "图片太大：%0.1fMB，上限 %0.0fMB"
                            % (len(raw) / 1048576.0, _max_bg / 1048576.0))
    ext = _bg_ext(raw)
    if not ext:
        raise HTTPException(400, "只认 PNG / JPG / WEBP / GIF")
    os.makedirs(BG_DIR, exist_ok=True)
    for name in os.listdir(BG_DIR):
        if name.startswith("custom."):
            try:
                os.remove(os.path.join(BG_DIR, name))
            except OSError:
                pass
    final = os.path.join(BG_DIR, "custom." + ext)
    tmp = final + ".part"
    with open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, final)
    stamp = str(int(time.time() * 1000))
    config.patch({"appearance": {"bg": "custom", "bg_image": stamp}})
    return {"ok": True, "name": "custom." + ext, "ext": ext, "bytes": len(raw), "v": stamp}


@app.get("/api/appearance/background")
def bg_get():
    path = _bg_path()
    if not path:
        raise HTTPException(404, "还没有上传自定义背景图")
    ext = path.rsplit(".", 1)[-1].lower()
    return FileResponse(path, media_type=_BG_MIME.get(ext, "image/png"))


@app.delete("/api/appearance/background")
def bg_delete():
    path = _bg_path()
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
    config.patch({"appearance": {"bg": "photo", "bg_image": ""}})
    return {"ok": True}

@app.get("/api/risk/presets")
def risk_presets():
    return {"presets": config.risk_presets(), "current": config.get("risk.preset") or "standard"}


@app.get("/api/runs")
def runs(limit: int = 120):
    return {"rows": db.runs(limit)}


# ---------------- 风控 ----------------
@app.get("/api/guard")
def guard_status():
    return guard_mod.guard().status()


@app.post("/api/guard/{action}")
def guard_action(action: str):
    g = guard_mod.guard()
    if action == "resume":
        g.resume()
        return {"ok": True, "status": g.status()}
    if action == "stop":
        g.stop("用户手动停机")
        return {"ok": True, "status": g.status()}
    if action == "break":
        secs = g.take_break()
        return {"ok": True, "seconds": secs, "status": g.status()}
    raise HTTPException(400, "未知动作")


@app.post("/api/market/poll")
def market_poll():
    out = scheduler.job_market()
    _board_drop()
    return out


# ---------------- 标定 ----------------
@app.get("/api/calib/profile")
def calib_profile():
    return vision.load_profile()


@app.post("/api/calib/anchor")
def calib_anchor(payload: dict = Body(...)):
    prof = vision.load_profile()
    prof.setdefault("anchors", {})[payload["name"]] = [int(payload["x"]), int(payload["y"])]
    prof.setdefault("source", {})[payload["name"]] = "sampled"
    p = vision.save_profile(prof)
    return {"ok": True, "path": p, "anchors": prof["anchors"]}


@app.get("/api/calib/shot")
def calib_shot():
    win = vision.find_window()
    if not win:
        raise HTTPException(400, "找不到游戏窗口，请先启动游戏（无边框窗口模式）")
    vision.activate(win["hwnd"])
    time.sleep(0.3)
    img = vision.capture(win)
    return {"ok": True, "size": [win["w"], win["h"]], "image": vision.shot_b64(img),
            "base": [1920, 1080]}


# ---------------- 账号 ----------------
@app.post("/api/auth/login")
def auth_login(request: Request, payload: dict = Body(...)):
    key = _client_key(request)
    wait = _login_locked(key)
    if wait:
        raise HTTPException(429, f"登录失败次数过多，请 {wait} 秒后再试")
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    row = auth.verify(username, password)
    if not row:
        _login_fail(key)
        db.add_run("auth", "err", f"登录失败：{username or '(空)'}")
        raise HTTPException(401, "账号或密码不正确")
    _login_fails.pop(key, None)
    token = auth.issue(row["id"], request.headers.get("user-agent", ""))
    db.add_run("auth", "ok", f"登录成功：{row['username']}")
    resp = JSONResponse({"ok": True, "user": {"username": row["username"], "role": row["role"],
                                              "must_change": bool(row["must_change"])}})
    resp.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", path="/")
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.revoke(request.cookies.get(auth.COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/auth/me")
def auth_me(request: Request):
    u = getattr(request.state, "user", None)
    if not u:
        raise HTTPException(401, "未登录")
    return {"user": u, "default_password": u["username"] == auth.DEFAULT_USER and u["must_change"]}


@app.post("/api/auth/password")
def auth_password(request: Request, payload: dict = Body(...)):
    u = getattr(request.state, "user", None)
    if not u:
        raise HTTPException(401, "未登录")
    ok, msg = auth.change_password(u["id"], str(payload.get("old") or ""), str(payload.get("new") or ""))
    if not ok:
        raise HTTPException(400, msg)
    token = auth.issue(u["id"], request.headers.get("user-agent", ""))
    db.add_run("auth", "ok", f"修改密码：{u['username']}")
    resp = JSONResponse({"ok": True, "message": msg})
    resp.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", path="/")
    return resp


@app.get("/api/auth/users")
def auth_users():
    rows = db.q("SELECT id, username, role, created_at, last_login FROM users ORDER BY id")
    return {"rows": [dict(r) for r in rows]}


@app.post("/api/auth/users")
def auth_user_add(payload: dict = Body(...)):
    name = str(payload.get("username") or "").strip()
    pwd = str(payload.get("password") or "")
    if len(name) < 3:
        raise HTTPException(400, "用户名至少 3 位")
    if len(pwd) < 6:
        raise HTTPException(400, "密码至少 6 位")
    if db.q1("SELECT id FROM users WHERE username=?", (name,)):
        raise HTTPException(400, "用户名已存在")
    auth.create_user(name, pwd, str(payload.get("role") or "admin"))
    db.add_run("auth", "ok", f"新建账号：{name}")
    return {"ok": True}


# ---------------- 价格预测 ----------------
@app.get("/api/predict/board")
def predict_board(horizon: int = 7):
    rows = predict.board(max(1, min(30, horizon)))
    ok = [r for r in rows if r.get("ok")]
    return {
        "horizon": horizon,
        "rows": rows,
        "summary": {
            "total": len(rows), "ok": len(ok),
            "up": sum(1 for r in ok if r["direction"] == "up"),
            "down": sum(1 for r in ok if r["direction"] == "down"),
            "flat": sum(1 for r in ok if r["direction"] == "flat"),
            "avg_exp": round(sum(r["exp_pct"] for r in ok) / len(ok), 2) if ok else 0,
        },
    }


@app.get("/api/predict/{item_id}")
def predict_item(item_id: int, horizon: int = 14):
    it = db.q1("SELECT id,name FROM items WHERE id=?", (item_id,))
    if not it:
        raise HTTPException(404, "品种不存在")
    res = predict.item(item_id, it["name"], max(1, min(60, horizon)))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "预测失败")
    return res


@app.post("/api/predict/run")
def predict_run(horizon: int = 7):
    return predict.refresh(max(1, min(30, horizon)))


# ---------------- 积木流程 ----------------
@app.get("/api/flows")
def flows_list():
    return {"rows": flows.list_flows(), "catalog": flows.catalog()}


@app.get("/api/flows/catalog")
def flows_catalog():
    return flows.catalog()


@app.post("/api/flows")
def flows_create(payload: dict = Body(default={})):
    return flows.create(payload)


@app.patch("/api/flows/{flow_id}")
def flows_update(flow_id: int, payload: dict = Body(default={})):
    f = flows.update(flow_id, payload)
    if not f:
        raise HTTPException(404, "流程不存在")
    return f


@app.delete("/api/flows/{flow_id}")
def flows_delete(flow_id: int):
    if not flows.delete(flow_id):
        raise HTTPException(404, "流程不存在")
    return {"ok": True}


@app.post("/api/flows/{flow_id}/run")
def flows_run(flow_id: int):
    res = flows.run(flow_id, trigger="manual")
    if not res.get("ok") and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


@app.get("/api/flows/{flow_id}/runs")
def flows_runs(flow_id: int, limit: int = 20):
    return {"rows": flows.runs_of(flow_id, max(1, min(100, limit)))}


# ---------------- 自定义任务（录制 / 步骤编排） ----------------
@app.get("/api/scripts/catalog")
def scripts_catalog():
    return taskengine.catalog()


@app.get("/api/scripts")
def scripts_list():
    return {"rows": taskengine.list_scripts(), "catalog": taskengine.catalog()}


@app.post("/api/scripts")
def scripts_create(payload: dict = Body(...)):
    name = (payload.get("name") or "").strip() or "未命名任务"
    steps = payload.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise HTTPException(400, "任务至少要有一个步骤")
    sid = taskengine.create(
        name, steps,
        mode=payload.get("mode") or "background",
        interval=int(payload.get("interval") or 0),
        timeline=payload.get("timeline") or [],
        target=payload.get("target") or {},
        source=payload.get("source") or "manual",
        replay=payload.get("replay") or "steps",
    )
    return {"ok": True, "id": sid}


@app.patch("/api/scripts/{script_id}")
def scripts_update(script_id: int, payload: dict = Body(...)):
    if not taskengine.get(script_id):
        raise HTTPException(404, "任务不存在")
    fields = {k: payload[k] for k in
              ("name", "enabled", "mode", "interval", "steps", "timeline", "target", "replay")
              if k in payload}
    taskengine.update(script_id, **fields)
    return {"ok": True, "task": taskengine.get(script_id)}


@app.delete("/api/scripts/{script_id}")
def scripts_delete(script_id: int):
    taskengine.delete(script_id)
    return {"ok": True}


@app.post("/api/scripts/run")
def scripts_run_adhoc(payload: dict = Body(...)):
    steps = payload.get("steps") or []
    timeline = payload.get("timeline") or []
    replay = payload.get("replay") or "steps"
    if not steps and not (replay == "timeline" and timeline):
        raise HTTPException(400, "还没有步骤，先录制或拖几个进来")
    task = {"name": payload.get("name") or "临时任务",
            "mode": payload.get("mode") or "background",
            "steps": steps, "timeline": timeline, "replay": replay,
            "target": payload.get("target") or {}}
    return taskengine.run(task)


@app.post("/api/scripts/{script_id}/run")
def scripts_run(script_id: int):
    task = taskengine.get(script_id)
    if not task:
        raise HTTPException(404, "任务不存在")
    return taskengine.run(task)


@app.get("/api/scripts/{script_id}/runs")
def scripts_runs(script_id: int, limit: int = 20):
    return {"rows": taskengine.runs_of(script_id, max(1, min(100, limit)))}


# ---------------- 录制 ----------------
@app.get("/api/record/status")
def record_status():
    return recorder.REC.status()


@app.post("/api/record/start")
def record_start():
    res = recorder.REC.start()
    if res.get("ok"):
        db.add_run("record", "ok", "开始录制操作")
    return res


@app.post("/api/record/stop")
def record_stop():
    res = recorder.REC.stop()
    raw = recorder.REC.events if isinstance(res.get("timeline"), list) else []
    if res.get("ok"):
        db.add_run("record", "ok", "录到 %d 个事件，生成 %d 步" % (res.get("count", 0), len(res.get("steps") or [])),
                   {"count": res.get("count"), "steps": len(res.get("steps") or []), "raw": len(raw)})
    return res


# ---------------- 远程画面（本机游戏窗口） ----------------
@app.get("/api/remote/window")
def remote_window():
    win = vision.find_window()
    if not win:
        return {"found": False, "title": "", "w": 0, "h": 0}
    img = vision.capture(win)
    h, w = img.shape[:2]
    return {"found": True, "title": win.get("title") or "", "hwnd": win.get("hwnd"), "w": w, "h": h}


@app.get("/api/remote/frame")
def remote_frame(w: int = 1280, q: int = 62):
    import cv2

    win = vision.find_window()
    if not win:
        raise HTTPException(404, "没有找到游戏窗口，先把游戏打开")
    img = vision.capture(win)
    h, iw = img.shape[:2]
    if w and 320 <= w < iw:
        img = cv2.resize(img, (int(w), max(1, int(h * w / iw))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), max(30, min(90, q))])
    if not ok:
        raise HTTPException(500, "画面编码失败")
    return Response(content=buf.tobytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@app.get("/api/remote/stream")
def remote_stream(w: int = 1280, q: int = 68, fps: int = 10):
    """MJPEG 单连接流：一次请求持续推帧，省掉每帧一个 HTTP 请求的开销。

    前端用 <img src> 直接显示，浏览器自己解码；断开连接时生成器收到 GeneratorExit 结束。
    """
    import cv2

    win = vision.find_window()
    if not win:
        raise HTTPException(404, "没有找到游戏窗口，先把游戏打开")
    fps = max(1, min(20, int(fps or 10)))
    gap = 1.0 / fps
    width = int(w or 1280)
    quality = max(30, min(90, int(q or 68)))

    def gen():
        while True:
            t0 = time.time()
            try:
                cur = vision.find_window()
                if not cur:
                    break
                img = vision.capture(cur)
            except Exception:
                break
            if img is None or getattr(img, "size", 0) == 0:
                break
            h, iw = img.shape[:2]
            if width and 320 <= width < iw:
                img = cv2.resize(img, (width, max(1, int(h * width / iw))),
                                 interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if not ok:
                break
            data = buf.tobytes()
            yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                   + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            used = time.time() - t0
            if used < gap:
                time.sleep(gap - used)

    return StreamingResponse(
        gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@app.post("/api/remote/input")
def remote_input(payload: dict = Body(...)):
    win = vision.find_window()
    if not win:
        raise HTTPException(404, "没有找到游戏窗口，先把游戏打开")
    kind = payload.get("kind") or "click"
    fx = float(payload.get("frameW") or 1280)
    fy = float(payload.get("frameH") or 720)
    x = float(payload.get("x") or 0) * 1920.0 / max(1.0, fx)
    y = float(payload.get("y") or 0) * 1080.0 / max(1.0, fy)
    try:
        be = wininput.for_window(win, mode=payload.get("mode") or config.get("game.input_mode", "background"))
        if kind == "click":
            be.click(x, y, payload.get("button") or "left", bool(payload.get("double")))
        elif kind == "move":
            be.move(x, y)
        elif kind == "wheel":
            be.wheel(x, y, int(payload.get("amount") or -1))
        elif kind == "key":
            be.key(payload.get("key") or "enter")
        elif kind == "type":
            be.type_text(payload.get("text") or "")
        elif kind == "paste":
            be.paste(payload.get("text") or "")
        else:
            raise HTTPException(400, "不认识的输入类型：" + kind)
    except wininput.InputError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


# ---------------- 防黑屋策略包 ----------------
@app.get("/api/hei")
def hei_status():
    return hei.status()


@app.patch("/api/hei")
def hei_update(payload: dict = Body(...)):
    return {"ok": True, "limits": hei.patch(payload)}


# ---------------- 子弹图标 ----------------
@app.get("/api/icons")
def item_icons():
    folder = os.path.join(config.APP_DIR, "static", "icons")
    out = {}
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.lower().endswith((".png", ".jpg", ".webp")):
                stem = os.path.splitext(name)[0]
                out[stem] = "/static/icons/" + quote(name)
    return {"icons": out, "count": len(out)}


@app.post("/api/flip/preset")
def flip_preset():
    """一键配置倒卖：套一套能立刻跑起来的推荐参数，并打开倒卖与调度。"""
    rec = {
        "enabled": True,
        "min_profit_pct": 8.0,
        "min_profit_abs": 120,
        "max_items_per_cycle": 5,
        "budget_per_cycle": 600000,
        "max_qty_per_item": 180,
        "min_grade": 3,
        "max_grade": 5,
        "only_signal_buy": True,
        "sell_on_target": True,
    }
    config.patch({"flip": rec, "scheduler": {"enabled": True}})
    db.add_run("flip", "ok", "一键配置：已套用推荐倒卖参数")
    return {"ok": True, "flip": config.get("flip")}


# ---------------- 游戏启动与登录（安装 / 启动 / 扫码） ----------------
@app.get("/api/boot/status")
def boot_status():
    return boot_mod.status()


@app.post("/api/boot/install")
def boot_install(payload: dict = Body(default={})):
    url = str((payload or {}).get("url") or "")
    local = str((payload or {}).get("path") or "")
    return boot_mod.install(url=url, local_path=local)


@app.post("/api/boot/launch")
def boot_launch():
    r = boot_mod.launch()
    if r.get("ok"):
        boot_mod.wait_window(int(config.get("game.boot.wait_window_s", 45) or 45))
    return r


@app.post("/api/boot/wait")
def boot_wait(payload: dict = Body(default={})):
    return boot_mod.wait_window(int((payload or {}).get("timeout") or 45))


@app.get("/api/boot/check")
def boot_check():
    return boot_mod.check_login()


@app.post("/api/boot/confirm")
def boot_confirm(payload: dict = Body(default={})):
    return boot_mod.confirm(str((payload or {}).get("by") or "manual"))


@app.post("/api/boot/reset")
def boot_reset():
    return boot_mod.reset()


@app.post("/api/boot/ensure")
def boot_ensure(payload: dict = Body(default={})):
    return boot_mod.ensure_ready(bool((payload or {}).get("auto_launch", True)))


@app.post("/api/boot/oneclick")
def boot_oneclick(payload: dict = Body(default={})):
    """一键装好并启动：没装就下载静默安装，装完启动并等窗口出现。"""
    p = payload or {}
    steps: list[dict] = []
    st = boot_mod.status()
    if not st.get("installed"):
        r = boot_mod.install(url=str(p.get("url") or ""), local_path=str(p.get("path") or ""))
        steps.append({"step": "install", "ok": bool(r.get("ok")),
                      "message": str(r.get("message") or r.get("error") or "")})
        if not r.get("ok"):
            return {"ok": False, "steps": steps, "status": boot_mod.status()}
    lr = boot_mod.launch()
    steps.append({"step": "launch", "ok": bool(lr.get("ok")),
                  "message": str(lr.get("message") or lr.get("error") or "")})
    if lr.get("ok"):
        wr = boot_mod.wait_window(int(config.get("game.boot.wait_window_s", 45) or 45)) or {}
        steps.append({"step": "wait_window",
                      "ok": bool(wr.get("ok") or wr.get("found")),
                      "message": str(wr.get("message") or "")})
    return {"ok": all(s["ok"] for s in steps), "steps": steps, "status": boot_mod.status()}


# ---------------- 本地保险箱（DPAPI） ----------------
@app.get("/api/vault")
def vault_list():
    return {"backend": vault.backend(), "items": vault.masked()}


@app.post("/api/vault")
def vault_put(payload: dict = Body(...)):
    key = str((payload or {}).get("key") or "")
    val = str((payload or {}).get("value") or "")
    return vault.put(key, val)


@app.delete("/api/vault/{key}")
def vault_drop(key: str):
    return vault.drop(key)


# ---------------- 静态页（单机模式）----------------
if _SERVE_STATIC:
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/config.js")
def client_config():
    """前端运行时配置：单机模式给出 local；拆分部署时这个文件由 Docker 前端的 nginx 提供（
    里面带后端地址与 Key），请求根本不会打到后端。这里保留一份，单机打开不会 404。"""
    body = ('window.__DA_CONFIG__ = { mode: "%s" };\n' % ("local" if _SERVE_STATIC else "remote"))
    return Response(body, media_type="application/javascript",
                    headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/")
def index():
    if not _SERVE_STATIC:
        return JSONResponse({
            "service": "Delta Ammo Desk backend",
            "version": APP_VERSION,
            "mode": "api",
            "hint": "这是后端 API 服务（serve_static=false）。前端请用 Docker 版，填后端地址 + API Key 连接。",
        })
    p = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(p):
        return JSONResponse({"error": "缺少 static/index.html"}, status_code=500)
    return FileResponse(p)


@app.get("/login")
def login_page(request: Request):
    if not _SERVE_STATIC:
        raise HTTPException(404, "API 模式不提供登录页")
    p = os.path.join(STATIC_DIR, "login.html")
    if not os.path.exists(p):
        return JSONResponse({"error": "缺少 static/login.html"}, status_code=500)
    return FileResponse(p)
