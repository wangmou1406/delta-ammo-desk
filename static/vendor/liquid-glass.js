/*!
 * liquid-glass.js — 苹果式液态玻璃（折射 + 镜面高光）
 * 移植自 liunian.js.org/posts/liquid-glass/ 的参考实现（Astro 组件 Filter.js）。
 * 无依赖：canvas 生成位移图 -> SVG filter 链 -> backdrop-filter: url(#id)
 *
 * 用法：
 *   LiquidGlass.mount('#view .card, .auth-card');   // 或自动 mountAll()
 *   LiquidGlass.refresh();
 */
(function () {
  'use strict';
  if (typeof window === 'undefined') return;

  var NS = 'http://www.w3.org/2000/svg';
  var SVG_ROOT_ID = 'lg-defs';
  var SEQ = 0;

  /* ---------- 1. 边缘高度函数（convex squircle） ---------- */
  function bezelSquircle(u) {
    return Math.pow(1 - Math.pow(1 - u, 4), 0.25);
  }
  function bezelConvex(u) { return Math.sqrt(1 - (1 - u) * (1 - u)); }
  function bezelConcave(u) { return 1 - Math.pow(1 - u, 2); }
  var BEZEL_FNS = { convex_squircle: bezelSquircle, convex: bezelConvex, concave: bezelConcave };

  /* ---------- 2. 折射位移采样（沿法线的位移量） ---------- */
  function displacementSamples(thickness, bezel, fn, ior, samples) {
    samples = samples || 128;
    var o = 1 / ior;
    function refract(a, l) {
      var u = l;
      var c = 1 - o * o * (1 - u * u);
      if (c < 0) return null;
      var h = Math.sqrt(c);
      return [-(o * u + h) * a, o - (o * u + h) * l];
    }
    var out = new Float64Array(samples);
    for (var l = 0; l < samples; l++) {
      var u = l / samples;
      var c = fn(u);
      var h = u < 1 ? 1e-4 : -1e-4;
      var d = (fn(u + h) - c) / h;
      var m = Math.sqrt(d * d + 1);
      var y = [-d / m, -1 / m];
      var v = refract(y[0], y[1]);
      if (v) {
        var x = c * bezel + thickness;
        out[l] = v[0] * (x / v[1]);
      } else out[l] = 0;
    }
    return out;
  }

  /* ---------- 3. 位移图（R=dx, G=dy，128 为基准） ---------- */
  function displacementMap(w, h, radius, bezel, maxDisp, samples, dpr) {
    dpr = dpr || 1;
    var cw = Math.max(1, Math.round(w * dpr));
    var ch = Math.max(1, Math.round(h * dpr));
    var cv = document.createElement('canvas');
    cv.width = cw; cv.height = ch;
    var ctx = cv.getContext('2d');
    var img = ctx.createImageData(cw, ch);
    var buf = new Uint32Array(img.data.buffer);
    buf.fill(0xff000080); // R=128 G=0 B=0 A=255

    var m = radius * dpr;
    var y0 = bezel * dpr;
    var inner = m * m;
    var outer = (m + 1) * (m + 1);
    var hole = Math.max(0, m - y0);
    var hole2 = hole * hole;
    var p = w * dpr, P = h * dpr;
    var T = p - m * 2, A = P - m * 2;
    var V = (cw - p) / 2, b = (ch - P) / 2;
    var n = samples.length;

    for (var M = 0; M < P; M++) {
      for (var C = 0; C < p; C++) {
        var O = ((b + M) * cw + V + C) * 4;
        var qL = C < m, qR = C >= p - m, qT = M < m, qB = M >= P - m;
        var yt = qL ? C - m : qR ? C - m - T : 0;
        var rt = qT ? M - m : qB ? M - m - A : 0;
        var B = yt * yt + rt * rt;
        if (B <= outer && B >= hole2) {
          var fade = B < inner ? 1 : 1 - (Math.sqrt(B) - Math.sqrt(inner)) / (Math.sqrt(outer) - Math.sqrt(inner));
          if (fade < 0) fade = 0;
          var Z = Math.sqrt(B);
          var depth = m - Z;
          var idx = (depth / y0) * n | 0;
          var Rn = idx >= 0 && idx < n ? samples[idx] : 0;
          var Fr = -yt / Z * Rn / m;
          var kr = -rt / Z * Rn / m;
          img.data[O] = 128 + Fr * 127 * fade;
          img.data[O + 1] = 128 + kr * 127 * fade;
          img.data[O + 2] = 0;
          img.data[O + 3] = 255;
        }
      }
    }
    ctx.putImageData(img, 0, 0);
    return cv;
  }

  /* ---------- 4. 镜面高光图（45° 菲涅尔） ---------- */
  function specularMap(w, h, radius, bezel, angle, dpr) {
    dpr = dpr || 1;
    angle = angle == null ? Math.PI / 3 : angle;
    var cw = Math.max(1, Math.round(w * dpr));
    var ch = Math.max(1, Math.round(h * dpr));
    var cv = document.createElement('canvas');
    cv.width = cw; cv.height = ch;
    var ctx = cv.getContext('2d');
    var img = ctx.createImageData(cw, ch);
    new Uint32Array(img.data.buffer).fill(0);
    var c = radius * dpr, hh = bezel * dpr;
    var f = [Math.cos(angle), Math.sin(angle)];
    var m2 = c * c, outer = (c + dpr) * (c + dpr), hole = Math.max(0, c - hh);
    var hole2 = hole * hole;
    var gx = cw - c * 2, gy = ch - c * 2;
    for (var p = 0; p < ch; p++) {
      for (var P = 0; P < cw; P++) {
        var T = (p * cw + P) * 4;
        var A = P < c, R = P >= cw - c, B = p < c, Bt = p >= ch - c;
        var C = A ? P - c : R ? P - c - gx : 0;
        var O = B ? p - c : Bt ? p - c - gy : 0;
        var q = C * C + O * O;
        if (q <= outer && q >= hole2) {
          var et = Math.sqrt(q);
          var gt = c - et;
          var fade = q < m2 ? 1 : 1 - (et - Math.sqrt(m2)) / (Math.sqrt(outer) - Math.sqrt(m2));
          if (fade < 0) fade = 0;
          var ux = C / et, uy = -O / et;
          var k = Math.abs(ux * f[0] + uy * f[1]) * Math.sqrt(Math.max(0, 1 - Math.pow(1 - gt / (1 * dpr), 2)));
          var Z = 255 * k;
          var alpha = Z * fade;
          img.data[T] = Z; img.data[T + 1] = Z; img.data[T + 2] = Z; img.data[T + 3] = alpha;
        }
      }
    }
    ctx.putImageData(img, 0, 0);
    return cv;
  }

  /* ---------- 5. 缓存 ---------- */
  var POS = new Map();  // 位移图 dataURL
  var SPEC = new Map(); // 高光图 dataURL

  function posKey(o) { return [o.w, o.h, o.radius, o.bezel, o.ior, o.bezelType].join(':'); }
  function posURL(o) {
    var k = posKey(o);
    if (POS.has(k)) return POS.get(k);
    var samples = displacementSamples(o.thickness, o.bezel, BEZEL_FNS[o.bezelType] || bezelSquircle, o.ior, 128);
    o.maxDisp = 0;
    for (var i = 0; i < samples.length; i++) {
      var a = Math.abs(samples[i]);
      if (a > o.maxDisp) o.maxDisp = a;
    }
    var cv = displacementMap(o.w, o.h, o.radius, o.bezel, o.maxDisp, samples, o.dpr);
    var url = cv.toDataURL();
    if (POS.size > 40) POS.clear();
    POS.set(k, url);
    return url;
  }
  function specURL(o) {
    var k = [o.w, o.h, o.radius, o.bezel, o.dpr].join(':');
    if (SPEC.has(k)) return SPEC.get(k);
    var cv = specularMap(o.w, o.h, o.radius, o.bezel, Math.PI / 3, o.dpr);
    var url = cv.toDataURL();
    if (SPEC.size > 40) SPEC.clear();
    SPEC.set(k, url);
    return url;
  }

  /* ---------- 6. SVG 滤镜链 ---------- */
  function defsRoot() {
    var svg = document.getElementById(SVG_ROOT_ID);
    if (!svg) {
      svg = document.createElementNS(NS, 'svg');
      svg.id = SVG_ROOT_ID;
      svg.setAttribute('aria-hidden', 'true');
      svg.setAttribute('color-interpolation-filters', 'sRGB');
      svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
      var defs = document.createElementNS(NS, 'defs');
      svg.appendChild(defs);
      document.body.appendChild(svg);
    }
    return svg.firstChild;
  }

  function el(name, attrs) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    return n;
  }

  function buildFilter(id, o) {
    var defs = defsRoot();
    var old = document.getElementById(id);
    if (old) old.parentNode.removeChild(old);

    var dark = document.documentElement.dataset.theme === 'dark';
    var bright = dark
      ? '0.9 0 0 0 -0.3  0 0.9 0 0 -0.3  0 0 0.9 0 -0.3  0 0 0 1 0'
      : '1.03 0 0 0 0.2  0 1.03 0 0 0.2  0 0 1.03 0 0.2  0 0 0 1 0';

    var f = el('filter', {
      id: id,
      filterUnits: 'userSpaceOnUse',
      x: -6, y: -6,
      width: o.w + 12, height: o.h + 12,
      'color-interpolation-filters': 'sRGB'
    });

    f.appendChild(el('feImage', { href: posURL(o), x: 0, y: 0, width: o.w, height: o.h, result: 'displacement_map' }));
    f.appendChild(el('feDisplacementMap', {
      in: 'SourceGraphic', in2: 'displacement_map', scale: (o.maxDisp * o.scaleRatio).toFixed(2),
      xChannelSelector: 'R', yChannelSelector: 'G', result: 'displaced'
    }));
    f.appendChild(el('feColorMatrix', { in: 'displaced', type: 'matrix', values: bright, result: 'brightened' }));
    f.appendChild(el('feGaussianBlur', { in: 'brightened', stdDeviation: o.blur, result: 'blurred' }));
    f.appendChild(el('feColorMatrix', { in: 'blurred', type: 'saturate', values: String(o.sat), result: 'saturated' }));

    f.appendChild(el('feImage', { href: specURL(o), x: 0, y: 0, width: o.w, height: o.h, result: 'specular_layer' }));
    f.appendChild(el('feComposite', { in: 'saturated', in2: 'specular_layer', operator: 'in', result: 'specular_saturated' }));
    var ct = el('feComponentTransfer', { in: 'specular_layer', result: 'specular_faded' });
    ct.appendChild(el('feFuncA', { type: 'linear', slope: String(o.specOpacity) }));
    f.appendChild(ct);
    f.appendChild(el('feBlend', { in: 'specular_saturated', in2: 'saturated', mode: 'normal', result: 'withSaturation' }));
    f.appendChild(el('feBlend', { in: 'specular_faded', in2: 'withSaturation', mode: 'normal' }));

    defs.appendChild(f);
    return f;
  }

  /* ---------- 7. 挂载 ---------- */
  var PRESETS = [
    /* maxArea 是逐像素位移图的上限：大表格卡动辄 80 万像素，JS 算一遍要几百毫秒，
       而且表格本身垫了 88% 实底，折射根本看不见 —— 超过 36 万像素直接退回 CSS 玻璃 */
    { sel: '.card',      radius: 22, bezel: 18, thickness: 30, ior: 1.34, blur: 1.1, sat: 2.4, specOpacity: 0.26, scaleRatio: 1, bezelType: 'convex_squircle', maxArea: 360000 },
    { sel: '.stat',      radius: 22, bezel: 16, thickness: 26, ior: 1.36, blur: 0.9, sat: 2.6, specOpacity: 0.24, scaleRatio: 1, bezelType: 'convex_squircle', maxArea: 900000 },
    { sel: '.auth-card', radius: 22, bezel: 16, thickness: 30, ior: 1.38, blur: 1.2, sat: 2.6, specOpacity: 0.34, scaleRatio: 1, bezelType: 'convex_squircle', maxArea: 400000 },
    { sel: '.toast',     radius: 14, bezel: 10, thickness: 18, ior: 1.32, blur: 0.8, sat: 2.2, specOpacity: 0.30, scaleRatio: 1, bezelType: 'convex_squircle', maxArea: 200000 }
  ];

  var mounted = new WeakMap();
  var observer = null;
  var mo = null;
  var lastMountedCount = -1;
  var enabled = true;

  /* 面积上限可被页面配置覆盖：window.__LG_LIMITS = { card, stat, auth, toast }（像素面积）。
     页面启动时从 data/config 的 ui.glass_max_* 读出来，改完刷新即生效。 */
  function applyLimits() {
    var L = (typeof window !== 'undefined' && window.__LG_LIMITS) || null;
    if (!L) return;
    var map = { '.card': 'card', '.stat': 'stat', '.auth-card': 'auth', '.toast': 'toast' };
    for (var i = 0; i < PRESETS.length; i++) {
      var k = map[PRESETS[i].sel];
      var v = k ? parseInt(L[k], 10) : NaN;
      if (!isNaN(v) && v > 0) PRESETS[i].maxArea = v;
    }
  }

  function presetFor(node) {
    for (var i = 0; i < PRESETS.length; i++) {
      if (node.matches && node.matches(PRESETS[i].sel)) return PRESETS[i];
    }
    return null;
  }

  function apply(node, preset) {
    var r = node.getBoundingClientRect();
    var w = Math.round(r.width), h = Math.round(r.height);
    if (!w || !h) return;
    if (w * h > preset.maxArea) { clear(node); return; }

    var state = mounted.get(node);
    if (state && state.key === [w, h].join('x')) {
      // 滤镜节点还在就直接复用；被 sweep 或手动清掉过就必须重建，否则玻璃永久消失
      if (document.getElementById(state.id)) return;
      mounted.delete(node);
      state = null;
    }

    var id = 'lg-' + (state ? state.id.split('-')[1] : ++SEQ);
    var o = {
      w: w, h: h,
      radius: preset.radius, bezel: preset.bezel, thickness: preset.thickness,
      ior: preset.ior, blur: preset.blur, sat: preset.sat,
      specOpacity: preset.specOpacity, scaleRatio: preset.scaleRatio,
      bezelType: preset.bezelType, dpr: 1
    };
    try {
      buildFilter(id, o);
    } catch (e) {
      clear(node);
      return;
    }
    node.style.backdropFilter = 'url(#' + id + ')';
    node.style.webkitBackdropFilter = 'url(#' + id + ')';
    node.style.transform = node.style.transform || 'translateZ(0)';
    node.dataset.lg = id;
    mounted.set(node, { id: id, key: [w, h].join('x') });
    /* 滚动/拖拽过程中被重挂（尺寸变了）：别把轻量版切回全量，否则当场闪一下 */
    if (suspended) {
      var sid = lightFilter(id);
      if (sid) {
        node.dataset.lgKeep = id;
        node.style.backdropFilter = 'url(#' + sid + ')';
        node.style.webkitBackdropFilter = 'url(#' + sid + ')';
      }
    }
  }

  function clear(node) {
    var st = mounted.get(node);
    if (st) {
      var f = document.getElementById(st.id);
      if (f && f.parentNode) f.parentNode.removeChild(f);
      mounted.delete(node);
    }
    node.style.backdropFilter = '';
    node.style.webkitBackdropFilter = '';
    delete node.dataset.lg;
  }

  /* 切页后旧卡片已被 innerHTML 丢弃：回收它们的滤镜节点与引用，避免 defs 无限膨胀 */
  function sweep() {
    var defs = document.getElementById(SVG_ROOT_ID);
    if (!defs) return;
    var live = {};
    var ls = document.querySelectorAll('[data-lg]');
    for (var i = 0; i < ls.length; i++) live[ls[i].dataset.lg] = 1;
    var fs = defs.querySelectorAll('filter');
    for (var j = 0; j < fs.length; j++) {
      var fid = fs[j].id;
      /* 拖拽/滚动期间的轻量版（-s）：源滤镜还在就留着，源没了才一起回收 */
      if (/^.+-s$/.test(fid) && live[fid.slice(0, -2)]) continue;
      if (!live[fid] && fs[j].parentNode) fs[j].parentNode.removeChild(fs[j]);
    }
  }

  /* scope 限定在当前可见的页面容器里：整文档扫描 + 对每张卡片 getBoundingClientRect()
     会强制同步重排，切页时正好命中同一帧，看起来就是「闪一下」 */
  function refresh(scope) {
    if (!enabled) return;
    applyLimits();
    sweep();
    var root = (scope && scope.querySelectorAll) ? scope : document;
    for (var i = 0; i < PRESETS.length; i++) {
      var nodes = root.querySelectorAll(PRESETS[i].sel);
      for (var j = 0; j < nodes.length; j++) apply(nodes[j], PRESETS[i]);
    }
  }

  var timer = 0;
  function scheduleRefresh() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 320);
  }

  function mountAll() {
    applyLimits();
    if (observer) observer.disconnect();
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(scheduleRefresh);
      observer.observe(document.body);
    }
    /* 页面重绘（路由切换、表格重渲染）后自动重挂 */
    if (typeof MutationObserver !== 'undefined') {
      if (mo) mo.disconnect();
      mo = new MutationObserver(function () {
        var n = document.querySelectorAll('[data-lg]').length;
        if (n !== lastMountedCount) scheduleRefresh();
        lastMountedCount = n;
      });
      mo.observe(document.body, { childList: true, subtree: true });
    }
    window.addEventListener('resize', scheduleRefresh);
    // 主题切换后要重建（亮度偏置不同）
    var btn = document.getElementById('themeBtn');
    if (btn && !btn.dataset.lgBound) {
      btn.dataset.lgBound = '1';
      btn.addEventListener('click', function () {
        POS.clear(); SPEC.clear();
        // 等 app.js 改完 data-theme
        setTimeout(function () {
          document.querySelectorAll('[data-lg]').forEach(function (n) { mounted.delete(n); });
          refresh();
        }, 220);
      });
    }
    refresh();
  }

  /* 拖拽 / 滚动期间把贵价的折射滤镜换成「同一条链、只去掉位移」的轻量版：
     backdrop-filter: url(#lg-N) 每帧都要重跑 feDisplacementMap，主线程一卡，指针就跟不上手。
     不能直接换成 CSS blur —— 暗色主题的压暗来自链里的 feColorMatrix（rgb*0.9-0.3），
     换成 blur 就把这层压暗丢了，滚动时卡片会明显变浅。所以克隆一份 filter、拿掉位移那两步，
     亮度 / 饱和 / 高光全部原样保留。 */
  var suspended = false;

  function lightFilter(id) {
    var f = document.getElementById(id);
    if (!f) return null;
    var sid = id + '-s';
    var old = document.getElementById(sid);
    if (old && old.parentNode) old.parentNode.removeChild(old);
    var c = f.cloneNode(true);
    c.id = sid;
    var im = c.querySelector('feImage[result="displacement_map"]');
    if (im && im.parentNode) im.parentNode.removeChild(im);
    var dm = c.querySelector('feDisplacementMap');
    if (dm && dm.parentNode) dm.parentNode.removeChild(dm);
    var cm = c.querySelector('feColorMatrix[result="brightened"]') || c.querySelector('feColorMatrix');
    if (cm) cm.setAttribute('in', 'SourceGraphic');
    f.parentNode.appendChild(c);
    return sid;
  }

  function suspend() {
    if (suspended) return;
    suspended = true;
    var ls = document.querySelectorAll('[data-lg]');
    for (var i = 0; i < ls.length; i++) {
      var n = ls[i], id = n.dataset.lg;
      if (!id) continue;
      n.dataset.lgKeep = id;
      var sid = lightFilter(id);
      if (!sid) continue;
      n.style.backdropFilter = 'url(#' + sid + ')';
      n.style.webkitBackdropFilter = 'url(#' + sid + ')';
    }
  }

  function resume() {
    if (!suspended) return;
    suspended = false;
    var ls = document.querySelectorAll('[data-lg]');
    for (var i = 0; i < ls.length; i++) {
      var n = ls[i], id = n.dataset.lgKeep;
      if (!id) continue;
      n.style.backdropFilter = 'url(#' + id + ')';
      n.style.webkitBackdropFilter = 'url(#' + id + ')';
      delete n.dataset.lgKeep;
      var s = document.getElementById(id + '-s');
      if (s && s.parentNode) s.parentNode.removeChild(s);
    }
  }

  window.LiquidGlass = {
    mountAll: mountAll,
    refresh: refresh,
    suspend: suspend,
    resume: resume,
    refit: function () { POS.clear(); SPEC.clear(); mountAll(); },
    setEnabled: function (v) {
      enabled = !!v;
      if (!enabled) {
        document.querySelectorAll('[data-lg]').forEach(clear);
      } else refresh();
      try { localStorage.setItem('da-glass', enabled ? '1' : '0'); } catch (e) {}
    },
    getEnabled: function () { return enabled; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountAll);
  } else {
    mountAll();
  }
})();
