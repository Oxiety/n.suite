#!/usr/bin/env bash
# Удаление менеджера n.suite. Установленные им программы (n. mail, STK, боты) не трогает.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запустите через sudo: sudo bash uninstall.sh" >&2; exit 1; }
if [[ -f /usr/local/bin/nsuite ]] && grep -q "n-core launcher" /usr/local/bin/nsuite; then rm -f /usr/local/bin/nsuite; fi
if [[ -f /usr/local/bin/nhelp ]] && grep -q "n-core launcher" /usr/local/bin/nhelp; then rm -f /usr/local/bin/nhelp; fi
rm -rf /opt/n-core
if [[ "${1:-}" == "--purge" ]]; then rm -rf /etc/n-suite /var/cache/n-suite; echo "Общий конфиг и кэш удалены."; else echo "Общий конфиг /etc/n-suite сохранён (удалить: --purge)."; fi
echo "Менеджер n.suite удалён. Программы набора не затронуты."
