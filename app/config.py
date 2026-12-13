# -*- coding: utf-8 -*-
"""全局配置：JSON 落盘 + 深度合并默认值。

设计原则：所有会影响「封号风险」的参数都在这里集中暴露，UI 可调，
默认值取保守一侧（低频、限时段、带休息）。
"""
from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any

from . import paths

APP_DIR = paths.bundle_dir()          # 只读资源根（static / 内置数据）
WRITE_DIR = paths.app_dir()           # 可写根（exe 目录）
DATA_DIR = os.path.join(WRITE_DIR, "data")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
# 可编辑配置目录：每个顶层段一个 JSON，改完保存即可生效（高级用户直接改这些文件也行）
CONFIG_DIR = os.path.join(DATA_DIR, "config")
SCHEMA_PATH = os.path.join(CONFIG_DIR, "_schema.json")
DB_PATH = os.path.join(DATA_DIR, "bot.db")

DEFAULTS: dict[str, Any] = {
    "mode": "paper",  # paper=模拟盘（不碰游戏） / live=实盘（需要游戏窗口）
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "open_browser": True,
        # 不打包 exe，直接跑源码：引擎默认 granian（Rust），失败自动退回 uvicorn。
        "engine": "granian",  # granian | uvicorn | auto
        # granian 在 Windows 上有多 worker 会退化（unblocking socket bug，官方强制 1 个）。
        # 所以不靠多进程，靠「多线程运行时」提并发。
        "workers": 1,
        "runtime_mode": "mt",  # mt 多线程运行时 / st 单线程 / auto
        "runtime_threads": 4,  # Rust 运行时线程数（mt 下才有意义）
        # 注意：granian 的 ASGI/RSGI 接口禁止 blocking_threads > 1，
        # 传了就直接抛 ConfigurationError('blocking_threads')，所以代码里根本不传它。
        # 同步 sqlite 端点实际跑在 anyio 默认线程池（40 个）里。
        "runtime_blocking_threads": 0,  # 0 = 跟随 runtime_threads；>0 才传给 granian
        "blocking_threads": 1,  # 仅 WSGI 用，留键位兼容老配置
        "backlog": 4096,  # 已完成三次握手的等待队列
        # ---- 拆分部署（前端 Docker / 后端服务）----
        # 远程访问密钥：前端填这个 Key 直连后端；为空时 Key 鉴权不生效（单机回环模式）。
        # 监听非回环地址且为空时，启动会自动生成一个并打印出来。
        "api_key": "",
        # 是否同时托管前端静态页。单机模式留 true；只当后端用（前端在 Docker）时关掉。
        "serve_static": True,
        # 允许跨域的前端来源，逗号分隔；* 表示全部。前端直连后端时必须放行。
        "cors_origins": "*",
    },
    "market": {
        "source": "paodao",
        "poll_minutes": 10,
        "backfill_days": 90,
        "min_poll_jitter_sec": 25,
        "currency": "哈夫币",
    },
    "tax": {"sell_fee_pct": 5.0},
    "flip": {
        "enabled": True,
        "min_profit_pct": 8.0,
        "min_profit_abs": 120,
        "max_items_per_cycle": 5,
        "budget_per_cycle": 600000,
        "max_qty_per_item": 180,
        "max_grade": 5,
        "min_grade": 3,
        "only_signal_buy": True,
        "sell_on_target": True,
    },
    "craft": {
            "live": False,
        "enabled": True,
        "max_slots": 4,
        "min_roi_pct": 18.0,
        "daily_limit_per_recipe": 3,
        "exclude": [],
        "auto_fill": True,
    },
    "scheduler": {
        "enabled": True,
        "flip_interval_minutes": 15,
        "craft_interval_minutes": 30,
        "predict_interval_minutes": 20,
        "settle_seconds": 60,
        "guard_check_seconds": 120,
    },
    # 双打法（日抛 / 囤货）参数，规则来自 8 支倒子弹教学，详见 app/strategy.py
    "strategy": {
        "enabled": True,
        "day": {
            "min_space_pct": 15.0,
            "min_unit_profit": 100,
            "min_grade": 2,
            "max_grade": 4,
            "batch": 200,
            "buy_window": ["00:00", "09:00"],
            "sell_window": ["20:00", "22:00"],
            "sell_off_high_pct": 3.0,
            "stop_pct": 8.0,
            "max_hold_hours": 30,
        },
        "hold": {
            "min_drop_pct": 12.0,
            "min_net_pct": 16.0,
            "min_grade": 3,
            "target_pct": 15.0,
            "max_days": 15,
            "max_capital": 8000000,
            "sell_window": ["14:00", "22:00"],
            "stop_pct": 10.0,
        },
    },
    "predict": {
        "enabled": True,
        "horizon_days": 7,
        "detail_horizon_days": 14,
        "trend_tau_days": 16.0,   # 趋势衰减尺度：越远越不信趋势
        "revert_tau_days": 9.0,   # 偏离中枢的回归尺度
        "band_z": 1.2816,         # 区间宽度系数（1.2816 ≈ 80% 双侧）
        "decay": 0.985,           # 加权最小二乘的时间衰减
        "min_samples": 8,         # 少于这么多根日线就不预测
        "history_days": 120,      # 回看多少天日线
        "cache_ttl_sec": 600,     # 预测结果缓存秒数
        "flat_pct": 3.0,          # 预期涨跌幅小于它就算震荡
        "revert_ma_days": 20,     # 偏离回归用的均线窗口
        "conf_base": 0.34, "conf_r2": 0.46, "conf_vol": 0.2,  # 置信度 = base + r2 权重 + 低波动权重
    },
    # 技术指标周期：改完 8 秒内生效（analysis.params 有缓存，避免每品种都读盘）
    "indicators": {
        "ma_fast": 5, "ma_mid": 10, "ma_slow": 20,
        "rsi_n": 14,
        "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
        "boll_n": 20, "boll_k": 2.0,
        "atr_n": 14,
        "kdj_n": 9, "kdj_m1": 3, "kdj_m2": 3,
        "cci_n": 14, "willr_n": 14, "roc_n": 12, "mfi_n": 14,
        "vol_fast": 5, "vol_slow": 20,
        "mdd_n": 30, "dip_n": 20, "dip_take": 5.0, "dip_within": 3,
        "sharpe_n": 60,
        "support_lookback": 40,
        "vol_window": 60,        # 年化波动取多少根
        "pctile_window": 30,     # 分位窗口
        "trend_window": 20,      # 趋势拟合窗口
        "range_window": 30,      # 30 日高/低与买卖参考中枢的窗口
    },
    # 推荐页排名：rank = 评分*score_w + 净利(夹 net_min~net_max)*net_w + 预测加成
    "recommend": {
        "score_w": 0.55, "net_w": 0.6, "net_min": -10.0, "net_max": 40.0,
        "up_bonus": 8.0, "conf_w": 8.0, "exp_w": 1.5, "exp_cap": 6.0,
        "down_penalty": 8.0, "hold_bonus": 2.0,
        "limit": 6,              # 默认推荐几款
    },
    # 前端上限：界面里能改的都放这里，避免写死在 js 里
    "ui": {
        "cmp_max": 6,            # 多品种对比最多几个
        "bg_max_mb": 8,          # 自定义背景图大小上限
        "drag_threshold_px": 6,  # 拖拽判定阈值，小于这个算点击
        "kline_days": [7, 30, 45, 90],   # 详情页 K 线档位
        "board_limit": 200,      # /api/board 默认最多返回几行
        "glass_max_card": 360000,   # 液态玻璃逐像素上限（像素面积）
        "glass_max_stat": 400000,
        "glass_max_toast": 200000,
        "glass_max_auth": 400000,   # 登录页 .auth-card
        "hud_poll_sec": 30,      # HUD 轮询秒数
        "perf_mode": False,      # 性能模式：关掉液态玻璃折射、阴影与过渡动画
        "nav_order": [],         # 侧栏顺序，空 = 默认（board,detail,compare,...）
    },
    "auth": {
        "enabled": True,
        "session_days": 14,
    },
    # 外观主题：前端只读这五项，改完即时生效并落盘
    "appearance": {
        "mode": "dark",          # 只支持 dark，亮色主题已下线（settings 会强制改回 dark）
        "bg": "photo",           # photo | solid | none | custom
        "bg_image": "",          # 自定义背景图版本号（文件固定落 data/bg/custom.*）
        "accent": "terracotta",  # terracotta | indigo | moss | violet
        "glass": "standard",     # thin | standard | thick
        "clarity": "clear",      # clear（默认，卡片实底、字最清楚）| glass（通透，照片透出来）
        "density": "comfortable",  # comfortable | compact
    },
    "daily": {"login_reward": True, "claim_time": "09:10", "report_time": "22:30"},
    "risk": {
        "preset": "standard",
        "active_hours": ["08:30", "23:30"],
        # 默认不按活跃时段拦（用户要求：什么时候想跑就跑）
        "ignore_active_hours": True,
        "weekend_rest": False,
        "max_actions_per_hour": 110,
        "break_every_n": 45,
        "break_seconds": [90, 420],
        "session_max_minutes": 150,
        "cooldown_after_session": [600, 1500],
        "daily_action_budget": 800,
        "human_click": True,
        "jitter": True,
        "fatigue": True,
        "stop_on_unknown_ui": True,
        "max_retry_on_fail": 2,
    },
    "game": {
            "shot_steps": True,
        "window_title": "三角洲行动",
        "base_resolution": [1920, 1080],
        "require_foreground": True,
        # background = PostMessage 后台投递（不动真实光标）；foreground = 激活窗口拟人操作
        "input_mode": "background",
        "profile": "profiles/default.json",
        "require_borderless": True,
        "boot": {
            "installer_url": "",
            "install_args": "/S",
            "install_timeout_s": 1800,
            "exe_path": "",
            "launcher_path": "",
            "launch_args": "",
            "search_dirs": [],
            "wait_window_s": 45,
            "hall_template": "",
        },
    },
    "ocr": {"enabled": True, "lang": ["en"], "min_confidence": 0.62},
    "notify": {"desktop": True, "webhook": ""},
    # 防黑屋额度：到上限自动停手（0 = 不限制）；app/hei.py 读这一段
    "hei": {
        "enabled": False,
        "daily_profit_cap": 0,
        "daily_trade_cap": 0,
        "daily_minutes_cap": 0,
    },
}

