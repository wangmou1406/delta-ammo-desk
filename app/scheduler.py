# -*- coding: utf-8 -*-
"""自动任务调度。

四种周期任务：
- 行情采集：每 poll_minutes 分钟拉一次公开行情页（纯 HTTP，不碰游戏）
- 倒卖循环：先止盈止损，再按预算开新仓
- 特勤处排产：按利润率挑配方，到点自动入仓
- 每日奖励：按 claim_time 领取
每个任务都带 jitter，避免每天在同一秒触发；跑完写 runs 表供 UI 查看。
"""
from __future__ import annotations

import random
import threading
import time
import traceback

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import broker as broker_mod, config, craft, db, flipper, flows, market, predict, taskengine

_sched: BackgroundScheduler | None = None
_lock = threading.RLock()


def _log(kind: str, fn, *a, **kw):
    t0 = time.time()
    try:
        res = fn(*a, **kw)
        db.add_run(kind, "ok", str((res or {}).get("message", "")) if isinstance(res, dict) else "",
                   {"result": res, "ms": int((time.time() - t0) * 1000)})
        return res
    except Exception as e:
        db.add_run(kind, "fail", f"{type(e).__name__}: {e}",
                   {"trace": traceback.format_exc()[-1200:]})
        return {"ok": False, "error": str(e)}


def job_scripts() -> dict:
    """自定义任务轮询：每 45 秒看一遍有没有到点的录制任务。"""
    try:
        ran = taskengine.tick()
        if ran:
            okn = sum(1 for r in ran if r.get("ok"))
            db.add_run("task", "ok" if okn else "fail",
                       "执行 %d 个自定义任务，成功 %d" % (len(ran), okn), {"ran": ran})
        return {"ran": ran, "count": len(ran)}
    except Exception as e:  # 单个任务出错不影响调度线程
        db.add_run("task", "fail", "自定义任务轮询出错：%s" % e)
        return {"ran": [], "error": str(e)}


def job_market() -> dict:
    return _log("market", market.poll_once)


def job_flip() -> dict:
    cfg = config.load()
    if not cfg["flip"]["enabled"]:
        return {"ok": False, "error": "倒卖未启用"}
    return _log("flip", flipper.run_cycle, broker_mod.get_broker(), cfg)


def job_craft() -> dict:
    cfg = config.load()
    if not cfg["craft"]["enabled"]:
        return {"ok": False, "error": "制造未启用"}
    return _log("craft", craft.run_plan, broker_mod.get_craft_broker())


def job_settle() -> dict:
    done = craft.settle_due()
    return {"ok": True, "settled": len(done)}


def job_daily() -> dict:
    cfg = config.load()
    if not cfg["daily"]["login_reward"]:
        return {"ok": False, "error": "每日奖励未启用"}
    if config.get("mode", "paper") == "live":
        from . import game
        res = game.client().claim_daily()
        db.add_run("daily", "ok" if res.get("ok") else "fail", str(res.get("error", "已领取")))
        return res
    db.add_run("daily", "ok", "模拟盘：跳过游戏内领取，已记录")
    return {"ok": True, "message": "模拟盘已记录"}


def job_predict() -> dict:
    """全量重算价格预测（10 分钟缓存到期后由它兜底刷新）。"""
    horizon = int(config.get("predict.horizon_days", 7) or 7)
    return _log("predict", predict.refresh, horizon)


def job_watch() -> dict:
    """自动倒子弹名单：到买入价建仓、到卖出价清仓。"""
    rows = db.watch_all()
    if not rows:
        return {"ok": True, "checked": 0, "message": "名单是空的"}
    return _log("watch", flipper.run_watch, broker_mod.get_broker())


def job_guard() -> dict:
    from . import guard
    g = guard.guard()
    ok, reason = g.check()
    if not ok and g.state.get("stopped_reason") == "" and reason.startswith("需要长休息"):
        secs = g.take_break()
        db.add_run("guard", "ok", f"强制休息 {secs} 秒")
    return {"ok": ok, "reason": reason}


def job_flows() -> dict:
    """积木流程轮询：每 45 秒看一遍有没有流程到点。"""
    try:
        res = flows.tick()
        ran = res.get("ran") or []
        if ran:
            okn = sum(1 for r in ran if r.get("ok"))
            db.add_run("flow", "ok" if okn else "fail",
                       f"执行 {len(ran)} 个流程，成功 {okn}",
                       {"ran": ran})
        return res
    except Exception as e:  # 单个流程出错不影响调度线程
        db.add_run("flow", "fail", f"{type(e).__name__}: {e}")
        return {"ok": False, "error": str(e)}


