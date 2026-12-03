/* Диспетчер задач: процессы, производительность, пользователи в сети. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'tasks', title: 'Диспетчер задач', icon: 'task', w: 880, h: 560, single: true, desk: true, menu: 'left', desc: 'Процессы и нагрузка', open: function (win) {
    var procs = [], q = '', killBtn, termBtn, stopBtn, contBtn;
    var cpuG = D.graph({ height: 130 }), memG = D.graph({ height: 130 }), netG = D.graph({ height: 130 }), perf = h('div'), last = null;
    var tbl = D.table({ rowKey: function (r) { return r.pid; }, multi: false, sort: 'cpu', desc: true, empty: 'Процессов не найдено',
      filter: function (r) { return !q || (r.name + ' ' + r.cmd + ' ' + r.user + ' ' + r.pid).toLowerCase().indexOf(q) >= 0; },
      onSelect: function (s) { [killBtn, termBtn, stopBtn, contBtn].forEach(function (b) { b.disabled = !s.length; }); },
      onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Завершить (TERM)', fn: function () { sig(r, 'TERM'); } }, { text: 'Принудительно (KILL)', fn: function () { sig(r, 'KILL'); } }, { sep: 1 }, { text: 'Приостановить', fn: function () { sig(r, 'STOP'); } }, { text: 'Продолжить', fn: function () { sig(r, 'CONT'); } }, { sep: 1 }, { text: 'Скопировать команду', fn: function () { if (navigator.clipboard) navigator.clipboard.writeText(r.cmd); } }]); },
      cols: [{ key: 'name', title: 'Имя', render: function (r) { return r.name; } }, { key: 'pid', title: 'PID', align: 'r' }, { key: 'user', title: 'Пользователь' },
        { key: 'cpu', title: 'ЦП %', align: 'r', render: function (r) { return r.cpu.toFixed(1).replace('.', ','); } }, { key: 'rss', title: 'Память', align: 'r', render: function (r) { return D.bytes(r.rss); } },
        { key: 'mem', title: 'Пам. %', align: 'r', render: function (r) { return r.mem.toFixed(1).replace('.', ','); } }, { key: 'threads', title: 'Потоки', align: 'r' },
        { key: 'state', title: 'Сост.', tip: function () { return 'R работает, S спит, D ждёт диск, T остановлен, Z зомби'; } }, { key: 'age', title: 'Живёт', align: 'r', render: function (r) { return D.dur(r.age); } },
        { key: 'cmd', title: 'Команда', render: function (r) { return r.cmd; } }] });
    function sig(r, s) {
      var act = s === 'KILL' ? 'принудительно завершить' : s === 'TERM' ? 'завершить' : s === 'STOP' ? 'приостановить' : 'продолжить';
      D.confirm('Вы хотите ' + act + ' процесс «' + r.name + '» (PID ' + r.pid + ', ' + r.user + ')?', { danger: s === 'KILL' || s === 'TERM', ok: 'Да' }).then(function (ok) {
        if (ok) D.post('sys/kill', { pid: r.pid, signal: s }).then(function () { D.toast('Сигнал ' + s + ' отправлен'); setTimeout(load, 400); }).catch(D.fail);
      });
    }
    function selOne(f) { var s = tbl.sel(); if (s.length) f(s[0]); }
    killBtn = D.btn('Завершить', function () { selOne(function (r) { sig(r, 'TERM'); }); }, { icon: 'del', disabled: true });
    termBtn = D.btn('Принудительно', function () { selOne(function (r) { sig(r, 'KILL'); }); }, { icon: 'stop', disabled: true, danger: true });
    stopBtn = D.btn('Пауза', function () { selOne(function (r) { sig(r, 'STOP'); }); }, { icon: 'pause', disabled: true });
    contBtn = D.btn('Продолжить', function () { selOne(function (r) { sig(r, 'CONT'); }); }, { icon: 'play', disabled: true });
    var search = h('input', { type: 'search', placeholder: 'Поиск по имени, команде, пользователю', on: { input: function (e) { q = e.target.value.toLowerCase(); tbl.refilter(); } } });
    var tabs = D.tabs([
      { id: 'p', title: 'Процессы', render: function (pane) { pane.appendChild(D.toolbar(killBtn, termBtn, stopBtn, contBtn, D.sp(), search)); pane.appendChild(tbl); } },
      { id: 'f', title: 'Быстродействие', render: function (pane) {
        pane.appendChild(h('div', { cls: 'content plain pad' }, D.group('Процессор', cpuG), D.group('Память', memG), D.group('Сеть', [netG, h('div', { cls: 'tiny dim', text: 'Зелёная: получено, жёлтая: отправлено', style: { marginTop: '4px' } })]), perf));
      }, refresh: drawPerf }
    ]);
    win.body.appendChild(tabs);
    function drawPerf() {
      if (!last) return;
      cpuG.draw([{ data: last.hist.cpu }], 100, function (m) { return Math.round(m) + '%'; });
      memG.draw([{ data: last.hist.mem, color: '#6cf' }], 100, function (m) { return Math.round(m) + '%'; });
      netG.draw([{ data: last.hist.rx }, { data: last.hist.tx, color: '#fd4' }], 0, function (m) { return D.bytes(m) + '/с'; });
    }
    win.onResize = drawPerf;
    function load() {
      D.get('sys/processes').then(function (d) {
        procs = d.processes; tbl.set(procs);
        var m = d.mem;
        win.status(['Процессов: ' + d.count, 'ЦП: ' + Math.round(d.cpu_now) + '%', 'Память: ' + Math.round(100 * m.used / (m.total || 1)) + '% (' + D.bytes(m.used) + ' из ' + D.bytes(m.total) + ')', 'Нагрузка: ' + d.load.map(function (x) { return x.toFixed(2); }).join(' ')]);
      }).catch(D.fail);
      D.get('sys/overview').then(function (o) {
        last = o; drawPerf(); D.clear(perf);
        perf.appendChild(D.group('Итого', D.kv([['Процессов', ''], ['Время работы', D.dur(o.uptime)], ['Нагрузка', o.load.map(function (x) { return x.toFixed(2); }).join(' / ')], ['Ядер процессора', o.cores]])));
        perf.firstChild.querySelector('dd').textContent = String(tbl.rowsAll().length);
      }).catch(function () { });
    }
    win.every(3000, load);
  } });
})();
