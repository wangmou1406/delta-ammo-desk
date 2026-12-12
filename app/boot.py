"""游戏启动与登录编排。

一条链：检测装没装 → 没装就下载静默安装 → 启动客户端 → 等在网页里看到扫码界面 →
用户扫码 → 确认已进大厅。每一步都落 data/boot.json，网页轮询就能看到进展。

设计上的两个取舍：
1. 扫码这一步不替用户点。二维码在游戏窗口里，工具只把画面搬到网页上，
   登录成功与否由「模板匹配命中大厅标志」或「用户点我已登录」判定，不猜。
2. 安装包地址不写死。三角洲的官方安装包链接会变，写死只会过期，
   所以在设置页填 URL，或者直接把安装包丢进 data/download 选本地文件。
"""
import os
import re
import subprocess
import threading
import time
import glob

from . import config, paths

BOOT_PATH = os.path.join(config.DATA_DIR, "boot.json")
DOWNLOAD_DIR = os.path.join(config.DATA_DIR, "download")
_LOCK = threading.RLock()
_JOB = {"thread": None, "kind": ""}

STAGES = ("unknown", "not_installed", "installing", "installed",
          "launching", "waiting_login", "logged_in", "error")


def _now() -> float:
    return time.time()


def _cfg() -> dict:
    return (config.load().get("game") or {}).get("boot") or {}


def _load() -> dict:
    import json
    if not os.path.exists(BOOT_PATH):
        return {"stage": "unknown", "logs": []}
    try:
        with open(BOOT_PATH, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    d.setdefault("stage", "unknown")
    d.setdefault("logs", [])
    return d


def _save(d: dict) -> None:
    import json
    os.makedirs(os.path.dirname(BOOT_PATH), exist_ok=True)
    d["updated_at"] = _now()
    tmp = BOOT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, BOOT_PATH)


def _log(msg: str, level: str = "info", stage: str = "") -> None:
    with _LOCK:
        d = _load()
        logs = d.get("logs") or []
        logs.append({"ts": _now(), "level": level, "msg": msg})
        d["logs"] = logs[-60:]
        d["message"] = msg
        if stage:
            d["stage"] = stage
        _save(d)


def _set(**kw) -> dict:
    with _LOCK:
        d = _load()
        d.update(kw)
        _save(d)
        return d


# ---------------- 检测 ----------------
def _exe_ok(p: str) -> bool:
    return bool(p) and os.path.isfile(p) and p.lower().endswith(".exe")


def _scan_dir_for_exe(folder: str, depth: int = 2) -> list:
    out = []
    if not folder or not os.path.isdir(folder):
        return out
    pats = ("*elta*.exe", "*Delta*.exe", "*launcher*.exe", "*Launcher*.exe", "*game*.exe", "*Game*.exe")
    base = folder.rstrip("\\/")
    for i in range(depth):
        sub = base + ("\\*" * i)
        for pat in pats:
            for p in glob.glob(os.path.join(sub, pat)):
                if os.path.isfile(p):
                    out.append(p)
    return out


def _reg_candidates() -> list:
    """从卸载注册表里找三角洲的安装目录。找不到就返回空，不报错。"""
    try:
        import winreg
    except Exception:
        return []
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    words = ("三角洲", "delta force", "deltaforce", "delta-force")
    found = []
    for hive, path in roots:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        for idx in range(256):
            try:
                sub = winreg.EnumKey(key, idx)
            except OSError:
                break
            try:
                sk = winreg.OpenKey(key, sub)
                name = str(winreg.QueryValueEx(sk, "DisplayName")[0] or "")
            except OSError:
                continue
            low = name.lower()
            if not any(w in low for w in words):
                continue
            for val in ("DisplayIcon", "InstallLocation", "UninstallString"):
                try:
                    raw = str(winreg.QueryValueEx(sk, val)[0] or "")
                except OSError:
                    continue
                raw = raw.strip('"')
                if val == "InstallLocation":
                    found.extend(_scan_dir_for_exe(raw))
                elif raw.lower().endswith(".exe"):
                    found.append(raw)
    return found