# 风控预设：只动节奏相关的数值，不动开关类（认不出界面就停机等）与活跃时段
RISK_PRESETS = {
    "steady": {
        "label": "稳健档",
        "max_actions_per_hour": 60,
        "break_every_n": 30,
        "break_seconds": [300, 600],
        "session_max_minutes": 90,
        "cooldown_after_session": [900, 1800],
        "daily_action_budget": 400,
    },
    "standard": {
        "label": "标准档",
        "max_actions_per_hour": 110,
        "break_every_n": 45,
        "break_seconds": [90, 420],
        "session_max_minutes": 150,
        "cooldown_after_session": [600, 1500],
        "daily_action_budget": 800,
    },
    "aggressive": {
        "label": "激进档",
        "max_actions_per_hour": 160,
        "break_every_n": 70,
        "break_seconds": [60, 240],
        "session_max_minutes": 210,
        "cooldown_after_session": [300, 900],
        "daily_action_budget": 1400,
    },
}


def apply_risk_preset(name: str) -> dict:
    """把某个风控档位的数值写进配置并落盘，返回完整配置。"""
    p = RISK_PRESETS.get(name)
    if not p:
        raise ValueError(f"未知风控档位：{name}")
    fields = {k: v for k, v in p.items() if k != "label"}
    return patch({"risk": dict(fields, preset=name)})


