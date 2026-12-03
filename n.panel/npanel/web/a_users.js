/* Пользователи и группы: создание, пароль, блокировка, удаление, группы, ключи SSH. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.app({ id: 'users', title: 'Пользователи и группы', icon: 'users', w: 940, h: 580, single: true, desk: true, menu: 'left', desc: 'Учётные записи сервера', open: function (win) {
    var data = null, showSys = false, btns = {}, utbl, gtbl;
    function B(id, text, fn, icon, o) { btns[id] = D.btn(text, fn, Object.assign({ icon: icon, disabled: true }, o || {})); return btns[id]; }
    function cu() { var s = utbl.sel(); return s.length ? s[0] : null; }
    function load() { return D.get('users/list').then(function (d) { data = d; utbl.set(d.users); gtbl.set(d.groups); upd(); win.status(['Пользователей: ' + d.users.filter(function (u) { return !u.system; }).length + ' (системных: ' + d.users.filter(function (u) { return u.system; }).length + ')', 'Групп: ' + d.groups.length]); }).catch(D.fail); }
    function upd() { var u = cu(); ['pw', 'lock', 'del', 'grp', 'keys', 'edit'].forEach(function (k) { btns[k].disabled = !u; }); if (u) { btns.lock.lastChild.textContent = u.locked ? 'Разблокировать' : 'Заблокировать'; btns.del.disabled = u.system; } }
    function yn(v, t, f) { return v ? h('span', { cls: 'badge ok', text: t }) : h('span', { cls: 'dim', text: f || '' }); }
    utbl = D.table({ rowKey: function (r) { return r.name; }, sort: 'uid', empty: 'Нет пользователей', onSelect: upd, onOpen: function () { edit(); },
      filter: function (r) { return showSys || !r.system; },
      onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Свойства и группы', fn: groups }, { text: 'Сменить пароль', fn: passwd }, { text: 'Ключи SSH', fn: keys }, { sep: 1 }, { text: r.locked ? 'Разблокировать' : 'Заблокировать', fn: lock }, { text: 'Удалить…', off: r.system, fn: del }]); },
      cols: [{ key: 'name', title: 'Имя', render: function (r) { return h('span', null, D.ico(r.admin ? 'key' : 'user'), r.name); } }, { key: 'uid', title: 'UID', align: 'r' }, { key: 'comment', title: 'Полное имя' },
        { key: 'admin', title: 'Админ', render: function (r) { return yn(r.admin, 'да'); } }, { key: 'locked', title: 'Состояние', render: function (r) { return r.locked ? h('span', { cls: 'badge bad', text: 'заблокирован' }) : r.nopass ? h('span', { cls: 'badge warn', text: 'без пароля' }) : h('span', { cls: 'badge ok', text: 'активен' }); } },
        { key: 'login', title: 'Вход', render: function (r) { return r.login ? 'разрешён' : 'нет'; } }, { key: 'has_keys', title: 'Ключи SSH', render: function (r) { return r.has_keys ? 'есть' : ''; } },
        { key: 'groups', title: 'Группы', render: function (r) { return r.groups.join(', '); } }, { key: 'last', title: 'Последний вход' }, { key: 'home', title: 'Домашняя папка' }, { key: 'shell', title: 'Оболочка' }] });
    gtbl = D.table({ rowKey: function (r) { return r.name; }, sort: 'gid', empty: 'Нет групп', filter: function (r) { return showSys || !r.system; },
      onMenu: function (r, x, y) { D.menu(x, y, [{ text: 'Состав группы', fn: function () { members(r); } }, { text: 'Удалить группу', off: r.system, fn: function () { delGroup(r); } }]); }, onOpen: function (r) { members(r); },
      cols: [{ key: 'name', title: 'Группа', render: function (r) { return h('span', null, D.ico('users'), r.name); } }, { key: 'gid', title: 'GID', align: 'r' }, { key: 'members', title: 'Участники', render: function (r) { return r.members.join(', '); } }] });
    function create() {
      D.form({ title: 'Новый пользователь', icon: 'user', ok: 'Создать', fields: [{ key: 'name', label: 'Имя входа', hint: 'латиница в нижнем регистре, цифры, _ и -' }, { key: 'comment', label: 'Полное имя' }, { key: 'password', type: 'password', label: 'Пароль', hint: 'не менее 8 знаков; пустой: вход по паролю закрыт, только по ключу' },
        { key: 'shell', type: 'select', label: 'Оболочка', value: '/bin/bash', options: ['/bin/bash', '/bin/sh', '/usr/sbin/nologin'].map(function (x) { return [x, x]; }) }, { key: 'admin', type: 'check', label: 'Администратор (может выполнять команды через sudo)' }],
        validate: function (v) { if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(v.name)) return 'Некорректное имя входа.'; if (v.password && v.password.length < 8) return 'Пароль короче 8 знаков.'; return true; } }).then(function (v) {
        if (v) D.post('users/create', v).then(function () { D.toast('Пользователь создан: ' + v.name); load(); }).catch(D.fail);
      });
    }
    function passwd() { var u = cu(); if (!u) return; D.form({ title: 'Пароль: ' + u.name, icon: 'key', ok: 'Сменить', fields: [{ key: 'p1', type: 'password', label: 'Новый пароль' }, { key: 'p2', type: 'password', label: 'Повторите' }],
      validate: function (v) { return v.p1.length < 8 ? 'Пароль короче 8 знаков.' : v.p1 !== v.p2 ? 'Пароли не совпадают.' : true; } }).then(function (v) { if (v) D.post('users/password', { name: u.name, password: v.p1 }).then(function () { D.toast('Пароль изменён'); load(); }).catch(D.fail); }); }
    function lock() { var u = cu(); if (!u) return; var l = !u.locked; D.confirm((l ? 'Заблокировать' : 'Разблокировать') + ' пользователя «' + u.name + '»?' + (l ? '\nВход по паролю будет закрыт. Вход по ключу SSH тоже блокируется.' : ''), { ok: l ? 'Заблокировать' : 'Разблокировать' }).then(function (ok) { if (ok) D.post('users/lock', { name: u.name, lock: l }).then(function () { D.toast(l ? 'Заблокирован' : 'Разблокирован'); load(); }).catch(D.fail); }); }
    function del() {
      var u = cu(); if (!u || u.system) return;
      D.form({ title: 'Удаление пользователя', icon: 'warn', ok: 'Удалить', width: 480, intro: 'Удалить пользователя «' + u.name + '» (UID ' + u.uid + ')?', fields: [{ key: 'remove_home', type: 'check', label: 'Удалить и домашнюю папку ' + u.home, value: false }, { key: 'archive', type: 'check', label: 'Сохранить архив домашней папки в /var/lib/n-panel/removed-users', value: true }] }).then(function (v) {
        if (!v) return; var go = function () { D.post('users/delete', { name: u.name, remove_home: v.remove_home, archive: v.archive }).then(function () { D.toast('Пользователь удалён'); load(); }).catch(D.fail); };
        D.prompt({ title: 'Подтверждение', icon: 'warn', label: 'Для подтверждения введите имя пользователя: ' + u.name, ok: 'Удалить', validate: function (x) { return x === u.name || 'Имя введено неверно.'; } }).then(function (x) { if (x === u.name) go(); });
      });
    }
    function edit() { groups(); }
    function groups() {
      var u = cu(); if (!u) return;
      var boxes = {}, list = h('div', { style: { maxHeight: '240px', overflow: 'auto', border: '1px solid var(--line)', padding: '6px', background: 'var(--field)', width: '100%' } });
      data.groups.filter(function (g) { return !g.system || ['sudo', 'adm', 'docker', 'www-data', 'systemd-journal', 'users'].indexOf(g.name) >= 0; }).forEach(function (g) {
        var c = h('input', { type: 'checkbox', checked: u.groups.indexOf(g.name) >= 0, disabled: g.name === u.group }); boxes[g.name] = c; list.appendChild(h('label', { cls: 'chk' }, c, g.name + (g.name === u.group ? ' (основная)' : '')));
      });
      var shell = h('select', null, data.shells.map(function (s) { return h('option', { value: s, text: s, selected: s === u.shell }); })), comment = h('input', { type: 'text', value: u.comment, style: { flex: 1 } });
      D.dialog({ title: 'Пользователь ' + u.name, icon: 'user', width: 520, body: h('div', { style: { width: '100%' } }, D.kv([['UID / GID', u.uid + ' / ' + u.gid], ['Домашняя папка', u.home + (u.home_exists ? '' : ' (нет на диске)')], ['Последний вход', u.last || 'нет данных']]),
        h('div', { cls: 'row' }, h('label', { text: 'Полное имя' }), comment), h('div', { cls: 'row' }, h('label', { text: 'Оболочка' }), shell), h('h4', { text: 'Группы', style: { margin: '8px 0 4px' } }), list),
        buttons: [{ text: 'Сохранить', value: 'ok', primary: true }, { text: 'Отмена', value: null }] }).then(function (v) {
        if (!v) return; var jobs = [];
        if (comment.value !== u.comment || shell.value !== u.shell) jobs.push(D.post('users/modify', { name: u.name, comment: comment.value, shell: shell.value }));
        for (var g in boxes) { if (boxes[g].disabled) continue; var had = u.groups.indexOf(g) >= 0; if (boxes[g].checked !== had) jobs.push(D.post('users/group_member', { name: u.name, group: g, add: boxes[g].checked })); }
        Promise.all(jobs).then(function () { if (jobs.length) D.toast('Сохранено'); load(); }).catch(function (e) { D.fail(e); load(); });
      });
    }
    function keys() {
      var u = cu(); if (!u) return;
      D.get('users/keys', { name: u.name }).then(function (k) {
        var ta = h('textarea', { rows: 9, value: k.text, style: { width: '100%', fontSize: '12px' }, spellcheck: 'false' });
        D.dialog({ title: 'Ключи SSH: ' + u.name, icon: 'key', width: 640, body: h('div', { style: { width: '100%' } }, h('div', { cls: 'dim tiny', text: k.path + '. По одному публичному ключу в строке (ssh-ed25519 AAAA… комментарий).', style: { marginBottom: '6px' } }), ta),
          buttons: [{ text: 'Сохранить', value: 'ok', primary: true }, { text: 'Отмена', value: null }] }).then(function (v) { if (v) D.post('users/keys', { name: u.name, text: ta.value }).then(function (r) { D.toast('Ключей: ' + r.count); load(); }).catch(D.fail); });
      }).catch(D.fail);
    }
    function members(g) {
      D.dialog({ title: 'Группа ' + g.name, icon: 'users', width: 440, body: h('div', { style: { width: '100%' } }, D.kv([['GID', g.gid], ['Участники', g.members.join(', ') || 'нет']]), h('div', { cls: 'dim tiny', text: 'Состав меняется в свойствах пользователя (двойное нажатие на пользователе).', style: { marginTop: '8px' } })) });
    }
    function newGroup() { D.prompt({ title: 'Новая группа', label: 'Имя группы:', ok: 'Создать' }).then(function (v) { if (v) D.post('users/group_create', { name: v.trim() }).then(function () { D.toast('Группа создана'); load(); }).catch(D.fail); }); }
    function delGroup(g) { D.confirm('Удалить группу «' + g.name + '»?', { danger: true }).then(function (ok) { if (ok) D.post('users/group_delete', { name: g.name }).then(function () { D.toast('Группа удалена'); load(); }).catch(D.fail); }); }
    var sysChk = h('label', { cls: 'chk' }, h('input', { type: 'checkbox', on: { change: function (e) { showSys = e.target.checked; utbl.refilter(); gtbl.refilter(); } } }), 'Показать системные');
    win.body.appendChild(D.tabs([
      { id: 'u', title: 'Пользователи', render: function (pane) { pane.appendChild(D.toolbar(D.btn('Создать', create, { icon: 'plus', primary: true }), D.sep(), B('edit', 'Свойства', groups, 'props'), B('pw', 'Пароль', passwd, 'key'), B('keys', 'Ключи SSH', keys, 'key'), B('lock', 'Заблокировать', lock, 'lock'), B('del', 'Удалить', del, 'del', { danger: true }), D.sp(), sysChk)); pane.appendChild(utbl); } },
      { id: 'g', title: 'Группы', render: function (pane) { pane.appendChild(D.toolbar(D.btn('Создать группу', newGroup, { icon: 'plus', primary: true }), D.sp(), D.btn('', function () { load(); }, { icon: 'refresh' }))); pane.appendChild(gtbl); } }]));
    load(); win.every(20000, function () { load(); }, false);
  } });
})();
