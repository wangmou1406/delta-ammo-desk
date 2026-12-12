# -*- coding: utf-8 -*-
"""行情源：公开行情站（paodao.org）+ 本地种子 + 历史回填。

刻意不碰游戏客户端/协议：行情采集走公开网页，零游戏侧风险；
只有真正下单/制造才需要游戏内操作（见 executor.game）。
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import time
from typing import Any

import httpx

from . import config, db, paths

SEED_PATH = os.path.join(config.DATA_DIR, "bullets.json")


def _seed_path() -> str:
    return paths.ensure_seed("bullets.json")
PAODAO_URL = "https://paodao.org/ammo"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

CALIBER_RE = re.compile(r"^(\d+(?:\.\d+)?x\d+(?:mm|R|BLK)|\.\d+\s?(?:ACP|AE|BLK|Gauge)|\d+Gauge|\d+\s?Gauge)", re.I)


def guess_caliber(name: str) -> str:
    m = CALIBER_RE.match(name.strip())
    if m:
        return m.group(1).replace(" ", "")
    head = name.split(" ")[0]
    return head if re.search(r"\d", head) else "其他"


def _clean(s: str) -> str:
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _num(s: str) -> float | None:
    s = (s or "").replace(",", "").replace("+", "")
    m = re.match(r"-?\d+(?:\.\d+)?", s.strip())
    return float(m.group(0)) if m else None


def parse_paodao(html: str) -> list[dict]:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
    items, seen = [], set()
    for r in rows:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        if len(tds) < 10:
            continue
        name = _clean(tds[1])
        if not name or name in seen:
            continue
        seen.add(name)
        link = re.search(r'href="(/item/\d+)"', tds[1])
        grade = re.search(r'class="item g(\d+)"', tds[1])
        dot = re.search(r'aria-label="([^"]+)"', tds[0])
        safe = _clean(tds[4])
        spike = _clean(tds[6])
        exp_txt = _clean(tds[9])
        nums = [int(x.replace(",", "")) for x in re.findall(r"[\d,]+", exp_txt)]
        items.append({
            "name": name,
            "item_id": link.group(1).split("/")[-1] if link else None,
            "item_path": link.group(1) if link else None,
            "grade": int(grade.group(1)) if grade else None,
            "caliber": guess_caliber(name),
            "price": _num(_clean(tds[2])),
            "chg30": _num(_clean(tds[3])),
            "safe_sell": _num(safe),
            "above_pct": _num(_clean(tds[5])),
            "spike_sell": _num(spike),
            "profit_buy": _num(_clean(tds[7])),
            "worth_buy": _num(_clean(tds[8])),
            "exp_profit_min": min(nums) if nums else None,
            "exp_profit_max": max(nums) if nums else None,
            "distance": _clean(tds[10]) if len(tds) > 10 else "",
            "signal": dot.group(1) if dot else None,
        })
    return items


def load_seed() -> list[dict]:
    """读内置种子。打包后种子在只读包内，先复制到可写 data/ 再读。"""
    path = _seed_path()
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def fetch_live(timeout: float = 20.0) -> list[dict]:
    """抓公开行情页。失败抛异常，由调用方决定降级。"""
    headers = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True,
                      verify=False) as c:
        r = c.get(PAODAO_URL)
        r.raise_for_status()
        data = parse_paodao(r.text)
    if not data:
        raise ValueError("行情页解析为空（页面结构可能变了）")
    return data


# ---------------------------------------------------------------- 历史回填

def _synthetic_history(price: float, chg30: float | None, days: int,
                       seed_key: str, vol: float = 0.055) -> list[tuple[int, float]]:
    """按 30 日涨跌幅锚定，用「布朗桥」生成一段收敛到当前价的历史。

    布朗桥保证末端严格等于当前价，不会有归一化除零；价格再做上下限夹取，
    杜绝 inf/NaN 进库。这是回填数据（source=backfill），真实 tick 会覆盖它。
    """
    price = float(price or 1000.0)
    if not math.isfinite(price) or price <= 0:
        price = 1000.0
    n = max(int(days), 10)
    chg = float(chg30 if chg30 is not None else 0.0)
    chg = max(-0.9, min(3.0, chg / 100.0))
    start = price / (1.0 + chg)
    start = max(price * 0.1, min(price * 10.0, start))
    target = math.log(price / start)

    rnd = random.Random(abs(hash(seed_key)) & 0xFFFFFFFF)
    w = [0.0] + [rnd.gauss(0, vol) for _ in range(n)]
    wn = w[-1]
    path = []
    for i, wi in enumerate(w):
        bridge = wi - (i / n) * wn          # 端点归零的桥
        logp = math.log(start) + (i / n) * target + bridge
        logp = max(math.log(price * 0.15), min(math.log(price * 6.0), logp))
        path.append(math.exp(logp))

    out: list[tuple[int, float]] = []
    now = int(time.time())
    day = 86400
    for i, p in enumerate(path):
        ts = now - (n - i) * day
        for k in range(3):
            px = p * (1.0 + rnd.gauss(0, vol * 0.3))
            px = max(price * 0.1, min(price * 8.0, px))
            out.append((ts + k * 18000, round(px, 2)))
    out.append((now, round(price, 2)))
    return out


def ensure_seeded(backfill_days: int = 90) -> dict:
    """首次运行时把种子灌进库，并回填历史；已有数据则只做增量同步。"""
    seed = load_seed()
    if not seed:
        return {"ok": False, "error": "缺少 data/bullets.json 种子数据"}

    existing = {i["name"] for i in db.all_items()}
    created = 0
    for it in seed:
        if it["name"] in existing:
            continue
        iid = db.upsert_item(it["name"], it.get("caliber"), it.get("grade"),
                             it.get("item_id"), it.get("item_path"), it)
        created += 1
        hist = _synthetic_history(it["price"] or 1000, it.get("chg30"),
                                  backfill_days, it["name"])
        db.add_ticks([(iid, ts, px, "backfill") for ts, px in hist])
    return {"ok": True, "created": created, "total": len(db.all_items())}


def poll_once() -> dict:
    """抓一次实时行情并落库。网络失败时返回 ok=False，不抛出。"""
    try:
        data = fetch_live()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "updated": 0}

    existing = {i["name"]: i for i in db.all_items()}
    updated = 0
    now = int(time.time())
    for it in data:
        name = it["name"]
        meta = {k: it.get(k) for k in
                ("chg30", "safe_sell", "spike_sell", "worth_buy", "profit_buy",
                 "signal", "distance", "above_pct", "exp_profit_min", "exp_profit_max")}
        row = existing.get(name)
        if row:
            iid = row["id"]
            db.upsert_item(name, it.get("caliber") or row["caliber"], it.get("grade"),
                           it.get("item_id"), it.get("item_path"), meta)
        else:
            iid = db.upsert_item(name, it.get("caliber"), it.get("grade"),
                                 it.get("item_id"), it.get("item_path"), meta)
        if it.get("price"):
            db.add_tick(iid, float(it["price"]), now, "live")
            updated += 1
    db.add_run("market", "ok", f"行情同步 {updated} 个品种", {"updated": updated})
    return {"ok": True, "updated": updated, "ts": now}


def quote_board(fee_pct: float = 5.0) -> list[dict]:
    """给前端的总行情表：基础信息 + 技术面结论 + 持仓。"""
    from . import analysis

    items = db.all_items()
    pos = {p["item_id"]: p for p in db.positions()}
    out = []
    now = int(time.time())
    for it in items:
        cs = db.candles(it["id"], bucket=86400, since=now - 86400 * 120)
        if len(cs) < 3:
            cs = db.candles(it["id"], bucket=3600, since=0)
        ext = {}
        try:
            ext = json.loads(it.get("meta") or "{}")
        except Exception:
            ext = {}
        a = analysis.analyze(cs, fee_pct, ext)
        p = pos.get(it["id"])
        hi24, lo24 = db.hi_low(it["id"], 24)
        _px = a.get("price") or 0
        # 日抛要看「现价离近期最高还有多少」，不能只看 24h：行情页一天只采几轮，
        # 24h 内常常只有一条记录，最高价就等于现价，空间恒为 0。
        # 所以 24h 高不足现价 1% 时依次退到近 5 日、近 30 日（打九折，避免按历史极值挂单）。
        hi_ref, hi_src = hi24, "24h"
        if _px > 0 and (not hi_ref or hi_ref <= _px * 1.01):
            h5, _ = db.hi_low(it["id"], 24 * 5)
            if h5 and h5 > _px * 1.01:
                hi_ref, hi_src = h5, "5d"
            else:
                h30, _ = db.hi_low(it["id"], 24 * 30)
                if h30 and h30 > _px * 1.01:
                    hi_ref, hi_src = h30 * 0.9, "30d"
        space_pct = round((hi_ref - _px) / _px * 100, 1) if (hi_ref and _px) else 0.0
        out.append({
            "id": it["id"],
            "hi24": round(hi24, 1) if hi24 else None,
            "hi_ref": round(hi_ref, 1) if hi_ref else None,
            "hi_src": hi_src,
            "lo24": round(lo24, 1) if lo24 else None,
            "space_pct": space_pct,
            "item_id": it.get("item_id"),
            "name": it["name"],
            "caliber": it["caliber"],
            "grade": it["grade"],
            "price": a.get("price"),
            "chg30": ext.get("chg30"),
            "signal": a.get("signal"),
            "signal_label": a.get("signal_label"),
            "score": a.get("score"),
            "net_pct": a.get("net_pct"),
            "buy_ref": a.get("buy_ref"),
            "sell_ref": a.get("sell_ref"),
            "pctile30": a.get("pctile30"),
            "vol_annual": a.get("vol_annual"),
            "rsi14": a.get("rsi14"),
            "ext_signal": ext.get("signal"),
            "ext_distance": ext.get("distance"),
            "qty": p["qty"] if p else 0,
            "avg_cost": p["avg_cost"] if p else None,
            "target": p["target"] if p else None,
            "float_pnl": round((a.get("price", 0) - p["avg_cost"]) * p["qty"], 2) if p else 0,
        })
    out.sort(key=lambda x: (-(x["score"] or 0)))
    return out
