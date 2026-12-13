'use strict';
/* 倒子弹助手 · 前端。纯原生 JS，所有数据走 /api，页面不含业务逻辑。 */

var S = {
  board: [], summary: {}, sort: 'score', only: '', q: '',
  itemId: null, detail: null, account: null, craft: null,
  tasks: null, settings: null, guard: null, logs: [], health: null,
  calib: { profile: null, shot: null, size: null }, chart: null,
  cfg: null,    /* /api/settings 返回的 config，界面上限都从这里读 */
  watchSet: null,  /* 自动倒子弹名单：{item_id:true}，跨页共用一份 */
  perf: false      /* 性能模式：关掉液态玻璃折射与过渡动画 */
};

function $(s) { return document.querySelector(s); }

/* -------- 界面上限：全部读 data/config 的 ui 段，改完刷新即生效 -------- */
function uiCfg(k, dv) {
  var u = (S.cfg && S.cfg.ui) || {};
  var v = u[k];
  return (v === undefined || v === null) ? dv : v;
}
function uiInt(k, dv) {
  var n = parseInt(uiCfg(k, dv), 10);
  return isNaN(n) ? dv : n;
}
function cmpMax() { return Math.max(2, Math.min(24, uiInt('cmp_max', 6))); }
function klineDays() {
  var a = uiCfg('kline_days', [7, 30, 45, 90]);
  if (!Array.isArray(a)) return [7, 30, 45, 90];
  var out = [];
  for (var i = 0; i < a.length; i++) { var n = parseInt(a[i], 10); if (n > 0) out.push(n); }
  return out.length ? out : [7, 30, 45, 90];
}
function bgMaxBytes() { return Math.max(1, Math.min(64, uiInt('bg_max_mb', 8))) * 1024 * 1024; }
function dragTol() { return Math.max(0, Math.min(40, uiInt('drag_threshold_px', 6))); }
function applyUiLimits() {
  window.__LG_LIMITS = {
    card: uiInt('glass_max_card', 360000),
    stat: uiInt('glass_max_stat', 400000),
    auth: uiInt('glass_max_auth', 400000),
    toast: uiInt('glass_max_toast', 200000)
  };
  try { if (window.LiquidGlass && window.LiquidGlass.refresh) window.LiquidGlass.refresh(); } catch (e) {}
  applyPerf(!!uiCfg('perf_mode', false));
  applyNavOrder();
}

/* -------- 性能模式：关掉液态玻璃折射/阴影/过渡，滚动与切页最省 -------- */
function applyPerf(on) {
  S.perf = !!on;
  document.documentElement.dataset.perf = S.perf ? 'on' : '';
  try {
    if (window.LiquidGlass) {
      if (S.perf && window.LiquidGlass.suspend) window.LiquidGlass.suspend();
      else if (!S.perf && window.LiquidGlass.resume) window.LiquidGlass.resume();
    }
  } catch (e) {}
  var b = document.getElementById('perfBtn');
  if (b) {
    b.textContent = S.perf ? '性能模式 · 开' : '性能模式';
    b.classList.toggle('on', S.perf);
  }
}
function togglePerf() {
  var on = !S.perf;
  applyPerf(on);
  if (S.cfg) { S.cfg.ui = S.cfg.ui || {}; S.cfg.ui.perf_mode = on; }
  api('/api/settings', { method: 'PATCH', body: JSON.stringify({ ui: { perf_mode: on } }) }).catch(function () {});
  toast(on ? '性能模式已开：折射与动画关闭，滚动更顺' : '性能模式已关：恢复正常玻璃效果', 'ok');
}

/* -------- 侧栏顺序：拖动左边任意一项即可重排，松手写进 data/config/ui.json -------- */
function navOrderDefault() { return ['board', 'detail', 'compare', 'recommend', 'hold', 'flows', 'tasks', 'remote', 'calib', 'logs', 'settings']; }
function applyNavOrder() {
  var nav = document.getElementById('nav');
  if (!nav) return;
  var saved = uiCfg('nav_order', []);
  var order = Array.isArray(saved) ? saved.slice() : [];
  navOrderDefault().forEach(function (k) { if (order.indexOf(k) < 0) order.push(k); });
  order.forEach(function (k) {
    var el = nav.querySelector('a[data-r="' + k + '"]');
    if (el) nav.appendChild(el);
  });
}
var _navDrag = null;
function navSortInit() {
  var nav = document.getElementById('nav');
  if (!nav || nav.dataset.sort === '1') return;
  nav.dataset.sort = '1';
  // move/up 挂 document（捕获阶段）：真实鼠标一移出侧栏，nav 上的监听就收不到事件，
  // 拖到一半会卡住、松手也收不到，_navDrag 残留还会污染下一次点击。
  function onNavMove(ev) {
    if (!_navDrag) return;
    if (!_navDrag.moved && Math.abs(ev.clientY - _navDrag.y0) < 5) return;
    if (!_navDrag.moved) {
      _navDrag.moved = true;
      nav.classList.add('sorting');
      _navDrag.el.classList.add('dragging');
    }
    ev.preventDefault();
    var items = [].slice.call(nav.querySelectorAll('a[data-r]'));
    var before = null;
    for (var i = 0; i < items.length; i++) {
      if (items[i] === _navDrag.el) continue;
      var r = items[i].getBoundingClientRect();
      if (ev.clientY < r.top + r.height / 2) { before = items[i]; break; }
    }
    // 位置没变就别动 DOM，否则每帧重排会让其他项抖
    var cur = _navDrag.el;
    if (before ? cur.nextElementSibling === before : cur === items[items.length - 1]) return;
    // FLIP：先记下每一项的旧位置，重排后再算位移，反向 translate 后放开
    var prevTop = {};
    items.forEach(function (a) { prevTop[a.dataset.r] = a.getBoundingClientRect().top; });
    if (before) nav.insertBefore(cur, before); else nav.appendChild(cur);
    items.forEach(function (a) {
      if (a === cur) return;
      var dy = prevTop[a.dataset.r] - a.getBoundingClientRect().top;
      if (!dy) return;
      a.style.transition = 'none';
      a.style.transform = 'translateY(' + dy + 'px)';
      a.dataset.flip = '1';
    });
    requestAnimationFrame(function () {
      items.forEach(function (a) {
        if (a.dataset.flip !== '1') return;
        delete a.dataset.flip;
        a.style.transition = '';
        a.style.transform = '';
      });
    });
  }
  function endNavDrag() {
    document.removeEventListener('pointermove', onNavMove, true);
    document.removeEventListener('pointerup', endNavDrag, true);
    document.removeEventListener('pointercancel', endNavDrag, true);
    if (!_navDrag) return;
    var moved = _navDrag.moved, el = _navDrag.el;
    _navDrag = null;
    nav.classList.remove('sorting');
    if (el) el.classList.remove('dragging');
    if (!moved || !el) return;
    el.dataset.justMoved = '1';
    setTimeout(function () { try { delete el.dataset.justMoved; } catch (e) {} }, 300);
    var order = [].slice.call(nav.querySelectorAll('a[data-r]')).map(function (x) { return x.dataset.r; });
    if (S.cfg) { S.cfg.ui = S.cfg.ui || {}; S.cfg.ui.nav_order = order; }
    api('/api/settings', { method: 'PATCH', body: JSON.stringify({ ui: { nav_order: order } }) })
      .then(function () { toast('侧栏顺序已保存', 'ok'); })
      .catch(function () {});
  }
  nav.addEventListener('pointerdown', function (ev) {
    var a = ev.target && ev.target.closest ? ev.target.closest('a[data-r]') : null;
    if (!a || ev.button !== 0 || _navDrag) return;
    // 拦掉 <a> 的原生拖拽，否则浏览器会抛 pointercancel 把 move 吃掉
    ev.preventDefault();
    _navDrag = { el: a, y0: ev.clientY, moved: false };
    document.addEventListener('pointermove', onNavMove, true);
    document.addEventListener('pointerup', endNavDrag, true);
    document.addEventListener('pointercancel', endNavDrag, true);
  });
  nav.addEventListener('click', function (ev) {
    var a = ev.target && ev.target.closest ? ev.target.closest('a[data-r]') : null;
    if (a && a.dataset.justMoved) { ev.preventDefault(); ev.stopPropagation(); }
  }, true);
}
async function loadCfg() {
  try { var d = await api('/api/settings'); S.cfg = (d && d.config) || null; } catch (e) { S.cfg = null; }
  applyUiLimits();
}

/* -------- 自动倒子弹名单：全局只有一份，任何页面加入/移除后立刻同步 -------- */
function inWatch(itemId) { return !!(S.watchSet && S.watchSet[String(itemId)]); }
async function loadWatchSet(force) {
  if (S.watchSet && !force) return S.watchSet;
  var m = {};
  try {
    var d = await api('/api/watch');
    ((d && d.rows) || []).forEach(function (r) { m[String(r.item_id)] = true; });
    S.watchSet = m;
  } catch (e) {
    if (!S.watchSet) S.watchSet = m;
  }
  return S.watchSet;
}
/* 按当前名单重刷所有加入按钮（推荐页 / 视频清单 / 详情页） */
function markWatchButtons(root) {
  var sc = root || document;
  sc.querySelectorAll('[data-pk-watch],[data-watch]').forEach(function (b) {
    var id = b.dataset.pkWatch || b.dataset.watch;
    var on = inWatch(id);
    b.classList.toggle('primary', !on);
    b.disabled = on;
    b.textContent = on ? '已在名单里' : (b.dataset.watch ? (b.dataset.label || '加进自动倒子弹') : '加进自动倒子弹');
  });
  var bb = (root ? root.querySelector('#btnBuy') : null) || document.querySelector('#btnBuy');
  if (bb) {
    var on2 = S.itemId != null && inWatch(S.itemId);
    bb.classList.toggle('primary', !on2);
    bb.disabled = !!on2;   /* 已在名单就置灰，避免重复点 */
    bb.textContent = on2 ? '已在自动倒子弹里' : '加入自动倒子弹';
  }
}
function dropWatchLocal(itemId) {
  if (S.watchSet) delete S.watchSet[String(itemId)];
  markWatchButtons(document);
}
/* 统一的加入动作：成功后写全局集合 + 重刷按钮 + 通知任务页刷新名单 */
async function addWatch(itemId, opt) {
  var body = Object.assign({ item_id: Number(itemId) }, opt || {});
  var r = await api('/api/watch', { method: 'POST', body: JSON.stringify(body) });
  if (r && r.ok === false) throw new Error(r.error || '加入失败');
  S.watchSet = S.watchSet || {};
  S.watchSet[String(itemId)] = true;
  markWatchButtons(document);
  try { if (window.Studio && window.Studio.reloadWatch) window.Studio.reloadWatch(); } catch (e) {}
  return r || {};
}

/* ---------------- 主题与调色板 ---------------- */
var C = {};
function cssVar(name, fb) {
  var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fb;
}
function refreshPalette() {
  C.line = cssVar('--line', '#e2ddd5');
  C.grid = cssVar('--line-soft', 'rgba(0,0,0,.055)');
  C.mute = cssVar('--fg-mute', '#8d867d');
  C.fg = cssVar('--fg', '#1a1817');
  C.panel = cssVar('--panel', '#ffffff');
  C.panel2 = cssVar('--panel-2', '#1b1b1e');
  C.up = cssVar('--up', '#3f7d52');
  C.down = cssVar('--down', '#b1372a');
  C.accent = cssVar('--primary', '#b4502c');
  /* 图表配色全部走变量，亮暗各一套，脚本里不再写死色值 */
  C.blue = cssVar('--chart-1', '#4a86c8');
  C.purple = cssVar('--chart-2', '#8b6fc9');
  C.gold = cssVar('--chart-3', '#c78a2a');
  C.upBar = cssVar('--up-bar', 'rgba(63,125,82,.5)');
  C.downBar = cssVar('--down-bar', 'rgba(177,55,42,.5)');
  C.filler = cssVar('--filler', 'rgba(180,80,44,.14)');
  C.band = cssVar('--band', 'rgba(180,80,44,.16)');
}
function applyTheme(t) {
  document.documentElement.setAttribute('data-theme', t);
  try { localStorage.setItem('da-theme', t); } catch (e) {}
  refreshPalette();
}
/* ---------------- 外观主题（亮暗 / 背景 / 强调色 / 玻璃 / 密度） ---------------- */
var APPEARANCE_LS = 'da-appearance';
function appearanceDefaults() {
  return { mode: 'dark', bg: 'photo', bg_image: '', accent: 'terracotta', glass: 'standard', clarity: 'clear', density: 'comfortable' };
}
function resolveMode() {
  // 只保留深色主题：无论配置/系统偏好如何都返回 dark
  return 'dark';
}
function applyAppearance(a) {
  var root = document.documentElement;
  S.appearance = a;
  root.setAttribute('data-bg', a.bg || 'photo');
  root.setAttribute('data-accent', a.accent || 'terracotta');
  root.setAttribute('data-glass', a.glass || 'standard');
  root.setAttribute('data-clarity', a.clarity || 'clear');
  root.setAttribute('data-density', a.density || 'comfortable');
  if ((a.bg || 'photo') === 'custom') {
    var v = a.bg_image || String(Date.now());
    var bgSrc = '/api/appearance/background?v=' + encodeURIComponent(v);
    if (window.DA && window.DA.res) bgSrc = window.DA.res(bgSrc);
    root.style.setProperty('--bg-custom', 'url("' + bgSrc + '")');
  } else {
    root.style.removeProperty('--bg-custom');
  }
  applyTheme(resolveMode(a.mode));
  try { localStorage.setItem(APPEARANCE_LS, JSON.stringify(a)); } catch (e) {}
  if (window.LiquidGlass && window.LiquidGlass.refresh) {
    setTimeout(function () { try { window.LiquidGlass.refresh(); } catch (e) {} }, 80);
  }
}
function saveAppearance(patch) {
  var a = Object.assign(appearanceDefaults(), S.appearance || {}, patch || {});
  applyAppearance(a);
  return api('/api/settings', { method: 'PATCH', body: JSON.stringify({ appearance: a }) })
    .catch(function () {});
}
function syncAppearance() {
  api('/api/settings').then(function (d) {
    var a = d && d.config && d.config.appearance;
    if (!a) return;
    var cur = Object.assign(appearanceDefaults(), S.appearance || {});
    if (a.mode === cur.mode && a.bg === cur.bg && (a.bg_image || '') === (cur.bg_image || '') &&
        a.accent === cur.accent && a.glass === cur.glass && (a.clarity || 'clear') === (cur.clarity || 'clear') &&
        a.density === cur.density) return;
    applyAppearance(Object.assign(appearanceDefaults(), a));
  }).catch(function () {});
}
var ICONS = {};
async function loadIcons() {
  try { var d = await api('/api/icons'); ICONS = (d && d.icons) || {}; } catch (e) { ICONS = {}; }
  window.DA.icons = ICONS;
}
function icoTag(id, grade, size) {
  var g = grade || 3;
  var u = ICONS[id] || ICONS[String(id)];
  var cls = 'ico g' + g + (size === 'lg' ? ' lg' : '');
  if (!u) return '<span class="gtag g' + g + '">' + (grade || '-') + '</span>';
  return '<span class="' + cls + '"><img src="' + u + '" alt="" loading="lazy"><i>' + grade + '</i></span>';
}

function initTheme() {
  var a = null;
  try { var raw = localStorage.getItem(APPEARANCE_LS); if (raw) a = JSON.parse(raw); } catch (e) {}
  // 只有深色：忽略 localStorage 里遗留的 light / system 偏好
  a = Object.assign(appearanceDefaults(), a || {}, { mode: 'dark' });
  applyAppearance(a);
  syncAppearance();
}
function predBadge(dir, text) {
  var m = { up: 'b-pred-up', down: 'b-pred-down', flat: 'b-pred-flat' };
  return '<span class="badge ' + (m[dir] || 'b-pred-flat') + '">' + esc(text || dir) + '</span>';
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
function money(n) {
  if (n == null || isNaN(n)) return '—';
  return Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 0 });
}
function num(n, d) {
  if (n == null || isNaN(n)) return '—';
  return Number(n).toLocaleString('zh-CN', { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 });
}
function pct(n, d) {
  if (n == null || isNaN(n)) return '—';
  return (n > 0 ? '+' : '') + Number(n).toFixed(d == null ? 1 : d) + '%';
}
function cls(n) { return n > 0 ? 'up' : (n < 0 ? 'down' : 'muted'); }

async function api(path, opt) {
  opt = opt || {};
  opt.headers = Object.assign({ 'Content-Type': 'application/json' }, opt.headers || {});
  // 跨机部署：前端在 Docker，后端在另一台机器 —— 请求要带绝对地址和 API Key
  var remote = !!(window.DA && window.DA.remote);
  if (remote) {
    var dc = window.DA.cfg();
    if (!dc.base || !dc.key) { window.DA.showConnect('先填写后端地址和 API Key'); throw new Error('未连接后端'); }
    opt.headers['X-API-Key'] = dc.key;
    path = window.DA.apiUrl(path);
  }
  var r = await fetch(path, opt);
  if (r.status === 401) {
    if (remote) { window.DA.showConnect('API Key 不对或已失效，请重新填写'); throw new Error('API Key 校验失败'); }
    var next = location.pathname + location.search + location.hash;
    location.replace('/login?next=' + encodeURIComponent(next));
    throw new Error('登录已过期，正在跳转…');
  }
  var text = await r.text();
  if (!r.ok) throw new Error(text.slice(0, 300) || ('HTTP ' + r.status));
  return text ? JSON.parse(text) : {};
}

function toast(msg, kind) {
  var box = $('#toast');
  var d = document.createElement('div');
  d.className = 'toast ' + (kind || '');
  d.textContent = msg;
  box.appendChild(d);
  setTimeout(function () { d.style.opacity = '0'; d.style.transition = 'opacity .3s'; }, 2600);
  setTimeout(function () { d.remove(); }, 3000);
}

/* ---------------- 顶部 HUD ---------------- */
// 每个页面一个常驻容器：切页只切 .active，不销毁 DOM（闪烁根因是整块重建 + 透明度过渡）
/* 滚动期间同样把折射滤镜降级成普通模糊：每帧重跑 feDisplacementMap 是滚动卡顿的主因 */
(function () {
  var t = 0, on = false;
  function wake() {
    if (!on) {
      on = true;
      try { if (window.LiquidGlass) window.LiquidGlass.suspend(); } catch (e) {}
    }
    clearTimeout(t);
    t = setTimeout(function () {
      on = false;
      try { if (window.LiquidGlass) window.LiquidGlass.resume(); } catch (e) {}
    }, 180);
  }
  window.addEventListener('scroll', wake, { passive: true, capture: true });
})();
function viewOf(name) {
  return document.getElementById('v-' + (name || 'board')) || document.getElementById('v-board');
}

async function loadHud() {
  if (document.hidden) return;
  try {
    var h = await api('/api/health');
    S.health = h;
    var a = await api('/api/account');
    S.account = a;
    S.guard = h.guard;
    var eq = $('#hudEquity');
    if (eq) {
      eq.textContent = money(a.equity);
      eq.className = 'v mono ' + cls((a.total_pnl || 0));
      eq.title = '现金 ' + money(a.balance) + ' + 持仓 ' + money(a.position_value || 0) + ' + 在制 ' + money(a.wip_cost || 0);
    }
    $('#hudBalance').textContent = money(a.balance);
    $('#hudFloat').textContent = money(a.float_pnl);
    $('#hudFloat').className = 'v mono ' + cls(a.float_pnl);
    $('#hudReal').textContent = money(a.realized_pnl);
    $('#hudReal').className = 'v mono ' + cls(a.realized_pnl);
    var g = h.guard;
    $('#hudGuard').innerHTML = '<span class="dot ' + (g.ok ? 'ok' : (g.stopped_reason ? 'bad' : 'warn')) + '"></span>' + (g.ok ? '正常' : esc(g.reason || '待机'));
    var mc = $('#modeChip');
    mc.textContent = h.mode === 'live' ? '实盘运行' : '模拟盘';
    mc.className = 'chip ' + (h.mode === 'live' ? 'on' : '');
    $('#footMode').textContent = '模式：' + (h.mode === 'live' ? '实盘' : '模拟盘');
    $('#footVer').textContent = 'v' + h.version + ' · ' + h.items + ' 品种';
    loadBadges();
  } catch (e) { console.warn(e); }
}

/* 侧栏导航上的数量徽标 */
async function loadBadges() {
  try {
    var b = await api('/api/board?only=holding&limit=200');
    var n = (b.rows || []).filter(function (r) { return (r.qty || 0) > 0; }).length;
    badge('#cntHold', n);
  } catch (e) { /* 忽略 */ }
  try {
    var fl = await api('/api/flows');
    badge('#cntFlows', (fl.rows || []).length);
  } catch (e) { /* 忽略 */ }
  badge('#cntTasks', 7);
}
function badge(sel, n) {
  var el = $(sel);
  if (!el) return;
  if (!n) { el.hidden = true; el.textContent = ''; return; }
  el.hidden = false;
  el.textContent = String(n);
}

var railQ = document.getElementById('railSearch');
if (railQ) {
  railQ.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    var val = railQ.value.trim();
    S.q = val;
    if ((location.hash || '') === '#/board') renderBoard();
    else location.hash = '#/board';
    railQ.blur();
  });
  railQ.addEventListener('input', function () {
    /* 清空侧栏搜索时同步清掉看板筛选，避免两处不一致 */
    if (!railQ.value && S.q) { S.q = ''; if ((location.hash || '') === '#/board') renderBoard(); }
  });
}

$('#modeChip').addEventListener('click', async function () {
  var cur = (S.health && S.health.mode) || 'paper';
  var next = cur === 'live' ? 'paper' : 'live';
  if (next === 'live' && !confirm('切到实盘会真实操作游戏窗口（需已登录、无边框模式）。继续？')) return;
  await api('/api/settings', { method: 'PATCH', body: JSON.stringify({ mode: next }) });
  toast('已切换为' + (next === 'live' ? '实盘' : '模拟盘'), 'ok');
  loadHud();
});

/* ---------------- 行情看板 ---------------- */
async function renderBoard() {
  var V = viewOf('board');
  $('#title').textContent = '行情看板';
  var v = V;
  v.innerHTML = '<div class="card"><div class="empty">加载行情…</div></div>';
  var d = await api('/api/board?sort=' + S.sort + '&only=' + S.only);
  S.board = d.rows; S.summary = d.summary;
  var sm = d.summary;
  var pm = {}, ps = null;
  try {
    var pr = await api('/api/predict/board?horizon=7');
    ps = pr.summary || null;
    (pr.rows || []).forEach(function (r) { if (r && r.ok) pm[r.item_id] = r; });
    S.pred = pm;
  } catch (e) { console.warn('预测不可用', e); }

  var st = d.styles || {};
  var chips = [
    ['', '全部 ' + (d.count || 0)],
    ['day', '日抛 ' + (st.day || 0)],
    ['hold', '囤货 ' + (st.hold || 0)],
    ['buyable', '只看可买 ' + (sm.buy + sm.strong_buy)],
    ['holding', '我的持仓 ' + S.board.filter(function (r) { return r.qty > 0; }).length]
  ].map(function (c) {
    return '<span class="chip ' + (S.only === c[0] ? 'on' : '') + '" data-only="' + c[0] + '">' + c[1] + '</span>';
  }).join('');

  var sorts = [['score', '评分'], ['net', '净利率'], ['chg', '30日涨幅'], ['price', '现价'], ['name', '名称']]
    .map(function (c) {
      return '<span class="chip ' + (S.sort === c[0] ? 'on' : '') + '" data-sort="' + c[0] + '">' + c[1] + '</span>';
    }).join('');

  var rows = S.board.filter(function (r) {
    return !S.q || r.name.toLowerCase().indexOf(S.q.toLowerCase()) >= 0;
  }).map(function (r) {
    var gcls = 'g' + (r.grade || 3);
    var bar = Math.max(2, Math.min(100, r.score || 0));
    var bcls = bar >= 70 ? '' : (bar >= 55 ? 'warn' : 'bad');
    return '<tr data-id="' + r.id + '" class="' + (S.itemId === r.id ? 'sel' : '') + '">' +
      '<td class="cmp"><span class="cmpbox' + (cmpHas(r.id) ? ' on' : '') + '" data-cmp="' + r.id + '" title="加入对比">' + (cmpHas(r.id) ? '✓' : '+') + '</span></td>' +
      '<td class="l"><div class="name">' + icoTag(r.item_id || r.id, r.grade) + esc(r.name) + '</div></td>' +
      '<td class="mono">' + num(r.price, 0) + '</td>' +
      '<td class="mono ' + cls(r.chg30) + '">' + pct(r.chg30) + '</td>' +
      '<td><span class="badge b-' + r.signal + '">' + esc(r.signal_label) + '</span></td>' +
      '<td>' + styleTag(r) + '</td>' +
      '<td><div class="row" style="gap:7px;justify-content:flex-end"><div class="bar ' + bcls + '"><i style="width:' + bar + '%"></i></div><span class="mono" style="width:26px">' + Math.round(r.score || 0) + '</span></div></td>' +
      '<td class="mono">' + num(r.sell_ref, 0) + '</td>' +
      '<td class="mono">' + num(r.buy_ref, 0) + '</td>' +
      '<td class="mono ' + cls(r.net_pct) + '">' + pct(r.net_pct) + '</td>' +
      '<td>' + (pm[r.id] ? predBadge(pm[r.id].direction, pm[r.id].direction_label + ' ' + pct(pm[r.id].exp_pct)) : '<span class="muted">—</span>') + '</td>' +
      '<td class="mono">' + (r.qty ? num(r.qty, 0) : '—') + '</td>' +
      '</tr>';
  }).join('');

  v.innerHTML =
    '<div class="grid g4" style="margin-bottom:14px">' +
      statCard('强烈买入', sm.strong_buy, 'up', '评分 ≥ 78 且净利率达标') +
      statCard('可以买入', sm.buy, 'up', '适合分批建仓') +
      statCard('观望', sm.hold, 'muted', '等回调或换标的') +
      statCard('建议卖出', sm.sell, 'down', '持仓到目标价或趋势转弱') +
    '</div>' +
    '<div class="card">' +
      '<div class="row between mb-12">' +
        '<div class="chips">' + chips + '</div>' +
        '<div class="row"><input class="input" id="q" placeholder="搜索口径 / 型号" style="width:180px" value="' + esc(S.q) + '">' +
        '<button class="btn" id="btnCompare">对比 ' + cmpIds().length + '</button>' +
        '<button class="btn" id="btnPreset" title="把这套倒卖参数一次写进配置，之后自动任务按它跑">一键配置倒卖</button>' +
        '<button class="btn" id="btnPoll">立即抓取行情</button></div>' +
      '</div>' +
      '<div class="chips" style="margin-bottom:8px">' +
        '<span class="muted sm" style="margin-right:2px">7 日预测</span>' +
        (ps ? predBadge('up', '看涨 ' + ps.up) + predBadge('down', '看跌 ' + ps.down) + predBadge('flat', '震荡 ' + ps.flat) +
          '<span class="muted sm">平均预期 ' + pct(ps.avg_exp, 2) + '</span>'
          : '<span class="muted sm">预测尚未就绪</span>') +
      '</div>' +
      '<div class="chips" style="margin-bottom:12px">' + sorts + '</div>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
        '<th class="cmp"></th><th class="l">品种</th><th>现价</th><th>30日涨幅</th><th>信号</th><th>打法</th><th>评分</th>' +
        '<th>稳妥卖价</th><th>盈利买价</th><th>净利率</th><th>7日预测</th><th>持仓</th>' +
      '</tr></thead><tbody>' + (rows || '<tr><td colspan="12" class="empty">没有匹配的品种</td></tr>') + '</tbody></table></div>' +
      '<div class="t-xs mt-10 muted">行情来自公开报价页，抓取本身不接触游戏；数据时间 ' + esc(d.server_time) + '</div>' +
    '</div>';

  v.querySelectorAll('[data-only]').forEach(function (el) {
    el.onclick = function () { S.only = el.dataset.only; renderBoard(); };
  });
  v.querySelectorAll('[data-sort]').forEach(function (el) {
    el.onclick = function () { S.sort = el.dataset.sort; renderBoard(); };
  });
  v.querySelectorAll('tbody tr[data-id]').forEach(function (el) {
    el.onclick = function () { location.hash = '#/detail/' + el.dataset.id; };
  });
  v.querySelectorAll('[data-cmp]').forEach(function (el) {
    el.onclick = function (ev) {
      ev.stopPropagation();
      if (!cmpToggle(el.dataset.cmp)) return;
      var on = cmpHas(el.dataset.cmp);
      el.classList.toggle('on', on);
      el.textContent = on ? '✓' : '+';
      var bc = V.querySelector('#btnCompare');
      if (bc) bc.textContent = '对比 ' + cmpIds().length;
    };
  });
  var bcmp = V.querySelector('#btnCompare');
  if (bcmp) bcmp.onclick = function () { location.hash = '#/compare'; };
  var qi = V.querySelector('#q');
  qi.oninput = function () { S.q = qi.value; renderBoard(); };
  var bp = V.querySelector('#btnPreset');
  if (bp) bp.onclick = async function () {
    if (!confirm('会写入推荐倒卖参数（净利率 ≥8%、单发利润 ≥120、每轮 5 个品种、预算 60 万、等级 3–5、到价自动卖），并打开自动倒卖。继续？')) return;
    bp.disabled = true; bp.textContent = '写入中…';
    try {
      var r = await api('/api/flip/preset', { method: 'POST', body: '{}' });
      toast(r && r.ok ? '已写入推荐参数，自动倒卖已开启' : (r && r.error) || '写入失败', r && r.ok ? 'ok' : 'err');
    } catch (e) { toast('写入失败：' + e.message, 'err'); }
    bp.disabled = false; bp.textContent = '一键配置倒卖';
  };
  V.querySelector('#btnPoll').onclick = async function () {
    toast('正在抓取行情…');
    try { var r = await api('/api/market/poll', { method: 'POST' }); toast('已更新 ' + (r.updated || 0) + ' 个品种', 'ok'); renderBoard(); }
    catch (e) { toast('抓取失败：' + e.message, 'err'); }
  };
}