def risk_presets() -> dict:
    return RISK_PRESETS


_lock = threading.RLock()


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def sections() -> list[str]:
    """可拆成文件的顶层段（只拆 dict，标量如 mode 留在 config.json）。"""
    return [k for k, v in DEFAULTS.items() if isinstance(v, dict)]


def section_path(name: str) -> str:
    return os.path.join(CONFIG_DIR, name + ".json")


def _read_json(path: str):
    # utf-8-sig：Windows 记事本/部分工具存 UTF-8 会带 BOM，带 BOM 的 JSON 用 utf-8 读会解析失败，
    # 这里直接容忍掉；否则用户手改 data/config/*.json 会「改了不生效」。
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def _write_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load() -> dict[str, Any]:
    os.makedirs(DATA_DIR, exist_ok=True)
    raw: dict[str, Any] = {}
    if os.path.exists(CONFIG_PATH):
        try:
            raw = _read_json(CONFIG_PATH)
        except Exception:
            raw = {}
    else:
        # 首次运行先落一份默认 config.json 当底；段文件仍要合并 —— 安装包
        # 会在首次启动前预写 data/config/server.json（监听 0.0.0.0 / 关静态页）。
        try:
            _write_json(CONFIG_PATH, copy.deepcopy(DEFAULTS))
        except Exception:
            pass
    # 段文件优先于 config.json：改完 data/config/*.json 立刻生效
    for name in sections():
        path = section_path(name)
        if not os.path.exists(path):
            continue
        try:
            data = _read_json(path)
        except Exception:
            continue
        if isinstance(data, dict):
            raw[name] = data
    return _deep_merge(DEFAULTS, raw)


