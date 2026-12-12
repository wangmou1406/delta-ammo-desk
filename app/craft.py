# -*- coding: utf-8 -*-
"""特勤处制造：四个制造台各自选品开工。

参考 MaaDeltaForce 的做法（不含它的云游戏外壳）：
- 四个台固定：技术中心（子弹）/ 工作台（零件）/ 制药台（药剂）/ 防具台（护甲）；
- 每台按「每小时净利」挑自己要造的东西，不被买/未解锁的自动排除并顺延下一个；
- 台在制就等它完工，不会重叠排产；
- 产出按成本价入仓，交给倒卖模块处理；仓库满只跳过该台并告警，不动仓库。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from . import config, db, market, paths

RECIPE_PATH = os.path.join(config.DATA_DIR, "recipes.json")

DEPTS = [
    {"key": "tech", "name": "技术中心", "kind": "子弹", "slot": 1},
    {"key": "workbench", "name": "工作台", "kind": "零件", "slot": 2},
    {"key": "pharmacy", "name": "制药台", "kind": "药剂", "slot": 3},
    {"key": "armor", "name": "防具台", "kind": "护甲", "slot": 4},
]
DEPT_BY_KEY = {d["key"]: d for d in DEPTS}


def depts() -> list[dict]:
    return [dict(d) for d in DEPTS]


def dept_of(recipe: dict | None) -> str:
    k = (recipe or {}).get("dept") or "tech"
    return k if k in DEPT_BY_KEY else "tech"


def load_recipes() -> list[dict]:
    if not os.path.exists(RECIPE_PATH):
        paths.ensure_seed("recipes.json")
    if not os.path.exists(RECIPE_PATH):
        return []
    with open(RECIPE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_recipes(recipes: list[dict]) -> None:
    with open(RECIPE_PATH, "w", encoding="utf-8") as f:
        json.dump(recipes, f, ensure_ascii=False, indent=2)


def material_prices() -> dict[str, float]:
    prices = {m["name"]: m["unit_price"] for m in db.materials()}
    for r in load_recipes():
        for inp in r.get("inputs", []):
            prices.setdefault(inp["mat"], inp.get("unit_price", 0))
    return prices


def ensure_materials() -> None:
    existing = {m["name"] for m in db.materials()}
    for r in load_recipes():
        for inp in r.get("inputs", []):
            if inp["mat"] not in existing:
                db.upsert_material(inp["mat"], float(inp.get("unit_price", 0)))
                existing.add(inp["mat"])


def excluded() -> set[str]:
    raw = config.get("craft.exclude", []) or []
    return {str(x) for x in raw if str(x).strip()}


def set_excluded(recipe_id: str, on: bool = True) -> list[str]:
    cur = sorted(excluded())
    if on and recipe_id not in cur:
        cur.append(recipe_id)
    if not on and recipe_id in cur:
        cur.remove(recipe_id)
    config.patch({"craft": {"exclude": cur}})
    return cur


def board_by_name(fee: float) -> dict[str, dict]:
    return {b["name"]: b for b in market.quote_board(fee)}


def evaluate(fee_pct: float | None = None) -> list[dict]:
    """每个配方的成本 / 产出价值 / 利润 / 每小时收益，带所属台。"""
    cfg = config.load()
    fee = fee_pct if fee_pct is not None else float(cfg["tax"]["sell_fee_pct"])
    mp = material_prices()
    board = board_by_name(fee)
    ex = excluded()
    out = []

    for r in load_recipes():
        cost = 0.0
        inputs = []
        missing = []
        for inp in r.get("inputs", []):
            up = float(mp.get(inp["mat"], inp.get("unit_price", 0)) or 0)
            if up <= 0:
                missing.append(inp["mat"])
            line = up * float(inp["qty"])
            cost += line
            inputs.append({**inp, "unit_price": up, "line_cost": round(line, 0)})

        b = board.get(r["output_item"])
        unit_sell = (b or {}).get("sell_ref") or (b or {}).get("price") or 0
        fallback = False
        if not unit_sell:
            unit_sell = float(r.get("unit_price") or 0)
            fallback = True
        out_qty = int(r.get("out_qty", 1))
        revenue = unit_sell * out_qty
        fee_amt = revenue * fee / 100.0
        profit = revenue - fee_amt - cost
        roi = (profit / cost * 100) if cost > 0 else 0
        minutes = int(r.get("minutes", 60)) or 60
        per_hour = profit / (minutes / 60.0)

        suggested_qty = 1
        if cost > 0:
            suggested_qty = max(1, min(int(r.get("daily_limit", 3)), 4))

        dept = dept_of(r)
        out.append({
            "id": r["id"],
            "name": r.get("name") or r["output_item"],
            "dept": dept,
            "dept_name": DEPT_BY_KEY[dept]["name"],
            "kind": DEPT_BY_KEY[dept]["kind"],
            "slot": DEPT_BY_KEY[dept]["slot"],
            "excluded": r["id"] in ex,
            "output_item": r["output_item"],
            "out_qty": out_qty,
            "minutes": minutes,
            "inputs": inputs,
            "cost": round(cost, 0),
            "unit_sell": round(unit_sell, 1),
            "price_fallback": fallback,
            "revenue": round(revenue, 0),
            "fee": round(fee_amt, 0),
            "profit": round(profit, 0),
            "roi_pct": round(roi, 1),
            "profit_per_hour": round(per_hour, 0),
            "missing_materials": missing,
            "grade": (b or {}).get("grade"),
            "market_price": (b or {}).get("price"),
            "signal": (b or {}).get("signal_label"),
            "suggested_qty": suggested_qty,
            "note": r.get("note", ""),
        })

    out.sort(key=lambda x: (-(x["roi_pct"] if x["cost"] > 0 else -999), -x["profit"]))
    return out


def slots() -> list[dict]:
    """四个台各自归位：谁在造什么、还要多久、空着的是哪台。"""
    running = [j for j in db.craft_jobs(active_only=True) if j.get("status") == "running"]
    recipe_dept = {r["id"]: dept_of(r) for r in load_recipes()}
    used: dict[str, dict] = {}
    leftovers: list[dict] = []
    for j in running:
        d = j.get("dept") or recipe_dept.get(j.get("recipe_id") or "") or ""
        if d in DEPT_BY_KEY and d not in used:
            used[d] = j
        else:
            leftovers.append(j)
    for j in leftovers:
        for d in DEPT_BY_KEY:
            if d not in used:
                used[d] = j
                break

    now = int(time.time())
    out = []
    for d in DEPTS:
        key = d["key"]
        j = used.get(key)
        item = {"slot": d["slot"], "dept": key, "dept_name": d["name"], "kind": d["kind"]}
        if not j:
            item.update({"job": None, "left_sec": 0, "progress": 0.0, "busy": False, "left_text": ""})
            out.append(item)
            continue
        fin = int(j.get("finish_at") or now)
        sta = int(j.get("started_at") or now)
        left = max(0, fin - now)
        total = max(1, fin - sta)
        item.update({"job": j, "left_sec": left,
                     "progress": round(min(1.0, 1 - left / total), 3), "busy": True,
                     "left_text": f"{left // 60} 分 {left % 60} 秒"})
        out.append(item)
    return out


def slot_count() -> int:
    """制造台数量：固定四台（技术中心/工作台/制药台/防具台）。"""
    return len(DEPTS)


def free_slots() -> list[int]:
    """还空着的台号，老前端按 slot 号用。"""
    return [s["slot"] for s in slots() if not s["busy"]]


def free_depts() -> list[str]:
    return [s["dept"] for s in slots() if not s["busy"]]


def best_of(dept: str, cfg: dict | None = None) -> dict | None:
    """某一个台上每小时净利最高、且没被排除的那个配方。"""
    cfg = cfg or config.load()
    rows = [e for e in evaluate()
            if e["dept"] == dept and not e["excluded"] and not e["missing_materials"]
            and e["profit"] > 0 and e["roi_pct"] >= cfg["craft"]["min_roi_pct"]]
    if not rows:
        return None
    rows.sort(key=lambda x: (-x["profit_per_hour"], -x["roi_pct"]))
    return rows[0]


def plan(cfg: dict | None = None) -> list[dict]:
    """每个空着的台挑一条最能赚的；台在制就跳过它。"""
    cfg = cfg or config.load()
    if not cfg["craft"]["enabled"]:
        return []
    picks = []
    for s in slots():
        if s["busy"]:
            continue
        b = best_of(s["dept"], cfg)
        if b:
            picks.append(b)
    return picks


def start(recipe_id: str, qty: int | None = None, broker: Any = None,
          dept: str | None = None, slot: int | None = None) -> dict:
    """排产到配方所属的那台（台在制就不能再排）。"""
    ev = {e["id"]: e for e in evaluate()}
    e = ev.get(recipe_id)
    if not e:
        return {"ok": False, "error": "配方不存在"}
    if e["excluded"]:
        return {"ok": False, "error": f"{e['name']} 已被排除，先恢复再排"}
    target = dept or e["dept"]
    if target not in DEPT_BY_KEY:
        return {"ok": False, "error": "没有这个制造台"}
    if target != e["dept"]:
        return {"ok": False,
                "error": f"{e['name']} 属于{DEPT_BY_KEY[e['dept']]['name']}，不能排到{DEPT_BY_KEY[target]['name']}"}
    busy = {s["dept"]: s for s in slots() if s["busy"]}
    if target in busy:
        return {"ok": False, "error": f"{DEPT_BY_KEY[target]['name']}正在生产，等它完工再排"}

    qty = int(qty or e["suggested_qty"])
    total_cost = e["cost"] * qty
    acc = db.account()
    if acc["balance"] < total_cost:
        return {"ok": False, "error": f"余额不足：需要 {total_cost:.0f}"}

    if broker is not None:
        res = broker.craft(e)
        if not res.get("ok"):
            return res

    db.set_balance(acc["balance"] - total_cost)
    job_id = db.add_craft_job(recipe_id, e["output_item"], e["out_qty"] * qty,
                              total_cost, "running", e["minutes"],
                              DEPT_BY_KEY[target]["slot"], target)
    db.add_run("craft", "ok",
               f"{DEPT_BY_KEY[target]['name']}排产 {e['name']} ×{qty}，成本 {total_cost:.0f}")
    return {"ok": True, "job_id": job_id, "cost": total_cost,
            "dept": target, "dept_name": DEPT_BY_KEY[target]["name"],
            "slot": DEPT_BY_KEY[target]["slot"]}


def settle_due() -> list[dict]:
    """到点完工：产出按成本价入仓（行情表里没有的产出只记日志，不硬塞）。"""
    now = int(time.time())
    done = []
    for j in db.craft_jobs(active_only=True):
        if j["status"] == "running" and j["finish_at"] and j["finish_at"] <= now:
            row = db.q1("SELECT id FROM items WHERE name=?", (j["item_name"],))
            if row:
                unit_cost = j["cost"] / max(1, j["qty"])
                db.add_position(row["id"], j["qty"], unit_cost)
                db.update_craft_job(j["id"], status="done")
                db.add_run("craft", "ok", f"制造完工：{j['item_name']} ×{j['qty']}")
            else:
                db.update_craft_job(j["id"], status="done")
                db.add_run("craft", "warn",
                           f"制造完工：{j['item_name']} ×{j['qty']}（行情表里没有这个产出，未入仓）")
            done.append(dict(j))
    return done


def run_plan(broker: Any = None) -> dict:
    settled = settle_due()
    picks = plan()
    started = []
    for p in picks:
        r = start(p["id"], p["suggested_qty"], broker)
        if r.get("ok"):
            started.append(f"{r['dept_name']}·{p['name']}")
        elif "正在生产" not in str(r.get("error")):
            db.add_run("craft", "warn", f"{p['name']} 没排上：{r.get('error')}")
    msg = f"完工 {len(settled)} 单，新排产 {len(started)} 单"
    db.add_run("craft", "ok", msg)
    return {"ok": True, "settled": len(settled), "started": started, "message": msg}