function winText(v, fallback) {
  if (Array.isArray(v)) return v.join('–');
  if (typeof v === 'string' && v) return v;
  return fallback || '—';
}

function worthTag(b) {
  if (!b || !b.worth) return '';
  var m = { yes: 'b-st-hold', maybe: 'b-hold', no: 'b-sell' };
  return '<span class="badge ' + (m[b.worth] || 'b-hold') + '" title="' + esc(b.worth_note || '') + '">' +
    esc(b.worth_label || '') + '</span>';
}

function styleTag(r) {
  if (!r || !r.style || r.style === 'watch') return '<span class="muted">—</span>';
  var lab = r.style === 'day' ? '日抛' : '囤货';
  var tip = (r.style_note || '') + (r.sell_window_label || r.sell_window ? ' ｜ 卖 ' + winText(r.sell_window_label || r.sell_window) : '');
  return '<span class="badge b-st-' + r.style + '" title="' + esc(tip) + '">' + lab + '</span>';
}

function statCard(lab, val, cl, sub) {
  return '<div class="card stat"><div class="lab">' + lab + '</div>' +
    '<div class="val ' + cl + '">' + val + '</div><div class="sub">' + sub + '</div></div>';
}

/* ---------------- 多品种对比 ---------------- */
var CMP_LS = 'da-cmp';
var CMP_COLORS = ['#b4502c', '#3f7d52', '#4a86c8', '#8b6fc9', '#c78a2a', '#b1372a'];

function cmpIds() {
  try {
    var a = JSON.parse(localStorage.getItem(CMP_LS) || '[]');
    return Array.isArray(a) ? a.filter(function (x) { return x; }).slice(0, 6) : [];
  } catch (e) { return []; }
}
function cmpSet(ids) { localStorage.setItem(CMP_LS, JSON.stringify(ids.slice(0, cmpMax()))); }
function cmpHas(id) { return cmpIds().indexOf(Number(id)) >= 0; }
function cmpToggle(id) {
  var a = cmpIds(), i = a.indexOf(Number(id));
  if (i >= 0) { a.splice(i, 1); cmpSet(a); return true; }
  if (a.length >= cmpMax()) { toast('最多同时对比 ' + cmpMax() + ' 个品种', 'err'); return false; }
  a.push(Number(id)); cmpSet(a); return true;
}

function cmpPickerHtml(n) {
  return '<div class="cmp-pick">' +
    '<div class="cmp-search">' +
      '<input class="input" id="cmpSearch" placeholder="搜索并加入对比：口径 / 型号 / 名字" autocomplete="off">' +
      '<div class="cmp-menu" id="cmpMenu" hidden></div>' +
    '</div>' +
    '<div class="muted sm">已选 ' + n + ' / 6 个品种</div>' +
  '</div>';
}

function bindCmpPicker(root) {
  var inp = root.querySelector('#cmpSearch');
  var menu = root.querySelector('#cmpMenu');
  if (!inp || !menu) return;
  var wrap = inp.parentNode;
  function drawMenu() {
    var ids = cmpIds();
    var kw = (inp.value || '').trim().toLowerCase();
    var rows = (S.board || []).filter(function (r) {
      if (ids.indexOf(Number(r.id)) >= 0) return false;
      if (!kw) return true;
      return String(r.name || '').toLowerCase().indexOf(kw) >= 0 ||
             String(r.caliber || '').toLowerCase().indexOf(kw) >= 0;
    }).slice(0, 14);
    if (!rows.length) {
      menu.innerHTML = '<div class="cmp-opt muted">没有可加入的品种' +
        (cmpIds().length >= cmpMax() ? '（已满 ' + cmpMax() + ' 个，先移除一个）' : '') + '</div>';
    } else {
      menu.innerHTML = rows.map(function (r) {
        var ch = (r.chg30 == null ? r.pct30 : r.chg30);
        return '<div class="cmp-opt" data-add="' + r.id + '">' +
          icoTag(r.item_id || r.id, r.grade) +
          '<span class="nm">' + esc(r.name) + '</span>' +
          '<span class="mono muted">' + num(r.price, 0) + '</span>' +
          '<span class="mono ' + cls(ch) + '">' + (ch == null ? '—' : pct(ch)) + '</span>' +
        '</div>';
      }).join('');
    }
    menu.hidden = false;
  }
  inp.onfocus = drawMenu;
  inp.oninput = drawMenu;
  inp.onkeydown = function (e) {
    if (e.key === 'Escape') { menu.hidden = true; inp.blur(); }
    if (e.key === 'Enter') {
      var first = menu.querySelector('[data-add]');
      if (first) { addOne(first.dataset.add); }
    }
  };
  var lastAdd = 0;
  function addOne(id) {
    if (cmpIds().length >= cmpMax()) { toast('最多同时对比 ' + cmpMax() + ' 个品种', 'err'); return; }
    cmpToggle(Number(id));
    renderCompare();
  }
  function pick(e) {
    var el = e.target && e.target.closest ? e.target.closest('[data-add]') : null;
    if (!el) return null;
    var t = Date.now();
    if (t - lastAdd < 250) return null;
    lastAdd = t;
    return el;
  }
  menu.onmousedown = function (e) { var el = pick(e); if (!el) return; e.preventDefault(); addOne(el.dataset.add); };
  menu.onclick = function (e) { var el = pick(e); if (!el) return; e.preventDefault(); addOne(el.dataset.add); };
  function outside(ev) { if (!wrap.contains(ev.target)) { menu.hidden = true; } }
  document.addEventListener('mousedown', outside);
}

async function renderCompare() {
  var V = viewOf('compare');
  $('#title').textContent = '多品种对比';
  var v = V;
  var ids = cmpIds();
  if (!S.board || !S.board.length) {
    try { var bd = await api('/api/board'); S.board = bd.rows || []; } catch (e) {}
  }
  if (!ids.length) {
    v.innerHTML = '<div class="card"><h2>挑品种</h2>' + cmpPickerHtml(0) +
      '<div class="empty">还没有选品种。<br>在上面的输入框里搜口径或型号（5.56 / 7.62x51 / M80），点结果就加进来，最多 6 个。<br>也可以在「行情看板」点行首的 ＋。</div>' +
      '<div style="text-align:center;margin:14px 0 4px"><button class="btn primary" id="toBoard">去行情看板挑品种</button></div></div>';
    V.querySelector('#toBoard').onclick = function () { location.hash = '#/board'; };
    bindCmpPicker(v);
    return;
  }
  v.innerHTML = '<div class="card"><div class="empty">加载对比数据…</div></div>';
  var days = S.cmpDays || 30;
  var got = await Promise.all(ids.map(function (id) {
    return api('/api/items/' + id + '?days=' + days + '&bucket=86400').catch(function () { return null; });
  }));
  var pm = {};
  try {
    var pr = await api('/api/predict/board?horizon=7');
    (pr.rows || []).forEach(function (r) { if (r && r.ok) pm[r.item_id] = r; });
  } catch (e) {}
  var ok = got.filter(function (d) { return d && d.candles && d.candles.length; });
  if (!ok.length) {
    v.innerHTML = '<div class="card"><div class="empty">这几个品种暂时没有行情数据</div></div>';
    return;
  }

  // 按天对齐：同一根日线的收盘价才能比较涨跌幅
  var daySet = {}, byId = {};
  ok.forEach(function (d) {
    var m = {};
    d.candles.forEach(function (c) {
      var day = Math.floor((c.t || c.ts) / 86400);
      daySet[day] = 1; m[day] = Number(c.c);
    });
    byId[d.item.id] = m;
  });
  var dayList = Object.keys(daySet).map(Number).sort(function (a, b) { return a - b; });
  var cats = dayList.map(function (d) {
    var dt = new Date(d * 86400000);
    return (dt.getMonth() + 1) + '/' + dt.getDate();
  });

  var series = ok.map(function (d, i) {
    var base = null;
    var data = dayList.map(function (day) {
      var px = byId[d.item.id][day];
      if (px == null) return null;
      if (base == null) base = px;
      return Number(((px / base - 1) * 100).toFixed(2));
    });
    var col = CMP_COLORS[i % CMP_COLORS.length];
    return {
      name: d.item.name, type: 'line', smooth: true, symbol: 'none', connectNulls: true, data: data,
      lineStyle: { width: 2, color: col }, itemStyle: { color: col },
      emphasis: { focus: 'series' }
    };
  });

  var rangeChips = klineDays().map(function (d) {
    return '<button class="chip' + (days === d ? ' on' : '') + '" data-cdays="' + d + '">' + d + '日</button>';
  }).join('');

  var trows = ok.map(function (d, i) {
    var it = d.item, a = d.analysis || {};
    var cs = d.candles;
    var chg = cs.length > 1 ? ((cs[cs.length - 1].c - cs[0].c) / (cs[0].c || 1)) * 100 : 0;
    var col = CMP_COLORS[i % CMP_COLORS.length];
    var p = pm[it.id];
    return '<tr>' +
      '<td class="l"><div class="name">' + icoTag(it.item_id || it.id, it.grade) +
        '<span class="cdot" style="background:' + col + '"></span>' + esc(it.name) + '</div></td>' +
      '<td class="mono">' + num(a.price || cs[cs.length - 1].c, 0) + '</td>' +
      '<td class="mono ' + cls(chg) + '">' + pct(chg) + '</td>' +
      '<td class="mono">' + (a.vol_annual == null ? '—' : a.vol_annual.toFixed(0) + '%') + '</td>' +
      '<td class="mono">' + (a.rsi14 == null ? '—' : a.rsi14.toFixed(1)) + '</td>' +
      '<td class="mono">' + Math.round(a.score || 0) + '</td>' +
      '<td>' + (p ? predBadge(p.direction, p.direction_label + ' ' + pct(p.exp_pct)) : '<span class="muted">—</span>') + '</td>' +
      '<td><div class="row" style="gap:6px;justify-content:flex-end">' +
        '<button class="btn sm" data-go="' + it.id + '">看 K 线</button>' +
        '<button class="btn sm" data-drop="' + it.id + '">移除</button></div></td>' +
      '</tr>';
  }).join('');

  v.innerHTML =
    '<div class="card">' +
      '<div class="row between" style="margin-bottom:12px">' +
        '<div><h2 style="margin:0 0 4px">相对涨跌幅对比</h2>' +
          '<div class="muted sm">以区间第一天收盘价为 0% 基准，看谁涨得多、谁跌得狠</div></div>' +
        '<div class="chips" id="cdays">' + rangeChips + '</div>' +
      '</div>' +
      cmpPickerHtml(ok.length) +
      '<div id="cmpchart"></div>' +
      '<div class="row between" style="margin-top:10px">' +
        '<div class="muted sm">点图例可临时隐藏某条线；改窗口会重新对齐基准日</div>' +
        '<button class="btn sm" id="btnClearCmp">清空对比</button>' +
      '</div>' +
    '</div>' +
    '<div class="card" style="margin-top:14px">' +
      '<h2>对比明细</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
        '<th class="l">品种</th><th>现价</th><th>' + days + '日涨跌</th><th>年化波动</th><th>RSI</th><th>评分</th><th>7日预测</th><th></th>' +
      '</tr></thead><tbody>' + trows + '</tbody></table></div>' +
      '<div class="muted sm" style="margin-top:10px">K 线形态对比请单独打开品种页；这里比的是同一时间窗内的收益率，躲开价格量级差异。</div>' +
    '</div>';

  drawCompare(cats, series);
  bindCmpPicker(v);

  V.querySelector('#cdays').querySelectorAll('[data-cdays]').forEach(function (c) {
    c.onclick = function () { S.cmpDays = Number(c.dataset.cdays); renderCompare(); };
  });
  v.querySelectorAll('[data-go]').forEach(function (b) {
    b.onclick = function () { location.hash = '#/detail/' + b.dataset.go; };
  });
  v.querySelectorAll('[data-drop]').forEach(function (b) {
    b.onclick = function () { cmpToggle(b.dataset.drop); renderCompare(); };
  });
  V.querySelector('#btnClearCmp').onclick = function () { cmpSet([]); renderCompare(); };
}

/* ---------------- 视频推荐 ---------------- */
function pickCardHtml(r) {
  var cls = r.style === 'day' ? 'b-st-day' : 'b-st-hold';
  var buy = Number(r.buy) || 0;
  var sell = Number(r.sell) || 0;
  var net = Number(r.net_pct) || 0;
  return '<div class="card" style="padding:14px;display:flex;flex-direction:column;gap:10px">' +
    '<div class="row between" style="gap:8px;align-items:flex-start">' +
      '<div class="row" style="gap:8px;align-items:center;min-width:0">' + icoTag(r.item_id, r.grade) +
        '<div style="min-width:0">' +
          '<div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' + esc(r.name) + '</div>' +
          '<div class="muted sm">评分 ' + (r.score || 0) + ' · ' + (r.grade ? r.grade + ' 级' : '') + '</div>' +
        '</div>' +
      '</div>' +
      '<span class="badge ' + cls + '">' + esc(r.style_label || '') + '</span>' +
    '</div>' +
    '<div class="row" style="gap:16px">' +
      '<div><div class="muted sm">买入</div><div class="mono">' + num(buy, 0) + '</div></div>' +
      '<div><div class="muted sm">挂卖</div><div class="mono up">' + num(sell, 0) + '</div></div>' +
      '<div><div class="muted sm">净利</div><div class="mono up">+' + net.toFixed(1) + '%</div></div>' +
    '</div>' +
    '<div class="muted sm" style="line-height:1.6;min-height:34px">' + esc(r.reason || '') + '</div>' +
    '<div class="row" style="gap:6px">' +
      '<button class="btn sm" data-pk-line="' + r.id + '">看 K 线</button>' +
      '<button class="btn sm primary" data-pk-watch="' + r.id + '" data-buy="' + buy + '" data-sell="' + sell +
        '" data-style="' + esc(r.style) + '" data-qty="' + (r.batch || 200) + '" data-title="' + esc(r.name) + '" data-label="加进自动倒子弹">加进自动倒子弹</button>' +
    '</div>' +
  '</div>';
}

async function renderRecommend() {
  var V = viewOf('recommend');
  var v = V;
  var d = null;
  try { d = await api('/api/recommend'); } catch (e) {
    v.innerHTML = '<div class="card"><div class="empty">推荐清单读取失败：' + esc((e && e.message) || e) + '</div></div>';
    return;
  }
  var pk = null;
  try { pk = await api('/api/recommend/picks?limit=6'); } catch (e) { pk = null; }
  var picks = (pk && pk.rows) || [];
  var psm = (pk && pk.summary) || {};
  var rows = (d && d.rows) || [];
  var sm = (d && d.summary) || {};

  var tbody = rows.map(function (r) {
    var bcl = r.state === 'low' ? 'b-st-hold' : (r.state === 'hit' ? 'b-st-day' : 'b-hold');
    var gap = r.gap_pct == null ? '—' : ((r.gap_pct > 0 ? '+' : '') + r.gap_pct.toFixed(1) + '%');
    var gcls = r.gap_pct == null ? 'muted' : (r.gap_pct > 0 ? 'up' : 'down');
    var ops = '<div class="row" style="gap:6px;justify-content:flex-end">';
    if (r.item_id) {
      ops += '<button class="btn sm" data-kline="' + r.item_id + '">看 K 线</button>';
      ops += '<button class="btn sm ' + (r.state === 'wait' ? '' : 'primary') + '" data-watch="' + r.item_id +
        '" data-buy="' + (r.buy_hit || 0) + '" data-sell="' + (r.ref_price || 0) +
        '" data-title="' + esc(r.title || r.name || '') + '" data-label="' +
        (r.state === 'wait' ? '加入等回调' : '加进自动倒子弹') + '">' +
        (r.state === 'wait' ? '加入等回调' : '加进自动倒子弹') + '</button>';
    } else {
      ops += '<span class="muted sm">库里没有</span>';
    }
    ops += '</div>';
    var nm = r.title || r.name || '';
    var sub = (r.name && r.name !== nm) ? r.name : (r.grade ? '等级 ' + r.grade : '');
    return '<tr>' +
      '<td class="l"><div class="name">' + (r.item_id ? icoTag(r.item_key, r.grade) : '') +
        '<div style="min-width:0"><div>' + esc(nm) + (r.primary ? ' <span class="badge b-buy">主推</span>' : '') + '</div>' +
        '<div class="muted sm">' + esc(sub || '') + '</div></div></div></td>' +
      '<td class="mono">' + (r.buy_hit ? num(r.buy_hit, 0) : '—') + '</td>' +
      '<td class="mono">' + (r.buy_low ? num(r.buy_low, 0) : '—') + '</td>' +
      '<td class="mono">' + (r.price ? num(r.price, 0) : '—') + '</td>' +
      '<td class="mono ' + gcls + '">' + gap + '</td>' +
      '<td>' + esc(r.window || '—') + '</td>' +
      '<td><span class="badge ' + bcl + '">' + esc(r.state_label || '') + '</span></td>' +
      '<td>' + ops + '</td>' +
      '</tr>';
  }).join('');

  var notes = rows.filter(function (r) { return r.note; }).map(function (r) {
    return '<div class="hint">· <b>' + esc(r.title || r.name) + '</b>：' + esc(r.note) +
      (r.source ? '<span class="muted sm"> ｜ ' + esc(r.source) + '</span>' : '') + '</div>';
  }).join('');

  var picksBlock = '';
  if (picks.length) {
    picksBlock =
      '<div class="card" style="margin-bottom:14px">' +
        '<div class="row between" style="margin-bottom:12px">' +
          '<div><h2 style="margin:0 0 4px">现在推荐倒的几款</h2>' +
            '<div class="muted sm">' + (psm.total || 0) + ' 个品种过了门槛，这里是综合排名前 ' + picks.length +
            '（日抛 ' + (psm.day || 0) + ' / 囤货 ' + (psm.hold || 0) + '）。按评分、净利和 7 日预测一起排的。</div></div>' +
        '</div>' +
        '<div class="grid g3">' + picks.map(pickCardHtml).join('') + '</div>' +
      '</div>';
  }
  v.innerHTML =
    picksBlock +
    '<div class="grid g3">' +
      statCard('一箩筐价', sm.low || 0, 'up', '现价已到视频说的最低扫货价') +
      statCard('到价可入', sm.hit || 0, '', '进了买点区间，可以下手') +
      statCard('等回调', sm.wait || 0, 'muted', '现价还在买点上方，先盯着') +
    '</div>' +
    '<div class="card" style="margin-top:14px">' +
      '<div class="row between" style="margin-bottom:10px">' +
        '<div><h2 style="margin:0 0 4px">视频点名的子弹</h2>' +
          '<div class="muted sm">价位来自教学视频口述，只作参考；到价后可以一键加进自动倒子弹名单，之后按行情自动买卖。</div></div>' +
        '<button class="btn sm" id="btnRecReset">恢复默认清单</button>' +
      '</div>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
        '<th class="l">品种</th><th>视频买点</th><th>一箩筐价</th><th>现价</th><th>距买点</th><th>补货时段</th><th>状态</th><th></th>' +
      '</tr></thead><tbody>' +
        (tbody || '<tr><td colspan="8"><div class="empty">清单是空的</div></td></tr>') +
      '</tbody></table></div>' +
      '<div class="muted sm" style="margin-top:10px">「距买点」是现价相对买点的百分比：正数说明还要等，负数说明已经跌破买点。</div>' +
    '</div>' +
    '<div class="card" style="margin-top:14px"><h2>视频原话与依据</h2>' +
      (notes || '<div class="muted sm">没有备注</div>') + '</div>';

  v.querySelectorAll('[data-kline]').forEach(function (b) {
    b.onclick = function () { location.hash = '#/detail/' + b.dataset.kline; };
  });
  v.querySelectorAll('[data-watch]').forEach(function (b) {
    b.onclick = async function () {
      var buy = Number(b.dataset.buy) || 0;
      var sell = Number(b.dataset.sell) || 0;
      if (sell <= buy) sell = Math.round(buy * 1.15);
      var old = b.textContent;
      b.disabled = true; b.textContent = '加入中…';
      try {
        await addWatch(b.dataset.watch, { style: 'day', buy: buy, sell: sell, qty: 200, note: '推荐：' + (b.dataset.title || '') });
        toast('已加入自动倒子弹', 'ok');
      } catch (e) {
        toast('加入失败：' + ((e && e.message) || e), 'err');
        b.disabled = false; b.textContent = old;
      }
    };
  });
  v.querySelectorAll('[data-pk-line]').forEach(function (b) {
    b.onclick = function () { location.hash = '#/detail/' + b.dataset.pkLine; };
  });
  v.querySelectorAll('[data-pk-watch]').forEach(function (b) {
    b.onclick = async function () {
      var buy = Number(b.dataset.buy) || 0;
      var sell = Number(b.dataset.sell) || 0;
      if (!buy || sell <= buy) { toast('这档价差不成立，先看 K 线再定', 'err'); return; }
      var old = b.textContent;
      b.disabled = true; b.textContent = '加入中…';
      try {
        await addWatch(b.dataset.pkWatch, {
          style: b.dataset.style || 'day', buy: buy, sell: sell,
          qty: Number(b.dataset.qty) || 200, note: '推荐页：' + (b.dataset.title || '')
        });
        toast('已加入自动倒子弹', 'ok');
      } catch (e) {
        toast('加入失败：' + ((e && e.message) || e), 'err');
        b.disabled = false; b.textContent = old;
      }
    };
  });
  await loadWatchSet();
  markWatchButtons(v);
  var rb = V.querySelector('#btnRecReset');
  if (rb) rb.onclick = async function () {
    rb.disabled = true;
    try { await api('/api/recommend/reset', { method: 'POST', body: '{}' }); toast('清单已恢复默认', 'ok'); renderRecommend(); }
    catch (e) { toast('恢复失败：' + ((e && e.message) || e), 'err'); rb.disabled = false; }
  };
}

