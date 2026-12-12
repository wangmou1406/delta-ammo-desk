"""自定义任务引擎：任务 = 一串步骤，逐条执行。

任务模型沿用参考实现 moligod/MoligodToolBox 的 task-v1 思路（interval + steps 数组），
但步骤种类按本工具的语法扩到鼠标、键盘、OCR 条件与内置流程调用：

    {
      "schemaVersion": 1,
      "name": "晚间倒子弹",
      "mode": "background",          # background = PostMessage 后台；foreground = 激活窗口拟人操作
      "interval": 1800,              # 秒，0 表示只手动跑
      "target": {"title": "三角洲行动"},
      "steps": [{"type": "click", "anchor": "btn_buy"}, ...],
      "timeline": [...]              # 录制时的原始时间轴，精确回放用，可为空
    }
"""
from __future__ import annotations

import json
import time

from . import craft, db, game, vision, wininput

SCHEMA_VERSION = 1

STEPS = {
    "focus": {
        "label": "激活窗口",
        "group": "窗口",
        "hint": "把游戏窗口提到前台；后台模式不影响，但前台模式必须先激活",
        "args": [],
    },
    "click": {
        "label": "点击",
        "group": "鼠标",
        "hint": "给锚点名就用标定过的坐标，否则用 x/y（1920×1080 基准）",
        "args": ["anchor", "x", "y", "button", "double"],
    },
    "move": {
        "label": "移动鼠标",
        "group": "鼠标",
        "hint": "只移动不点击，用于悬停菜单",
        "args": ["x", "y"],
    },
    "drag": {
        "label": "拖拽",
        "group": "鼠标",
        "hint": "从 (x1,y1) 拖到 (x2,y2)，滑动条、拖物品都用它",
        "args": ["x1", "y1", "x2", "y2"],
    },
    "scroll": {
        "label": "滚动滚轮",
        "group": "鼠标",
        "hint": "正数往上、负数往下，一格算 1",
        "args": ["x", "y", "amount"],
    },
    "key": {
        "label": "按键",
        "group": "键盘",
        "hint": "enter / esc / tab / space / f1..f12 或单个字符",
        "args": ["key"],
    },
    "type": {
        "label": "输入英文数字",
        "group": "键盘",
        "hint": "逐字输入，后台模式只支持 ASCII；中文用下面的粘贴",
        "args": ["text"],
    },
    "paste": {
        "label": "粘贴文字（支持中文）",
        "group": "键盘",
        "hint": "写剪贴板再 Ctrl+V，搜索中文子弹名走这条",
        "args": ["text"],
    },
    "wait": {
        "label": "等待",
        "group": "控制",
        "hint": "秒，最长 60；加载慢就多等一会",
        "args": ["seconds"],
    },
    "ocr": {
        "label": "读数字做条件",
        "group": "控制",
        "hint": "在 rect 区域 OCR 一个数，条件不满足就停下整个任务",
        "args": ["rect", "op", "value", "timeout"],
    },
    "log": {
        "label": "写一条日志",
        "group": "控制",
        "hint": "跑的时候留个记号，方便回看",
        "args": ["text"],
    },
    "shot": {
        "label": "截图存盘",
        "group": "控制",
        "hint": "把当前画面存到 data/shots，出问题时好查",
        "args": ["tag"],
    },
    "call": {
        "label": "调用内置流程",
        "group": "内置",
        "hint": "领每日奖励 / 特勤处制造 / 买入 / 卖出，都走风控与拟人输入",
        "args": ["fn", "name", "qty", "price"],
    },
}

CALL_FNS = {
    "claim_daily": "领每日奖励",
    "craft": "特勤处制造（按配方名）",
    "craft_best": "特勤处制造（ROI 最优）",
    "buy": "买入子弹",
    "sell": "卖出子弹",
}


def ensure_schema() -> None:
    db.exec(
        """CREATE TABLE IF NOT EXISTS scripts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            mode TEXT NOT NULL DEFAULT 'background',
            interval_seconds INTEGER NOT NULL DEFAULT 0,
            steps TEXT,
            timeline TEXT,
            target TEXT,
            source TEXT NOT NULL DEFAULT 'record',
            last_run INTEGER,
            last_status TEXT,
            last_message TEXT,
            next_run INTEGER,
            replay TEXT,
            created_at INTEGER
        )"""
    )
    try:
        cols = [r["name"] for r in db.q("PRAGMA table_info(scripts)")]
        if "replay" not in cols:
            db.exec("ALTER TABLE scripts ADD COLUMN replay TEXT")
    except Exception:
        pass


