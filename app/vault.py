"""本地凭据保险箱：Windows DPAPI 加密，绑定当前登录用户。

为什么用 DPAPI 而不是自己写 AES：
- 密钥由系统托管并绑定当前 Windows 账户，拷走 data/vault.bin 到别的机器解不开。
- 不需要在配置里放主密码，用户不用记第二套密码。
- 全程只在内存里出现明文，落盘的是密文。

接口语义：
- put(key, value) 写入或覆盖；value 允许空字符串。
- get(key) 取明文，取不到返回 None。
- masked() 给界面用，只露前后各两个字符。
- drop(key) 删除。
"""
import base64
import json
import os
import threading

try:
    import win32crypt  # pywin32
except Exception:  # pragma: no cover - 非 Windows 或未装 pywin32
    win32crypt = None

from . import config, paths

VAULT_PATH = os.path.join(config.DATA_DIR, "vault.bin")
_LOCK = threading.RLock()
_ENTROPY = b"delta-ammo-desk-vault-v1"


def _load() -> dict:
    if not os.path.exists(VAULT_PATH):
        return {}
    try:
        with open(VAULT_PATH, "rb") as f:
            blob = f.read()
        if not blob:
            return {}
        raw = _decrypt(blob)
        return json.loads(raw.decode("utf-8")) or {}
    except Exception:
        return {}


def _save(data: dict) -> None:
    os.makedirs(os.path.dirname(VAULT_PATH), exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    tmp = VAULT_PATH + ".tmp"
    with open(tmp, "wb") as f:
        f.write(_encrypt(raw))
    os.replace(tmp, VAULT_PATH)


def _encrypt(raw: bytes) -> bytes:
    if win32crypt is None:
        # 没有 DPAPI 时退化为明文 base64，并在 status 里如实标注，不假装安全
        return b"plain:" + base64.b64encode(raw)
    blob = win32crypt.CryptProtectData(raw, "delta-ammo-desk", _ENTROPY, None, None, 0)
    return b"dpapi:" + base64.b64encode(blob)


def _decrypt(blob: bytes) -> bytes:
    if blob.startswith(b"plain:"):
        return base64.b64decode(blob[6:])
    if win32crypt is None:
        raise RuntimeError("这台机器没有 DPAPI，无法解开保险箱")
    return win32crypt.CryptUnprotectData(base64.b64decode(blob[6:]), _ENTROPY, None, None, 0)[1]


def backend() -> str:
    return "dpapi" if win32crypt is not None else "plain"


def put(key: str, value: str) -> dict:
    key = (key or "").strip()
    if not key:
        return {"ok": False, "error": "键名不能为空"}
    with _LOCK:
        data = _load()
        data[key] = str(value or "")
        _save(data)
    return {"ok": True, "key": key}


def get(key: str):
    with _LOCK:
        return _load().get(key)


def drop(key: str) -> dict:
    with _LOCK:
        data = _load()
        if key in data:
            data.pop(key, None)
            _save(data)
            return {"ok": True}
    return {"ok": False, "error": "没有这个键"}


def masked() -> list:
    with _LOCK:
        data = _load()
    out = []
    for k, v in sorted(data.items()):
        s = str(v or "")
        if len(s) <= 4:
            shown = "*" * len(s)
        else:
            shown = s[:2] + "*" * max(2, len(s) - 4) + s[-2:]
        out.append({"key": k, "masked": shown, "len": len(s)})
    return out
