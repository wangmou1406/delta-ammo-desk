# -*- coding: utf-8 -*-
"""价格预测：对数空间「带阻尼趋势 + OU 均值回复」，输出未来 N 天的中位路径与 80% 区间。

为什么这么算（而不是直接线性外推）：
- 子弹价格是均值回复的（一个价位上去了会有人来卖、低了会有人买），纯趋势外推几天就离谱；
- 用对数空间，乘性波动才能相加；趋势按 exp(-t/tau) 衰减，越远越向中枢回；
- 区间宽度按 sqrt(t) 扩张，用加权残差标准差估，不依赖正态假设的常数方差。

全部标准库（math），结果按 10 分钟缓存，62 个品种全量算一遍也就几毫秒。
"""
from __future__ import annotations

import math
import time

from . import analysis, db

# 以下都是默认值，真实取值见 config 的 predict 段（改完 8 秒内生效）
TAU_TREND = 16.0      # 趋势半衰尺度（天）：越远越不信趋势
TAU_REVERT = 9.0      # 偏离中枢的回归尺度（天）
BAND_Z = 1.2816       # 80% 双侧区间的正态分位
DECAY = 0.985         # 加权最小二乘的时间衰减
MIN_SAMPLES = 8
HISTORY_DAYS = 120
CACHE_TTL = 600       # 秒
_cache: dict[str, tuple[float, dict]] = {}
_P_TTL = 8.0
_p_cache: dict = {"ts": 0.0, "v": None}


def params() -> dict:
    """预测模型常数：读 config 的 predict 段，8 秒缓存。"""
    now = time.time()
    c = _p_cache
    if c["v"] is not None and now - c["ts"] < _P_TTL:
        return c["v"]
    out = {
        "trend_tau_days": TAU_TREND, "revert_tau_days": TAU_REVERT, "band_z": BAND_Z,
        "decay": DECAY, "min_samples": MIN_SAMPLES, "history_days": HISTORY_DAYS,
        "cache_ttl_sec": CACHE_TTL, "flat_pct": 3.0, "revert_ma_days": 20,
        "conf_base": 0.34, "conf_r2": 0.46, "conf_vol": 0.2,
    }
    try:
        from . import config
        raw = (config.load() or {}).get("predict") or {}
    except Exception:
        raw = {}
    for k, dv in out.items():
        if k not in raw:
            continue
        try:
            f = float(raw[k])
            if math.isfinite(f) and f > 0:
                out[k] = f if isinstance(dv, float) else int(f)
        except (TypeError, ValueError):
            pass
    # τ 太小会让趋势几乎立刻消失，给个下限
    out["trend_tau_days"] = max(1.0, out["trend_tau_days"])
    out["revert_tau_days"] = max(1.0, out["revert_tau_days"])
    c["ts"], c["v"] = now, out
    return out


def reset_params() -> None:
    _p_cache["ts"], _p_cache["v"] = 0.0, None


def _daily(item_id: int, days: int = 120) -> list[dict]:
    since = int(time.time()) - days * 86400
    rows = db.candles(item_id, 86400, since)
    return [r for r in rows if r.get("c")]


def _wls(xs: list[float], ys: list[float], decay: float = 0.985):
    """加权最小二乘拟合 y = a + b*x，返回 (a, b, r2)。"""
    n = len(xs)
    sw = sx = sy = sxx = sxy = 0.0
    for i, (x, y) in enumerate(zip(xs, ys)):
        w = decay ** (n - 1 - i)
        sw += w
        sx += w * x
        sy += w * y
        sxx += w * x * x
        sxy += w * x * y
    if sw <= 0 or n < 3:
        return (ys[-1] if ys else 0.0), 0.0, 0.0
    mx, my = sx / sw, sy / sw
    den = sxx - sw * mx * mx
    if abs(den) < 1e-9:
        return my, 0.0, 0.0
    b = (sxy - sw * mx * my) / den
    a = my - b * mx
    sst = sum((decay ** (n - 1 - i)) * (y - my) ** 2 for i, y in enumerate(ys))
    sse = sum((decay ** (n - 1 - i)) * (y - (a + b * x)) ** 2 for i, (x, y) in enumerate(zip(xs, ys)))
    r2 = 0.0 if sst <= 1e-12 else max(0.0, min(1.0, 1 - sse / sst))
    return a, b, r2


