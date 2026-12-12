# -*- coding: utf-8 -*-
"""截屏与界面识别。

只做三件事：把游戏窗口抓成图、按名字找锚点、读数字。
所有坐标都记在 1920x1080 基准里，运行时按真实窗口客户区等比换算，
这样换分辨率/缩放也不用重新标一遍（16:9 之外直接拒绝，避免坐标全错）。
"""
from __future__ import annotations

import base64
import io
import json
import os
import time

import numpy as np

try:
    import mss
    import mss.tools
except Exception:
    mss = None

try:
    import cv2
except Exception:
    cv2 = None

try:
    import win32gui
    import win32con
except Exception:
    win32gui = None

from . import config

PROFILE_DIR = os.path.join(config.APP_DIR, "profiles")
SHOT_DIR = os.path.join(config.DATA_DIR, "shots")
os.makedirs(PROFILE_DIR, exist_ok=True)
os.makedirs(SHOT_DIR, exist_ok=True)


class VisionError(Exception):
    pass


class UnknownUI(VisionError):
    """认不出的界面：宁可停手，不要乱点。"""


def profile_path(name: str | None = None) -> str:
    name = name or config.get("game.profile", "profiles/default.json")
    if not name.endswith(".json"):
        name = name + ".json"
    return os.path.join(PROFILE_DIR, os.path.basename(name))


# 满仓 / 安全验证 / 倒计时识别区域（1920x1080 基准，来自 MaaDeltaForce 的 1280x720 pipeline 等比放大 1.5）。
DEFAULT_REGIONS = {
    "craft_full": [720, 128, 480, 90],        # 仓库空间不足之类
    "craft_security": [450, 240, 1020, 570],  # G.T.I. / SECURITY / 安全验证
    "craft_status": [225, 423, 108, 57],      # 空闲 / 生产中
    "craft_timer": [150, 462, 126, 48],       # 倒计时 hh:mm:ss
}

# 通用的 1920x1080 布局猜测值：只为「先跑起来」用，真机点偏了就到标定页改。
# 这里没有任何猜出来的坐标写死进流程，全部可在 profiles/default.json 覆盖。
DEFAULT_ANCHORS = {
    "nav_market": [300, 70],
    "nav_craft": [560, 70],
    "nav_mail": [1080, 70],
    "search_box": [760, 180],
    "first_result": [700, 300],
    "tab_sell": [900, 300],
    "qty_input": [700, 520],
    "price_input": [700, 590],
    "btn_buy": [1120, 700],
    "btn_sell": [1120, 700],
    "btn_confirm": [1060, 640],
    "craft_first_slot": [500, 300],
    "craft_qty_plus": [900, 560],
    "btn_fill": [820, 640],          # 一键补齐（把缺的材料一次买齐）
    "btn_start_craft": [1100, 700],
    # 四个制造台：技术中心 / 工作台 / 制药台 / 防具台
    "craft_dept_tech": [430, 250],
    "craft_dept_workbench": [700, 250],
    "craft_dept_pharmacy": [980, 250],
    "craft_dept_armor": [1250, 250],
    "btn_claim_all": [1500, 200],
    # 启动器与登录：启动器上的「开始游戏」、扫码界面中心（只用于截图定位，不点二维码）
    "launcher_play": [960, 820],
    "login_qr": [960, 540],
}


def load_profile(name: str | None = None) -> dict:
    p = profile_path(name)
    prof = {"resolution": [1920, 1080], "anchors": {}, "regions": {}, "templates": {}}
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                prof.update(json.load(f) or {})
        except Exception:
            pass
    own = dict(prof.get("anchors") or {})
    saved_src = dict(prof.get("source") or {})
    merged = {k: list(v) for k, v in DEFAULT_ANCHORS.items()}
    merged.update(own)
    src = {}
    for k in merged:
        s = saved_src.get(k)
        if s == "sampled":
            src[k] = "sampled"
        elif s == "default":
            src[k] = "default"
        else:
            src[k] = "sampled" if k in own else "default"
    prof["regions"] = {**DEFAULT_REGIONS, **dict(prof.get("regions") or {})}
    prof["anchors"] = merged
    prof["source"] = src
    prof["calibrated"] = sorted([k for k in src if src[k] == "sampled"])
    return prof


def anchor_source(prof: dict, name: str) -> str:
    return (prof.get("source") or {}).get(name, "default")


