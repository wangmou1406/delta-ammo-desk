"""视频推荐清单：把 B 站教学视频点名的子弹与价位做成一张可查的盯盘表。

来源见 data/recommend.json（可用设置或直接改文件维护），默认内置《倒子弹焚决来咯》
（BV1ZsNq6EEy2）里给的 919 肉蛋价位：550 以下无脑入、320 以下能买一箩筐、标价 600 多，
补货时段在凌晨。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from . import db, market, paths

DEFAULT_RECS = [
    {
        "key": "919-rip",
        "title": "919 肉蛋",
        "name": "9x19mm RIP",
        "buy_hit": 550.0,
        "buy_low": 320.0,
        "ref_price": 600.0,
        "window": "凌晨补货",
        "source": "BV1ZsNq6EEy2 · 倒子弹焚决来咯",
        "primary": True,
        "note": "视频原话：550 以下无脑入、320 以下能买一箩筐、标价 600 多；量大管饱没人抢，利润薄但周转快。",
    },
    {
        "key": "919-ap63",
        "title": "9x19mm AP6.3（同族参考）",
        "name": "9x19mm AP6.3",
        "buy_hit": 320.0,
        "buy_low": 240.0,
        "ref_price": 396.0,
        "window": "凌晨补货",
        "source": "同族参考，价位按 919 肉蛋的规则折算",
        "primary": False,
        "note": "同口径低价款，按肉蛋的「320 以下一箩筐」往下折算，不是视频原话。",
    },
    {
        "key": "919-pbp",
        "title": "9x19mm PBP（同族参考）",
        "name": "9x19mm PBP",
        "buy_hit": 600.0,
        "buy_low": 450.0,
        "ref_price": 760.0,
        "window": "凌晨补货",
        "source": "同族参考，价位按 919 肉蛋的规则折算",
        "primary": False,
        "note": "穿甲款单价更高，门槛按比例上抬，不是视频原话。",
    },
]

_PATH = None


def _path() -> str:
    global _PATH
    if _PATH is None:
        d = os.path.join(paths.app_dir(), "data")
        os.makedirs(d, exist_ok=True)
        _PATH = os.path.join(d, "recommend.json")
        if not os.path.exists(_PATH):
            try:
                with open(_PATH, "w", encoding="utf-8") as f:
                    json.dump({"rows": DEFAULT_RECS}, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
    return _PATH


def load() -> list[dict]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get("rows") if isinstance(data, dict) else data
        if isinstance(rows, list) and rows:
            return rows
    except (OSError, ValueError):
        pass
    return DEFAULT_RECS


def _board_by_name() -> dict:
    fee = 5.0
    try:
        from . import config
        fee = float(config.get("tax.sell_fee_pct", 5.0))
    except Exception:
        pass
    out = {}
    for b in market.quote_board(fee):
        out[b.get("name")] = b
    return out


def rows() -> dict:
    """每条推荐带上库里现价与是否到价。"""
    board = _board_by_name()
    out = []
    for r in load():
        b = board.get(r.get("name")) or {}
        px = float(b.get("price") or 0)
        hit = float(r.get("buy_hit") or 0)
        low = float(r.get("buy_low") or 0)
        ref = float(r.get("ref_price") or 0)
        if px and hit:
            gap = (px - hit) / hit * 100.0
        else:
            gap = None
        if px and low and px <= low:
            state, label = "low", "一箩筐价"
        elif px and hit and px <= hit:
            state, label = "hit", "到价可入"
        else:
            state, label = "wait", "等回调"
        out.append({
            "key": r.get("key"),
            "title": r.get("title"),
            "name": r.get("name"),
            "item_id": b.get("id"),
            "item_key": b.get("item_id"),
            "grade": b.get("grade"),
            "price": px or None,
            "buy_hit": hit or None,
            "buy_low": low or None,
            "ref_price": ref or None,
            "gap_pct": round(gap, 1) if gap is not None else None,
            "state": state,
            "state_label": label,
            "window": r.get("window"),
            "source": r.get("source"),
            "note": r.get("note"),
            "primary": bool(r.get("primary")),
            "in_db": bool(b),
        })
    out.sort(key=lambda x: (0 if x["state"] == "low" else 1 if x["state"] == "hit" else 2,
                            0 if x["primary"] else 1))
    hit_n = len([x for x in out if x["state"] == "hit"])
    low_n = len([x for x in out if x["state"] == "low"])
    return {
        "ok": True,
        "rows": out,
        "summary": {"total": len(out), "hit": hit_n, "low": low_n,
                    "wait": len(out) - hit_n - low_n},
        "note": "价位来自视频口述，只作参考；到价后可以一键加进自动倒子弹名单。",
        "server_time": int(time.time()),
    }


def reset() -> dict:
    """把推荐清单复位成内置默认（UI 的「恢复默认」）。"""
    global _PATH
    _PATH = None
    try:
        p = _path()
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"rows": DEFAULT_RECS}, f, ensure_ascii=False, indent=2)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "count": len(DEFAULT_RECS)}

# ---------------- 每日推荐：从全量行情里挑几款现在就能下手的 ----------------

def _pick_reason(b, tag, pr, style):
    parts = []
    if style == "day":
        sp = tag.get("space_pct")
        if sp:
            parts.append(f"离近期最高还有 {sp:.1f}% 空间")
        parts.append("当天买当天挂，走日抛")
    else:
        chg = b.get("chg30")
        if chg is not None:
            parts.append(f"30 日跌 {abs(float(chg)):.0f}%")
        parts.append("低位分批接，等回到目标价")
    net = b.get("net_pct")
    if net:
        parts.append(f"按稳妥价卖净利 {float(net):.1f}%")
    d = (pr or {}).get("direction")
    if d == "up":
        parts.append(f"7 日预测看涨 {(pr or {}).get('exp_pct', 0):+.1f}%")
    elif d == "down":
        parts.append("预测偏弱，仓位收一点")
    s = b.get("score")
    if s:
        parts.append(f"综合评分 {float(s):.0f}")
    return "，".join(parts)


def weights() -> dict:
    """排名权重：读 config 的 recommend 段（缺键回默认）。

    默认：rank = 评分×0.55 + clamp(净利, -10~40)×0.6 + 预测加成
          看涨 +8 + 置信度/100×8 + 预期×1.5（预期封顶 6%），看跌 −8，囤货 +2
    """
    out = {
        "score_w": 0.55, "net_w": 0.6, "net_min": -10.0, "net_max": 40.0,
        "up_bonus": 8.0, "conf_w": 8.0, "exp_w": 1.5, "exp_cap": 6.0,
        "down_penalty": 8.0, "hold_bonus": 2.0, "limit": 6,
    }
    try:
        from . import config
        raw = (config.load() or {}).get("recommend") or {}
    except Exception:
        raw = {}
    for k, dv in out.items():
        if k not in raw:
            continue
        try:
            fv = float(raw[k])
        except (TypeError, ValueError):
            continue
        if not (fv == fv) or fv in (float("inf"), float("-inf")):
            continue
        out[k] = fv if isinstance(dv, float) else int(fv)
    return out


def picks(limit: int = 0) -> dict:
    """按评分、净利、预测与打法综合排序，返回当前最值得下手的几款。

    只从判为日抛/囤货、且净利为正的品种里挑，纯观察（watch）不进榜。
    limit 传 0 表示用 config.recommend.limit。
    """
    from . import config, predict, strategy

    W = weights()
    max_n = int(limit or W["limit"] or 6)
    try:
        fee = float(config.get("tax.sell_fee_pct", 5.0))
    except Exception:
        fee = 5.0
    board = market.quote_board(fee)
    try:
        preds = {r.get("item_id"): r for r in predict.board(7) if r.get("ok")}
    except Exception:
        preds = {}

    scored = []
    for b in board:
        pr = preds.get(b.get("id")) or {}
        try:
            tag = strategy.judge(strategy.from_board(b, pr))
        except Exception:
            continue
        style = tag.get("style")
        if style not in (strategy.DAY, strategy.HOLD):
            continue
        net = float(b.get("net_pct") or 0)
        if net <= 0:
            continue
        score = float(b.get("score") or 0)
        d = (pr.get("direction") or "flat")
        conf = float(pr.get("confidence") or 0)
        exp = float(pr.get("exp_pct") or 0)
        bonus = 0.0
        if d == "up":
            bonus += (W["up_bonus"] + min(1.0, conf / 100.0) * W["conf_w"]
                      + max(0.0, min(W["exp_cap"], exp)) * W["exp_w"])
        elif d == "down":
            bonus -= W["down_penalty"]
        if style == strategy.HOLD:
            bonus += W["hold_bonus"]
        net_c = max(W["net_min"], min(W["net_max"], net))
        rank = score * W["score_w"] + net_c * W["net_w"] + bonus
        scored.append((rank, {
            "id": b.get("id"),
            "item_id": b.get("item_id"),
            "name": b.get("name"),
            "grade": b.get("grade"),
            "price": b.get("price"),
            "chg30": b.get("chg30"),
            "score": round(score, 1),
            "net_pct": net,
            "style": style,
            "style_label": tag.get("style_label"),
            "buy": tag.get("style_buy") or b.get("buy_ref"),
            "sell": tag.get("style_sell") or b.get("sell_ref"),
            "batch": tag.get("batch"),
            "space_pct": tag.get("space_pct"),
            "pred_dir": d,
            "pred_exp": pr.get("exp_pct"),
            "pred_conf": pr.get("confidence"),
            "rank": round(rank, 1),
            "reason": _pick_reason(b, tag, pr, style),
        }))

    scored.sort(key=lambda x: -x[0])
    top = [x[1] for x in scored[:max(1, min(20, max_n))]]
    day_n = len([x for x in top if x["style"] == strategy.DAY])
    return {
        "ok": True,
        "rows": top,
        "summary": {
            "total": len(scored),
            "shown": len(top),
            "day": day_n,
            "hold": len(top) - day_n,
        },
        "note": "从全部品种里按评分、净利与 7 日预测综合排序，只含判为日抛/囤货且净利为正的品种；点「加进自动倒子弹」会进名单让调度器按价位自动接。",
        "server_time": int(time.time()),
    }