def detect() -> dict:
    """返回 {installed, exe, launcher, source}；exe 是能直接跑起来的那个。"""
    c = _cfg()
    manual = (c.get("exe_path") or "").strip()
    if _exe_ok(manual):
        return {"installed": True, "exe": manual, "launcher": c.get("launcher_path") or "", "source": "配置"}
    cands = []
    for hint in (c.get("search_dirs") or []):
        cands.extend(_scan_dir_for_exe(hint))
    cands.extend(_reg_candidates())
    for guess in (
        r"C:\\Program Files\\Tencent\\DeltaForce",
        r"C:\\Program Files (x86)\\Tencent\\DeltaForce",
        r"D:\\Program Files\\Tencent\\DeltaForce",
        r"C:\\Program Files\\Delta Force",
    ):
        cands.extend(_scan_dir_for_exe(guess))
    seen, uniq = set(), []
    for p in cands:
        k = p.lower()
        if k not in seen and os.path.isfile(p):
            seen.add(k)
            uniq.append(p)
    if not uniq:
        return {"installed": False, "exe": "", "launcher": "", "source": ""}
    # 优先带 launcher 字样的，其次路径最短的
    uniq.sort(key=lambda p: (0 if "launch" in p.lower() else 1, len(p)))
    return {"installed": True, "exe": uniq[0], "launcher": uniq[0], "source": "自动发现"}


# ---------------- 安装 ----------------
def _download(url: str, on_progress=None) -> str:
    import httpx
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    name = os.path.basename(url.split("?")[0]) or "installer.exe"
    if not name.lower().endswith(".exe"):
        name += ".exe"
    dst = os.path.join(DOWNLOAD_DIR, name)
    tmp = dst + ".part"
    with httpx.Client(verify=False, timeout=60, follow_redirects=True) as cli:
        with cli.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(262144):
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress and total:
                        on_progress(got, total)
    os.replace(tmp, dst)
    return dst


