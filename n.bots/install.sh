#!/usr/bin/env bash
# n.suite — установщик n.ui + n.proxy + n.bots. Запуск: sudo ./install.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/n-bots/nbots/__init__.py")"
[ -n "$VERSION" ] || { echo "Не удалось определить версию n.bots" >&2; exit 1; }
DEST="${SUITE_DEST:-}"
BASE="$DEST/opt/n-suite"
REL="$BASE/releases/$VERSION"
BIN="$DEST/usr/local/bin"
CONF="$DEST/etc/n-bots"
SUITE_CONF="$DEST/etc/n-suite"
UNITDIR="$DEST/etc/systemd/system"
MARK="# n.suite-managed"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

[ -n "$DEST" ] || [ "$(id -u)" = 0 ] || die "Запусти от root:  sudo ./install.sh"
command -v python3 >/dev/null || die "Нужен python3 (3.10+)"
python3 - <<'PY' || die "Нужен Python 3.10 или новее"
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY

say "Устанавливаю n.bots $VERSION"
mkdir -p "$REL" "$BIN" "$CONF/bots" "$SUITE_CONF" "$UNITDIR"
NUI_SRC=""
for c in "$SRC/n-ui/nui" "$SRC/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."
NPROXY_SRC=""
for c in "$SRC/n-proxy/nproxy" "$SRC/../n.proxy/nproxy"; do [[ -d "$c" ]] && { NPROXY_SRC="$c"; break; }; done
[[ -n "$NPROXY_SRC" ]] || die "Не найдена библиотека n.proxy (ожидалась рядом: ../n.proxy/nproxy)."
rm -rf "$REL/nui" "$REL/nproxy" "$REL/nbots"
cp -r "$NUI_SRC" "$NPROXY_SRC" "$SRC/n-bots/nbots" "$REL/"
find "$REL" -name __pycache__ -prune -exec rm -rf {} +

PYTHONPATH="$REL" python3 -B -m nbots --selftest || die "Самопроверка не прошла, текущая версия не тронута"

if [ -z "$DEST" ] && ! id nbots >/dev/null 2>&1; then
  say "Создаю пользователя nbots (без входа в систему)"
  useradd --system --no-create-home --shell /usr/sbin/nologin nbots
fi

ln -sfn "releases/$VERSION" "$BASE/current"
if [ -z "$DEST" ]; then chown root:nbots "$CONF" "$CONF/bots" "$SUITE_CONF"; fi
chmod 750 "$CONF" "$CONF/bots" "$SUITE_CONF"
[ -f "$CONF/config.json" ] || echo '{}' > "$CONF/config.json"
[ -f "$SUITE_CONF/proxy.json" ] || echo '{"enabled": false}' > "$SUITE_CONF/proxy.json"
if [ -z "$DEST" ]; then chown root:nbots "$SUITE_CONF/proxy.json"; fi
chmod 640 "$SUITE_CONF/proxy.json"

# n.music: cookies.txt обязателен. Кладём ПУСТОЙ шаблон, только если файла ещё нет — настоящий никогда не перезаписываем.
MUSIC_STATE="$DEST/var/lib/n-bots/music"
mkdir -p "$MUSIC_STATE"
if [ ! -f "$MUSIC_STATE/cookies.txt" ]; then
  cp "$SRC/music/cookies.txt" "$MUSIC_STATE/cookies.txt"
  say "Положил пустой шаблон cookies.txt — заполни его (sudo nbots music setup)"
fi
if [ -z "$DEST" ]; then chown -R nbots:nbots "$MUSIC_STATE" 2>/dev/null || true; fi
chmod 700 "$MUSIC_STATE"; chmod 600 "$MUSIC_STATE/cookies.txt"
[ ! -f "$MUSIC_STATE/yt-dlp.conf" ] || chmod 640 "$MUSIC_STATE/yt-dlp.conf"

cat > "$BIN/nbots" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH=/opt/n-suite/current\${PYTHONPATH:+:\$PYTHONPATH}
exec python3 -B -m nbots "\$@"
LAUNCH
chmod 755 "$BIN/nbots"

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
mkdir -p "$UNITDIR/n-bot@sentinel.service.d"
cat > "$UNITDIR/n-bot@sentinel.service.d/groups.conf" <<DROP
$MARK
[Service]
SupplementaryGroups=adm systemd-journal
DROP
[ -z "$DEST" ] && command -v systemctl >/dev/null && systemctl daemon-reload
# Обновление должно подхватываться само: уже запущенные боты перезапускаем на новой версии (остановленные не трогаем).
if [ -z "$DEST" ] && command -v systemctl >/dev/null; then
  for u in $(systemctl list-units --state=active --no-legend --plain 'n-bot@*.service' | awk '{print $1}'); do
    say "Перезапускаю $u на $VERSION"
    systemctl restart "$u" || echo "  не удалось перезапустить $u (смотри: nbots logs ...)"
  done
fi

ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf
say "Готово. Запусти:  sudo nbots"
command -v yt-dlp >/dev/null && command -v ffmpeg >/dev/null || echo "  Для «🎧 Аудио» в n.music нужны ffmpeg и yt-dlp (см. n.bots/README.md)."
echo "  Прокси хранится в $SUITE_CONF/proxy.json (root:nbots, 640)."
