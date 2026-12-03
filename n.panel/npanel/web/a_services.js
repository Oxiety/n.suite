/* Службы systemd: список, запуск и остановка, автозапуск, подробности, журнал, перезагрузка конфигурации. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  var ACT = { active: ['ok', 'Работает'], inactive: ['', 'Остановлена'], failed: ['bad', 'Сбой'], activating: ['warn', 'Запускается'], deactivating: ['warn', 'Останавливается'], reloading: ['warn', 'Перезагружается'] };
  var EN = { enabled: 'Включён', 'enabled-runtime': 'Включён (до перезагрузки)', disabled: 'Выключен', static: 'Служебная', masked: 'Заблокирована', indirect: 'Косвенно', generated: 'Создана системой', alias: 'Псевдоним', transient: 'Временная' };
  D.app({ id: 'services', title: 'Службы', icon: 'gear', w: 960, h: 600, single: true, desk: true, menu: 'left', desc: 'Запуск и остановка служб', open: function (win) {
    var kind = 'service', q = '', onlyBad = false, onlyRun = false, btns = {};
    var tbl = D.table({ rowKey: function (r) { return r.unit; }, sort: 'unit', empty: 'Ничего не найдено', onSelect: upd, onOpen: function () { info(); },
      filter: function (r) { return (!q || (r.unit + ' ' + r.desc).toLowerCase().indexOf(q) >= 0) && (!onlyBad || r.active === 'failed') && (!onlyRun || r.active === 'active'); },
      onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Подробности', fn: info }, { sep: 1 }, { text: 'Запустить', fn: function () { act('start'); } }, { text: 'Остановить', fn: function () { act('stop'); } }, { text: 'Перезапустить', fn: function () { act('restart'); } }, { sep: 1 }, { text: 'Включить автозапуск', fn: function () { act('enable'); } }, { text: 'Выключить автозапуск', fn: function () { act('disable'); } }, { sep: 1 }, { text: 'Журнал службы', fn: logs }]); },
      cols: [{ key: 'unit', title: 'Служба', render: function (r) { return r.unit.replace(/\.(service|socket|timer|target)$/, ''); } }, { key: 'active', title: 'Состояние', render: function (r) { var a = ACT[r.active] || ['', r.active]; return h('span', null, h('span', { cls: 'dot ' + a[0] }), a[1] + (r.sub && r.sub !== r.active && r.active !== 'inactive' ? ' (' + r.sub + ')' : '')); } },
        { key: 'enabled', title: 'Автозапуск', render: function (r) { return EN[r.enabled] || r.enabled; } }, { key: 'desc', title: 'Описание' }] });
    function B(id, text, fn, icon, o) { btns[id] = D.btn(text, fn, Object.assign({ icon: icon, disabled: true }, o || {})); return btns[id]; }
    function cur() { var s = tbl.sel(); return s.length ? s[0] : null; }
    function upd() { var on = !!cur(); for (var k in btns) btns[k].disabled = !on; }
    function act(a, confirm) {
      var r = cur(); if (!r) return;
      var go = function (extra) { D.post('services/action', Object.assign({ unit: r.unit, action: a }, extra || {})).then(function () { D.toast(r.unit + ': ' + a + ' выполнено'); setTimeout(load, 500); }).catch(function (e) {
        if (e.status === 409) D.confirm(e.message, { danger: true, ok: 'Всё равно выполнить' }).then(function (ok) { if (ok) go({ confirm: true }); }); else D.fail(e); }); };
      if (a === 'stop' || a === 'restart' || a === 'disable') D.confirm({ stop: 'Остановить', restart: 'Перезапустить', disable: 'Выключить автозапуск у' }[a] + ' службы «' + r.unit + '»?', { ok: 'Да' }).then(function (ok) { if (ok) go(); }); else go();
    }
    function logs() { var r = cur(); if (r) D.open('logs', { unit: r.unit }); }
    function info() {
      var r = cur(); if (!r) return;
      D.get('services/show', { unit: r.unit }).then(function (d) {
        var i = d.info, pre = h('pre', { cls: 'out', style: { maxHeight: '240px', width: '100%' }, text: d.status || '(нет вывода)' }), file = h('pre', { cls: 'out', style: { maxHeight: '240px', width: '100%' }, text: d.file || '(файл службы не найден)' });
        D.dialog({ title: r.unit, icon: 'gear', width: 720, body: h('div', { style: { width: '100%' } }, D.kv([['Описание', i.Description], ['Состояние', i.ActiveState + ' (' + i.SubState + ')'], ['Автозапуск', EN[i.UnitFileState] || i.UnitFileState], ['Главный процесс', i.MainPID && i.MainPID !== '0' ? i.MainPID : ''], ['Память', i.MemoryCurrent && /^\d+$/.test(i.MemoryCurrent) ? D.bytes(+i.MemoryCurrent) : ''], ['Запущена', i.ActiveEnterTimestamp], ['Перезапусков', i.NRestarts], ['Пользователь', i.User], ['Файл', i.FragmentPath], ['Команда', i.ExecStart && i.ExecStart.replace(/^\{ path=/, '').split(' ; ')[0]]].filter(function (x) { return x[1]; })),
          h('h4', { text: 'Состояние', style: { margin: '10px 0 4px' } }), pre, h('h4', { text: 'Файл службы', style: { margin: '10px 0 4px' } }), file), buttons: [{ text: 'Журнал', value: 'log' }, { text: 'Закрыть', value: null, primary: true }] }).then(function (v) { if (v === 'log') logs(); });
      }).catch(D.fail);
    }
    var search = h('input', { type: 'search', placeholder: 'Поиск', on: { input: function (e) { q = e.target.value.toLowerCase(); tbl.refilter(); stat(); } } });
    var tabsRow = h('div', { cls: 'tabs' }, [['service', 'Службы'], ['socket', 'Сокеты'], ['timer', 'Таймеры (units)'], ['target', 'Цели']].map(function (t) { var d = h('div', { cls: 'tab' + (t[0] === kind ? ' on' : ''), text: t[1], on: { click: function () { kind = t[0]; [].forEach.call(tabsRow.children, function (c) { c.classList.remove('on'); }); d.classList.add('on'); load(); } } }); return d; }));
    win.body.appendChild(tabsRow);
    win.body.appendChild(D.toolbar(B('start', 'Запустить', function () { act('start'); }, 'play'), B('stop', 'Остановить', function () { act('stop'); }, 'stop', { danger: true }), B('restart', 'Перезапустить', function () { act('restart'); }, 'refresh'), B('reload', 'Применить настройки', function () { act('reload'); }, 'refresh'), D.sep(),
      B('en', 'В автозапуск', function () { act('enable'); }, 'plus'), B('dis', 'Убрать из автозапуска', function () { act('disable'); }, 'del'), D.sep(), B('info', 'Подробности', info, 'info'), B('log', 'Журнал', logs, 'list'), D.sp(),
      h('label', { cls: 'chk' }, h('input', { type: 'checkbox', on: { change: function (e) { onlyBad = e.target.checked; tbl.refilter(); stat(); } } }), 'Только сбойные'), h('label', { cls: 'chk' }, h('input', { type: 'checkbox', on: { change: function (e) { onlyRun = e.target.checked; tbl.refilter(); stat(); } } }), 'Только работающие'), search,
      D.btn('', function () { D.post('services/daemon_reload').then(function () { D.toast('Конфигурация systemd перечитана'); load(); }).catch(D.fail); }, { icon: 'save', title: 'Перечитать файлы служб (systemctl daemon-reload)' })));
    win.body.appendChild(tbl);
    var failed = 0;
    function stat() { var v = tbl.view(); win.status(['Показано: ' + v.length + ' из ' + tbl.rowsAll().length, failed ? 'Сбойных: ' + failed : 'Сбойных нет', 'Двойное нажатие или правая кнопка: подробности и действия']); }
    function load() { D.get('services/list', { type: kind }).then(function (d) { failed = d.failed; tbl.set(d.units); upd(); stat(); }).catch(D.fail); }
    win.every(8000, load);
  } });
})();
