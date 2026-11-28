#!/usr/bin/env bash
# n.suite — установщик n.ui + n.bots. Запуск: sudo ./install.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/n-bots/nbots/__init__.py")"
[ -n "$VERSION" ] || { echo "Не удалось определить версию n.bots" >&2; exit 1; }
DEST="${SUITE_DEST:-}"                    # для тестов: изолированный корень
BASE="$DEST/opt/n-suite"
REL="$BASE/releases/$VERSION"
BIN="$DEST/usr/local/bin"
CONF="$DEST/etc/n-bots"
UNITDIR="$DEST/etc/systemd/system"
MARK="# n.suite-managed"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

[ -n "$DEST" ] || [ "$(id -u)" = 0 ] || die "Запусти от root:  sudo ./install.sh"
command -v python3 >/dev/null || die "Нужен python3 (3.10+)"
python3 - <<'PY' || die "Нужен Python 3.10 или новее"
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY

say "Устанавливаю n.suite $VERSION"
mkdir -p "$REL" "$BIN" "$CONF/bots" "$UNITDIR"
# n.ui — общая библиотека интерфейса: из репозитория (../n.ui) или из собранного пакета (./nui)
NUI_SRC=""
for c in "$SRC/n-ui/nui" "$SRC/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."
rm -rf "$REL/nui" "$REL/nbots"
cp -r "$NUI_SRC" "$SRC/n-bots/nbots" "$REL/"
find "$REL" -name __pycache__ -prune -exec rm -rf {} +

# Самопроверка до переключения current
PYTHONPATH="$REL" python3 -B -m nbots --selftest || die "Самопроверка не прошла, текущая версия не тронута"

# Пользователь службы
if [ -z "$DEST" ] && ! id nbots >/dev/null 2>&1; then
  say "Создаю пользователя nbots (без входа в систему)"
  useradd --system --no-create-home --shell /usr/sbin/nologin nbots
fi

# Переключение версии
ln -sfn "releases/$VERSION" "$BASE/current"

# Конфиги: каталог доступен только root и группе nbots (в файлах лежат токены)
if [ -z "$DEST" ]; then chown root:nbots "$CONF" "$CONF/bots"; fi
chmod 750 "$CONF" "$CONF/bots"
[ -f "$CONF/config.json" ] || echo '{}' > "$CONF/config.json"

# Лаунчер
cat > "$BIN/nbots" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH=/opt/n-suite/current\${PYTHONPATH:+:\$PYTHONPATH}
exec python3 -B -m nbots "\$@"
LAUNCH
chmod 755 "$BIN/nbots"

# systemd
cat > "$UNITDIR/n-bot@.service" <<UNIT
$MARK
[Unit]
Description=n.bots: %i
After=network-online.target
Wants=network-online.target

[Service]
User=nbots
Group=nbots
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=/opt/n-suite/current
ExecStart=/usr/bin/python3 -B -m nbots run %i
Restart=on-failure
RestartSec=5
StateDirectory=n-bots/%i
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=multi-user.target
UNIT
# Сторожу нужно читать журнал и логи (только чтение)
mkdir -p "$UNITDIR/n-bot@sentinel.service.d"
cat > "$UNITDIR/n-bot@sentinel.service.d/groups.conf" <<DROP
$MARK
[Service]
SupplementaryGroups=adm systemd-journal
DROP
[ -z "$DEST" ] && command -v systemctl >/dev/null && systemctl daemon-reload

# Старые релизы: оставляем три последних
ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf

say "Готово. Запусти:  sudo nbots"
echo "  Боты настраиваются в менеджере: токен от @BotFather, твой Telegram ID, ключи."
echo "  Токены хранятся только на сервере: $CONF (права 640, root:nbots)."
