/* 跨机部署（Docker 前端 + 另一台机器的后端）的连接层。
 *
 * 后端地址与 API Key 存在 localStorage，第一次打开若没有就弹连接卡；
 * 之后 app.js 的 api() 会给每个请求加 X-API-Key，图片/MJPEG 流用 ?key=。
 * 单机模式（后端自己托管页面）不会加载 config.js，remote=false，这里什么都不做。
 */
(function () {
  "use strict";
  var CFG = window.__DA_CONFIG__ || {};
  var REMOTE = String(CFG.mode || "").toLowerCase() === "remote";
  var K_URL = "da_backend_url";
  var K_KEY = "da_api_key";
  var mem = {};

  function get(k) {
    try { var v = localStorage.getItem(k); return v == null ? (mem[k] || "") : v; }
    catch (e) { return mem[k] || ""; }
  }
  function put(k, v) {
    mem[k] = v;
    try { localStorage.setItem(k, v); } catch (e) {}
  }
  function del(k) {
    mem[k] = "";
    try { localStorage.removeItem(k); } catch (e) {}
  }
  function normBase(s) {
    s = String(s || "").trim().replace(/\/+$/, "");
    if (!s) return "";
    if (!/^https?:\/\//i.test(s)) s = "http://" + s;
    return s;
  }

  var DA = {
    remote: REMOTE,
    cfg: function () {
      return {
        base: normBase(get(K_URL) || CFG.backend),
        key: String(get(K_KEY) || CFG.api_key || "").trim()
      };
    },
    apiUrl: function (path) {
      var base = DA.cfg().base;
      if (!base || /^https?:\/\//i.test(path)) return path;
      return base + (path.charAt(0) === "/" ? path : "/" + path);
    },
    withKey: function (url) {
      var key = DA.cfg().key;
      if (!key) return url;
      return url + (url.indexOf("?") >= 0 ? "&" : "?") + "key=" + encodeURIComponent(key);
    },
    res: function (path) { return DA.withKey(DA.apiUrl(path)); },
    reset: function () { del(K_URL); del(K_KEY); },
    showConnect: showConnect
  };
  window.DA = DA;

  var ui = null;

  var INPUT_STYLE = "width:100%;box-sizing:border-box;padding:10px 12px;border-radius:10px;" +
    "border:1px solid #2b3646;background:#0e141b;color:#e8eef6;font:13px/1.4 ui-monospace,Consolas,monospace;outline:none";

  function build() {
    if (ui) return ui;
    var mask = document.createElement("div");
    mask.id = "daConnectMask";
    mask.setAttribute("style", "position:fixed;inset:0;z-index:99998;background:rgba(6,9,13,.9);" +
      "display:flex;align-items:center;justify-content:center;padding:16px");
    var card = document.createElement("form");
    card.setAttribute("style", "width:min(440px,94vw);background:#141b24;border:1px solid #2b3646;" +
      "border-radius:16px;padding:22px;color:#e8eef6;box-shadow:0 24px 70px rgba(0,0,0,.55);" +
      "font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif");
    card.innerHTML =
      '<div style="display:flex;align-items:center;gap:10px">' +
      '<div style="width:34px;height:34px;border-radius:10px;background:#1f6feb;color:#fff;display:flex;' +
      'align-items:center;justify-content:center;font-weight:700">Δ</div>' +
      '<div><b style="font-size:16px">连接后端</b><div style="color:#8b9bb0;font-size:12px">' +
      '前端在 Docker，后端跑在开游戏的那台机器上</div></div></div>' +
      '<label style="display:block;margin:16px 0 6px;color:#9fb0c4;font-size:12px">后端地址</label>' +
      '<input id="daBase" placeholder="http://192.168.1.20:8765" autocomplete="off" spellcheck="false" style="' + INPUT_STYLE + '">' +
      '<label style="display:block;margin:14px 0 6px;color:#9fb0c4;font-size:12px">API Key</label>' +
      '<input id="daKey" placeholder="dad_..." autocomplete="off" spellcheck="false" style="' + INPUT_STYLE + '">' +
      '<div id="daErr" style="min-height:18px;margin-top:10px;color:#ff8b8b;font-size:12px"></div>' +
      '<button id="daGo" type="submit" style="width:100%;padding:11px;border:0;border-radius:10px;' +
      'background:#1f6feb;color:#fff;font:600 14px system-ui;cursor:pointer">连接</button>' +
      '<div style="margin-top:12px;color:#7d8da2;font-size:12px;line-height:1.6">' +
      '后端机器上：开始菜单 → Delta Ammo Desk → 显示 API Key。<br>' +
      '两台机器要在同一网段，后端端口默认 8765，防火墙需放行。</div>';
    var inputBase = card.querySelector("#daBase");
    var inputKey = card.querySelector("#daKey");
    var err = card.querySelector("#daErr");
    var btn = card.querySelector("#daGo");
    var cur = DA.cfg();
    inputBase.value = cur.base || "";
    inputKey.value = cur.key || "";
    card.onsubmit = function (ev) {
      ev.preventDefault();
      var addr = normBase(inputBase.value);
      var key = inputKey.value.trim();
      err.textContent = "";
      if (!addr) { err.textContent = "先填后端地址"; return; }
      if (!key) { err.textContent = "先填 API Key"; return; }
      btn.disabled = true;
      btn.textContent = "连接中…";
      var ctl = ("AbortController" in window) ? new AbortController() : null;
      var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 8000);
      fetch(addr + "/api/health", { headers: { "X-API-Key": key }, cache: "no-store",
        signal: ctl ? ctl.signal : undefined })
        .then(function (r) {
          clearTimeout(timer);
          if (r.status === 401) { var e1 = new Error("KEY"); throw e1; }
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.json();
        })
        .then(function (j) {
          if (!j || j.ok !== true) throw new Error("SHAPE");
          put(K_URL, addr);
          put(K_KEY, key);
          location.reload();
        })
        .catch(function (e) {
          btn.disabled = false;
          btn.textContent = "连接";
          var msg = e && e.message;
          if (msg === "KEY") err.textContent = "API Key 不对：用后端「显示 API Key」里那个";
          else if (e && e.name === "AbortError") err.textContent = "连接超时：确认两台机器同网段、防火墙放行端口";
          else if (msg === "SHAPE") err.textContent = "这个地址不是本工具后端（/api/health 返回不对）";
          else if (msg && /^HTTP /.test(msg)) err.textContent = "后端有响应但状态异常：" + msg;
          else err.textContent = "连不上：检查地址/端口/防火墙，以及后端服务是否在运行";
        });
    };
    mask.appendChild(card);
    document.body.appendChild(mask);
    ui = { mask: mask, err: err, base: inputBase, key: inputKey };
    return ui;
  }

  function showConnect(msg) {
    var u = build();
    u.mask.style.display = "flex";
    if (msg) u.err.textContent = msg;
    try { u.base.focus(); } catch (e) {}
  }

  function addSettingsButton() {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = "连接设置";
    b.setAttribute("style", "position:fixed;left:14px;bottom:14px;z-index:9999;padding:8px 12px;" +
      "border-radius:10px;border:1px solid #2b3646;background:#141b24;color:#c7d3e2;" +
      "font:12px system-ui;cursor:pointer;opacity:.85");
    b.onclick = function () { showConnect(); };
    document.body.appendChild(b);
  }

  function boot() {
    if (!REMOTE || document.getElementById("daConnectMask")) return;
    addSettingsButton();
    var c = DA.cfg();
    if (!c.base || !c.key) showConnect();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
