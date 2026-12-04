/* n.panel: ядро рабочего стола: окна, панель задач, меню «Пуск», диалоги, таблицы, графики, запросы к API. */
(function () {
  'use strict';
  var D = window.Desk = { apps: {}, order: [], wins: [], z: 10, user: '', csrf: '', host: '', version: '', theme: 'nui' };

  /* ── DOM ─────────────────────────────────────────────────────────────────── */
  function h(tag, p) {
    var e = document.createElement(tag);
    p = p || {};
    for (var k in p) {
      var v = p[k];
      if (v === undefined || v === null || v === false) continue;
      if (k === 'cls') e.className = v;
      else if (k === 'text') e.textContent = v;
      else if (k === 'on') for (var ev in v) e.addEventListener(ev, v[ev]);
      else if (k === 'style') for (var s in v) e.style[s] = v[s];
      else if (k === 'attrs') for (var a in v) e.setAttribute(a, v[a]);
      else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected') e[k] = v;
      else e.setAttribute(k, v === true ? '' : v);
    }
    for (var i = 2; i < arguments.length; i++) add(e, arguments[i]);
    return e;
  }
  function add(e, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) c.forEach(function (x) { add(e, x); });
    else e.appendChild(typeof c === 'object' ? c : document.createTextNode(String(c)));
  }
  function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); return e; }
  function ico(n, c) { return window.icon(n, c); }
  D.h = h; D.clear = clear; D.ico = ico;

  /* ── форматирование ─────────────────────────────────────────────────────── */
  D.bytes = function (n) {
    if (n === null || n === undefined || isNaN(n)) return '';
    var u = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ', 'ПБ'], i = 0;
    n = Number(n);
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i === 0 || n >= 100 ? Math.round(n) : n.toFixed(n >= 10 ? 1 : 2)).toString().replace('.', ',') + ' ' + u[i];
  };
  D.dur = function (s) {
    s = Math.floor(s); var d = Math.floor(s / 86400), hh = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return (d ? d + ' д ' : '') + (d || hh ? hh + ' ч ' : '') + m + ' мин' + (!d && !hh ? ' ' + (s % 60) + ' с' : '');
  };
  D.dt = function (t) {
    if (!t) return '';
    var d = new Date(t * 1000), p = function (x) { return x < 10 ? '0' + x : x; };
    return p(d.getDate()) + '.' + p(d.getMonth() + 1) + '.' + d.getFullYear() + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  };
  D.num = function (n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' '); };
  D.mobile = function () { return window.matchMedia('(max-width:760px)').matches; };
  D.pad = function (x) { return x < 10 ? '0' + x : '' + x; };

  /* ── API ─────────────────────────────────────────────────────────────────── */
  function qs(p) {
    if (!p) return '';
    var a = [];
    for (var k in p) if (p[k] !== undefined && p[k] !== null && p[k] !== '') a.push(encodeURIComponent(k) + '=' + encodeURIComponent(p[k]));
    return a.length ? '?' + a.join('&') : '';
  }
  D.qs = qs;
  D.req = function (method, url, body) {
    var opt = { method: method, credentials: 'same-origin', headers: { 'X-CSRF-Token': D.csrf } };
    if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    return fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (r.ok) return d;
        if (r.status === 401 && D.user) { D.showLogin('Сеанс завершён (простой или нет связи с панелью дольше минуты). Войдите снова.'); }
        var e = new Error(d.error || ('Ошибка ' + r.status)); e.status = r.status; e.pkg = d.pkg || ''; e.where = url.split('?')[0].replace('/api/', ''); throw e;
      });
    }, function () { var e = new Error('Нет связи с панелью. Проверьте подключение или SSH-туннель.'); e.status = 0; throw e; });
  };
  D.get = function (path, p) { return D.req('GET', '/api/' + path + qs(p)); };
  D.post = function (path, b) { return D.req('POST', '/api/' + path, b || {}); };
  /* Ошибка 501 = на сервере нет нужной программы: тихая плашка в окне вместо красного тоста */
  D.missing = function (e) {
    var win = D.wins.filter(function (w) { return w.el.classList.contains('active') && !w.min; })[0];
    if (!win) { D.toast(e.message, 'bad'); return; }
    var old = win.body.querySelector('.nohint'); if (old) old.remove();
    var box = h('div', { cls: 'nohint' }, h('span', { text: 'Внимание: ' + e.message }));
    if (e.pkg) box.appendChild(D.btn('Установить ' + e.pkg, function () {
      D.post('soft/apt', { action: 'install', packages: [e.pkg] }).then(function (r) { D.openJob(r.id, 'Установка ' + e.pkg, function () { box.remove(); }); }).catch(D.fail);
    }));
    win.body.insertBefore(box, win.body.firstChild);
  };
  var lastToast = { t: '', at: 0 };
  D.fail = function (e) {
    if (e && e.status === 501) return D.missing(e);
    var m = e && e.message ? e.message : String(e), now = Date.now();
    if (m === lastToast.t && now - lastToast.at < 8000) return;  /* опрос не спамит одним и тем же */
    lastToast = { t: m, at: now };
    D.toast(e && e.where && e.status !== 401 ? m + '  [' + e.where + ', код ' + e.status + ']' : m, 'bad');
  };
  D.url = function (path, p) { return '/api/' + path + qs(p); };

  /* ── окна ───────────────────────────────────────────────────────────────── */
  D.app = function (def) { D.apps[def.id] = def; D.order.push(def.id); };

  function deskSize() { var d = document.getElementById('desk'); return { w: d.clientWidth, h: d.clientHeight }; }

  D.open = function (id, args) {
    var def = D.apps[id];
    if (!def) return null;
    if (def.single) {
      var ex = D.wins.filter(function (w) { return w.app === id; })[0];
      if (ex) { D.show(ex); if (ex.onArgs) ex.onArgs(args || {}); return ex; }
    }
    var sz = deskSize(), n = D.wins.length;
    var w = Math.min(def.w || 720, sz.w - 10), hh = Math.min(def.h || 480, sz.h - 10);
    var win = { app: id, def: def, timers: [], closers: [], min: false, max: false };
    win.setTitle = function (t) { win.title.textContent = t; win.btn.lastChild.textContent = t; win.btn.title = t; };
    win.close = function () {
      var go = function () {
        win.timers.forEach(clearInterval); win.closers.forEach(function (f) { try { f(); } catch (e) { /* пусто */ } });
        D.wins = D.wins.filter(function (x) { return x !== win; });
        win.el.remove(); win.btn.remove(); D.focusTop();
      };
      if (win.canClose) { Promise.resolve(win.canClose()).then(function (ok) { if (ok) go(); }); } else go();
    };
    win.every = function (ms, fn, now) {
      var t = setInterval(function () { if (!win.min && !document.hidden) fn(); }, ms);
      win.timers.push(t); if (now !== false) fn(); return t;
    };
    win.status = function (items) {
      if (!win.sb) { win.sb = h('div', { cls: 'statusbar' }); win.body.appendChild(win.sb); }
      clear(win.sb); [].concat(items).forEach(function (t) { if (t !== null && t !== undefined && t !== '') win.sb.appendChild(h('span', { text: t })); });
    };
    win.body = h('div', { cls: 'win-body' });
    win.title = h('span', { text: def.title });
    var bmin = h('button', { cls: 'wb min', title: 'Свернуть', on: { click: function (e) { e.stopPropagation(); D.minimize(win); } } }, svgBtn('M1 8h8'));
    var bmax = h('button', { cls: 'wb max', title: 'Развернуть', on: { click: function (e) { e.stopPropagation(); D.toggleMax(win); } } }, svgBtn('M1 1h8v8H1z'));
    var bx = h('button', { cls: 'wb x', title: 'Закрыть', on: { click: function (e) { e.stopPropagation(); win.close(); } } }, svgBtn('M1 1l8 8M9 1L1 9'));
    win.title.className = 'title-bar-text';
    bmin.setAttribute('aria-label', 'Minimize'); bmax.setAttribute('aria-label', 'Maximize'); bx.setAttribute('aria-label', 'Close');
    var bar = h('div', { cls: 'win-title title-bar' }, ico(def.icon), win.title, h('div', { cls: 'title-bar-controls' }, bmin, bmax, bx));
    win.el = h('div', { cls: 'win window' + (def.fit ? ' fit' : ''), style: { left: (30 + n * 26) % Math.max(40, sz.w - w) + 'px', top: (20 + n * 24) % Math.max(30, sz.h - hh) + 'px', width: w + 'px', height: hh + 'px' } }, bar, win.body,
      h('div', { cls: 'rz' }), h('div', { cls: 'rz e' }), h('div', { cls: 'rz s' }));
    win.btn = h('button', { cls: 'tbtn', title: def.title, on: { click: function () { if (!win.min && win.el.classList.contains('active')) D.minimize(win); else D.show(win); } } }, ico(def.icon), h('span', { text: def.title }));
    document.getElementById('wm').appendChild(win.el);
    document.getElementById('tasks').appendChild(win.btn);
    D.wins.push(win);
    win.el.addEventListener('pointerdown', function () { D.focus(win); }, true);
    bar.addEventListener('dblclick', function () { D.toggleMax(win); });
    dragWin(win, bar); resizeWin(win);
    D.focus(win);
    try { def.open(win, args || {}); } catch (e) { D.fail(e); win.body.appendChild(h('div', { cls: 'pad err', text: 'Не удалось открыть окно: ' + e.message })); console.error(e); }
    return win;
  };
  function svgBtn(d) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', '0 0 10 10');
    var p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', d); s.appendChild(p);
    return s;
  }
  D.focus = function (win) {
    D.wins.forEach(function (w) { w.el.classList.toggle('active', w === win); w.btn.classList.toggle('on', w === win); });
    win.el.style.zIndex = ++D.z; D.closeStart();
  };
  D.show = function (win) { win.min = false; win.el.classList.remove('hidden'); D.focus(win); };
  D.minimize = function (win) { win.min = true; win.el.classList.add('hidden'); win.btn.classList.remove('on'); D.focusTop(); };
  D.toggleMax = function (win) { win.max = !win.max; win.el.classList.toggle('max', win.max); if (win.onResize) win.onResize(); };
  D.focusTop = function () {
    var vis = D.wins.filter(function (w) { return !w.min; }).sort(function (a, b) { return (+a.el.style.zIndex) - (+b.el.style.zIndex); });
    if (vis.length) D.focus(vis[vis.length - 1]);
  };
  function dragWin(win, bar) {
    bar.addEventListener('pointerdown', function (e) {
      if (e.target.closest('.wb') || win.max || D.mobile()) return;
      var sx = e.clientX, sy = e.clientY, ox = win.el.offsetLeft, oy = win.el.offsetTop;
      bar.setPointerCapture(e.pointerId);
      var mv = function (ev) {
        var s = deskSize();
        win.el.style.left = Math.max(-win.el.offsetWidth + 80, Math.min(s.w - 60, ox + ev.clientX - sx)) + 'px';
        win.el.style.top = Math.max(0, Math.min(s.h - 30, oy + ev.clientY - sy)) + 'px';
      };
      var up = function () { bar.removeEventListener('pointermove', mv); bar.removeEventListener('pointerup', up); };
      bar.addEventListener('pointermove', mv); bar.addEventListener('pointerup', up);
    });
  }
  function resizeWin(win) {
    [].forEach.call(win.el.querySelectorAll('.rz'), function (g) {
      g.addEventListener('pointerdown', function (e) {
        if (win.max) return;
        e.preventDefault(); e.stopPropagation(); D.focus(win); win.el.classList.remove('fit');
        var sx = e.clientX, sy = e.clientY, ow = win.el.offsetWidth, oh = win.el.offsetHeight, dx = !g.classList.contains('s'), dy = !g.classList.contains('e');
        g.setPointerCapture(e.pointerId);
        var mv = function (ev) {
          if (dx) win.el.style.width = Math.max(280, ow + ev.clientX - sx) + 'px';
          if (dy) win.el.style.height = Math.max(160, oh + ev.clientY - sy) + 'px';
          if (win.onResize) win.onResize();
        };
        var up = function () { g.removeEventListener('pointermove', mv); g.removeEventListener('pointerup', up); };
        g.addEventListener('pointermove', mv); g.addEventListener('pointerup', up);
      });
    });
  }

  /* ── диалоги ─────────────────────────────────────────────────────────────── */
  var dlgQueue = [], dlgBusy = false;
  D.dialog = function (o) {
    return new Promise(function (res) { dlgQueue.push({ o: o, res: res }); pump(); });
  };
  function pump() {
    if (dlgBusy || !dlgQueue.length) return;
    dlgBusy = true;
    var q = dlgQueue.shift(), o = q.o, m = document.getElementById('modal');
    var done = function (v) { document.removeEventListener('keydown', key, true); m.classList.remove('on'); clear(m); dlgBusy = false; q.res(v); pump(); };
    var body = typeof o.body === 'string' ? h('div', { cls: 'dlg-m', text: o.body }) : h('div', { cls: 'dlg-m' }, o.body);
    var btns = (o.buttons || [{ text: 'OK', value: true, primary: true }]).map(function (b) {
      var bt = h('button', { cls: 'btn' + (b.primary ? ' primary' : '') + (b.danger ? ' danger' : ''), text: b.text, on: { click: function () {
        if (b.validate) { var r = b.validate(); if (r !== true) { if (r) D.toast(r, 'bad'); return; } }
        done(b.value);
      } } });
      bt._b = b; return bt;
    });
    var box = h('div', { cls: 'dlg', style: { width: o.width ? Math.min(o.width, window.innerWidth - 16) + 'px' : '' }, role: 'dialog' },
      h('div', { cls: 'win-title' }, ico(o.icon || 'info'), h('span', { text: o.title || 'Сообщение' }),
        o.noClose ? null : h('button', { cls: 'wb x', title: 'Закрыть', on: { click: function () { done(o.cancelValue === undefined ? null : o.cancelValue); } } }, svgBtn('M1 1l8 8M9 1L1 9'))),
      h('div', { cls: 'dlg-b' }, o.noIcon ? null : ico(o.icon || 'info'), body), h('div', { cls: 'dlg-f' }, btns));
    var key = function (e) {
      if (e.key === 'Escape' && !o.noClose) { e.stopPropagation(); done(o.cancelValue === undefined ? null : o.cancelValue); }
      else if (e.key === 'Enter' && !(e.target && e.target.tagName === 'TEXTAREA') && !(e.target && e.target.tagName === 'BUTTON')) {
        var p = btns.filter(function (b) { return b._b.primary; })[0]; if (p) { e.preventDefault(); p.click(); }
      }
    };
    document.addEventListener('keydown', key, true);
    clear(m); m.appendChild(box); m.classList.add('on');
    if (o.onOpen) o.onOpen(box, done);
    var f = box.querySelector('input:not([type=checkbox]),textarea,select'); if (f) { f.focus(); if (f.select && f.type === 'text') f.select(); }
    else { var pb = btns.filter(function (b) { return b._b.primary; })[0] || btns[0]; if (pb) pb.focus(); }
  }
  D.alert = function (msg, title, icon) { return D.dialog({ title: title || 'Сообщение', icon: icon || 'info', body: msg }); };
  D.confirm = function (msg, o) {
    o = o || {};
    return D.dialog({ title: o.title || 'Подтверждение', icon: o.danger ? 'warn' : 'question', body: msg, cancelValue: false,
      buttons: [{ text: o.ok || 'OK', value: true, primary: !o.danger, danger: o.danger }, { text: o.cancel || 'Отмена', value: false, primary: !!o.danger }] });
  };
  D.prompt = function (o) {
    var inp = h('input', { type: o.type || 'text', value: o.value || '', placeholder: o.placeholder || '', style: { width: '100%' }, autocomplete: 'off' });
    return D.dialog({ title: o.title || 'Ввод', icon: o.icon || 'question', width: o.width || 380,
      body: h('div', null, o.label ? h('div', { text: o.label, style: { marginBottom: '6px' } }) : null, inp, o.hint ? h('div', { cls: 'dim tiny', text: o.hint, style: { marginTop: '5px' } }) : null),
      buttons: [{ text: o.ok || 'OK', primary: true, value: 'ok', validate: function () { return o.validate ? o.validate(inp.value) : true; } }, { text: 'Отмена', value: null }] })
      .then(function (r) { return r === 'ok' ? inp.value : null; });
  };
  /* форма: fields=[{key,label,type:text|password|number|select|check|textarea,value,options:[[v,t]],hint,req}] */
  D.form = function (o) {
    var ctl = {}, rows = o.fields.map(function (f) {
      var c;
      if (f.type === 'select') c = h('select', null, f.options.map(function (x) { return h('option', { value: x[0], text: x[1], selected: String(x[0]) === String(f.value) }); }));
      else if (f.type === 'check') c = h('input', { type: 'checkbox', checked: !!f.value });
      else if (f.type === 'textarea') c = h('textarea', { rows: f.rows || 5, value: f.value || '', style: { width: '100%' } });
      else c = h('input', { type: f.type || 'text', value: f.value === undefined ? '' : f.value, placeholder: f.placeholder || '', autocomplete: 'off', style: { flex: 1, minWidth: '160px' } });
      ctl[f.key] = c;
      if (f.type === 'check') return h('label', { cls: 'chk', style: { margin: '6px 0' } }, c, f.label, f.hint ? h('span', { cls: 'dim tiny', text: ' ' + f.hint }) : null);
      return h('div', { style: { margin: '6px 0' } }, h('div', { cls: 'row', style: { margin: 0, flexWrap: f.type === 'textarea' ? 'wrap' : 'nowrap' } }, f.label ? h('label', { text: f.label, style: { minWidth: '110px' } }) : null, c),
        f.hint ? h('div', { cls: 'dim tiny', text: f.hint, style: { margin: '2px 0 0 118px' } }) : null);
    });
    var get = function () { var r = {}; o.fields.forEach(function (f) { var c = ctl[f.key]; r[f.key] = f.type === 'check' ? c.checked : c.value; }); return r; };
    return D.dialog({ title: o.title, icon: o.icon || 'props', width: o.width || 460, noIcon: !!o.noIcon, body: h('div', { style: { width: '100%' } }, o.intro ? h('div', { text: o.intro, style: { marginBottom: '6px' } }) : null, rows),
      buttons: [{ text: o.ok || 'OK', primary: true, value: 'ok', validate: function () { return o.validate ? o.validate(get()) : true; } }, { text: 'Отмена', value: null }] })
      .then(function (r) { return r === 'ok' ? get() : null; });
  };

  /* ── уведомления и меню ──────────────────────────────────────────────────── */
  D.toast = function (text, kind) {
    var t = h('div', { cls: 'toast ' + (kind || ''), text: text }), box = document.getElementById('toasts');
    box.appendChild(t); setTimeout(function () { t.remove(); }, kind === 'bad' ? 7000 : 3500);
    t.addEventListener('click', function () { t.remove(); });
  };
  var ctx = null;
  D.closeMenu = function () { if (ctx) { ctx.remove(); ctx = null; } };
  D.menu = function (x, y, items) {
    D.closeMenu();
    ctx = h('div', { cls: 'ctx' }, items.map(function (i) {
      if (i.sep) return h('hr');
      return h('div', { cls: i.off ? 'off' : '', text: i.text, on: { click: function (e) { e.stopPropagation(); D.closeMenu(); if (i.fn) i.fn(); } } });
    }));
    document.body.appendChild(ctx);
    ctx.style.left = Math.max(0, Math.min(x, window.innerWidth - ctx.offsetWidth - 4)) + 'px';
    ctx.style.top = Math.max(0, Math.min(y, window.innerHeight - ctx.offsetHeight - 4)) + 'px';
  };
  document.addEventListener('pointerdown', function (e) { if (ctx && !ctx.contains(e.target)) D.closeMenu(); }, true);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { D.closeMenu(); D.closeStart(); } });
  D.longpress = function (node, fn) {
    var t = null, sx = 0, sy = 0;
    node.addEventListener('touchstart', function (e) { var p = e.touches[0]; sx = p.clientX; sy = p.clientY; t = setTimeout(function () { t = null; fn(sx, sy, e); }, 550); }, { passive: true });
    ['touchend', 'touchcancel'].forEach(function (n) { node.addEventListener(n, function () { clearTimeout(t); }, { passive: true }); });
    node.addEventListener('touchmove', function (e) { var p = e.touches[0]; if (Math.abs(p.clientX - sx) + Math.abs(p.clientY - sy) > 10) clearTimeout(t); }, { passive: true });
  };

  /* ── кнопки, панели инструментов, вкладки ───────────────────────────────── */
  D.btn = function (text, fn, o) {
    o = o || {};
    var b = h('button', { cls: 'btn' + (o.primary ? ' primary' : '') + (o.danger ? ' danger' : ''), title: o.title || '', disabled: o.disabled, on: { click: function (e) { e.stopPropagation(); if (fn) fn(e); } } }, o.icon ? ico(o.icon) : null, text ? h('span', { text: text }) : null);
    return b;
  };
  D.toolbar = function () { return h('div', { cls: 'toolbar' }, [].slice.call(arguments)); };
  D.sep = function () { return h('span', { cls: 'sep' }); };
  D.sp = function () { return h('span', { cls: 'sp' }); };
  /* вкладки: tabs=[{id,title,render(pane,tab)}]; render вызывается при первом открытии, tab.refresh — при повторных */
  D.tabs = function (tabs, o) {
    o = o || {};
    var head = h('div', { cls: 'tabs' }), body = h('div', { cls: 'pane' }), cur = null;
    var root = h('div', { style: { display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 } }, head, body);
    tabs.forEach(function (t) {
      t.btn = h('div', { cls: 'tab', text: t.title, on: { click: function () { sel(t); } } }); head.appendChild(t.btn);
      t.pane = h('div', { style: { display: 'none', flex: 1, minHeight: 0, flexDirection: 'column' } }); body.appendChild(t.pane);
    });
    function sel(t) {
      tabs.forEach(function (x) { x.btn.classList.toggle('on', x === t); x.pane.style.display = x === t ? 'flex' : 'none'; });
      if (!t.ready) { t.ready = true; t.render(t.pane, t); } else if (t.refresh) t.refresh();
      cur = t; if (o.onChange) o.onChange(t);
    }
    root.select = function (id) { var t = tabs.filter(function (x) { return x.id === id; })[0] || tabs[0]; sel(t); };
    root.current = function () { return cur; };
    root.select(o.start || tabs[0].id);
    return root;
  };
  D.bar = function (pct, label) {
    pct = Math.max(0, Math.min(100, pct || 0));
    return h('div', { cls: 'bar ' + (pct > 90 ? 'bad' : pct > 75 ? 'warn' : '') }, h('i', { style: { width: pct + '%' } }), h('b', { text: label || (Math.round(pct) + '%') }));
  };
  D.kv = function (pairs) {
    var dl = h('dl', { cls: 'kv', style: { margin: 0 } });
    pairs.forEach(function (p) { if (p) { dl.appendChild(h('dt', { text: p[0] })); dl.appendChild(h('dd', null, p[1])); } });
    return dl;
  };
  D.group = function (title, kids) { return h('div', { cls: 'grp' }, h('h3', { text: title }), kids); };

  /* ── таблица ─────────────────────────────────────────────────────────────── */
  D.table = function (o) {
    var rows = [], view = [], selKeys = {}, sortKey = o.sort || null, sortDesc = !!o.desc, anchor = -1;
    var keyOf = o.rowKey || function (r, i) { return i; };
    var thead = h('tr'), tbody = h('tbody'), tbl = h('table', { cls: 'tbl' }, h('thead', null, thead), tbody);
    var root = h('div', { cls: 'content', tabindex: 0 }, tbl);
    if (o.checkbox) thead.appendChild(h('th', { cls: 'ck' }, h('input', { type: 'checkbox', on: { click: function (e) { e.stopPropagation(); selKeys = {}; if (e.target.checked) view.forEach(function (r, i) { selKeys[keyOf(r, i)] = 1; }); paint(); fire(); } } })));
    o.cols.forEach(function (c) {
      var th = h('th', { cls: (c.align === 'r' ? 'r ' : '') + (c.cls || ''), text: c.title, on: { click: function () { if (c.sortable === false) return; if (sortKey === c.key) sortDesc = !sortDesc; else { sortKey = c.key; sortDesc = false; } apply(); } } });
      c.th = th; thead.appendChild(th);
    });
    function val(c, r) { return c.get ? c.get(r) : r[c.key]; }
    function apply() {
      view = rows.slice();
      if (o.filter) view = view.filter(o.filter);
      var c = o.cols.filter(function (x) { return x.key === sortKey; })[0];
      if (c) view.sort(function (a, b) {
        var x = val(c, a), y = val(c, b), r;
        if (typeof x === 'number' && typeof y === 'number') r = x - y; else r = String(x === undefined ? '' : x).localeCompare(String(y === undefined ? '' : y), 'ru', { numeric: true, sensitivity: 'base' });
        return sortDesc ? -r : r;
      });
      if (o.pin) view.sort(function (a, b) { return (o.pin(b) ? 1 : 0) - (o.pin(a) ? 1 : 0); });
      o.cols.forEach(function (x) { x.th.classList.toggle('s', x.key === sortKey); x.th.classList.toggle('d', x.key === sortKey && sortDesc); });
      paint();
    }
    function paint() {
      clear(tbody);
      if (!view.length) { tbody.appendChild(h('tr', null, h('td', { colspan: o.cols.length + (o.checkbox ? 1 : 0), cls: 'dim', text: o.empty || 'Нет данных', style: { padding: '14px' } }))); return; }
      var frag = document.createDocumentFragment();
      view.forEach(function (r, i) {
        var k = keyOf(r, i), tr = h('tr', { cls: (selKeys[k] ? 'sel ' : '') + (o.rowClass ? o.rowClass(r) || '' : '') });
        if (o.checkbox) tr.appendChild(h('td', { cls: 'ck' }, h('input', { type: 'checkbox', checked: !!selKeys[k], on: { click: function (e) { e.stopPropagation(); toggle(k, i, true); } } })));
        o.cols.forEach(function (c) {
          var v = c.render ? c.render(r) : val(c, r);
          tr.appendChild(h('td', { cls: (c.align === 'r' ? 'r ' : '') + (c.wrap ? 'w ' : '') + (c.cls || ''), title: c.tip ? c.tip(r) : '' }, v === undefined || v === null ? '' : v));
        });
        tr.addEventListener('click', function (e) {
          if (e.shiftKey && anchor >= 0 && o.multi) { selKeys = {}; var a = Math.min(anchor, i), b = Math.max(anchor, i); for (var j = a; j <= b; j++) selKeys[keyOf(view[j], j)] = 1; }
          else if ((e.ctrlKey || e.metaKey) && o.multi) toggle(k, i, true);
          else if (o.multi && o.checkbox && D.mobile()) toggle(k, i, true);
          else { selKeys = {}; selKeys[k] = 1; anchor = i; }
          paint(); fire();
          if (o.tapOpen && D.mobile() && o.onOpen && !e.ctrlKey) o.onOpen(r);
        });
        tr.addEventListener('dblclick', function () { if (o.onOpen) o.onOpen(r); });
        tr.addEventListener('contextmenu', function (e) { if (!o.onMenu) return; e.preventDefault(); if (!selKeys[k]) { selKeys = {}; selKeys[k] = 1; anchor = i; paint(); fire(); } o.onMenu(r, e.clientX, e.clientY); });
        if (o.onMenu) D.longpress(tr, function (x, y) { if (!selKeys[k]) { selKeys = {}; selKeys[k] = 1; paint(); fire(); } o.onMenu(r, x, y); });
        frag.appendChild(tr);
      });
      tbody.appendChild(frag);
    }
    function toggle(k, i) { if (selKeys[k]) delete selKeys[k]; else selKeys[k] = 1; anchor = i; paint(); fire(); }
    function sel() { return view.filter(function (r, i) { return selKeys[keyOf(r, i)]; }); }
    function fire() { if (o.onSelect) o.onSelect(sel()); }
    root.addEventListener('keydown', function (e) {
      var s = sel(), i = s.length ? view.indexOf(s[s.length - 1]) : -1;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); var n = Math.max(0, Math.min(view.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)));
        if (view.length) { selKeys = {}; selKeys[keyOf(view[n], n)] = 1; anchor = n; paint(); fire(); var tr = tbody.children[n]; if (tr && tr.scrollIntoView) tr.scrollIntoView({ block: 'nearest' }); }
      } else if (e.key === 'Enter' && s.length && o.onOpen) { o.onOpen(s[0]); }
      else if (e.key === 'Delete' && s.length && o.onDelete) { o.onDelete(s); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a' && o.multi) { e.preventDefault(); selKeys = {}; view.forEach(function (r, j) { selKeys[keyOf(r, j)] = 1; }); paint(); fire(); }
    });
    root.set = function (r, keep) {
      rows = r;
      if (keep !== false) { var have = {}; r.forEach(function (x, i) { have[keyOf(x, i)] = 1; }); for (var k in selKeys) if (!have[k]) delete selKeys[k]; } else selKeys = {};
      var st = root.scrollTop; apply(); root.scrollTop = st; fire();
    };
    root.sel = sel; root.view = function () { return view; }; root.clear = function () { selKeys = {}; paint(); fire(); };
    root.refilter = apply; root.rowsAll = function () { return rows; };
    root.selectKey = function (k) { selKeys = {}; selKeys[k] = 1; paint(); fire(); };
    paint();
    return root;
  };

  /* ── график ──────────────────────────────────────────────────────────────── */
  D.graph = function (o) {
    o = o || {};
    var cv = h('canvas', { cls: 'graph' });
    if (o.height) cv.style.height = o.height + 'px';
    cv.draw = function (series, max, fmt) {
      var r = window.devicePixelRatio || 1, w = cv.clientWidth, hh = cv.clientHeight;
      if (!w || !hh) return;
      cv.width = w * r; cv.height = hh * r;
      var g = cv.getContext('2d'); g.scale(r, r); g.clearRect(0, 0, w, hh);
      var css = getComputedStyle(document.documentElement), cvar = function (n, d) { return css.getPropertyValue(n).trim() || d; };
      var palette = { '#4f4': cvar('--g-a', '#4f4'), '#3f3': cvar('--g-a', '#3f3'), '#fd4': cvar('--g-b', '#fd4'), '#6cf': cvar('--g-c', '#6cf') };
      g.strokeStyle = cvar('--g-grid', '#0a4a0a'); g.lineWidth = 1;
      for (var i = 1; i < 4; i++) { var y = Math.round(hh * i / 4) + .5; g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke(); }
      var m = max || Math.max.apply(null, [1].concat.apply([], series.map(function (s) { return s.data; }))) * 1.15;
      series.forEach(function (s) {
        var d = s.data; if (d.length < 2) return;
        g.strokeStyle = palette[s.color || '#3f3'] || s.color; g.lineWidth = 1.5; g.beginPath();
        var pts = o.points || 90, step = (w - 1) / (pts - 1);
        d.forEach(function (v, j) { var x = w - 1 - (d.length - 1 - j) * step, yy = hh - 2 - (hh - 4) * Math.min(v, m) / m; if (j === 0) g.moveTo(x, yy); else g.lineTo(x, yy); });
        g.stroke();
      });
      g.fillStyle = cvar('--g-text', '#7f7'); g.font = '10px sans-serif'; g.fillText(fmt ? fmt(m) : Math.round(m), 4, 11);
    };
    return cv;
  };

  /* ── выполнение заданий (apt, консоль) ───────────────────────────────────── */
  D.openJob = function (id, title, onDone) {
    return D.open('job', { id: id, title: title, onDone: onDone });
  };

  /* ── меню «Пуск», рабочий стол, часы ────────────────────────────────────── */
  var startOn = false;
  D.closeStart = function () { startOn = false; document.getElementById('startmenu').classList.remove('on'); document.getElementById('start').classList.remove('on'); };
  function toggleStart(e) { e.stopPropagation(); startOn = !startOn; document.getElementById('startmenu').classList.toggle('on', startOn); document.getElementById('start').classList.toggle('on', startOn); }
  function buildDesktop() {
    var ic = clear(document.getElementById('icons')), sl = clear(document.querySelector('.sm-l')), sr = clear(document.querySelector('.sm-r'));
    D.order.forEach(function (id) {
      var a = D.apps[id];
      if (a.desk) {
        var d = h('div', { cls: 'dicon', on: { click: function (e) { [].forEach.call(ic.children, function (x) { x.classList.remove('on'); }); d.classList.add('on'); if (D.mobile() || e.detail > 1) D.open(id); } } }, ico(a.icon), a.title);
        ic.appendChild(d);
      }
      if (a.menu) {
        var item = h('div', { cls: 'sm-i', on: { click: function () { D.closeStart(); D.open(id); } } }, ico(a.icon), h('div', null, h('b', { text: a.title }), a.desc ? h('small', { text: a.desc }) : null));
        (a.menu === 'right' ? sr : sl).appendChild(item);
      }
    });
    document.getElementById('desk').addEventListener('pointerdown', function (e) { if (e.target.id === 'desk' || e.target.id === 'icons') { [].forEach.call(ic.children, function (x) { x.classList.remove('on'); }); D.closeStart(); } });
  }
  function tick() {
    var d = new Date();
    document.getElementById('clock').textContent = D.pad(d.getHours()) + ':' + D.pad(d.getMinutes());
    document.getElementById('clock').title = d.toLocaleString('ru-RU');
  }
  function localTheme() { var t = ''; try { t = localStorage.getItem('npanel_theme') || ''; } catch (e) { } return ['nui', 'xp', 'classic'].indexOf(t) >= 0 ? t : ''; }
  D.localTheme = localTheme;
  D.setTheme = function (t, save) {
    D.theme = t; if (save) { try { localStorage.setItem('npanel_theme', t); } catch (e) { } } document.documentElement.setAttribute('data-theme', t);
    var f = { xp: 'xp.layer.css', classic: '98.layer.css' }[t] || 'none.css';   /* окна и кнопки в темах xp и classic рисуют XP.css и 98.css */
    document.getElementById('themecss').setAttribute('href', '/vendor/' + f);
  };

  /* ── вход и запуск ───────────────────────────────────────────────────────── */
  var started = false;
  D.start = function () {
    document.getElementById('tray-host').textContent = D.host;
    buildDesktop();
    if (!started) {
      started = true;
      setInterval(tick, 10000); tick();
      setInterval(function () { D.get('session').then(function (s) { if (!s.auth) D.showLogin('Сеанс завершён. Войдите снова.'); document.getElementById('led').style.background = '#7f7'; }).catch(function () { document.getElementById('led').style.background = '#f77'; }); }, 30000);
    }
    if (D.keepalive) D.keepalive();
    var first = D.mobile() ? null : D.open('mycomp');
    if (first && D.apps.mycomp) first.el.style.left = '90px';
  };
  D.logout = function () { D.post('logout').catch(function () { }).then(function () { D.user = ''; D.showLogin(''); }); };
  D.boot = function () {
    document.getElementById('start').addEventListener('click', toggleStart);
    document.getElementById('startmenu').addEventListener('click', function (e) { e.stopPropagation(); });
    document.getElementById('lo').addEventListener('click', function () { D.closeStart(); D.logout(); });
    document.getElementById('pw').addEventListener('click', function () { D.closeStart(); D.open('settings', { tab: 'power' }); });
    document.addEventListener('click', function () { if (startOn) D.closeStart(); });
    document.getElementById('clock').addEventListener('click', function () { D.open('mycomp'); });
    window.addEventListener('resize', function () { D.wins.forEach(function (w) { if (w.onResize) w.onResize(); }); });
    document.addEventListener('contextmenu', function (e) { if (!e.target.closest('input,textarea,.log,pre.out,.dlg-m')) e.preventDefault(); });
    D.get('session', { open: 1 }).then(function (s) {
      D.idle = s.idle; D.setTheme(localTheme() || s.theme || 'nui'); D.version = s.version;
      if (s.auth) { D.csrf = s.csrf; D.user = s.user; D.host = s.hostname; D.start(); } else D.showLogin('', s.setup);
    }).catch(function (e) { D.showLogin(e.message); });
  };
  window.addEventListener('DOMContentLoaded', function () { setTimeout(D.boot, 0); });
})();
