# -*- coding: utf-8 -*-
"""SQLite 存储层：行情 tick、K 线聚合、持仓、成交、任务、运行日志。

用标准库 sqlite3，避免额外依赖；WAL 模式 + 全局锁保证多线程（调度器/请求）安全。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Iterable

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT UNIQUE NOT NULL,
    caliber     TEXT,
    grade       INTEGER,
    item_id     TEXT,
    item_path   TEXT,
    meta        TEXT,
    updated_at  INTEGER
);

CREATE TABLE IF NOT EXISTS ticks (
    item_id  INTEGER NOT NULL,
    ts       INTEGER NOT NULL,
    price    REAL NOT NULL,
    source   TEXT DEFAULT 'live',
    PRIMARY KEY (item_id, ts)
);
CREATE INDEX IF NOT EXISTS idx_ticks_ts ON ticks(ts);

CREATE TABLE IF NOT EXISTS account (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    balance      REAL NOT NULL DEFAULT 0,
    start_balance REAL NOT NULL DEFAULT 0,
    updated_at   INTEGER
);

CREATE TABLE IF NOT EXISTS positions (
    item_id    INTEGER PRIMARY KEY,
    qty        REAL NOT NULL DEFAULT 0,
    avg_cost   REAL NOT NULL DEFAULT 0,
    target     REAL,
    style      TEXT,                 -- day 日抛 / hold 囤货，决定止盈止损的节奏
    opened_at  INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS trades (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    item_id  INTEGER NOT NULL,
    side     TEXT NOT NULL,
    qty      REAL NOT NULL,
    price    REAL NOT NULL,
    fee      REAL DEFAULT 0,
    pnl      REAL,
    mode     TEXT DEFAULT 'paper',
    note     TEXT
);
CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades(ts);

CREATE TABLE IF NOT EXISTS materials (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT UNIQUE NOT NULL,
    unit_price REAL NOT NULL DEFAULT 0,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS craft_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id  TEXT NOT NULL,
    item_name  TEXT NOT NULL,
    qty        INTEGER NOT NULL,
    cost       REAL NOT NULL,
    status     TEXT NOT NULL DEFAULT 'queued',
    started_at INTEGER,
    finish_at  INTEGER,
    slot       INTEGER NOT NULL DEFAULT 0,
    dept       TEXT DEFAULT 'tech',
    note       TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    schedule   TEXT NOT NULL,
    payload    TEXT,
    enabled    INTEGER NOT NULL DEFAULT 1,
    last_run   INTEGER,
    last_status TEXT,
    next_run   INTEGER,
    created_at INTEGER
);

CREATE TABLE IF NOT EXISTS watch (
    item_id    INTEGER PRIMARY KEY,
    style      TEXT,
    buy        REAL,
    sell       REAL,
    qty        INTEGER,
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER,
    last_action TEXT,
    note       TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    status  TEXT NOT NULL,
    message TEXT,
    payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_ts ON runs(ts);

CREATE TABLE IF NOT EXISTS flows (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1,
    interval_minutes INTEGER NOT NULL DEFAULT 30,
    trigger_kind     TEXT NOT NULL DEFAULT 'interval',
    trigger_json     TEXT,
    blocks           TEXT,
    last_run         INTEGER,
    last_status      TEXT,
    last_message     TEXT,
    next_run         INTEGER,
    created_at       INTEGER
);

CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username    TEXT UNIQUE NOT NULL,
    pwhash      TEXT NOT NULL,
    salt        TEXT NOT NULL,
    role        TEXT NOT NULL DEFAULT 'admin',
    must_change INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER,
    last_login  INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ua         TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """老库补列。SQLite 没有 ADD COLUMN IF NOT EXISTS，只能先查 PRAGMA。"""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(flows)").fetchall()}
        if cols and "trigger_kind" not in cols:
            conn.execute("ALTER TABLE flows ADD COLUMN trigger_kind TEXT NOT NULL DEFAULT 'interval'")
        if cols and "trigger_json" not in cols:
            conn.execute("ALTER TABLE flows ADD COLUMN trigger_json TEXT")
        pcols = {r[1] for r in conn.execute("PRAGMA table_info(positions)").fetchall()}
        if pcols and "style" not in pcols:
            conn.execute("ALTER TABLE positions ADD COLUMN style TEXT")
        ccols = {r[1] for r in conn.execute("PRAGMA table_info(craft_jobs)").fetchall()}
        if ccols and "slot" not in ccols:
            conn.execute("ALTER TABLE craft_jobs ADD COLUMN slot INTEGER NOT NULL DEFAULT 0")
        if ccols and "dept" not in ccols:
            conn.execute("ALTER TABLE craft_jobs ADD COLUMN dept TEXT DEFAULT 'tech'")
        conn.commit()
    except Exception:
        pass


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            _migrate(_conn)
            _conn.execute("INSERT OR IGNORE INTO account(id,balance,start_balance,updated_at) VALUES(1,3000000,3000000,?)", (int(time.time()),))
            _conn.commit()
        return _conn


def q(sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
    conn = connect()
    with _lock:
        return list(conn.execute(sql, tuple(args)).fetchall())


def q1(sql: str, args: Iterable = ()):
    rows = q(sql, args)
    return rows[0] if rows else None


def exec(sql: str, args: Iterable = ()) -> int:
    conn = connect()
    with _lock:
        cur = conn.execute(sql, tuple(args))
        conn.commit()
        return cur.lastrowid or cur.rowcount


# --------------------------------------------------------------------------
# 品种
# --------------------------------------------------------------------------

def upsert_item(name: str, caliber: str | None, grade: int | None,
                item_id: str | None = None, item_path: str | None = None,
                meta: dict | None = None) -> int:
    now = int(time.time())
    row = q1("SELECT id FROM items WHERE name=?", (name,))
    if row:
        exec(
            "UPDATE items SET caliber=?, grade=?, item_id=COALESCE(?,item_id), "
            "item_path=COALESCE(?,item_path), meta=COALESCE(?,meta), updated_at=? WHERE id=?",
            (caliber, grade, item_id, item_path,
             json.dumps(meta, ensure_ascii=False) if meta is not None else None, now, row["id"]),
        )
        return row["id"]
    return exec(
        "INSERT INTO items(name,caliber,grade,item_id,item_path,meta,updated_at) VALUES(?,?,?,?,?,?,?)",
        (name, caliber, grade, item_id, item_path,
         json.dumps(meta, ensure_ascii=False) if meta else None, now),
    )


def all_items() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM items ORDER BY caliber, name")]


# --------------------------------------------------------------------------
# 行情
# --------------------------------------------------------------------------

def add_tick(item_id: int, price: float, ts: int | None = None, source: str = "live") -> None:
    ts = ts or int(time.time())
    if not price or price <= 0 or price != price or price in (float("inf"), float("-inf")):
        return
    exec("INSERT OR REPLACE INTO ticks(item_id,ts,price,source) VALUES(?,?,?,?)",
         (item_id, int(ts), float(price), source))


def add_ticks(rows: list[tuple[int, int, float, str]]) -> None:
    if not rows:
        return
    conn = connect()
    with _lock:
        conn.executemany("INSERT OR REPLACE INTO ticks(item_id,ts,price,source) VALUES(?,?,?,?)", rows)
        conn.commit()


def last_price(item_id: int) -> float | None:
    r = q1("SELECT price FROM ticks WHERE item_id=? ORDER BY ts DESC LIMIT 1", (item_id,))
    return r["price"] if r else None


def hi_low(item_id: int, hours: int = 24) -> tuple[float | None, float | None]:
    """近 N 小时的最高/最低成交价，日抛打法用它算「现价到最高价」的空间。"""
    since = int(time.time()) - int(hours) * 3600
    r = q1("SELECT MAX(price) AS hi, MIN(price) AS lo FROM ticks WHERE item_id=? AND ts>=?",
           (item_id, since))
    if not r or r["hi"] is None:
        return None, None
    return float(r["hi"]), float(r["lo"])


def series(item_id: int, since: int = 0) -> list[tuple[int, float]]:
    return [(r["ts"], r["price"]) for r in
            q("SELECT ts,price FROM ticks WHERE item_id=? AND ts>=? ORDER BY ts", (item_id, since))]


def candles(item_id: int, bucket: int = 3600, since: int = 0) -> list[dict]:
    """把 tick 聚合成 K 线。bucket 单位秒（默认 1 小时）。"""
    rows = q(
        "SELECT ts, price FROM ticks WHERE item_id=? AND ts>=? ORDER BY ts",
        (item_id, since),
    )
    out: list[dict] = []
    cur_bucket = None
    for r in rows:
        b = r["ts"] // bucket * bucket
        p = r["price"]
        if b != cur_bucket:
            out.append({"t": b, "o": p, "h": p, "l": p, "c": p, "n": 1})
            cur_bucket = b
        else:
            c = out[-1]
            c["h"] = max(c["h"], p)
            c["l"] = min(c["l"], p)
            c["c"] = p
            c["n"] += 1
    return out


def tick_count() -> int:
    r = q1("SELECT COUNT(*) AS c FROM ticks")
    return r["c"] if r else 0


# --------------------------------------------------------------------------
# 账户 / 持仓 / 成交
# --------------------------------------------------------------------------

def account() -> dict:
    r = q1("SELECT * FROM account WHERE id=1")
    return dict(r) if r else {"balance": 0, "start_balance": 0, "updated_at": 0}


def set_balance(balance: float) -> None:
    exec("UPDATE account SET balance=?, updated_at=? WHERE id=1", (float(balance), int(time.time())))


def positions() -> list[dict]:
    rows = q(
        "SELECT p.*, i.name, i.grade, i.caliber FROM positions p "
        "JOIN items i ON i.id=p.item_id WHERE p.qty > 0 ORDER BY p.updated_at DESC"
    )
    return [dict(r) for r in rows]


def position(item_id: int) -> dict | None:
    r = q1("SELECT * FROM positions WHERE item_id=?", (item_id,))
    return dict(r) if r else None


def add_position(item_id: int, qty: float, price: float, target: float | None = None,
                 style: str | None = None) -> dict:
    now = int(time.time())
    pos = position(item_id)
    if not pos:
        exec("INSERT INTO positions(item_id,qty,avg_cost,target,style,opened_at,updated_at) "
             "VALUES(?,?,?,?,?,?,?)", (item_id, qty, price, target, style, now, now))
        return position(item_id) or {}
    new_qty = pos["qty"] + qty
    avg = (pos["qty"] * pos["avg_cost"] + qty * price) / new_qty if new_qty else 0
    exec("UPDATE positions SET qty=?, avg_cost=?, target=COALESCE(?,target), "
         "style=COALESCE(?,style), updated_at=? WHERE item_id=?",
         (new_qty, avg, target, style, now, item_id))
    return position(item_id) or {}


def reduce_position(item_id: int, qty: float) -> None:
    pos = position(item_id)
    if not pos:
        return
    left = pos["qty"] - qty
    if left <= 0.0001:
        exec("DELETE FROM positions WHERE item_id=?", (item_id,))
    else:
        exec("UPDATE positions SET qty=?, updated_at=? WHERE item_id=?", (left, int(time.time()), item_id))


def add_trade(item_id: int, side: str, qty: float, price: float, fee: float = 0,
              pnl: float | None = None, mode: str = "paper", note: str = "") -> int:
    return exec(
        "INSERT INTO trades(ts,item_id,side,qty,price,fee,pnl,mode,note) VALUES(?,?,?,?,?,?,?,?,?)",
        (int(time.time()), item_id, side, qty, price, fee, pnl, mode, note),
    )


def trades(limit: int = 200, since: int = 0) -> list[dict]:
    rows = q(
        "SELECT t.*, i.name FROM trades t JOIN items i ON i.id=t.item_id "
        "WHERE t.ts>=? ORDER BY t.ts DESC LIMIT ?", (since, limit)
    )
    return [dict(r) for r in rows]


def realized_pnl(since: int = 0) -> float:
    r = q1("SELECT COALESCE(SUM(pnl),0) AS s FROM trades WHERE pnl IS NOT NULL AND ts>=?", (since,))
    return float(r["s"]) if r else 0.0


# --------------------------------------------------------------------------
# 任务 / 日志
# --------------------------------------------------------------------------

def add_run(kind: str, status: str, message: str = "", payload: dict | None = None) -> int:
    return exec("INSERT INTO runs(ts,kind,status,message,payload) VALUES(?,?,?,?,?)",
                (int(time.time()), kind, status, message,
                 json.dumps(payload, ensure_ascii=False) if payload else None))


def runs(limit: int = 120) -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM runs ORDER BY ts DESC LIMIT ?", (limit,))]


def watch_all() -> list[dict]:
    return [dict(x) for x in q("SELECT * FROM watch ORDER BY created_at DESC")]


def watch_get(item_id: int) -> dict | None:
    rows = q("SELECT * FROM watch WHERE item_id=?", (item_id,))
    return dict(rows[0]) if rows else None


def watch_upsert(item_id: int, style: str | None = None, buy: float | None = None,
                 sell: float | None = None, qty: int | None = None,
                 note: str = "") -> dict:
    with _lock:
        exec(
            """INSERT INTO watch(item_id, style, buy, sell, qty, enabled, created_at, note)
               VALUES(?,?,?,?,?,1,?,?)
               ON CONFLICT(item_id) DO UPDATE SET
                 style=COALESCE(excluded.style, watch.style),
                 buy=COALESCE(excluded.buy, watch.buy),
                 sell=COALESCE(excluded.sell, watch.sell),
                 qty=COALESCE(excluded.qty, watch.qty),
                 enabled=1,
                 note=CASE WHEN excluded.note<>'' THEN excluded.note ELSE watch.note END""",
            (item_id, style, buy, sell, qty, int(time.time()), note),
        )
    return watch_get(item_id) or {}


def watch_delete(item_id: int) -> None:
    with _lock:
        exec("DELETE FROM watch WHERE item_id=?", (item_id,))


def watch_touch(item_id: int, action: str) -> None:
    with _lock:
        exec("UPDATE watch SET last_action=? WHERE item_id=?", (action, item_id))


def list_tasks() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM tasks ORDER BY id")]


def add_task(name: str, kind: str, schedule: str, payload: dict | None = None) -> int:
    return exec(
        "INSERT INTO tasks(name,kind,schedule,payload,enabled,created_at) VALUES(?,?,?,?,1,?)",
        (name, kind, schedule, json.dumps(payload or {}, ensure_ascii=False), int(time.time())),
    )


def update_task(task_id: int, **fields) -> None:
    if not fields:
        return
    if "payload" in fields and isinstance(fields["payload"], (dict, list)):
        fields["payload"] = json.dumps(fields["payload"], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    exec(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), task_id))


def delete_task(task_id: int) -> None:
    exec("DELETE FROM tasks WHERE id=?", (task_id,))


def materials() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM materials ORDER BY name")]


def upsert_material(name: str, unit_price: float) -> None:
    exec("INSERT INTO materials(name,unit_price,updated_at) VALUES(?,?,?) "
         "ON CONFLICT(name) DO UPDATE SET unit_price=excluded.unit_price, updated_at=excluded.updated_at",
         (name, float(unit_price), int(time.time())))


def craft_jobs(active_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM craft_jobs"
    if active_only:
        sql += " WHERE status IN ('queued','running')"
    return [dict(r) for r in q(sql + " ORDER BY id DESC LIMIT 100")]


def add_craft_job(recipe_id: str, item_name: str, qty: int, cost: float,
                  status: str = "queued", minutes: int = 0, slot: int = 0,
                  dept: str = "tech") -> int:
    now = int(time.time())
    return exec(
        "INSERT INTO craft_jobs(recipe_id,item_name,qty,cost,status,started_at,finish_at,slot,dept) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (recipe_id, item_name, qty, cost, status, now,
         now + minutes * 60 if minutes else None, int(slot), str(dept)),
    )


def update_craft_job(job_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    exec(f"UPDATE craft_jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
