/* Журналы: системный журнал, журналы служб, файлы /var/log, действия панели, входы. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  function colorize(pre, text) {
    D.clear(pre); var frag = document.createDocumentFragment();
    text.split('\n').forEach(function (l) {
      var c = /\b(error|fail(ed|ure)?|fatal|crit(ical)?|denied|refused|panic|ошибк)/i.test(l) ? 'e' : /\b(warn(ing)?|timeout|deprecated)/i.test(l) ? 'w' : '';
      frag.appendChild(h('div', { cls: c, text: l || ' ' }));
    });
    pre.appendChild(frag);
  }
  D.app({ id: 'logs', title: 'Просмотр событий', icon: 'list', w: 1000, h: 600, desk: true, menu: 'left', desc: 'Журналы системы и служб', open: function (win, a) {
    var src = a.unit ? { t: 'unit', v: a.unit } : { t: 'sys' }, follow = true, filesList = [], pre = h('div', { cls: 'log' });
    var prio = h('select', null, [['', 'Любая важность'], ['err', 'Ошибки и хуже'], ['warning', 'Предупреждения и хуже'], ['notice', 'Заметные и выше'], ['info', 'Всё, кроме отладки']].map(function (x) { return h('option', { value: x[0], text: x[1] }); }));
    var lines = h('select', null, ['200', '500', '1000', '3000'].map(function (x) { return h('option', { value: x, text: 'Строк: ' + x }); }));
    var grep = h('input', { type: 'search', placeholder: 'Содержит текст', on: { keydown: function (e) { if (e.key === 'Enter') load(); } } });
    var since = h('select', null, [['', 'За всё время'], ['-1 hour', 'За час'], ['today', 'За сегодня'], ['-1 day', 'За сутки'], ['-7 days', 'За неделю']].map(function (x) { return h('option', { value: x[0], text: x[1] }); }));
    var unitIn = h('input', { type: 'text', placeholder: 'служба, например nginx.service', value: src.t === 'unit' ? src.v : '', style: { width: '190px' }, on: { keydown: function (e) { if (e.key === 'Enter') { src = unitIn.value.trim() ? { t: 'unit', v: unitIn.value.trim() } : { t: 'sys' }; mark(); load(); } } } });
    var side = h('div', { cls: 'side' });
    function item(title, icon, s) { var x = h('a', { on: { click: function () { src = s; mark(); load(); } } }, D.ico(icon), title); x._s = s; return x; }
    var main = [item('Системный журнал', 'list', { t: 'sys' }), item('Ошибки с загрузки', 'error', { t: 'sys', boot: 1, prio: 'err' }), item('SSH', 'key', { t: 'unit', v: 'ssh.service' }), item('nginx', 'nginx', { t: 'unit', v: 'nginx.service' }), item('Действия в панели', 'task', { t: 'audit' }), item('Входы в систему', 'users', { t: 'logins' })];
    function mark() { [].forEach.call(side.querySelectorAll('a'), function (x) { x.style.background = x._s && JSON.stringify(x._s) === JSON.stringify(src) ? 'rgba(255,255,255,.35)' : ''; }); }
    side.appendChild(h('h4', { text: 'Журналы' })); main.forEach(function (m) { side.appendChild(m); });
    var fl = h('div'); side.appendChild(h('h4', { text: 'Файлы /var/log' })); side.appendChild(fl);
    D.get('logs/files').then(function (d) { d.files.slice(0, 40).forEach(function (f) { if (!f.gz) fl.appendChild(item(f.name, 'text', { t: 'file', v: f.path })); }); mark(); }).catch(function () { });
    win.body.appendChild(D.toolbar(D.btn('Обновить', function () { load(); }, { icon: 'refresh' }), prio, since, lines, grep, unitIn, D.sp(), h('label', { cls: 'chk' }, h('input', { type: 'checkbox', checked: true, on: { change: function (e) { follow = e.target.checked; } } }), 'Следить'),
      D.btn('Копировать', function () { if (navigator.clipboard) navigator.clipboard.writeText(pre.textContent); D.toast('Скопировано'); }, { icon: 'copy' })));
    win.body.appendChild(h('div', { cls: 'split' }, side, pre));
    [prio, since, lines].forEach(function (s) { s.addEventListener('change', function () { load(); }); });
    var busy = false;
    function load() {
      if (busy) return; busy = true;
      var p;
      if (src.t === 'audit') p = D.get('logs/audit').then(function (d) { return d.items.map(function (i) { return i.t + '  ' + i.user + '@' + i.ip + '  ' + i.action + '  ' + (i.detail || ''); }).join('\n'); });
      else if (src.t === 'logins') p = D.get('logs/logins').then(function (d) { return 'ПОСЛЕДНИЕ ВХОДЫ\n' + d.last + (d.failed ? '\nНЕУДАЧНЫЕ ПОПЫТКИ\n' + d.failed : ''); });
      else if (src.t === 'file') p = D.get('logs/tail', { path: src.v, lines: lines.value, grep: grep.value }).then(function (d) { return d.text; });
      else p = D.get('logs/journal', { lines: lines.value, unit: src.t === 'unit' ? src.v : '', priority: prio.value || src.prio || '', since: since.value, grep: grep.value, boot: src.boot ? 1 : '' }).then(function (d) { return d.text; });
      p.then(function (text) {
        var near = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 80;
        colorize(pre, text || 'Записей нет.'); if (follow && (near || !pre._seen)) pre.scrollTop = pre.scrollHeight; pre._seen = true;
        win.setTitle('Просмотр событий: ' + (src.t === 'unit' ? src.v : src.t === 'file' ? src.v : { sys: 'система', audit: 'действия в панели', logins: 'входы' }[src.t] || ''));
        win.status(['Строк: ' + text.split('\n').length, 'Красным выделены ошибки, жёлтым предупреждения']);
      }).catch(function (e) { D.clear(pre); pre.appendChild(h('div', { cls: 'e', text: e.message })); }).then(function () { busy = false; });
    }
    win.onArgs = function (x) { if (x.unit) { src = { t: 'unit', v: x.unit }; unitIn.value = x.unit; mark(); load(); } };
    mark(); win.every(5000, function () { if (follow && src.t !== 'audit') load(); }, false); load();
  } });
})();
