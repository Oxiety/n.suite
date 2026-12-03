/* Сеть: порты, соединения, интерфейсы, файрвол ufw, проверка доступности. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'net', title: 'Сеть и безопасность', icon: 'network', w: 940, h: 600, single: true, desk: true, menu: 'left', desc: 'Порты, файрвол, интерфейсы', open: function (win, a) {
    var tabs = D.tabs([
      { id: 'ports', title: 'Открытые порты', render: function (pane, t) {
        var tbl = D.table({ sort: 'port', empty: 'Слушающих портов нет', rowKey: function (r, i) { return r.proto + r.local + r.port + r.pid + i; },
          cols: [{ key: 'port', title: 'Порт', align: 'r' }, { key: 'proto', title: 'Протокол' }, { key: 'local', title: 'Адрес' }, { key: 'public', title: 'Доступ', render: function (r) { return r.public ? h('span', { cls: 'badge warn', text: 'из интернета' }) : h('span', { cls: 'badge ok', text: 'только с сервера' }); } },
            { key: 'process', title: 'Программа' }, { key: 'pid', title: 'PID', align: 'r' }] });
        pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }), h('span', { cls: 'dim', text: 'Порты с пометкой «из интернета» доступны всем, если их не закрывает файрвол.' })));
        pane.appendChild(tbl);
        t.refresh = function () { D.get('net/ports').then(function (d) { tbl.set(d.ports); win.status(['Слушающих портов: ' + d.ports.length, 'Из интернета: ' + d.ports.filter(function (p) { return p.public; }).length]); }).catch(D.fail); };
        t.refresh();
      } },
      { id: 'conn', title: 'Соединения', render: function (pane, t) {
        var tbl = D.table({ sort: 'process', empty: 'Нет установленных соединений', rowKey: function (r, i) { return i; }, cols: [{ key: 'process', title: 'Программа' }, { key: 'local', title: 'Локальный адрес' }, { key: 'remote', title: 'Удалённый адрес' }] });
        pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }))); pane.appendChild(tbl);
        t.refresh = function () { D.get('net/connections').then(function (d) { tbl.set(d.connections); win.status(['Соединений: ' + d.count]); }).catch(D.fail); }; t.refresh();
      } },
      { id: 'if', title: 'Интерфейсы', render: function (pane, t) {
        var box = h('div', { cls: 'content plain pad' }); pane.appendChild(D.toolbar(D.btn('Обновить', function () { t.refresh(); }, { icon: 'refresh' }))); pane.appendChild(box);
        t.refresh = function () { D.get('net/interfaces').then(function (d) {
          D.clear(box); box.appendChild(D.group('Общее', D.kv([['Имя сервера', d.hostname], ['Маршрут по умолчанию', d.route || 'нет'], ['DNS', d.dns.join(', ') || 'нет']])));
          d.interfaces.forEach(function (i) { box.appendChild(D.group(i.name + ' (' + (i.state || '').toLowerCase() + ')', D.kv([['Адреса', i.addrs.join(', ') || 'нет'], ['MAC', i.mac], ['MTU', i.mtu], ['Принято', i.rx !== undefined ? D.bytes(i.rx) + ', пакетов ' + D.num(i.rx_pk) + ', ошибок ' + i.rx_err : ''], ['Отправлено', i.tx !== undefined ? D.bytes(i.tx) + ', пакетов ' + D.num(i.tx_pk) + ', ошибок ' + i.tx_err : '']].filter(function (x) { return x[1] !== ''; })))); });
        }).catch(D.fail); }; t.refresh();
      } },
      { id: 'ufw', title: 'Файрвол', render: function (pane, t) {
        var box = h('div', { style: { display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 } }); pane.appendChild(box);
        t.refresh = function () { D.get('net/ufw').then(function (d) { draw(d); }).catch(D.fail); };
        function act(body, msg) { return D.post('net/ufw', body).then(function () { D.toast(msg || 'Готово'); t.refresh(); }).catch(D.fail); }
        function draw(d) {
          D.clear(box);
          if (!d.installed) { box.appendChild(h('div', { cls: 'pad' }, h('p', { text: 'Файрвол ufw не установлен.' }), D.btn('Установить ufw', function () { D.post('soft/apt', { action: 'install', packages: ['ufw'] }).then(function (r) { D.openJob(r.id, 'Установка ufw', function () { t.refresh(); }); }).catch(D.fail); }, { icon: 'download', primary: true }))); return; }
          var rules = D.table({ rowKey: function (r) { return r.n; }, empty: d.active ? 'Правил нет: всё входящее закрыто' : 'Правил нет', onDelete: function (s) { delRule(s[0]); }, cols: [{ key: 'n', title: '№', align: 'r' }, { key: 'to', title: 'Порт / служба' }, { key: 'action', title: 'Действие', render: function (r) { return h('span', { cls: r.action === 'ALLOW' ? 'ok' : 'bad', text: { ALLOW: 'Разрешить', DENY: 'Запретить', REJECT: 'Отклонить', LIMIT: 'Ограничить' }[r.action] || r.action }); } }, { key: 'dir', title: 'Направление' }, { key: 'from', title: 'Откуда' }], onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Удалить правило', fn: function () { delRule(r); } }]); } });
          rules.set(d.rules);
          function delRule(r) { D.confirm('Удалить правило №' + r.n + ' (' + r.to + ', ' + r.action + ')?', { danger: true }).then(function (ok) { if (ok) act({ action: 'delete', n: r.n }, 'Правило удалено'); }); }
          box.appendChild(D.toolbar(h('span', null, h('span', { cls: 'dot ' + (d.active ? 'ok' : 'bad') }), h('b', { text: d.active ? 'Файрвол включён' : 'Файрвол выключен' })), D.sp(),
            D.btn(d.active ? 'Выключить' : 'Включить', function () {
              D.confirm(d.active ? 'Выключить файрвол? Все порты станут доступны из интернета.' : 'Включить файрвол? Порт SSH будет разрешён автоматически, чтобы вы не потеряли доступ. Остальные входящие подключения будут закрыты, пока вы не добавите правила.', { danger: d.active, ok: d.active ? 'Выключить' : 'Включить' }).then(function (ok) { if (ok) act({ action: d.active ? 'disable' : 'enable' }); });
            }, { icon: d.active ? 'stop' : 'play', primary: !d.active, danger: d.active }), D.btn('Добавить правило', function () {
              D.form({ title: 'Новое правило файрвола', icon: 'shield', ok: 'Добавить', fields: [{ key: 'action', type: 'select', label: 'Действие', value: 'allow', options: [['allow', 'Разрешить'], ['deny', 'Запретить'], ['limit', 'Ограничить частоту (защита от подбора)']] }, { key: 'port', label: 'Порт', value: '', hint: '80, 443/tcp или диапазон 6000:6010' }, { key: 'from', label: 'Только с адреса', hint: 'пусто: с любого (например 203.0.113.5 или 10.0.0.0/8)' }],
                validate: function (v) { return /^\d{1,5}(:\d{1,5})?(\/(tcp|udp))?$/.test(v.port) || 'Порт: число, диапазон или с протоколом.'; } }).then(function (v) { if (v) act({ action: v.action, port: v.port, from: v.from }, 'Правило добавлено'); });
            }, { icon: 'plus', primary: true }), D.btn('', function () { t.refresh(); }, { icon: 'refresh' })));
          box.appendChild(h('div', { cls: 'pad', style: { paddingBottom: 0 } }, h('span', { cls: 'dim', text: d.default || '' })));
          box.appendChild(rules);
          win.status(['Правил: ' + d.rules.length]);
        }
        t.refresh();
      } },
      { id: 'tools', title: 'Проверка связи', render: function (pane) {
        var host = h('input', { type: 'text', value: '1.1.1.1', style: { flex: 1 } }), out = h('pre', { cls: 'out' });
        function run(kind) { out.textContent = 'Выполняется…'; D.post('net/' + kind, { host: host.value.trim() }).then(function (r) { out.textContent = r.output; }).catch(function (e) { out.textContent = e.message; }); }
        pane.appendChild(D.toolbar(h('label', { text: 'Адрес или имя:' }), host, D.btn('Ping', function () { run('ping'); }, { icon: 'play', primary: true }), D.btn('Узнать адрес по имени', function () { run('dns'); }, { icon: 'search' }))); pane.appendChild(out);
      } }
    ], { start: a.tab });
    win.body.appendChild(tabs);
    win.onArgs = function (x) { if (x.tab) tabs.select(x.tab); };
  } });
})();