def start() -> bool:
    global _sched
    with _lock:
        if _sched and _sched.running:
            return False
        cfg = config.load()
        s = cfg.get("scheduler", {})
        _sched = BackgroundScheduler(timezone="Asia/Shanghai", job_defaults={
            "coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
        if s.get("enabled", True):
            _sched.add_job(job_market, IntervalTrigger(minutes=int(cfg["market"]["poll_minutes"]),
                                                       jitter=cfg["market"].get("min_poll_jitter_sec", 25)),
                           id="market", name="行情采集", replace_existing=True)
            _sched.add_job(job_flip, IntervalTrigger(minutes=int(s.get("flip_interval_minutes", 15)), jitter=30),
                           id="flip", name="倒卖循环", replace_existing=True)
            _sched.add_job(job_craft, IntervalTrigger(minutes=int(s.get("craft_interval_minutes", 30)), jitter=60),
                           id="craft", name="特勤处排产", replace_existing=True)
            _sched.add_job(job_predict, IntervalTrigger(minutes=int(s.get("predict_interval_minutes", 20)), jitter=45),
                           id="predict", name="价格预测", replace_existing=True)
            _sched.add_job(job_settle, IntervalTrigger(seconds=int(s.get("settle_seconds", 60))),
                           id="settle", name="完工入仓", replace_existing=True)
            _sched.add_job(job_guard, IntervalTrigger(seconds=int(s.get("guard_check_seconds", 120))),
                           id="guard", name="风控巡检", replace_existing=True)
            _sched.add_job(job_flows, IntervalTrigger(seconds=45, jitter=5),
                           id="flows", name="积木流程", replace_existing=True)
            _sched.add_job(job_scripts, IntervalTrigger(seconds=45, jitter=7),
                           id="scripts", name="自定义任务", replace_existing=True)
            _sched.add_job(job_watch, IntervalTrigger(seconds=int(s.get("watch_interval_seconds", 60)), jitter=10),
                           id="watch", name="自动倒子弹", replace_existing=True)
            hh, mm = (cfg["daily"]["claim_time"] or "09:10").split(":")
            _sched.add_job(job_daily, CronTrigger(hour=int(hh), minute=int(mm) + random.randint(0, 6)),
                           id="daily", name="每日奖励", replace_existing=True)
        _sched.start()
        db.add_run("system", "ok", "调度器已启动")
        return True


def stop() -> None:
    global _sched
    with _lock:
        if _sched and _sched.running:
            _sched.shutdown(wait=False)
            db.add_run("system", "ok", "调度器已停止")
        _sched = None


def status() -> list[dict]:
    if not _sched or not _sched.running:
        return []
    out = []
    for j in _sched.get_jobs():
        out.append({
            "id": j.id,
            "name": j.name,
            "next_run": j.next_run_time.strftime("%Y-%m-%d %H:%M:%S") if j.next_run_time else None,
            "trigger": str(j.trigger),
        })
    return out


def running() -> bool:
    return bool(_sched and _sched.running)


def _describe(job: str, res) -> dict:
    """把任务结果翻成一句人话，前端直接 toast 出去。"""
    out = dict(res) if isinstance(res, dict) else {"ok": True}
    if out.get("error"):
        return out
    out.setdefault("ok", True)
    if out.get("message"):
        return out
    if job == "market":
        out["message"] = "行情已刷新 %d 个品种" % int(out.get("updated") or 0)
    elif job == "predict":
        out["message"] = "预测已重算：看涨 %d / 看跌 %d / 震荡 %d" % (
            int(out.get("up") or 0), int(out.get("down") or 0), int(out.get("flat") or 0))
    elif job == "flows":
        ran = out.get("ran") or []
        out["message"] = ("积木流程：执行了 %d 条" % len(ran)) if ran else "积木流程：当前没有到点的流程"
    elif job == "scripts":
        ran = out.get("ran") or []
        out["message"] = ("自定义任务：执行了 %d 个" % len(ran)) if ran else "自定义任务：当前没有到点的任务"
    elif job == "settle":
        out["message"] = "完工入仓 %d 批" % int(out.get("settled") or 0)
    elif job == "flip":
        out["message"] = "倒卖循环已跑完"
    elif job == "craft":
        out["message"] = "特勤处排产已跑完"
    elif job == "watch":
        acts = out.get("actions") or []
        out["message"] = out.get("message") or ("自动倒子弹：动作 %d 笔" % len(acts))
    elif job == "guard":
        out["message"] = str(out.get("reason") or "风控正常")
    else:
        out["message"] = "已执行"
    return out


def run_now(job: str) -> dict:
    table = {"market": job_market, "flip": job_flip, "craft": job_craft,
             "predict": job_predict, "settle": job_settle, "guard": job_guard,
             "flows": job_flows, "scripts": job_scripts, "daily": job_daily,
             "watch": job_watch}
    fn = table.get(job)
    if not fn:
        return {"ok": False, "error": "未知任务：" + str(job)}
    try:
        res = fn()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    return _describe(job, res)