def _install_worker(url: str) -> None:
    c = _cfg()
    try:
        _set(stage="installing", message="开始下载安装包", started_at=_now())
        _log("下载安装包：" + (url or "本地文件"))
        if url.startswith("http"):
            def prog(got, total):
                pct = int(got * 100 / max(1, total))
                _set(message="下载中 %d%%（%d / %d MB）" % (pct, got // 1048576, total // 1048576))
            path = _download(url, prog)
        else:
            path = url
        if not os.path.isfile(path):
            raise RuntimeError("安装包不存在：" + path)
        args = (c.get("install_args") or "/S").split()
        _log("静默安装，参数 " + " ".join(args))
        _set(message="正在静默安装，这一步可能要几分钟")
        proc = subprocess.Popen([path] + args, close_fds=True)
        deadline = _now() + int(c.get("install_timeout_s") or 1800)
        while proc.poll() is None and _now() < deadline:
            time.sleep(2)
        if proc.poll() is None:
            raise RuntimeError("安装超时，安装器还在跑（可以稍后手动完成）")
        det = detect()
        if det["installed"]:
            _set(stage="installed", exe=det["exe"], message="安装完成：" + det["exe"])
            _log("安装完成：" + det["exe"], "ok")
        else:
            _set(stage="not_installed", message="安装器退出但没找到游戏 exe，可能装到了别的盘，去设置里手填路径")
            _log("安装器退出但没检测到 exe", "warn")
    except Exception as e:
        _set(stage="error", message="安装失败：" + str(e))
        _log("安装失败：" + str(e), "error")
    finally:
        _JOB["thread"] = None
        _JOB["kind"] = ""


def install(url: str = "", local_path: str = "") -> dict:
    if _JOB["thread"] and _JOB["thread"].is_alive():
        return {"ok": False, "error": "已有任务在跑：" + _JOB["kind"]}
    target = local_path or url or (_cfg().get("installer_url") or "")
    if not target:
        return {"ok": False, "error": "还没填安装包地址：去「参数设置 → 游戏启动」填官方下载链接，或把安装包放进 data/download"}
    if not target.startswith("http") and not os.path.isfile(target):
        cands = glob.glob(os.path.join(DOWNLOAD_DIR, "*.exe"))
        if not cands:
            return {"ok": False, "error": "本地安装包不存在：" + target}
        target = sorted(cands, key=os.path.getmtime)[-1]
    t = threading.Thread(target=_install_worker, args=(target,), daemon=True)
    _JOB["thread"] = t
    _JOB["kind"] = "install"
    t.start()
    return {"ok": True, "message": "已开始安装，进度看这个页面的状态条"}


# ---------------- 启动与登录 ----------------
def launch() -> dict:
    c = _cfg()
    det = detect()
    exe = (c.get("launcher_path") or "").strip() or det.get("exe") or ""
    if not _exe_ok(exe):
        _set(stage="not_installed", message="没找到游戏可执行文件，先安装或在设置里填路径")
        return {"ok": False, "error": "没找到游戏可执行文件，先安装或在「参数设置 → 游戏启动」里填 exe 路径"}
    args = (c.get("launch_args") or "").split()
    try:
        proc = subprocess.Popen([exe] + args, close_fds=True)
    except Exception as e:
        _set(stage="error", message="启动失败：" + str(e))
        return {"ok": False, "error": "启动失败：" + str(e)}
    _set(stage="launching", exe=exe, pid=proc.pid, message="已拉起客户端，等窗口出现")
    _log("启动：" + exe, "ok")
    return {"ok": True, "pid": proc.pid, "exe": exe}


def wait_window(timeout: int = 45) -> dict:
    """等游戏窗口出现，出现就进入「等扫码」阶段。"""
    from . import vision
    deadline = _now() + max(5, timeout)
    while _now() < deadline:
        if vision.find_window():
            _set(stage="waiting_login", message="窗口已就绪，请在网页画面里用手机扫码")
            _log("游戏窗口就绪，等扫码登录", "ok")
            return {"ok": True, "found": True}
        time.sleep(2)
    _set(stage="launching", message="还没看到游戏窗口，确认是不是还停在启动器上")
    return {"ok": False, "found": False, "error": "没等到游戏窗口"}


def check_login() -> dict:
    """用配置的大厅模板判一下是否已经进大厅；没配模板就返回 unknown，不瞎猜。"""
    from . import vision
    c = _cfg()
    tpl = (c.get("hall_template") or "").strip()
    win = vision.find_window()
    if not win:
        return {"ok": False, "logged_in": None, "reason": "没有游戏窗口"}
    if not tpl:
        return {"ok": True, "logged_in": None, "reason": "没配大厅模板，用人工确认"}
    p = tpl if os.path.isabs(tpl) else paths.resource(tpl)
    if not os.path.isfile(p):
        return {"ok": True, "logged_in": None, "reason": "大厅模板文件不存在：" + tpl}
    try:
        hit = vision.find_template(vision.capture(win), p)
    except Exception as e:
        return {"ok": False, "logged_in": None, "reason": "模板匹配失败：" + str(e)}
    if hit:
        _set(stage="logged_in", message="识别到大厅，已登录")
        _log("模板命中大厅标志，判定已登录", "ok")
        return {"ok": True, "logged_in": True, "reason": "命中大厅模板"}
    return {"ok": True, "logged_in": False, "reason": "还没看到大厅"}


def confirm(by: str = "manual") -> dict:
    _set(stage="logged_in", message="已确认登录（" + by + "）")
    _log("确认已登录：" + by, "ok")
    return {"ok": True, "stage": "logged_in"}


def ensure_ready(auto_launch: bool = True, wait_s: int = 45) -> dict:
    """给业务流程用的前置检查：没装/没启动就按配置拉起来，但不替用户扫码。"""
    d = _load()
    if d.get("stage") == "logged_in":
        return {"ok": True, "stage": "logged_in"}
    det = detect()
    if not det["installed"]:
        return {"ok": False, "stage": "not_installed", "error": "游戏没装：先安装，或在设置里填 exe 路径"}
    from . import vision
    if not vision.find_window():
        if not auto_launch:
            return {"ok": False, "stage": "not_running", "error": "游戏没启动"}
        r = launch()
        if not r.get("ok"):
            return {"ok": False, "stage": "error", "error": r.get("error")}
        wait_window(wait_s)
    return {"ok": True, "stage": _load().get("stage")}


def reset() -> dict:
    _set(stage="unknown", message="已重置状态", logs=[])
    return {"ok": True}


def status() -> dict:
    d = _load()
    det = detect()
    c = _cfg()
    stage = d.get("stage") or "unknown"
    msg = d.get("message") or ""
    # 第一次打开页面时把 unknown 落成实际态，别让人对着「未知」发呆
    if stage == "unknown":
        if det["installed"]:
            stage, msg = "installed", "检测到客户端：%s" % det["exe"]
        else:
            stage, msg = "not_installed", "没检测到三角洲客户端：填安装包地址装，或把路径填好再来"
        _set(stage=stage, message=msg)
    return {
        "stage": stage,
        "message": msg,
        "exe": d.get("exe") or det.get("exe") or "",
        "pid": d.get("pid") or 0,
        "updated_at": d.get("updated_at") or 0,
        "installed": det["installed"],
        "detected_exe": det.get("exe") or "",
        "detect_source": det.get("source") or "",
        "installer_url": c.get("installer_url") or "",
        "install_args": c.get("install_args") or "/S",
        "busy": bool(_JOB["thread"] and _JOB["thread"].is_alive()),
        "busy_kind": _JOB["kind"],
        "logs": (d.get("logs") or [])[-20:],
    }
