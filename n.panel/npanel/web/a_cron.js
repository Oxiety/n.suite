/* Планировщик заданий: cron пользователей, системные задания, таймеры systemd. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  var HELP = 'Формат строки: минута час день_месяца месяц день_недели команда\n*/5 * * * *   каждые 5 минут\n0 3 * * *     каждый день в 03:00\n30 2 * * 1    по понедельникам в 02:30\n@reboot       при запуске сервера\nСтрока вида ПЕРЕМЕННАЯ=значение задаёт переменную окружения (например MAILTO="" отключает письма).';
  D.app({ id: 'cron', title: 'Планировщик заданий', icon: 'clock', w: 900, h: 580, single: true, desk: true, menu: 'left', desc: 'Задания по расписанию', open: function (win) {
    D.get('cron/overview').then(function (ov) {
      var cur = ov.users[0], ta = h('textarea', { cls: 'editor', spellcheck: 'false', rows: 14, style: { flex: 1, border: '1px solid #aaa' } }), dirty = false, orig = '';
      var userSel = h('select', null, ov.users.map(function (u) { return h('option', { value: u, text: 'Пользователь: ' + u }); }));
      function load() { D.get('cron/get', { user: cur }).then(function (d) { ta.value = d.text; orig = d.text; dirty = false; win.status(['Заданий: ' + d.text.split('\n').filter(function (l) { return l.trim() && l[0] !== '#' && !/^\w+=/.test(l.trim()); }).length]); }).catch(function (e) { ta.value = ''; D.fail(e); }); }
      userSel.addEventListener('change', function () { cur = userSel.value; load(); });
      ta.addEventListener('input', function () { dirty = ta.value !== orig; });
      var tabs = D.tabs([
        { id: 'my', title: 'Задания пользователя', render: function (pane) {
          pane.appendChild(D.toolbar(userSel, D.btn('Сохранить', function () { D.post('cron/save', { user: cur, text: ta.value }).then(function () { orig = ta.value; dirty = false; D.toast('Расписание сохранено'); }).catch(D.fail); }, { icon: 'save', primary: true }), D.btn('Перечитать', load, { icon: 'refresh' }),
            D.btn('Добавить задание…', function () {
              D.form({ title: 'Новое задание', icon: 'clock', ok: 'Добавить', fields: [{ key: 'when', type: 'select', label: 'Когда', value: '0 3 * * *', options: [['*/5 * * * *', 'Каждые 5 минут'], ['0 * * * *', 'Каждый час'], ['0 3 * * *', 'Каждый день в 03:00'], ['30 2 * * 1', 'По понедельникам в 02:30'], ['0 4 1 * *', 'Первого числа в 04:00'], ['@reboot', 'При запуске сервера']] }, { key: 'cmd', label: 'Команда', placeholder: '/usr/local/bin/backup.sh' }],
                validate: function (v) { return v.cmd.trim() ? true : 'Укажите команду.'; } }).then(function (v) { if (v) { ta.value = ta.value.replace(/\n*$/, '\n') + v.when + ' ' + v.cmd.trim() + '\n'; dirty = true; ta.scrollTop = ta.scrollHeight; } });
            }, { icon: 'plus' })));
          pane.appendChild(h('div', { style: { display: 'flex', flex: 1, minHeight: 0, flexDirection: 'column' } }, ta, h('pre', { cls: 'out', style: { flex: 'none', maxHeight: '130px', fontSize: '11px' }, text: HELP })));
          load();
        } },
        { id: 'sys', title: 'Системные', render: function (pane) {
          var box = h('div', { cls: 'content plain pad' });
          ov.system.forEach(function (f) { box.appendChild(D.group(f.path, h('pre', { cls: 'out', style: { maxHeight: '220px', background: 'var(--face)', color: 'var(--win-fg)' }, text: f.text }))); });
          Object.keys(ov.periodic).forEach(function (k) { box.appendChild(D.group('Скрипты /etc/cron.' + k, h('div', { text: ov.periodic[k].join(', ') || 'нет' }))); });
          pane.appendChild(box);
        } },
        { id: 'tm', title: 'Таймеры systemd', render: function (pane, t) {
          var tbl = D.table({ sort: 'next', rowKey: function (r) { return r.unit; }, empty: 'Таймеров нет', cols: [{ key: 'unit', title: 'Таймер' }, { key: 'activates', title: 'Запускает' }, { key: 'next', title: 'Следующий запуск' }, { key: 'left', title: 'Через' }, { key: 'last', title: 'Последний запуск' }, { key: 'passed', title: 'Прошло' }] });
          pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }))); pane.appendChild(tbl);
          t.refresh = function () { D.get('services/timers').then(function (d) { tbl.set(d.timers); }).catch(D.fail); }; t.refresh();
        } }]);
      win.body.appendChild(tabs);
      win.canClose = function () { return dirty ? D.confirm('Расписание изменено и не сохранено. Закрыть без сохранения?', { danger: true, ok: 'Закрыть' }) : true; };
    }).catch(function (e) { win.body.appendChild(h('div', { cls: 'pad err', text: e.message })); });
  } });
})();
