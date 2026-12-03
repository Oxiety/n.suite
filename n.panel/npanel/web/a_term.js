/* Командная строка и окно задания (живой вывод apt и других долгих команд). */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;
  var ANSI = /\x1b\[[0-9;?]*[ -\/]*[@-~]|\x1b\][^\x07]*\x07|\r(?!\n)/g;

  /* Читает вывод задания и дописывает в pre; возвращает объект с методами stop() и promise done. */
  D.stream = function (win, pre, id, onText) {
    var pos = 0, stopped = false, timer = null, r = {};
    r.done = new Promise(function (resolve) {
      function tick() {
        if (stopped) return;
        D.get('shell/poll', { id: id, since: pos }).then(function (d) {
          if (d.text) {
            var near = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 60;
            pre.appendChild(document.createTextNode(d.text.replace(ANSI, '')));
            if (pre.textContent.length > 600000) pre.firstChild.textContent = pre.firstChild.textContent.slice(-300000);
            if (near) pre.scrollTop = pre.scrollHeight;
            if (onText) onText(d);
          }
          pos = d.next;
          if (d.done) { resolve(d); return; }
          timer = setTimeout(tick, 300);
        }).catch(function (e) { D.fail(e); resolve({ done: true, code: -1, error: e.message }); });
      }
      tick();
    });
    r.stop = function () { stopped = true; clearTimeout(timer); };
    win.closers.push(r.stop);
    return r;
  };

  D.app({ id: 'job', title: 'Задание', icon: 'run', w: 760, h: 460, open: function (win, a) {
    var pre = h('pre', { cls: 'out' }), id = a.id;
    win.setTitle(a.title || 'Задание');
    var stop = D.btn('Остановить', function () { D.post('shell/stop', { id: id }).catch(D.fail); }, { icon: 'stop', danger: true });
    win.body.appendChild(D.toolbar(stop, D.btn('Копировать', function () { if (navigator.clipboard) navigator.clipboard.writeText(pre.textContent); D.toast('Скопировано'); }, { icon: 'copy' })));
    win.body.appendChild(pre);
    win.status(['Выполняется…']);
    D.stream(win, pre, id).done.then(function (d) {
      stop.disabled = true;
      win.status([d.killed ? 'Остановлено' : d.code === 0 ? 'Завершено успешно' : 'Завершено с кодом ' + d.code, 'Время: ' + d.elapsed + ' с']);
      if (a.onDone) a.onDone(d);
    });
  } });

  D.app({ id: 'term', title: 'Командная строка', icon: 'terminal', w: 800, h: 520, desk: true, menu: 'left', desc: 'Выполнение команд на сервере', open: function (win, a) {
    var cwd = a.cwd || '/root', hist = [], hi = -1, cur = null;
    var pre = h('pre', { cls: 'out' }), prompt = h('span', { text: '' });
    var inp = h('input', { type: 'text', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', placeholder: 'Введите команду и нажмите Enter', enterkeyhint: 'send' });
    var stopBtn = D.btn('Стоп', function () { if (cur) D.post('shell/stop', { id: cur }).catch(D.fail); }, { icon: 'stop', disabled: true, danger: true });
    var quick = h('select', { title: 'Готовые команды', on: { change: function () { if (quick.value) { inp.value = quick.value; quick.selectedIndex = 0; inp.focus(); } } } }, h('option', { value: '', text: 'Готовые команды…' }),
      [['Место на дисках', 'df -hT -x tmpfs -x devtmpfs'], ['Память', 'free -h'], ['Нагрузка и процессы', 'top -bn1 | head -25'], ['Слушающие порты', 'ss -tulpn'], ['Упавшие службы', 'systemctl --failed --no-pager'],
        ['Журнал, последние 50', 'journalctl -n 50 --no-pager'], ['Сетевые адреса', 'ip -br a'], ['Кто вошёл', 'who -a'], ['Последние входы', 'last -n 15'], ['Обновления', 'apt list --upgradable 2>/dev/null'],
        ['Крупные папки в /var', 'du -xh /var --max-depth=2 2>/dev/null | sort -rh | head -20'], ['Статус файрвола', 'ufw status verbose']].map(function (x) { return h('option', { value: x[1], text: x[0] }); }));
    win.body.appendChild(D.toolbar(stopBtn, D.btn('Очистить', function () { D.clear(pre); }, { icon: 'refresh' }), D.btn('Папка…', function () { askCwd(); }, { icon: 'folder' }), D.sp(), quick));
    win.body.appendChild(h('div', { cls: 'term' }, pre, h('div', { cls: 'in' }, prompt, inp, D.btn('Выполнить', function () { go(); }, { primary: true }))));
    win.status(['Команды выполняются от имени администратора. Интерактивные программы (nano, top, less) здесь не работают.']);
    function setCwd(p) { cwd = p; prompt.textContent = cwd + ' #'; win.setTitle('Командная строка: ' + cwd); }
    function askCwd() { D.prompt({ title: 'Рабочая папка', label: 'Команды будут выполняться в этой папке:', value: cwd }).then(function (v) { if (v) run('cd ' + q(v)); }); }
    function q(s) { return "'" + String(s).replace(/'/g, "'\\''") + "'"; }
    function out(text, cls) { var s = h('span', { text: text, style: cls ? { color: cls } : null }); pre.appendChild(s); pre.scrollTop = pre.scrollHeight; }
    var BAD = /^(nano|vi|vim|less|more|man|htop|top|mc|watch|tmux|screen|ssh|python3?|bash|sh)(\s|$)/;
    function go() {
      var c = inp.value.trim();
      if (!c) return;
      if (cur) { D.toast('Дождитесь завершения команды или нажмите «Стоп».'); return; }
      hist.push(c); hi = hist.length; inp.value = '';
      if (c === 'clear' || c === 'cls') { D.clear(pre); return; }
      run(c);
    }
    function run(c) {
      out(cwd + ' # ' + c + '\n', '#7fd0ff');
      var m = c.match(/^cd(?:\s+(.*))?$/);
      var cmd = m ? 'cd ' + (m[1] ? m[1] : '~') + ' && pwd' : c;
      if (BAD.test(c) && !/\|/.test(c) && !/(-bn1|--help|-V|--version|-c\s)/.test(c)) out('Подсказка: интерактивные программы здесь не работают. Для правки файлов используйте Проводник (Правка), для top: top -bn1.\n', '#ffd166');
      D.post('shell/run', { cmd: cmd, cwd: cwd }).then(function (r) {
        cur = r.id; stopBtn.disabled = false;
        var buf = '';
        var s = D.stream(win, pre, r.id, function (d) { buf += d.text; });
        s.done.then(function (d) {
          cur = null; stopBtn.disabled = true;
          if (m && d.code === 0) { var np = buf.trim().split('\n').pop(); if (np && np[0] === '/') { setCwd(np); out('', ''); } }
          if (d.killed) out('[остановлено]\n', '#ffd166'); else if (d.code !== 0 && !(m && d.code === 0)) out('[код выхода ' + d.code + ']\n', '#ff6b6b');
          pre.scrollTop = pre.scrollHeight; inp.focus();
        });
      }).catch(function (e) { D.fail(e); cur = null; });
    }
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') go();
      else if (e.key === 'ArrowUp') { e.preventDefault(); if (hi > 0) inp.value = hist[--hi]; }
      else if (e.key === 'ArrowDown') { e.preventDefault(); if (hi < hist.length - 1) inp.value = hist[++hi]; else { hi = hist.length; inp.value = ''; } }
      else if (e.key === 'c' && e.ctrlKey && cur) { D.post('shell/stop', { id: cur }).catch(D.fail); }
      else if (e.key === 'l' && e.ctrlKey) { e.preventDefault(); D.clear(pre); }
    });
    pre.addEventListener('click', function () { if (!window.getSelection().toString()) inp.focus(); });
    win.onArgs = function (x) { if (x.cwd) setCwd(x.cwd); if (x.cmd) { inp.value = x.cmd; inp.focus(); } };
    setCwd(cwd);
    out('n.panel: командная строка. Для папки по умолчанию используется ' + cwd + '.\n', '#9a9a9a');
    inp.focus();
  } });
})();