def _schema_of(obj) -> dict:
    """把一段默认值展开成 {键: {type, default}}；嵌套 dict 递归成 children。"""
    out: dict = {}
    if not isinstance(obj, dict):
        return out
    for k, v in obj.items():
        if isinstance(v, dict):
            out[k] = {"type": "dict", "children": _schema_of(v)}
        else:
            out[k] = {"type": type(v).__name__, "default": v}
    return out


def save(cfg: dict[str, Any]) -> dict[str, Any]:
    os.makedirs(DATA_DIR, exist_ok=True)
    with _lock:
        _write_json(CONFIG_PATH, cfg)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        for name in sections():
            if isinstance(cfg.get(name), dict):
                _write_json(section_path(name), cfg[name])
        _write_json(SCHEMA_PATH, {name: _schema_of(DEFAULTS.get(name) or {}) for name in sections()})
    return cfg


def read_section_text(name: str) -> str:
    """读段文件的原始文本（不存在时用当前生效值生成一份）。"""
    if name not in sections():
        raise ValueError(f"没有这个配置段：{name}")
    path = section_path(name)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    return json.dumps(load().get(name) or {}, ensure_ascii=False, indent=2)


def write_section_text(name: str, text: str) -> dict:
    """校验后写回段文件，并同步整份 config.json。键名必须在默认键集合里。"""
    if name not in sections():
        raise ValueError(f"没有这个配置段：{name}")
    try:
        data = json.loads(text)
    except Exception as exc:
        raise ValueError(f"不是合法 JSON：{exc}")
    if not isinstance(data, dict):
        raise ValueError("这一段的顶层必须是对象 {}")
    allowed = set((DEFAULTS.get(name) or {}).keys())
    unknown = [k for k in data if k not in allowed]
    if unknown:
        raise ValueError("这些键名不认识：%s（可用键：%s）" % (", ".join(sorted(unknown)), ", ".join(sorted(allowed))))
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with _lock:
        _write_json(section_path(name), data)
    patch({name: data})
    return data


def ensure_files() -> None:
    """首次启动时把各段摊成文件，之后用户可以直接编辑 data/config/*.json。"""
    need = not os.path.isdir(CONFIG_DIR)
    if not need:
        for name in sections():
            if not os.path.exists(section_path(name)):
                need = True
                break
    if need:
        save(load())


def sections_info() -> list[dict]:
    out = []
    for name in sections():
        path = section_path(name)
        cur = load().get(name) or {}
        out.append({
            "name": name,
            "path": path,
            "exists": os.path.exists(path),
            "keys": len(cur),
            "updated": int(os.path.getmtime(path)) if os.path.exists(path) else 0,
        })
    return out


def patch(updates: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        cfg = _deep_merge(load(), updates)
        return save(cfg)


def get(path: str, default=None):
    """按点号路径读配置，如 get("risk.max_actions_per_hour")。"""
    cur: Any = load()
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur
