/* 远程画面：把游戏窗口的实时画面拉进网页，鼠标键盘直接回传（后台消息，不动你本机鼠标）。 */
(function () {
  var S = { timer: null, fps: 3, w: 0, h: 0, win: null, busy: false, frames: 0, lastT: 0, stopped: true,
    canvas: null, onStat: null, boot: null, bootTimer: null };

  function api(p, o) { return window.DA.api(p, o); }
  function esc(s) { return window.DA.esc(s); }
  function toast(m, k) { return window.DA.toast(m, k); }

  function bar() {
    var w = S.win;
    var st = w && w.found
      ? '<span class="dot ok"></span>已连接 · ' + esc(w.title || '游戏窗口') + ' · ' + w.w + '×' + w.h
      : '<span class="dot bad"></span>没有找到游戏窗口，先把游戏打开（无边框窗口模式）';
    return '<div class="rm-bar">' + st +
      '<span class="sp"></span>' +
      '<label class="rm-fps">帧率 <select class="input sm" id="rmFps">' +
      [3, 5, 8, 12, 16, 20].map(function (f) { return '<option value="' + f + '"' + (f === S.fps ? ' selected' : '') + '>' + f + ' fps</option>'; }).join('') +
      '</select></label>' +
      '<button class="btn ' + (S.stopped ? 'primary' : 'danger') + ' sm" id="rmToggle">' + (S.stopped ? '开始画面' : '停止画面') + '</button>' +
      '</div>';
  }

  /* ---- 游戏启动与扫码登录 ---- */
  var STAGE_TXT = {
    unknown: ['未知', 'hold'], not_installed: ['未安装', 'sell'], installing: ['安装中', 'hold'],
    installed: ['已安装', 'buy'], launching: ['启动中', 'hold'], waiting_login: ['等扫码', 'hold'],
    logged_in: ['已登录', 'buy'], error: ['出错', 'sell']
  };

  function bootInner() {
    var b = S.boot || {};
    var st = STAGE_TXT[b.stage] || STAGE_TXT.unknown;
    var busy = !!b.busy;
    var head = '<h2>游戏启动<span class="badge b-' + st[1] + '" style="margin-left:8px">' + st[0] + '</span></h2>';
    var line = '<div class="muted" style="margin:2px 0 10px">' + esc(b.message || '还没有开始') + '</div>';
    var exe = b.detected_exe
      ? '<div class="muted" style="margin-bottom:10px">检测到客户端：' + esc(b.detected_exe) + (b.detect_source ? '（' + esc(b.detect_source) + '）' : '') + '</div>'
      : '<div class="muted" style="margin-bottom:10px">没检测到客户端' + (b.installer_url ? '' : '，安装包地址还没填 → 去「参数设置 → 游戏启动」') + '</div>';
    var btns = [];
    if (!b.installed) {
      btns.push('<button class="btn primary sm" id="bootOneClick"' + (busy ? ' disabled' : '') + '>一键装好并启动</button>');
      btns.push('<button class="btn sm" id="bootInstall"' + (busy ? ' disabled' : '') + '>只下载并安装</button>');
    }
    btns.push('<button class="btn ' + (b.installed ? 'primary' : '') + ' sm" id="bootLaunch"' + (!b.installed || busy ? ' disabled' : '') + '>启动游戏</button>');
    btns.push('<button class="btn sm" id="bootConfirm"' + (b.stage === 'logged_in' ? ' disabled' : '') + '>我已扫码登录</button>');
    btns.push('<button class="btn sm" id="bootReset">重置状态</button>');
    btns.push('<button class="btn sm" id="bootRefresh">刷新</button>');
    var logs = (b.logs || []).slice(-6).map(function (l) {
      var t = new Date((l.ts || 0) * 1000);
      var hm = ('0' + t.getHours()).slice(-2) + ':' + ('0' + t.getMinutes()).slice(-2);
      return '<div class="log-row"><span class="muted">' + hm + '</span> ' + esc(l.msg || '') + '</div>';
    }).join('');
    return head + line + exe +
      '<div class="row" style="gap:8px;flex-wrap:wrap">' + btns.join('') + '</div>' +
      (logs ? '<div class="reasons" style="margin-top:10px">' + logs + '</div>' : '') +
      '<div class="muted" style="margin-top:8px">扫码永远不会被工具代做：二维码在下面那张画面里，手机扫完点「我已扫码登录」，后面的倒卖与制造才会动游戏。</div>';
  }

  function paintBoot() {
    var el = document.querySelector('#bootCard');
    if (el) el.innerHTML = bootInner();
    bindBoot();
  }

  async function refreshBoot() {
    if (!document.querySelector('#bootCard')) return;
    try { S.boot = await api('/api/boot/status'); } catch (e) { return; }
    paintBoot();
  }

  function bindBoot() {
    var v = document.querySelector('#v-remote');
    if (!v) return;
    var a = v.querySelector('#bootRefresh');
    if (a) a.onclick = refreshBoot;
    var b = v.querySelector('#bootLaunch');
    if (b) b.onclick = async function () {
      b.disabled = true; b.textContent = '启动中…';
      try {
        var r = await api('/api/boot/launch', { method: 'POST', body: '{}' });
        toast(r && r.ok ? '客户端已拉起，等窗口出现' : (r && r.error) || '启动失败', r && r.ok ? 'ok' : 'err');
      } catch (e) { toast('启动失败：' + e.message, 'err'); }
      refreshBoot();
    };
    var oc = v.querySelector('#bootOneClick');
    if (oc) oc.onclick = async function () {
      if (!confirm('会依次：下载安装包 → 静默安装 → 启动客户端 → 等窗口出现，可能要几分钟。开始？')) return;
      oc.disabled = true; oc.textContent = '一键执行中…';
      try {
        var r = await api('/api/boot/oneclick', { method: 'POST', body: '{}' });
        if (r && r.ok) {
          var steps = (r.steps || []).join(' → ');
          toast('已执行：' + (steps || '装好并启动') + '；窗口起来后扫码登录', 'ok');
        } else {
          toast((r && (r.error || (r.status && r.status.message))) || '一键执行没成功', 'err');
        }
      } catch (e) { toast('一键执行失败：' + e.message, 'err'); }
      refreshBoot();
    };
    var c = v.querySelector('#bootInstall');
    if (c) c.onclick = async function () {
      if (!confirm('会下载安装包并静默安装，可能要几分钟，确定开始？')) return;
      c.disabled = true; c.textContent = '准备下载…';
      try {
        var r = await api('/api/boot/install', { method: 'POST', body: '{}' });
        toast(r && r.ok ? '已开始安装，进度看这行字' : (r && r.error) || '安装没起来', r && r.ok ? 'ok' : 'err');
      } catch (e) { toast('安装失败：' + e.message, 'err'); }
      refreshBoot();
    };
    var d = v.querySelector('#bootConfirm');
    if (d) d.onclick = async function () {
      try {
        await api('/api/boot/confirm', { method: 'POST', body: JSON.stringify({ by: '手工确认' }) });
        toast('已记下：登录完成', 'ok');
      } catch (e) { toast('确认失败：' + e.message, 'err'); }
      refreshBoot();
    };
    var e2 = v.querySelector('#bootReset');
    if (e2) e2.onclick = async function () {
      await api('/api/boot/reset', { method: 'POST', body: '{}' });
      refreshBoot();
    };
  }

  function startBootPoll() {
    if (S.bootTimer) clearInterval(S.bootTimer);
    S.bootTimer = setInterval(function () {
      if (!document.querySelector('#bootCard')) { clearInterval(S.bootTimer); S.bootTimer = null; return; }
      if (S.boot && S.boot.busy) refreshBoot();
    }, 2500);
  }

  async function render() {
    window.DA.setPageMeta('remote');
    var v = document.querySelector('#v-remote');
    try { S.win = await api('/api/remote/window'); } catch (e) { S.win = { found: false }; }
    try { S.boot = await api('/api/boot/status'); } catch (e) { S.boot = null; }
    v.innerHTML = '<div class="studio">' +
      '<div class="card" id="bootCard">' + bootInner() + '</div>' +
      '<div class="card"><h2>远程画面</h2>' + bar() +
      '<div class="rm-stage" id="rmStage">' +
      '<img id="rmStream" class="rm-img" tabindex="0" alt="游戏画面">' +
      '<canvas id="rmCanvas" width="1280" height="720" tabindex="0" style="display:none"></canvas>' +
      '<div class="rm-hint" id="rmHint">点「开始画面」拉取游戏窗口画面。点画面 = 游戏内点击（后台消息投递，你的鼠标不会被抢走）；点画面后可直接敲键盘。</div>' +
      '</div>' +
      '<div class="rm-foot"><span class="muted" id="rmStat">—</span>' +
      '<span class="sp"></span>' +
      '<span class="muted">画面只在本机回环传输，不经过任何服务器</span></div>' +
      '</div>' +
      '<div class="card"><h2>说明</h2><div class="reasons">' +
      '<div>· 画面来源是窗口截图（PrintWindow/BitBlt），游戏开无边框窗口、别最小化。</div>' +
      '<div>· 点击与按键走 PostMessage 投递到游戏窗口，不需要游戏在前台，也不影响你同时用电脑。</div>' +
      '<div>· 缩放：网页坐标会按画面尺寸换算回 1920×1080 的标定点，再按窗口实际客户区缩放。</div>' +
      '</div></div>' +
      '</div>';
    bind(v);
    bindBoot();
    startBootPoll();
    if (!S.stopped) start();
  }

  function bind(v) {
    v.querySelector('#rmToggle').onclick = function () {
      if (S.stopped) start(); else stop();
      v.querySelector('.card .rm-bar').outerHTML = bar();
      v.querySelector('#rmToggle').onclick = arguments.callee;
      rebind(v);
    };
    var sel = v.querySelector('#rmFps');
    if (sel) sel.onchange = function () { S.fps = parseInt(sel.value, 10) || 3; if (!S.stopped) { stop(true); start(); } };
    bindStage(v);
    rebind(v);
  }

  function rebind(v) {
    var b = v.querySelector('#rmToggle');
    if (b) b.onclick = function () {
      if (S.stopped) start(); else stop();
      var barEl = v.querySelector('.rm-bar');
      if (barEl) barEl.outerHTML = bar();
      rebind(v);
    };
  }

  function bindStage(v) {
    var c = v.querySelector('#rmStream') || v.querySelector('#rmCanvas');
    if (!c) return;
    c.onmousedown = function (e) {
      c.focus();
      var p = toFrame(c, e);
      send({ kind: 'click', x: p.x, y: p.y, frameW: S.w, frameH: S.h, button: e.button === 2 ? 'right' : 'left' });
      e.preventDefault();
    };
    c.oncontextmenu = function (e) { e.preventDefault(); };
    c.onwheel = function (e) {
      var p = toFrame(c, e);
      send({ kind: 'wheel', x: p.x, y: p.y, frameW: S.w, frameH: S.h, amount: e.deltaY > 0 ? -3 : 3 });
      e.preventDefault();
    };
    c.onkeydown = function (e) {
      var k = keyName(e);
      if (!k) return;
      if (e.ctrlKey && (k === 'v')) return;
      send({ kind: 'key', key: k });
      e.preventDefault();
    };
  }

  function keyName(e) {
    var m = { Enter: 'enter', Escape: 'esc', ' ': 'space', Tab: 'tab', Backspace: 'backspace', Delete: 'delete',
      ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right' };
    if (m[e.key]) return m[e.key];
    if (/^[a-zA-Z]$/.test(e.key)) return e.key.toLowerCase();
    if (/^[0-9]$/.test(e.key)) return e.key;
    return '';
  }

  function toFrame(c, e) {
    var r = c.getBoundingClientRect();
    /* img 用自然尺寸（就是收到的帧尺寸），canvas 用 backing store 尺寸 */
    var w = c.naturalWidth || S.w || c.width || 1280;
    var h = c.naturalHeight || S.h || c.height || 720;
    var x = (e.clientX - r.left) * (w / Math.max(1, r.width));
    var y = (e.clientY - r.top) * (h / Math.max(1, r.height));
    return { x: Math.round(x), y: Math.round(y) };
  }

  async function send(payload) {
    try {
      var r = await api('/api/remote/input', { method: 'POST', body: JSON.stringify(payload) });
      if (r && r.ok === false) toast(r.error || '发送失败', 'err');
    } catch (e) { toast('发送失败：' + e.message, 'err'); }
  }

  function start() {
    if (!S.win || !S.win.found) { toast('没有找到游戏窗口，先把游戏打开', 'err'); return; }
    S.onStat = null;
    S.stopped = false;
    S.win = Object.assign({}, S.win, { w: S.win.w, h: S.win.h });
    var hint = document.querySelector('#rmHint');
    if (hint) hint.style.display = 'none';
    /* 单连接 MJPEG：浏览器一次请求把整条流吃下来，不再每帧发一个 GET */
    var im = document.querySelector('#rmStream');
    if (im) {
      im.onload = function () {
        S.w = im.naturalWidth || S.w;
        S.h = im.naturalHeight || S.h;
        var st = document.querySelector('#rmStat');
        if (st) st.textContent = '实时流 ' + S.w + '×' + S.h + ' · 目标 ' + S.fps + ' 帧/秒';
      };
      im.onerror = function () {
        var st = document.querySelector('#rmStat');
        if (st) st.textContent = '画面断了：确认游戏开着（无边框窗口模式），点停止再开始可重连';
      };
      im.src = (window.DA && window.DA.res) ? window.DA.res('/api/remote/stream?w=1280&q=68&fps=' + S.fps)
        : '/api/remote/stream?w=1280&q=68&fps=' + S.fps;
    }
    var b = document.querySelector('#rmToggle');
    if (b) { b.textContent = '停止画面'; b.className = 'btn danger sm'; }
  }

  function stop(quiet) {
    S.stopped = true;
    if (S.timer) { clearInterval(S.timer); S.timer = null; }
    var im = document.querySelector('#rmStream');
    if (im) { im.onload = null; im.onerror = null; im.removeAttribute('src'); }
    var b = document.querySelector('#rmToggle');
    if (b) { b.textContent = '开始画面'; b.className = 'btn primary sm'; }
    if (!quiet) {
      var hint = document.querySelector('#rmHint');
      if (hint) { hint.style.display = ''; hint.textContent = '已停止实时流。'; }
    }
  }

  var img = null, back = null;
  function pull() {
    if (S.busy || S.stopped) return;
    S.busy = true;
    var c = S.canvas || document.querySelector('#rmCanvas');
    if (!c) { S.busy = false; return; }
    if (!img) { img = new Image(); }
    img.onload = function () {
      S.w = img.naturalWidth; S.h = img.naturalHeight;
      if (c.width !== S.w) c.width = S.w;
      if (c.height !== S.h) c.height = S.h;
      /* 双缓冲：先整帧画到离屏 canvas，解码完整再一次性贴到主画布，避免半帧闪 */
      if (!back) back = document.createElement('canvas');
      if (back.width !== S.w) back.width = S.w;
      if (back.height !== S.h) back.height = S.h;
      var bg = back.getContext('2d');
      bg.drawImage(img, 0, 0, S.w, S.h);
      var g = c.getContext('2d');
      g.drawImage(back, 0, 0);
      S.frames++;
      if (S.onStat) { try { S.onStat({ found: true, w: S.w, h: S.h }); } catch (e) {} }
      var now = Date.now();
      if (now - S.lastT > 1000) {
        var st = document.querySelector('#rmStat');
        if (st) st.textContent = '画面 ' + S.w + '×' + S.h + ' · ' + S.frames + ' 帧/秒 · 已传 ' +
          (S.frames > 0 ? S.frames : 0) + ' 帧';
        S.frames = 0; S.lastT = now;
      }
      S.busy = false;
    };
    img.onerror = function () { S.busy = false; };
    img.src = (window.DA && window.DA.res) ? window.DA.res('/api/remote/frame?w=1280&q=62&t=' + Date.now())
      : '/api/remote/frame?w=1280&q=62&t=' + Date.now();
    setTimeout(function () { S.busy = false; }, 1200);
  }

  /* 供其它页面（录制页）把画面挂到任意 canvas 上 */
  async function attach(canvas, o) {
    o = o || {};
    S.canvas = canvas;
    S.fps = o.fps || 3;
    S.onStat = o.onStat || null;
    try { S.win = await api('/api/remote/window'); } catch (e) { S.win = { found: false }; }
    if (!S.win || !S.win.found) {
      if (S.onStat) { try { S.onStat({ found: false }); } catch (e) {} }
      return false;
    }
    S.stopped = false;
    pull();
    if (S.timer) clearInterval(S.timer);
    S.timer = setInterval(pull, Math.round(1000 / S.fps));
    return true;
  }

  function detach() {
    S.stopped = true;
    if (S.timer) { clearInterval(S.timer); S.timer = null; }
    S.canvas = null;
    S.onStat = null;
  }

  window.Remote = { render: render, state: S, attach: attach, detach: detach };
})();
