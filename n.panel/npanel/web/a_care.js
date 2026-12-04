/* Обслуживание: здоровье сервера простым языком, очистка диска, резервные копии, сертификаты, заметки. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  var LV = { ok: ['ok', 'в порядке'], warn: ['warn', 'внимание'], bad: ['bad', 'плохо'] };
  D.app({ id: 'care', title: 'Обслуживание сервера', icon: 'shield', w: 860, h: 580, single: true, desk: true, menu: 'left', desc: 'Здоровье, очистка, копии, сертификаты, заметки', open: function (win, args) {
    var tabs = D.tabs([
      { id: 'health', title: 'Здоровье', render: function (pane, t) {
        var box = h('div', { cls: 'content plain pad' });
        pane.appendChild(D.toolbar(D.btn('Проверить снова', function () { t.refresh(); }, { icon: 'refresh' }))); pane.appendChild(box);
        t.refresh = function () {
          D.get('care/health').then(function (d) {
            D.clear(box);
            box.appendChild(h('div', { cls: 'care-sum ' + (d.bad ? 'bad' : d.warn ? 'warn' : 'ok'),
              text: d.bad ? 'Есть проблемы, которые стоит исправить: ' + d.bad : d.warn ? 'В целом нормально, но есть на что обратить внимание: ' + d.warn : 'Всё хорошо. Сервер в порядке.' }));
            d.items.sort(function (a, b) { return ['bad', 'warn', 'ok'].indexOf(a.level) - ['bad', 'warn', 'ok'].indexOf(b.level); }).forEach(function (i) {
              var row = h('div', { cls: 'care-row' }, h('span', { cls: 'dot ' + i.level }), h('div', { style: { flex: 1 } }, h('b', { text: i.title }), h('div', { cls: 'dim', text: i.text })));
              if (i.app && i.level !== 'ok') row.appendChild(D.btn('Открыть', function () {
                if (i.app.indexOf('care:') === 0) tabs.select(i.app.slice(5)); else D.open(i.app);
              }));
              box.appendChild(row);
            });
            win.status(['Проверено: ' + new Date().toLocaleTimeString('ru-RU')]);
          }).catch(D.fail);
        }; t.refresh();
      } },
      { id: 'clean', title: 'Очистка диска', render: function (pane, t) {
        var box = h('div', { cls: 'content plain pad' }), checks = {}, sum = h('b');
        pane.appendChild(D.toolbar(D.btn('Очистить выбранное', function () {
          var ids = Object.keys(checks).filter(function (k) { return checks[k].checked; });
          if (!ids.length) return D.toast('Ничего не выбрано');
          D.confirm('Очистить выбранное? Удалённое вернуть не получится.', { danger: true, ok: 'Очистить' }).then(function (ok) {
            if (ok) D.post('care/clean', { ids: ids }).then(function (r) { D.toast('Освобождено: ' + D.bytes(r.freed)); t.refresh(); }).catch(D.fail);
          });
        }, { primary: true, icon: 'trash' }), D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }), D.sp(), sum)); pane.appendChild(box);
        t.refresh = function () {
          D.get('care/clean').then(function (d) {
            D.clear(box); checks = {}; sum.textContent = 'Можно освободить: ' + D.bytes(d.total);
            d.items.forEach(function (i) {
              var c = h('input', { type: 'checkbox', checked: i.size > 0, disabled: i.size === 0 }); checks[i.id] = c;
              box.appendChild(h('label', { cls: 'care-row' }, c, h('div', { style: { flex: 1 } }, h('b', { text: i.title }), h('div', { cls: 'dim', text: i.text })), h('span', { text: D.bytes(i.size) })));
            });
          }).catch(D.fail);
        }; t.refresh();
      } },
      { id: 'backup', title: 'Бэкапы', render: function (pane, t) {
        var tbl = D.table({ sort: 'time', desc: true, rowKey: function (r) { return r.name; }, empty: 'Копий пока нет',
          cols: [{ key: 'name', title: 'Копия' }, { key: 'size', title: 'Размер', align: 'r', render: function (r) { return D.bytes(r.size); } }, { key: 'time', title: 'Создана', render: function (r) { return D.dt(r.time); } }] });
        function sel() { return tbl.sel()[0]; }
        function job(r, title) { D.openJob(r.id, title, function () { t.refresh(); }); }
        pane.appendChild(D.toolbar(
          D.btn('Сделать копию…', function () {
            D.form({ title: 'Новая резервная копия', icon: 'package', ok: 'Создать', width: 500, fields: [
              { key: 'label', label: 'Название', value: 'backup' },
              { key: 'paths', type: 'textarea', label: 'Что копировать', rows: 4, value: '/etc\n/home\n/root', hint: 'По одному пути в строке.' }],
              validate: function (v) { return v.paths.trim() ? true : 'Укажите хотя бы один путь.'; } }).then(function (v) {
              if (v) D.post('care/backup', { label: v.label, paths: v.paths.split('\n').map(function (s) { return s.trim(); }).filter(Boolean) }).then(function (r) { job(r, 'Резервная копия'); }).catch(D.fail);
            });
          }, { primary: true, icon: 'plus' }),
          D.btn('Скачать', function () { var s = sel(); if (s) window.location = D.url('files/download', { path: s.path }); }),
          D.btn('Что внутри', function () { var s = sel(); if (s) D.get('care/peek', { name: s.name }).then(function (d) {
            D.alert(h('pre', { cls: 'out', style: { maxHeight: '300px', overflow: 'auto', width: '100%' }, text: 'Файлов: ' + d.count + '\n\n' + d.names.join('\n') }), 'Содержимое копии');
          }).catch(D.fail); }),
          D.btn('Восстановить…', function () { var s = sel(); if (!s) return;
            D.prompt({ title: 'Восстановление', label: 'Куда распаковать (/ — на прежние места, файлы будут перезаписаны):', value: '/tmp/restore', ok: 'Восстановить' }).then(function (dest) {
              if (dest) D.post('care/backup_restore', { name: s.name, dest: dest }).then(function (r) { job(r, 'Восстановление'); }).catch(D.fail); }); }),
          D.btn('Удалить', function () { var s = sel(); if (!s) return;
            D.confirm('Удалить копию ' + s.name + '?', { danger: true, ok: 'Удалить' }).then(function (ok) { if (ok) D.post('care/backup_delete', { name: s.name }).then(function () { t.refresh(); }).catch(D.fail); }); }, { danger: true })));
        pane.appendChild(tbl);
        t.refresh = function () { D.get('care/backups').then(function (d) { tbl.set(d.items); win.status(['Папка копий: ' + d.dir, 'Свободно на диске: ' + D.bytes(d.free)]); }).catch(D.fail); }; t.refresh();
      } },
      { id: 'certs', title: 'Сертификаты', render: function (pane, t) {
        var tbl = D.table({ sort: 'days', rowKey: function (r) { return r.path; }, empty: 'Сертификатов не найдено',
          cols: [{ key: 'name', title: 'Сертификат' }, { key: 'days', title: 'Осталось', align: 'r', render: function (r) { return r.days === null ? '?' : r.days < 0 ? 'просрочен' : r.days + ' дн.'; } },
            { key: 'path', title: 'Файл' }] });
        pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }), h('span', { cls: 'dim', text: 'Let’s Encrypt продлевается сам; если срок меньше 14 дней, что-то сломалось.' }))); pane.appendChild(tbl);
        t.refresh = function () { D.get('care/certs').then(function (d) { tbl.set(d.certs); }).catch(D.fail); }; t.refresh();
      } },
      { id: 'notes', title: 'Заметки', render: function (pane) {
        var ta = h('textarea', { cls: 'editor', spellcheck: 'false', style: { flex: 1, border: '1px solid #aaa' }, placeholder: 'Пароли сюда не пишите. Зато можно записать, что и зачем настроено на сервере.' }), orig = '';
        pane.appendChild(D.toolbar(D.btn('Сохранить', function () { D.post('care/notes', { text: ta.value }).then(function () { orig = ta.value; D.toast('Сохранено'); }).catch(D.fail); }, { primary: true, icon: 'save' })));
        pane.appendChild(ta);
        D.get('care/notes').then(function (d) { ta.value = d.text; orig = d.text; }).catch(D.fail);
        win.canClose = function () { return ta.value === orig ? true : D.confirm('Заметки не сохранены. Закрыть?', { danger: true, ok: 'Закрыть' }); };
      } }], { start: (args && args.tab) || 'health' });
    win.body.appendChild(tabs);
    win.onArgs = function (a) { if (a && a.tab) tabs.select(a.tab); };
  } });
})();
