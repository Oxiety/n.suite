/* Мой компьютер: сводка по серверу, память, диски, нагрузка, кто вошёл. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'mycomp', fit: true, title: 'Мой компьютер', icon: 'computer', w: 820, h: 560, single: true, desk: true, menu: 'left', desc: 'Состояние сервера', open: function (win) {
    var content = h('div', { cls: 'content plain pad' });
    var cpuG = D.graph({ points: 90 }), netG = D.graph({ points: 90 });
    var boxSys = h('div'), boxMem = h('div'), boxDisk = h('div'), boxOn = h('div'), last = null;
    var grid = h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(300px,1fr))', gap: '0 14px', alignItems: 'start' } },
      D.group('Система', boxSys), D.group('Память', boxMem),
      D.group('Загрузка процессора', [cpuG, h('div', { cls: 'tiny dim', id: 'cpuinfo', style: { marginTop: '4px' } })]),
      D.group('Сеть (получено / отправлено за секунду)', [netG, h('div', { cls: 'tiny dim', style: { marginTop: '4px' }, text: 'Зелёная линия: получено, жёлтая: отправлено' })]),
      D.group('Диски и разделы', boxDisk), D.group('Кто сейчас вошёл', boxOn));
    content.appendChild(grid);
    win.body.appendChild(D.toolbar(D.btn('Обновить', function () { load(); }, { icon: 'refresh' }), D.sep(),
      D.btn('Проводник', function () { D.open('files'); }, { icon: 'folder' }), D.btn('Диспетчер задач', function () { D.open('tasks'); }, { icon: 'task' }),
      D.btn('Службы', function () { D.open('services'); }, { icon: 'gear' }), D.btn('Командная строка', function () { D.open('term'); }, { icon: 'terminal' })));
    win.body.appendChild(content);
    function draw() {
      if (!last) return;
      cpuG.draw([{ data: last.hist.cpu, color: '#4f4' }], 100, function (m) { return Math.round(m) + '%'; });
      netG.draw([{ data: last.hist.rx, color: '#4f4' }, { data: last.hist.tx, color: '#fd4' }], 0, function (m) { return D.bytes(m) + '/с'; });
    }
    win.onResize = draw;
    function load() {
      D.get('sys/overview').then(function (o) {
        last = o;
        win.setTitle('Мой компьютер: ' + o.hostname);
        D.clear(boxSys).appendChild(D.kv([['Имя сервера', o.hostname], ['Система', o.os], ['Ядро', o.kernel + ' (' + o.arch + ')'], ['Процессор', o.cpu_model + ', ядер: ' + o.cores],
          ['Работает', D.dur(o.uptime)], ['Включён', D.dt(o.boot)], ['Нагрузка (1/5/15 мин)', o.load.map(function (x) { return x.toFixed(2); }).join('  ')]]));
        var m = o.mem; D.clear(boxMem);
        boxMem.appendChild(h('div', { text: 'Оперативная память: занято ' + D.bytes(m.used) + ' из ' + D.bytes(m.total) }));
        boxMem.appendChild(D.bar(m.total ? 100 * m.used / m.total : 0));
        boxMem.appendChild(h('div', { cls: 'tiny dim', text: 'Доступно: ' + D.bytes(m.available) + '; кэш: ' + D.bytes(m.cached), style: { margin: '3px 0 8px' } }));
        boxMem.appendChild(h('div', { text: m.swap_total ? 'Файл подкачки: занято ' + D.bytes(m.swap_used) + ' из ' + D.bytes(m.swap_total) : 'Файл подкачки не настроен' }));
        if (m.swap_total) boxMem.appendChild(D.bar(100 * m.swap_used / m.swap_total));
        D.clear(boxDisk);
        o.disks.forEach(function (d) {
          var pct = d.total ? 100 * d.used / d.total : 0;
          boxDisk.appendChild(h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', margin: '6px 0', cursor: 'pointer' }, title: 'Открыть в проводнике', on: { click: function () { D.open('files', { path: d.mount }); } } },
            D.ico('disk', ''), h('div', { style: { flex: 1, minWidth: 0 } }, h('div', { text: d.mount + '  (' + d.device + ', ' + d.fs + ')', style: { overflow: 'hidden', textOverflow: 'ellipsis' } }),
              D.bar(pct, D.bytes(d.free) + ' свободно из ' + D.bytes(d.total)))));
          boxDisk.lastChild.firstChild.style.cssText = 'width:30px;height:30px;flex:none';
        });
        D.clear(boxOn);
        if (!o.users_online.length) boxOn.appendChild(h('div', { cls: 'dim', text: 'Никого, кроме панели.' }));
        o.users_online.forEach(function (u) { boxOn.appendChild(h('div', { text: u.user + ' (' + u.tty + ')' + (u.from ? ' с ' + u.from : '') + ', с ' + u.since })); });
        document.getElementById('cpuinfo').textContent = 'Сейчас: ' + Math.round(o.cpu_now) + '%';
        draw();
        win.status([o.os, 'Работает ' + D.dur(o.uptime), 'Процессор ' + Math.round(o.cpu_now) + '%', 'Память ' + Math.round(100 * o.mem.used / (o.mem.total || 1)) + '%']);
      }).catch(D.fail);
    }
    win.every(3000, load);
  } });
})();
