/* Вход (ключ SSH или пароль) и слежение за сеансом: простой, закрытие вкладки. */
(function () {
  'use strict';
  var D = window.Desk, h = D.h;

  /* ── Ed25519: подпись в браузере (приватный ключ никуда не отправляется) ─────────────────────────── */
  var P = (1n << 255n) - 19n, L = (1n << 252n) + 27742317777372353535851937790883648493n;
  var DD = (((-121665n * inv(121666n)) % P) + P) % P;
  function mod(a, m) { a %= m; return a < 0n ? a + m : a; }
  function pw(b, e, m) { var r = 1n; b = mod(b, m); while (e > 0n) { if (e & 1n) r = r * b % m; b = b * b % m; e >>= 1n; } return r; }
  function inv(x) { return pw(x, P - 2n, P); }
  function add(a, b) {
    var A = mod((a[1] - a[0]) * (b[1] - b[0]), P), B = mod((a[1] + a[0]) * (b[1] + b[0]), P), C = mod(2n * a[3] * b[3] * DD, P), Dv = mod(2n * a[2] * b[2], P);
    var E = B - A, F = Dv - C, G = Dv + C, H = B + A;
    return [mod(E * F, P), mod(G * H, P), mod(F * G, P), mod(E * H, P)];
  }
  function mul(s, pt) { var q = [0n, 1n, 1n, 0n]; while (s > 0n) { if (s & 1n) q = add(q, pt); pt = add(pt, pt); s >>= 1n; } return q; }
  var GY = mod(4n * inv(5n), P), GX;
  (function () {
    var x2 = mod((GY * GY - 1n) * inv(DD * GY * GY + 1n), P), x = pw(x2, (P + 3n) / 8n, P);
    if (mod(x * x - x2, P) !== 0n) x = mod(x * pw(2n, (P - 1n) / 4n, P), P);
    if (x & 1n) x = P - x;
    GX = x;
  })();
  var BASE = [GX, GY, 1n, mod(GX * GY, P)];
  function enc(pt) {
    var zi = inv(pt[2]), x = mod(pt[0] * zi, P), y = mod(pt[1] * zi, P), out = new Uint8Array(32);
    for (var i = 0; i < 32; i++) { out[i] = Number(y & 255n); y >>= 8n; }
    if (x & 1n) out[31] |= 0x80;
    return out;
  }
  function le(bytes) { var n = 0n; for (var i = bytes.length - 1; i >= 0; i--) n = (n << 8n) | BigInt(bytes[i]); return n; }
  function toLe(n, len) { var o = new Uint8Array(len); for (var i = 0; i < len; i++) { o[i] = Number(n & 255n); n >>= 8n; } return o; }
  function cat() { var n = 0, a = arguments, i; for (i = 0; i < a.length; i++) n += a[i].length; var o = new Uint8Array(n), p = 0; for (i = 0; i < a.length; i++) { o.set(a[i], p); p += a[i].length; } return o; }
  function sha512(b) { return crypto.subtle.digest('SHA-512', b).then(function (x) { return new Uint8Array(x); }); }
  function sign(seed, msg) {
    return sha512(seed).then(function (hh) {
      var a = hh.slice(0, 32); a[0] &= 248; a[31] &= 127; a[31] |= 64;
      var an = le(a), A = enc(mul(an, BASE)), prefix = hh.slice(32);
      return sha512(cat(prefix, msg)).then(function (rh) {
        var r = mod(le(rh), L), R = enc(mul(r, BASE));
        return sha512(cat(R, A, msg)).then(function (kh) {
          var S = mod(r + mod(le(kh), L) * an, L);
          return cat(R, toLe(S, 32));
        });
      });
    });
  }

  /* ── разбор приватного ключа OpenSSH ───────────────────────────────────────────────────────────── */
  function seedFrom(text) {
    var m = /-----BEGIN OPENSSH PRIVATE KEY-----([\s\S]+?)-----END OPENSSH PRIVATE KEY-----/.exec(text);
    if (!m) throw new Error('Это не приватный ключ OpenSSH. Нужен файл вида id_ed25519 (начинается с «-----BEGIN OPENSSH PRIVATE KEY-----»), а не файл с .pub.');
    var raw; try { raw = atob(m[1].replace(/\s+/g, '')); } catch (e) { throw new Error('Файл ключа повреждён.'); }
    var b = new Uint8Array(raw.length); for (var i = 0; i < raw.length; i++) b[i] = raw.charCodeAt(i);
    var p = 0, td = new TextDecoder();
    function u32() { var v = (b[p] * 16777216) + (b[p + 1] << 16) + (b[p + 2] << 8) + b[p + 3]; p += 4; return v; }
    function str() { var n = u32(); if (p + n > b.length) throw new Error('Файл ключа повреждён.'); var s = b.slice(p, p + n); p += n; return s; }
    if (td.decode(b.slice(0, 14)) !== 'openssh-key-v1') throw new Error('Файл ключа повреждён.');
    p = 15;
    var cipher = td.decode(str()); str(); str();
    if (cipher !== 'none') throw new Error('Ключ защищён парольной фразой, такие ключи панель не открывает. Создайте отдельный ключ без пароля для панели: ssh-keygen -t ed25519 -N "" -f panel_key');
    if (u32() !== 1) throw new Error('В файле должен быть один ключ.');
    str();
    var priv = str(); p = 0; b = priv;
    var c1 = u32(), c2 = u32(); if (c1 !== c2) throw new Error('Файл ключа повреждён.');
    if (td.decode(str()) !== 'ssh-ed25519') throw new Error('Поддерживаются только ключи Ed25519: ssh-keygen -t ed25519');
    str(); var sec = str();
    if (sec.length !== 64) throw new Error('Файл ключа повреждён.');
    return sec.slice(0, 32);
  }
  function readFile(f) {
    return new Promise(function (ok, bad) { var r = new FileReader(); r.onload = function () { ok(String(r.result)); }; r.onerror = function () { bad(new Error('Не удалось прочитать файл.')); }; r.readAsText(f); });
  }
  function b64(u8) { var s = ''; for (var i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]); return btoa(s); }

  /* ── окно входа ────────────────────────────────────────────────────────────────────────────────── */
  function done(box, r) {
    D.csrf = r.csrf; D.user = r.user;
    return D.get('session', { open: 1 }).then(function (s) { D.host = s.hostname || ''; D.idle = s.idle; box.classList.remove('on'); D.start(); });
  }
  D.showLogin = function (msg, setup) {
    D.user = '';
    var box = document.getElementById('login'); D.clear(box);
    var saved = ''; try { saved = localStorage.getItem('npanel_user') || ''; } catch (e) { }
    var u = h('input', { type: 'text', autocomplete: 'username', placeholder: 'Имя', autocapitalize: 'none', spellcheck: 'false', value: saved });
    var err = h('div', { cls: 'err', text: msg || '' });
    var themeSel = h('select', { on: { change: function () { D.setTheme(themeSel.value, true); } } },
      [['nui', 'Фирменная n.ui'], ['xp', 'Windows XP'], ['classic', 'Классика (98)']].map(function (t) { return h('option', { value: t[0], text: t[1], selected: D.theme === t[0] }); }));
    var about = h('div', { cls: 'dim tiny', text: 'n.panel — веб-панель управления сервером из набора n.suite: файлы, службы, процессы, терминал, журналы, пользователи, сеть, обновления, резервные копии. Вход по SSH-ключу: ключ остаётся в браузере.' });
    var ver = h('div', { cls: 'dim tiny' });
    var file = h('input', { type: 'file', style: { display: 'none' } }), fname = h('span', { cls: 'dim', text: 'файл не выбран' });
    var pick = h('button', { cls: 'btn', text: 'Выбрать файл ключа…', on: { click: function () { file.click(); } } });
    file.addEventListener('change', function () { fname.textContent = file.files[0] ? file.files[0].name : 'файл не выбран'; });
    var pass = h('input', { type: 'password', autocomplete: 'current-password', placeholder: 'Пароль' });
    var mode = 'key', methods = { key: true, password: true };
    var keyBox = h('div', null, h('label', { text: 'Приватный ключ SSH (Ed25519)' }), h('div', { cls: 'row' }, pick, fname), file,
      h('div', { cls: 'dim tiny', text: 'Ключ читается и подписывает запрос в вашем браузере. На сервер он не отправляется и нигде не сохраняется.' }));
    var passBox = h('div', null, h('label', { text: 'Пароль' }), pass);
    var tabKey = h('button', { cls: 'btn', text: 'Ключ SSH', on: { click: function () { setMode('key'); } } });
    var tabPass = h('button', { cls: 'btn', text: 'Пароль', on: { click: function () { setMode('password'); } } });
    var btn = h('button', { cls: 'btn primary', text: 'Войти', on: { click: go } });
    var warn = h('div', { cls: 'err', text: window.isSecureContext ? '' : 'Страница открыта без HTTPS, подпись ключом недоступна. Откройте панель по адресу, начинающемуся с https://' });
    function setMode(m) {
      mode = m; keyBox.style.display = m === 'key' ? '' : 'none'; passBox.style.display = m === 'key' ? 'none' : '';
      tabKey.style.fontWeight = m === 'key' ? '700' : ''; tabPass.style.fontWeight = m === 'password' ? '700' : '';
      var both = methods.key && methods.password; tabKey.style.display = both ? '' : 'none'; tabPass.style.display = both ? '' : 'none';
    }
    function fail(e) { err.textContent = e.message || String(e); pass.value = ''; }
    function go() {
      err.textContent = ''; var name = u.value.trim();
      if (!name) { err.textContent = 'Введите имя.'; return; }
      btn.disabled = true;
      var p;
      if (mode === 'password') {
        p = D.req('POST', '/api/login', { user: name, password: pass.value });
      } else {
        if (!file.files[0]) { err.textContent = 'Выберите файл приватного ключа.'; btn.disabled = false; return; }
        if (!window.isSecureContext || !window.crypto || !crypto.subtle) { err.textContent = 'Нужен HTTPS: откройте панель по адресу https://…'; btn.disabled = false; return; }
        p = readFile(file.files[0]).then(seedFrom).then(function (seed) {
          return D.get('challenge').then(function (c) {
            return sign(seed, new TextEncoder().encode('n.panel login v1\n' + name + '\n' + c.nonce)).then(function (sig) {
              seed.fill(0);
              return D.req('POST', '/api/keylogin', { user: name, nonce: c.nonce, sig: b64(sig) });
            });
          });
        });
      }
      p.then(function (r) { try { localStorage.setItem('npanel_user', name); } catch (e) { } file.value = ''; return done(box, r); }).catch(fail).then(function () { btn.disabled = false; });
    }
    [u, pass].forEach(function (i) { i.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); }); });
    box.appendChild(h('div', { cls: 'dlg' }, h('div', { cls: 'lg-h' }, D.ico('logo'), h('div', null, h('div', { text: 'n.panel' }), h('div', { cls: 'tiny', text: 'Управление сервером', style: { fontWeight: 400 } }))),
      h('div', { cls: 'lg-b' }, setup ? h('div', { text: 'Учётных записей пока нет. Создайте первую командой на сервере:\nsudo npanel passwd ИМЯ', style: { whiteSpace: 'pre-wrap', background: '#fff8d6', color: '#222', padding: '8px', border: '1px solid #cdb' } }) : null,
        h('label', { text: 'Имя' }), u, h('div', { cls: 'row' }, tabKey, tabPass), keyBox, passBox, warn, err,
        h('div', { cls: 'row', style: { justifyContent: 'space-between' } }, h('div', { cls: 'row' }, h('label', { text: 'Тема' }), themeSel), btn), h('hr'), about, ver)));
    box.classList.add('on');
    D.wins.slice().forEach(function (w) { w.close(); });
    setMode('key');
    D.get('session').then(function (s) { if (s.version) ver.textContent = 'Версия ' + s.version; methods = s.methods || methods; if (!methods.key) mode = 'password'; setMode(methods.key ? 'key' : 'password'); (u.value ? (mode === 'key' ? pick : pass) : u).focus(); }).catch(function () { });
  };

  /* ── слежение за сеансом ───────────────────────────────────────────────────────────────────────── */
  var on = false, lastInput = 0, lastTouch = 0, warned = false;
  function beat() { if (D.user) D.get('beat').catch(function () { }); }
  D.keepalive = function () {
    lastInput = Date.now(); lastTouch = lastInput; warned = false;
    if (on) return; on = true;
    ['pointerdown', 'keydown', 'wheel', 'touchstart'].forEach(function (ev) {
      document.addEventListener(ev, function () { lastInput = Date.now(); warned = false; }, { passive: true, capture: true });
    });
    setInterval(function () {
      if (!D.user) return;
      var idle = (D.idle || 600) * 1000, now = Date.now(), left = idle - (now - lastInput);
      if (lastInput > lastTouch && now - lastTouch > 10000) { lastTouch = now; D.post('touch').catch(function () { }); }
      if (left <= 0) { D.showLogin('Сеанс завершён: больше ' + Math.round(idle / 60000) + ' мин без действий. Войдите снова.'); return; }
      if (left <= 60000 && !warned) { warned = true; D.toast('Сеанс завершится меньше чем через минуту без действий.', 'bad'); }
    }, 5000);
    // «пульс» из фонового потока: вкладка в фоне не замедляет его так, как обычные таймеры
    var worker = null;
    try { worker = new Worker(URL.createObjectURL(new Blob(['setInterval(function(){postMessage(1)},10000)']))); worker.onmessage = beat; } catch (e) { worker = null; }
    if (!worker) setInterval(beat, 10000);
    window.addEventListener('pagehide', function () { if (D.user && navigator.sendBeacon) navigator.sendBeacon('/api/beat'); });
  };
})();
