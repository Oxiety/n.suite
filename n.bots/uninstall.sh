#!/usr/bin/env bash
# Удаление n.suite (боты и n.ui). Конфиги с токенами удаляются только с флагом --purge.
set -euo pipefail
DEST="${SUITE_DEST:-}"
[ -n "$DEST" ] || [ "$(id -u)" = 0 ] || { echo "Запустите от имени root"; exit 1; }
if [ -z "$DEST" ] && command -v systemctl >/dev/null; then
  for u in $(systemctl list-units --all --plain --no-legend 'n-bot@*' | awk '{print $1}'); do
    systemctl disable --now "$u" 2>/dev/null || true
  done
fi
rm -f "$DEST/etc/systemd/system/n-bot@.service"
rm -rf "$DEST/etc/systemd/system/n-bot@sentinel.service.d"
rm -f "$DEST/etc/polkit-1/rules.d/49-n-bots-sentinel.rules"
[ -z "$DEST" ] && command -v systemctl >/dev/null && systemctl daemon-reload || true
grep -q "n.suite-managed" "$DEST/usr/local/bin/nbots" 2>/dev/null && rm -f "$DEST/usr/local/bin/nbots"
rm -rf "$DEST/opt/n-suite"
if [ "${1:-}" = "--purge" ]; then
  rm -rf "$DEST/etc/n-bots" "$DEST/var/lib/n-bots"
  [ -z "$DEST" ] && id nbots >/dev/null 2>&1 && userdel nbots || true
  echo "Конфиги и пользователь nbots удалены."
else
  echo "Токены оставлены в /etc/n-bots. Полное удаление: ./uninstall.sh --purge"
fi
echo "n.suite удалён."
