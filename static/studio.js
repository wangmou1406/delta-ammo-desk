/* 任务工作室：录制真实操作 -> 生成可编辑步骤 -> 试运行 / 定时跑。
   页面替换掉原来的 Scratch 三栏，内置周期任务仍然保留在下面。 */
(function () {
  var DA = null;
  function api(p, o) { return window.DA.api(p, o); }
  function esc(s) { return window.DA.esc(s); }
  function toast(m, k) { return window.DA.toast(m, k); }

  var ST = {
    loaded: false,
    catalog: null,
    rows: [],
    sel: null,
    steps: [],
    timeline: [],
    replay: 'steps',
    mode: 'background',
    interval: 0,
    name: '',
    dirty: false,
    recTimer: null,
    rec: null,
    lastRun: null,
    builtins: [],
    watch: { rows: [] },
    runs: []
  };

  var ARG_LABEL = {
    anchor: '锚点名', x: 'x', y: 'y', button: '键', double: '双击',
    x1: '起点x', y1: '起点y', x2: '终点x', y2: '终点y', amount: '格数',
    key: '按键', text: '文字', seconds: '秒', rect: '区域', op: '条件', value: '阈值',
    timeout: '超时', tag: '标签', fn: '流程', name: '名称', qty: '数量', price: '价格'
  };

  function typeOptions(cur) {
    return Object.keys(ST.catalog.steps).map(function (t) {
      var m = ST.catalog.steps[t];
      return '<option value="' + t + '"' + (t === cur ? ' selected' : '') + '>' + esc(m.label) + '</option>';
    }).join('');
  }

  function argInput(type, key, val, i) {
    var v = val === undefined || val === null ? '' : val;
    var attr = ' data-i="' + i + '" data-k="' + key + '"';
    if (key === 'op') {
      return '<select class="input sm" ' + attr + '>' + ['>=', '>', '<=', '<', '='].map(function (o) {
        return '<option' + (o === (v || '>=') ? ' selected' : '') + '>' + o + '</option>';
      }).join('') + '</select>';
    }
    if (key === 'fn') {
      return '<select class="input sm" ' + attr + '>' + Object.keys(ST.catalog.callFns).map(function (f) {
        return '<option value="' + f + '"' + (f === v ? ' selected' : '') + '>' + esc(ST.catalog.callFns[f]) + '</option>';
      }).join('') + '</select>';
    }
    if (key === 'button') {
      return '<select class="input sm" ' + attr + '>' + ['left', 'right'].map(function (b) {
        return '<option' + (b === (v || 'left') ? ' selected' : '') + '>' + b + '</option>';
      }).join('') + '</select>';
    }
    if (key === 'rect') {
      var txt = Array.isArray(v) ? v.join(',') : v;
      return '<input class="input sm" ' + attr + ' value="' + esc(txt) + '" placeholder="x,y,宽,高">';
    }
    if (key === 'double') {
      return '<select class="input sm" ' + attr + '><option value="">单次</option><option value="1"' + (v ? ' selected' : '') + '>双击</option></select>';
    }
    var num = ['x', 'y', 'x1', 'y1', 'x2', 'y2', 'amount', 'seconds', 'value', 'timeout', 'qty', 'price'].indexOf(key) >= 0;
    return '<input class="input sm' + (num ? ' mono' : '') + '" ' + attr + ' value="' + esc(v) + '"' +
      (num ? ' type="number" step="any"' : '') + ' placeholder="' + esc(ARG_LABEL[key] || key) + '">';
  }

  function stepRow(st, i) {
    var meta = ST.catalog.steps[st.type] || { label: st.type, args: [] };
    var args = (meta.args || []).map(function (k) {
      return '<label class="stp-a"><span>' + esc(ARG_LABEL[k] || k) + '</span>' + argInput(st.type, k, st[k], i) + '</label>';
    }).join('');
    return '<div class="stp" data-row="' + i + '">' +
      '<div class="stp-h"><span class="no">' + (i + 1) + '</span>' +
      '<select class="input sm tsel" data-i="' + i + '" data-k="__type">' + typeOptions(st.type) + '</select>' +
      '<span class="stp-tip">' + esc(meta.hint || '') + '</span>' +
      '<span class="stp-btns">' +
      '<button class="btn sm" data-up="' + i + '" title="上移">↑</button>' +
      '<button class="btn sm" data-down="' + i + '" title="下移">↓</button>' +
      '<button class="btn sm danger" data-rm="' + i + '" title="删除">×</button>' +
      '</span></div>' +
      (args ? '<div class="stp-args">' + args + '</div>' : '') +
      '</div>';
  }

  function recBar() {
    var r = ST.rec || { recording: false, count: 0, seconds: 0 };
    if (r.recording) {
      return '<div class="rec-live"><span class="rec-dot"></span>' +
        '<span id="recCount">正在录制 · 已录 ' + (r.count || 0) + ' 个事件 · ' + (r.seconds || 0) + ' 秒</span>' +
        '<button class="btn danger" id="recStop">停止并生成步骤</button>' +
        '<span class="sp"></span><button class="btn sm" id="recRemote">全屏画面</button></div>' +
        '<div class="rec-prev"><canvas id="recCanvas" width="960" height="540"></canvas>' +
        '<div class="rec-prev-hint" id="recPrevHint">正在连接游戏画面…</div></div>' +
        '<div class="muted" style="margin-top:6px;font-size:12px">切到游戏里正常操作一遍（点按钮、打字、滚轮），回来点停止。' +
        '网页这一次点击会被自动剔除。上面这块就是游戏窗口本身，只读，不会抢你的鼠标。</div>';
    }
    return '<div class="rec-idle"><button class="btn primary" id="recStart">● 开始录制鼠标操作</button>' +
      '<span class="muted">录完会生成一份可编辑步骤；原点坐标按 1920×1080 记，换分辨率自动按比例缩放。</span></div>';
  }

  async function startRecord() {
    var rs = document.querySelector('#recStart');
    if (rs) rs.disabled = true;
    try {
      var r = await api('/api/record/start', { method: 'POST' });
      if (!r.ok) { toast(r.error || '开始失败', 'err'); if (rs) rs.disabled = false; return; }
      ST.rec = { recording: true, count: 0, seconds: 0 };
      toast('开始录制，切到游戏里操作', 'ok');
      refreshRecBar();
      attachPreview();
      render(true);
      if (ST.recTimer) clearInterval(ST.recTimer);
      ST.recTimer = setInterval(async function () {
        try {
          var s = await api('/api/record/status');
          ST.rec = s;
          var cnt = document.querySelector('#recCount');
          if (cnt) cnt.textContent = '正在录制 · 已录 ' + (s.count || 0) + ' 个事件 · ' + (s.seconds || 0) + ' 秒';
          if (!s.recording) { clearInterval(ST.recTimer); ST.recTimer = null; }
        } catch (e) {}
      }, 1000);
      var b2 = document.querySelector('#recStop');
      if (b2) b2.onclick = stopRecord;
    } catch (e) { toast('开始失败：' + e.message, 'err'); if (rs) rs.disabled = false; }
  }

  function refreshRecBar() {
    var box = document.querySelector('#recBox');
    if (box) box.innerHTML = recBar();
    var rs2 = document.querySelector('#recStart');
    if (rs2) rs2.onclick = startRecord;
    var st = document.querySelector('#recStop');
    if (st) st.onclick = stopRecord;
    var rm = document.querySelector('#recRemote');
    if (rm) rm.onclick = function () {
      if (window.Remote) window.Remote.detach();
      location.hash = '#/remote';
    };
  }

  async function attachPreview() {
    var c = document.querySelector('#recCanvas');
    if (!c || !window.Remote) return;
    var hint = document.querySelector('#recPrevHint');
    var setHint = function (t) {
      var h = document.querySelector('#recPrevHint');
      if (!h) return;
      h.style.display = t ? '' : 'none';
      if (t) h.textContent = t;
    };
    var ok = await window.Remote.attach(c, { fps: 3, onStat: function (s) {
      if (!s || !s.found) { setHint('没找到游戏窗口，先打开三角洲（无边框窗口模式）'); return; }
      setHint('');
    } });
    if (!ok) setHint('没找到游戏窗口，先打开三角洲（无边框窗口模式）');
  }

  function taskList() {
    if (!ST.rows.length) return '<div class="empty">还没有任务。点上面的「开始录制」，或者直接新建一个空任务。</div>';
    return '<div class="st-list">' + ST.rows.map(function (t) {
      var on = ST.sel && ST.sel.id === t.id;
      return '<div class="st-item' + (on ? ' on' : '') + '" data-open="' + t.id + '">' +
        '<div class="st-nm">' + esc(t.name) + '</div>' +
        '<div class="st-meta"><span class="badge b-hold">' + t.steps.length + ' 步</span>' +
        '<span>' + (t.interval ? '每 ' + t.interval + ' 秒' : '只手动') + '</span>' +
        '<span class="dot ' + (t.last_status === 'fail' ? 'bad' : (t.last_status ? 'ok' : '')) + '"></span></div>' +
        '</div>';
    }).join('') + '</div>';
  }

  function replayRow() {
    var n = (ST.timeline || []).length;
    var hint = n
      ? ('已存 ' + n + ' 个原始事件（' + ((ST.timeline[ST.timeline.length - 1].t || 0) / 1000).toFixed(1) +
         ' 秒），精确回放会照当时的节奏重放，步骤改动不影响它')
      : '精确回放要先录一段（录制时会同时保存原始时间轴）';
    return '<div class="stp-replay">' +
      '<label class="field"><span class="lab">执行方式</span><select class="input" id="stReplay">' +
      '<option value="steps"' + (ST.replay !== 'timeline' ? ' selected' : '') + '>按步骤执行（可编辑，推荐）</option>' +
      '<option value="timeline"' + (ST.replay === 'timeline' ? ' selected' : '') + '>按录制时间轴精确回放</option>' +
      '</select></label>' +
      '<span class="muted replay-hint">' + esc(hint) + '</span></div>';
  }

  function editor() {
    if (!ST.sel) {
      return '<div class="empty">左边选一个任务，或者先录制一段操作。</div>';
    }
    var t = ST.sel;
    var body = ST.steps.length ? ST.steps.map(stepRow).join('') : '<div class="empty">还没有步骤。上面录制一段，或用下面的「添加步骤」手动拼。</div>';
    return '<div class="stp-head">' +
      '<label class="field"><span class="lab">任务名称</span><input class="input" id="stName" value="' + esc(ST.name) + '"></label>' +
      '<label class="field"><span class="lab">跑法</span><select class="input" id="stMode">' +
      '<option value="background"' + (ST.mode === 'background' ? ' selected' : '') + '>后台消息（不动你的鼠标）</option>' +
      '<option value="foreground"' + (ST.mode === 'foreground' ? ' selected' : '') + '>前台拟人（会接管鼠标）</option>' +
      '</select></label>' +
      '<label class="field"><span class="lab">每隔多少秒自动跑</span><input class="input mono" id="stInt" type="number" min="0" value="' + (ST.interval || 0) + '"></label>' +
      '<label class="field"><span class="lab">启用</span><select class="input" id="stEn">' +
      '<option value="1"' + (t.enabled ? ' selected' : '') + '>开</option><option value="0"' + (!t.enabled ? ' selected' : '') + '>关</option></select></label>' +
      '</div>' +
      replayRow() +
      '<div class="stps" id="stps">' + body + '</div>' +
      '<div class="stp-foot">' +
      '<select class="input sm" id="stAddType">' + typeOptions('click') + '</select>' +
      '<button class="btn sm" id="stAdd">+ 添加步骤</button>' +
      '<span class="sp"></span>' +
      '<button class="btn sm" id="stTrial">试运行</button>' +
      '<button class="btn primary sm" id="stSave">保存</button>' +
      '<button class="btn sm danger" id="stDel">删除任务</button>' +
      '</div>';
  }

  function resultCard() {
    var r = ST.lastRun;
    if (!r) {
      return '<div class="empty">还没跑过。点「试运行」看每一步的执行结果。</div>';
    }
    var head = '<div class="res-head"><span class="dot ' + (r.ok ? 'ok' : 'bad') + '"></span>' +
      '<b>' + esc(r.message || r.status) + '</b><span class="muted">' + (r.ms || 0) + ' ms</span></div>';
    var rows = (r.steps || []).map(function (s) {
      return '<div class="res-row"><span class="no">' + s.i + '</span>' +
        '<span class="dot ' + (s.ok ? 'ok' : 'bad') + '"></span>' +
        '<span class="l">' + esc(s.label) + '</span>' +
        '<span class="m">' + esc(s.msg || '') + '</span>' +
        '<span class="t mono">' + s.ms + 'ms</span></div>';
    }).join('');
    return head + '<div class="res-list">' + rows + '</div>';
  }

  function watState(w) {
    var holding = Number(w.holding) || 0;
    var px = Number(w.price) || 0;
    var sell = Number(w.sell) || 0;
    if (holding > 0) {
      if (w.to_sell) return '<span class="badge b-st-hold">到价可卖</span>';
      return '<span class="badge b-hold">等涨到卖价</span>';
    }
    if (w.to_buy) return '<span class="badge b-st-day">到价可买</span>';
    if (px && sell && px >= sell) return '<span class="badge b-hold">价格偏高，等回落</span>';
    return '<span class="badge b-hold">等价</span>';
  }

  function bulkRow(b, picked) {
    var isDay = b.style === 'day';
    var isHold = b.style === 'hold';
    var label = isDay ? '日抛' : isHold ? '囤货' : '观察';
    return '<label class="bulk-row"><input type="checkbox" data-pick="' + b.id + '"' +
      (picked[b.id] ? ' checked' : '') + '>' +
      '<span class="bulk-nm">' + esc(b.name) + '</span>' +
      '<span class="badge ' + (isDay ? 'b-st-day' : isHold ? 'b-st-hold' : 'b-hold') + '">' + label + '</span>' +
      '<span class="mono">' + (Number(b.price) || 0).toLocaleString('zh-CN') + '</span></label>';
  }

  function bulkHtml() {
    var q = (ST.bulkQ || '').trim().toLowerCase();
    var rows = (ST.board || []).filter(function (b) {
      return !q || String(b.name || '').toLowerCase().indexOf(q) >= 0;
    });
    var picked = ST.picked || {};
    var n = Object.keys(picked).filter(function (k) { return picked[k]; }).length;
    return '<div class="row between" style="margin:10px 0 8px">' +
      '<input class="input sm" id="bulkQ" placeholder="搜品种 / 口径" value="' + esc(ST.bulkQ || '') + '" style="max-width:220px">' +
      '<span class="muted" id="bulkCnt" style="font-size:12px">已选 ' + n + ' 个</span></div>' +
      '<div class="bulk-list" id="bulkList">' +
      (rows.map(function (b) { return bulkRow(b, picked); }).join('') ||
        '<div class="empty">没有匹配的品种</div>') + '</div>' +
      '<div class="row" style="margin-top:10px;gap:8px">' +
      '<button class="btn sm" id="bulkAll">勾选当前 ' + rows.length + ' 个</button>' +
      '<button class="btn sm primary" id="bulkAdd">加入名单</button>' +
      '<button class="btn sm" id="bulkClose">收起</button></div>';
  }

  function refreshPicked(host) {
    var picked = ST.picked || {};
    var n = Object.keys(picked).filter(function (k) { return picked[k]; }).length;
    var el = host.querySelector('#bulkCnt');
    if (el) el.textContent = '已选 ' + n + ' 个';
  }

  function bindBulk(host) {
    var q = host.querySelector('#bulkQ');
    if (q) q.oninput = function () {
      ST.bulkQ = q.value;
      host.innerHTML = bulkHtml();
      bindBulk(host);
      var q2 = host.querySelector('#bulkQ');
      if (q2) { q2.focus(); q2.setSelectionRange(q2.value.length, q2.value.length); }
    };
    host.querySelectorAll('[data-pick]').forEach(function (el) {
      el.onchange = function () {
        ST.picked[el.dataset.pick] = el.checked;
        refreshPicked(host);
      };
    });
    var all = host.querySelector('#bulkAll');
    if (all) all.onclick = function () {
      var qq = (ST.bulkQ || '').trim().toLowerCase();
      (ST.board || []).forEach(function (b) {
        if (!qq || String(b.name || '').toLowerCase().indexOf(qq) >= 0) ST.picked[b.id] = true;
      });
      host.innerHTML = bulkHtml();
      bindBulk(host);
    };
    var add = host.querySelector('#bulkAdd');
    if (add) add.onclick = async function () {
      var ids = Object.keys(ST.picked || {})
        .filter(function (k) { return ST.picked[k]; }).map(Number);
      if (!ids.length) { toast('先勾几个品种', 'err'); return; }
      add.disabled = true;
      add.textContent = '加入中…';
      try {
        var r = await api('/api/watch/batch', { method: 'POST', body: JSON.stringify({ item_ids: ids }) });
        toast(r.message || '已加入', r.ok === false ? 'err' : 'ok');
        ST.picked = {};
        ST.loaded = false;
        render(true);
      } catch (e) {
        toast('加入失败：' + e.message, 'err');
        add.disabled = false;
        add.textContent = '加入名单';
      }
    };
    var cl = host.querySelector('#bulkClose');
    if (cl) cl.onclick = function () { host.innerHTML = ''; host.dataset.open = '0'; };
  }

  async function toggleBulk() {
    var host = document.querySelector('#watchBulk');
    if (!host) return;
    if (host.dataset.open === '1') { host.dataset.open = '0'; host.innerHTML = ''; return; }
    host.dataset.open = '1';
    host.innerHTML = '<div class="muted" style="font-size:12px">正在拉行情…</div>';
    if (!ST.board) {
      try {
        var d = await api('/api/board?sort=score');
        ST.board = d.rows || [];
      } catch (e) {
        host.innerHTML = '<div class="empty">拉行情失败：' + esc(e.message) + '</div>';
        return;
      }
    }
    ST.picked = ST.picked || {};
    host.innerHTML = bulkHtml();
    bindBulk(host);
  }

  function watchCard() {
    var rows = (ST.watch && ST.watch.rows) || [];
    function n(v) { v = Number(v) || 0; return v ? v.toLocaleString('zh-CN') : '—'; }
    var body = rows.map(function (w) {
      var st = watState(w);
      var sty = w.style === 'day' ? '<span class="badge b-st-day">日抛</span>'
              : w.style === 'hold' ? '<span class="badge b-st-hold">囤货</span>' : '<span class="muted">—</span>';
      var nameBtn = '<button class="wlink" data-wscript="' + w.item_id + '" title="看这个品种的执行脚本">' + esc(w.name) + '</button>';
      var styBtn = w.style
        ? '<button class="wlink" data-wstyle="' + w.item_id + '" data-focus="style" title="看这个打法的规则">' + sty + '</button>'
        : sty;
      return '<tr><td class="l">' + nameBtn + '</td><td>' + styBtn + '</td>' +
        '<td class="mono">' + n(w.buy) + '</td><td class="mono amber">' + n(w.sell) + '</td>' +
        '<td class="mono">' + n(w.qty) + '</td><td class="mono">' + n(w.price) + '</td>' +
        '<td>' + st + (w.last_action ? '<div class="muted" style="font-size:11px">' + esc(w.last_action) + '</div>' : '') + '</td>' +
        '<td><button class="btn sm danger" data-wdel="' + w.item_id + '">移除</button></td></tr>';
    }).join('');
    return '<div class="row between" style="margin-bottom:10px">' +
      '<span class="muted" style="font-size:12px">' + rows.length + ' 个品种 · 每 60 秒按行情自动买卖</span>' +
      '<span class="row" style="gap:8px"><button class="btn sm" id="watchBulkBtn">+ 批量添加</button>' +
      '<button class="btn sm primary" id="watchRun">跑一轮</button></span></div>' +
      '<div id="watchBulk"></div>' +
      (rows.length
        ? '<div class="tbl-wrap"><table class="tbl" style="min-width:760px"><thead><tr><th class="l">品种</th><th>打法</th><th>买入价</th><th>卖出价</th><th>数量</th><th>现价</th><th>状态</th><th></th></tr></thead><tbody>' + body + '</tbody></table></div>'
        : '<div class="empty">还没有名单。到「品种分析」页点「加入自动倒子弹」，或点上面的「+ 批量添加」勾几个品种。</div>') +
      '<div id="watchScript"></div>';
  }

  /* 点品种名字或打法徽标 → 展开这个品种在自动倒子弹里的执行脚本（后端按当前配置生成） */
  async function showWatchScript(v, itemId, focusStyle) {
    var host = v.querySelector('#watchScript');
    if (!host) return;
    host.innerHTML = '<div class="wscript"><span class="muted" style="font-size:12px">正在读脚本…</span></div>';
    var d;
    try { d = await api('/api/watch/' + itemId + '/script'); }
    catch (e) {
      host.innerHTML = '<div class="wscript"><span class="muted">读脚本失败：' + esc(e.message) + '</span></div>';
      return;
    }
    if (!d || d.ok === false) {
      host.innerHTML = '<div class="wscript"><span class="muted">' + esc((d && d.error) || '没有脚本') + '</span></div>';
      return;
    }
    var cls = d.style === 'day' ? 'b-st-day' : (d.style === 'hold' ? 'b-st-hold' : '');
    var badge = cls ? ' <span class="badge ' + cls + '">' + esc(d.style_label) + '</span>' : '';
    var steps = (d.steps || []).map(function (s) { return '<li>' + esc(s) + '</li>'; }).join('');
    var params = (d.params || []).map(function (p) { return '<span>' + esc(p) + '</span>'; }).join('');
    var rules = focusStyle
      ? '<div class="wrule"><strong>这个打法的门槛</strong>（参数设置 → 打法策略 里可改）' +
        (d.rule_lines || []).map(function (s) { return '<div>· ' + esc(s) + '</div>'; }).join('') + '</div>'
      : '';
    host.innerHTML = '<div class="wscript">' +
      '<div class="row between"><div><strong>' + esc(d.name) + '</strong>' + badge +
      '<span class="muted" style="margin-left:8px;font-size:12px">自动倒子弹脚本</span></div>' +
      '<button class="btn sm" id="wscX">收起</button></div>' +
      '<div class="muted" style="font-size:12px;margin-top:4px">触发：' + esc(d.trigger) + '</div>' +
      '<ol>' + steps + '</ol>' +
      '<div class="wparams">' + params + '</div>' + rules +
      '<div class="wrule">现在：' + esc(d.state) + (d.last_action ? ' · 上次 ' + esc(d.last_action) : '') + '</div>' +
      '</div>';
    var x = host.querySelector('#wscX');
    if (x) x.onclick = function () { host.innerHTML = ''; };
  }

  var JOB_STEPS = {
    market: ['访问公开报价页，抓 62 个品种的现价与信号', '写入 ticks 时间序列（每个品种一条）', '让看板缓存失效，页面下次请求就是新价'],
    flip: ['读看板评分与打法（日抛 / 囤货）', '按净利、评分、预算筛出这一轮的候选', '逐单买入并写持仓，日抛单额外记录卖出时段', '到目标价卖出；跌破止损线离场'],
    craft: ['按材料单价重算 12 个配方的成本、产出与 ROI', '从 ROI 最高的配方开始占空槽位', '写制造队列与完工时间', '到点自动完工入仓（成本计入持仓）'],
    settle: ['扫描制造队列里已到完工时间的批次', '收进背包，按成本价计入持仓'],
    predict: ['取每个品种近 120 根日线', '加权趋势 + 均值回复拟合出未来 7/14/30 天曲线', '算 80% 区间、方向与置信度', '写缓存供看板与详情页使用'],
    daily: ['打开邮件界面', '领取全部附件', '确认并关闭，记一条运行日志'],
    guard: ['检查活跃时段（默认已关闭）与每日动作预算', '检查是否该长休息、单会话是否超时', '必要时停机并写入原因'],
    flows: ['按你编排的积木顺序从上往下执行', '任一积木失败即停止后面的步骤', '结果写进运行日志，页面「试运行」可逐步回显'],
    scripts: ['按录制或手动编排的步骤回放', '每步走拟人输入或后台投递（不抢你的鼠标）']
  };
  function builtinCard() {
    var rows = ST.builtins.map(function (j) {
      return '<tr><td class="l">' + esc(j.name) + '</td><td class="mono">' + esc(j.id) + '</td>' +
        '<td class="mono">' + esc(j.next_run || '—') + '</td>' +
        '<td><div class="row" style="gap:6px;justify-content:flex-end">' +
          '<button class="btn sm" data-jsteps="' + esc(j.id) + '" data-jname="' + esc(j.name) + '">看步骤</button>' +
          '<button class="btn sm" data-job="' + esc(j.id) + '">立即运行</button>' +
        '</div></td></tr>';
    }).join('');
    return '<div class="tbl-wrap"><table class="tbl"><thead><tr><th class="l">任务</th><th>标识</th><th>下次运行</th><th></th></tr></thead>' +
      '<tbody>' + (rows || '<tr><td colspan="5" class="empty">调度器未启动</td></tr>') + '</tbody></table></div>' +
      '<div id="jobSteps"></div>';
  }

  async function render(useCache) {
    window.DA.setPageMeta('tasks');
    var v = document.querySelector('#v-tasks');
    var data;
    if (!useCache || !ST.loaded) {
      data = await api('/api/scripts');
      ST.catalog = data.catalog;
      ST.rows = data.rows || [];
      try { ST.rec = await api('/api/record/status'); } catch (e) { ST.rec = null; }
      try { var tk = await api('/api/tasks'); ST.builtins = tk.scheduler || []; } catch (e) { ST.builtins = []; }
      try { ST.watch = await api('/api/watch'); } catch (e) { ST.watch = { rows: [] }; }
      ST.loaded = true;
      if (!ST.sel && ST.rows.length) open(ST.rows[0].id, true);
    }
    if (!v.querySelector('.studio')) {
      v.innerHTML = '<div class="studio">' +
        '<div class="card"><h2>录制操作</h2><div id="recBox">' + recBar() + '</div></div>' +
        '<div class="grid g2 studio-main">' +
        '<div class="card"><h2>我的任务</h2>' + taskList() +
        '<div class="row" style="margin-top:10px"><button class="btn sm" id="stNew">+ 新建空任务</button></div></div>' +
        '<div class="card"><h2>步骤</h2><div id="stEditor">' + editor() + '</div></div>' +
        '</div>' +
        '<div class="card"><h2>运行结果</h2><div id="stResult">' + resultCard() + '</div></div>' +
        '<div class="card" id="watchBox"><h2>自动倒子弹名单</h2><div id="watchInner">' + watchCard() + '</div></div>' +
        '<div class="card"><h2>内置周期任务</h2>' + builtinCard() +
        '<div class="muted" style="margin-top:8px;font-size:12px">这些是后台固定节奏（抓行情、倒卖、特勤处排产、预测、领奖、风控巡检），不用录制也会自己跑。</div></div>' +
        '</div>';
    } else {
      v.querySelector('#stEditor').innerHTML = editor();
      v.querySelector('#stResult').innerHTML = resultCard();
      var ls = v.querySelector('.st-list');
      if (ls) ls.outerHTML = '<div class="st-list-wrap">' + taskList() + '</div>';
      var wb = v.querySelector('#watchInner');
      if (wb) wb.innerHTML = watchCard();
    }
    bind(v);
    refreshRecBar();
    if (ST.rec && ST.rec.recording) attachPreview();
  }

  function open(id, quiet) {
    var t = ST.rows.filter(function (r) { return r.id === id; })[0];
    if (!t) return;
    ST.sel = t;
    ST.steps = JSON.parse(JSON.stringify(t.steps || []));
    ST.mode = t.mode || 'background';
    ST.timeline = JSON.parse(JSON.stringify(t.timeline || []));
    ST.replay = t.replay || 'steps';
    ST.interval = t.interval || 0;
    ST.name = t.name || '';
    ST.lastRun = null;
    ST.dirty = false;
    if (!quiet) render(true);
  }

  function bind(v) {
    var rs = v.querySelector('#recStart');
    if (rs) rs.onclick = startRecord;

    var stop = v.querySelector('#recStop');
    if (stop) stop.onclick = stopRecord;

    v.querySelectorAll('[data-open]').forEach(function (el) {
      el.onclick = function () { open(parseInt(el.dataset.open, 10)); };
    });
    var nw = v.querySelector('#stNew');
    if (nw) nw.onclick = function () {
      ST.sel = { id: 0, name: '新任务', steps: [], enabled: true, interval: 0, mode: 'background' };
      ST.steps = [{ type: 'click', x: 960, y: 540, button: 'left' }];
      ST.timeline = []; ST.replay = 'steps';
      ST.name = '新任务'; ST.mode = 'background'; ST.interval = 0; ST.lastRun = null;
      render(true);
    };

    // 编辑器字段
    var nm = v.querySelector('#stName');
    if (nm) nm.oninput = function () { ST.name = nm.value; ST.dirty = true; };
    var md = v.querySelector('#stMode');
    if (md) md.onchange = function () { ST.mode = md.value; ST.dirty = true; };
    var rp = v.querySelector('#stReplay');
    if (rp) rp.onchange = function () {
      if (rp.value === 'timeline' && !(ST.timeline || []).length) {
        toast('这条任务还没有原始时间轴，先录一段再选精确回放', 'err');
        rp.value = ST.replay;
        return;
      }
      ST.replay = rp.value; ST.dirty = true;
    };
    var it = v.querySelector('#stInt');
    if (it) it.oninput = function () { ST.interval = parseInt(it.value || '0', 10) || 0; ST.dirty = true; };
    var en = v.querySelector('#stEn');
    if (en) en.onchange = function () { if (ST.sel) ST.sel.enabled = en.value === '1'; ST.dirty = true; };

    // 步骤变更（事件委托）
    var box = v.querySelector('#stps');
    if (box) box.addEventListener('change', onStepChange);
    if (box) box.addEventListener('input', onStepChange);

    v.querySelectorAll('[data-up]').forEach(function (el) {
      el.onclick = function () { move(parseInt(el.dataset.up, 10), -1); };
    });
    v.querySelectorAll('[data-down]').forEach(function (el) {
      el.onclick = function () { move(parseInt(el.dataset.down, 10), 1); };
    });
    v.querySelectorAll('[data-rm]').forEach(function (el) {
      el.onclick = function () { ST.steps.splice(parseInt(el.dataset.rm, 10), 1); ST.dirty = true; render(true); };
    });

    var addB = v.querySelector('#stAdd');
    if (addB) addB.onclick = function () {
      var t = v.querySelector('#stAddType').value;
      var st = { type: t };
      if (t === 'click') { st.x = 960; st.y = 540; st.button = 'left'; }
      if (t === 'wait') st.seconds = 1;
      if (t === 'ocr') { st.rect = [0, 0, 200, 60]; st.op = '>='; st.value = 0; st.timeout = 3; }
      if (t === 'call') st.fn = 'claim_daily';
      if (t === 'key') st.key = 'enter';
      if (t === 'scroll') { st.x = 960; st.y = 540; st.amount = -3; }
      ST.steps.push(st); ST.dirty = true; render(true);
    };

    var sv = v.querySelector('#stSave');
    if (sv) sv.onclick = save;
    var trial = v.querySelector('#stTrial');
    if (trial) trial.onclick = trialRun;
    var del = v.querySelector('#stDel');
    if (del) del.onclick = async function () {
      if (!ST.sel || !ST.sel.id) { toast('这个任务还没保存', 'err'); return; }
      if (!confirm('删除任务「' + ST.name + '」？')) return;
      await api('/api/scripts/' + ST.sel.id, { method: 'DELETE' });
      ST.sel = null; ST.steps = []; ST.loaded = false;
      toast('已删除', 'ok');
      render(true);
    };

    var wbb = v.querySelector('#watchBulkBtn');
    if (wbb) wbb.onclick = toggleBulk;

    var wr = v.querySelector('#watchRun');
    if (wr) wr.onclick = async function () {
      wr.disabled = true; wr.textContent = '跑一轮中…';
      try {
        var rr = await api('/api/jobs/watch/run', { method: 'POST' });
        toast(rr.message || '已跑一轮', rr.ok === false ? 'err' : 'ok');
        ST.loaded = false; render(true);
      } catch (e) {
        toast('跑一轮失败：' + e.message, 'err');
        wr.disabled = false; wr.textContent = '跑一轮';
      }
    };
    /* 点品种名 / 打法徽标 → 直接跳到流程编排，在那边摊开这个品种的脚本 */
    v.querySelectorAll('[data-wscript],[data-wstyle]').forEach(function (el) {
      el.onclick = function () {
        var id = el.dataset.wscript || el.dataset.wstyle;
        if (window.DA && window.DA.openFlowScript) window.DA.openFlowScript(id, el.dataset.focus === 'style');
        else location.hash = '#/flows';
      };
    });

    v.querySelectorAll('[data-wdel]').forEach(function (el) {
      el.onclick = async function () {
        el.disabled = true;
        try {
          await api('/api/watch/' + el.dataset.wdel, { method: 'DELETE' });
          toast('已移出名单', 'ok');
          if (window.DA && window.DA.dropWatchLocal) window.DA.dropWatchLocal(el.dataset.wdel);
          ST.loaded = false; render(true);
        } catch (e) {
          toast('移除失败：' + e.message, 'err');
          el.disabled = false;
        }
      };
    });

    v.querySelectorAll('[data-jsteps]').forEach(function (el) {
      el.onclick = function () {
        var host = v.querySelector('#jobSteps');
        if (!host) return;
        var id = el.dataset.jsteps;
        var arr = JOB_STEPS[id] || [];
        var name = el.dataset.jname || id;
        if (host.dataset.who === id) { host.innerHTML = ''; host.dataset.who = ''; return; }
        host.dataset.who = id;
        host.innerHTML = '<div class="card" style="margin-top:12px">' +
          '<div class="row between"><div><strong>' + esc(name) + '</strong>' +
          '<span class="muted" style="margin-left:8px;font-size:12px">' + arr.length + ' 步</span></div>' +
          '<button class="btn sm" id="jobStepsX">收起</button></div>' +
          '<ol class="muted" style="margin:10px 0 0 0;padding-left:20px;font-size:13px;line-height:1.9">' +
          (arr.length ? arr.map(function (s) { return '<li>' + esc(s) + '</li>'; }).join('') : '<li>这个任务没有登记步骤说明</li>') +
          '</ol></div>';
        var x = host.querySelector('#jobStepsX');
        if (x) x.onclick = function () { host.innerHTML = ''; host.dataset.who = ''; };
      };
    });

    v.querySelectorAll('[data-job]').forEach(function (el) {
      el.onclick = async function () {
        el.disabled = true;
        var label = el.textContent;
        el.textContent = '执行中…';
        try {
          var r = await api('/api/jobs/' + el.dataset.job + '/run', { method: 'POST' });
          toast(r.message || (r.ok === false ? (r.error || '未能执行') : '已执行'), r.ok === false ? 'err' : 'ok');
        } catch (e) { toast('失败：' + e.message, 'err'); }
        el.disabled = false; el.textContent = label;
      };
    });
  }

  function onStepChange(e) {
    var el = e.target;
    var i = el.dataset.i;
    var k = el.dataset.k;
    if (i === undefined || !k) return;
    i = parseInt(i, 10);
    var st = ST.steps[i];
    if (!st) return;
    if (k === '__type') {
      var t = el.value;
      var fresh = { type: t };
      if (t === 'click') { fresh.x = st.x || 960; fresh.y = st.y || 540; fresh.button = 'left'; }
      if (t === 'wait') fresh.seconds = 1;
      if (t === 'ocr') { fresh.rect = [0, 0, 200, 60]; fresh.op = '>='; fresh.value = 0; fresh.timeout = 3; }
      if (t === 'call') fresh.fn = 'claim_daily';
      if (t === 'key') fresh.key = 'enter';
      ST.steps[i] = fresh;
      ST.dirty = true;
      render(true);
      return;
    }
    var val = el.value;
    if (k === 'rect') {
      st.rect = val.split(',').map(function (x) { return parseFloat(x) || 0; });
    } else if (k === 'double') {
      st.double = !!val;
    } else if (['x', 'y', 'x1', 'y1', 'x2', 'y2', 'amount', 'seconds', 'value', 'timeout', 'qty', 'price'].indexOf(k) >= 0) {
      st[k] = parseFloat(val) || 0;
    } else {
      st[k] = val;
    }
    ST.dirty = true;
  }

  function move(i, dir) {
    var j = i + dir;
    if (j < 0 || j >= ST.steps.length) return;
    var tmp = ST.steps[i];
    ST.steps[i] = ST.steps[j];
    ST.steps[j] = tmp;
    ST.dirty = true;
    render(true);
  }

  async function save() {
    if (!ST.steps.length) { toast('还没有步骤', 'err'); return; }
    var payload = {
      name: ST.name || '未命名任务', steps: ST.steps, mode: ST.mode,
      interval: ST.interval, enabled: ST.sel ? !!ST.sel.enabled : true,
      replay: ST.replay, timeline: ST.timeline || [],
      target: { title: '三角洲行动' }
    };
    try {
      if (ST.sel && ST.sel.id) {
        await api('/api/scripts/' + ST.sel.id, { method: 'PATCH', body: JSON.stringify(payload) });
      } else {
        var r = await api('/api/scripts', { method: 'POST', body: JSON.stringify(payload) });
        ST.sel = { id: r.id };
      }
      ST.dirty = false;
      var selId = ST.sel.id;
      ST.loaded = false;
      var d = await api('/api/scripts');
      ST.rows = d.rows || [];
      ST.loaded = true;
      open(selId, true);
      toast('已保存', 'ok');
      render(true);
    } catch (e) { toast('保存失败：' + e.message, 'err'); }
  }

  async function trialRun() {
    if (!ST.steps.length) { toast('还没有步骤', 'err'); return; }
    var btn = document.querySelector('#stTrial');
    if (btn) { btn.disabled = true; btn.textContent = '执行中…'; }
    toast('开始试运行（后台模式下不会动你的鼠标）', 'ok');
    try {
      var r = await api('/api/scripts/run', {
        method: 'POST',
        body: JSON.stringify({ name: ST.name, mode: ST.mode, steps: ST.steps,
          replay: ST.replay, timeline: ST.timeline || [], target: { title: '三角洲行动' } })
      });
      ST.lastRun = r;
      var box = document.querySelector('#stResult');
      if (box) box.innerHTML = resultCard();
      toast(r.ok ? ('跑完了：' + r.message) : ('停在第 ' + (r.steps || []).length + ' 步：' + r.message), r.ok ? 'ok' : 'err');
    } catch (e) {
      toast('运行失败：' + e.message, 'err');
    }
    if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = '试运行'; }
  }

  async function stopRecord() {
    var btn = document.querySelector('#recStop');
    if (btn) { btn.disabled = true; btn.textContent = '正在生成…'; }
    try {
      var r = await api('/api/record/stop', { method: 'POST' });
      if (ST.recTimer) { clearInterval(ST.recTimer); ST.recTimer = null; }
      if (!r.ok) { toast(r.error || '停止失败', 'err'); render(true); return; }
      ST.rec = { recording: false, count: r.count || 0, seconds: 0 };
      if (r.timeline && r.timeline.length && !(ST.timeline || []).length) ST.timeline = r.timeline;
      if (!ST.steps.length && r.steps && r.steps.length) {
        if (!ST.sel) ST.sel = { id: 0, name: '录制的任务', enabled: true, interval: 0, mode: 'background' };
        ST.steps = r.steps;
        ST.name = ST.name || '录制的任务';
        ST.dirty = true;
      } else if (r.steps && r.steps.length) {
        ST.steps = ST.steps.concat(r.steps);
        ST.dirty = true;
      }
      if (window.Remote) window.Remote.detach();
      if (!r.steps || !r.steps.length) {
        // 这次没录到东西：把上一次留下的未保存草稿清掉，免得误以为是这次录的
        if (!ST.sel || !ST.sel.id) { ST.sel = null; ST.steps = []; ST.timeline = []; ST.name = ''; ST.dirty = false; }
        toast('这次没录到操作：点「开始录制」后切到游戏里点几下、滚两下，再回来点停止', 'err');
        refreshRecBar();
        render(true);
        return;
      }
      toast('录到 ' + (r.count || 0) + ' 个事件，生成 ' + ((r.steps || []).length) + ' 步，记得改个名字再保存', 'ok');
      refreshRecBar();
      render(true);
    } catch (e) { toast('停止失败：' + e.message, 'err'); render(true); }
  }

  /* 名单在别处被增删时，任务页自己刷一遍，不用整页重绘 */
  async function reloadWatch() {
    try { ST.watch = await api('/api/watch'); } catch (e) { return; }
    var v = document.querySelector('#v-tasks');
    var host = v && v.querySelector('#watchInner');
    if (!host) return;
    host.innerHTML = watchCard();
    bind(v);
    if (window.DA && window.DA.markWatchButtons) window.DA.markWatchButtons(v);
  }

  window.Studio = { render: render, state: ST, reloadWatch: reloadWatch };
})();