function drawCompare(cats, series) {
  var el = $('#cmpchart');
  if (!el || !window.echarts) return;
  if (S.cmpChart) { S.cmpChart.dispose(); S.cmpChart = null; }
  S.cmpChart = echarts.init(el);
  S.cmpChart.setOption({
    backgroundColor: 'transparent',
    animation: false,
    grid: { left: 52, right: 18, top: 34, bottom: 42 },
    legend: { data: series.map(function (s) { return s.name; }), top: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 10, textStyle: { color: C.mute, fontSize: 11 } },
    tooltip: {
      trigger: 'axis', backgroundColor: C.panel, borderColor: C.line, textStyle: { color: C.fg, fontSize: 12 },
      valueFormatter: function (v) { return v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%'; }
    },
    xAxis: {
      type: 'category', data: cats, boundaryGap: false,
      axisLine: { lineStyle: { color: C.line } },
      axisLabel: { color: C.mute, fontSize: 11 },
      axisTick: { show: false }
    },
    yAxis: {
      type: 'value', scale: true,
      axisLabel: { color: C.mute, fontSize: 11, formatter: '{value}%' },
      splitLine: { lineStyle: { color: C.line, type: 'dashed' } }
    },
    dataZoom: [{ type: 'inside' }, { type: 'slider', height: 14, bottom: 8, borderColor: 'transparent',
      fillerColor: C.filler, handleStyle: { color: C.accent } }],
    series: series.map(function (s) {
      return Object.assign({}, s, { markLine: undefined });
    }).concat([{
      name: '零轴', type: 'line', data: cats.map(function () { return 0; }), symbol: 'none',
      lineStyle: { color: C.line, width: 1, type: 'solid' }, silent: true, tooltip: { show: false }, legendHoverLink: false, z: 0
    }])
  });
}

/* ---------------- 品种分析 ---------------- */
async function renderDetail(id) {
  var V = viewOf('detail');
  $('#title').textContent = '品种分析';
  if (!id) {
    if (S.board.length) { id = S.board[0].id; } else {
      var b = await api('/api/board'); S.board = b.rows; id = b.rows[0] && b.rows[0].id;
    }
  }
  if (!id) { V.innerHTML = '<div class="card"><div class="empty">还没有行情数据</div></div>'; return; }
  S.itemId = Number(id);
  var d = await api('/api/items/' + id + '?days=' + (S.days || 45) + '&bucket=' + (S.bucket || 86400));
  S.detail = d;
  var it = d.item, a = d.analysis, b = d.board || {};
  if (!S.board || !S.board.length) {
    try { var bb = await api('/api/board'); S.board = bb.rows; } catch (e) { console.warn('品种列表不可用', e); }
  }
  var opts = (S.board || []).map(function (x) {
    return '<option value="' + x.id + '"' + (Number(x.id) === Number(it.id) ? ' selected' : '') + '>' + esc(x.name) + '</option>';
  }).join('');
  var fc = null;
  try { fc = await api('/api/predict/' + id + '?horizon=' + (S.fh || 14)); }
  catch (e) { fc = { ok: false, error: e.message }; }

  V.innerHTML =
    '<div class="card" style="margin-bottom:14px">' +
      '<div class="row" style="justify-content:space-between">' +
        '<div class="row" style="gap:12px">' +
          icoTag(it.item_id || it.id, it.grade, 'lg') +
          '<b class="t-lg">' + esc(it.name) + '</b>' +
          '<span class="badge b-' + a.signal + '">' + esc(a.signal_label || '') + '</span>' +
        '</div>' +
        '<div class="row">' +
          '<select class="input" id="pickItem" style="width:184px" title="切换到别的品种">' + opts + '</select>' +
          '<button class="btn sm" id="btnCmp">' + (cmpHas(it.id) ? '已加入对比' : '加入对比') + '</button>' +
          '<span class="muted">综合评分</span><b class="mono amber" style="font-size:20px">' + Math.round(a.score || 0) + '</b>' +
        '</div>' +
      '</div>' +
      '<div class="grid g4 mt-12">' +
        '<div><div class="k muted t-2xs">现价</div><div class="mono num">' + num(a.price, 0) + '</div></div>' +
        '<div><div class="k muted t-2xs">建议买入</div><div class="mono up num">' + num(a.buy_ref, 0) + '</div></div>' +
        '<div><div class="k muted t-2xs">建议卖出</div><div class="mono amber num">' + num(a.sell_ref, 0) + '</div></div>' +
        '<div><div class="k muted t-2xs">预期净利率</div><div class="mono ' + cls(a.net_pct) + ' num">' + pct(a.net_pct) + '</div></div>' +
      '</div>' +
      (b && b.worth ? ('<div class="row gap-10 mt-12 items-start">' +
        worthTag(b) +
        '<span class="muted t-xs">' + esc(b.worth_note || '') + '</span>' +
      '</div>') : '') +
    '</div>' +
    styleCard(b) +
    '<div class="detail">' +
      '<div class="card"><div class="row" style="justify-content:space-between;margin-bottom:10px">' +
        '<h2 style="margin:0">价格走势</h2>' +
        '<div class="chips" id="rangeChips">' +
          klineDays().map(function (d) {
            return '<button class="chip' + ((S.days || 45) === d ? ' on' : '') + '" data-days="' + d + '">' + d + '日</button>';
          }).join('') +
        '</div>' +
      '</div><div id="kchart"></div>' +
      '<div class="muted t-xs mt-6">点一下下面那条涨跌幅柱（或任意 K 线），就能按那一天的价位自动配好一手倒卖。</div>' +
      '<div id="pickHost"></div></div>' +
      '<div class="card">' +
        '<h2>技术面</h2>' +
        '<div class="kpi three">' +
          kpi('RSI(14)', a.rsi14 == null ? '—' : a.rsi14.toFixed(1)) +
          kpi('KDJ K/D', a.kdj ? a.kdj.k.toFixed(0) + '/' + a.kdj.d.toFixed(0) : '—') +
          kpi('CCI(14)', a.cci14 == null ? '—' : a.cci14.toFixed(0)) +
          kpi('MFI(14)', a.mfi14 == null ? '—' : a.mfi14.toFixed(0)) +
          kpi('威廉 %R', a.willr14 == null ? '—' : a.willr14.toFixed(0)) +
          kpi('ROC(12)', a.roc12 == null ? '—' : pct(a.roc12)) +
          kpi('量比 5/20', a.vol_ratio == null ? '—' : a.vol_ratio.toFixed(2)) +
          kpi('资金潮 OBV', a.obv ? ((a.obv.slope > 0 ? '流入' : '流出') + (a.obv.same_dir ? '·同向' : '·背离')) : '—') +
          kpi('趋势强度', a.trend_r2 == null ? '—' : a.trend_r2.toFixed(2)) +
        '</div>' +
        '<h2 style="margin-top:12px">风险与胜率</h2>' +
        '<div class="kpi three">' +
          kpi('ATR%', a.atr_pct == null ? '—' : a.atr_pct.toFixed(2) + '%') +
          kpi('年化波动', a.vol_annual == null ? '—' : a.vol_annual.toFixed(0) + '%') +
          kpi('30日分位', a.pctile30 == null ? '—' : a.pctile30.toFixed(0) + '%') +
          kpi('30日最大回撤', a.mdd30 == null ? '—' : a.mdd30.toFixed(0) + '%') +
          kpi('低吸胜率', a.dip_win ? a.dip_win.pct.toFixed(0) + '%' : '—') +
          kpi('夏普比率', a.sharpe == null ? '—' : a.sharpe.toFixed(2)) +
        '</div>' +
        '<h2 style="margin-top:12px">关键价位</h2>' +
        '<div class="kpi three">' +
          kpi('MA20', a.ma20 == null ? '—' : num(a.ma20, 0)) +
          kpi('支撑', num(a.support, 0)) +
          kpi('阻力', num(a.resistance, 0)) +
        '</div>' +
        '<h2 style="margin-top:16px">判断依据</h2>' +
        '<ul class="reasons">' + (a.reasons || []).map(function (r) { return '<li>' + esc(r) + '</li>'; }).join('') + '</ul>' +
        '<div class="row" style="margin-top:14px">' +
          '<button class="btn primary" id="btnBuy">加入自动倒子弹</button>' +
          '<button class="btn" id="btnBack">返回看板</button>' +
        '</div>' +
      '</div>' +
    '</div>' +
    '<div class="card" style="margin-top:14px">' +
      '<div class="row between" style="margin-bottom:10px">' +
        '<h2 style="margin:0">价格预测</h2>' +
        '<div class="chips" id="fhChips">' +
          [7, 14, 30].map(function (h) {
            return '<button class="chip' + ((S.fh || 14) === h ? ' on' : '') + '" data-fh="' + h + '">' + h + '日</button>';
          }).join('') +
        '</div>' +
      '</div>' +
      '<div class="grid g2" style="align-items:start;gap:20px">' +
        '<div><div id="fchart"></div></div>' +
        '<div id="predBody"></div>' +
      '</div>' +
    '</div>' +
    '<div id="orderHost"></div>';

  V.querySelector('#rangeChips').querySelectorAll('.chip').forEach(function (c) {
    c.onclick = function () { S.days = Number(c.dataset.days); renderDetail(S.itemId); };
  });
  V.querySelector('#btnBack').onclick = function () { location.hash = '#/board'; };
  var pick = V.querySelector('#pickItem');
  if (pick) pick.onchange = function () { location.hash = '#/detail/' + pick.value; };
  var bcmp2 = V.querySelector('#btnCmp');
  if (bcmp2) bcmp2.onclick = function () {
    if (!cmpToggle(it.id)) return;
    var on = cmpHas(it.id);
    bcmp2.textContent = on ? '已加入对比' : '加入对比';
    toast(on ? '已加入对比，去「多品对比」看' : '已移出对比', 'ok');
  };
  S.itemId = it.id;
  loadWatchSet().then(function () { markWatchButtons(V); });
  var buyBtn = V.querySelector('#btnBuy');
  if (buyBtn) buyBtn.onclick = async function () {
    if (inWatch(it.id)) { toast('这个品种已经在自动倒子弹名单里了', 'ok'); return; }
    var style = (b && (b.style === 'day' || b.style === 'hold')) ? b.style : 'day';
    buyBtn.disabled = true;
    buyBtn.textContent = '加入中…';
    try {
      await addWatch(it.id, {
        style: style,
        buy: (b && b.style_buy) || a.buy_ref,
        sell: (b && b.style_sell) || a.sell_ref,
        qty: (b && b.batch) || 200,
        note: '详情页加入'
      });
      toast('已加入自动倒子弹', 'ok');
    } catch (e) {
      buyBtn.disabled = false;
      buyBtn.textContent = '加入自动倒子弹';
      toast('加入失败：' + e.message, 'err');
    }
  };
  var fhC = V.querySelector('#fhChips');
  if (fhC) fhC.querySelectorAll('.chip').forEach(function (c) {
    c.onclick = function () { S.fh = Number(c.dataset.fh); renderDetail(S.itemId); };
  });
  S.pickItem = it;
  S.pickCandles = d.candles || [];
  var pickHost = V.querySelector('#pickHost');
  if (pickHost) pickHost.innerHTML = '';
  drawChart(d.candles, it.name);
  renderForecast(fc);
}

function kpi(k, v) { return '<div><div class="k">' + k + '</div><div class="v mono">' + v + '</div></div>'; }

/* 详情页「这单怎么打」：把打法判定摊开成人能照着做的几条 */
function styleCard(b) {
  if (!b || !b.style) return '';
  var lab = b.style === 'day' ? '日抛' : (b.style === 'hold' ? '囤货' : '观望');
  var tip = b.style === 'day' ? '买完挂到离近期高点略低的价位，当天了结'
    : (b.style === 'hold' ? '跌下来分批接，等回到目标价再出，通常放几天到两周'
      : '现在的价差和位置都不够，先看着');
  var win = '';
  if (b.style !== 'watch') {
    win = '<div class="row sm" style="gap:14px;margin-top:10px;color:var(--dim)">' +
      '<span>买入时段 <b class="mono">' + esc(winText(b.buy_window_label || b.buy_window, '全天')) + '</b></span>' +
      '<span>卖出时段 <b class="mono">' + esc(winText(b.sell_window_label || b.sell_window)) + '</b></span>' +
      (b.style === 'hold' && b.hold_days ? '<span>参考持仓 <b class="mono">' + b.hold_days + ' 天</b></span>' : '') +
      '</div>';
  }
  var rs = (b.style_reasons || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('');
  return '<div class="card" style="margin-bottom:14px">' +
    '<div class="row between" style="margin-bottom:10px">' +
      '<div class="row" style="gap:10px"><h2 style="margin:0">这单怎么打</h2>' + styleTag(b) + '</div>' +
      '<span class="muted sm">' + esc(tip) + '</span>' +
    '</div>' +
    '<div class="kpi">' +
      kpi('按打法买入', b.style_buy == null ? '—' : num(b.style_buy, 0)) +
      kpi('按打法卖出', b.style_sell == null ? '—' : num(b.style_sell, 0)) +
      kpi('单批数量', b.batch ? num(b.batch, 0) + ' 发' : '—') +
      kpi('离近期最高', b.space_pct == null ? '—' : b.space_pct.toFixed(1) + '%') +
    '</div>' + win +
    (rs ? '<ul class="reasons" style="margin-top:10px">' + rs + '</ul>' : '') +
  '</div>';
}

function renderForecast(fc) {
  var V = viewOf('detail');
  var box = V.querySelector('#predBody');
  if (!box) return;
  if (!fc || fc.ok === false) {
    box.innerHTML = '<div class="empty">' + esc((fc && fc.error) || '预测暂不可用') + '</div>';
    return;
  }
  var loMin = Math.min(fc.lo_pct, 0), hiMax = Math.max(fc.hi_pct, 0);
  var pad = Math.max((hiMax - loMin) * 0.14, 1);
  var start = loMin - pad, end = hiMax + pad, span = end - start;
  var left = (fc.lo_pct - start) / span * 100;
  var width = (fc.hi_pct - fc.lo_pct) / span * 100;
  var now = (0 - start) / span * 100;

  box.innerHTML =
    '<div class="row between" style="margin-bottom:10px">' +
      '<div class="row" style="gap:8px">' + predBadge(fc.direction, fc.direction_label) +
        '<span class="mono ' + cls(fc.exp_pct) + ' num">' + pct(fc.exp_pct) + '</span>' +
      '</div>' +
      '<span class="muted sm">' + fc.horizon + ' 日 / 80% 区间</span>' +
    '</div>' +
    '<div class="band" style="margin-bottom:12px">' +
      '<div class="track">' +
        '<div class="fill" style="left:' + left.toFixed(1) + '%;width:' + Math.max(1, width).toFixed(1) + '%"></div>' +
        '<div class="now" style="left:' + now.toFixed(1) + '%"></div>' +
      '</div>' +
      '<div class="row between sm muted"><span class="mono">' + pct(fc.lo_pct) + '</span>' +
        '<span>现价 ' + num(fc.price, 0) + '</span>' +
        '<span class="mono">' + pct(fc.hi_pct) + '</span></div>' +
    '</div>' +
    '<div class="kpi three">' +
      kpi('目标价', num(fc.target, 0)) +
      kpi('置信度', (fc.confidence || 0).toFixed(0) + '%') +
      kpi('拟合 R²', fc.r2 == null ? '—' : fc.r2.toFixed(2)) +
    '</div>' +
    '<div class="hint" style="margin-top:10px">' + esc(fc.basis || '') +
      '　当前价相对 20 日均价 ' + pct(fc.deviation_pct, 2) +
      '，日均波动 ' + (fc.sigma_day_pct || 0).toFixed(2) + '%</div>' +
    '<div class="hint">预测只做参考：价格主要跟随公开报价页成交，突发活动或版本改动会让任何模型失准。</div>';
  drawForecast(fc);
}

function drawForecast(fc) {
  var el = $('#fchart');
  if (!el || !window.echarts || !fc || !fc.ok) return;
  if (S.fchart) { S.fchart.dispose(); S.fchart = null; }
  S.fchart = echarts.init(el);
  var pts = fc.points || [];
  var cat = pts.map(function (p) {
    var t = new Date(p.t * 1000);
    return (t.getMonth() + 1) + '/' + t.getDate();
  });
  var base = pts.map(function (p) { return p.lo; });
  var diff = pts.map(function (p) { return Number((p.hi - p.lo).toFixed(2)); });
  var mid = pts.map(function (p) { return p.mid; });
  S.fchart.setOption({
    backgroundColor: 'transparent',
    animation: false,
    grid: { left: 52, right: 14, top: 16, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: C.panel, borderColor: C.line, textStyle: { color: C.fg, fontSize: 12 },
      formatter: function (ps) {
        if (!ps || !ps.length) return '';
        var i = ps[0].dataIndex, p = pts[i] || {};
        return '<b>' + cat[i] + '</b><br/>中位 ' + num(p.mid, 0) + '<br/>区间 ' + num(p.lo, 0) + ' – ' + num(p.hi, 0);
      }
    },
    xAxis: {
      type: 'category', data: cat, boundaryGap: false,
      axisLine: { lineStyle: { color: C.line } },
      axisLabel: { color: C.mute, fontSize: 10 }
    },
    yAxis: {
      scale: true, position: 'left',
      axisLabel: { color: C.mute, fontSize: 10 },
      splitLine: { lineStyle: { color: C.grid } }
    },
    series: [
      { name: '下沿', type: 'line', data: base, stack: 'band', symbol: 'none',
        lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 }, z: 1 },
      { name: '80% 区间', type: 'line', data: diff, stack: 'band', symbol: 'none',
        lineStyle: { opacity: 0 }, areaStyle: { color: C.band }, z: 1 },
      { name: '预测中位', type: 'line', data: mid, smooth: true, symbol: 'circle', symbolSize: 4,
        lineStyle: { width: 2, color: C.accent, type: 'dashed' }, itemStyle: { color: C.accent }, z: 3 }
    ]
  });
}

function openOrder(it, a) {
  var host = $('#orderHost');
  if (!host) return;
  host.innerHTML = '<div class="card" style="margin-top:14px"><h2>下单</h2><div id="orderBox"></div></div>';
  var box = $('#orderBox');
  box.innerHTML =
    '<div class="grid g4" style="align-items:end">' +
      '<label class="field"><span class="lab">数量（发）</span><input class="input mono" id="oQty" value="60"></label>' +
      '<label class="field"><span class="lab">买入价</span><input class="input mono" id="oPrice" value="' + Math.round(a.buy_ref || a.price) + '"></label>' +
      '<label class="field"><span class="lab">目标卖价</span><input class="input mono" id="oTarget" value="' + Math.round(a.sell_ref || a.price * 1.1) + '"></label>' +
      '<div class="row"><button class="btn primary" id="oGo">提交买单</button><span class="muted" id="oHint"></span></div>' +
    '</div>';
  $('#oGo').onclick = async function () {
    var qty = Number($('#oQty').value), price = Number($('#oPrice').value), target = Number($('#oTarget').value);
    if (!qty || !price) { toast('数量和价格要填', 'err'); return; }
    try {
      var r = await api('/api/flip/buy', { method: 'POST', body: JSON.stringify({ item_id: it.id, qty: qty, price: price, target: target }) });
      if (r.ok) { toast('买入成功 ' + qty + ' 发 @ ' + money(r.filled_price), 'ok'); loadHud(); }
      else { toast('买入失败：' + (r.error || ''), 'err'); }
    } catch (e) { toast('买入失败：' + e.message, 'err'); }
  };
}

function drawChart(candles, name) {
  var V = viewOf('detail');
  var el = V.querySelector('#kchart');
  if (!el || !window.echarts) return;
  if (S.chart) { S.chart.dispose(); S.chart = null; }
  S.chart = echarts.init(el);
  candles = candles || [];
  var cat = [], k = [], vol = [], raw = [];
  var daily = (S.bucket || 86400) >= 86400;
  candles.forEach(function (c) {
    var t = new Date((c.t || c.ts) * 1000);
    var lab = (t.getMonth() + 1) + '/' + t.getDate() +
      (daily ? '' : ' ' + String(t.getHours()).padStart(2, '0') + ':00');
    cat.push(lab);
    k.push([c.o, c.c, c.l, c.h].map(function (x) { return Number(Number(x || 0).toFixed(1)); }));
    vol.push(Number((((c.c - c.o) / (c.o || 1)) * 100).toFixed(2)));
    raw.push(c);
  });
  function ma(n) {
    var out = [];
    for (var i = 0; i < candles.length; i++) {
      if (i < n - 1) { out.push('-'); continue; }
      var s = 0; for (var j = 0; j < n; j++) s += Number(candles[i - j].c);
      out.push(Number((s / n).toFixed(1)));
    }
    return out;
  }
  S.chart.setOption({
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis', axisPointer: { type: 'cross' }, backgroundColor: C.panel, borderColor: C.line,
      textStyle: { color: C.fg, fontSize: 12 },
      formatter: function (ps) {
        if (!ps || !ps.length) return '';
        var i = ps[0].dataIndex, c = raw[i] || {};
        var chg = c.o ? ((c.c - c.o) / c.o * 100) : 0;
        var out = '<b>' + cat[i] + '</b><br/>';
        out += '开 ' + num(c.o, 0) + '　高 ' + num(c.h, 0) + '<br/>';
        out += '低 ' + num(c.l, 0) + '　收 ' + num(c.c, 0) + '<br/>';
        out += '涨跌 <b class="' + (chg >= 0 ? 'up' : 'down') + '">' + (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%</b>';
        out += '　样本 ' + (c.n || 0);
        return out;
      }
    },
    legend: { data: ['MA5', 'MA10', 'MA20'], right: 8, top: 0, textStyle: { color: C.mute, fontSize: 11 }, itemWidth: 14, itemHeight: 8 },
    grid: [{ left: 58, right: 18, top: 28, height: '56%' }, { left: 58, right: 18, top: '68%', height: '14%' }],
    xAxis: [
      { type: 'category', data: cat, boundaryGap: true, axisLine: { lineStyle: { color: C.line } }, axisLabel: { color: C.mute, fontSize: 10 }, splitLine: { show: false } },
      { type: 'category', gridIndex: 1, data: cat, axisLabel: { show: false }, axisLine: { lineStyle: { color: C.line } } }
    ],
    yAxis: [
      { scale: true, position: 'left', axisLabel: { color: C.mute, fontSize: 10 }, splitLine: { lineStyle: { color: C.grid } } },
      { scale: true, gridIndex: 1, splitNumber: 2, axisLabel: { color: C.mute, fontSize: 9, formatter: '{value}%' }, splitLine: { show: false } }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], bottom: 4, height: 16, start: 0, end: 100,
        borderColor: C.line, backgroundColor: C.panel2, fillerColor: C.filler,
        handleStyle: { color: C.accent }, textStyle: { color: C.mute, fontSize: 10 }, dataBackground: { lineStyle: { color: C.line }, areaStyle: { color: C.grid } } }
    ],
    series: [
      { name: name, type: 'candlestick', data: k, barMaxWidth: 14,
        itemStyle: { color: C.up, color0: C.down, borderColor: C.up, borderColor0: C.down } },
      { name: 'MA5', type: 'line', data: ma(5), smooth: true, showSymbol: false, lineStyle: { width: 1, color: C.blue } },
      { name: 'MA10', type: 'line', data: ma(10), smooth: true, showSymbol: false, lineStyle: { width: 1, color: C.accent } },
      { name: 'MA20', type: 'line', data: ma(20), smooth: true, showSymbol: false, lineStyle: { width: 1, color: C.purple } },
      { name: '涨跌幅', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: vol, barMaxWidth: 14,
        itemStyle: { color: function (pp) {
          return (pp.data >= 0) ? C.upBar : C.downBar;
        } } }
    ]
  });
  // 点副图任意位置都算命中（不再要求正好点在柱子上）
  var zr = S.chart.getZr();
  if (zr) {
    zr.on('click', function (e) {
      var p = [e.offsetX, e.offsetY];
      if (!S.chart.containPixel({ gridIndex: 1 }, p)) return;
      var idx = S.chart.convertFromPixel({ xAxisIndex: 0 }, p[0]);
      if (idx === null || idx === undefined || isNaN(idx)) return;
      idx = Math.round(idx);
      if (idx >= 0 && idx < (S.pickCandles || []).length) pickOnChart(idx);
    });
  }
  window.addEventListener('resize', function () { if (S.chart) S.chart.resize(); });
}

/* 点选涨跌幅柱 → 用那一天的价位自动配一手倒卖 */
function pickOnChart(idx) {
  var cs = S.pickCandles || [], it = S.pickItem || {}, c = cs[idx];
  var host = $('#pickHost');
  if (!host || !c) return;
  var lo = Number(c.l || c.c || 0), hi = Number(c.h || c.c || 0), close = Number(c.c || 0);
  if (lo <= 0) return;
  var buy = Math.max(1, Math.round(lo));
  var sell = Math.max(buy + 1, Math.round(hi * 0.97));
  var gross = (sell - buy) / buy * 100;
  var net = gross - 5;
  var chg = c.o ? (close - c.o) / c.o * 100 : 0;
  var qty = Math.max(10, Math.min(180, Math.floor(600000 / 5 / buy)));
  var dt = new Date((c.t || 0) * 1000);
  var lab = (dt.getMonth() + 1) + '/' + dt.getDate();
  host.innerHTML =
    '<div class="card" style="margin-top:12px;background:var(--panel-2)">' +
      '<div class="row between" style="margin-bottom:8px">' +
        '<b>' + lab + ' 这一天 · 自动配一手</b>' +
        '<span class="muted t-xs">当日 ' + pct(chg) + '　高 ' + num(hi, 0) + '　低 ' + num(lo, 0) + '</span>' +
      '</div>' +
      '<div class="kpi three">' +
        kpi('买入价', num(buy, 0)) +
        kpi('挂卖价', num(sell, 0)) +
        kpi('毛利/发', pct(gross)) +
        kpi('净利/发', pct(net)) +
        kpi('这批净利', money(net / 100 * buy * qty, 0)) +
        kpi('空间', pct(gross, 1)) +
      '</div>' +
      (net <= 0 ? '<div class="muted down t-xs mt-8">' +
        '这天波幅只有 ' + gross.toFixed(1) + '%，扣掉 5% 手续费是亏的 —— 换一天点，或者把挂卖价往上抬。' +
        '</div>' : '') +
      '<div class="row" style="margin-top:10px;gap:10px">' +
        '<label class="field" style="max-width:120px"><span class="lab">数量</span>' +
          '<input class="input mono" id="pickQty" value="' + qty + '"></label>' +
        '<button class="btn primary" id="pickBuy">按这个价开仓</button>' +
        '<button class="btn" id="pickApply">' + (net > 0 ? '把这个空间设为门槛' : '仍按这天设门槛') + '</button>' +
      '</div>' +
      '<div class="muted t-2xs mt-6">开仓后按 ' + num(sell, 0) + ' 挂卖；门槛会写进「参数设置 → 打法策略 → 日抛空间门槛」。</div>' +
    '</div>';
  var q = $('#pickQty');
  $('#pickBuy').onclick = async function () {
    var n = Math.max(1, parseInt(q.value, 10) || 0);
    this.disabled = true;
    try {
      var res = await api('/api/flip/buy', { method: 'POST', body: JSON.stringify({
        item_id: it.id, qty: n, price: buy, target: sell, style: 'day', note: '图上点选开仓'
      }) });
      if (res.ok) { toast('买入成功 ' + n + ' 发 @ ' + money(res.filled_price), 'ok'); loadHud(); }
      else toast('买入失败：' + (res.error || ''), 'err');
    } catch (e) {
      toast('买入失败：' + e.message, 'err');
    }
    this.disabled = false;
  };
  $('#pickApply').onclick = async function () {
    this.disabled = true;
    try {
      var res = await api('/api/strategy/pick', { method: 'POST', body: JSON.stringify({
        item_id: it.id, ts: c.t, buy: buy, sell: sell,
        qty: Math.max(1, parseInt(q.value, 10) || 0), pct: gross
      }) });
      if (res.ok) toast('日抛空间门槛已设为 ' + res.space_pct + '%（净利 ' + res.net_pct + '%）', 'ok');
      else toast('设置失败：' + (res.error || ''), 'err');
    } catch (e) {
      toast('设置失败：' + e.message, 'err');
    }
    this.disabled = false;
  };
}

/* ---------------- 持仓 ---------------- */
async function renderHold() {
  var V = viewOf('hold');
  $('#title').textContent = '持仓与成交';
  var a = await api('/api/account');
  var t = await api('/api/trades?limit=80');
  S.account = a;
  var pos = a.positions.map(function (p) {
    return '<tr>' +
      '<td class="l">' + esc(p.name) + '</td>' +
      '<td class="mono">' + num(p.qty, 0) + '</td>' +
      '<td class="mono">' + num(p.avg_cost, 0) + '</td>' +
      '<td class="mono">' + num(p.price, 0) + '</td>' +
      '<td class="mono amber">' + num(p.target, 0) + '</td>' +
      '<td class="mono ' + cls(p.float_pnl) + '">' + money(p.float_pnl) + '</td>' +
      '<td class="mono ' + cls(p.pnl_pct) + '">' + pct(p.pnl_pct, 2) + '</td>' +
      '<td><button class="btn sm" data-sell="' + p.item_id + '" data-qty="' + p.qty + '">卖出</button></td>' +
      '</tr>';
  }).join('');

  var tr = t.rows.map(function (r) {
    return '<tr>' +
      '<td class="l mono" style="color:var(--dim)">' + new Date(r.ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) + '</td>' +
      '<td class="l">' + esc(r.name || ('#' + r.item_id)) + '</td>' +
      '<td class="' + (r.side === 'buy' ? 'up' : 'down') + '">' + (r.side === 'buy' ? '买入' : '卖出') + '</td>' +
      '<td class="mono">' + num(r.qty, 0) + '</td>' +
      '<td class="mono">' + num(r.price, 0) + '</td>' +
      '<td class="mono">' + num(r.fee, 0) + '</td>' +
      '<td class="mono ' + cls(r.pnl) + '">' + (r.pnl == null ? '—' : money(r.pnl)) + '</td>' +
      '<td class="muted">' + esc(r.mode || '') + '</td>' +
      '</tr>';
  }).join('');

  V.innerHTML =
    '<div class="grid g4" style="margin-bottom:14px">' +
      statCard('可用余额', money(a.balance), '', '初始 ' + money(a.start_balance)) +
      statCard('总权益', money(a.equity), 'amber', '余额 + 持仓市值') +
      statCard('浮动盈亏', money(a.float_pnl), cls(a.float_pnl), '未平仓') +
      statCard('已实现盈亏', money(a.realized_pnl), cls(a.realized_pnl), '已落袋（含税）') +
    '</div>' +
    '<div class="card" style="margin-bottom:14px"><h2>当前持仓</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">品种</th><th>数量</th><th>成本</th><th>现价</th><th>目标价</th><th>浮动盈亏</th><th>收益率</th><th></th></tr></thead>' +
      '<tbody>' + (pos || '<tr><td colspan="8" class="empty">暂无持仓</td></tr>') + '</tbody></table></div>' +
    '</div>' +
    '<div class="card"><h2>成交记录</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">时间</th><th class="l">品种</th><th>方向</th><th>数量</th><th>价格</th><th>手续费</th><th>盈亏</th><th>模式</th></tr></thead>' +
      '<tbody>' + (tr || '<tr><td colspan="8" class="empty">还没有成交</td></tr>') + '</tbody></table></div>' +
    '</div>';

  V.querySelectorAll('[data-sell]').forEach(function (el) {
    el.onclick = async function () {
      var id = Number(el.dataset.sell), qty = Number(el.dataset.qty);
      var row = S.board.find(function (r) { return r.id === id; }) || {};
      var price = row.price || 0;
      if (!confirm('按现价 ' + money(price) + ' 卖出 ' + qty + ' 发？')) return;
      try {
        var r = await api('/api/flip/sell', { method: 'POST', body: JSON.stringify({ item_id: id, qty: qty, price: price }) });
        toast(r.ok ? '卖出成功，盈亏 ' + money(r.pnl) : ('失败：' + (r.error || '')), r.ok ? 'ok' : 'err');
        loadHud(); if (r.ok) renderHold();
      } catch (e) { toast('失败：' + e.message, 'err'); }
    };
  });
}

/* ---------------- 特勤处 ---------------- */
/* 特勤处制造：HTML 与事件绑定拆开，供制造页与流程编排页共用 */
function craftHead() {
  return '<div class="row between" style="margin:0 2px 10px;align-items:baseline">' +
    '<h2 style="margin:0">特勤处制造</h2>' +
    '<span class="muted t-xs">与「排产最优配方」「完工入仓」积木共用同一份配方、材料价与队列</span></div>';
}

function craftSlotInfo(r) {
  var miss = r.missing_materials || [];
  var lack = miss.length
    ? '<span class="down">材料价缺失：' + esc(miss.join('、')) + '</span>'
    : '<span class="up">材料价齐全</span>';
  return '产出 ' + num(r.out_qty, 0) + ' 发 · 耗时 ' + r.minutes + '′ · 成本 ' + money(r.cost) +
    ' · 利润 ' + money(r.profit) + ' · ' + lack;
}

