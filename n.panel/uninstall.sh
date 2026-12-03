#!/usr/bin/env bash
# Удаление n.panel. Учётные записи и журнал действий (/etc/n-panel, /var/log/n-panel, /var/lib/n-panel) остаются, пока не указан --purge.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo: sudo bash uninstall.sh [--purge]" >&2; exit 1; }
if command -v systemctl >/dev/null; then
  systemctl disable --now n-panel.service >/dev/null 2>&1 || true
  rm -f /etc/systemd/system/n-panel.service; systemctl daemon-reload || true
fi
if [[ -f /usr/local/bin/npanel ]] && grep -q "n-panel launcher" /usr/local/bin/npanel; then rm -f /usr/local/bin/npanel; fi
rm -rf /opt/n-panel
if [[ "${1:-}" == "--purge" ]]; then rm -rf /etc/n-panel /var/log/n-panel /var/lib/n-panel; echo "n.panel удалён вместе с настройками и данными."; else echo "n.panel удалён. Настройки и данные сохранены (--purge удалит и их)."; fi