def catalog() -> dict:
    return {"schemaVersion": SCHEMA_VERSION, "steps": STEPS, "callFns": CALL_FNS}


# ---------------- 存取 ----------------
def _row(r) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "enabled": bool(r["enabled"]),
        "mode": r["mode"],
        "interval": r["interval_seconds"],
        "steps": json.loads(r["steps"] or "[]"),
        "timeline": json.loads(r["timeline"] or "[]"),
        "target": json.loads(r["target"] or "{}"),
        "replay": (r["replay"] if "replay" in r.keys() else None) or "steps",
        "source": r["source"],
        "last_run": r["last_run"],
        "last_status": r["last_status"],
        "last_message": r["last_message"],
        "next_run": r["next_run"],
        "created_at": r["created_at"],
    }


def list_scripts() -> list[dict]:
    ensure_schema()
    return [_row(r) for r in db.q("SELECT * FROM scripts ORDER BY id")]


def get(script_id: int) -> dict | None:
    ensure_schema()
    r = db.q1("SELECT * FROM scripts WHERE id=?", (script_id,))
    return _row(r) if r else None


def create(name: str, steps: list, mode: str = "background", interval: int = 0,
           timeline=None, target=None, source: str = "record", replay: str = "steps") -> int:
    ensure_schema()
    return db.exec(
        "INSERT INTO scripts(name, enabled, mode, interval_seconds, steps, timeline, target,"
        " source, replay, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (name, 1, mode, int(interval or 0), json.dumps(steps, ensure_ascii=False),
         json.dumps(timeline or [], ensure_ascii=False),
         json.dumps(target or {}, ensure_ascii=False), source,
         "timeline" if replay == "timeline" else "steps", int(time.time())),
    )


def update(script_id: int, **fields) -> None:
    ensure_schema()
    cols, vals = [], []
    alias = {"steps": "steps", "timeline": "timeline", "target": "target"}
    for key, col in (("name", "name"), ("enabled", "enabled"), ("mode", "mode"),
                     ("interval", "interval_seconds"), ("steps", "steps"),
                     ("timeline", "timeline"), ("target", "target"), ("replay", "replay")):
        if key not in fields:
            continue
        val = fields[key]
        if key in alias:
            val = json.dumps(val, ensure_ascii=False)
        elif key == "enabled":
            val = 1 if val else 0
        cols.append(col + "=?")
        vals.append(val)
    if not cols:
        return
    vals.append(script_id)
    db.exec("UPDATE scripts SET " + ", ".join(cols) + " WHERE id=?", tuple(vals))


def delete(script_id: int) -> None:
    ensure_schema()
    db.exec("DELETE FROM scripts WHERE id=?", (script_id,))


def runs_of(script_id: int, limit: int = 20) -> list[dict]:
    return [dict(r) for r in db.q(
        "SELECT * FROM runs WHERE kind=? ORDER BY id DESC LIMIT ?", ("task:%d" % script_id, limit))]


# ---------------- 执行 ----------------
def _num(v, default=0):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return int(n) if n == int(n) else n


def _crop(img, rect):
    h, w = img.shape[:2]
    x, y, rw, rh = [float(v) for v in (rect or [0, 0, 0, 0])]
    sx, sy = w / 1920.0, h / 1080.0
    x0 = max(0, int(x * sx))
    y0 = max(0, int(y * sy))
    x1 = min(w, int((x + rw) * sx))
    y1 = min(h, int((y + rh) * sy))
    if x1 <= x0 or y1 <= y0:
        return img
    return img[y0:y1, x0:x1]


def _compare(actual: float, op: str, target: float) -> bool:
    if op in (">", "gt"):
        return actual > target
    if op in (">=", "gte"):
        return actual >= target
    if op in ("<", "lt"):
        return actual < target
    if op in ("<=", "lte"):
        return actual <= target
    if op in ("=", "==", "eq"):
        return abs(actual - target) < 1e-6
    return False


