/* Программы и обновления (apt) и сайты nginx. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'soft', title: 'Программы и обновления', icon: 'package', w: 940, h: 600, single: true, desk: true, menu: 'left', desc: 'Обновления, установка, nginx', open: function (win, a) {
    function job(action, pk, title, done) { return D.post('soft/apt', { action: action, packages: pk || [] }).then(function (r) { D.openJob(r.id, title, done); }).catch(D.fail); }
    var tabs = D.tabs([
      { id: 'up', title: 'Обновления', render: function (pane, t) {
        var info = h('span'), tbl = D.table({ multi: true, checkbox: true, sort: 'name', rowKey: function (r) { return r.name; }, empty: 'Все пакеты актуальны', cols: [{ key: 'name', title: 'Пакет' }, { key: 'old', title: 'Сейчас' }, { key: 'new', title: 'Станет' }, { key: 'repo', title: 'Источник', render: function (r) { return r.security ? h('span', { cls: 'badge bad', text: 'безопасность' }) : r.repo; } }] });
        var upBtn = D.btn('Обновить выбранные', function () { var s = tbl.sel(); if (s.length) D.confirm('Обновить пакеты: ' + s.length + '?', {}).then(function (ok) { if (ok) job('install', s.map(function (x) { return x.name; }), 'Обновление пакетов', function () { t.refresh(); }); }); }, { icon: 'upload', disabled: true });
        tbl.addEventListener('click', function () { setTimeout(function () { upBtn.disabled = !tbl.sel().length; }, 0); });
        pane.appendChild(D.toolbar(D.btn('Проверить обновления', function () { job('update', [], 'Обновление списков пакетов', function () { t.refresh(); }); }, { icon: 'refresh' }), D.btn('Обновить всё', function () { D.confirm('Установить все доступные обновления? Службы могут ненадолго перезапуститься.', { ok: 'Обновить всё' }).then(function (ok) { if (ok) job('upgrade', [], 'Обновление системы', function () { t.refresh(); }); }); }, { icon: 'download', primary: true }), upBtn,
          D.btn('Убрать лишнее', function () { job('autoremove', [], 'Удаление ненужных пакетов', function () { t.refresh(); }); }, { icon: 'trash' }), D.sp(), info));
        pane.appendChild(tbl);
        t.refresh = function () { info.textContent = 'Проверяю…'; D.get('soft/upgradable').then(function (d) { tbl.set(d.packages); info.textContent = ''; info.appendChild(document.createTextNode('Обновлений: ' + d.packages.length + (d.security ? ', из них безопасности: ' + d.security : '')));
          if (d.reboot_required) info.appendChild(h('span', { cls: 'badge warn', text: 'нужна перезагрузка сервера', style: { marginLeft: '8px' } })); win.status(['Список обновлений получен из локального кэша: нажмите «Проверить обновления», чтобы обновить его']); }).catch(function (e) { info.textContent = ''; D.fail(e); }); };
        t.refresh();
      } },
      { id: 'inst', title: 'Установленные', render: function (pane, t) {
        var q = h('input', { type: 'search', placeholder: 'Поиск по имени и описанию', on: { keydown: function (e) { if (e.key === 'Enter') t.refresh(); } } }), rm;
        var tbl = D.table({ sort: 'name', rowKey: function (r) { return r.name; }, empty: 'Ничего не найдено', onSelect: function (s) { rm.disabled = !s.length; }, cols: [{ key: 'name', title: 'Пакет' }, { key: 'version', title: 'Версия' }, { key: 'size', title: 'Размер', align: 'r', render: function (r) { return D.bytes(r.size); } }, { key: 'desc', title: 'Описание' }] });
        rm = D.btn('Удалить', function () { var s = tbl.sel()[0]; if (s) D.confirm('Удалить пакет «' + s.name + '»? Зависящие от него программы тоже могут быть удалены.', { danger: true, ok: 'Удалить' }).then(function (ok) { if (ok) job('remove', [s.name], 'Удаление ' + s.name, function () { t.refresh(); }); }); }, { icon: 'del', danger: true, disabled: true });
        pane.appendChild(D.toolbar(q, D.btn('Найти', function () { t.refresh(); }, { icon: 'search' }), rm)); pane.appendChild(tbl);
        t.refresh = function () { D.get('soft/installed', { q: q.value }).then(function (d) { tbl.set(d.packages); win.status(['Показано: ' + d.packages.length + ' из ' + d.total]); }).catch(D.fail); }; t.refresh();
      } },
      { id: 'new', title: 'Установка', render: function (pane, t) {
        var q = h('input', { type: 'search', placeholder: 'Что установить? Например: htop, fail2ban, redis', style: { flex: 1 }, on: { keydown: function (e) { if (e.key === 'Enter') t.refresh(); } } }), ib;
        var tbl = D.table({ sort: 'name', rowKey: function (r) { return r.name; }, empty: 'Введите название и нажмите «Найти»', onSelect: function (s) { ib.disabled = !s.length; }, cols: [{ key: 'name', title: 'Пакет' }, { key: 'desc', title: 'Описание' }] });
        ib = D.btn('Установить', function () { var s = tbl.sel()[0]; if (s) D.confirm('Установить пакет «' + s.name + '»?', { ok: 'Установить' }).then(function (ok) { if (ok) job('install', [s.name], 'Установка ' + s.name); }); }, { icon: 'download', primary: true, disabled: true });
        pane.appendChild(D.toolbar(q, D.btn('Найти', function () { t.refresh(); }, { icon: 'search' }), ib)); pane.appendChild(tbl);
        t.refresh = function () { if (!q.value.trim()) return; D.get('soft/search', { q: q.value.trim() }).then(function (d) { tbl.set(d.packages); win.status(['Найдено: ' + d.packages.length + ' (показаны первые 200)']); }).catch(D.fail); };
      } },
      { id: 'ng', title: 'Сайты nginx', render: function (pane, t) {
        var box = h('div', { style: { display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 } }); pane.appendChild(box);
        t.refresh = function () { D.get('soft/nginx').then(draw).catch(D.fail); };
        function act(body, msg) { return D.post('soft/nginx', body).then(function (r) { D.toast(r.note || msg || 'Готово'); t.refresh(); }).catch(function (e) { D.alert(e.message, 'nginx', 'error'); }); }
        function draw(d) {
          D.clear(box);
          if (!d.installed) { box.appendChild(h('div', { cls: 'pad', text: 'nginx не установлен. Его можно поставить на вкладке «Установка».' })); return; }
          var tbl = D.table({ sort: 'name', rowKey: function (r) { return r.name; }, empty: 'Сайтов нет', onOpen: function (r) { D.open('editor', { path: r.path }); },
            onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Править конфигурацию', fn: function () { D.open('editor', { path: r.path }); } }, { text: r.enabled ? 'Отключить' : 'Включить', fn: function () { act({ action: r.enabled ? 'disable' : 'enable', name: r.name }); } }]); },
            cols: [{ key: 'name', title: 'Сайт', render: function (r) { return h('span', null, D.ico('nginx'), r.name); } }, { key: 'enabled', title: 'Состояние', render: function (r) { return r.enabled ? h('span', { cls: 'badge ok', text: 'включён' }) : h('span', { cls: 'badge', text: 'отключён' }); } }, { key: 'server_names', title: 'Адреса', render: function (r) { return r.server_names.join(', '); } },
              { key: 'listen', title: 'Порты', render: function (r) { return r.listen.join(', '); } }, { key: 'ssl', title: 'HTTPS', render: function (r) { return r.ssl ? 'да' : 'нет'; } }, { key: 'root', title: 'Папка сайта' }] });
          tbl.set(d.sites);
          var tgl = D.btn('Включить / отключить', function () { var s = tbl.sel()[0]; if (s) act({ action: s.enabled ? 'disable' : 'enable', name: s.name }); }, { icon: 'play' });
          box.appendChild(D.toolbar(tgl, D.btn('Править', function () { var s = tbl.sel()[0]; if (s) D.open('editor', { path: s.path }); }, { icon: 'edit' }), D.sep(), D.btn('Проверить конфигурацию', function () { act({ action: 'test' }).then(function () { }); D.post('soft/nginx', { action: 'test' }).then(function (r) { D.alert(r.output, r.ok ? 'Конфигурация верна' : 'Ошибка в конфигурации', r.ok ? 'info' : 'error'); }).catch(D.fail); }, { icon: 'info' }),
            D.btn('Перезагрузить nginx', function () { act({ action: 'reload' }, 'nginx перезагружен'); }, { icon: 'refresh', primary: true }), D.sp(), h('span', null, h('span', { cls: 'dot ' + (d.test_ok ? 'ok' : 'bad') }), d.test_ok ? 'Конфигурация без ошибок' : 'Есть ошибки в конфигурации')));
          box.appendChild(tbl);
          win.status(['Сайтов: ' + d.sites.length, 'Включённых: ' + d.sites.filter(function (s) { return s.enabled; }).length, 'Перед применением любые изменения проверяются: при ошибке они откатываются']);
        }
        t.refresh();
      } }], { start: a.tab });
    win.body.appendChild(tabs);
    win.onArgs = function (x) { if (x.tab) tabs.select(x.tab); };
  } });
})();
