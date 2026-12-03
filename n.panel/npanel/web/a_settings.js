/* Панель управления: внешний вид, безопасность, учётные записи панели, журнал действий, питание сервера. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'settings', title: 'Панель управления', icon: 'gear', w: 760, h: 580, single: true, desk: true, menu: 'right', desc: 'Настройки панели', open: function (win, a) {
    var cfg = null, accounts = [];
    var tabs = D.tabs([
      { id: 'look', title: 'Оформление', render: function (pane) {
        var box = h('div', { cls: 'pad' }); pane.appendChild(box);
        var themes = [['xp', 'Голубая (стиль XP)', 'Синие окна, зелёная кнопка «пуск», светлый рабочий стол.'], ['classic', 'Классическая (стиль 98/ME)', 'Серые объёмные окна и бирюзовый рабочий стол.']];
        box.appendChild(D.group('Тема', themes.map(function (t) {
          return h('label', { cls: 'chk', style: { margin: '8px 0', alignItems: 'flex-start' } }, h('input', { type: 'radio', name: 'theme', checked: D.theme === t[0], on: { change: function () { D.setTheme(t[0]); D.post('panel/settings', { theme: t[0] }).catch(D.fail); } } }), h('span', null, h('b', { text: t[1] }), h('div', { cls: 'dim tiny', text: t[2] })));
        })));
      } },
      { id: 'sec', title: 'Безопасность', render: function (pane) {
        var box = h('div', { cls: 'pad' }); pane.appendChild(box);
        D.get('panel/settings').then(function (d) {
          cfg = d.config; accounts = d.accounts;
          var hours = h('input', { type: 'number', value: cfg.session_hours, min: 0.25, max: 168, step: 0.25, style: { width: '90px' } }), hosts = h('input', { type: 'text', value: cfg.allowed_hosts.join(', '), style: { flex: 1 }, placeholder: 'panel.example.com' }), up = h('input', { type: 'number', value: cfg.max_upload_mb, min: 1, max: 10240, style: { width: '90px' } });
          box.appendChild(D.group('Сеанс и доступ', [h('div', { cls: 'row' }, h('label', { text: 'Сеанс, часов без активности' }), hours), h('div', { cls: 'row' }, h('label', { text: 'Разрешённые имена сервера' }), hosts), h('div', { cls: 'dim tiny', text: 'Домены, по которым открывается панель через nginx. Адреса localhost и числовые IP разрешены всегда.' }),
            h('div', { cls: 'row' }, h('label', { text: 'Лимит загрузки, МБ' }), up), h('div', { cls: 'row' }, D.btn('Сохранить', function () { D.post('panel/settings', { session_hours: hours.value, allowed_hosts: hosts.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean), max_upload_mb: up.value }).then(function () { D.toast('Сохранено'); }).catch(D.fail); }, { primary: true, icon: 'save' }))]));
          box.appendChild(D.group('Мой пароль', h('div', { cls: 'row' }, D.btn('Сменить пароль…', function () {
            D.form({ title: 'Смена пароля', icon: 'key', ok: 'Сменить', fields: [{ key: 'old', type: 'password', label: 'Текущий пароль' }, { key: 'n1', type: 'password', label: 'Новый пароль', hint: 'не менее 10 знаков' }, { key: 'n2', type: 'password', label: 'Повторите' }], validate: function (v) { return v.n1 !== v.n2 ? 'Пароли не совпадают.' : true; } }).then(function (v) { if (v) D.post('panel/password', { old: v.old, new: v.n1 }).then(function () { D.toast('Пароль изменён'); }).catch(D.fail); });
          }, { icon: 'key' }))));
          var list = h('div');
          function drawAcc() {
            D.clear(list); accounts.forEach(function (n) { list.appendChild(h('div', { cls: 'row' }, D.ico('user', ''), h('span', { text: n + (n === D.user ? ' (вы)' : ''), style: { flex: 1 } }), n === D.user ? null : D.btn('Удалить', function () { D.confirm('Удалить учётную запись панели «' + n + '»?', { danger: true }).then(function (ok) { if (ok) D.post('panel/account_delete', { name: n }).then(function () { accounts = accounts.filter(function (x) { return x !== n; }); drawAcc(); }).catch(D.fail); }); }, { danger: true, icon: 'del' }))); });
            list.querySelectorAll('svg').forEach(function (s) { s.style.cssText = 'width:20px;height:20px'; });
          }
          drawAcc();
          box.appendChild(D.group('Учётные записи панели', [list, h('div', { cls: 'row' }, D.btn('Добавить', function () {
            D.form({ title: 'Новая учётная запись панели', icon: 'user', ok: 'Создать', fields: [{ key: 'name', label: 'Имя' }, { key: 'password', type: 'password', label: 'Пароль', hint: 'не менее 10 знаков, с цифрой или буквами разного регистра' }] }).then(function (v) { if (v) D.post('panel/account_add', v).then(function () { accounts.push(v.name); accounts.sort(); drawAcc(); D.toast('Учётная запись создана'); }).catch(D.fail); });
          }, { icon: 'plus' })), h('div', { cls: 'dim tiny', text: 'Учётные записи панели не связаны с пользователями сервера. Любая из них даёт полный доступ администратора.' })]));
        }).catch(D.fail);
      } },
      { id: 'audit', title: 'Журнал действий', render: function (pane, t) {
        var tbl = D.table({ rowKey: function (r, i) { return i; }, empty: 'Записей нет', cols: [{ key: 't', title: 'Время' }, { key: 'user', title: 'Кто' }, { key: 'ip', title: 'Откуда' }, { key: 'action', title: 'Действие' }, { key: 'detail', title: 'Подробности', wrap: true }] });
        pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }))); pane.appendChild(tbl);
        t.refresh = function () { D.get('panel/audit').then(function (d) { tbl.set(d.items, false); }).catch(D.fail); }; t.refresh();
      } },
      { id: 'power', title: 'Питание сервера', render: function (pane) {
        var box = h('div', { cls: 'pad' }); pane.appendChild(box);
        function power(act, title) {
          D.prompt({ title: title, icon: 'warn', label: 'Это действие прервёт работу всех служб и сайтов. Для подтверждения введите слово: ' + act, ok: 'Выполнить', validate: function (v) { return v === act || 'Слово введено неверно.'; } }).then(function (v) { if (v === act) D.post('panel/power', { action: act, confirm: act }).then(function () { D.alert('Команда отправлена. Панель станет недоступна.', title); }).catch(D.fail); });
        }
        box.appendChild(D.group('Питание', [h('p', { text: 'Перезагрузка занимает обычно около минуты; панель после неё запустится сама.' }), h('div', { cls: 'row' }, D.btn('Перезагрузить сервер', function () { power('reboot', 'Перезагрузка'); }, { icon: 'refresh', danger: true }), D.btn('Выключить сервер', function () { power('poweroff', 'Выключение'); }, { icon: 'power', danger: true })),
          h('p', { cls: 'dim tiny', text: 'После выключения включить сервер можно только через панель хостинга.' })]));
      } },
      { id: 'about', title: 'О программе', render: function (pane) {
        pane.appendChild(h('div', { cls: 'pad' }, h('div', { style: { display: 'flex', gap: '14px', alignItems: 'center' } }, D.ico('logo', ''), h('div', null, h('h2', { text: 'n.panel', style: { margin: 0 } }), h('div', { text: 'Веб-панель управления сервером, версия ' + D.version }), h('div', { cls: 'dim', text: 'Входит в набор n.suite. Работает на стандартной библиотеке Python без внешних зависимостей.' }))),
          D.group('Подключение', D.kv([['Сервер', D.host], ['Вы вошли как', D.user], ['Адрес', location.host]]))));
        pane.firstChild.firstChild.firstChild.style.cssText = 'width:56px;height:56px';
      } }], { start: a.tab });
    win.body.appendChild(tabs);
    win.onArgs = function (x) { if (x.tab) tabs.select(x.tab); };
  } });
})();
