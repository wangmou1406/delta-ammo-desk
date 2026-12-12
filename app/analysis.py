# -*- coding: utf-8 -*-
"""行情分析引擎：把一条价格序列变成「股票式」的技术面结论。

只依赖标准库 math/statistics，便于 PyInstaller 打包和离线运行。
对外只暴露 analyze()，返回可直接喂给前端的 dict。
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Sequence


# ---------------------------------------------------------------- 参数（可配）
# 默认值必须与 app/config.py 的 indicators 段一致；config 读不到时用这里兜底。
INDICATOR_DEFAULTS = {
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
    "vol_window": 60, "pctile_window": 30, "trend_window": 20, "range_window": 30,
}
_PARAM_TTL = 8.0
_param_cache: dict = {"ts": 0.0, "v": None}


def params() -> dict:
    """当前指标周期：读 config 的 indicators 段，8 秒缓存。

    62 个品种一轮看板要调 62 次 analyze，每次都读盘会拖到几百毫秒，
    所以这里只让第一个调用者读，其余共享同一份 dict。
    """
    now = time.time()
    c = _param_cache
    if c["v"] is not None and now - c["ts"] < _PARAM_TTL:
        return c["v"]
    out = dict(INDICATOR_DEFAULTS)
    try:
        from . import config  # 延迟导入，避免 config <-> analysis 循环
        raw = (config.load() or {}).get("indicators") or {}
    except Exception:
        raw = {}
    for k, dv in out.items():
        if k not in raw:
            continue
        try:
            if isinstance(dv, int) and not isinstance(dv, bool):
                n = int(float(raw[k]))
                if n > 0:
                    out[k] = n
            elif isinstance(dv, float):
                f = float(raw[k])
                if math.isfinite(f):
                    out[k] = f
        except (TypeError, ValueError):
            pass
    # 交叉约束：快线必须短于慢线，否则 MACD / 量比会算反
    if out["macd_fast"] >= out["macd_slow"]:
        out["macd_fast"], out["macd_slow"] = INDICATOR_DEFAULTS["macd_fast"], INDICATOR_DEFAULTS["macd_slow"]
    if out["vol_fast"] >= out["vol_slow"]:
        out["vol_fast"], out["vol_slow"] = INDICATOR_DEFAULTS["vol_fast"], INDICATOR_DEFAULTS["vol_slow"]
    c["ts"], c["v"] = now, out
    return out


def reset_params() -> None:
    """配置改完想立刻生效就调一下（不调的话最多 8 秒后自动生效）。"""
    _param_cache["ts"] = 0.0
    _param_cache["v"] = None


# ---------------------------------------------------------------- 基础指标

def sma(xs: Sequence[float], n: int) -> float | None:
    if len(xs) < n:
        return None
    return sum(xs[-n:]) / n


def ema_series(xs: Sequence[float], n: int) -> list[float]:
    if not xs:
        return []
    k = 2 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(x * k + out[-1] * (1 - k))
    return out


def ema(xs: Sequence[float], n: int) -> float | None:
    if len(xs) < n:
        return None
    return ema_series(xs, n)[-1]


def macd(xs: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9):
    if len(xs) < slow + signal:
        return None
    ef, es = ema_series(xs, fast), ema_series(xs, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema_series(dif, signal)
    return {"dif": dif[-1], "dea": dea[-1], "hist": (dif[-1] - dea[-1]) * 2}


def rsi(xs: Sequence[float], n: int = 14) -> float | None:
    if len(xs) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(xs)):
        d = xs[i] - xs[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[-n:]) / n
    al = sum(losses[-n:]) / n
    if al == 0:
        return 100.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def boll(xs: Sequence[float], n: int = 20, k: float = 2.0):
    if len(xs) < n:
        return None
    window = xs[-n:]
    mid = sum(window) / n
    sd = statistics.pstdev(window) or 1e-9
    return {"up": mid + k * sd, "mid": mid, "low": mid - k * sd, "sd": sd}


def atr(candles: Sequence[dict], n: int = 14) -> float | None:
    if len(candles) < n + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-n:]) / n


def log_returns(xs: Sequence[float]) -> list[float]:
    out = []
    for a, b in zip(xs, xs[1:]):
        if a > 0 and b > 0:
            out.append(math.log(b / a))
    return out


def annual_vol(xs: Sequence[float]) -> float:
    r = log_returns(xs)
    if len(r) < 2:
        return 0.0
    return statistics.pstdev(r) * math.sqrt(365) * 100


def percentile_rank(xs: Sequence[float], value: float) -> float:
    if not xs:
        return 50.0
    below = sum(1 for x in xs if x <= value)
    return below / len(xs) * 100


def slope_r2(xs: Sequence[float]) -> tuple[float, float]:
    """返回 (对数价格斜率/天, R²)。斜率>0 上升趋势。"""
    n = len(xs)
    if n < 3:
        return 0.0, 0.0
    ys = [math.log(max(x, 1e-9)) for x in xs]
    mx = (n - 1) / 2
    my = sum(ys) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (y - my) for i, y in enumerate(ys))
    slope = sxy / sxx if sxx else 0.0
    ss_tot = sum((y - my) ** 2 for y in ys)
    pred = [my + slope * (i - mx) for i in range(n)]
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred))
    r2 = 0.0 if ss_tot <= 1e-12 else max(0.0, 1 - ss_res / ss_tot)
    return slope, r2


def support_resistance(candles: Sequence[dict], lookback: int = 40) -> tuple[float, float]:
    """用局部极值聚类粗估支撑/压力位。"""
    cs = list(candles)[-lookback:]
    if len(cs) < 5:
        lo = min((c["l"] for c in cs), default=0.0)
        hi = max((c["h"] for c in cs), default=0.0)
        return lo, hi
    piv_low, piv_high = [], []
    for i in range(2, len(cs) - 2):
        c = cs[i]
        if c["l"] <= min(cs[i - 1]["l"], cs[i - 2]["l"], cs[i + 1]["l"], cs[i + 2]["l"]):
            piv_low.append(c["l"])
        if c["h"] >= max(cs[i - 1]["h"], cs[i - 2]["h"], cs[i + 1]["h"], cs[i + 2]["h"]):
            piv_high.append(c["h"])
    price = cs[-1]["c"]
    lows = [p for p in piv_low if p < price] or [min(c["l"] for c in cs)]
    highs = [p for p in piv_high if p > price] or [max(c["h"] for c in cs)]
    return max(lows), min(highs)


# ---------------------------------------------------------------- 扩展指标

def kdj(candles: Sequence[dict], n: int = 9, m1: int = 3, m2: int = 3) -> dict | None:
    """随机指标。K/D 在 0~100，J 可越界；K 低位上穿 D 视为转强。"""
    cs = list(candles)
    if len(cs) < n:
        return None
    highs = [c["h"] for c in cs]
    lows = [c["l"] for c in cs]
    closes = [c["c"] for c in cs]
    k = d = 50.0
    for i in range(len(closes)):
        hi = max(highs[max(0, i - n + 1):i + 1])
        lo = min(lows[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi <= lo else (closes[i] - lo) / (hi - lo) * 100
        k = (m1 - 1) / m1 * k + rsv / m1
        d = (m2 - 1) / m2 * d + k / m2
    return {"k": round(k, 1), "d": round(d, 1), "j": round(3 * k - 2 * d, 1)}


def cci(candles: Sequence[dict], n: int = 14) -> float | None:
    """顺势指标：±100 之外算偏离常态，-100 以下超卖。"""
    cs = list(candles)[-n:]
    if len(cs) < 5:
        return None
    tp = [(c["h"] + c["l"] + c["c"]) / 3 for c in cs]
    ma = sum(tp) / len(tp)
    md = sum(abs(x - ma) for x in tp) / len(tp)
    if md <= 1e-9:
        return 0.0
    return round((tp[-1] - ma) / (0.015 * md), 1)


def willr(candles: Sequence[dict], n: int = 14) -> float | None:
    """威廉指标：-100~0，越接近 -80 以下越超卖。"""
    cs = list(candles)[-n:]
    if len(cs) < 5:
        return None
    hi = max(c["h"] for c in cs)
    lo = min(c["l"] for c in cs)
    if hi <= lo:
        return -50.0
    return round((hi - cs[-1]["c"]) / (hi - lo) * -100, 1)


def roc(closes: Sequence[float], n: int = 12) -> float | None:
    """变动率：近 n 根涨了百分之几。"""
    if len(closes) <= n:
        return None
    base = closes[-n - 1]
    if base <= 0:
        return None
    return round((closes[-1] - base) / base * 100, 2)


def obv(candles: Sequence[dict]) -> dict | None:
    """能量潮：用样本数当量能，涨日加、跌日减；返回近 10 根斜率与是否与价格同向。"""
    cs = list(candles)
    if len(cs) < 6:
        return None
    val = 0.0
    series = [0.0]
    for i in range(1, len(cs)):
        q = cs[i].get("n") or 1
        if cs[i]["c"] > cs[i - 1]["c"]:
            val += q
        elif cs[i]["c"] < cs[i - 1]["c"]:
            val -= q
        series.append(val)
    tail = series[-10:]
    slope, r2 = slope_r2([max(1e-6, abs(x) + 1.0) for x in tail])
    pslope, _ = slope_r2([max(1e-9, c["c"]) for c in cs[-10:]])
    return {"value": round(val, 0), "slope": round(slope, 3),
            "same_dir": (slope > 0) == (pslope > 0), "r2": round(r2, 2)}


def mfi(candles: Sequence[dict], n: int = 14) -> float | None:
    """资金流量指标：0~100，<20 超卖、>80 超买。"""
    cs = list(candles)[-(n + 1):]
    if len(cs) < 6:
        return None
    pos = neg = 0.0
    for i in range(1, len(cs)):
        tp_now = (cs[i]["h"] + cs[i]["l"] + cs[i]["c"]) / 3
        tp_prev = (cs[i - 1]["h"] + cs[i - 1]["l"] + cs[i - 1]["c"]) / 3
        flow = tp_now * (cs[i].get("n") or 1)
        if tp_now > tp_prev:
            pos += flow
        elif tp_now < tp_prev:
            neg += flow
    if pos + neg <= 1e-9:
        return 50.0
    return round(pos / (pos + neg) * 100, 1)


def vol_ratio(candles: Sequence[dict], fast: int = 5, slow: int = 20) -> float | None:
    """量比：近 5 根平均样本数 / 近 20 根，>1.5 说明最近更活跃。"""
    cs = list(candles)
    if len(cs) < slow:
        return None
    f = sum((c.get("n") or 0) for c in cs[-fast:]) / fast
    s = sum((c.get("n") or 0) for c in cs[-slow:]) / slow
    if s <= 0:
        return None
    return round(f / s, 2)


def max_drawdown(closes: Sequence[float], n: int = 30) -> float | None:
    """近 n 根最大回撤（百分比，正数）。"""
    xs = list(closes)[-n:]
    if len(xs) < 5:
        return None
    peak = xs[0]
    mdd = 0.0
    for x in xs:
        peak = max(peak, x)
        if peak > 0:
            mdd = max(mdd, (peak - x) / peak * 100)
    return round(mdd, 1)


def dip_win_rate(candles: Sequence[dict], n: int = 20, take: float = 5.0, within: int = 3) -> dict | None:
    """低吸胜率：过去 n 根里，任一根收盘买入后 within 根内最高价能否摸到 +take%。"""
    cs = list(candles)
    if len(cs) < 8:
        return None
    start = max(0, len(cs) - n - within)
    win = tot = 0
    for i in range(start, len(cs) - within):
        buy = cs[i]["c"]
        if buy <= 0:
            continue
        tot += 1
        top = max(c["h"] for c in cs[i + 1:i + 1 + within])
        if (top - buy) / buy * 100 >= take:
            win += 1
    if not tot:
        return None
    return {"pct": round(win / tot * 100, 0), "samples": tot, "take": take}


def streak(closes: Sequence[float]) -> int:
    """连续涨（正）或跌（负）的根数。"""
    if len(closes) < 2:
        return 0
    n = 0
    last = closes[-1]
    for x in reversed(closes[:-1]):
        if (last - x) > 0 and n >= 0:
            n += 1
        elif (last - x) < 0 and n <= 0:
            n -= 1
        else:
            break
        last = x
    return n


def sharpe(closes: Sequence[float], n: int = 60) -> float | None:
    """日收益夏普（年化），无风险利率按 0。"""
    xs = list(closes)[-(n + 1):]
    if len(xs) < 10:
        return None
    rets = []
    for i in range(1, len(xs)):
        if xs[i - 1] > 0:
            rets.append((xs[i] - xs[i - 1]) / xs[i - 1])
    if len(rets) < 5:
        return None
    mu = sum(rets) / len(rets)
    sd = statistics.pstdev(rets)
    if sd <= 1e-9:
        return None
    return round(mu / sd * math.sqrt(365), 2)


# ---------------------------------------------------------------- 综合结论

SIGNALS = {
    "strong_buy": ("强烈买入", "good"),
    "buy": ("可以买入", "ok"),
    "hold": ("观望", "muted"),
    "sell": ("建议卖出", "warn"),
    "avoid": ("不建议", "bad"),
}


def analyze(candles: Sequence[dict], fee_pct: float = 5.0, ext: dict | None = None) -> dict:
    """candles: 按时间升序的 K 线（t/o/h/l/c/n）。ext: 外部锚点（worth_buy 等）。"""
    closes = [c["c"] for c in candles
              if c.get("c") is not None and isinstance(c["c"], (int, float))
              and math.isfinite(c["c"]) and c["c"] > 0]
    if not closes:
        return {"ok": False, "signal": "hold", "score": 50, "reasons": ["无行情数据"]}

    P = params()
    price = closes[-1]
    ma5 = sma(closes, P["ma_fast"])
    ma10 = sma(closes, P["ma_mid"])
    ma20 = sma(closes, P["ma_slow"])
    r14 = rsi(closes, P["rsi_n"])
    md = macd(closes, P["macd_fast"], P["macd_slow"], P["macd_signal"])
    bb = boll(closes, P["boll_n"], P["boll_k"])
    a = atr(candles, P["atr_n"])
    vol = annual_vol(closes[-P["vol_window"]:])
    pr = percentile_rank(closes[-P["pctile_window"]:], price)
    slope, r2 = slope_r2(closes[-P["trend_window"]:])
    sup, res = support_resistance(candles, P["support_lookback"])
    rw = P["range_window"]
    day_lo = min(c["l"] for c in candles[-rw:]) if candles else price
    day_hi = max(c["h"] for c in candles[-rw:]) if candles else price

    # ---- 扩展指标（KDJ/CCI/威廉/ROC/OBV/MFI/量比/回撤/低吸胜率/夏普/布林带宽）
    kd = kdj(candles, P["kdj_n"], P["kdj_m1"], P["kdj_m2"])
    cci_v = cci(candles, P["cci_n"])
    will_v = willr(candles, P["willr_n"])
    roc_v = roc(closes, P["roc_n"])
    obv_v = obv(candles)
    mfi_v = mfi(candles, P["mfi_n"])
    vr = vol_ratio(candles, P["vol_fast"], P["vol_slow"])
    mdd = max_drawdown(closes, P["mdd_n"])
    dw = dip_win_rate(candles, P["dip_n"], P["dip_take"], P["dip_within"])
    stk = streak(closes)
    shp = sharpe(closes, P["sharpe_n"])
    bw = round((bb["up"] - bb["low"]) / price * 100, 1) if bb and price else None

    mu = statistics.median(closes[-rw:]) if len(closes) >= 5 else price
    sigma = statistics.pstdev(closes[-rw:]) if len(closes) >= 5 else price * 0.08
    sigma = sigma or price * 0.05

    # 参考买卖价：以 30 日中位数为中枢，按波动率缩放，再与外部锚点融合
    buy_ref = mu - 1.15 * sigma
    sell_ref = mu + 0.95 * sigma
    if ext:
        if ext.get("worth_buy"):
            buy_ref = min(buy_ref * 1.06, max(ext["worth_buy"], buy_ref * 0.9))
        if ext.get("safe_sell"):
            sell_ref = max(sell_ref * 0.94, min(ext["safe_sell"], sell_ref * 1.1))
    buy_ref = max(1.0, min(buy_ref, price * 1.02))
    sell_ref = max(sell_ref, buy_ref * 1.02)

    gross = (sell_ref - buy_ref) / buy_ref * 100
    net = gross - fee_pct

    # ---- 打分（0~100，越高越值得买）
    score = 50.0
    reasons: list[str] = []

    if pr < 20:
        score += 16; reasons.append(f"处于 30 日价格低位（分位 {pr:.0f}%）")
    elif pr < 40:
        score += 8; reasons.append(f"价格偏低（分位 {pr:.0f}%）")
    elif pr > 80:
        score -= 16; reasons.append(f"处于 30 日高位（分位 {pr:.0f}%）")
    elif pr > 65:
        score -= 7

    if r14 is not None:
        if r14 < 30:
            score += 12; reasons.append(f"RSI {r14:.0f} 超卖")
        elif r14 < 45:
            score += 5
        elif r14 > 70:
            score -= 12; reasons.append(f"RSI {r14:.0f} 超买")
        elif r14 > 60:
            score -= 5

    if md:
        if md["hist"] > 0 and md["dif"] < 0:
            score += 6; reasons.append("MACD 底背离迹象")
        if md["hist"] > 0 and md["dif"] > 0:
            score += 3
        if md["hist"] < 0 and md["dif"] > 0:
            score -= 8; reasons.append("MACD 高位死叉风险")

    if slope > 0.004:
        score += 4 if r2 > 0.5 else 1
    elif slope < -0.012 and r2 > 0.6:
        score -= 10; reasons.append("中期下行趋势明确")

    if net >= 18:
        score += 14; reasons.append(f"理论净利 {net:.0f}%/轮（已扣 {fee_pct:.0f}% 手续费）")
    elif net >= 10:
        score += 8
    elif net < 4:
        score -= 10; reasons.append("买卖价差过窄，扣费后几乎无利")

    if vol > 260:
        score -= 9; reasons.append(f"波动率偏高（{vol:.0f}%）风险大")
    elif 40 <= vol <= 180:
        score += 4

    if bb and price < bb["low"]:
        score += 6; reasons.append("跌破布林下轨")
    elif bb and price > bb["up"]:
        score -= 6; reasons.append("突破布林上轨")

    if ext and ext.get("signal") == "可以入手":
        score += 6; reasons.append("外部行情站标记「可以入手」")

    # ---- 扩展指标打分
    if kd:
        if kd["k"] < 20 and kd["k"] > kd["d"]:
            score += 6; reasons.append(f"KDJ 低位金叉（K {kd['k']:.0f} 上穿 D {kd['d']:.0f}）")
        elif kd["j"] > 100:
            score -= 5; reasons.append("KDJ 高位钝化，追高风险")
    if cci_v is not None:
        if cci_v < -100:
            score += 5; reasons.append(f"CCI {cci_v:.0f} 进入超卖区")
        elif cci_v > 100:
            score -= 5; reasons.append(f"CCI {cci_v:.0f} 过热")
    if mfi_v is not None:
        if mfi_v < 20:
            score += 5; reasons.append(f"资金流 MFI {mfi_v:.0f} 超卖")
        elif mfi_v > 80:
            score -= 4; reasons.append(f"资金流 MFI {mfi_v:.0f} 超买")
    if vr is not None and vr >= 1.6 and roc_v is not None and roc_v > 0:
        score += 3; reasons.append(f"近 5 根量比 {vr:.1f} 放大")
    if dw and dw.get("samples", 0) >= 8 and dw["pct"] >= 70:
        score += 4; reasons.append(f"近 20 根低吸胜率 {dw['pct']:.0f}%")
    if mdd is not None and mdd >= 45:
        score -= 5; reasons.append(f"30 日最大回撤 {mdd:.0f}%，波动剧烈")

    score = max(0.0, min(100.0, score))
    if score >= 78:
        sig = "strong_buy"
    elif score >= 62:
        sig = "buy"
    elif score >= 42:
        sig = "hold"
    elif score >= 28:
        sig = "sell"
    else:
        sig = "avoid"

    return {
        "ok": True,
        "price": round(price, 2),
        "ma5": round(ma5, 2) if ma5 else None,
        "ma10": round(ma10, 2) if ma10 else None,
        "ma20": round(ma20, 2) if ma20 else None,
        "rsi14": round(r14, 1) if r14 is not None else None,
        "macd": {k: round(v, 3) for k, v in md.items()} if md else None,
        "boll": {k: round(v, 2) for k, v in bb.items()} if bb else None,
        "atr": round(a, 2) if a else None,
        "atr_pct": round(a / price * 100, 2) if a and price else None,
        "vol_annual": round(vol, 1),
        "pctile30": round(pr, 1),
        "trend": round(slope * 100, 2),
        "trend_r2": round(r2, 2),
        "support": round(sup, 2),
        "resistance": round(res, 2),
        "low30": round(day_lo, 2),
        "high30": round(day_hi, 2),
        "buy_ref": round(buy_ref, 2),
        "sell_ref": round(sell_ref, 2),
        "gross_pct": round(gross, 2),
        "net_pct": round(net, 2),
        "score": round(score, 1),
        "signal": sig,
        "signal_label": SIGNALS[sig][0],
        "signal_tone": SIGNALS[sig][1],
        "kdj": kd,
        "cci14": cci_v,
        "willr14": will_v,
        "roc12": roc_v,
        "obv": obv_v,
        "mfi14": mfi_v,
        "vol_ratio": vr,
        "mdd30": mdd,
        "dip_win": dw,
        "streak": stk,
        "sharpe": shp,
        "boll_width": bw,
        "ma_periods": [P["ma_fast"], P["ma_mid"], P["ma_slow"]],
        "periods": {
            "rsi": P["rsi_n"], "boll": P["boll_n"], "atr": P["atr_n"],
            "kdj": P["kdj_n"], "cci": P["cci_n"], "willr": P["willr_n"],
            "roc": P["roc_n"], "mfi": P["mfi_n"], "vol": [P["vol_fast"], P["vol_slow"]],
            "mdd": P["mdd_n"], "dip": P["dip_n"], "sharpe": P["sharpe_n"],
        },
        "reasons": reasons[:8],
        "bars": len(closes),
    }