def _do_call(step: dict) -> dict:
    fn = (step.get("fn") or "").strip()
    cli = game.client()
    if fn == "claim_daily":
        return cli.claim_daily()
    if fn == "craft_best":
        recs = sorted(craft.evaluate(), key=lambda r: r["roi_pct"], reverse=True)
        picked = [r for r in recs if not r.get("missing_materials")]
        if not picked:
            return {"ok": False, "error": "没有可用配方"}
        return cli.craft(picked[0])
    if fn == "craft":
        name = (step.get("name") or "").strip()
        recs = craft.evaluate()
        hit = next((r for r in recs if r["name"] == name), None)
        if not hit:
            return {"ok": False, "error": "找不到配方：" + name}
        return cli.craft(hit)
    if fn in ("buy", "sell"):
        name = (step.get("name") or "").strip()
        qty = int(_num(step.get("qty"), 0))
        price = float(_num(step.get("price"), 0))
        if not name or qty <= 0:
            return {"ok": False, "error": "买入/卖出需要子弹名和数量"}
        return getattr(cli, fn)(name, qty, price)
    return {"ok": False, "error": "不认识的流程：" + fn}


def _run_timeline(be, timeline: list[dict], win) -> tuple[bool, str, list[dict]]:
    """按原始时间轴精确回放：move 抽样发、click/key/type/scroll 原样发。"""
    out: list[dict] = []
    t0 = time.time()
    cursor = 0.0
    plays = 0
    move_i = 0
    for ev in timeline:
        kind = ev.get("kind") or ""
        target = float(ev.get("t") or 0) / 1000.0
        gap = target - cursor
        if gap > 0:
            time.sleep(min(gap, 8.0))
            cursor += min(gap, 8.0)
        try:
            if kind == "move":
                move_i += 1
                if move_i % 3:
                    continue
                be.move(_num(ev.get("x")), _num(ev.get("y")))
            elif kind == "click":
                be.click(_num(ev.get("x")), _num(ev.get("y")), ev.get("button") or "left", False)
            elif kind == "scroll":
                be.wheel(_num(ev.get("x")), _num(ev.get("y")), int(_num(ev.get("amount"), -3)))
            elif kind == "key":
                be.key(ev.get("key") or "enter")
            elif kind == "type":
                text = ev.get("text") or ""
                if text.isascii():
                    be.type_text(text)
                else:
                    be.paste(text)
            plays += 1
        except Exception as exc:
            out.append({"i": plays, "type": kind or "?", "label": "回放 " + (kind or "?"),
                        "ok": False, "msg": "%s: %s" % (type(exc).__name__, exc), "ms": 0})
            return False, "回放到第 %d 个事件失败：%s" % (plays, exc), out
    return True, "按原始时间轴回放了 %d 个动作（%.1f 秒）" % (plays, time.time() - t0), out


