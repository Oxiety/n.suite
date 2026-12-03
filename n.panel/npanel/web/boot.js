/* Значки в кнопках, которые заданы в разметке, и сборка стартового меню. Выполняется последним. */
(function () {
  'use strict';
  [['sm-logo', 'logo'], ['sm-lo', 'lock'], ['sm-pw', 'power'], ['st-logo', 'logo']].forEach(function (p) {
    var e = document.getElementById(p[0]); if (e) e.innerHTML = window.Icons[p[1]];
  });
})();
