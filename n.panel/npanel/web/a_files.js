/* Проводник, Блокнот (правка файлов), Корзина, Занятое место, свойства и права. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  D.clip = null;
  var EXT = {
    image: 'png jpg jpeg gif webp bmp ico svg avif', archive: 'zip tar gz tgz bz2 xz zst 7z rar deb rpm',
    code: 'js mjs ts py sh bash json yml yaml html htm css conf cfg ini toml xml php go rs c h cpp service timer socket sql lua rb pl nginx env', text: 'txt md log csv rst'
  };
  function kind(e) {
    if (e.type === 'dir') return 'folder';
    var x = (e.name.split('.').length > 1 ? e.name.split('.').pop() : '').toLowerCase();
    for (var k in EXT) if (EXT[k].split(' ').indexOf(x) >= 0) return k === 'text' ? 'text' : k;
    return 'file';
  }
  function join(a, b) { return (a === '/' ? '' : a.replace(/\/$/, '')) + '/' + b; }
  function dirname(p) { var i = p.lastIndexOf('/'); return i <= 0 ? '/' : p.slice(0, i); }
  function base(p) { return String(p || '').split('/').pop() || '/'; }
  D.fileKind = kind;

  /* ── Проводник ─────────────────────────────────────────────────────────── */
  D.app({ id: 'files', title: 'Проводник', icon: 'folder', w: 960, h: 600, desk: true, menu: 'left', desc: 'Файлы и папки сервера', open: function (win, a) {
    var path = '/', back = [], fwd = [], items = [], showHidden = false, filterQ = '', searchMode = false, space = {};
    var addr = h('input', { type: 'text', cls: 'addr', spellcheck: 'false', autocapitalize: 'none', on: { keydown: function (e) { if (e.key === 'Enter') go(addr.value.trim() || '/'); } } });
    var finder = h('input', { type: 'search', placeholder: 'Поиск по имени', on: { keydown: function (e) { if (e.key === 'Enter') { if (finder.value.trim()) doSearch(finder.value.trim()); else go(path, true); } } } });
    var fileInput = h('input', { type: 'file', multiple: true, style: { display: 'none' }, on: { change: function () { upload([].slice.call(fileInput.files)); fileInput.value = ''; } } });
    var tbl, btn = {}, places = h('div');
    function B(id, text, fn, icon, o) { btn[id] = D.btn(text, fn, Object.assign({ icon: icon }, o || {})); return btn[id]; }
    function sel() { return tbl ? tbl.sel() : []; }
    function paths(s) { return (s || sel()).map(function (e) { return e.full || join(path, e.name); }); }
    function one(f) { var s = sel(); if (s.length === 1) f(s[0]); else D.toast('Выберите один элемент.'); }
    function updateButtons() {
      var s = sel(), n = s.length;
      ['dl', 'cp', 'cut', 'ren', 'del', 'props', 'open'].forEach(function (k) { if (btn[k]) btn[k].disabled = !n || (k === 'ren' && n !== 1) || (k === 'props' && n > 1) || (k === 'open' && n !== 1); });
      if (btn.paste) btn.paste.disabled = !D.clip || searchMode;
      ['mkdir', 'newf', 'up'].forEach(function (k) { if (btn[k]) btn[k].disabled = searchMode && k !== 'up'; });
      var tot = s.reduce(function (t, e) { return t + (e.type === 'dir' ? 0 : e.size); }, 0);
      win.status([searchMode ? 'Найдено: ' + items.length : 'Элементов: ' + items.filter(visible).length, n ? 'Выбрано: ' + n + (tot ? ' (' + D.bytes(tot) + ')' : '') : '', space.free !== undefined ? 'Свободно: ' + D.bytes(space.free) : '',
        D.clip ? 'В буфере: ' + D.clip.paths.length + (D.clip.mode === 'cut' ? ' (перенос)' : ' (копия)') : '']);
    }
    function visible(e) { return (showHidden || !e.hidden) && (!filterQ || e.name.toLowerCase().indexOf(filterQ) >= 0); }
    tbl = D.table({ multi: true, checkbox: true, tapOpen: true, rowKey: function (r) { return r.full || r.name; }, sort: 'name', pin: function (r) { return r.type === 'dir'; }, filter: visible,
      empty: 'Папка пуста', onSelect: updateButtons, onOpen: openItem, onDelete: function () { del(); },
      onMenu: function (r, x, y) {
        var s = sel(), d = s.length === 1 && s[0].type === 'dir', arch = s.length === 1 && kind(s[0]) === 'archive';
        D.menu(x, y, [{ text: 'Открыть', fn: function () { openItem(r); } }, { text: 'Скачать', fn: download }, { sep: 1 }, { text: 'Копировать', fn: function () { clip('copy'); } }, { text: 'Вырезать', fn: function () { clip('cut'); } }, { text: 'Вставить', off: !D.clip || searchMode, fn: paste },
          { sep: 1 }, { text: 'Переименовать', off: s.length !== 1, fn: rename }, { text: 'Удалить', fn: del }, { sep: 1 }, { text: 'Архивировать в zip', fn: function () { compress('zip'); } }, { text: 'Архивировать в tar.gz', fn: function () { compress('tar.gz'); } },
          { text: 'Распаковать здесь', off: !arch, fn: extract }, { sep: 1 }, { text: 'Открыть в командной строке', off: !d, fn: function () { D.open('term', { cwd: s[0].full || join(path, s[0].name) }); } },
          { text: 'Занятое место', off: !d, fn: function () { D.open('du', { path: s[0].full || join(path, s[0].name) }); } }, { text: 'Свойства и права', fn: props }]);
      },
      cols: [{ key: 'name', title: 'Имя', render: function (r) { return h('span', null, D.ico(kind(r) === 'folder' && r.link ? 'folderopen' : kind(r)), r.name, r.link ? h('span', { cls: 'dim', text: '  → ' + r.target }) : null, r.dir ? h('span', { cls: 'dim', text: '   ' + r.dir }) : null); }, get: function (r) { return r.name.toLowerCase(); } },
        { key: 'size', title: 'Размер', align: 'r', render: function (r) { return r.type === 'dir' ? '' : D.bytes(r.size); } }, { key: 'mtime', title: 'Изменён', render: function (r) { return D.dt(r.mtime); } },
        { key: 'mode', title: 'Права', cls: 'mono hide-m', render: function (r) { return r.mode ? r.mode + ' ' + r.perm : ''; } }, { key: 'user', title: 'Владелец', cls: 'hide-m', render: function (r) { return r.user ? r.user + ':' + r.group : ''; } }] });
    tbl.addEventListener('dragover', function (e) { e.preventDefault(); });
    tbl.addEventListener('drop', function (e) { e.preventDefault(); if (e.dataTransfer && e.dataTransfer.files.length) upload([].slice.call(e.dataTransfer.files)); });

    function go(p, noHist) {
      return D.get('files/list', { path: p }).then(function (d) {
        if (!noHist && d.path !== path) { back.push(path); fwd = []; }
        path = d.path; items = d.items; space = d.space || {}; searchMode = false; filterQ = '';
        addr.value = path; win.setTitle('Проводник: ' + path); tbl.set(items, false);
        D.clear(places);
        places.appendChild(h('h4', { text: 'Быстрый переход' }));
        d.places.forEach(function (pl) { places.appendChild(h('a', { on: { click: function () { go(pl.path); } } }, D.ico('folder'), pl.title)); });
        places.appendChild(h('a', { on: { click: function () { D.open('trash'); } } }, D.ico('trash'), 'Корзина'));
        places.appendChild(h('a', { on: { click: function () { D.open('du', { path: path }); } } }, D.ico('chart'), 'Занятое место'));
        btn.back.disabled = !back.length; btn.fwd.disabled = !fwd.length; btn.up.disabled = path === '/';
        updateButtons();
      }).catch(function (e) { D.fail(e); addr.value = path; });
    }
    function doSearch(qq) {
      win.status(['Идёт поиск…']);
      D.get('files/search', { path: path, q: qq, limit: 500 }).then(function (r) {
        searchMode = true; items = r.items.map(function (i) { return { name: i.name, full: i.path, dir: dirname(i.path), type: i.dir ? 'dir' : 'file', size: i.size, mtime: i.mtime, mode: '', perm: '', hidden: false }; });
        tbl.set(items, false); win.setTitle('Поиск: ' + qq); updateButtons();
        win.status(['Найдено: ' + items.length + (r.partial ? ' (поиск остановлен: слишком много результатов или времени)' : ''), 'Просмотрено: ' + D.num(r.scanned)]);
      }).catch(D.fail);
    }
    function openItem(e) {
      var full = e.full || join(path, e.name), k = kind(e);
      if (searchMode && e.type !== 'dir') { go(e.dir).then(function () { tbl.selectKey(e.name); }); return; }
      if (e.type === 'dir') go(full);
      else if (k === 'image') preview(full, e);
      else if (k === 'archive') { D.confirm('Распаковать «' + e.name + '» в папку «' + path + '»?', { ok: 'Распаковать' }).then(function (ok) { if (ok) extract(); }); }
      else D.open('editor', { path: full });
    }
    function preview(full, e) {
      var img = h('img', { src: D.url('files/download', { path: full, inline: 1 }), style: { maxWidth: '100%', maxHeight: '60vh', display: 'block', margin: '0 auto' } });
      D.dialog({ title: e.name, icon: 'image', width: Math.min(900, window.innerWidth - 20), body: h('div', { style: { width: '100%', textAlign: 'center' } }, img, h('div', { cls: 'dim tiny', text: D.bytes(e.size) })), buttons: [{ text: 'Скачать', value: 'dl' }, { text: 'Закрыть', value: null, primary: true }] }).then(function (v) { if (v === 'dl') dl(full); });
    }
    function dl(full) { var l = h('a', { href: D.url('files/download', { path: full }), download: base(full) }); document.body.appendChild(l); l.click(); l.remove(); }
    function download() {
      var s = sel(); if (!s.length) return;
      if (s.length === 1 && s[0].type !== 'dir') return dl(s[0].full || join(path, s[0].name));
      D.toast('Собираю архив…');
      D.post('files/compress', { paths: paths(s), dest: '/tmp', format: 'zip', name: 'npanel-' + Date.now() }).then(function (r) {
        dl(r.path); setTimeout(function () { D.post('files/delete', { paths: [r.path], permanent: true }).catch(function () { }); }, 120000);
      }).catch(D.fail);
    }
    function clip(mode) { var s = sel(); if (!s.length) return; D.clip = { mode: mode, paths: paths(s) }; D.toast((mode === 'cut' ? 'Вырезано: ' : 'Скопировано: ') + s.length); updateButtons(); }
    function paste() {
      if (!D.clip) return;
      var c = D.clip;
      D.post('files/' + (c.mode === 'cut' ? 'move' : 'copy'), { paths: c.paths, dest: path }).then(function () { if (c.mode === 'cut') D.clip = null; D.toast('Готово'); go(path, true); }).catch(D.fail);
    }
    function mk(kindName) {
      D.prompt({ title: kindName === 'dir' ? 'Новая папка' : 'Новый файл', label: 'Имя:', ok: 'Создать' }).then(function (v) {
        if (v) D.post('files/' + (kindName === 'dir' ? 'mkdir' : 'newfile'), { path: path, name: v.trim() }).then(function (r) { go(path, true).then(function () { tbl.selectKey(base(r.path)); }); if (kindName !== 'dir') D.open('editor', { path: r.path }); }).catch(D.fail);
      });
    }
    function rename() {
      one(function (e) { D.prompt({ title: 'Переименовать', label: 'Новое имя для «' + e.name + '»:', value: e.name, ok: 'Переименовать' }).then(function (v) {
        if (v && v !== e.name) D.post('files/rename', { path: e.full || join(path, e.name), name: v.trim() }).then(function () { go(path, true); }).catch(D.fail);
      }); });
    }
    function del() {
      var s = sel(); if (!s.length) return;
      D.form({ title: 'Удаление', icon: 'warn', width: 440, intro: s.length === 1 ? 'Удалить «' + s[0].name + '»?' : 'Удалить выбранные элементы (' + s.length + ')?', ok: 'Удалить',
        fields: [{ key: 'permanent', type: 'check', label: 'Удалить насовсем, минуя корзину', value: false }] }).then(function (r) {
        if (!r) return;
        if (r.permanent) return D.confirm('Элементы будут удалены без возможности восстановления. Продолжить?', { danger: true, ok: 'Удалить насовсем' }).then(function (ok) { if (ok) doDel(s, true); });
        doDel(s, false);
      });
    }
    function doDel(s, perm) { D.post('files/delete', { paths: paths(s), permanent: perm }).then(function (r) { D.toast(perm ? 'Удалено: ' + r.count : 'Перемещено в корзину: ' + r.count); go(path, true); }).catch(D.fail); }
    function compress(fmt) {
      var s = sel(); if (!s.length) return;
      D.prompt({ title: 'Архив ' + fmt, label: 'Имя архива (без расширения):', value: s.length === 1 ? s[0].name : 'архив', ok: 'Создать' }).then(function (v) {
        if (v) { D.toast('Создаю архив…'); D.post('files/compress', { paths: paths(s), dest: path, format: fmt, name: v }).then(function (r) { D.toast('Создан: ' + base(r.path) + ' (' + D.bytes(r.size) + ')'); go(path, true); }).catch(D.fail); }
      });
    }
    function extract() { one(function (e) { D.post('files/extract', { path: e.full || join(path, e.name), dest: path }).then(function (r) { D.toast('Распаковано элементов: ' + r.count); go(path, true); }).catch(D.fail); }); }
    function props() {
      var s = sel(); D.open('props', { path: s.length === 1 ? (s[0].full || join(path, s[0].name)) : path, onDone: function () { go(path, true); } });
    }
    function upload(list) {
      if (!list.length) return;
      var i = 0;
      (function next() {
        if (i >= list.length) { go(path, true); return; }
        var f = list[i++], over = false;
        var send = function () {
          return new Promise(function (res, rej) {
            var x = new XMLHttpRequest();
            x.open('POST', D.url('files/upload', { path: path, name: f.name, overwrite: over ? 1 : '' }));
            x.setRequestHeader('X-CSRF-Token', D.csrf);
            x.upload.onprogress = function (ev) { if (ev.lengthComputable) win.status(['Загрузка ' + i + ' из ' + list.length + ': ' + f.name + ' (' + Math.round(100 * ev.loaded / ev.total) + '%)']); };
            x.onload = function () { var d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* пусто */ } if (x.status === 200) res(d); else { var er = new Error(d.error || 'Ошибка ' + x.status); er.status = x.status; rej(er); } };
            x.onerror = function () { rej(new Error('Загрузка прервана: нет связи.')); };
            x.send(f);
          });
        };
        send().catch(function (e) {
          if (e.status === 409) return D.confirm('Файл «' + f.name + '» уже существует. Заменить?', { ok: 'Заменить', danger: true }).then(function (ok) { if (ok) { over = true; return send(); } });
          throw e;
        }).then(function () { D.toast('Загружено: ' + f.name); }, D.fail).then(next);
      })();
    }
    win.body.appendChild(D.toolbar(B('back', '', function () { if (back.length) { fwd.push(path); go(back.pop(), true); } }, 'back', { title: 'Назад', disabled: true }), B('fwd', '', function () { if (fwd.length) { back.push(path); go(fwd.pop(), true); } }, 'fwd', { title: 'Вперёд', disabled: true }),
      B('up', '', function () { if (path !== '/') go(dirname(path)); }, 'up', { title: 'Вверх' }), B('ref', '', function () { go(path, true); }, 'refresh', { title: 'Обновить' }), addr, D.btn('Перейти', function () { go(addr.value.trim() || '/'); }), finder));
    win.body.appendChild(D.toolbar(B('mkdir', 'Папка', function () { mk('dir'); }, 'newfolder', { title: 'Создать папку' }), B('newf', 'Файл', function () { mk('file'); }, 'newfile', { title: 'Создать файл' }), B('up2', 'Загрузить', function () { fileInput.click(); }, 'upload'), B('dl', 'Скачать', download, 'download'), D.sep(),
      B('cp', 'Копировать', function () { clip('copy'); }, 'copy'), B('cut', 'Вырезать', function () { clip('cut'); }, 'cut'), B('paste', 'Вставить', paste, 'paste'), D.sep(), B('ren', 'Переименовать', rename, 'edit'), B('del', 'Удалить', del, 'del', { danger: true }), D.sep(),
      B('open', 'Открыть', function () { one(openItem); }, 'folderopen'), B('props', 'Права', props, 'props', { title: 'Свойства и права доступа' }),
      D.btn('Ещё', function (ev) {
        var r = ev.currentTarget.getBoundingClientRect(), s = sel();
        D.menu(r.left, r.bottom, [{ text: (showHidden ? 'Скрыть' : 'Показать') + ' скрытые файлы', fn: function () { showHidden = !showHidden; tbl.refilter(); updateButtons(); } }, { text: 'Фильтр списка…', fn: function () { D.prompt({ title: 'Фильтр', label: 'Показывать только имена, содержащие:', value: filterQ }).then(function (v) { if (v !== null) { filterQ = v.toLowerCase(); tbl.refilter(); updateButtons(); } }); } }, { sep: 1 },
          { text: 'Архивировать в zip', off: !s.length, fn: function () { compress('zip'); } }, { text: 'Архивировать в tar.gz', off: !s.length, fn: function () { compress('tar.gz'); } }, { text: 'Распаковать здесь', off: s.length !== 1 || kind(s[0]) !== 'archive', fn: extract }, { sep: 1 },
          { text: 'Открыть папку в командной строке', fn: function () { D.open('term', { cwd: path }); } }, { text: 'Занятое место в этой папке', fn: function () { D.open('du', { path: path }); } }, { text: 'Корзина', fn: function () { D.open('trash'); } }]);
      }, { icon: 'list' }), fileInput));
    var split = h('div', { cls: 'split' }, h('div', { cls: 'side' }, places), tbl);
    win.body.appendChild(split);
    win.onArgs = function (x) { if (x.path) go(x.path); };
    win.canClose = null;
    go(a.path || '/var/www').catch(function () { return go('/'); });
    win.every(15000, function () { if (!searchMode && !D.clip) { /* тихое обновление */ D.get('files/list', { path: path }).then(function (d) { if (d.path === path && !searchMode) { items = d.items; space = d.space || {}; tbl.set(items, true); updateButtons(); } }).catch(function () { }); } }, false);
  } });

  /* ── Свойства и права ──────────────────────────────────────────────────── */
  D.app({ id: 'props', fit: true, title: 'Свойства', icon: 'props', w: 520, h: 560, open: function (win, a) {
    var p = a.path, st = null;
    var boxInfo = h('div', { cls: 'pad' }), boxPerm = h('div', { cls: 'pad' });
    var tabs = D.tabs([{ id: 'g', title: 'Общие', render: function (pane) { pane.appendChild(boxInfo); } }, { id: 'p', title: 'Права доступа', render: function (pane) { pane.appendChild(boxPerm); } }]);
    win.body.appendChild(tabs);
    win.setTitle('Свойства: ' + base(p));
    D.get('files/stat', { path: p }).then(function (s) {
      st = s;
      boxInfo.appendChild(h('div', { style: { display: 'flex', gap: '12px', alignItems: 'center', marginBottom: '10px' } }, D.ico(kind(s), ''), h('b', { text: s.name })));
      boxInfo.firstChild.firstChild.style.cssText = 'width:40px;height:40px';
      boxInfo.appendChild(D.kv([['Путь', s.path], ['Тип', s.type === 'dir' ? 'Папка' : s.link ? 'Ссылка' : s.mime || 'Файл'], s.link ? ['Ссылка на', s.target] : null,
        ['Размер', s.type === 'dir' ? D.bytes(s.size) + (s.complete ? '' : ' (подсчёт неполный)') + ', файлов: ' + D.num(s.files) + ', папок: ' + D.num(s.dirs) : D.bytes(s.size) + ' (' + D.num(s.size) + ' байт)'],
        ['Изменён', D.dt(s.mtime)], ['Доступ', D.dt(s.atime)], ['Создан/изменён inode', D.dt(s.ctime)], ['Владелец', s.user + ':' + s.group], ['Права', s.mode + ' (' + s.perm + ')'], ['inode', s.inode], ['Жёстких ссылок', s.links]]));
      buildPerm();
    }).catch(function (e) { D.fail(e); win.close(); });
    function buildPerm() {
      var m = parseInt(st.perm, 8), cells = {}, oct = h('input', { type: 'text', value: st.perm.slice(1), style: { width: '70px' }, maxlength: 4 });
      var rows = [['Владелец', 6], ['Группа', 3], ['Остальные', 0]], names = ['Чтение', 'Запись', 'Выполнение / вход'];
      var tb = h('table', { cls: 'perm' }, h('tr', null, h('th'), names.map(function (n) { return h('th', { text: n }); })));
      rows.forEach(function (r) {
        var tr = h('tr', null, h('td', { text: r[0], style: { textAlign: 'left' } }));
        [4, 2, 1].forEach(function (bit, i) {
          var c = h('input', { type: 'checkbox', checked: !!(m & (bit << r[1])), on: { change: function () { sync(); } } }); cells[r[1] + ':' + bit] = c; tr.appendChild(h('td', null, c));
        });
        tb.appendChild(tr);
      });
      function sync() { var v = 0; for (var k in cells) { var q = k.split(':'); if (cells[k].checked) v |= (+q[1]) << (+q[0]); } oct.value = (m & 0o7000 ? (m >> 9 & 7) : '') + v.toString(8).padStart(3, '0'); }
      oct.addEventListener('input', function () { var v = parseInt(oct.value, 8); if (!isNaN(v)) for (var k in cells) { var q = k.split(':'); cells[k].checked = !!(v & ((+q[1]) << (+q[0]))); } });
      var user = h('input', { type: 'text', value: st.user, style: { width: '140px' } }), group = h('input', { type: 'text', value: st.group, style: { width: '140px' } });
      var rec = h('input', { type: 'checkbox' }), recOwn = h('input', { type: 'checkbox' }), noexec = h('input', { type: 'checkbox' });
      boxPerm.appendChild(D.group('Права', [tb, h('div', { cls: 'row' }, h('label', { text: 'Числом (8-ричное):' }), oct, h('span', { cls: 'dim tiny', text: 'например 644 для файла, 755 для папки или программы' })),
        st.type === 'dir' ? [h('label', { cls: 'chk' }, rec, 'Применить ко всему содержимому папки'), h('label', { cls: 'chk' }, noexec, 'Файлам внутри убрать право на выполнение')] : null,
        h('div', { cls: 'row' }, D.btn('Применить права', function () {
          var go = function () { D.post('files/chmod', { paths: [st.path], mode: oct.value, recursive: rec.checked, dirs_exec: noexec.checked }).then(function (r) { D.toast('Права изменены: ' + r.count); if (a.onDone) a.onDone(); }).catch(D.fail); };
          if (rec.checked) D.confirm('Изменить права у всего содержимого «' + st.name + '»? Это нельзя отменить одним действием.', { danger: true, ok: 'Применить' }).then(function (ok) { if (ok) go(); }); else go();
        }, { primary: true }))]));
      boxPerm.appendChild(D.group('Владелец', [h('div', { cls: 'row' }, h('label', { text: 'Пользователь:' }), user), h('div', { cls: 'row' }, h('label', { text: 'Группа:' }), group),
        st.type === 'dir' ? h('label', { cls: 'chk' }, recOwn, 'Применить ко всему содержимому папки') : null,
        h('div', { cls: 'row' }, D.btn('Сменить владельца', function () { D.post('files/chown', { paths: [st.path], user: user.value.trim(), group: group.value.trim(), recursive: recOwn.checked }).then(function (r) { D.toast('Владелец изменён: ' + r.count); if (a.onDone) a.onDone(); }).catch(D.fail); }, { primary: true }))]));
      boxPerm.appendChild(h('div', { cls: 'dim tiny', text: 'Права для отдельных людей и сложные случаи удобнее настраивать в программе VPS STK (раздел «Права на папки»), если она установлена.' }));
    }
  } });

  /* ── Блокнот ───────────────────────────────────────────────────────────── */
  D.app({ id: 'editor', title: 'Блокнот', icon: 'text', w: 860, h: 580, open: function (win, a) {
    var p = a.path, mtime = null, orig = '', ta = h('textarea', { cls: 'editor', spellcheck: 'false', wrap: 'off', autocapitalize: 'none' }), dirty = false, ro = false;
    var saveB = D.btn('Сохранить', save, { icon: 'save', primary: true });
    var wrapB = D.btn('Перенос строк', function () { ta.classList.toggle('wrap'); ta.setAttribute('wrap', ta.classList.contains('wrap') ? 'soft' : 'off'); }, { icon: 'text' });
    win.body.appendChild(D.toolbar(saveB, D.btn('Перечитать', function () { if (!dirty) load(); else D.confirm('Несохранённые изменения будут потеряны. Перечитать файл?', { danger: true }).then(function (ok) { if (ok) load(); }); }, { icon: 'refresh' }), D.sep(),
      D.btn('Найти', find, { icon: 'search' }), D.btn('К строке', function () { D.prompt({ title: 'Перейти к строке', label: 'Номер строки:' }).then(function (v) { if (v) goLine(parseInt(v, 10)); }); }), wrapB, D.sep(), D.btn('Скачать', function () { var l = h('a', { href: D.url('files/download', { path: p }), download: base(p) }); document.body.appendChild(l); l.click(); l.remove(); }, { icon: 'download' })));
    win.body.appendChild(ta);
    function title() { win.setTitle((dirty ? '* ' : '') + base(p) + ' — Блокнот'); }
    function stat() { var v = ta.value, ln = v.split('\n').length; win.status([p, 'Строк: ' + D.num(ln), 'Символов: ' + D.num(v.length), ro ? 'Только чтение' : dirty ? 'Изменён' : 'Сохранён']); }
    function load() {
      D.get('files/read', { path: p }).then(function (r) {
        if (r.binary) { D.alert('Это двоичный файл' + (r.note ? ' (' + r.note + ')' : '') + ': в текстовом редакторе его открыть нельзя. Его можно скачать.', base(p), 'info'); win.close(); return; }
        ta.value = r.content; orig = r.content; mtime = r.mtime; ro = !r.writable; ta.readOnly = ro; saveB.disabled = ro; dirty = false; title(); stat();
      }).catch(function (e) { D.fail(e); win.close(); });
    }
    function save(force) {
      D.post('files/write', { path: p, content: ta.value, expect_mtime: mtime, force: force === true }).then(function (r) { mtime = r.mtime; orig = ta.value; dirty = false; title(); stat(); D.toast('Сохранено'); })
        .catch(function (e) { if (e.status === 409) D.confirm(e.message + '\n\nСохранить поверх изменений на сервере?', { danger: true, ok: 'Сохранить принудительно' }).then(function (ok) { if (ok) save(true); }); else D.fail(e); });
    }
    function find() {
      D.prompt({ title: 'Найти', label: 'Текст:', value: win._q || '' }).then(function (v) {
        if (!v) return; win._q = v; var from = ta.selectionEnd, i = ta.value.indexOf(v, from); if (i < 0) i = ta.value.indexOf(v);
        if (i < 0) return D.toast('Не найдено'); ta.focus(); ta.setSelectionRange(i, i + v.length);
        var line = ta.value.slice(0, i).split('\n').length; ta.scrollTop = Math.max(0, (line - 4) * 19);
      });
    }
    function goLine(n) { var lines = ta.value.split('\n'), pos = 0; for (var i = 0; i < Math.min(n - 1, lines.length - 1); i++) pos += lines[i].length + 1; ta.focus(); ta.setSelectionRange(pos, pos); ta.scrollTop = Math.max(0, (n - 4) * 19); }
    ta.addEventListener('input', function () { dirty = ta.value !== orig; title(); stat(); });
    ta.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); if (!ro) save(); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); find(); }
      else if (e.key === 'Tab' && !ro) { e.preventDefault(); var s = ta.selectionStart; ta.setRangeText('    ', s, ta.selectionEnd, 'end'); ta.dispatchEvent(new Event('input')); }
    });
    win.canClose = function () { return dirty ? D.dialog({ title: 'Блокнот', icon: 'question', body: 'Сохранить изменения в «' + base(p) + '»?', cancelValue: 'cancel',
      buttons: [{ text: 'Сохранить', value: 'save', primary: true }, { text: 'Не сохранять', value: 'no' }, { text: 'Отмена', value: 'cancel' }] }).then(function (v) {
        if (v === 'no') return true; if (v === 'save') return D.post('files/write', { path: p, content: ta.value, expect_mtime: mtime }).then(function () { return true; }, function (e) { D.fail(e); return false; }); return false; }) : true; };
    load();
  } });

  /* ── Корзина ───────────────────────────────────────────────────────────── */
  D.app({ id: 'trash', title: 'Корзина', icon: 'trash', w: 720, h: 440, single: true, desk: true, menu: 'left', desc: 'Удалённые файлы', open: function (win) {
    var rest, drop;
    var tbl = D.table({ multi: true, checkbox: true, rowKey: function (r) { return r.id; }, empty: 'Корзина пуста', sort: 'ts', desc: true, onSelect: function (s) { rest.disabled = drop.disabled = !s.length; },
      cols: [{ key: 'name', title: 'Имя', render: function (r) { return h('span', null, D.ico(r.dir ? 'folder' : 'file'), r.name); } }, { key: 'orig', title: 'Откуда удалён' }, { key: 'size', title: 'Размер', align: 'r', render: function (r) { return D.bytes(r.size); } }, { key: 'ts', title: 'Когда', render: function (r) { return D.dt(r.ts); } }] });
    rest = D.btn('Восстановить', function () { each(tbl.sel(), 'files/trash_restore', 'Восстановлено'); }, { icon: 'up', disabled: true });
    drop = D.btn('Удалить насовсем', function () { D.confirm('Удалить выбранное без возможности восстановления?', { danger: true }).then(function (ok) { if (ok) each(tbl.sel(), 'files/trash_empty', 'Удалено'); }); }, { icon: 'del', disabled: true, danger: true });
    function each(s, ep, msg) { Promise.all(s.map(function (r) { return D.post(ep, { id: r.id }); })).then(function () { D.toast(msg + ': ' + s.length); load(); }).catch(D.fail); }
    win.body.appendChild(D.toolbar(rest, drop, D.sp(), D.btn('Очистить корзину', function () { D.confirm('Удалить из корзины всё безвозвратно?', { danger: true, ok: 'Очистить' }).then(function (ok) { if (ok) D.post('files/trash_empty', {}).then(load).catch(D.fail); }); }, { icon: 'trash', danger: true })));
    win.body.appendChild(tbl);
    function load() { D.get('files/trash').then(function (d) { tbl.set(d.items); win.status(['Элементов: ' + d.items.length, 'Занято: ' + D.bytes(d.items.reduce(function (t, x) { return t + x.size; }, 0))]); }).catch(D.fail); }
    load();
  } });

  /* ── Занятое место ─────────────────────────────────────────────────────── */
  D.app({ id: 'du', title: 'Занятое место', icon: 'chart', w: 640, h: 500, open: function (win, a) {
    var path = a.path || '/', box = h('div', { cls: 'content plain pad' });
    win.body.appendChild(D.toolbar(D.btn('Вверх', function () { if (path !== '/') load(dirname(path)); }, { icon: 'up' }), D.btn('Обновить', function () { load(path); }, { icon: 'refresh' }), D.btn('Открыть в проводнике', function () { D.open('files', { path: path }); }, { icon: 'folder' })));
    win.body.appendChild(box);
    function load(p) {
      path = p; win.setTitle('Занятое место: ' + p); D.clear(box).appendChild(h('div', { cls: 'dim', text: 'Считаю…' }));
      D.get('files/du', { path: p }).then(function (d) {
        D.clear(box); var max = d.items.length ? d.items[0].size : 1;
        box.appendChild(h('div', { style: { marginBottom: '8px' }, text: 'Всего в «' + p + '»: ' + D.bytes(d.total) }));
        d.items.forEach(function (i) {
          box.appendChild(h('div', { style: { margin: '5px 0', cursor: 'pointer' }, title: 'Двойное нажатие: заглянуть внутрь', on: { dblclick: function () { load(i.path); }, click: function () { if (D.mobile()) load(i.path); } } }, h('div', { text: i.name + '  ' + D.bytes(i.size), style: { fontSize: '12px' } }), D.bar(100 * i.size / (max || 1), Math.round(100 * i.size / (d.total || 1)) + '%')));
        });
        win.status(['Показаны крупнейшие вложенные элементы', 'Только этот раздел диска']);
      }).catch(function (e) { D.fail(e); D.clear(box); });
    }
    load(path);
  } });
})();
