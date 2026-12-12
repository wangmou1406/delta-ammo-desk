# -*- coding: utf-8 -*-
"""游戏内操作流程。

每个动作都走同一条管道：过风控 → 找窗口 → 点锚点（拟人）→ 等界面 → 校验。
校验不过就当未知界面处理：立刻停机记录，不重试第三遍。
坐标全部来自 profiles/default.json 的锚点名，配合「标定」页生成，
所以换分辨率不用改代码。
"""
from __future__ import annotations

import re
import time

from . import config, db, guard as guard_mod, humanize, vision, wininput


class GuardStop(Exception):
    pass


class GameClient:
    def __init__(self) -> None:
        self.h = humanize.human()
        self.g = guard_mod.guard()
        self.prof = vision.load_profile()
        self.win: dict | None = None
        self.step_no = 0
        self._warned = set()
        self.be = None  # 输入后端：background 走 PostMessage，不动真实光标

    # ---------- 基础设施 ----------
    def _refresh_profile(self) -> None:
        self.prof = vision.load_profile()

    def _require_guard(self) -> None:
        ok, reason = self.g.check()
        if not ok:
            raise GuardStop(reason)
        if self.g.needs_break():
            secs = self.g.take_break()
            time.sleep(secs)

    def window(self) -> dict:
        if self.win is None:
            w = vision.find_window()
            if not w:
                raise GuardStop("找不到游戏窗口（标题：%s）" % config.get("game.window_title"))
            if abs(w["w"] / max(1, w["h"]) - 16 / 9) > 0.04:
                raise GuardStop(f"窗口比例 {w['w']}x{w['h']} 不是 16:9，坐标会错位")
            self.win = w
        if self._input_mode() != "background" and config.get("game.require_foreground", True):
            vision.activate(self.win["hwnd"])
            time.sleep(0.35)
        return self.win

    def _input_mode(self) -> str:
        m = str(config.get("game.input_mode", "background") or "background").strip().lower()
        return m if m in ("background", "foreground") else "background"

    def _backend(self, win: dict | None = None):
        """按设置里的输入方式取通道：background 不抢光标，foreground 才动真实鼠标。"""
        w = win or self.window()
        mode = self._input_mode()
        base = tuple(self.prof.get("resolution") or config.get("game.base_resolution", [1920, 1080]))
        if self.be is None or self.be.hwnd != w["hwnd"] or self.be.mode != mode:
            self.be = wininput.for_window(w, mode=mode, base=base, human=self.h)
        return self.be

    def _rectify(self) -> None:
        """卡住时的复位：后台只发 esc/空格，前台才动真实键鼠。"""
        try:
            be = self._backend()
            if be.mode == "background":
                be.key("esc")
                be.key("space")
            else:
                self.h.rectify()
        except Exception:
            pass

    def _click(self, anchor: str, label: str = "") -> None:
        self._require_guard()
        xy = vision.anchor_xy(self.prof, anchor)
        if xy is None:
            self.g.stop(f"缺少锚点 {anchor}（{label}）")
            raise vision.UnknownUI(f"缺少锚点 {anchor}，请到「标定」页采样")
        src = vision.anchor_source(self.prof, anchor)
        win = self.window()
        self._backend(win).click(xy[0], xy[1])
        self.g.note_action()
        self.step_no += 1
        if config.get("game.shot_steps", True):
            try:
                vision.save_shot(vision.capture(win), "s%02d-%s" % (self.step_no, anchor))
            except Exception:
                pass
        if src == "default" and anchor not in self._warned:
            self._warned.add(anchor)
            db.add_run("game", "warn", "锚点 %s 用的是通用布局默认值，点偏就到「界面标定」改它" % anchor,
                       {"anchor": anchor, "xy": list(xy)})

    def _type(self, text: str) -> None:
        self._require_guard()
        be = self._backend()
        if be.mode == "background":
            # 后台改不了真实修饰键状态，Ctrl+A 不可靠：先退格清空再逐字投递
            be.clear_and_type(text)
        else:
            self.h.press("ctrl+a")
            be.type_text(text)
        self.g.note_action()

    def _key(self, key: str) -> None:
        self._require_guard()
        be = self._backend()
        if "+" in str(key):
            be.hotkey(key)
        else:
            be.key(key)
        self.g.note_action()

    def _wait_ui(self, template: str | None, timeout: float = 6.0) -> bool:
        """等一个模板出现；没配模板就当放行（仍在标定阶段）。"""
        tpl = (self.prof.get("templates") or {}).get(template) if template else None
        if not tpl:
            time.sleep(0.6)
            return True
        path = tpl.get("path") if isinstance(tpl, dict) else tpl
        deadline = time.time() + timeout
        while time.time() < deadline:
            win = self.window()
            img = vision.capture(win)
            if vision.find_template(img, path, float(tpl.get("threshold", 0.85) if isinstance(tpl, dict) else 0.85)):
                return True
            time.sleep(0.4)
        return False

    def _step(self, label: str, fn, retries: int | None = None) -> None:
        attempts = retries if retries is not None else int(config.get("risk.max_retry_on_fail", 2))
        last = None
        for i in range(attempts + 1):
            try:
                fn()
                return
            except (GuardStop, vision.UnknownUI):
                raise
            except Exception as e:
                last = e
                self._rectify()
                time.sleep(1.2 + i)
        # 后台投递对「靠窗口消息处理输入」的游戏有效，但只认真实鼠标的游戏会完全不响应，
        # 失败时把这条排查线索直接写进报错，省得用户对着停机状态猜。
        hint = ""
        if self._input_mode() == "background":
            hint = "；游戏完全没反应的话，多半是不吃后台消息，去 参数设置 → 输入方式 切「前台拟人」再试"
        self.g.stop(f"步骤失败：{label} → {last}{hint}")
        raise vision.UnknownUI(f"{label} 连续失败：{last}{hint}")

    # ---------- 交易行 ----------
    def open_market(self) -> None:
        self._refresh_profile()
        self._step("打开交易行", lambda: (
            self._click("nav_market", "交易行"),
            self.h.think_pause(),
            self._wait_ui("market_ready"),
        ))

    def search(self, name: str) -> None:
        self._step(f"搜索 {name}", lambda: (
            self._click("search_box", "搜索框"),
            self.h.sleep(0.3, 0.2),
            self._key("ctrl+a"),
            self._type(name),
            self._key("enter"),
            self.h.reading_pause(2),
        ))

    def pick_first(self) -> None:
        self._step("选中首个结果", lambda: (
            self._click("first_result", "第一条结果"),
            self.h.reading_pause(3),
            self._wait_ui("item_detail"),
        ))

    def buy(self, name: str, qty: int, price: float) -> dict:
        """买入流程：搜 → 选 → 填数量 → 提交 → 确认。"""
        try:
            self.window()
            self.open_market()
            self.search(name)
            self.pick_first()
            self._step("填写购买数量", lambda: (
                self._click("qty_input", "数量框"),
                self._key("ctrl+a"),
                self._type(str(int(qty))),
            ))
            self._step("填写出价", lambda: (
                self._click("price_input", "价格框"),
                self._key("ctrl+a"),
                self._type(str(int(price))),
            ))
            self.h.reading_pause(2)
            self._click("btn_buy", "买入按钮")
            self.h.sleep(0.8, 0.4)
            self._click("btn_confirm", "确认买入")
            self.h.sleep(1.4, 0.6)
            ok = self._wait_ui("buy_done", 8.0)
            self._key("esc")
            return {"ok": True, "filled_price": price, "verified": ok, "broker": "game"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def sell(self, name: str, qty: int, price: float) -> dict:
        try:
            self.window()
            self.open_market()
            self.search(name)
            self.pick_first()
            self._click("tab_sell", "卖出页签")
            self.h.reading_pause(2)
            self._step("填写卖出数量", lambda: (
                self._click("qty_input", "数量框"),
                self._key("ctrl+a"),
                self._type(str(int(qty))),
            ))
            self._step("填写卖价", lambda: (
                self._click("price_input", "价格框"),
                self._key("ctrl+a"),
                self._type(str(int(price))),
            ))
            self._click("btn_sell", "上架按钮")
            self.h.sleep(0.9, 0.5)
            self._click("btn_confirm", "确认上架")
            self.h.sleep(1.4, 0.6)
            ok = self._wait_ui("sell_done", 8.0)
            self._key("esc")
            return {"ok": True, "filled_price": price, "verified": ok, "broker": "game"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ---------- 特勤处 ----------
    def _has_anchor(self, name: str) -> bool:
        return vision.anchor_xy(self.prof, name) is not None

    def _scan_craft_alert(self) -> str | None:
        """满仓 / 安全验证：命中任意一条就停手，绝不硬点。

        识别区域缺了、OCR 没装、读不到文字，一律当「没命中」继续走流程 ——
        宁可少拦一次，也不要因为 OCR 环境缺失把正常制造堵死。
        """
        win = self.window()
        rules = (
            ("craft_full", r"仓库空间不足|空间不足|仓库已满|容量不足|空间不够|无法领取", "仓库满了"),
            ("craft_security", r"G\.?T\.?I\.?|SECURITY|安全验证|请回到游戏内再次尝试", "弹了安全验证"),
        )
        for region, pat, msg in rules:
            try:
                text = vision.read_text(vision.region_of(self.prof, region, win))
            except Exception:
                continue
            if text and re.search(pat, text, re.I):
                return msg
        return None

    def craft(self, recipe: dict) -> dict:
        """照 MaaDeltaForce 的制造节奏：选台 → 选品 → 数量 → 一键补齐 → 开工。"""
        try:
            self.window()
            self._refresh_profile()
            dept = (recipe or {}).get("dept") or "tech"
            self._step("打开特勤处", lambda: (
                self._click("nav_craft", "特勤处"),
                self.h.think_pause(),
                self._wait_ui("craft_ready"),
            ))
            pick = f"craft_dept_{dept}"
            self._step(f"切到{recipe.get('dept_name') or dept}", lambda: (
                self._click(pick if self._has_anchor(pick) else (recipe.get("anchor") or "craft_first_slot"),
                            recipe.get("dept_name") or "制造台"),
                self.h.reading_pause(3),
            ))
            self._step(f"选择配方 {recipe.get('name')}", lambda: (
                self._click(recipe.get("anchor") or "craft_first_slot", "配方位"),
                self.h.reading_pause(3),
            ))
            self._step("设置制造数量", lambda: (
                self._click("craft_qty_plus", "加号"),
            ))
            self.h.sleep(0.6, 0.3)

            # 一键补齐：缺材料时游戏会自动买齐，买不到的行会自己跳过
            if config.get("craft.auto_fill", True) and self._has_anchor("btn_fill"):
                try:
                    self._click("btn_fill", "一键补齐")
                    self.h.sleep(1.0, 0.4)
                    if self._has_anchor("btn_confirm"):
                        self._click("btn_confirm", "确定")
                        self.h.sleep(0.8, 0.3)
                except GuardStop:
                    raise
                except Exception:
                    pass  # 补齐失败不影响直接开造，交给下面的告警检测兜底

            alert = self._scan_craft_alert()
            if alert:
                self.g.stop(f"{alert}，已停手（不动仓库、不硬点）")
                raise GuardStop(f"{alert}，已停手")

            self._click("btn_start_craft", "开始制造")
            self.h.sleep(1.2, 0.5)
            ok = self._wait_ui("craft_done", 8.0)
            self._key("esc")
            return {"ok": True, "verified": ok, "broker": "game", "dept": dept}
        except GuardStop:
            raise
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ---------- 每日 ----------
    def claim_daily(self) -> dict:
        try:
            self.window()
            self._refresh_profile()
            self._step("打开邮件/奖励", lambda: (
                self._click("nav_mail", "邮件"),
                self.h.think_pause(),
                self._wait_ui("mail_ready"),
            ))
            self._click("btn_claim_all", "一键领取")
            self.h.sleep(1.0, 0.5)
            self._click("btn_confirm", "确认")
            self.h.sleep(1.0, 0.5)
            self._key("esc")
            return {"ok": True, "broker": "game"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}


_client: GameClient | None = None


def client() -> GameClient:
    global _client
    if _client is None:
        _client = GameClient()
    return _client