function craftSlotsHtml(d) {
  var rows = d.rows || [];
  var cards = (d.slots || []).map(function (s) {
    var no = ('0' + s.slot).slice(-2);
    var avail = rows.filter(function (r) { return r.dept === s.dept && !r.excluded; });
    if (s.busy && s.job) {
      var j = s.job;
      var pct = Math.max(2, Math.round((s.progress || 0) * 100));
      return '<div class="slot-card busy">' +
        '<div class="slot-h"><span class="slot-no">' + no + '</span><span class="badge b-buy">生产中</span></div>' +
        '<div class="slot-name">' + esc(s.dept_name) + '</div>' +
        '<div class="muted t-2xs">' + esc(j.item_name) + ' · ' + num(j.qty, 0) + ' 件</div>' +
        '<div class="bar"><i style="width:' + pct + '%"></i></div>' +
        '<div class="muted t-2xs">剩余 ' + esc(s.left_text || '') + ' · 成本 ' + money(j.cost) + '</div>' +
        '</div>';
    }
    var opts = avail.map(function (r) {
      return '<option value="' + esc(r.id) + '">' + esc(r.name) + '（' + num(r.out_qty, 0) + ' / ' +
        r.minutes + '′ / ' + r.roi_pct.toFixed(0) + '%）</option>';
    }).join('');
    var first = avail[0] || {};
    return '<div class="slot-card">' +
      '<div class="slot-h"><span class="slot-no">' + no + '</span><span class="badge b-hold">空闲</span></div>' +
      '<div class="slot-name">' + esc(s.dept_name) + '<span class="muted t-2xs" style="margin-left:6px">' + esc(s.kind) + '</span></div>' +
      '<select class="input sm" data-slot-pick="' + esc(s.dept) + '"' + (avail.length ? '' : ' disabled') + '>' + opts + '</select>' +
      '<div class="muted t-2xs" data-slot-info="' + esc(s.dept) + '">' +
        (first.id ? craftSlotInfo(first) : '这一台没有可造配方') + '</div>' +
      '<button class="btn sm primary" data-slot-go="' + esc(s.dept) + '"' + (avail.length ? '' : ' disabled') + '>开工</button>' +
      '</div>';
  }).join('');
  return '<div class="card" style="margin-bottom:14px">' +
    '<div class="row between"><h2 style="margin:0">四个制造台</h2>' +
      '<span class="muted t-xs">技术中心造子弹、工作台造零件、制药台造药剂、防具台造护甲；各自选品、各自倒计时</span></div>' +
    '<div class="grid g4" style="margin-top:12px;gap:12px">' + cards + '</div>' +
    '</div>';
}

function craftHtml(d) {
  var maxRoi = Math.max.apply(null, d.rows.map(function (r) { return r.roi_pct; }).concat([1]));

  var mats = d.materials.map(function (m) {
    return '<label class="field" style="margin:0"><span class="lab">' + esc(m.name) + '</span>' +
      '<input class="input mono" data-mat="' + esc(m.name) + '" value="' + m.unit_price + '"></label>';
  }).join('');

  var rows = d.rows.map(function (r) {
    var w = Math.max(3, Math.min(100, r.roi_pct / maxRoi * 100));
    var inPlan = d.plan.indexOf(r.id) >= 0;
    return '<tr>' +
      '<td class="l"><div class="name">' + esc(r.name) + (inPlan ? '<span class="badge b-strong_buy">计划中</span>' : '') +
        (r.excluded ? '<span class="badge b-sell">已排除</span>' : '') + '</div>' +
        '<div class="muted t-2xs">' + esc(r.note || '') + '</div></td>' +
      '<td>' + esc(r.dept_name) + '</td>' +
      '<td class="mono">' + num(r.out_qty, 0) + '</td>' +
      '<td class="mono">' + r.minutes + '′</td>' +
      '<td class="mono">' + money(r.cost) + '</td>' +
      '<td class="mono">' + money(r.revenue) + '</td>' +
      '<td class="mono up">' + money(r.profit) + '</td>' +
      '<td><div class="row" style="gap:7px;justify-content:flex-end"><div class="bar"><i style="width:' + w + '%"></i></div>' +
        '<span class="mono" style="width:44px">' + r.roi_pct.toFixed(1) + '%</span></div></td>' +
      '<td class="mono">' + money(r.profit_per_hour) + '</td>' +
      '<td><div class="row gap-6" style="justify-content:flex-end">' +
        '<button class="btn sm" data-start="' + r.id + '">排产</button>' +
        '<button class="btn sm" data-excl="' + r.id + '" data-on="' + (r.excluded ? '0' : '1') + '">' +
          (r.excluded ? '恢复' : '排除') + '</button></div></td>' +
      '</tr>';
  }).join('');

  var deptName = {};
  (d.depts || []).forEach(function (x) { deptName[x.key] = x.name; });
  var jobs = (d.jobs || []).map(function (j) {
    var left = j.finish_at ? Math.max(0, Math.round((j.finish_at - Date.now() / 1000) / 60)) : 0;
    var st = j.status === 'done'
      ? '<span class="badge b-buy">已完成</span>'
      : (j.status === 'running'
        ? '<span class="badge b-hold">生产中 · 剩 ' + left + ' 分</span>'
        : '<span class="badge b-sell">已取消</span>');
    return '<tr><td class="l">' + esc(j.item_name) + '</td>' +
      '<td>' + esc(deptName[j.dept] || '—') + '</td>' +
      '<td class="mono">' + j.qty + '</td>' +
      '<td class="mono">' + money(j.cost) + '</td>' +
      '<td>' + st + '</td></tr>';
  }).join('');

  var live = !!d.live;
  var liveBar =
    '<div class="card" style="margin-bottom:14px"><div class="row between">' +
      '<div><span class="badge ' + (live ? 'b-sell' : 'b-hold') + '">' + (live ? '真机制造' : '模拟盘') + '</span> ' +
      '<span class="muted">' + (live ? '排产会按标定坐标在游戏里真实点击，全程受风控约束' : '只记账、不开游戏；要真机制造点右边开关') + '</span></div>' +
      '<button class="btn sm" id="btnCraftLive">' + (live ? '切回模拟盘' : '开启真机制造') + '</button>' +
    '</div></div>';

  return liveBar +
    '<div class="grid g3" style="margin-bottom:14px">' +
      statCard('可造配方', d.rows.length, 'amber', '按 ROI 排序') +
      statCard('自动排产', d.plan.length + ' 台', 'up', '空着的台各挑一条时薪最高的') +
      statCard('在制批次', (d.jobs || []).filter(function (j) { return j.status === 'running'; }).length, '', '完成后自动入仓') +
    '</div>' +
    craftSlotsHtml(d) +
    '<div class="card" style="margin-bottom:14px"><h2>材料单价（改完立刻重算利润）</h2>' +
      '<div class="grid g3" style="gap:12px">' + mats + '</div>' +
      '<div class="row" style="margin-top:8px"><button class="btn primary" id="saveMats">保存材料价</button>' +
      '<button class="btn" id="runCraft">立即排产一轮</button></div>' +
    '</div>' +
    '<div class="card" style="margin-bottom:14px"><h2>配方利润表</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
        '<th class="l">配方</th><th>制造台</th><th>单批产量</th><th>耗时</th><th>材料成本</th><th>产出价值</th><th>净利润</th><th>ROI</th><th>每小时</th><th></th>' +
      '</tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '</div>' +
    '<div class="card"><h2>制造队列</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">产出</th><th>制造台</th><th>数量</th><th>成本</th><th>状态</th></tr></thead>' +
      '<tbody>' + (jobs || '<tr><td colspan="5" class="empty">没有制造任务</td></tr>') + '</tbody></table></div>' +
    '</div>';
}

function craftBind(d, root) {
  var V = viewOf('flows');
  root = root || V;
  if (!root) return;
  var live = !!d.live;
  var q = function (sel) { return root.querySelector(sel); };
  var refresh = function () { return root.id === 'craftHost' ? renderCraft({ inline: true }) : renderCraft(); };

  var btnLive = q('#btnCraftLive');
  if (btnLive) btnLive.onclick = async function () {
    var next = !live;
    if (next && !confirm('开启后特勤处排产会在游戏窗口里真实点击。确认游戏已开、界面已标定？')) return;
    try {
      await api('/api/settings', { method: 'PATCH', body: JSON.stringify({ craft: { live: next } }) });
      toast(next ? '已开启真机制造' : '已切回模拟盘', 'ok');
      refresh();
    } catch (e) { toast('切换失败：' + e.message, 'err'); }
  };

  var saveMats = q('#saveMats');
  if (saveMats) saveMats.onclick = async function () {
    var inputs = root.querySelectorAll('[data-mat]');
    try {
      for (var i = 0; i < inputs.length; i++) {
        await api('/api/materials', { method: 'POST', body: JSON.stringify({ name: inputs[i].dataset.mat, unit_price: Number(inputs[i].value) }) });
      }
      toast('材料价已保存，利润已重算', 'ok');
      refresh();
    } catch (e) { toast('保存失败：' + e.message, 'err'); }
  };

  var runCraft = q('#runCraft');
  if (runCraft) runCraft.onclick = async function () {
    try { var r = await api('/api/craft/run', { method: 'POST' }); toast(r.message || '已排产', 'ok'); refresh(); }
    catch (e) { toast('失败：' + e.message, 'err'); }
  };

  root.querySelectorAll('[data-slot-pick]').forEach(function (sel) {
    sel.onchange = function () {
      var info = root.querySelector('[data-slot-info="' + sel.dataset.slotPick + '"]');
      var row = (d.rows || []).filter(function (r) { return r.id === sel.value; })[0];
      if (info && row) info.innerHTML = craftSlotInfo(row);
    };
  });

  root.querySelectorAll('[data-slot-go]').forEach(function (el) {
    el.onclick = async function () {
      var dept = el.dataset.slotGo;
      var sel = root.querySelector('[data-slot-pick="' + dept + '"]');
      if (!sel) return;
      el.disabled = true;
      try {
        var r = await api('/api/craft/start', { method: 'POST', body: JSON.stringify({ recipe_id: sel.value, dept: dept }) });
        toast(r.ok ? ((r.dept_name || dept) + ' 开工，成本 ' + money(r.cost)) : ('没开工：' + (r.error || '')), r.ok ? 'ok' : 'err');
        if (r.ok) refresh();
      } catch (e) { toast('开工失败：' + e.message, 'err'); }
      finally { el.disabled = false; }
    };
  });

  root.querySelectorAll('[data-excl]').forEach(function (el) {
    el.onclick = async function () {
      var on = el.dataset.on === '1';
      el.disabled = true;
      try {
        var r = await api('/api/craft/exclude', { method: 'POST', body: JSON.stringify({ recipe_id: el.dataset.excl, on: on }) });
        toast(r.ok ? (on ? '已排除，之后不会自动排它' : '已恢复') : ('失败：' + (r.error || '')), r.ok ? 'ok' : 'err');
        if (r.ok) refresh();
      } catch (e) { toast('失败：' + e.message, 'err'); }
      finally { el.disabled = false; }
    };
  });

  root.querySelectorAll('[data-start]').forEach(function (el) {
    el.onclick = async function () {
      try {
        var r = await api('/api/craft/start', { method: 'POST', body: JSON.stringify({ recipe_id: el.dataset.start }) });
        toast(r.ok ? '已排产，成本 ' + money(r.cost) : ('失败：' + (r.error || '')), r.ok ? 'ok' : 'err');
        if (r.ok) refresh();
      } catch (e) { toast('失败：' + e.message, 'err'); }
    };
  });
}

async function renderCraft(opts) {
  var V = viewOf('craft');
  opts = opts || {};
  if (!opts.inline) $('#title').textContent = '特勤处制造';
  var d = await api('/api/craft');
  S.craft = d;
  var root = opts.inline ? viewOf('flows').querySelector('#craftHost') : V;
  if (!root) return;
  root.innerHTML = (opts.inline ? craftHead() : '') + craftHtml(d);
  craftBind(d, root);
}

/* 流程编排页底部的制造区：有缓存就直接画，没缓存就拉一次 */
function craftMount() {
  var V = viewOf('flows');
  var host = V.querySelector('#craftHost');
  if (!host) return;
  if (S.craft) {
    host.innerHTML = craftHead() + craftHtml(S.craft);
    craftBind(S.craft, host);
  } else {
    api('/api/craft').then(function (d) {
      S.craft = d;
      if (!document.body.contains(host)) return;
      host.innerHTML = craftHead() + craftHtml(d);
      craftBind(d, host);
    }).catch(function (e) {
      host.innerHTML = '<div class="card"><div class="empty">制造区加载失败：' + esc((e && e.message) || e) + '</div></div>';
    });
  }
}

/* ---------------- 任务 ---------------- */
/* ---------------- 自动任务（Scratch 风三栏：积木 / 脚本 / 舞台） ---------------- */
var JOB_CATS = [
  { key: 'data', name: '数据', color: '#ff8c1a' },
  { key: 'trade', name: '交易', color: '#4c97ff' },
  { key: 'craft', name: '制造', color: '#9966ff' },
  { key: 'daily', name: '日常', color: '#59c059' },
  { key: 'sys', name: '系统', color: '#ffab19' }
];
var JOB_META = {
  market: { cat: 'data', color: '#ff8c1a', label: '抓行情', desc: '读公开报价页，刷新 62 个品种的价格与信号' },
  predict: { cat: 'data', color: '#ff8c1a', label: '算预测', desc: '按 7/14 天重算趋势、区间与置信度' },
  flip: { cat: 'trade', color: '#4c97ff', label: '倒卖循环', desc: '按评分买入候选，到目标价止盈、跌破成本止损' },
  craft: { cat: 'craft', color: '#9966ff', label: '特勤处排产', desc: '按 ROI 从高到低填满空槽位' },
  settle: { cat: 'craft', color: '#9966ff', label: '完工入仓', desc: '把到点的制造批次收进持仓' },
  daily: { cat: 'daily', color: '#59c059', label: '领每日奖励', desc: '上线奖励领取，避开整点随机延后' },
  guard: { cat: 'sys', color: '#ffab19', label: '风控巡检', desc: '检查活跃时段、预算与长休息，必要时停机' },
  flows: { cat: 'sys', color: '#ff6680', label: '积木流程', desc: '把到点的自定义流程从头跑一遍' }
};
function jobInterval(id, cfg) {
  var s = (cfg && cfg.scheduler) || {};
  var m = (cfg && cfg.market) || {};
  if (id === 'market') return (m.poll_minutes || 10) + ' 分钟';
  if (id === 'predict') return (s.predict_interval_minutes || 20) + ' 分钟';
  if (id === 'flip') return (s.flip_interval_minutes || 15) + ' 分钟';
  if (id === 'craft') return (s.craft_interval_minutes || 30) + ' 分钟';
  if (id === 'settle') return (s.settle_seconds || 60) + ' 秒';
  if (id === 'guard') return (s.guard_check_seconds || 120) + ' 秒';
  if (id === 'flows') return '每 45 秒巡检';
  if (id === 'daily') return '每天 ' + ((cfg && cfg.daily && cfg.daily.claim_time) || '09:10');
  return '按调度';
}
function scrIco(kind) {
  if (kind === 'flag') return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6.5 3.4v17.2M6.5 4.6h10.8l-2.3 4.1 2.3 4.1H6.5"/></svg>';
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.2"/></svg>';
}

function watchCard(watch) {
  var rows = watch.rows || [];
  var body = rows.map(function (w) {
    var st = w.to_sell ? '<span class="badge b-st-hold">到价可卖</span>'
           : w.to_buy ? '<span class="badge b-st-day">到价可买</span>'
           : '<span class="badge b-hold">等价位</span>';
    return '<tr>' +
      '<td class="l">' + esc(w.name) + '</td>' +
      '<td>' + styleTag(w) + '</td>' +
      '<td class="mono">' + num(w.buy, 0) + '</td>' +
      '<td class="mono amber">' + num(w.sell, 0) + '</td>' +
      '<td class="mono">' + num(w.qty, 0) + '</td>' +
      '<td class="mono">' + num(w.price, 0) + '</td>' +
      '<td>' + st + (w.last_action ? '<div class="muted t-2xs">' + esc(w.last_action) + '</div>' : '') + '</td>' +
      '<td><button class="btn sm danger" data-wdel="' + w.item_id + '">移除</button></td>' +
      '</tr>';
  }).join('');
  return '<div class="card" style="margin-bottom:14px">' +
    '<div class="row between" style="margin-bottom:10px">' +
      '<h2 style="margin:0">自动倒子弹名单</h2>' +
      '<div class="row">' +
        '<span class="muted t-xs">' + rows.length + ' 个品种 · 每 60 秒看一遍行情</span>' +
        '<button class="btn sm primary" id="watchRun" style="margin-left:8px">跑一轮</button>' +
      '</div>' +
    '</div>' +
    (rows.length
      ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">品种</th><th>打法</th><th>买入价</th><th>卖出价</th><th>数量</th><th>现价</th><th>状态</th><th></th></tr></thead><tbody>' + body + '</tbody></table></div>'
      : '<div class="empty">还没有名单。到「品种分析」页点「加入自动倒子弹」，这里就会出现并按时自动买卖。</div>') +
    '</div>';
}