def forecast(item_id: int, name: str = "", horizon: int = 14, days: int | None = None) -> dict:
    P = params()
    candles = _daily(item_id, int(days or P["history_days"]))
    if len(candles) < int(P["min_samples"]):
        return {"ok": False, "error": "历史样本不足，先让它多采几轮行情", "item_id": item_id, "name": name}

    ts = [float(c["t"]) for c in candles]
    closes = [float(c["c"]) for c in candles]
    logs = [math.log(max(1e-6, p)) for p in closes]
    n = len(logs)

    # 横轴用「天」而不是时间戳，斜率才解释得通
    xs = [(t - ts[0]) / 86400.0 for t in ts]
    a, b, r2 = _wls(xs, logs, decay=float(P["decay"]))
    fit = [a + b * x for x in xs]
    resid = [y - f for y, f in zip(logs, fit)]
    sigma = math.sqrt(sum(r * r for r in resid) / max(1, n - 2)) if n > 2 else 0.0
    sigma = max(sigma, 0.004)

    # 偏离中枢的部分：向 20 日中位回归
    med20 = analysis.sma(closes, max(2, int(P["revert_ma_days"]))) or closes[-1]
    dev = math.log(max(1e-6, closes[-1])) - math.log(max(1e-6, med20))

    last_t = xs[-1]
    base_log = fit[-1]
    mid: list[float] = []
    lo: list[float] = []
    hi: list[float] = []
    pts: list[dict] = []
    day0 = int(ts[-1])
    tt = float(P["trend_tau_days"])
    tr = max(1e-6, float(P["revert_tau_days"]))
    for i in range(1, horizon + 1):
        trend = b * tt * (1 - math.exp(-i / tt))                    # 阻尼累积漂移
        revert = dev * math.exp(-i / tr)                            # 偏离回归
        core = base_log + trend
        m = core + revert
        band = float(P["band_z"]) * sigma * math.sqrt(i)            # 80% 区间
        mid.append(math.exp(m))
        lo.append(math.exp(m - band))
        hi.append(math.exp(m + band))
        pts.append({"t": day0 + i * 86400, "mid": round(math.exp(m), 2),
                    "lo": round(math.exp(m - band), 2), "hi": round(math.exp(m + band), 2)})

    price = closes[-1]
    exp_pct = (mid[-1] / price - 1) * 100
    vol = analysis.annual_vol(closes) if len(closes) >= 10 else 0.0
    conf = 100 * (float(P["conf_base"]) + float(P["conf_r2"]) * r2
                  + float(P["conf_vol"]) * min(1.0, 40.0 / max(vol, 1.0)))
    conf = max(5.0, min(95.0, conf))

    flat = float(P["flat_pct"])
    if exp_pct > flat:
        direction, label = "up", "看涨"
    elif exp_pct < -flat:
        direction, label = "down", "看跌"
    else:
        direction, label = "flat", "震荡"

    return {
        "ok": True,
        "item_id": item_id,
        "name": name,
        "price": round(price, 2),
        "horizon": horizon,
        "points": pts,
        "exp_pct": round(exp_pct, 2),
        "lo_pct": round((lo[-1] / price - 1) * 100, 2),
        "hi_pct": round((hi[-1] / price - 1) * 100, 2),
        "target": round(mid[-1], 2),
        "direction": direction,
        "direction_label": label,
        "confidence": round(conf, 1),
        "r2": round(r2, 3),
        "vol_annual": round(vol, 1),
        "slope_pct_day": round((math.exp(b) - 1) * 100, 3),
        "sigma_day_pct": round((math.exp(sigma) - 1) * 100, 2),
        "med20": round(med20, 2),
        "deviation_pct": round((price / med20 - 1) * 100, 2) if med20 else 0.0,
        "support": round(min(lo), 2),
        "resistance": round(max(hi), 2),
        "basis": f"加权对数趋势（R²={r2:.2f}）+ 偏离回归，样本 {n} 根日线",
        "computed_at": int(time.time()),
    }


def _cached(key: str, fn):
    hit = _cache.get(key)
    now = time.time()
    if hit and now - hit[0] < float(params()["cache_ttl_sec"]):
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def item(item_id: int, name: str = "", horizon: int = 14) -> dict:
    return _cached(f"i:{item_id}:{horizon}", lambda: forecast(item_id, name, horizon))


def board(horizon: int = 7) -> list[dict]:
    def build():
        rows = []
        for it in db.all_items():
            try:
                f = forecast(it["id"], it.get("name") or "", horizon)
            except Exception as exc:  # 单个品种算挂了不影响整板
                f = {"ok": False, "item_id": it["id"], "name": it.get("name"), "error": str(exc)}
            rows.append(f)
        return rows
    return _cached(f"board:{horizon}", build)


def refresh(horizon: int = 7) -> dict:
    """强制重算整板（给调度任务用）。"""
    _cache.clear()
    rows = board(horizon)
    ok = [r for r in rows if r.get("ok")]
    up = sum(1 for r in ok if r["direction"] == "up")
    down = sum(1 for r in ok if r["direction"] == "down")
    return {"total": len(rows), "ok": len(ok), "up": up, "down": down,
            "flat": len(ok) - up - down, "horizon": horizon}


def cache_info() -> dict:
    return {"entries": len(_cache), "ttl": CACHE_TTL}