def save_profile(prof: dict, name: str | None = None) -> str:
    p = profile_path(name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(prof, f, ensure_ascii=False, indent=2)
    return p


# ---------------- 窗口 ----------------
BROWSER_CLASSES = {"Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow",
                   "Chrome_WidgetWin_0", "IEFrame"}
GAME_CLASSES = {"UnrealWindow", "UnrealWindowClass", "SDL_app", "UnityWndClass"}


def _score_window(title: str, cls: str) -> int:
    """给候选窗口打分：类名像游戏、标题精确匹配的优先，浏览器直接出局。"""
    s = 0
    if cls in GAME_CLASSES:
        s += 50
    elif cls in BROWSER_CLASSES:
        return -999
    if title == config.get("game.window_title", "三角洲行动"):
        s += 30
    elif title.startswith(config.get("game.window_title", "三角洲行动")):
        s += 6
    # 标题里带浏览器/编辑器痕迹的降权
    for bad in ("Edge", "Chrome", "Firefox", "Visual Studio", "Code", "和另外"):
        if bad in title:
            s -= 20
    if "Delta" in cls or "Force" in cls:
        s += 5
    return s


def find_window(title: str | None = None) -> dict | None:
    """找游戏窗口。必须避开浏览器——本工具自己的网页标题也含「三角洲行动」。"""
    title = title or config.get("game.window_title", "三角洲行动")
    if win32gui is None:
        return None
    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        t = win32gui.GetWindowText(hwnd)
        if not t or title not in t:
            return
        try:
            cls = win32gui.GetClassName(hwnd)
        except Exception:
            cls = ""
        sc = _score_window(t, cls)
        if sc > 0:
            found.append((sc, hwnd))

    win32gui.EnumWindows(cb, None)
    if not found:
        return None
    found.sort(key=lambda x: -x[0])
    hwnd = found[0][1]
    l, t, r, b = win32gui.GetClientRect(hwnd)
    sx, sy = win32gui.ClientToScreen(hwnd, (l, t))
    return {"hwnd": hwnd, "title": win32gui.GetWindowText(hwnd),
            "x": sx, "y": sy, "w": r - l, "h": b - t}


def activate(hwnd: int) -> None:
    if win32gui is None:
        return
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ---------------- 抓图 ----------------
def capture(win: dict) -> np.ndarray:
    if mss is None:
        raise VisionError("缺少 mss 依赖")
    with mss.mss() as sct:
        raw = sct.grab({"left": win["x"], "top": win["y"], "width": win["w"], "height": win["h"]})
        img = np.array(raw)[:, :, :3]
    return img


def save_shot(img: np.ndarray, tag: str = "shot") -> str:
    path = os.path.join(SHOT_DIR, f"{tag}_{int(time.time())}.png")
    if cv2 is not None:
        cv2.imwrite(path, img)
    return path


def shot_b64(img: np.ndarray) -> str:
    ok, buf = cv2.imencode(".png", img) if cv2 is not None else (False, None)
    if not ok:
        raise VisionError("编码失败")
    return base64.b64encode(buf.tobytes()).decode()


# ---------------- 坐标换算 ----------------
def to_client(prof: dict, x: float, y: float, win: dict) -> tuple[int, int]:
    bw, bh = prof.get("resolution", [1920, 1080])[:2]
    return int(win["x"] + x * win["w"] / bw), int(win["y"] + y * win["h"] / bh)


def anchor_xy(prof: dict, name: str) -> tuple[int, int] | None:
    a = prof.get("anchors", {}).get(name)
    if not a:
        return None
    if isinstance(a, dict):
        return int(a.get("x", 0)), int(a.get("y", 0))
    return int(a[0]), int(a[1])


def require_anchor(prof: dict, name: str) -> tuple[int, int]:
    xy = anchor_xy(prof, name)
    if xy is None:
        raise UnknownUI(f"缺少锚点 {name}，请先在「标定」页点一遍")
    return xy


# ---------------- 识别 ----------------
def region_of(prof: dict, name: str, win: dict) -> np.ndarray:
    r = prof.get("regions", {}).get(name)
    if not r:
        raise UnknownUI(f"缺少识别区域 {name}")
    img = capture(win)
    bw, bh = prof.get("resolution", [1920, 1080])[:2]
    x = int(r[0] * win["w"] / bw)
    y = int(r[1] * win["h"] / bh)
    w = int(r[2] * win["w"] / bw)
    h = int(r[3] * win["h"] / bh)
    return img[max(0, y):y + h, max(0, x):x + w]


def find_template(img: np.ndarray, tpl_path: str, threshold: float = 0.85) -> tuple[int, int, float] | None:
    if cv2 is None or not os.path.exists(tpl_path):
        return None
    tpl = cv2.imread(tpl_path)
    if tpl is None:
        return None
    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    _, maxv, _, maxloc = cv2.minMaxLoc(res)
    if maxv < threshold:
        return None
    return maxloc[0], maxloc[1], float(maxv)


_ocr_reader = None


def _reader():
    global _ocr_reader
    if _ocr_reader is None:
        try:
            import easyocr
            _ocr_reader = easyocr.Reader(["ch_sim", "en"], gpu=False, verbose=False)
        except Exception:
            _ocr_reader = False
    return _ocr_reader or None


def read_text(img: np.ndarray) -> str:
    r = _reader()
    if r is None:
        return ""
    try:
        return " ".join(r.readtext(img, detail=0, paragraph=True))
    except Exception:
        return ""


def clean_number(s: str) -> int | None:
    """GTImaster 的清洗套路：去掉千分位/小数点/空格，Q→0，O→0。"""
    if not s:
        return None
    t = (s.replace(",", "").replace(".", "").replace(" ", "")
          .replace("Q", "0").replace("O", "0").replace("o", "0")
          .replace("币", "").replace("哈夫", ""))
    digits = "".join(ch for ch in t if ch.isdigit())
    return int(digits) if digits else None


def read_number(prof: dict, region: str, win: dict, ref_price: float | None = None) -> int | None:
    img = region_of(prof, region, win)
    val = clean_number(read_text(img))
    if val is None:
        return None
    if ref_price and val < ref_price * 0.1:
        return None                      # 少位：识别不全，宁可丢弃
    return val


def health() -> dict:
    win = find_window()
    return {
        "mss": mss is not None,
        "opencv": cv2 is not None,
        "win32": win32gui is not None,
        "ocr": _reader() is not None,
        "window": win,
        "window_ok": win is not None,
        "ratio_ok": bool(win) and abs(win["w"] / max(1, win["h"]) - 16 / 9) < 0.04 if win else None,
        "profile": os.path.basename(profile_path()),
        "anchors": len(load_profile().get("anchors", {})),
    }