async function renderTasks(useCache) {
  var V = viewOf('tasks');
  $('#title').textContent = '自动任务';
  var d, cfg = null, runs = { rows: [] };
  if (!useCache || !S.taskCache) {
    d = await api('/api/tasks');
    try { cfg = (await api('/api/settings')).config; } catch (e) {}
    try { runs = await api('/api/runs?limit=80'); } catch (e) {}
    S.taskCache = { d: d, cfg: cfg, runs: runs, ts: Date.now() };
  } else {
    d = S.taskCache.d; cfg = S.taskCache.cfg; runs = S.taskCache.runs;
  }
  S.tasks = d;
  var watch = { rows: [] };
  try { watch = await api('/api/watch'); } catch (e) { /* 名单拉不到不影响任务页 */ }
  var jobs = d.scheduler || [];
  if (!jobs.length) {
    V.innerHTML = '<div class="card"><h2>调度器未启动</h2>' +
      '<div class="empty">用 start.bat 启动后，内置任务会按周期自动运行，这里会显示积木与运行状态。</div></div>';
    return;
  }

  if (!S.scrSel || !jobs.some(function (j) { return j.id === S.scrSel; })) S.scrSel = jobs[0].id;
  var sel = jobs.filter(function (j) { return j.id === S.scrSel; })[0] || jobs[0];
  var meta = JOB_META[sel.id] || { cat: 'sys', color: '#ffab19', label: sel.name, desc: '执行该任务' };

  var pal = JOB_CATS.map(function (cat) {
    var list = jobs.filter(function (j) { return (JOB_META[j.id] || {}).cat === cat.key; });
    if (!list.length) return '';
    return '<div class="scr-cat" style="--c:' + cat.color + '"><i></i>' + cat.name + '</div>' +
      list.map(function (j) {
        var m = JOB_META[j.id] || {};
        return '<button class="scr-blk' + (j.id === sel.id ? ' on' : '') + '" data-pick="' + esc(j.id) + '" style="--c:' + (m.color || cat.color) + '">' +
          esc(m.label || j.name) + '<small>' + esc(m.desc || jobInterval(j.id, cfg)) + '</small></button>';
      }).join('');
  }).join('');

  var stack =
    '<div class="scr-b hat" style="--c:' + meta.color + '">当「' + esc(meta.label || sel.name) + '」被触发</div>' +
    '<div class="scr-b" style="--c:' + meta.color + '"><span class="k">间隔</span><span class="v">' + esc(jobInterval(sel.id, cfg)) + '</span></div>' +
    '<div class="scr-b" style="--c:' + meta.color + '"><span class="k">动作</span>' + esc(meta.desc || '执行该任务') + '</div>' +
    '<div class="scr-b ghost" style="--c:' + meta.color + '"><span class="k">下次</span><span class="v">' + esc(sel.next_run || '未排期') + '</span></div>';

  var rows = (d.rows || []).map(function (t) {
    return '<tr><td class="l">' + esc(t.name) + '</td><td>' + esc(t.kind) + '</td>' +
      '<td class="mono">' + esc(t.schedule) + '</td>' +
      '<td>' + (t.enabled ? '<span class="badge b-buy">启用</span>' : '<span class="badge b-hold">停用</span>') + '</td>' +
      '<td class="mono muted">' + (t.last_run ? new Date(t.last_run * 1000).toLocaleString('zh-CN') : '—') + '</td>' +
      '<td><button class="btn sm danger" data-del="' + t.id + '">删除</button></td></tr>';
  }).join('');

  var mine = (runs.rows || []).filter(function (r) {
    return r.kind === sel.id || String(r.kind).indexOf(sel.id + ':') === 0;
  }).slice(0, 7);
  var lastRun = mine[0];
  var mini = mine.length ? mine.map(function (r) {
    var t = new Date(r.ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    var bad = r.status === 'fail';
    return '<li><span class="tm">' + t + '</span><span class="ms ' + (bad ? 'bad' : 'ok') + '">' + esc(r.message || r.status) + '</span></li>';
  }).join('') : '<li><span class="ms">还没有运行记录</span></li>';

  var enabledCount = jobs.length;

  V.innerHTML =
    '<div class="card scr" style="margin-bottom:14px">' +
      '<div class="scr-bar">' +
        '<button class="scr-flag" id="scrRun"><span class="sb-ico">' + scrIco('flag') + '</span>运行「' + esc(meta.label || sel.name) + '」</button>' +
        '<button class="scr-stop" id="scrStop"><span class="sb-ico">' + scrIco('stop') + '</span>全部停止</button>' +
        '<span class="sp">' + enabledCount + ' 个周期任务 · 模拟盘只记账</span>' +
      '</div>' +
      '<div class="scr-body">' +
        '<aside class="scr-pal">' + pal + '</aside>' +
        '<section class="scr-mid">' +
          '<div class="scr-crumb">当前脚本：<b>' + esc(meta.label || sel.name) + '</b>' +
            ' · 下次 ' + esc(sel.next_run || '未排期') + '</div>' +
          '<div class="scr-stack">' + stack + '</div>' +
          '<div class="scr-customs"><h3>自定义任务</h3>' +
            '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">名称</th><th>类型</th><th>周期</th><th>状态</th><th>上次运行</th><th></th></tr></thead>' +
            '<tbody>' + (rows || '<tr><td colspan="6" class="empty">还没有自定义任务</td></tr>') + '</tbody></table></div>' +
            '<div class="scr-addrow">' +
              '<label class="field" style="margin:0"><span class="lab">名称</span><input class="input" id="tName" placeholder="例如：晚间倒卖"></label>' +
              '<label class="field" style="margin:0"><span class="lab">类型</span><select class="input" id="tKind">' +
                '<option value="flip">倒卖</option><option value="craft">制造</option><option value="daily">领奖励</option><option value="market">抓行情</option></select></label>' +
              '<label class="field" style="margin:0"><span class="lab">周期(cron)</span><input class="input mono" id="tSch" value="*/20 * * * *"></label>' +
              '<button class="btn primary" id="tAdd">添加</button>' +
            '</div>' +
          '</div>' +
        '</section>' +
        '<aside class="scr-stage">' +
          '<div class="st-h">舞台 · ' + esc(meta.label || sel.name) + '</div>' +
          '<div class="scr-mon">' +
            '<div class="st-row"><span class="dot ' + (lastRun && lastRun.status === 'fail' ? 'bad' : 'ok') + '"></span>' +
              '<span>上次运行</span><span class="val2">' + (lastRun ? new Date(lastRun.ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '—') + '</span></div>' +
            '<div class="st-row"><span class="lab2">结果</span><span class="val2">' + (lastRun ? esc(lastRun.status === 'fail' ? '失败' : '成功') : '待运行') + '</span></div>' +
            '<div class="st-row"><span class="lab2">下次</span><span class="val2">' + esc(sel.next_run || '未排期') + '</span></div>' +
            '<div class="st-row"><span class="lab2">间隔</span><span class="val2">' + esc(jobInterval(sel.id, cfg)) + '</span></div>' +
          '</div>' +
          '<div class="st-h">这个任务的近期记录</div>' +
          '<ul class="scr-mini">' + mini + '</ul>' +
          '<div class="st-h" style="margin-top:14px">图例</div>' +
          '<div class="scr-leg">' + JOB_CATS.map(function (c) {
            return '<span><i style="background:' + c.color + '"></i>' + c.name + '</span>';
          }).join('') + '</div>' +
        '</aside>' +
      '</div>' +
    '</div>' +
    watchCard(watch) +
    '<div class="card"><h2>建议节奏（防封相关）</h2><ul class="reasons">' +
      '<li>倒卖循环 15~30 分钟一次即可：人工盯盘也不会更快，过密只增加暴露。</li>' +
      '<li>特勤处排产按配方耗时分批，别一次塞满所有槽位。</li>' +
      '<li>每日奖励放在固定时段之后 5~10 分钟，避开整点。</li>' +
      '<li>所有实盘动作都受「每小时动作上限 / 每 N 次长休息 / 单会话时长」三重约束。</li>' +
    '</ul></div>';

  var wRun = V.querySelector('#watchRun');
  if (wRun) wRun.onclick = async function () {
    if (wRun.disabled) return;
    wRun.disabled = true;
    wRun.textContent = '跑一轮中…';
    try {
      var rr = await api('/api/jobs/watch/run', { method: 'POST' });
      toast(rr.message || (rr.ok === false ? '未执行' : '已跑一轮'), rr.ok === false ? 'err' : 'ok');
      loadHud();
      renderTasks();
    } catch (e) {
      toast('跑一轮失败：' + e.message, 'err');
      wRun.disabled = false;
      wRun.textContent = '跑一轮';
    }
  };
  V.querySelectorAll('[data-wdel]').forEach(function (el) {
    el.onclick = async function () {
      if (el.disabled) return;
      el.disabled = true;
      try {
        await api('/api/watch/' + el.dataset.wdel, { method: 'DELETE' });
        toast('已移出名单', 'ok');
        renderTasks();
      } catch (e) {
        toast('移除失败：' + e.message, 'err');
        el.disabled = false;
      }
    };
  });
  V.querySelectorAll('[data-pick]').forEach(function (el) {
    el.onclick = function () {
      if (S.scrSel === el.dataset.pick) return;
      S.scrSel = el.dataset.pick;
      renderTasks(true);
    };
  });
  var runBtn = V.querySelector('#scrRun');
  if (runBtn) runBtn.onclick = async function () {
    if (runBtn.disabled) return;
    var jobLabel = meta.label || sel.name;
    var idle = '<span class="sb-ico">' + scrIco('flag') + '</span>运行「' + jobLabel + '」';
    runBtn.disabled = true;
    runBtn.classList.add('busy');
    runBtn.innerHTML = '<span class="sb-ico">' + scrIco('flag') + '</span>执行中…';
    toast(sel.id === 'market' ? '正在抓取公开行情，网络慢时要十几秒' : '正在执行「' + jobLabel + '」…', 'ok');
    try {
      var r = await api('/api/jobs/' + sel.id + '/run', { method: 'POST' });
      toast(r.message || r.error || (r.ok === false ? '未能执行' : '已执行'), r.ok === false ? 'err' : 'ok');
      loadHud();
      S.taskCache = null;
      await renderTasks();
    } catch (e) {
      toast('失败：' + e.message, 'err');
      if (runBtn.isConnected) {
        runBtn.disabled = false;
        runBtn.classList.remove('busy');
        runBtn.innerHTML = idle;
      }
    }
  };
  var stopBtn = V.querySelector('#scrStop');
  if (stopBtn) stopBtn.onclick = async function () {
    try {
      await api('/api/guard/stop', { method: 'POST', body: JSON.stringify({ reason: '手动停止（自动任务页）' }) });
      toast('已停机，风控恢复后才会再动作', 'ok');
      loadHud();
    } catch (e) { toast('停止失败：' + e.message, 'err'); }
  };
  var tAdd = V.querySelector('#tAdd');
  if (tAdd) tAdd.onclick = async function () {
    var name = V.querySelector('#tName').value.trim();
    if (!name) { toast('先给任务起个名字', 'err'); return; }
    tAdd.disabled = true;
    try {
      await api('/api/tasks', { method: 'POST', body: JSON.stringify({ name: name, kind: V.querySelector('#tKind').value, schedule: V.querySelector('#tSch').value }) });
      toast('已添加', 'ok'); S.taskCache = null; await renderTasks();
    } catch (e) {
      toast('添加失败：' + e.message, 'err');
      if (tAdd.isConnected) tAdd.disabled = false;
    }
  };
  V.querySelectorAll('[data-del]').forEach(function (el) {
    el.onclick = async function () {
      if (el.disabled) return;
      el.disabled = true;
      try {
        await api('/api/tasks/' + el.dataset.del, { method: 'DELETE' });
        toast('已删除', 'ok'); S.taskCache = null; await renderTasks();
      } catch (e) {
        toast('删除失败：' + e.message, 'err');
        if (el.isConnected) el.disabled = false;
      }
    };
  });
}

/* ---------------- 标定 ---------------- */
var NEED_ANCHORS = ['nav_market', 'search_box', 'first_result', 'qty_input', 'price_input', 'btn_buy', 'btn_confirm',
  'tab_sell', 'btn_sell', 'nav_craft', 'craft_first_slot', 'craft_qty_plus', 'btn_start_craft', 'nav_mail', 'btn_claim_all'];

async function renderCalib() {
  var V = viewOf('calib');
  $('#title').textContent = '界面标定';
  var p = await api('/api/calib/profile');
  S.calib.profile = p;
  var anchors = p.anchors || {};
  var src = p.source || {};
  var sampled = 0;
  var rows = NEED_ANCHORS.map(function (n) {
    var v = anchors[n];
    var isSampled = src[n] === 'sampled';
    if (isSampled) sampled++;
    return '<tr><td class="l mono">' + n + '</td>' +
      '<td class="mono">' + (v ? (v[0] + ', ' + v[1]) : '—') + '</td>' +
      '<td>' + (isSampled ? '<span class="badge b-buy">已采样</span>' : '<span class="badge b-hold">通用默认</span>') + '</td></tr>';
  }).join('');

  V.innerHTML =
    '<div class="card" style="margin-bottom:14px">' +
      '<h2>怎么用</h2>' +
      '<p class="muted" style="margin:0 0 10px">已按截图采样 <b>' + sampled + '</b> / ' + NEED_ANCHORS.length +
        ' 个锚点，其余用 1920×1080 通用布局默认值。真机点偏了就回来重采那一项。</p>' +
      '<ol class="reasons">' +
        '<li>游戏设为「无边框窗口」并登录，停在主界面。</li>' +
        '<li>点「抓一张当前画面」，下面会出现游戏截图。</li>' +
        '<li>选一个待采样的锚点，然后在截图上点它的真实位置。</li>' +
        '<li>坐标按 1920×1080 基准记录，换分辨率会自动等比换算。</li>' +
      '</ol>' +
      '<div class="row"><button class="btn primary" id="btnShot">抓一张当前画面</button>' +
      '<span class="muted" id="shotInfo">未抓取</span></div>' +
    '</div>' +
    '<div class="card" style="margin-bottom:14px"><h2>截图取点</h2>' +
      '<div class="row" style="margin-bottom:10px"><span class="muted">当前要标：</span>' +
      '<select class="input" id="anchorName" style="width:220px">' +
      NEED_ANCHORS.map(function (n) { return '<option value="' + n + '">' + n + '</option>'; }).join('') +
      '</select></div>' +
      '<div id="shotWrap"><div class="empty">还没有截图。点上面的按钮抓一张，或直接填坐标。</div></div>' +
      '<div class="row" style="margin-top:10px"><input class="input mono" id="mx" placeholder="x (1920基准)" style="width:140px">' +
      '<input class="input mono" id="my" placeholder="y (1080基准)" style="width:140px">' +
      '<button class="btn" id="btnManual">按坐标保存</button></div>' +
    '</div>' +
    '<div class="card"><h2>锚点清单</h2>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">锚点</th><th>坐标</th><th>状态</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '</div>';

  V.querySelector('#btnShot').onclick = async function () {
    try {
      var r = await api('/api/calib/shot');
      S.calib.shot = r.image; S.calib.size = r.size;
      V.querySelector('#shotInfo').textContent = '窗口 ' + r.size[0] + '×' + r.size[1];
      var wrap = V.querySelector('#shotWrap');
      wrap.innerHTML = '<img id="shotImg" src="data:image/png;base64,' + r.image + '">';
      V.querySelector('#shotImg').onclick = async function (ev) {
        var rect = ev.target.getBoundingClientRect();
        var rx = (ev.clientX - rect.left) / rect.width * 1920;
        var ry = (ev.clientY - rect.top) / rect.height * 1080;
        await saveAnchor(Math.round(rx), Math.round(ry));
      };
    } catch (e) { toast('抓图失败：' + e.message, 'err'); }
  };
  V.querySelector('#btnManual').onclick = async function () {
    await saveAnchor(Number(V.querySelector('#mx').value), Number(V.querySelector('#my').value));
  };
  async function saveAnchor(x, y) {
    if (!x && !y) { toast('坐标不能为空', 'err'); return; }
    var name = V.querySelector('#anchorName').value;
    await api('/api/calib/anchor', { method: 'POST', body: JSON.stringify({ name: name, x: x, y: y }) });
    toast('已记录 ' + name + ' → ' + x + ', ' + y, 'ok');
    renderCalib();
  }
}

/* ---------------- 日志 ---------------- */
async function renderLogs() {
  var V = viewOf('logs');
  $('#title').textContent = '运行日志';
  var d = await api('/api/runs?limit=150');
  var rows = d.rows.map(function (r) {
    var t = new Date(r.ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' });
    return '<div class="item"><span class="t">' + t + '</span>' +
      '<span class="k ' + (r.status === 'fail' ? 'down' : 'up') + '">' + esc(r.kind) + '</span>' +
      '<span>' + esc(r.message || '') + '</span></div>';
  }).join('');
  V.innerHTML = '<div class="card"><h2>最近 150 条</h2><div class="log">' +
    (rows || '<div class="empty">暂无日志</div>') + '</div></div>';
}

/* ---------------- 设置 ---------------- */
function fieldNum(label, id, val, hint) {
  return '<label class="field"><span class="lab">' + label + '</span>' +
    '<input class="input mono" id="' + id + '" value="' + val + '">' +
    (hint ? '<span class="hint">' + hint + '</span>' : '') + '</label>';
}
function fieldText(label, id, val, hint, ph) {
  return '<label class="field"><span class="lab">' + label + '</span>' +
    '<input class="input mono" id="' + id + '" value="' + esc(val || '') + '" placeholder="' + esc(ph || '') + '">' +
    (hint ? '<span class="hint">' + hint + '</span>' : '') + '</label>';
}
function fieldSelect(label, id, val, opts, hint) {
  var o = opts.map(function (x) {
    return '<option value="' + x[0] + '"' + (x[0] === val ? ' selected' : '') + '>' + x[1] + '</option>';
  }).join('');
  return '<label class="field"><span class="lab">' + label + '</span>' +
    '<select class="input" id="' + id + '">' + o + '</select>' +
    (hint ? '<span class="hint">' + hint + '</span>' : '') + '</label>';
}
function fieldBool(label, id, on, hint) {
  return '<div class="row between mb-12">' +
    '<div><div class="t-sm">' + label + '</div>' + (hint ? '<div class="hint muted t-2xs">' + hint + '</div>' : '') + '</div>' +
    '<div class="switch ' + (on ? 'on' : '') + '" id="' + id + '">' +
      '<input type="checkbox"' + (on ? ' checked' : '') + ' aria-label="' + label + '"><span></span></div></div>';
}

async function renderSettings() {
  var V = viewOf('settings');
  $('#title').textContent = '参数设置';
  var d = await api('/api/settings');
  var c = d.config;
  S.settings = c;
  var hd = await api('/api/hei');
  var h = (hd && hd.limits) || {};
  var ht = (hd && hd.today) || {};
  var ap = Object.assign(appearanceDefaults(), c.appearance || {}, S.appearance || {});
  var gb = (c.game && c.game.boot) || {};
  V.innerHTML =
    '<div class="setbar" id="setBar"></div>' +
    '<div class="grid g2">' +
      '<div class="card" style="grid-column:1/-1"><h2>外观与主题</h2>' +
        '<div class="grid g2">' +
          fieldSelect('背景', 'a_bg', ap.bg,
            [['photo', '风景照片'], ['solid', '纯色渐变'], ['none', '纯色'], ['custom', '自定义图片']],
            '选「自定义图片」可以在下面传自己的照片') +
          fieldSelect('强调色', 'a_accent', ap.accent,
            [['terracotta', '赤陶（默认）'], ['indigo', '靛蓝'], ['moss', '苔绿'], ['violet', '紫']],
            '影响主按钮、选中态与图表主线') +
          fieldSelect('玻璃强度', 'a_glass', ap.glass,
            [['thin', '轻薄'], ['standard', '标准'], ['thick', '厚玻璃']],
            '越厚折射越明显，显卡开销也越大') +
          fieldSelect('清晰度', 'a_clarity', ap.clarity || 'clear',
            [['clear', '清晰（默认）'], ['glass', '通透（玻璃感）']],
            '清晰：卡片有实底、照片压暗，字最清楚；通透：照片透出来，更花') +
          fieldSelect('表格密度', 'a_density', ap.density,
            [['comfortable', '舒适'], ['compact', '紧凑']],
            '紧凑模式一屏能多看几行') +
        '</div>' +
        '<div class="field" id="bgUpRow"' + (ap.bg === 'custom' ? '' : ' style="display:none"') + '>' +
          '<span class="lab">自定义背景图</span>' +
          '<div class="row" style="gap:10px;align-items:center;flex-wrap:wrap">' +
            '<input type="file" id="a_bgfile" accept="image/png,image/jpeg,image/webp,image/gif" class="input" style="max-width:320px">' +
            '<button class="btn sm" id="btnBgClear">清除自定义图</button>' +
          '</div>' +
          '<div class="hint" id="bgUpHint">' + (ap.bg_image ? '当前已应用自定义背景；换一张直接再选' : 'PNG / JPG / WEBP / GIF，≤8MB；选完立即生效') + '</div>' +
        '</div>' +
        '<div class="hint" style="margin-top:2px">改完立即生效并写入配置，不用点下面的保存按钮。</div>' +
      '</div>' +
      '<div class="card"><h2>倒卖策略</h2>' +
        fieldBool('启用自动倒卖', 'f_enabled', c.flip.enabled, '关闭后调度器不会下单') +
        fieldNum('最低净利率 %', 'f_minpct', c.flip.min_profit_pct, '含 5% 税后的利润空间') +
        fieldNum('单发最低利润', 'f_minabs', c.flip.min_profit_abs, '太薄的价差不值得占仓位') +
        fieldNum('每轮最多开仓品种', 'f_maxitems', c.flip.max_items_per_cycle) +
        fieldNum('每轮预算', 'f_budget', c.flip.budget_per_cycle, '一次循环最多动用多少哈夫币') +
        fieldNum('单品种最大数量', 'f_maxqty', c.flip.max_qty_per_item) +
        fieldNum('最低等级', 'f_mingrade', c.flip.min_grade) +
        fieldNum('最高等级', 'f_maxgrade', c.flip.max_grade) +
      '</div>' +
      '<div class="card" style="grid-column:1/-1"><h2>打法策略</h2>' +
        '<div class="hint" style="margin-bottom:8px">评分与预测会自动把品种分到「日抛」或「囤货」：能日抛的先按日抛做，做不了的才进囤货。这里调两种打法的门槛。</div>' +
        '<div class="grid g2">' +
          '<div>' +
            '<div class="lab" style="font-weight:600;margin-bottom:6px">日抛（当天买当天卖）</div>' +
            fieldNum('最少价差空间 %', 'd_space', c.strategy.day.min_space_pct, '离近期最高价至少留这么多，才值得日抛') +
            fieldNum('单发最少利润', 'd_unit', c.strategy.day.min_unit_profit, '差一发的钱不值当操作') +
            fieldNum('每批数量', 'd_batch', c.strategy.day.batch, '视频里的经验值 200 发一批') +
            fieldNum('止损 %', 'd_stop', c.strategy.day.stop_pct, '跌破成本这么多就认亏走人') +
            fieldNum('最长持有小时', 'd_hours', c.strategy.day.max_hold_hours, '超时还没卖掉就按现价让一点离场') +
            '<div class="row" style="gap:8px">' +
              '<div style="flex:1">' + fieldText('买入时段起', 'd_buy1', c.strategy.day.buy_window[0], '') + '</div>' +
              '<div style="flex:1">' + fieldText('止', 'd_buy2', c.strategy.day.buy_window[1], '') + '</div>' +
            '</div>' +
            '<div class="row" style="gap:8px">' +
              '<div style="flex:1">' + fieldText('卖出时段起', 'd_sell1', c.strategy.day.sell_window[0], '') + '</div>' +
              '<div style="flex:1">' + fieldText('止', 'd_sell2', c.strategy.day.sell_window[1], '') + '</div>' +
            '</div>' +
          '</div>' +
          '<div>' +
            '<div class="lab" style="font-weight:600;margin-bottom:6px">囤货（跌下来接，涨回去出）</div>' +
            fieldNum('30 日跌幅门槛 %', 'h_drop', c.strategy.hold.min_drop_pct, '跌得不够多不接') +
            fieldNum('最少净利率 %', 'h_net', c.strategy.hold.min_net_pct, '含 5% 税后') +
            fieldNum('目标涨幅 %', 'h_target', c.strategy.hold.target_pct, '按成本往上挂这么多') +
            fieldNum('止损 %', 'h_stop', c.strategy.hold.stop_pct, '跌破成本就走') +
            fieldNum('最长持有天数', 'h_days', c.strategy.hold.max_days) +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="card"><h2>风控（防封核心）</h2>' +
        fieldSelect('风控档位', 'r_preset', c.risk.preset || 'standard',
          [['steady', '稳健档（每小时 60 / 每日 400）'], ['standard', '标准档（每小时 110 / 每日 800）'],
           ['aggressive', '激进档（每小时 160 / 每日 1400）']],
          '切换立即写入对应节奏数值，下方可再微调') +
        fieldBool('按活跃时段限制', 'r_hours_on', c.risk.ignore_active_hours === false,
          '默认关闭：什么时候跑都行。打开后只在下面两格时间内动作') +
        fieldNum('活跃开始', 'r_from', c.risk.active_hours[0], 'HH:MM，仅在上面开关打开时生效') +
        fieldNum('活跃结束', 'r_to', c.risk.active_hours[1]) +
        fieldNum('每小时动作上限', 'r_hourly', c.risk.max_actions_per_hour, '点击+按键都算一次动作') +
        fieldNum('每 N 次强制长休息', 'r_breakn', c.risk.break_every_n) +
        fieldNum('长休息最短秒', 'r_brk1', c.risk.break_seconds[0]) +
        fieldNum('长休息最长秒', 'r_brk2', c.risk.break_seconds[1]) +
        fieldNum('单会话最长分钟', 'r_sess', c.risk.session_max_minutes) +
        fieldNum('每日动作预算', 'r_daily', c.risk.daily_action_budget) +
        fieldBool('认不出界面就停机', 'r_stopunknown', c.risk.stop_on_unknown_ui, '强烈建议保持开启') +
      '</div>' +
      '<div class="card"><h2>特勤处与税费</h2>' +
        fieldBool('启用自动制造', 'c_enabled', c.craft.enabled) +
        fieldNum('同时制造数', 'c_slots', c.craft.max_slots, '特勤处槽位数量') +
        fieldNum('最低 ROI %', 'c_roi', c.craft.min_roi_pct, '低于这个利润率不排产') +
        fieldBool('真机制造（游戏内自动点）', 'c_live', !!c.craft.live, '关闭只记账；打开后按标定坐标在游戏里真实制造') +
        fieldSelect('输入方式', 'c_input', (c.game && c.game.input_mode) || 'background',
          [['background', '后台投递（不动你的鼠标，推荐）'], ['foreground', '前台拟人（会抢占鼠标）']],
          '后台把点击和按键直接投递到游戏窗口，鼠标键盘留给你自己；游戏若只认 RawInput，再切前台') +
        fieldNum('交易行手续费 %', 't_fee', c.tax.sell_fee_pct, '卖出时扣除') +
      '</div>' +
      '<div class="card"><h2>游戏启动</h2>' +
        fieldText('安装包地址', 'g_url', gb.installer_url || '', '官方安装包直链；留空就把安装包丢进 data/download 目录', 'https://.../DeltaForceSetup.exe') +
        fieldText('客户端 exe 路径', 'g_exe', gb.exe_path || '', '不填就自动从注册表与常见目录里找', 'D:\\Games\\Delta Force\\...exe') +
        fieldText('启动器路径', 'g_launcher', gb.launcher_path || '', '有启动器就填启动器，启动后会自动点「开始游戏」') +
        fieldText('静默安装参数', 'g_args', gb.install_args || '/S', '默认 /S；有些安装包要 /SILENT /NORESTART') +
        fieldText('大厅模板图', 'g_hall', gb.hall_template || '', '可选：大厅特征小图路径，配了才能自动判定「已登录」，否则用人工确认', '') +
      '</div>' +
      '<div class="card"><h2>防黑屋</h2>' +
        fieldBool('启用额度限制', 'h_enabled', !!h.enabled, '到上限自动停手；默认关闭，想稳就打开') +
        fieldNum('每日实现收益上限', 'h_profit', h.daily_profit_cap || 0, '0 = 不限制，单位哈夫币') +
        fieldNum('每日成交笔数上限', 'h_trade', h.daily_trade_cap || 0, '0 = 不限制') +
        fieldNum('每日操作分钟上限', 'h_min', h.daily_minutes_cap || 0, '0 = 不限制') +
        '<div class="hint">今日：成交 ' + (ht.trades || 0) + ' 笔 · 实现 ' + money(ht.realized || 0) +
        ' · 手续费 ' + money(ht.fee || 0) + (hd.blocked ? ' · 已到上限，暂停下单' : '') + '</div>' +
        ((hd.advice || []).map(function (x) { return '<div class="hint">· ' + esc(x) + '</div>'; }).join('')) +
      '</div>' +
      '<div class="card"><h2>调度与每日</h2>' +
        fieldBool('启用自动任务', 's_enabled', c.scheduler.enabled) +
        fieldNum('倒卖间隔(分钟)', 's_flip', c.scheduler.flip_interval_minutes) +
        fieldNum('排产间隔(分钟)', 's_craft', c.scheduler.craft_interval_minutes) +
        fieldNum('行情采集间隔(分钟)', 's_market', c.market.poll_minutes) +
        fieldBool('每日领取上线奖励', 'd_login', c.daily.login_reward) +
        '<label class="field"><span class="lab">领取时间</span><input class="input mono" id="d_time" value="' + c.daily.claim_time + '"></label>' +
        '<div class="row"><button class="btn primary" id="btnSave">保存全部设置</button>' +
        '<span class="muted" id="saveHint"></span></div>' +
      '</div>' +
      '<div class="card" style="grid-column:1/-1" id="cfgAllCard"><h2>全部参数（GUI）</h2>' +
        '<div class="hint">常用项在上面每张卡里；这里是剩下的全部键，按配置段分组，改完点「保存这一段」。' +
        '保存立即生效（调度间隔、引擎这类需要重启程序）。不再需要手改 JSON 文件。</div>' +
        '<div class="chips" id="cfgSecNav" style="margin:8px 0 10px"></div>' +
        '<div id="cfgForm"><div class="empty">读取中…</div></div>' +
        '<div class="row" style="margin-top:12px"><button class="btn primary" id="cfgSave">保存这一段</button>' +
        '<span class="muted" id="cfgMsg"></span></div>' +
      '</div>' +
    '</div>';
  renderCfgAll();
  // 环境自检卡：插在设置页最前面，开箱第一眼就知道缺什么
  var envCard = document.createElement('div');
  envCard.className = 'card';
  envCard.style.gridColumn = '1/-1';
  envCard.innerHTML = '<h2>环境（自动配置）</h2>' +
    '<div id="envBody"><div class="hint">正在检测运行环境…</div></div>';
  var envGrid = V.querySelector('.grid');
  if (envGrid) envGrid.insertBefore(envCard, envGrid.firstChild); else V.appendChild(envCard);
  renderEnvBody();
  setTimeout(function () { initSetNav(V); }, 40);

  [['a_bg', 'bg'], ['a_accent', 'accent'], ['a_glass', 'glass'], ['a_clarity', 'clarity'], ['a_density', 'density']]
    .forEach(function (pair) {
      var el = document.getElementById(pair[0]);
      if (!el) return;
      el.onchange = function () {
        if (pair[1] === 'bg') {
          var row = document.getElementById('bgUpRow');
          if (row) row.style.display = (el.value === 'custom' ? '' : 'none');
        }
        var patch = {}; patch[pair[1]] = el.value;
        saveAppearance(patch).then(function () {
          toast('外观已更新', 'ok');
          if (pair[1] === 'accent' && (S.chart || S.fchart || S.cmpChart)) {
            if (S.chart) { S.chart.dispose(); S.chart = null; }
            if (S.fchart) { S.fchart.dispose(); S.fchart = null; }
            if (S.cmpChart) { S.cmpChart.dispose(); S.cmpChart = null; }
            route(true);
          }
        });
      };
    });

  var bgFile = document.getElementById('a_bgfile');
  if (bgFile) bgFile.onchange = async function () {
    if (bgFile.dataset.busy === '1') return;
    var f0 = (bgFile.files || [])[0];
    if (!f0) return;
    var hint = document.getElementById('bgUpHint');
    if (f0.size > bgMaxBytes()) {
      toast('图片超过 ' + Math.round(bgMaxBytes() / 1048576) + 'MB，换一张小一点的', 'err');
      bgFile.value = '';
      return;
    }
    bgFile.dataset.busy = '1';
    bgFile.disabled = true;
    if (hint) hint.textContent = '正在上传…';
    try {
      var b64 = await new Promise(function (res, rej) {
        var fr = new FileReader();
        fr.onload = function () { res(fr.result); };
        fr.onerror = function () { rej(new Error('这个文件读不出来')); };
        fr.readAsDataURL(f0);
      });
      var up = await api('/api/appearance/background', { method: 'POST', body: JSON.stringify({ data: b64 }) });
      await saveAppearance({ bg: 'custom', bg_image: up.v || String(Date.now()) });
      if (hint) hint.textContent = '已应用：' + (up.name || 'custom') + '（' + Math.round((up.bytes || 0) / 1024) + ' KB）';
      toast('背景已更新', 'ok');
      bgFile.value = '';
    } catch (e) {
      if (hint) hint.textContent = '上传失败：' + (e && e.message ? e.message : '未知错误');
      toast('上传失败', 'err');
    } finally {
      bgFile.dataset.busy = '';
      bgFile.disabled = false;
    }
  };
  var bgClear = document.getElementById('btnBgClear');
  if (bgClear) bgClear.onclick = async function () {
    try { await api('/api/appearance/background', { method: 'DELETE' }); } catch (e) {}
    await saveAppearance({ bg: 'photo', bg_image: '' });
    var sel = document.getElementById('a_bg');
    if (sel) sel.value = 'photo';
    var row = document.getElementById('bgUpRow');
    if (row) row.style.display = 'none';
    var hint0 = document.getElementById('bgUpHint');
    if (hint0) hint0.textContent = 'PNG / JPG / WEBP / GIF，≤8MB；选完立即生效';
    toast('已恢复预设背景', 'ok');
  };

  var pr = document.getElementById('r_preset');
  if (pr) pr.onchange = async function () {
    try {
      await api('/api/settings', { method: 'PATCH', body: JSON.stringify({ risk: { preset: pr.value } }) });
      toast('已切换风控档位', 'ok');
      renderSettings();
    } catch (e) { toast('切换失败：' + e.message, 'err'); }
  };

  ['f_enabled', 'r_stopunknown', 'c_enabled', 's_enabled', 'd_login', 'h_enabled'].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) {
      var st = 0;
      el.onclick = function () {
        var t = Date.now();
        if (t - st < 150) return;
        st = t;
        el.classList.toggle('on');
        var box = el.querySelector('input');
        if (box) box.checked = el.classList.contains('on');
      };
    }
  });

  V.querySelector('#btnSave').onclick = async function () {
    function n(id) { return Number(document.getElementById(id).value); }
    function b(id) { var e = document.getElementById(id); return e ? e.classList.contains('on') : false; }
    var payload = {
      flip: { enabled: b('f_enabled'), min_profit_pct: n('f_minpct'), min_profit_abs: n('f_minabs'),
              max_items_per_cycle: n('f_maxitems'), budget_per_cycle: n('f_budget'),
              max_qty_per_item: n('f_maxqty'), min_grade: n('f_mingrade'), max_grade: n('f_maxgrade') },
      craft: { enabled: b('c_enabled'), max_slots: n('c_slots'), min_roi_pct: n('c_roi'), live: b('c_live') },
      strategy: {
        day: { min_space_pct: n('d_space'), min_unit_profit: n('d_unit'), batch: n('d_batch'),
               stop_pct: n('d_stop'), max_hold_hours: n('d_hours'),
               buy_window: [document.getElementById('d_buy1').value, document.getElementById('d_buy2').value],
               sell_window: [document.getElementById('d_sell1').value, document.getElementById('d_sell2').value] },
        hold: { min_drop_pct: n('h_drop'), min_net_pct: n('h_net'), target_pct: n('h_target'),
                stop_pct: n('h_stop'), max_days: n('h_days') }
      },
      tax: { sell_fee_pct: n('t_fee') },
      risk: { preset: document.getElementById('r_preset').value,
              active_hours: [document.getElementById('r_from').value, document.getElementById('r_to').value],
              ignore_active_hours: !b('r_hours_on'),
              max_actions_per_hour: n('r_hourly'), break_every_n: n('r_breakn'),
              break_seconds: [n('r_brk1'), n('r_brk2')], session_max_minutes: n('r_sess'),
              daily_action_budget: n('r_daily'), stop_on_unknown_ui: b('r_stopunknown') },
      scheduler: { enabled: b('s_enabled'), flip_interval_minutes: n('s_flip'), craft_interval_minutes: n('s_craft') },
      market: { poll_minutes: n('s_market') },
      daily: { login_reward: b('d_login'), claim_time: document.getElementById('d_time').value },
      game: { input_mode: document.getElementById('c_input').value,
              boot: { installer_url: document.getElementById('g_url').value.trim(),
                     exe_path: document.getElementById('g_exe').value.trim(),
                     launcher_path: document.getElementById('g_launcher').value.trim(),
                     install_args: document.getElementById('g_args').value.trim() || '/S',
                     hall_template: document.getElementById('g_hall').value.trim() } },
      appearance: { mode: 'dark', bg: document.getElementById('a_bg').value,
                    bg_image: (S.appearance && S.appearance.bg_image) || '',
                    accent: document.getElementById('a_accent').value, glass: document.getElementById('a_glass').value,
                    clarity: document.getElementById('a_clarity').value,
                    density: document.getElementById('a_density').value }
    };
    try {
      await api('/api/settings', { method: 'PATCH', body: JSON.stringify(payload) });
      await api('/api/hei', { method: 'PATCH', body: JSON.stringify({
        enabled: b('h_enabled'), daily_profit_cap: n('h_profit'),
        daily_trade_cap: n('h_trade'), daily_minutes_cap: n('h_min') }) });
      toast('设置已保存（调度间隔需重启生效）', 'ok');
      loadHud();
    } catch (e) { toast('保存失败：' + e.message, 'err'); }
  };
}

/* ---------------- 积木流程编排（Scratch 式拖拽） ---------------- */
var GROUP_COLOR = { '行情': '#4a86c8', '控制': '#8b6fc9', '交易': '#b4502c', '特勤处': '#c78a2a', '日常': '#3f7d52' };

function flowClone(o) { return JSON.parse(JSON.stringify(o)); }

function flowDef(type) {
  var cat = (S.flowCatalog && S.flowCatalog.blocks) || [];
  for (var i = 0; i < cat.length; i++) { if (cat[i].type === type) return cat[i]; }
  return null;
}

function flowDefaults(def) {
  var p = {};
  ((def && def.params) || []).forEach(function (x) { p[x.k] = x.def; });
  return p;
}

function flowParamVisible(b, def, x) {
  var si = x && x.show_if;
  if (!si) return true;
  var cur = (b.params && b.params[si.k] != null) ? b.params[si.k] : null;
  if (cur == null) {
    var d0 = ((def && def.params) || []).filter(function (q) { return q.k === si.k; })[0];
    cur = d0 ? d0.def : null;
  }
  return (si.in || []).map(String).indexOf(String(cur)) >= 0;
}

