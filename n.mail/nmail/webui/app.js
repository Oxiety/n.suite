/* n.mail — веб-клиент. Без фреймворков и сборки. Весь текст писем выводится через textContent/DOM — не через innerHTML. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const S = { me: null, folders: [], folder: "inbox", msgs: [], total: 0, cur: null, mode: "html", images: false, draft: null };
  const TITLES = { inbox: "Входящие", sent: "Отправленные", junk: "Спам", trash: "Корзина" };
  const ICONS = { inbox: "▣", sent: "➤", junk: "", trash: "✕" };

  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
    }
    for (const c of kids) if (c != null) e.append(c);
    return e;
  }

  // ——— сеть ———
  async function api(path, opts = {}) {
    const o = { credentials: "same-origin", headers: { "X-NMail": "1" }, ...opts };
    if (opts.json !== undefined) { o.method = "POST"; o.body = JSON.stringify(opts.json); o.headers["Content-Type"] = "application/json"; delete o.json; }
    let r;
    try { r = await fetch(path, o); } catch (e) { throw new Error("Нет связи с сервером. Проверьте подключение к сети."); }
    let d = {};
    try { d = await r.json(); } catch (e) { /* не JSON */ }
    if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error(d.error || "Нужно войти."); }
    if (!r.ok) throw new Error(d.error || ("Ошибка " + r.status));
    return d;
  }

  let toastT = 0;
  function toast(text, bad) {
    const t = $("toast"); t.textContent = text; t.className = "show" + (bad ? " bad" : "");
    clearTimeout(toastT); toastT = setTimeout(() => { t.className = ""; }, bad ? 5200 : 2600);
  }

  // ——— форматирование ———
  function fmtDate(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000), n = new Date();
    if (d.toDateString() === n.toDateString()) return d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    if (d.getFullYear() === n.getFullYear()) return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" }).replace(".", "");
    return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit" });
  }
  const fmtFull = (ts, raw) => ts ? new Date(ts * 1000).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" }) : (raw || "");
  function fmtSize(n) { return n < 1024 ? n + " Б" : n < 1048576 ? (n / 1024).toFixed(0) + " КБ" : (n / 1048576).toFixed(1) + " МБ"; }

  // ——— вход / выход ———
  function showLogin() {
    S.me = null; $("app").hidden = true; $("compose").hidden = true; $("login").hidden = false;
    $("l-pass").value = ""; $("l-user").focus();
  }
  async function showApp() {
    $("login").hidden = true; $("app").hidden = false;
    $("who").textContent = S.me.address;
    await Promise.all([loadFolders(), loadList(false)]);
  }
  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault(); $("l-err").textContent = ""; $("l-go").disabled = true;
    try {
      await api("/api/login", { json: { user: $("l-user").value, password: $("l-pass").value } });
      S.me = await api("/api/me"); $("l-pass").value = ""; await showApp();
    } catch (e) { $("l-err").textContent = e.message; $("l-pass").select(); }
    finally { $("l-go").disabled = false; }
  });
  $("b-logout").addEventListener("click", async () => { try { await api("/api/logout", { json: {} }); } catch (e) { /* ok */ } showLogin(); });

  // ——— папки и список ———
  async function loadFolders() {
    try { S.folders = (await api("/api/folders")).folders; } catch (e) { return; }
    const nav = $("folders"); nav.replaceChildren();
    for (const f of S.folders) {
      const b = el("button", { class: "folder" + (f.role === S.folder ? " on" : ""), "data-role": f.role, onclick: () => openFolder(f.role) },
        el("span", { class: "ico", text: ICONS[f.role] || "•" }), el("span", { text: f.title }),
        f.unseen && f.role !== "trash" ? el("span", { class: "badge", text: String(f.unseen) }) : null);
      nav.append(b);
    }
    const f = S.folders.find((x) => x.role === "inbox");
    document.title = (f && f.unseen ? "(" + f.unseen + ") " : "") + "n.mail";
  }
  function openFolder(role) {
    S.folder = role; S.cur = null; showEmpty(); document.body.className = "v-list";
    $("list-title").textContent = TITLES[role]; loadFolders(); loadList(false);
  }
  async function loadList(append) {
    const list = $("list"), offset = append ? S.msgs.length : 0;
    if (!append) { list.replaceChildren(el("div", { class: "note", text: "Загрузка" })); S.msgs = []; }
    let d;
    try { d = await api("/api/messages?folder=" + S.folder + "&offset=" + offset); }
    catch (e) { if (!append) list.replaceChildren(el("div", { class: "note", text: e.message })); return; }
    S.msgs = append ? S.msgs.concat(d.messages) : d.messages; S.total = d.total;
    renderList();
  }
  function renderList() {
    const list = $("list"); list.replaceChildren();
    if (!S.msgs.length) list.append(el("div", { class: "note", text: "Здесь пусто." }));
    const who = (m) => S.folder === "sent" ? ("Кому: " + (m.to_name || m.to)) : (m.from_name || m.from);
    for (const m of S.msgs) {
      const on = S.cur && S.cur.uid === m.uid;
      list.append(el("button", { class: "row" + (m.seen ? "" : " unread") + (on ? " on" : ""), "data-uid": String(m.uid), role: "listitem", onclick: () => openMsg(m.uid) },
        el("div", { class: "l1" }, el("span", { class: "from", title: who(m), text: who(m) }), el("span", { class: "when", text: (m.attach ? "+ " : "") + fmtDate(m.ts) })),
        el("div", { class: "subj", title: m.subject || "", text: m.subject || "(без темы)" }),
        el("div", { class: "prev", text: m.preview || "" })));
    }
    $("list-count").textContent = S.total ? (S.msgs.length + " из " + S.total) : "";
    $("b-more").hidden = S.msgs.length >= S.total;
  }
  $("b-more").addEventListener("click", () => loadList(true));
  $("b-refresh").addEventListener("click", () => { loadFolders(); loadList(false); });

  // ——— письмо ———
  function showEmpty() { $("msg").hidden = true; $("view-head").hidden = true; $("empty").hidden = false; }
  async function openMsg(uid) {
    S.cur = { uid, folder: S.folder, data: null }; S.images = false;
    for (const r of document.querySelectorAll(".row")) r.classList.toggle("on", r.dataset.uid === String(uid));
    document.body.className = "v-msg";
    let d;
    try { d = await api("/api/message?folder=" + S.folder + "&uid=" + uid); }
    catch (e) { toast(e.message, true); document.body.className = "v-list"; return; }
    if (!S.cur || S.cur.uid !== uid) return;
    S.cur.data = d; S.mode = d.has_html ? "html" : "text";
    const row = S.msgs.find((m) => m.uid === uid);
    if (row && !row.seen) { row.seen = true; loadFolders(); const r = document.querySelector('.row[data-uid="' + uid + '"]'); if (r) r.classList.remove("unread"); }
    renderMsg();
  }
  function linkify(text) {
    const box = document.createDocumentFragment(), re = /https?:\/\/[^\s<>"')\]]+/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      box.append(text.slice(last, m.index));
      box.append(el("a", { href: m[0], target: "_blank", rel: "noopener noreferrer nofollow", text: m[0] }));
      last = m.index + m[0].length;
    }
    box.append(text.slice(last)); return box;
  }
  function renderMsg() {
    const d = S.cur.data; $("empty").hidden = true; $("msg").hidden = false; $("view-head").hidden = false;
    $("m-subj").textContent = d.subject || "(без темы)";
    $("m-from").textContent = d.from; $("m-to").textContent = d.to || "—";
    $("m-cc").textContent = d.cc; $("m-cc").hidden = $("m-cc-t").hidden = !d.cc;
    $("m-date").textContent = fmtFull(d.ts, d.date);
    const at = $("m-atts"); at.replaceChildren();
    for (const a of d.attachments) at.append(el("a", { class: "att", href: "/api/att?folder=" + d.folder + "&uid=" + d.uid + "&i=" + a.i, download: a.name }, a.name, el("small", { text: fmtSize(a.size) })));
    $("mode-html").hidden = !d.has_html; $("mode-html").classList.toggle("on", S.mode === "html"); $("mode-text").classList.toggle("on", S.mode === "text");
    $("b-images").hidden = !(d.has_html && S.mode === "html"); $("b-images").textContent = S.images ? "Скрыть картинки" : "Показать картинки";
    const body = $("m-body"); body.replaceChildren();
    if (S.mode === "html") {
      const f = el("iframe", { title: "Письмо", sandbox: "allow-popups allow-popups-to-escape-sandbox", referrerpolicy: "no-referrer",
        src: "/api/html?folder=" + d.folder + "&uid=" + d.uid + (S.images ? "&img=1" : "") });
      body.append(f);
    } else body.append(el("pre", {}, linkify(d.text || "(пустое письмо)")));
    const inSpam = d.folder === "junk";
    $("b-spam").textContent = inSpam ? "✓ Не спам" : "[!] В спам"; $("b-spam").hidden = d.folder === "sent";
        $("b-del").textContent = d.folder === "trash" ? "✕ Удалить навсегда" : "✕ Удалить";
  }
  $("mode-html").addEventListener("click", () => { S.mode = "html"; renderMsg(); });
  $("mode-text").addEventListener("click", () => { S.mode = "text"; renderMsg(); });
  $("b-images").addEventListener("click", () => { S.images = !S.images; renderMsg(); });
  $("b-back").addEventListener("click", () => { document.body.className = "v-list"; });

  async function act(path, payload, okText) {
    if (!S.cur) return;
    try { await api(path, { json: { folder: S.cur.folder, uid: S.cur.uid, ...payload } }); }
    catch (e) { toast(e.message, true); return false; }
    if (okText) toast(okText); return true;
  }
  function removeCurrent() {
    const i = S.msgs.findIndex((m) => m.uid === S.cur.uid), next = S.msgs[i + 1] || S.msgs[i - 1];
    S.msgs.splice(i, 1); S.total = Math.max(S.total - 1, 0); S.cur = null; showEmpty(); renderList(); loadFolders();
    if (next && window.innerWidth > 860) openMsg(next.uid); else document.body.className = "v-list";
  }
  $("b-del").addEventListener("click", async () => {
    if (!S.cur) return;
    if (S.cur.folder === "trash" && !confirm("Удалить письмо навсегда?")) return;
    const res = await act("/api/delete", {}, S.cur.folder === "trash" ? "Удалено навсегда" : "Перемещено в корзину"); if (res) removeCurrent();
  });
  $("b-spam").addEventListener("click", async () => {
    if (!S.cur) return;
    const toRole = S.cur.folder === "junk" ? "inbox" : "junk";
    if (await act("/api/move", { to: toRole }, toRole === "junk" ? "Отправлено в спам" : "Возвращено во входящие")) removeCurrent();
  });
  $("b-unread").addEventListener("click", async () => {
    if (!S.cur) return;
    if (await act("/api/flag", { seen: false }, "Отмечено непрочитанным")) {
      const m = S.msgs.find((x) => x.uid === S.cur.uid); if (m) m.seen = false; renderList(); loadFolders();
    }
  });

  // ——— новое письмо / ответ ———
  let files = [];
  function openCompose(pre) {
    pre = pre || {}; S.draft = pre; files = [];
    $("c-title").textContent = pre.in_reply_to ? "Ответ" : "Новое письмо";
    $("c-to").value = pre.to || ""; $("c-cc").value = pre.cc || ""; $("c-subj").value = pre.subject || ""; $("c-body").value = pre.body || "";
    $("c-err").textContent = ""; $("c-from").textContent = "от " + S.me.address; renderFiles();
    $("compose").hidden = false;
    (pre.to ? $("c-body") : $("c-to")).focus();
    if (pre.to) $("c-body").setSelectionRange(0, 0);
  }
  function closeCompose(force) {
    const dirty = $("c-body").value.trim() && $("c-body").value !== (S.draft.body || "") || files.length;
    if (!force && dirty && !confirm("Закрыть письмо без отправки?")) return;
    $("compose").hidden = true;
  }
  function renderFiles() {
    const box = $("c-flist"); box.replaceChildren();
    files.forEach((f, i) => box.append(el("span", { class: "fchip" }, f.name + " · " + fmtSize(f.size), el("button", { type: "button", title: "Убрать", onclick: () => { files.splice(i, 1); renderFiles(); } }, "✕"))));
  }
  $("c-files").addEventListener("change", (e) => { for (const f of e.target.files) files.push(f); e.target.value = ""; renderFiles(); });
  $("b-compose").addEventListener("click", () => openCompose());
  $("c-close").addEventListener("click", () => closeCompose());
  $("c-cancel").addEventListener("click", () => closeCompose());
  $("b-reply").addEventListener("click", () => S.cur && S.cur.data && openCompose(S.cur.data.reply));
  $("b-replyall").addEventListener("click", () => S.cur && S.cur.data && openCompose(S.cur.data.reply_all));
  $("c-form").addEventListener("submit", async (ev) => {
    ev.preventDefault(); $("c-err").textContent = "";
    const total = files.reduce((a, f) => a + f.size, 0);
    if (total > S.me.max_mb * 1048576) { $("c-err").textContent = "Вложения больше " + S.me.max_mb + " МБ."; return; }
    if (!$("c-subj").value.trim() && !confirm("Отправить без темы?")) return;
    const fd = new FormData();
    fd.set("to", $("c-to").value); fd.set("cc", $("c-cc").value); fd.set("subject", $("c-subj").value); fd.set("body", $("c-body").value);
    fd.set("in_reply_to", S.draft.in_reply_to || ""); fd.set("references", S.draft.references || "");
    for (const f of files) fd.append("files", f, f.name);
    $("c-send").disabled = true; $("c-send").textContent = "Отправка";
    try {
      const d = await api("/api/send", { method: "POST", body: fd });
      closeCompose(true); toast(d.warnings && d.warnings.length ? d.warnings[0] : "Письмо отправлено", !!(d.warnings && d.warnings.length));
      loadFolders(); if (S.folder === "sent") loadList(false);
    } catch (e) { $("c-err").textContent = e.message; }
    finally { $("c-send").disabled = false; $("c-send").textContent = "Отправить"; }
  });

  // ——— клавиши (работают и в русской раскладке) ———
  const RU = { "о": "j", "л": "k", "к": "r", "в": "d", "с": "c", "г": "u" };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { if (!$("compose").hidden) closeCompose(); else if (document.body.className === "v-msg") document.body.className = "v-list"; return; }
    if (!S.me || e.ctrlKey || e.metaKey || e.altKey || !$("compose").hidden) return;
    const t = e.target.tagName; if (t === "INPUT" || t === "TEXTAREA") return;
    const k = RU[e.key.toLowerCase()] || e.key.toLowerCase();
    const i = S.cur ? S.msgs.findIndex((m) => m.uid === S.cur.uid) : -1;
    if (k === "j" && S.msgs[i + 1]) openMsg(S.msgs[i + 1].uid);
    else if (k === "j" && i < 0 && S.msgs[0]) openMsg(S.msgs[0].uid);
    else if (k === "k" && i > 0) openMsg(S.msgs[i - 1].uid);
    else if (k === "r" && S.cur && S.cur.data) openCompose(S.cur.data.reply);
    else if (k === "d" && S.cur) $("b-del").click();
    else if (k === "c") { e.preventDefault(); openCompose(); }
    else if (k === "u") $("b-refresh").click();
  });

  // ——— автообновление раз в минуту ———
  setInterval(() => { if (S.me && !document.hidden) { loadFolders(); if (!S.cur && S.msgs.length <= S.me.page_size) loadList(false); } }, 60000);

  // ——— старт ———
  (async () => { try { S.me = await api("/api/me"); await showApp(); } catch (e) { showLogin(); } })();
})();
