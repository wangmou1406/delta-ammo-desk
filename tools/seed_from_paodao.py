# -*- coding: utf-8 -*-
"""从 paodao.org 公开行情页生成 data/bullets.json 种子。"""
import re, json, sys, os
sys.stdout.reconfigure(encoding="utf-8")

SRC = os.path.join("_ref", "web", "paodao_org_ammo.html")
html = open(SRC, encoding="utf-8", errors="ignore").read()
rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)

def txt(s):
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def num(s):
    s = (s or "").replace(",", "").replace("+", "").strip()
    m = re.match(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None

items, seen = [], set()
for r in rows:
    tds = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
    if len(tds) < 10:
        continue
    raw_name = tds[1]
    name = txt(raw_name)
    if not name or name in seen:
        continue
    seen.add(name)
    link = re.search(r'href="(/item/\d+)"', raw_name)
    grade = re.search(r'class="item g(\d+)"', raw_name)
    icon = re.search(r'ammo%2F([^.%]+)', raw_name) or re.search(r'ammo/([^."]+)\.png', raw_name)
    dot = re.search(r'aria-label="([^"]+)"', tds[0])
    safe = txt(tds[4]); spike = txt(tds[6])
    reach = re.search(r"(\d+)\s*天", safe)
    reach2 = re.search(r"(\d+)\s*天", spike)
    exp = re.findall(r"[\d,]+", txt(tds[9]))
    exp = [int(x.replace(",", "")) for x in exp]
    items.append({
        "name": name,
        "item_path": link.group(1) if link else None,
        "item_id": link.group(1).split("/")[-1] if link else None,
        "grade": int(grade.group(1)) if grade else None,
        "caliber": (icon.group(1) if icon else None),
        "price": num(txt(tds[2])),
        "chg30": num(txt(tds[3])),
        "safe_sell": num(safe),
        "safe_days": int(reach.group(1)) if reach else None,
        "above_pct": num(txt(tds[5])),
        "spike_sell": num(spike),
        "spike_days": int(reach2.group(1)) if reach2 else None,
        "profit_buy": num(txt(tds[7])),
        "worth_buy": num(txt(tds[8])),
        "exp_profit_min": exp[0] if len(exp) > 0 else None,
        "exp_profit_max": exp[1] if len(exp) > 1 else None,
        "distance": txt(tds[10]) if len(tds) > 10 else "",
        "signal": dot.group(1) if dot else None,
    })

items.sort(key=lambda x: (x.get("caliber") or "", -(x.get("price") or 0)))
os.makedirs("data", exist_ok=True)
json.dump(items, open("data/bullets.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("items:", len(items))
print("sample:", json.dumps(items[:3], ensure_ascii=False))
import collections
print("calibers:", dict(collections.Counter([i["caliber"] for i in items])))
print("grades:", dict(collections.Counter([i["grade"] for i in items])))
print("signals:", dict(collections.Counter([i["signal"] for i in items])))
