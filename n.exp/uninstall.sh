#!/usr/bin/env bash
# Удаление n.exp. Корзина пользователей (~/.local/share/n-exp) не трогается.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo: sudo bash uninstall.sh" >&2; exit 1; }
if [[ -f /usr/local/bin/nexp ]] && grep -q "n-exp launcher" /usr/local/bin/nexp; then rm -f /usr/local/bin/nexp; fi
rm -rf /opt/n-exp
echo "n.exp удалён."
