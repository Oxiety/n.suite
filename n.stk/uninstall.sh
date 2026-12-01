#!/usr/bin/env bash
# Удаление n. VPS STK 2. По умолчанию настройки, скрипты и бэкапы конфигов сохраняются.
#   sudo bash uninstall.sh          — убрать программу
#   sudo bash uninstall.sh --purge  — убрать и настройки/скрипты (/etc/n-vps-stk, /var/lib/n-vps-stk)
# НЕ трогает: сайты и конфиги nginx, VPS STK 1, резервные копии, журналы.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo: sudo bash uninstall.sh" >&2; exit 1; }
for name in stk dummy-nginx; do
  if [[ -f /usr/local/bin/$name ]] && grep -q "n-vps-stk launcher" /usr/local/bin/$name; then rm -f "/usr/local/bin/$name"; fi
done
rm -f /etc/bash_completion.d/n-vps-stk
rm -rf /opt/n-vps-stk
if [[ "${1:-}" == "--purge" ]]; then
  rm -rf /etc/n-vps-stk /var/lib/n-vps-stk
  echo "Настройки и скрипты удалены."
else
  echo "Настройки и скрипты сохранены: /etc/n-vps-stk, /var/lib/n-vps-stk (удалить: --purge)."
fi
echo "n. VPS STK 2 удалён. Сайты nginx и VPS STK 1 не затронуты."
