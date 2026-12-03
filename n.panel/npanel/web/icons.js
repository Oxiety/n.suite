/* Значки: простые SVG-рисунки (viewBox 32x32), эмодзи не используются. */
(function () {
  'use strict';
  var I = {
    logo: '<rect class="lg-c" x="1.5" y="1.5" width="29" height="29" rx="9" fill="#6f55e8"/><path d="M3 11a8 8 0 0 1 8-8h10a8 8 0 0 1 8 8v1C22 9 10 9 3 14z" fill="#fff" opacity=".28"/><path d="M9 23V13.5a1 1 0 0 1 1.7-.7l.3.3c.9-.9 2-1.4 3.3-1.4 2.4 0 3.7 1.5 3.7 4V23h-2.6v-6.2c0-1.2-.6-1.9-1.7-1.9s-1.9.8-1.9 2.1V23z" fill="#fff"/><circle cx="22.5" cy="21.5" r="2.2" fill="#7de3ff"/>',
    computer: '<rect x="3" y="4" width="26" height="18" rx="2" fill="#c9d3e6" stroke="#4a5a7a"/><rect x="5.5" y="6.5" width="21" height="13" fill="#2d6bd6"/><path d="M5.5 6.5h21v5l-21 4z" fill="#6fa4f0" opacity=".6"/><rect x="12" y="23" width="8" height="3" fill="#8a96ad"/><rect x="8" y="26" width="16" height="2.5" rx="1" fill="#6b7790"/>',
    folder: '<path d="M2 8c0-1 .8-2 2-2h8l3 3h13c1 0 2 .8 2 2v14c0 1-.8 2-2 2H4c-1.200 0-2-1-2-2z" fill="#e8b835" stroke="#a37a10"/><path d="M2 13h28v13c0 1-.8 2-2 2H4c-1.200 0-2-1-2-2z" fill="#f7d46a" stroke="#a37a10"/>',
    folderopen: '<path d="M2 7c0-1 .8-2 2-2h8l3 3h11c1 0 2 .8 2 2v3H2z" fill="#d9a82a" stroke="#a37a10"/><path d="M5 13h25l-4 14H2z" fill="#f7d46a" stroke="#a37a10"/>',
    file: '<path d="M7 3h13l6 6v20H7z" fill="#fff" stroke="#6a7385"/><path d="M20 3v6h6" fill="#dfe6f3" stroke="#6a7385"/>',
    text: '<path d="M7 3h13l6 6v20H7z" fill="#fff" stroke="#6a7385"/><path d="M20 3v6h6" fill="#dfe6f3" stroke="#6a7385"/><path d="M10 14h12M10 18h12M10 22h8" stroke="#5a6b8c" stroke-width="1.600"/>',
    image: '<path d="M7 3h13l6 6v20H7z" fill="#fff" stroke="#6a7385"/><path d="M20 3v6h6" fill="#dfe6f3" stroke="#6a7385"/><circle cx="13" cy="15" r="2" fill="#f0b030"/><path d="M9 26l5-6 3 3 3-4 5 7z" fill="#3c963c"/>',
    archive: '<path d="M7 3h13l6 6v20H7z" fill="#f3e3b3" stroke="#8a6d1d"/><path d="M20 3v6h6" fill="#e6cf8c" stroke="#8a6d1d"/><path d="M13 9h3M13 12h3M13 15h3M13 18h3" stroke="#8a6d1d" stroke-width="2"/><rect x="12" y="20" width="5" height="5" fill="#8a6d1d"/>',
    code: '<path d="M7 3h13l6 6v20H7z" fill="#fff" stroke="#6a7385"/><path d="M20 3v6h6" fill="#dfe6f3" stroke="#6a7385"/><path d="M14 15l-3 3 3 3M19 15l3 3-3 3" fill="none" stroke="#2d6bd6" stroke-width="2"/>',
    link: '<path d="M7 3h13l6 6v20H7z" fill="#fff" stroke="#6a7385"/><path d="M12 24l9-9M15 15h6v6" fill="none" stroke="#2d6bd6" stroke-width="2.200"/>',
    terminal: '<rect x="2" y="5" width="28" height="22" rx="2" fill="#111" stroke="#555"/><rect x="2" y="5" width="28" height="4" fill="#4a4a4a"/><path d="M7 14l4 3-4 3M13 21h7" fill="none" stroke="#e8e8e8" stroke-width="2"/>',
    gear: '<path d="M14 2h4l1 4 3 1.500 3.600-2 2.800 2.800-2 3.600L27 15l4 1v4l-4 1-1.500 3 2 3.600-2.800 2.800-3.600-2L18 27l-1 4h-4l-1-4-3-1.500-3.600 2-2.800-2.800 2-3.600L5 20l-4-1v-4l4-1 1.500-3-2-3.600L7.300 4.600l3.600 2L14 5z" transform="scale(.85) translate(3 1)" fill="#9aa5b8" stroke="#4a5568"/><circle cx="16" cy="16" r="4.500" fill="#e8ecf4" stroke="#4a5568"/>',
    users: '<circle cx="11" cy="10" r="4.500" fill="#f2c9a0" stroke="#8a5a2b"/><path d="M2 26c0-6 4-9 9-9s9 3 9 9z" fill="#3b6fd1" stroke="#1d3f8a"/><circle cx="22" cy="12" r="3.800" fill="#f2c9a0" stroke="#8a5a2b"/><path d="M17 19c1.500-.7 3-1 5-1 5 0 8 3 8 8h-9" fill="#4aa04a" stroke="#256025"/>',
    user: '<circle cx="16" cy="10" r="5.500" fill="#f2c9a0" stroke="#8a5a2b"/><path d="M5 28c0-7 5-11 11-11s11 4 11 11z" fill="#3b6fd1" stroke="#1d3f8a"/>',
    network: '<circle cx="16" cy="16" r="13" fill="#4a90e2" stroke="#1d4f91"/><path d="M3 16h26M16 3c-6 5-6 21 0 26M16 3c6 5 6 21 0 26M6 9h20M6 23h20" fill="none" stroke="#cfe3ff" stroke-width="1.200"/>',
    globe: '<circle cx="16" cy="16" r="13" fill="#4a90e2" stroke="#1d4f91"/><path d="M8 10c3-3 7-2 8 1s-4 3-3 6 5 2 4 6M22 8c2 3 5 4 5 8" fill="#58b34a" stroke="#2f7a28"/>',
    shield: '<path d="M16 2l11 4v9c0 8-5 13-11 15C10 28 5 23 5 15V6z" fill="#d94a3a" stroke="#7a1d12"/><path d="M16 2l11 4v9c0 8-5 13-11 15z" fill="#e8705f" opacity=".5"/><path d="M11 16l4 4 7-8" fill="none" stroke="#fff" stroke-width="2.500"/>',
    clock: '<circle cx="16" cy="16" r="13" fill="#fff" stroke="#2f4f8f" stroke-width="2"/><path d="M16 7v9l6 4" fill="none" stroke="#1d2f5a" stroke-width="2.200"/>',
    chart: '<rect x="3" y="3" width="26" height="26" fill="#fff" stroke="#5a6b8c"/><path d="M6 24l5-8 4 4 5-10 6 8" fill="none" stroke="#2da02d" stroke-width="2.200"/><path d="M6 27h20" stroke="#5a6b8c"/>',
    list: '<rect x="4" y="3" width="24" height="26" fill="#fff" stroke="#5a6b8c"/><path d="M8 9h16M8 14h16M8 19h16M8 24h10" stroke="#3b6fd1" stroke-width="2"/>',
    package: '<path d="M16 3l12 5v16l-12 5-12-5V8z" fill="#c99a56" stroke="#7a5420"/><path d="M4 8l12 5 12-5M16 13v16" fill="none" stroke="#7a5420"/><path d="M10 5.500l12 5" stroke="#f6e6b0" stroke-width="2.500"/>',
    power: '<circle cx="16" cy="17" r="12" fill="#d9372a" stroke="#7a1010"/><path d="M16 7v9M10.500 11a8 8 0 1 0 11 0" fill="none" stroke="#fff" stroke-width="2.800" stroke-linecap="round"/>',
    lock: '<rect x="6" y="14" width="20" height="14" rx="2" fill="#e0b030" stroke="#7a5a10"/><path d="M10 14v-4a6 6 0 0 1 12 0v4" fill="none" stroke="#6a6a6a" stroke-width="3"/>',
    trash: '<path d="M7 9h18l-2 19H9z" fill="#cfd6e2" stroke="#4a5568"/><rect x="5" y="6" width="22" height="3" fill="#aab4c6" stroke="#4a5568"/><path d="M13 3h6v3h-6zM12 12v13M16 12v13M20 12v13" stroke="#6a7790" fill="none"/>',
    search: '<circle cx="13" cy="13" r="8" fill="#e8f2ff" stroke="#3b5f9a" stroke-width="2.500"/><path d="M19 19l9 9" stroke="#6a4a1a" stroke-width="4" stroke-linecap="round"/>',
    refresh: '<path d="M26 16a10 10 0 1 1-3-7.200" fill="none" stroke="#2d9a2d" stroke-width="3.500"/><path d="M27 3v8h-8z" fill="#2d9a2d"/>',
    up: '<path d="M16 5l11 12h-7v10h-8V17H5z" fill="#3ca03c" stroke="#1d5a1d"/>',
    back: '<path d="M5 16l12-11v7h10v8H17v7z" fill="#3ca03c" stroke="#1d5a1d"/>',
    fwd: '<path d="M27 16L15 5v7H5v8h10v7z" fill="#3ca03c" stroke="#1d5a1d"/>',
    newfolder: '<path d="M2 8c0-1 .8-2 2-2h8l3 3h13c1 0 2 .8 2 2v14c0 1-.8 2-2 2H4c-1.200 0-2-1-2-2z" fill="#f7d46a" stroke="#a37a10"/><circle cx="24" cy="22" r="7" fill="#3ca03c" stroke="#1d5a1d"/><path d="M24 18v8M20 22h8" stroke="#fff" stroke-width="2.200"/>',
    newfile: '<path d="M6 3h12l6 6v20H6z" fill="#fff" stroke="#6a7385"/><circle cx="23" cy="22" r="7" fill="#3ca03c" stroke="#1d5a1d"/><path d="M23 18v8M19 22h8" stroke="#fff" stroke-width="2.200"/>',
    copy: '<path d="M4 4h12l4 4v14H4z" fill="#fff" stroke="#6a7385"/><path d="M12 10h12l4 4v14H12z" fill="#eef3fb" stroke="#6a7385"/>',
    cut: '<circle cx="9" cy="24" r="4" fill="none" stroke="#a02020" stroke-width="2.200"/><circle cx="23" cy="24" r="4" fill="none" stroke="#a02020" stroke-width="2.200"/><path d="M11 21L23 4M21 21L9 4" stroke="#555" stroke-width="2.200"/>',
    paste: '<rect x="5" y="6" width="18" height="22" rx="2" fill="#d9b25a" stroke="#7a5a1a"/><rect x="10" y="3" width="8" height="5" fill="#8a96ad" stroke="#4a5568"/><path d="M15 12h12l3 3v14H15z" fill="#fff" stroke="#6a7385"/>',
    del: '<path d="M6 6l20 20M26 6L6 26" stroke="#d02a1a" stroke-width="5" stroke-linecap="round"/>',
    edit: '<path d="M4 28l2-8L22 4l6 6L12 26z" fill="#f5c542" stroke="#8a6d10"/><path d="M4 28l2-8 6 6z" fill="#f2d4a8" stroke="#8a6d10"/><path d="M22 4l6 6" stroke="#d02a1a" stroke-width="3"/>',
    download: '<path d="M12 3h8v11h6L16 26 6 14h6z" fill="#3b82e0" stroke="#1d4f91"/><path d="M4 28h24" stroke="#4a5568" stroke-width="3"/>',
    upload: '<path d="M12 26h8V15h6L16 3 6 15h6z" fill="#3ca03c" stroke="#1d5a1d"/><path d="M4 29h24" stroke="#4a5568" stroke-width="3"/>',
    play: '<circle cx="16" cy="16" r="13" fill="#2da02d" stroke="#145a14"/><path d="M12 8l12 8-12 8z" fill="#fff"/>',
    stop: '<circle cx="16" cy="16" r="13" fill="#d03030" stroke="#7a1010"/><rect x="10" y="10" width="12" height="12" fill="#fff"/>',
    pause: '<circle cx="16" cy="16" r="13" fill="#e0a020" stroke="#7a5a10"/><rect x="10" y="9" width="4" height="14" fill="#fff"/><rect x="18" y="9" width="4" height="14" fill="#fff"/>',
    info: '<circle cx="16" cy="16" r="13" fill="#2d6bd6" stroke="#123a7a"/><rect x="14" y="14" width="4" height="9" fill="#fff"/><circle cx="16" cy="9.500" r="2.300" fill="#fff"/>',
    warn: '<path d="M16 3L30 28H2z" fill="#f2c200" stroke="#7a5a00" stroke-linejoin="round"/><rect x="14.500" y="11" width="3" height="9" fill="#222"/><circle cx="16" cy="23.500" r="1.800" fill="#222"/>',
    error: '<circle cx="16" cy="16" r="13" fill="#d02a1a" stroke="#6a0f08"/><path d="M10 10l12 12M22 10L10 22" stroke="#fff" stroke-width="3.500"/>',
    question: '<circle cx="16" cy="16" r="13" fill="#2d6bd6" stroke="#123a7a"/><path d="M11.500 12.500a4.500 4.500 0 1 1 6.500 4c-1.500.8-2 1.500-2 3" fill="none" stroke="#fff" stroke-width="3"/><circle cx="16" cy="25" r="2" fill="#fff"/>',
    disk: '<rect x="3" y="9" width="26" height="14" rx="3" fill="#d4d8e0" stroke="#4a5568"/><rect x="3" y="17" width="26" height="6" rx="3" fill="#aab2c0" stroke="#4a5568"/><circle cx="24" cy="20" r="1.600" fill="#2fd02f"/><path d="M7 20h8" stroke="#4a5568" stroke-width="2"/>',
    key: '<circle cx="10" cy="16" r="6" fill="#e8c040" stroke="#7a5a10"/><circle cx="10" cy="16" r="2" fill="#7a5a10"/><path d="M15 16h14v5M23 16v4" fill="none" stroke="#7a5a10" stroke-width="3"/>',
    save: '<path d="M4 4h20l4 4v20H4z" fill="#3b6fd1" stroke="#123a7a"/><rect x="9" y="4" width="13" height="9" fill="#e8eef9"/><rect x="8" y="18" width="16" height="10" fill="#fff"/><rect x="17" y="6" width="3" height="5" fill="#3b6fd1"/>',
    task: '<rect x="3" y="4" width="26" height="22" rx="2" fill="#fff" stroke="#4a5a7a"/><rect x="3" y="4" width="26" height="5" fill="#2d6bd6"/><path d="M6 24l4-6 4 3 4-8 4 5 4-4" fill="none" stroke="#2da02d" stroke-width="2"/>',
    run: '<rect x="3" y="7" width="26" height="18" rx="2" fill="#fff" stroke="#4a5a7a"/><rect x="3" y="7" width="26" height="4" fill="#2d6bd6"/><path d="M8 17h12" stroke="#4a5a7a" stroke-width="2"/><path d="M22 14l4 3-4 3z" fill="#2da02d"/>',
    info2: '<circle cx="16" cy="16" r="13" fill="#fff" stroke="#2d6bd6" stroke-width="2"/><path d="M16 14v9" stroke="#2d6bd6" stroke-width="3"/><circle cx="16" cy="9.500" r="1.800" fill="#2d6bd6"/>',
    props: '<rect x="4" y="3" width="24" height="26" fill="#fff" stroke="#6a7385"/><path d="M8 9h6M8 15h6M8 21h6" stroke="#3b6fd1" stroke-width="2.200"/><path d="M17 9h7M17 15h7M17 21h7" stroke="#9aa5b8" stroke-width="2.200"/>',
    eye: '<path d="M2 16c4-8 9-10 14-10s10 2 14 10c-4 8-9 10-14 10S6 24 2 16z" fill="#fff" stroke="#4a5568"/><circle cx="16" cy="16" r="5" fill="#2d6bd6"/><circle cx="16" cy="16" r="2" fill="#111"/>',
    plus: '<circle cx="16" cy="16" r="13" fill="#3ca03c" stroke="#1d5a1d"/><path d="M16 8v16M8 16h16" stroke="#fff" stroke-width="3.500"/>',
    nginx: '<path d="M16 2l12 7v14l-12 7L4 23V9z" fill="#2da02d" stroke="#145a14"/><path d="M11 22V10l10 12V10" fill="none" stroke="#fff" stroke-width="2.800"/>'
  };
  window.Icons = I;
  window.icon = function (name, cls) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', '0 0 32 32');
    s.setAttribute('aria-hidden', 'true');
    if (cls) s.setAttribute('class', cls);
    s.innerHTML = I[name] || I.file;
    return s;
  };
})();