function flowBlockHtml(b, i, total) {
  var def = flowDef(b.type) || { label: b.type, params: [], group: '', desc: '' };
  var color = GROUP_COLOR[def.group] || 'var(--primary)';
  var key = i + ':' + b.type;
  var open = !!(S.flowOpen && S.flowOpen[key]);
  var ps = (def.params || []).filter(function (x) { return flowParamVisible(b, def, x); });
  var sum = ps.map(function (x) {
    var val = (b.params && b.params[x.k] != null) ? b.params[x.k] : x.def;
    if (x.k === 'budget_ratio') return '余额 ' + val + '%';
    if (x.k === 'budget') return num(val, 0);
    if (x.t === 'select') {
      var hit = (x.opts || []).filter(function (o) { return String(o[0]) === String(val); })[0];
      return hit ? hit[1] : val;
    }
    return val;
  }).slice(0, 3).join(' · ');
  var fields = ps.map(function (x) {
    var val = (b.params && b.params[x.k] != null) ? b.params[x.k] : x.def;
    if (x.t === 'select') {
      var opts = (x.opts || []).map(function (o) {
        return '<option value="' + esc(o[0]) + '"' + (String(val) === String(o[0]) ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
      }).join('');
      return '<label class="fparam"><span>' + esc(x.label) + '</span>' +
        '<select class="input sm" data-i="' + i + '" data-k="' + esc(x.k) + '">' + opts + '</select></label>';
    }
    var type = x.t === 'text' ? 'text' : 'number';
    return '<label class="fparam' + (x.t === 'text' ? ' wide' : '') + '"><span>' + esc(x.label) + '</span>' +
      '<input class="input sm' + (x.t === 'text' ? '' : ' mono') + '" type="' + type + '" data-i="' + i + '" data-k="' + esc(x.k) + '" value="' + esc(val) + '"></label>';
  }).join('');
  return '<div class="fblock' + (open ? ' open' : '') + '" data-i="' + i + '" style="--fb:' + color + '">' +
    '<div class="fb-head" data-i="' + i + '">' +
      '<span class="fb-dot"></span><span class="fb-label">' + esc(def.label) + '</span>' +
      '<span class="fb-group">' + esc(def.group || '') + '</span>' +
      '<span class="fb-caret">▶</span>' +
      '<span class="fb-tools">' +
        (i > 0 ? '<button class="icon-btn" data-up="' + i + '" title="上移">↑</button>' : '') +
        (i < total - 1 ? '<button class="icon-btn" data-down="' + i + '" title="下移">↓</button>' : '') +
        '<button class="icon-btn del" data-del="' + i + '" title="删除">×</button>' +
      '</span>' +
    '</div>' +
    (sum ? '<div class="fb-sum">' + esc(sum) + '</div>' : '') +
    '<div class="fb-body">' +
      (def.desc ? '<div class="fb-desc">' + esc(def.desc) + '</div>' : '') +
      (fields ? '<div class="fb-params">' + fields + '</div>' : '') +
    '</div>' +
  '</div>';
}

function flowPaletteHtml() {
  var cat = (S.flowCatalog && S.flowCatalog.blocks) || [];
  var groups = (S.flowCatalog && S.flowCatalog.groups) || ['行情', '控制', '交易', '特勤处', '日常'];
  return groups.map(function (g) {
    var items = cat.filter(function (b) { return b.group === g; });
    if (!items.length) return '';
    return '<div class="pgroup"><div class="pgroup-t">' + esc(g) + '</div>' +
      items.map(function (b) {
        return '<div class="pblock" data-type="' + esc(b.type) + '" style="--fb:' + (GROUP_COLOR[g] || 'var(--primary)') + '">' +
          '<div class="pb-label">' + esc(b.label) + '</div>' +
          '<div class="pb-desc">' + esc(b.desc || '') + '</div></div>';
      }).join('') +
    '</div>';
  }).join('');
}

function flowStepsHtml(res) {
  if (!res) return '<div class="empty">还没试运行过。点「试运行」看每一步的执行结果。</div>';
  var ok = res.status === 'ok';
  var head = '<div class="row between" style="margin-bottom:10px">' +
    '<div><span class="badge ' + (ok ? 'b-buy' : 'b-avoid') + '">' + (ok ? '成功' : '中断') + '</span> ' +
    '<span class="muted">' + esc(res.message || '') + '</span></div>' +
    '<span class="muted mono">' + (res.ms || 0) + ' ms</span></div>';
  var steps = (res.steps || []).map(function (s) {
    return '<div class="fstep ' + (s.ok ? 'ok' : 'bad') + '">' +
      '<span class="fs-i">' + s.i + '</span>' +
      '<span class="fs-l">' + esc(s.label) + '</span>' +
      '<span class="fs-m">' + esc(s.msg || '') + '</span></div>';
  }).join('');
  return head + (steps || '<div class="empty">没有执行任何块</div>');
}

function flowTrigOpts(d) {
  var list = (S.flowCatalog && S.flowCatalog.triggers) || [];
  var cur = (d && d.trigger_kind) || 'interval';
  return list.map(function (t) {
    return '<option value="' + t.k + '"' + (t.k === cur ? ' selected' : '') + '>' + esc(t.label) + '</option>';
  }).join('');
}

function flowCondOpts(d) {
  var list = (S.flowCatalog && S.flowCatalog.conditions) || [];
  var cur = (d && d.trigger_json && d.trigger_json.kind) || (list[0] && list[0].k) || '';
  return list.map(function (c) {
    return '<option value="' + c.k + '"' + (c.k === cur ? ' selected' : '') + '>' + esc(c.label) + '</option>';
  }).join('');
}

function flowCondVal(d) {
  var v = d && d.trigger_json && d.trigger_json.value;
  return v == null ? '' : v;
}

function flowRecBarHtml() {
  var r = S.flowRec;
  if (r && r.on) {
    return '<div class="row between flow-rec">' +
      '<span><b style="color:var(--danger)">正在录制</b>　切到游戏里正常操作，录完回来点右边停止；' +
      '<span class="muted">这一段会变成流程里的「回放录制的操作」积木。</span></span>' +
      '<button class="btn sm danger" id="flowRecStop">停止并加入流程</button></div>';
  }
  return '<div class="muted t-xs">需要游戏里的固定动作？点上面「录一段操作」，' +
    '录完会自动往流程末尾加一块「回放录制的操作」。</div>';
}

function drawFlows() {
  var V = viewOf('flows');
  var d = S.flowDraft;
  var cat = (S.flowCatalog && S.flowCatalog.blocks) || [];
  var opts = S.flows.map(function (f) {
    return '<option value="' + f.id + '"' + (d && d.id === f.id ? ' selected' : '') + '>' + esc(f.name) + '</option>';
  }).join('');

  /* 从「自动任务 → 自动倒子弹名单」点品种跳过来时，脚本卡挂在这里 */
  var scriptHost = '<div id="flowScriptHost"></div>';

  var head = '<div class="card" style="margin-bottom:14px">' +
    '<div class="row between" style="flex-wrap:wrap;gap:10px">' +
      '<div class="row" style="gap:8px;flex-wrap:wrap">' +
        '<select class="input" id="flowPick" style="min-width:180px">' +
          (opts || '<option>还没有流程</option>') +
        '</select>' +
        '<button class="btn sm" id="flowNew">新建</button>' +
        '<button class="btn sm" id="flowTpl">用示例模板</button>' +
        '<button class="btn sm" id="flowRec">● 录一段操作</button>' +
        (d && d.id ? '<button class="btn sm danger" id="flowDel">删除</button>' : '') +
      '</div>' +
      '<div class="row" style="gap:8px">' +
        '<button class="btn" id="flowRun">试运行</button>' +
        '<button class="btn primary" id="flowSave">保存</button>' +
      '</div>' +
    '</div>' +
    (d ?
      '<div class="grid g3" style="margin-top:12px;align-items:end">' +
        '<label class="field" style="margin:0"><span class="lab">流程名称</span>' +
          '<input class="input" id="flowName" value="' + esc(d.name) + '"></label>' +
        '<label class="field" style="margin:0"><span class="lab">触发方式</span>' +
          '<select class="input" id="flowTrig">' + flowTrigOpts(d) + '</select></label>' +
        '<label class="field" style="margin:0"><span class="lab">启用定时</span>' +
          '<span class="row" style="gap:8px;align-items:center;height:38px">' +
            '<span class="switch' + (d.enabled ? ' on' : '') + '" id="flowEnabled"><input type="checkbox"' + (d.enabled ? ' checked' : '') + ' aria-label="启用定时"><span></span></span>' +
            '<span class="muted">' + (d.enabled ? '到点自动跑' : '只手动跑') + '</span>' +
          '</span></label>' +
      '</div>' +
      '<div class="grid g3" style="margin-top:8px;align-items:end">' +
        '<label class="field" style="margin:0"><span class="lab">' +
          (d.trigger_kind === 'manual' ? '只手动：不参与自动排期' : '每两次之间隔多少分钟') + '</span>' +
          '<input class="input mono" type="number" min="1" id="flowInterval" value="' + (d.interval_minutes || 30) + '"' +
            (d.trigger_kind === 'manual' ? ' disabled' : '') + '></label>' +
        '<label class="field" style="margin:0"><span class="lab">条件（满足才跑）</span>' +
          '<select class="input" id="flowCond"' + (d.trigger_kind === 'condition' ? '' : ' disabled') + '>' +
            flowCondOpts(d) + '</select></label>' +
        '<label class="field" style="margin:0"><span class="lab">阈值</span>' +
          '<input class="input mono" type="number" id="flowCondVal" value="' + flowCondVal(d) + '"' +
            (d.trigger_kind === 'condition' ? '' : ' disabled') + '></label>' +
      '</div>' +
      '<div id="flowRecBar" style="margin-top:10px">' + flowRecBarHtml() + '</div>' +
      '<div class="muted mt-8 t-xs">' +
        '上次：' + (d.last_run ? new Date(d.last_run * 1000).toLocaleString('zh-CN') : '从未运行') +
        (d.last_status ? '（' + (d.last_status === 'ok' ? '成功' : d.last_status === 'fail' ? '中断' : d.last_status) + '）' : '') +
        ' · 下次：' + (d.enabled && d.next_run ? new Date(d.next_run * 1000).toLocaleString('zh-CN') : '未排期') +
        (d.last_message ? ' · ' + esc(d.last_message) : '') +
      '</div>'
    : '') +
    '</div>';

  var body = d ?
    ('<div class="flow-grid">' +
      '<aside class="card palette"><h2>积木</h2><div class="muted t-xs mb-8">拖到右边，或直接点一下加到最后</div>' +
        flowPaletteHtml() + '</aside>' +
      '<section class="card flow-main"><h2>流程画布</h2>' +
        '<div class="muted t-xs mb-10">从上往下依次执行；任何一块失败就停下，后面的不再跑。</div>' +
        '<div class="fcanvas" id="fcanvas">' +
          (d.blocks.length ? d.blocks.map(function (b, i) { return flowBlockHtml(b, i, d.blocks.length); }).join('')
                           : '<div class="fdrop">把左边的积木拖进来，或者点左边的积木</div>') +
        '</div>' +
        '<div class="muted mt-10 t-xs">共 ' + d.blocks.length + ' 块积木</div>' +
      '</section>' +
    '</div>')
    : ('<div class="card"><div class="empty">还没有流程。点上面的「新建」或「用示例模板」开始。</div></div>');

  var result = '<div class="card" style="margin-top:14px"><h2>运行结果</h2><div id="flowResult">' + flowStepsHtml(S.flowRes) + '</div></div>';

  var craftHost = '<div id="craftHost" style="margin-top:14px"></div>';

  V.innerHTML = scriptHost + head + body + result + craftHost;
  flowBind();
  craftMount();
  maybeShowFlowScript();
}

/* ---------------- 「自动任务 → 名单」点品种，直接到流程编排看脚本 ---------------- */
/* 点击名单里的品种名或打法徽标时，把要看的东西放进 sessionStorage 再跳到 #/flows */
function openFlowScript(itemId, focus) {
  var req = { id: String(itemId), focus: !!focus };
  try { sessionStorage.setItem('daFlowWatch', JSON.stringify(req)); } catch (e) {}
  window.__DA_FLOW_WATCH = req;
  if (location.hash === '#/flows') { maybeShowFlowScript(); return; }
  location.hash = '#/flows';
}

function flowScriptCard(d, focus) {
  var cls = d.style === 'day' ? 'b-st-day' : (d.style === 'hold' ? 'b-st-hold' : '');
  var badge = cls ? ' <span class="badge ' + cls + '">' + esc(d.style_label) + '</span>' : '';
  var steps = (d.steps || []).map(function (s) { return '<li>' + esc(s) + '</li>'; }).join('');
  var params = (d.params || []).map(function (p) { return '<span>' + esc(p) + '</span>'; }).join('');
  var rules = focus
    ? '<div class="wrule"><strong>这个打法的门槛</strong>（参数设置 → 打法策略 里可改）' +
      (d.rule_lines || []).map(function (s) { return '<div>· ' + esc(s) + '</div>'; }).join('') + '</div>'
    : '';
  return '<div class="wscript">' +
    '<div class="row between" style="flex-wrap:wrap;gap:10px">' +
      '<div><strong>' + esc(d.name) + '</strong>' + badge +
      '<span class="muted t-xs" style="margin-left:8px">自动倒子弹脚本 · 按当前配置生成</span></div>' +
      '<div class="row" style="gap:8px">' +
        '<a class="btn sm" href="#/tasks">回名单</a>' +
        '<button class="btn sm" id="flowScriptX">收起</button>' +
      '</div>' +
    '</div>' +
    '<div class="muted t-xs" style="margin-top:4px">触发：' + esc(d.trigger) + '</div>' +
    '<ol>' + steps + '</ol>' +
    '<div class="wparams">' + params + '</div>' + rules +
    '<div class="wrule">现在：' + esc(d.state) + (d.last_action ? ' · 上次 ' + esc(d.last_action) : '') + '</div>' +
    '</div>';
}

async function maybeShowFlowScript() {
  var raw = null;
  try { raw = sessionStorage.getItem('daFlowWatch'); } catch (e) {}
  if (!raw && window.__DA_FLOW_WATCH) raw = window.__DA_FLOW_WATCH;
  if (!raw) return;
  try { sessionStorage.removeItem('daFlowWatch'); } catch (e) {}
  window.__DA_FLOW_WATCH = null;
  var req = null;
  try { req = typeof raw === 'string' ? JSON.parse(raw) : raw; } catch (e) {}
  if (!req || !req.id) return;
  var host = document.getElementById('flowScriptHost');
  if (!host) return;
  host.innerHTML = '<div class="card"><span class="muted t-xs">正在读这个品种的脚本…</span></div>';
  var d = null;
  try { d = await api('/api/watch/' + req.id + '/script'); }
  catch (e) {
    host.innerHTML = '<div class="card"><span class="muted">读脚本失败：' + esc(e.message) + '</span></div>';
    return;
  }
  if (!d || d.ok === false) {
    host.innerHTML = '<div class="card"><span class="muted">' + esc((d && d.error) || '这个品种还没有脚本') + '</span></div>';
    return;
  }
  host.innerHTML = flowScriptCard(d, req.focus);
  var x = host.querySelector('#flowScriptX');
  if (x) x.onclick = function () { host.innerHTML = ''; };
  try { host.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (e) {}
}

function flowMark() { S.flowDirty = true; }

function flowMove(from, to) {
  var d = S.flowDraft;
  if (!d || to < 0 || to >= d.blocks.length || from === to) return;
  var b = d.blocks.splice(from, 1)[0];
  d.blocks.splice(to, 0, b);
  flowMark();
  drawFlows();
}

function flowDropIndex(ev) {
  var blocks = Array.prototype.slice.call(document.querySelectorAll('#fcanvas .fblock'));
  var y = ev.clientY;
  for (var i = 0; i < blocks.length; i++) {
    var r = blocks[i].getBoundingClientRect();
    if (y < r.top + r.height / 2) return i;
  }
  return blocks.length;
}

async function flowRecStart() {
  try {
    var r = await api('/api/record/start', { method: 'POST' });
    if (!r || !r.ok) { toast((r && r.error) || '开始录制失败', 'err'); return; }
    S.flowRec = { on: true, at: Date.now() };
    toast('开始录制，切到游戏里操作，回来点「停止并加入流程」', 'ok');
    drawFlows();
  } catch (e) {
    toast('开始录制失败：' + e.message, 'err');
  }
}

async function flowRecStop() {
  var btn = $('#flowRecStop');
  if (btn) { btn.disabled = true; btn.textContent = '收尾中…'; }
  try {
    var r = await api('/api/record/stop', { method: 'POST' });
    S.flowRec = null;
    var steps = (r && r.steps) || [];
    if (!steps.length) {
      toast('这次没录到操作：切到游戏里点几下、滚两下，再回来停止', 'err');
      drawFlows();
      return;
    }
    var s = await api('/api/scripts', {
      method: 'POST',
      body: JSON.stringify({
        name: '流程录制 ' + new Date().toLocaleString('zh-CN', { hour12: false }),
        steps: steps,
        timeline: (r && r.timeline) || [],
        mode: 'background',
        source: 'flow',
        replay: 'steps'
      })
    });
    if (!S.flowDraft) {
      toast('已经录好存下来了，但当前没有流程：先新建一个再录一次就能挂上', 'err');
      drawFlows();
      return;
    }
    S.flowDraft.blocks.push({ type: 'record_replay', params: { script_id: s.id } });
    flowMark();
    drawFlows();
    toast('录到 ' + steps.length + ' 步，已加到流程末尾（记得点保存）', 'ok');
  } catch (e) {
    S.flowRec = null;
    toast('停止失败：' + e.message, 'err');
    drawFlows();
  }
}

function flowBind() {
  var V = viewOf('flows');
  var d = S.flowDraft;
  var pick = V.querySelector('#flowPick');
  if (pick) pick.onchange = function () {
    var hit = S.flows.filter(function (f) { return String(f.id) === pick.value; })[0];
    if (!hit) return;
    if (S.flowDirty && !confirm('当前流程还没保存，确定切换？')) { drawFlows(); return; }
    S.flowDraft = flowClone(hit);
    S.flowDirty = false;
    S.flowRes = null;
    drawFlows();
    loadFlowRuns();
  };
  var trg = V.querySelector('#flowTrig');
  if (trg) trg.onchange = function () {
    d.trigger_kind = trg.value;
    if (d.trigger_kind !== 'condition') { d.trigger_json = {}; }
    else if (!d.trigger_json || !d.trigger_json.kind) {
      var c0 = (S.flowCatalog && S.flowCatalog.conditions) || [];
      d.trigger_json = { kind: (c0[0] && c0[0].k) || 'candidates_ge', value: (c0[0] && c0[0].value) || 0 };
    }
    flowMark(); drawFlows();
  };
  var cd = V.querySelector('#flowCond');
  if (cd) cd.onchange = function () {
    d.trigger_json = { kind: cd.value, value: Number(flowCondVal(d)) || 0 };
    flowMark();
  };
  var cv = V.querySelector('#flowCondVal');
  if (cv) cv.oninput = function () {
    var c0 = (S.flowCatalog && S.flowCatalog.conditions) || [];
    d.trigger_json = { kind: (d.trigger_json && d.trigger_json.kind) || (c0[0] && c0[0].k) || 'candidates_ge',
                       value: Number(cv.value) || 0 };
    flowMark();
  };
  var fr = V.querySelector('#flowRec');
  if (fr) fr.onclick = flowRecStart;
  var frs = V.querySelector('#flowRecStop');
  if (frs) frs.onclick = flowRecStop;

  var nb = V.querySelector('#flowNew');
  if (nb) nb.onclick = function () {
    if (S.flowDirty && !confirm('当前流程还没保存，确定新建？')) return;
    S.flowDraft = { id: null, name: '新流程', interval_minutes: 30, enabled: false, blocks: [] };
    S.flowDirty = true; S.flowRes = null;
    drawFlows();
  };
  var tb = V.querySelector('#flowTpl');
  if (tb) tb.onclick = function () {
    if (S.flowDirty && !confirm('当前流程还没保存，确定换成示例模板？')) return;
    var seq = [
      { type: 'scan', params: { min_score: 70, min_net_pct: 8, pred: 'any', grade_min: 1, grade_max: 6, limit: 3 } },
      { type: 'require', params: { kind: 'has_items', value: 1 } },
      { type: 'buy', params: { budget: 300000, max_items: 3, qty: 'auto' } },
      { type: 'sell_rules', params: { take_profit_pct: 0, stop_loss_pct: 10 } },
      { type: 'craft_best', params: { min_roi: 18, slots: 2 } },
      { type: 'craft_settle', params: {} }
    ];
    S.flowDraft = { id: null, name: '示例：每 30 分钟倒卖一轮', interval_minutes: 30, enabled: false, blocks: seq };
    S.flowDirty = true; S.flowRes = null;
    drawFlows();
    toast('已填入示例模板，记得点保存', 'ok');
  };
  var del = V.querySelector('#flowDel');
  if (del) del.onclick = async function () {
    if (!confirm('删除流程「' + d.name + '」？')) return;
    try {
      await api('/api/flows/' + d.id, { method: 'DELETE' });
      S.flowDraft = null; S.flowDirty = false; S.flowRes = null;
      toast('已删除', 'ok');
      renderFlows();
    } catch (e) { toast('删除失败：' + e.message, 'err'); }
  };
  var sv = V.querySelector('#flowSave');
  if (sv) sv.onclick = function () { flowSave(); };
  var rn = V.querySelector('#flowRun');
  if (rn) rn.onclick = async function () {
    rn.disabled = true;
    try {
      var f = await flowSave(true);
      if (!f) return;
      var res = await api('/api/flows/' + f.id + '/run', { method: 'POST' });
      S.flowRes = res;
      V.querySelector('#flowResult').innerHTML = flowStepsHtml(res);
      toast(res.ok ? '跑完了：' + res.message : '中断：' + res.message, res.ok ? 'ok' : 'err');
      renderFlows();
    } catch (e) { toast('试运行失败：' + e.message, 'err'); }
    finally { rn.disabled = false; }
  };

  if (d) {
    var nm = V.querySelector('#flowName');
    if (nm) nm.oninput = function () { d.name = nm.value; flowMark(); };
    var iv = V.querySelector('#flowInterval');
    if (iv) iv.oninput = function () { d.interval_minutes = Number(iv.value) || 30; flowMark(); };
    var en = V.querySelector('#flowEnabled');
    if (en) {
      var st2 = 0;
      en.onclick = function () {
        var t = Date.now();
        if (t - st2 < 150) return;
        st2 = t;
        if (!S.flowDraft) return;
        S.flowDraft.enabled = !S.flowDraft.enabled;
        flowMark();
        var on = S.flowDraft.enabled;
        en.classList.toggle('on', on);
        var box = en.querySelector('input');
        if (box) box.checked = on;
        setTimeout(drawFlows, 0);
      };
    }
  }

  // 指针拖拽：按住拖到画布插入；不移动就是点击（积木展开 / 追加到末尾）
  function flowInsertIndex(clientY) {
    var blocks = document.querySelectorAll('#fcanvas .fblock');
    var idx = blocks.length;
    for (var i = 0; i < blocks.length; i++) {
      var r = blocks[i].getBoundingClientRect();
      if (clientY < r.top + r.height / 2) { idx = i; break; }
    }
    return idx;
  }

  function flowStartDrag(ev0, info) {
    if (!S.flowDraft) return;
    // 真实鼠标拖动时，浏览器会先启动原生「拖文本/拖图片」，把 pointermove 换成 pointercancel，
    // 幽灵就卡在原地不动——必须在按下和首次移动时都掐掉默认行为。
    if (ev0.cancelable) ev0.preventDefault();
    var sx = ev0.clientX, sy = ev0.clientY;
    var ghost = null, moved = false, srcEl = null, dropEl = null;
    var px = sx, py = sy, raf = 0, offX = -12, offY = -10;
    // 落位提示线：拖到哪里，就在那里画一条高亮线，松手前就知道会插在哪
    function showDrop(clientY) {
      var canvas = document.querySelector('#fcanvas');
      if (!canvas) return;
      var blocks = canvas.querySelectorAll('.fblock');
      if (!blocks.length) return;
      var cr = canvas.getBoundingClientRect();
      var idx = flowInsertIndex(clientY), y;
      if (idx >= blocks.length) {
        y = blocks[blocks.length - 1].getBoundingClientRect().bottom + 3;
      } else {
        y = blocks[idx].getBoundingClientRect().top - 3;
      }
      if (!dropEl) {
        dropEl = document.createElement('div');
        dropEl.className = 'fb-drop';
        document.body.appendChild(dropEl);
      }
      dropEl.style.left = (cr.left + 6) + 'px';
      dropEl.style.width = Math.max(40, cr.width - 12) + 'px';
      dropEl.style.top = y + 'px';
    }
    function dropOff() {
      if (dropEl) { dropEl.remove(); dropEl = null; }
    }
    // 跟手：pointermove 只记坐标，真正的写样式放到下一帧，避免一帧写十几次
    function paint() {
      raf = 0;
      if (!ghost) return;
      ghost.style.transform = 'translate3d(' + (px - offX) + 'px,' + (py - offY) + 'px,0)';
      showDrop(py);
    }
    function glass(on) {
      try {
        if (!window.LiquidGlass) return;
        if (on) window.LiquidGlass.suspend(); else window.LiquidGlass.resume();
      } catch (e) {}
    }
    function onMove(ev) {
      px = ev.clientX; py = ev.clientY;
      if (ev.cancelable) ev.preventDefault();
      if (!moved) {
        if (Math.abs(px - sx) + Math.abs(py - sy) < dragTol()) return;
        moved = true;
        document.body.classList.add('dragging');
        glass(true);   // 拖拽期间把折射滤镜降级成普通模糊，否则每帧重算位移图就是「卡」
        if (info.mode === 'move') {
          srcEl = document.querySelector('#fcanvas .fblock[data-i="' + info.from + '"]');
          if (srcEl) {
            var r0 = srcEl.getBoundingClientRect();
            offX = sx - r0.left;
            offY = sy - r0.top;
            // 整块跟着走，而不是只在光标旁边挂一个 12px 的小字
            ghost = srcEl.cloneNode(true);
            ghost.removeAttribute('data-i');
            ghost.className = 'fblock fb-ghost is-block';
            ghost.style.width = Math.round(r0.width) + 'px';
            srcEl.classList.add('dragging');
          }
        }
        if (!ghost) {
          ghost = document.createElement('div');
          ghost.className = 'fb-ghost';
          ghost.textContent = info.label || '积木';
        }
        document.body.appendChild(ghost);
        paint();
      }
      if (!raf) raf = requestAnimationFrame(paint);
    }
    function onUp(ev) {
      document.removeEventListener('pointermove', onMove);
      document.removeEventListener('pointerup', onUp);
      document.removeEventListener('pointercancel', onUp);
      if (raf) { cancelAnimationFrame(raf); raf = 0; }
      if (ghost) ghost.remove();
      dropOff();
      if (srcEl) srcEl.classList.remove('dragging');
      document.body.classList.remove('dragging');
      glass(false);
      // 拖动过程可能留下文本选区，不清掉的话松手后整页像被框选
      try { if (window.getSelection) window.getSelection().removeAllRanges(); } catch (e) {}
      var canvas = document.querySelector('#fcanvas');
      if (!moved) {
        if (info.mode === 'move') {
          S.flowOpen = S.flowOpen || {};
          var blk = (S.flowDraft.blocks || [])[info.from] || {};
          var k = info.from + ':' + blk.type;
          S.flowOpen[k] = !S.flowOpen[k];
          drawFlows();
        } else {
          var d0 = flowDef(info.type);
          if (!d0) return;
          S.flowDraft.blocks.push({ type: d0.type, params: flowDefaults(d0) });
          flowMark();
          drawFlows();
        }
        return;
      }
      if (!canvas) return;
      var cr = canvas.getBoundingClientRect();
      if (ev.clientX < cr.left || ev.clientX > cr.right || ev.clientY < cr.top - 60 || ev.clientY > cr.bottom + 60) return;
      var idx = flowInsertIndex(ev.clientY);
      if (info.mode === 'new') {
        var def = flowDef(info.type);
        if (!def) return;
        S.flowDraft.blocks.splice(idx, 0, { type: def.type, params: flowDefaults(def) });
      } else {
        var b = S.flowDraft.blocks.splice(info.from, 1)[0];
        if (!b) return;
        if (info.from < idx) idx -= 1;
        S.flowDraft.blocks.splice(idx, 0, b);
      }
      flowMark();
      drawFlows();
    }
    document.addEventListener('pointermove', onMove);
    document.addEventListener('pointerup', onUp);
    document.addEventListener('pointercancel', onUp);
  }

  // 块里带文字，浏览器默认会把拖动当「拖选文字/拖图片」，直接掐掉
  document.addEventListener('dragstart', function (e) {
    if (e.target && e.target.closest && e.target.closest('#fcanvas, .pblock')) e.preventDefault();
  });

  document.querySelectorAll('.pblock').forEach(function (el) {
    el.addEventListener('pointerdown', function (e) {
      if (e.button !== 0) return;
      var lb = el.querySelector('.pb-label');
      flowStartDrag(e, { mode: 'new', type: el.dataset.type, label: lb ? lb.textContent : '' });
    });
  });

  document.querySelectorAll('#fcanvas .fb-head').forEach(function (el) {
    el.addEventListener('pointerdown', function (e) {
      if (e.button !== 0) return;
      if (e.target.closest('button')) return;
      var i = Number(el.dataset.i);
      var blk = (S.flowDraft && S.flowDraft.blocks || [])[i];
      var def = blk ? flowDef(blk.type) : null;
      flowStartDrag(e, { mode: 'move', from: i, label: (def && def.label) || '' });
    });
  });

  // 参数、上下移、删除
  document.querySelectorAll('#fcanvas [data-k]').forEach(function (el) {
    el.onchange = function () {
      var i = Number(el.dataset.i), k = el.dataset.k;
      var def = flowDef(S.flowDraft.blocks[i].type);
      var spec = ((def && def.params) || []).filter(function (x) { return x.k === k; })[0];
      var v = el.value;
      if (spec && spec.t === 'number') v = Number(v);
      S.flowDraft.blocks[i].params[k] = v;
      flowMark();
      if (spec && spec.t === 'select') drawFlows();
    };
  });
  document.querySelectorAll('#fcanvas [data-up]').forEach(function (el) {
    el.onclick = function (e) { e.stopPropagation(); flowMove(Number(el.dataset.up), Number(el.dataset.up) - 1); };
  });
  document.querySelectorAll('#fcanvas [data-down]').forEach(function (el) {
    el.onclick = function (e) { e.stopPropagation(); flowMove(Number(el.dataset.down), Number(el.dataset.down) + 1); };
  });
  document.querySelectorAll('#fcanvas [data-del]').forEach(function (el) {
    el.onclick = function (e) {
      e.stopPropagation();
      S.flowDraft.blocks.splice(Number(el.dataset.del), 1);
      flowMark();
      drawFlows();
    };
  });
}

async function flowSave(silent) {
  var d = S.flowDraft;
  if (!d) return null;
  var body = {
    name: d.name || '新流程',
    interval_minutes: Number(d.interval_minutes) || 30,
    enabled: !!d.enabled,
    trigger_kind: d.trigger_kind || 'interval',
    trigger_json: (d.trigger_kind === 'condition' && d.trigger_json) ? d.trigger_json : {},
    blocks: d.blocks
  };
  try {
    var f = d.id
      ? await api('/api/flows/' + d.id, { method: 'PATCH', body: JSON.stringify(body) })
      : await api('/api/flows', { method: 'POST', body: JSON.stringify(body) });
    S.flowDraft = flowClone(f);
    S.flowDirty = false;
    if (!silent) toast('流程已保存', 'ok');
    await renderFlows();
    return f;
  } catch (e) {
    toast('保存失败：' + e.message, 'err');
    return null;
  }
}

async function loadFlowRuns() {
  if (!S.flowDraft || !S.flowDraft.id) return;
  try {
    var r = await api('/api/flows/' + S.flowDraft.id + '/runs?limit=8');
    S.flowRuns = r.rows || [];
  } catch (e) { S.flowRuns = []; }
}

async function renderFlows() {
  var data = await api('/api/flows');
  S.flowCatalog = data.catalog;
  S.flows = data.rows || [];
  if (S.flowDraft && S.flowDraft.id) {
    var hit = S.flows.filter(function (f) { return f.id === S.flowDraft.id; })[0];
    if (!hit) { S.flowDraft = null; S.flowDirty = false; }
    else if (!S.flowDirty) { S.flowDraft = flowClone(hit); }
  }
  if (!S.flowDraft && S.flows.length) { S.flowDraft = flowClone(S.flows[0]); S.flowDirty = false; }
  drawFlows();
}

/* ---------------- 路由 ---------------- */
var ROUTES = { board: renderBoard, compare: renderCompare, recommend: renderRecommend,
               detail: renderDetail, hold: renderHold, craft: renderCraft,
               flows: renderFlows, tasks: function (u) { return window.Studio.render(u); },
               remote: function () { return window.Remote.render(); },
               calib: renderCalib, logs: renderLogs, settings: renderSettings };

var PAGE_META = {
  board: ['行情看板', '全部子弹品种的实时价、信号与 7 日预测'],
  compare: ['多品对比', '同区间收益率对比，最多 6 个品种'],
  recommend: ['推荐', '现在最值得下手的几款，附教学视频点名的价位'],
  detail: ['品种分析', 'K 线、技术指标与未来价格区间'],
  hold: ['持仓成交', '持仓成本、浮动盈亏与历史成交'],
  craft: ['特勤处制造', '配方成本、ROI 与自动排产'],
  flows: ['流程编排', '用积木拼出你自己的自动化流程，到点自动跑'],
  tasks: ['自动任务', '录制一段真实操作，立刻变成可回放的步骤'],
  remote: ['远程画面', '在网页里看游戏画面并直接操作'],
  calib: ['界面标定', '屏幕锚点与识别区域，决定自动操作能不能跑'],
  logs: ['运行日志', '调度器与每次执行的记录'],
  settings: ['参数设置', '外观主题、倒卖策略、风控档位与调度']
};

function setPageMeta(name) {
  var m = PAGE_META[name] || PAGE_META.board;
  var t = $('#title'), s = $('#subtitle');
  if (t) t.textContent = m[0];
  if (s) s.textContent = m[1];
  document.title = m[0] + ' · 倒子弹助手';
}

// 渲染串行队列：保证「最后点的页面最后写入」，避免慢请求覆盖新页面
var _renderChain = Promise.resolve();

/* scope：当前页面的 section；didRender：这一趟是否真的重建了 DOM。
   复用旧 DOM 时滤镜节点都还在，什么都不用做 —— 一旦扫描就会强制重排，画面抖一下。 */
function afterShow(scope, didRender) {
  var root = scope || $('#view');
  /* 只 resize 当前这页里的图表：容器在别的 section（display:none）时 resize 拿不到尺寸，
     还会多算一次布局。切页时真正需要重算的是「刚显示出来、原来尺寸为 0」的那一个。 */
  [S.chart, S.fchart, S.cmpChart].forEach(function (c) {
    if (!c || !c.resize) return;
    var dom = null;
    try { dom = c.getDom(); } catch (e) {}
    if (dom && root && !root.contains(dom)) return;
    try { c.resize(); } catch (e) {}
  });
  if (!didRender) return;
  /* 放到两帧之后：先让新内容上屏，再补折射滤镜，避免同一帧里重排 */
  requestAnimationFrame(function () {
    requestAnimationFrame(function () {
      if (window.LiquidGlass && window.LiquidGlass.refresh) {
        try { window.LiquidGlass.refresh(root); } catch (e) {}
      }
    });
  });
}

async function route(force) {
  var h = (location.hash || '#/board').replace('#/', '');
  var parts = h.split('/');
  var name = parts[0] || 'board';
  var arg = parts[1];
  if (name !== 'detail' && !ROUTES[name]) name = 'board';
  /* 导航与页面都只写「真的变了的那一个」：原来逐个 toggle 12 个节点，等于每帧刷 12 次 class、
     触发多轮样式重算，正是那篇讲闪烁的文章说的「一条语句展开成多次 DOM 写入」。 */
  document.querySelectorAll('#nav a').forEach(function (a) {
    var on = a.dataset.r === name;
    if (a.classList.contains('on') !== on) a.classList.toggle('on', on);
  });
  setPageMeta(name);
  var host = $('#view');
  var target = viewOf(name);
  /* 只切显示，不动别的页面的 DOM —— 这样切回来是瞬时的，没有清空再填的一段空白 */
  if (!S.curView) {
    /* 首屏兜底：直接进 #/settings 这类深链接时，只有一个 active 能留下 */
    Array.prototype.forEach.call(host.children, function (s) {
      if (s !== target) s.classList.remove('active');
    });
  } else if (S.curView !== target) {
    S.curView.classList.remove('active');
  }
  if (!target.classList.contains('active')) target.classList.add('active');
  S.curView = target;
  if (!S.shownAt) S.shownAt = {};
  if (!S.renderedKey) S.renderedKey = {};
  /* 每个页面各记一个「上次渲染时的 hash」：只要 hash 没变、页面里已经有内容，就直接复用原 DOM。
     不再看时间间隔 —— 之前卡 15 秒，用户来回点两下就超时重绘，那一帧空白正是「闪」的来源。
     要拿最新数字的页面，页内有刷新按钮（看板「立即抓取行情」、推荐「刷新」），或等定时任务重算。 */
  if (!force && S.renderedKey[name] === h && target.childElementCount) {
    /* 复用 DOM 时也要看一眼有没有「从名单点品种跳过来」的待办脚本 */
    maybeShowFlowScript();
    afterShow(target, false);
    return;
  }
  S.renderedKey[name] = h;
  if (!target.childElementCount) target.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    var job = _renderChain.then(function () {
      return name === 'detail' ? renderDetail(arg) : (ROUTES[name] || renderBoard)();
    });
    _renderChain = job.catch(function () {});
    await job;
    if (name === 'settings') mountAccountCard();
    S.shownAt[name] = Date.now();
  } catch (e) {
    target.innerHTML = '<div class="card"><div class="empty">加载失败：' + esc(e.message) + '</div></div>';
  }
  afterShow(target, true);
}

/* ---------------- 账号与主题 ---------------- */
async function loadMe() {
  try {
    var me = await api('/api/auth/me');
    S.me = me.user;
    var nm = $('#userName'), av = $('#userAv');
    if (nm) nm.textContent = me.user.username;
    if (av) av.textContent = String(me.user.username || '?').slice(0, 1).toUpperCase();
    // 拆分部署走 API Key，不涉及账号密码，别弹这条误导提示
    if (me.default_password && !(window.DA && window.DA.remote)) {
      toast('默认密码仍是 admin123，建议到「参数设置」里改掉', 'err');
    }
  } catch (e) { console.warn('读取账号信息失败', e); }
}

/* ---------------- 设置页：二级导航 / 卡片折叠 / 全参数 GUI ---------------- */
var CFG_SEC_LABEL = {
  server: '服务', market: '行情采集', tax: '税费', flip: '倒卖', craft: '制造',
  scheduler: '调度', strategy: '打法', predict: '预测', indicators: '技术指标',
  recommend: '推荐排名', ui: '界面', auth: '登录', appearance: '外观', daily: '每日',
  risk: '风控', game: '游戏', ocr: 'OCR', notify: '通知', hei: '防黑屋'
};

/* 每个配置键的对外说法：l 中文名、h 一句说明、k 控件类型、g 分组、o 枚举选项、u 单位 */
var CFG_META = {
  server: {
    _g: { net: '监听与进程' },
    host: { l: '监听地址', h: '127.0.0.1 只有本机能访问；0.0.0.0 同网段也能连', g: 'net' },
    port: { l: '端口', h: '默认 8765，被占用时改这里', g: 'net', k: 'int' },
    open_browser: { l: '启动时自动开网页', h: '双击 start.bat 后自动打开浏览器', g: 'net' },
    engine: { l: '后端引擎', h: 'granian 最快；auto = 优先 granian，起不来退回 uvicorn', g: 'net', k: 'enum', o: [['granian', 'granian（推荐）'], ['auto', '自动选择'], ['uvicorn', 'uvicorn']] },
    workers: { l: '进程数', h: 'Windows 上 granian 只能 1 个进程，多线程靠下面的线程数', g: 'net', k: 'int' },
    runtime_mode: { l: '运行模式', h: 'mt = 多线程，st = 单线程', g: 'net', k: 'enum', o: [['mt', '多线程 mt'], ['st', '单线程 st']] },
    runtime_threads: { l: '工作线程数', h: '异步运行时线程数，调大能多扛并发', g: 'net', k: 'int' },
    runtime_blocking_threads: { l: '阻塞线程数', h: '0 = 跟工作线程一致；ASGI 下不能大于 1', g: 'net', k: 'int' },
    blocking_threads: { l: 'WSGI 阻塞线程', h: '只在 uvicorn + WSGI 时有意义，留 1 即可', g: 'net', k: 'int' },
    backlog: { l: '连接排队上限', h: '同时等待处理的连接数上限', g: 'net', k: 'int' }
  },
  market: {
    source: { l: '行情源', h: '目前只支持 paodao.org 公开报价页', k: 'enum', o: [['paodao', 'paodao.org 跑刀报价']] },
    poll_minutes: { l: '抓取间隔', h: '每隔多少分钟抓一次行情', k: 'min' },
    backfill_days: { l: '首次回填天数', h: '第一次启动时造多少天历史，用来算指标', k: 'day' },
    min_poll_jitter_sec: { l: '抓取抖动', h: '在间隔上随机多加几秒，别每次都整点', k: 'sec' },
    currency: { l: '货币单位', h: '界面上显示的单位名' }
  },
  tax: {
    sell_fee_pct: { l: '交易手续费', h: '卖出时扣掉的百分比，算净利时已包含', k: 'pct' }
  },
  flip: {
    _g: { on: '开关', gate: '门槛', size: '下单规模', range: '品种范围' },
    enabled: { l: '启用自动倒卖', h: '关闭后调度器不会下单', g: 'on' },
    min_profit_pct: { l: '最低净利率', h: '含手续费后的利润空间，低于这个不买', g: 'gate', k: 'pct' },
    min_profit_abs: { l: '单发最低利润', h: '价差太小的品种不值得占仓位', g: 'gate', k: 'money' },
    max_items_per_cycle: { l: '每轮最多开仓品种', h: '一轮最多同时买几个品种', g: 'size', k: 'int' },
    budget_per_cycle: { l: '每轮预算', h: '一次循环最多动用多少哈夫币', g: 'size', k: 'money' },
    max_qty_per_item: { l: '单品种最大数量', h: '单个品种一次最多买多少发', g: 'size', k: 'int' },
    min_grade: { l: '最低等级', h: '只看这个等级及以上的子弹（1–6）', g: 'range', k: 'int' },
    max_grade: { l: '最高等级', h: '太贵的档位不参与', g: 'range', k: 'int' },
    only_signal_buy: { l: '只买买入信号', h: '开着时只碰信号为买入/强烈买入的', g: 'gate' },
    sell_on_target: { l: '到价自动卖', h: '持仓到了目标价自动挂单', g: 'gate' }
  },
  craft: {
    _g: { on: '开关', plan: '排产' },
    live: { l: '真机制造', h: '关闭只记账；打开会在游戏里真的点制造', g: 'on' },
    enabled: { l: '启用自动制造', h: '关掉后不会自动排产', g: 'on' },
    max_slots: { l: '制造台数量', h: '技术中心/工作台/制药台/防具台，默认 4', g: 'plan', k: 'int' },
    min_roi_pct: { l: '最低 ROI', h: '低于这个利润率不排这条配方', g: 'plan', k: 'pct' },
    daily_limit_per_recipe: { l: '每配方每日上限', h: '同一条配方一天最多排几次', g: 'plan', k: 'int' },
    exclude: { l: '排除的配方', h: '买不到或没解锁的配方 id，留空表示都参与', k: 'list' },
    auto_fill: { l: '材料一键补齐', h: '开造前自动点游戏里的一键补齐', g: 'plan' }
  },
  scheduler: {
    enabled: { l: '启用自动任务', h: '总开关，关掉所有周期任务都停', k: 'bool' },
    flip_interval_minutes: { l: '倒卖间隔', h: '多久跑一轮倒卖', k: 'min' },
    craft_interval_minutes: { l: '排产间隔', h: '多久看一次要不要排产', k: 'min' },
    predict_interval_minutes: { l: '预测间隔', h: '多久重算一次价格预测', k: 'min' },
    settle_seconds: { l: '完工结算间隔', h: '多少秒查一次有没有造完的', k: 'sec' },
    guard_check_seconds: { l: '风控巡检间隔', h: '多少秒检查一次动作预算与休息', k: 'sec' }
  },
  strategy: {
    _g: { base: '总开关', day: '日抛打法', hold: '囤货打法' },
    enabled: { l: '启用双打法', h: '关掉后所有品种都按普通信号处理', g: 'base' },
    'day.min_space_pct': { l: '离近期最高空间', h: '日抛门槛：现价离近期最高至少差这么多', g: 'day', k: 'pct' },
    'day.min_unit_profit': { l: '单发最低利润', h: '一发至少赚这么多才值得日抛', g: 'day', k: 'money' },
    'day.min_grade': { l: '最低等级', h: '日抛只看这几档', g: 'day', k: 'int' },
    'day.max_grade': { l: '最高等级', h: '日抛上限档位', g: 'day', k: 'int' },
    'day.batch': { l: '每批数量', h: '一次买多少发，习惯 200 发一组', g: 'day', k: 'int' },
    'day.buy_window': { l: '买入时段', h: '只在段内买（跨夜可用 22:00 → 09:00）', g: 'day', k: 'timepair' },
    'day.sell_window': { l: '卖出时段', h: '挂单在这段时间里出掉', g: 'day', k: 'timepair' },
    'day.sell_off_high_pct': { l: '挂单让价', h: '比近期最高再低一点，成交更快', g: 'day', k: 'pct' },
    'day.stop_pct': { l: '止损', h: '跌破成本这么多立刻离场', g: 'day', k: 'pct' },
    'day.max_hold_hours': { l: '最长持仓', h: '超过这么多小时没成交就按现价让 1% 走', g: 'day', k: 'hour' },
    'hold.min_drop_pct': { l: '30 日跌幅门槛', h: '跌够这么多才考虑囤', g: 'hold', k: 'pct' },
    'hold.min_net_pct': { l: '最低净利', h: '囤货要求的利润空间', g: 'hold', k: 'pct' },
    'hold.min_grade': { l: '最低等级', h: '囤货只看这个等级以上', g: 'hold', k: 'int' },
    'hold.target_pct': { l: '目标涨幅', h: '回到这个涨幅就挂卖', g: 'hold', k: 'pct' },
    'hold.max_days': { l: '参考持仓天数', h: '界面上提示大概拿几天', g: 'hold', k: 'day' },
    'hold.max_capital': { l: '单品种资金上限', h: '一个品种最多压多少钱', g: 'hold', k: 'money' },
    'hold.sell_window': { l: '卖出时段', h: '囤货到价后在这段时间挂单', g: 'hold', k: 'timepair' },
    'hold.stop_pct': { l: '止损', h: '跌破成本这么多止损', g: 'hold', k: 'pct' }
  },
  predict: {
    _g: { on: '开关', model: '模型参数', conf: '置信度' },
    enabled: { l: '启用价格预测', h: '关掉后看板不显示预测列', g: 'on' },
    horizon_days: { l: '看板预测天数', h: '看板那一列预测几天后', g: 'model', k: 'day' },
    detail_horizon_days: { l: '详情预测天数', h: '详情页默认预测几天', g: 'model', k: 'day' },
    trend_tau_days: { l: '趋势衰减 τ', h: '趋势能撑多久，大 = 更相信长期方向', g: 'model', k: 'day' },
    revert_tau_days: { l: '回归衰减 τ', h: '偏离均线后多久回归，小 = 回归更快', g: 'model', k: 'day' },
    band_z: { l: '区间宽度系数', h: '1.2816 ≈ 80% 置信区间', g: 'model', k: 'float' },
    decay: { l: '加权衰减', h: '拟合时旧数据权重，0.985 约等于半衰期 46 天', g: 'model', k: 'float' },
    min_samples: { l: '最少样本', h: '不够这么多根就不给预测', g: 'model', k: 'int' },
    history_days: { l: '历史窗口', h: '用最近多少天的日线拟合', g: 'model', k: 'day' },
    cache_ttl_sec: { l: '缓存有效期', h: '多少秒内重复请求直接给缓存', g: 'model', k: 'sec' },
    flat_pct: { l: '震荡阈值', h: '涨跌在这个范围内算「震荡」', g: 'model', k: 'pct' },
    revert_ma_days: { l: '回归基准均线', h: '偏离哪条均线算偏离', g: 'model', k: 'day' },
    conf_base: { l: '置信度基数', h: '置信度 = 基数 + 拟合项 + 波动项', g: 'conf', k: 'float' },
    conf_r2: { l: '拟合权重', h: 'R² 越好置信度越高', g: 'conf', k: 'float' },
    conf_vol: { l: '波动权重', h: '波动越小置信度越高', g: 'conf', k: 'float' }
  },
  indicators: {
    _g: { ma: '均线', osc: '摆动指标', vol: '量与波动', risk: '风险与胜率' },
    ma_fast: { l: '快线周期', h: 'K 线图上的第一条均线', g: 'ma', k: 'int' },
    ma_mid: { l: '中线周期', h: '第二条均线', g: 'ma', k: 'int' },
    ma_slow: { l: '慢线周期', h: '第三条均线，也用于均线偏离', g: 'ma', k: 'int' },
    rsi_n: { l: 'RSI 周期', h: '默认 14', g: 'osc', k: 'int' },
    macd_fast: { l: 'MACD 快线', h: '默认 12', g: 'osc', k: 'int' },
    macd_slow: { l: 'MACD 慢线', h: '默认 26，必须大于快线', g: 'osc', k: 'int' },
    macd_signal: { l: 'MACD 信号线', h: '默认 9', g: 'osc', k: 'int' },
    boll_n: { l: '布林周期', h: '默认 20', g: 'vol', k: 'int' },
    boll_k: { l: '布林倍数', h: '默认 2 倍标准差', g: 'vol', k: 'float' },
    atr_n: { l: 'ATR 周期', h: '真实波幅，默认 14', g: 'vol', k: 'int' },
    kdj_n: { l: 'KDJ 周期', h: '默认 9', g: 'osc', k: 'int' },
    kdj_m1: { l: 'KDJ K 平滑', h: '默认 3', g: 'osc', k: 'int' },
    kdj_m2: { l: 'KDJ D 平滑', h: '默认 3', g: 'osc', k: 'int' },
    cci_n: { l: 'CCI 周期', h: '默认 14', g: 'osc', k: 'int' },
    willr_n: { l: '威廉 %R 周期', h: '默认 14', g: 'osc', k: 'int' },
    roc_n: { l: 'ROC 周期', h: '变化率，默认 12', g: 'osc', k: 'int' },
    mfi_n: { l: 'MFI 周期', h: '资金流量指标，默认 14', g: 'osc', k: 'int' },
    vol_fast: { l: '量比快线', h: '默认 5', g: 'vol', k: 'int' },
    vol_slow: { l: '量比慢线', h: '默认 20，必须大于快线', g: 'vol', k: 'int' },
    mdd_n: { l: '最大回撤窗口', h: '默认看 30 根', g: 'risk', k: 'int' },
    dip_n: { l: '低吸样本数', h: '统计多少根里的低吸成败', g: 'risk', k: 'int' },
    dip_take: { l: '低吸目标涨幅', h: '低吸后涨这么多算赢', g: 'risk', k: 'pct' },
    dip_within: { l: '低吸观察窗口', h: '几根之内达到目标算赢', g: 'risk', k: 'int' },
    sharpe_n: { l: '夏普窗口', h: '默认 60 根', g: 'risk', k: 'int' },
    support_lookback: { l: '支撑阻力回看', h: '用多少根算支撑位与阻力位', g: 'risk', k: 'int' },
    vol_window: { l: '波动率窗口', h: '年化波动率用多少根算', g: 'vol', k: 'int' },
    pctile_window: { l: '分位窗口', h: '「30 日分位」的实际窗口', g: 'risk', k: 'int' },
    trend_window: { l: '趋势强度窗口', h: '拟合斜率用多少根', g: 'risk', k: 'int' },
    range_window: { l: '高低区间窗口', h: '30 日高低位用的是多少根', g: 'risk', k: 'int' }
  },
  recommend: {
    _g: { weight: '权重', adj: '加减分', out: '输出' },
    score_w: { l: '评分权重', h: '综合评分在排名里占多少', g: 'weight', k: 'float' },
    net_w: { l: '净利权重', h: '净利率在排名里占多少', g: 'weight', k: 'float' },
    net_min: { l: '净利计分下限', h: '净利低于这个按这个算', g: 'weight', k: 'pct' },
    net_max: { l: '净利计分上限', h: '净利高于这个按这个算，防止离谱值霸榜', g: 'weight', k: 'pct' },
    up_bonus: { l: '看涨加成', h: '预测看涨额外加分', g: 'adj', k: 'float' },
    conf_w: { l: '置信度权重', h: '预测置信度换算成加分的系数', g: 'adj', k: 'float' },
    exp_w: { l: '预期涨幅权重', h: '预期涨幅换算成加分的系数', g: 'adj', k: 'float' },
    exp_cap: { l: '预期涨幅封顶', h: '预期涨幅最多按这么多算', g: 'adj', k: 'pct' },
    down_penalty: { l: '看跌扣分', h: '预测看跌扣这么多分', g: 'adj', k: 'float' },
    hold_bonus: { l: '囤货加成', h: '囤货打法额外加一点分', g: 'adj', k: 'float' },
    limit: { l: '推荐条数', h: '推荐页显示前几名', g: 'out', k: 'int' }
  },
  ui: {
    _g: { board: '看板与图表', limit: '上限', glass: '界面性能', misc: '其他' },
    cmp_max: { l: '对比最多品种', h: '多品对比页最多同时放几条线', g: 'board', k: 'int' },
    kline_days: { l: 'K 线档位', h: '详情页右上那排天数按钮', g: 'board', k: 'numlist' },
    board_limit: { l: '看板行数上限', h: '一次最多返回多少行', g: 'board', k: 'int' },
    hud_poll_sec: { l: '顶栏刷新间隔', h: '余额、浮盈这些多少秒刷一次', g: 'board', k: 'sec' },
    bg_max_mb: { l: '背景图上限', h: '上传自定义背景允许的最大体积', g: 'limit', k: 'mb' },
    drag_threshold_px: { l: '拖拽阈值', h: '鼠标移动超过多少像素才算拖动', g: 'limit', k: 'px' },
    glass_max_card: { l: '卡片玻璃面积', h: '超过这个像素面积不做液态玻璃（性能保护）', g: 'glass', k: 'px' },
    glass_max_stat: { l: '统计卡玻璃面积', h: '同上，统计卡的上限', g: 'glass', k: 'px' },
    glass_max_toast: { l: '提示条玻璃面积', h: '同上，浮层提示的上限', g: 'glass', k: 'px' },
    glass_max_auth: { l: '登录框玻璃面积', h: '同上，登录卡的��限', g: 'glass', k: 'px' },
    perf_mode: { l: '性能模式', h: '关掉模糊与动画，老机器更流畅', g: 'glass' },
    nav_order: { l: '侧栏顺序', h: '在侧栏拖出来的顺序，一般不用手改', g: 'misc', k: 'list' }
  },
  auth: {
    enabled: { l: '启用登录鉴权', h: '关掉后任何人打开网页都能操作，慎用' },
    session_days: { l: '登录保持天数', h: '多少天内不用重新登录', k: 'day' }
  },
  appearance: {
    _g: { theme: '主题', img: '背景图' },
    mode: { l: '主题模式', h: '本工具固定深色，改这里会被强制回 dark', g: 'theme', k: 'enum', o: [['dark', '深色'], ['light', '亮色']] },
    bg: { l: '背景', h: '照片 / 纯色 / 自定义图片', g: 'theme', k: 'enum', o: [['photo', '风景照片'], ['none', '纯色'], ['custom', '自定义图片']] },
    accent: { l: '强调色', h: '按钮、选中态与图表主线', g: 'theme', k: 'enum', o: [['terracotta', '赤陶（默认）'], ['azure', '靛蓝'], ['moss', '松绿'], ['plum', '梅紫']] },
    glass: { l: '玻璃强度', h: '越厚折射越明显，显卡开销也越大', g: 'theme', k: 'enum', o: [['thin', '轻薄'], ['standard', '标准'], ['thick', '厚']] },
    clarity: { l: '清晰度', h: '清晰 = 卡片实底字最清楚；通透 = 照片透出来', g: 'theme', k: 'enum', o: [['clear', '清晰（默认）'], ['glass', '通透']] },
    density: { l: '表格密度', h: '紧凑一屏能多看几行', g: 'theme', k: 'enum', o: [['comfortable', '舒适'], ['compact', '紧凑']] },
    bg_image: { l: '背景图版本', h: '上传后自动写入，不用手改', g: 'img' }
  },
  daily: {
    login_reward: { l: '领取上线奖励', h: '每天自动进邮箱点领取' },
    claim_time: { l: '领奖时间', h: '几点去领，会随机往后错几分钟', k: 'time' },
    report_time: { l: '日报时间', h: '几点汇总当天成交', k: 'time' }
  },
  risk: {
    _g: { preset: '档位', hours: '时段', budget: '动作预算', human: '拟人', safety: '兜底' },
    preset: { l: '风控档位', h: '切换会立刻改写下面整组数字', g: 'preset', k: 'enum', o: [['steady', '稳健'], ['standard', '标准'], ['aggressive', '激进']] },
    ignore_active_hours: { l: '忽略活跃时段', h: '开着随时能跑，关掉只在上面的时段内动作', g: 'hours' },
    active_hours: { l: '活跃时段', h: '仅当上面开关关闭时生效', g: 'hours', k: 'timepair' },
    weekend_rest: { l: '周末休息', h: '周六日不自动动作', g: 'hours' },
    max_actions_per_hour: { l: '每小时动作上限', h: '点击与按键都算一次', g: 'budget', k: 'int' },
    daily_action_budget: { l: '每日动作预算', h: '一天最多动多少次', g: 'budget', k: 'int' },
    session_max_minutes: { l: '单会话最长', h: '连续跑这么久就收工冷却', g: 'budget', k: 'min' },
    break_every_n: { l: '每 N 次长休息', h: '动作累计这么多次后强制休息', g: 'budget', k: 'int' },
    break_seconds: { l: '长休息时长', h: '随机在这个区间里取', g: 'budget', k: 'secpair' },
    cooldown_after_session: { l: '收工冷却', h: '收工后随机等这么久再开工', g: 'budget', k: 'secpair' },
    max_retry_on_fail: { l: '失败重试次数', h: '认不出界面时最多重试几次', g: 'safety', k: 'int' },
    stop_on_unknown_ui: { l: '认不出界面就停', h: '强烈建议保持开启', g: 'safety' },
    human_click: { l: '拟人点击', h: '按下时长随机化', g: 'human' },
    jitter: { l: '落点抖动', h: '点击位置随机偏移几个像素', g: 'human' },
    fatigue: { l: '疲劳递增', h: '跑越久动作越慢', g: 'human' }
  },
  game: {
    _g: { win: '窗口', input: '操作方式', boot: '一键安装' },
    window_title: { l: '窗口标题', h: '用来找游戏窗口的关键字', g: 'win' },
    base_resolution: { l: '基准分辨率', h: '标定坐标以这个尺寸为基准', g: 'win', k: 'numlist' },
    require_borderless: { l: '要求无边框', h: '窗口比例不对时拒绝操作', g: 'win' },
    require_foreground: { l: '要求前台', h: '操作前把窗口切到最前', g: 'win' },
    input_mode: { l: '操作方式', h: 'background 不抢你的鼠标键盘', g: 'input', k: 'enum', o: [['background', '后台投递（不抢鼠标）'], ['foreground', '前台模拟']] },
    profile: { l: '标定文件', h: '界面标定存成的坐标文件', g: 'input' },
    shot_steps: { l: '逐步截图', h: '每一步都留截图，便于排查', g: 'input' },
    'boot.installer_url': { l: '安装包地址', h: '留空就从本地 data/download 找', g: 'boot' },
    'boot.install_args': { l: '静默安装参数', h: '常见是 /S 或 /SILENT', g: 'boot' },
    'boot.install_timeout_s': { l: '安装超时', h: '超过这么久算装失败', g: 'boot', k: 'sec' },
    'boot.exe_path': { l: '客户端路径', h: '填了就优先用它启动', g: 'boot' },
    'boot.launcher_path': { l: '启动器路径', h: '有启动器就填，启动后会自动点开始游戏', g: 'boot' },
    'boot.launch_args': { l: '启动参数', h: '附加到启动命令后面', g: 'boot' },
    'boot.search_dirs': { l: '搜索目录', h: '常见安装目录，逗号分隔', g: 'boot', k: 'list' },
    'boot.wait_window_s': { l: '等窗口时间', h: '启动后等多久找窗口', g: 'boot', k: 'sec' },
    'boot.hall_template': { l: '大厅模板图', h: '配置后能自动判断已登录', g: 'boot' }
  },
  ocr: {
    enabled: { l: '启用 OCR', h: '读价格、读倒计时要用它' },
    lang: { l: '识别语言', h: '例如 en、ch_sim', k: 'list' },
    min_confidence: { l: '最低置信度', h: '低于这个就当没认出来', k: 'float' }
  },
  notify: {
    desktop: { l: '桌面通知', h: '关键事件弹系统通知' },
    webhook: { l: 'Webhook 地址', h: '满仓、异常时推一条到这里', k: 'url' }
  },
  hei: {
    _g: { cap: '额度限制' },
    enabled: { l: '启用额度限制', h: '到上限自动停手；默认关闭，想稳就打开', g: 'cap' },
    daily_profit_cap: { l: '每日实现收益上限', h: '0 = 不限制，单位哈夫币', g: 'cap', k: 'money' },
    daily_trade_cap: { l: '每日成交笔数上限', h: '0 = 不限制', g: 'cap', k: 'int' },
    daily_minutes_cap: { l: '每日操作分钟上限', h: '0 = 不限制', g: 'cap', k: 'min' }
  }
};

/* ---------------- 环境自检（设置页「环境」卡） ---------------- */
function envDotClass(st) { return st === 'ok' ? 'ok' : (st === 'warn' ? 'warn' : 'bad'); }

function envRowHtml(it) {
  var act = it.fixable
    ? '<button class="btn sm" data-envfix="' + esc(it.key) + '">修复</button>'
    : '';
  var hint = it.hint ? '<div class="hint">' + esc(it.hint) + '</div>' : '';
  return '<tr>' +
    '<td style="text-align:left;width:104px;white-space:nowrap"><span class="dot ' + envDotClass(it.status) + '"></span> ' + esc(it.label) + '</td>' +
    '<td style="text-align:left;word-break:break-all;white-space:normal">' + esc(it.detail) + hint + '</td>' +
    '<td style="text-align:right;width:76px">' + act + '</td>' +
  '</tr>';
}

async function renderEnvBody() {
  var box = document.getElementById('envBody');
  if (!box) return;
  var d;
  try { d = await api('/api/env/check'); }
  catch (e) { box.innerHTML = '<div class="hint">检测失败：' + esc(e.message) + '</div>'; return; }
  S.env = d;
  var s = d.summary || {};
  var pip = (d.env && d.env.pip) || {};
  var rows = (d.items || []).map(envRowHtml).join('');
  box.innerHTML =
    '<div class="row between mb-12" style="align-items:center;flex-wrap:wrap;gap:8px">' +
      '<div class="row" style="gap:16px;align-items:center;font-size:12.5px">' +
        '<span><span class="dot ok"></span> 正常 ' + (s.ok || 0) + '</span>' +
        '<span><span class="dot warn"></span> 提醒 ' + (s.warn || 0) + '</span>' +
        '<span><span class="dot bad"></span> 异常 ' + (s.fail || 0) + '</span>' +
      '</div>' +
      '<div class="row" style="gap:8px">' +
        '<button class="btn sm" id="envRecheck">重新检测</button>' +
        '<button class="btn sm primary" id="envAuto">一键配置环境</button>' +
      '</div>' +
    '</div>' +
    '<div style="max-height:380px;overflow:auto"><table class="tbl" style="table-layout:fixed">' + rows + '</table></div>' +
    (pip && pip.running ? '<div class="hint">依赖正在后台装：' + esc(pip.last || '') + '</div>' : '') +
    (pip && !pip.running && pip.last ? '<div class="hint">上次依赖操作：' + esc(pip.last) + '</div>' : '') +
    '<div class="hint" style="word-break:break-all">检测于 ' + esc(d.checked_at || '') + ' · 根目录 ' + esc((d.env || {}).root || '') + '</div>';

  var re = document.getElementById('envRecheck');
  if (re) re.onclick = function () { renderEnvBody(); };
  var au = document.getElementById('envAuto');
  if (au) au.onclick = function () { envAuto(au); };
  box.querySelectorAll('[data-envfix]').forEach(function (b) {
    b.onclick = function () { envFix([b.dataset.envfix], b); };
  });
}

async function envFix(keys, btn) {
  if (btn) { btn.disabled = true; btn.textContent = '修复中…'; }
  try {
    var d = await api('/api/env/fix', { method: 'POST', body: JSON.stringify({ keys: keys }) });
    (d.results || []).forEach(function (r) { toast(r.msg, r.ok ? 'ok' : 'err'); });
  } catch (e) { toast('修复失败：' + e.message, 'err'); }
  await renderEnvBody();
}

async function envAuto(btn) {
  if (btn) { btn.disabled = true; btn.textContent = '配置中…'; }
  try {
    var d = await api('/api/env/autoconfig', { method: 'POST', body: '{}' });
    (d.results || []).forEach(function (r) { toast(r.msg, r.ok ? 'ok' : 'err'); });
    if (d.check) S.env = d.check;
  } catch (e) { toast('一键配置失败：' + e.message, 'err'); }
  await renderEnvBody();
}

function initSetNav(V) {
  var bar = V.querySelector('#setBar');
  if (!bar) return;
  var cards = Array.prototype.slice.call(V.querySelectorAll('.card'));
  var items = [];
  cards.forEach(function (cd, i) {
    var h2 = cd.querySelector('h2');
    if (!h2) return;
    if (!cd.id) cd.id = 'setcard-' + i;
    h2.classList.add('foldable');
    h2.title = '点一下折叠 / 展开';
    items.push({ id: cd.id, label: h2.textContent.trim().slice(0, 14) });
  });
  bar.innerHTML = '<span class="setbar-t">分组</span>' + items.map(function (x) {
    return '<button class="chip" data-goto="' + x.id + '">' + esc(x.label) + '</button>';
  }).join('');
  bar.querySelectorAll('[data-goto]').forEach(function (b) {
    b.onclick = function () {
      var cd = document.getElementById(b.dataset.goto);
      if (!cd) return;
      cd.classList.remove('folded');
      bar.querySelectorAll('[data-goto]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      cd.scrollIntoView({ block: 'start', behavior: 'smooth' });
      if (window.LiquidGlass && LiquidGlass.refresh) LiquidGlass.refresh();
    };
  });
  cards.forEach(function (cd) {
    var h2 = cd.querySelector('h2');
    if (!h2 || h2.dataset.foldBound) return;
    h2.dataset.foldBound = '1';
    h2.onclick = function () {
      cd.classList.toggle('folded');
      if (window.LiquidGlass && LiquidGlass.refresh) LiquidGlass.refresh();
    };
  });
}

async function renderCfgAll() {
  var form = document.getElementById('cfgForm');
  var nav = document.getElementById('cfgSecNav');
  if (!form || !nav) return;
  if (!S.cfgSchema) {
    try { var dd = await api('/api/config/dir'); S.cfgSchema = (dd && dd.schema) || {}; }
    catch (e) { S.cfgSchema = {}; }
  }
  var c = S.settings;
  if (!c) {
    try {
      c = (await api('/api/settings')).config;
      S.settings = c;
    } catch (e) {
      form.innerHTML = '<div class="empty">读取配置失败：' + esc(e.message) + '</div>';
      return;
    }
  }
  var secs = Object.keys(c).filter(function (k) {
    return c[k] && typeof c[k] === 'object' && !Array.isArray(c[k]);
  });
  if (!secs.length) { form.innerHTML = '<div class="empty">没有可编辑的配置段</div>'; return; }
  if (secs.indexOf(S.cfgSec) < 0) S.cfgSec = secs.indexOf('flip') >= 0 ? 'flip' : secs[0];

  nav.innerHTML = secs.map(function (s) {
    return '<button class="chip' + (s === S.cfgSec ? ' on' : '') + '" data-cfgsec="' + esc(s) + '">' +
      esc(CFG_SEC_LABEL[s] || s) + '</button>';
  }).join('');
  nav.querySelectorAll('[data-cfgsec]').forEach(function (b) {
    b.onclick = function () { S.cfgSec = b.dataset.cfgsec; renderCfgAll(); };
  });

  var secObj = c[S.cfgSec] || {};
  var leafN = (function count(o) { var n = 0; Object.keys(o).forEach(function (k) { var v = o[k]; n += (v && typeof v === 'object' && !Array.isArray(v)) ? count(v) : 1; }); return n; })(secObj);
  form.innerHTML = '<div class="cfgsec-title">' + esc(CFG_SEC_LABEL[S.cfgSec] || S.cfgSec) +
    ' <code class="mono">' + esc(S.cfgSec) + '</code><span class="muted t-xs" style="margin-left:8px">共 ' + leafN + ' 项，改完点下面「保存这一段」</span></div>' +
    cfgFields(c[S.cfgSec], '', (S.cfgSchema || {})[S.cfgSec], S.cfgSec);

  form.querySelectorAll('.switch[data-cfgkey]').forEach(function (el) {
    el.onclick = function () {
      el.classList.toggle('on');
      var bx = el.querySelector('input');
      if (bx) bx.checked = el.classList.contains('on');
    };
  });
  var btn = document.getElementById('cfgSave');
  if (btn) btn.onclick = cfgSaveSec;
}

var CFG_UNIT = { pct: '%', money: '哈夫币', sec: '秒', min: '分钟', day: '天', hour: '小时', px: 'px', mb: 'MB' };
var CFG_STEP = { pct: '0.1', float: '0.01', money: '1', sec: '1', min: '1', day: '1', hour: '1', px: '1', mb: '1', int: '1' };

function cfgFields(obj, prefix, sch, sec) {
  // 扁平化成叶子，再按 meta 的分组归拢，最后按组输出
  var rows = [];
  (function walk(o, pre, sc) {
    Object.keys(o || {}).forEach(function (k) {
      var v = o[k];
      var path = pre ? pre + '.' + k : k;
      var sub = sc && sc[k] ? sc[k] : null;
      if (v && typeof v === 'object' && !Array.isArray(v)) { walk(v, path, sub && sub.children ? sub.children : null); return; }
      var meta = (CFG_META[sec] || {})[path] || {};
      rows.push({ path: path, v: v, sch: sub, meta: meta, g: meta.g || '_' });
    });
  })(obj, prefix, sch);
  var order = [];
  rows.forEach(function (r) { if (order.indexOf(r.g) < 0) order.push(r.g); });
  var groups = (CFG_META[sec] || {})._g || {};
  var out = '';
  order.forEach(function (g) {
    if (g !== '_' && order.length > 1) out += '<div class="cfggrp">' + esc(groups[g] || g) + '</div>';
    rows.filter(function (r) { return r.g === g; }).forEach(function (r) { out += cfgLeafHtml(sec, r.path, r.v, r.sch, r.meta); });
  });
  return out;
}

function cfgLeafHtml(sec, path, v, sch, meta) {
  var label = meta.l || path;
  var hint = meta.h || '';
  var kind = meta.k || '';
  var declared = sch && sch.type ? sch.type : '';
  if (!kind) kind = declared === 'bool' || typeof v === 'boolean' ? 'bool' : Array.isArray(v) ? 'list' : declared === 'int' || Number.isInteger(v) && typeof v === 'number' ? 'int' : typeof v === 'number' ? 'float' : 'str';
  var kq = esc(path);
  var ctl = '';
  if (kind === 'bool') {
    ctl = '<div class="switch' + (v ? ' on' : '') + '" data-cfgkey="' + kq + '" data-cfgtype="bool"><input type="checkbox"' + (v ? ' checked' : '') + '><span></span></div>';
    return '<div class="field cfgr"><div class="row between"><div class="lab">' + esc(label) + '</div>' + ctl + '</div>' +
      '<div class="hint">' + esc(hint) + ' <code class="mono cfgk">' + kq + '</code></div></div>';
  }
  if (kind === 'enum' && meta.o) {
    ctl = '<select class="input" data-cfgkey="' + kq + '" data-cfgtype="str">' + meta.o.map(function (o) {
      return '<option value="' + esc(o[0]) + '"' + (String(v) === String(o[0]) ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
    }).join('') + '</select>';
  } else if (kind === 'time') {
    ctl = '<input class="input mono" type="time" data-cfgkey="' + kq + '" data-cfgtype="str" value="' + esc(v || '') + '">';
  } else if (kind === 'timepair' || kind === 'secpair' || kind === 'numlist') {
    var arr = Array.isArray(v) ? v : [];
    var et = kind === 'timepair' ? 'time' : 'number';
    var t2 = kind === 'timepair' ? 'str' : 'num';
    var st = kind === 'secpair' ? ' step="1"' : '';
    ctl = '<div class="cfgp">' + arr.map(function (x, i) {
      return '<input class="input mono" type="' + et + '"' + st + ' data-cfgkey="' + kq + '" data-cfgtype="' + t2 +
        '" data-cfgidx="' + i + '" value="' + esc(x) + '">';
    }).join('<span class="cfg-sep">→</span>') + '</div>';
  } else if (kind === 'list') {
    ctl = '<input class="input mono" type="text" data-cfgkey="' + kq + '" data-cfgtype="list" value="' +
      esc(Array.isArray(v) ? v.join(', ') : (v == null ? '' : String(v))) + '">';
  } else {
    var num = kind !== 'str' && kind !== 'url';
    var unit = num ? CFG_UNIT[kind] || '' : '';
    var step = num ? CFG_STEP[kind] || '1' : '';
    var tp = num ? 'number' : 'text';
    var ct = kind === 'int' ? 'int' : (kind === 'float' || kind === 'pct') ? 'float' : (num ? 'float' : 'str');
    if (kind === 'money' || kind === 'sec' || kind === 'min' || kind === 'day' || kind === 'hour' || kind === 'px' || kind === 'mb') ct = 'num';
    ctl = '<span class="cfgw"><input class="input' + (num ? ' mono' : '') + '" type="' + tp + '"' +
      (step ? ' step="' + step + '"' : '') + ' data-cfgkey="' + kq + '" data-cfgtype="' + ct +
      '" value="' + esc(v == null ? '' : String(v)) + '">' + (unit ? '<span class="cfg-u">' + unit + '</span>' : '') + '</span>';
  }
  return '<div class="field cfgr"><div class="lab">' + esc(label) + '</div>' + ctl +
    '<div class="hint">' + esc(hint) + ' <code class="mono cfgk">' + kq + '</code></div></div>';
}

function cfgVal(el) {
  var t = el.dataset.cfgtype;
  if (t === 'bool') return el.classList.contains('on');
  if (t === 'int') return Math.round(Number(el.value) || 0);
  if (t === 'float' || t === 'num') { var n = Number(el.value); return isFinite(n) ? n : 0; }
  if (t === 'list') {
    var parts = String(el.value).split(/[,，\s]+/).filter(function (x) { return x !== ''; });
    var allNum = parts.length > 0 && parts.every(function (x) { return /^-?\d+(\.\d+)?$/.test(x); });
    return allNum ? parts.map(Number) : parts;
  }
  return el.value;
}

async function cfgSaveSec() {
  var form = document.getElementById('cfgForm');
  var msg = document.getElementById('cfgMsg');
  if (!form || !S.cfgSec) return;
  var bag = {};
  var idxBag = {};
  function put(path, val) {
    var segs = path.split('.');
    var cur = bag;
    for (var i = 0; i < segs.length - 1; i++) {
      cur[segs[i]] = cur[segs[i]] || {};
      cur = cur[segs[i]];
    }
    cur[segs[segs.length - 1]] = val;
  }
  form.querySelectorAll('[data-cfgkey]').forEach(function (el) {
    var path = el.dataset.cfgkey;
    if (el.dataset.cfgidx !== undefined) {
      (idxBag[path] || (idxBag[path] = []))[Number(el.dataset.cfgidx)] = cfgVal(el);
      return;
    }
    put(path, cfgVal(el));
  });
  Object.keys(idxBag).forEach(function (path) { put(path, idxBag[path]); });
  var patch = {};
  patch[S.cfgSec] = bag;
  try {
    if (msg) msg.textContent = '保存中…';
    await api('/api/settings', { method: 'PATCH', body: JSON.stringify(patch) });
    await loadCfg();
    applyUiLimits();
    S.settings = null;
    if (msg) msg.textContent = '已保存 ' + S.cfgSec + ' 段';
    toast('已保存：' + (CFG_SEC_LABEL[S.cfgSec] || S.cfgSec), 'ok');
    renderCfgAll();
  } catch (e) {
    if (msg) msg.textContent = '保存失败：' + e.message;
    toast('保存失败：' + e.message, 'err');
  }
}

function navSortToggle() {
  var on = document.body.classList.toggle('nav-sort');
  var btn = document.getElementById('navSortBtn');
  if (btn) { btn.classList.toggle('on', on); btn.textContent = on ? '✓ 完成排序' : '⇅ 排序导航'; }
  toast(on ? '拖动左侧导航项调整顺序，调完再点一次「完成排序」' : '导航顺序已保存', 'ok');
}

async function renderConfigFiles() {
  var V = viewOf('settings');
  var host = V.querySelector('#cfgListHost') || V.querySelector('#cfgHost');
  var dirEl = V.querySelector('#cfgDir');
  if (!host) return;
  var d;
  try { d = await api('/api/config/dir'); } catch (e) { host.innerHTML = '<div class="empty">读不到配置目录：' + esc(e.message) + '</div>'; return; }
  S.cfgSchema = d.schema || {};
  if (dirEl) { dirEl.textContent = d.dir; dirEl.title = d.dir; }
  var open = V.querySelector('#cfgOpen');
  if (open) open.onclick = async function () {
    try { await api('/api/config/open', { method: 'POST' }); toast('已在资源管理器打开配置目录', 'ok'); }
    catch (e) { toast('打不开：' + e.message, 'err'); }
  };
  var rows = (d.sections || []).map(function (s) {
    return '<tr><td class="l"><span class="name">' + esc(s.name) + '</span></td>' +
      '<td class="mono">' + s.keys + '</td>' +
      '<td class="mono muted t-xs">' + esc(s.name) + '.json</td>' +
      '<td>' + (s.exists ? '<span class="badge b-buy">已建</span>' : '<span class="badge b-hold">缺文件</span>') + '</td>' +
      '<td><button class="btn sm" data-cfg="' + esc(s.name) + '">编辑</button></td></tr>';
  }).join('');
  host.innerHTML = '<div class="tbl-wrap" style="max-height:none"><table class="tbl"><thead><tr>' +
    '<th style="width:180px">配置段</th><th style="width:80px">键数</th><th>文件</th>' +
    '<th style="width:90px">状态</th><th style="width:90px"></th></tr></thead>' +
    '<tbody>' + rows + '</tbody></table></div>';
  host.querySelectorAll('[data-cfg]').forEach(function (b) {
    b.onclick = function () { editConfigFile(b.getAttribute('data-cfg')); };
  });
}

async function editConfigFile(name) {
  var V = viewOf('settings');
  var box = V.querySelector('#cfgEdit');
  if (!box) return;
  var d;
  try { d = await api('/api/config/file/' + encodeURIComponent(name)); }
  catch (e) { toast('读取失败：' + e.message, 'err'); return; }
  box.innerHTML =
    '<div style="margin-top:14px"><div class="row between"><div><b class="mono">' + esc(name) + '.json</b>' +
      '<span class="muted t-xs ml-8">可用键：' + esc(Object.keys(d.defaults || {}).join(', ')) + '</span></div>' +
      '<div class="row"><button class="btn sm" id="cfgPretty">格式化</button>' +
      '<button class="btn sm" id="cfgReload">重新读取</button>' +
      '<button class="btn sm primary" id="cfgSave">保存</button></div></div>' +
    '<textarea class="input mono" id="cfgText" spellcheck="false" style="width:100%;height:300px;margin-top:8px;line-height:1.55;resize:vertical"></textarea>' +
    '<div class="hint" id="cfgMsg"></div></div>';
  var ta = box.querySelector('#cfgText');
  ta.value = d.text || '';
  box.querySelector('#cfgPretty').onclick = function () {
    try { ta.value = JSON.stringify(JSON.parse(ta.value), null, 2); box.querySelector('#cfgMsg').textContent = '已格式化'; }
    catch (e) { box.querySelector('#cfgMsg').textContent = '不是合法 JSON：' + e.message; }
  };
  box.querySelector('#cfgReload').onclick = function () { editConfigFile(name); };
  box.querySelector('#cfgSave').onclick = async function () {
    var msg = box.querySelector('#cfgMsg');
    msg.textContent = '保存中…';
    try {
      var res = await api('/api/config/file/' + encodeURIComponent(name), { method: 'PUT', body: JSON.stringify({ text: ta.value }) });
      msg.textContent = '已保存（' + Object.keys(res.data || {}).length + ' 个键）。' + (res.note || '');
      toast('配置已保存', 'ok');
      renderConfigFiles();
    } catch (e) { msg.textContent = '保存失败：' + e.message; toast('保存失败：' + e.message, 'err'); }
  };
}

function mountAccountCard() {
  var v = viewOf('settings');
  if (!v || $('#acctCard')) return;
  var me = S.me || { username: '—' };
  var w = document.createElement('div');
  w.id = 'acctCard';
  w.className = 'card';
  w.innerHTML =
    '<h2>账号安全</h2>' +
    '<div class="grid g3 items-end">' +
      '<div><div class="k">当前账号</div><div class="mono t-md mt-2">' + esc(me.username) + '</div></div>' +
      '<label class="field"><span class="lab">原密码</span><input class="input" id="pwOld" type="password" autocomplete="current-password"></label>' +
      '<label class="field"><span class="lab">新密码（≥ 6 位）</span><input class="input" id="pwNew" type="password" autocomplete="new-password"></label>' +
    '</div>' +
    '<div class="row" style="margin-top:12px">' +
      '<button class="btn primary" id="pwGo">修改密码</button>' +
      '<span class="hint" style="margin:0">改完其它设备上的登录会话立即失效，需要重新登录。</span>' +
    '</div>';
  v.insertBefore(w, v.firstChild);
  $('#pwGo').onclick = async function () {
    var o = $('#pwOld').value, n = $('#pwNew').value;
    if (!o || !n) { toast('原密码和新密码都要填', 'err'); return; }
    try {
      await api('/api/auth/password', { method: 'POST', body: JSON.stringify({ old: o, new: n }) });
      toast('密码已修改', 'ok');
      $('#pwOld').value = ''; $('#pwNew').value = '';
    } catch (e) { toast('修改失败：' + e.message, 'err'); }
  };
}

function switchTheme() {
  // 亮色主题已下线，这里不再切换
  toast('只有深色主题，已不提供亮色切换', 'ok');
  return;
  if (S.chart) { S.chart.dispose(); S.chart = null; }
  if (S.fchart) { S.fchart.dispose(); S.fchart = null; }
  if (S.cmpChart) { S.cmpChart.dispose(); S.cmpChart = null; }
  /* 图表实例已销毁，必须强制重绘，否则同 hash 会被幂等判断拦下、图表留白 */
  route(true);
}

/* 注意不能直接传 route：浏览器会把 HashChangeEvent 当第一个参数传进来，force 变 truthy，每次都强制重绘 */
window.addEventListener('hashchange', function () { route(); });
window.addEventListener('load', async function () {
  initTheme();
  loadMe();
  await loadCfg();          /* 先把界面上限读回来，再渲染第一页 */
  loadHud();
  loadIcons().then(function () { route(true); });
  setInterval(loadHud, Math.max(10, uiInt('hud_poll_sec', 30)) * 1000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) loadHud(); });
  navSortInit();
  var navSortBtn = document.getElementById('navSortBtn');
  if (navSortBtn) navSortBtn.onclick = navSortToggle;
  document.addEventListener('click', function (ev) {
    if (!document.body.classList.contains('nav-sort')) return;
    var a = ev.target && ev.target.closest ? ev.target.closest('#nav a') : null;
    if (a) { ev.preventDefault(); ev.stopPropagation(); }
  }, true);
  var pb = $('#perfBtn');
  if (pb) pb.onclick = togglePerf;
  var tb = $('#themeBtn');
  if (tb) tb.onclick = switchTheme;
  var out = $('#logoutBtn');
  if (out) out.onclick = async function (e) {
    e.stopPropagation();
    if (window.DA && window.DA.remote) { window.DA.reset(); location.reload(); return; }
    try { await api('/api/auth/logout', { method: 'POST' }); } catch (err) {}
    location.replace('/login');
  };
  var uc = $('#userChip');
  if (uc) uc.onclick = function () { location.hash = '#/settings'; };

  // 供 studio.js / remote.js 复用页面内工具函数
  window.DA = Object.assign(window.DA || {}, {
    api: api, esc: esc, toast: toast, money: money, pct: pct, cls: cls,
    setPageMeta: setPageMeta, loadHud: loadHud, S: S,
    inWatch: inWatch, addWatch: addWatch, loadWatchSet: loadWatchSet,
    markWatchButtons: markWatchButtons, dropWatchLocal: dropWatchLocal,
    openFlowScript: openFlowScript, maybeShowFlowScript: maybeShowFlowScript
  });
});