def run(task: dict, hwnd: int | None = None) -> dict:
    """顺序执行任务，任一步失败即停。返回逐步结果。"""
    t0 = time.time()
    steps = task.get("steps") or []
    mode = task.get("mode") or "background"
    base = (1920, 1080)
    win = None
    try:
        title = (task.get("target") or {}).get("title")
        win = vision.find_window(title) if title else vision.find_window()
    except Exception:
        win = None
    if hwnd:
        win = dict(win or {})
        win["hwnd"] = hwnd
    out = []
    status, message = "ok", ""

    be = None
    if win and win.get("hwnd"):
        try:
            be = wininput.for_window(win, mode=mode, base=base)
        except Exception as exc:
            status, message = "fail", str(exc)

    replay_tl = (task.get("replay") or "steps") == "timeline" and bool(task.get("timeline"))

    if status == "ok" and not steps and not replay_tl:
        status, message = "fail", "任务里还没有步骤"

    if status == "ok" and be is None:
        status, message = "fail", "没找到游戏窗口，先打开游戏再跑"

    if status == "ok" and replay_tl:
        ok_tl, message, out = _run_timeline(be, task.get("timeline") or [], win)
        status = "ok" if ok_tl else "fail"
    elif status == "ok":
        for i, step in enumerate(steps, 1):
            st = time.time()
            typ = (step.get("type") or "").strip()
            label = STEPS.get(typ, {}).get("label", typ or "未知步骤")
            ok, msg = True, ""
            try:
                if typ == "focus":
                    vision.activate(be.hwnd)
                elif typ == "click":
                    anchor = (step.get("anchor") or "").strip()
                    if anchor:
                        prof = vision.load_profile()
                        pos = vision.anchor_xy(prof, anchor)
                        if not pos:
                            raise RuntimeError("锚点没标定：" + anchor)
                        be.click(pos[0], pos[1], step.get("button") or "left", bool(step.get("double")))
                    else:
                        be.click(_num(step.get("x")), _num(step.get("y")),
                                 step.get("button") or "left", bool(step.get("double")))
                elif typ == "move":
                    be.move(_num(step.get("x")), _num(step.get("y")))
                elif typ == "drag":
                    be.drag(_num(step.get("x1")), _num(step.get("y1")),
                            _num(step.get("x2")), _num(step.get("y2")))
                elif typ == "scroll":
                    be.wheel(_num(step.get("x")), _num(step.get("y")), int(_num(step.get("amount"), -3)))
                elif typ == "key":
                    be.key(step.get("key") or "enter")
                elif typ == "type":
                    be.type_text(step.get("text") or "")
                elif typ == "paste":
                    be.paste(step.get("text") or "")
                elif typ == "wait":
                    sec = min(60.0, max(0.0, float(_num(step.get("seconds"), 1))))
                    time.sleep(sec)
                    msg = "等 %.1f 秒" % sec
                elif typ == "ocr":
                    deadline = time.time() + float(_num(step.get("timeout"), 3))
                    val, hit = None, False
                    while time.time() < deadline:
                        img = _crop(vision.capture(win), step.get("rect"))
                        val = vision.clean_number(vision.read_text(img))
                        if val is not None and _compare(val, step.get("op") or ">=", float(_num(step.get("value")))):
                            hit = True
                            break
                        time.sleep(0.4)
                    if not hit:
                        ok = False
                        msg = "条件不满足：读到 %s，要求 %s %s" % (val, step.get("op") or ">=", step.get("value"))
                    else:
                        msg = "读到 %s，条件满足" % val
                elif typ == "log":
                    msg = step.get("text") or ""
                elif typ == "shot":
                    p = vision.save_shot(vision.capture(win), step.get("tag") or "task")
                    msg = p
                elif typ == "call":
                    res = _do_call(step)
                    ok = bool(res.get("ok", True))
                    msg = res.get("message") or res.get("error") or ("完成" if ok else "失败")
                else:
                    ok, msg = False, "不认识的步骤：" + typ
            except Exception as exc:
                ok, msg = False, "%s: %s" % (type(exc).__name__, exc)
            out.append({"i": i, "type": typ, "label": label, "ok": ok, "msg": msg,
                        "ms": int((time.time() - st) * 1000)})
            if not ok:
                status = "fail"
                message = "第 %d 步「%s」：%s" % (i, label, msg)
                break
        if status == "ok" and not replay_tl:
            message = "%d 步全部完成" % len(steps)

    ms = int((time.time() - t0) * 1000)
    payload = {"steps": out, "ms": ms, "mode": mode, "replay": "timeline" if replay_tl else "steps"}
    sid = task.get("id")
    kind = "task:%d" % sid if sid else "task:adhoc"
    db.add_run(kind, status, message, payload)
    if sid:
        db.exec("UPDATE scripts SET last_run=?, last_status=?, last_message=? WHERE id=?",
                (int(time.time()), status, message, sid))
    return {"ok": status == "ok", "status": status, "message": message, "steps": out, "ms": ms}


def tick() -> list[dict]:
    """调度器每轮调用：到点的任务挨个跑。"""
    now = int(time.time())
    ran = []
    for task in list_scripts():
        if not task["enabled"] or not task["interval"]:
            continue
        nxt = task["next_run"] or 0
        if now < nxt:
            continue
        res = run(task)
        db.exec("UPDATE scripts SET next_run=? WHERE id=?", (now + task["interval"], task["id"]))
        ran.append({"id": task["id"], "name": task["name"], "ok": res["ok"], "message": res["message"]})
    return ran
