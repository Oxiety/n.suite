#!/usr/bin/env bash
# Удаление n. mail. По умолчанию конфиг /etc/n-mail сохраняется.
#   sudo bash uninstall.sh          — убрать программу и веб-службу
#   sudo bash uninstall.sh --purge  — убрать и /etc/n-mail
# НЕ трогает: nginx (удалите сайт webmail самостоятельно: dummy-nginx или sites-enabled), Postfix/Dovecot, письма, личные ~/.config/nmail.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo: sudo bash uninstall.sh" >&2; exit 1; }
if command -v systemctl >/dev/null && [[ -f /etc/systemd/system/n-mail.service ]]; then
  systemctl disable --now n-mail.service >/dev/null 2>&1 || true
  rm -f /etc/systemd/system/n-mail.service
  systemctl daemon-reload
fi
if [[ -f /usr/local/bin/nmail ]] && grep -q "n-mail launcher" /usr/local/bin/nmail; then rm -f /usr/local/bin/nmail; fi
rm -f /etc/bash_completion.d/n-mail
rm -rf /opt/n-mail
if [[ "${1:-}" == "--purge" ]]; then rm -rf /etc/n-mail; echo "Конфиг удалён."; else echo "Конфиг сохранён: /etc/n-mail (удалить: --purge)."; fi
echo "n. mail удалён. nginx, Postfix, Dovecot и письма не затронуты."
