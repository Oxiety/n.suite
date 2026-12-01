#!/usr/bin/env bash
# n.suite — установщик n.ui + n.proxy + n.bots. Запуск: sudo ./install.sh [-y]
# -y (или NSUITE_YES=1): сразу доустановить недостающие программы (ffmpeg, yt-dlp, Deno, Pillow, polkit) через apt-get.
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

YES="${NSUITE_YES:-}"
for a in "$@"; do case "$a" in -y|--yes) YES=1 ;; esac; done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mВнимание:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

[ -n "$DEST" ] || [ "$(id -u)" = 0 ] || die "Запустите от имени root:  sudo ./install.sh"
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
  say "Создан пустой шаблон cookies.txt: заполните его (sudo nbots music setup)"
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
    systemctl restart "$u" || echo "  не удалось перезапустить $u (подробности: nbots logs ...)"
  done
fi

ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf

# — внешние программы (необязательные): что нужно, зачем и какой командой ставить —
have_bin() { command -v "$1" >/dev/null 2>&1 || [ -x "/usr/local/bin/$1" ] || [ -x "/opt/deno/bin/$1" ] || [ -x "/usr/local/deno/bin/$1" ]; }
MISSING=()
have_bin ffmpeg || MISSING+=(ffmpeg)
{ have_bin yt-dlp || python3 -c 'import yt_dlp' 2>/dev/null; } || MISSING+=(yt-dlp)
have_bin deno || MISSING+=(deno)
python3 -c 'import PIL' 2>/dev/null || MISSING+=(pillow)
{ have_bin pkaction || have_bin pkexec || [ -d /usr/lib/polkit-1 ]; } || MISSING+=(polkit)

hint_for() {
  case "$1" in
    ffmpeg)  echo "ffmpeg (перекодирование звука в n.music): sudo apt install -y ffmpeg" ;;
    yt-dlp)  echo "yt-dlp (поиск и скачивание треков в n.music): sudo apt install -y pipx && sudo PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install yt-dlp" ;;
    deno)    echo "Deno (JS-проверка YouTube для yt-dlp): sudo apt install -y unzip curl && curl -fsSL https://deno.land/install.sh | sudo DENO_INSTALL=/usr/local sh" ;;
    pillow)  echo "Pillow (сжатие больших картинок для бота «Сайт»): sudo apt install -y python3-pil" ;;
    polkit)  echo "polkit (кнопка «Перезапустить» у Сторожа): sudo apt install -y polkitd pkexec   (Ubuntu 22.04: sudo apt install -y policykit-1)" ;;
  esac
}

online() { python3 -c 'import socket,sys
for h in ("archive.ubuntu.com", "deb.debian.org"):
    try:
        socket.create_connection((h, 80), 5).close(); sys.exit(0)
    except OSError:
        pass
sys.exit(1)' 2>/dev/null; }

auto_install() {
  command -v apt-get >/dev/null || { warn "apt-get не найден: поставьте недостающее вручную (команды ниже)."; return 1; }
  online || { warn "Нет доступа к сети: недостающие программы не установлены. Установка n.bots продолжается; поставьте их позже командами ниже."; return 1; }
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq || { warn "apt-get update не удался: пропускаю автоустановку."; return 1; }
  local pk=()
  for m in "${MISSING[@]}"; do
    case "$m" in
      ffmpeg) pk+=(ffmpeg) ;;
      yt-dlp) pk+=(pipx) ;;
      deno)   pk+=(unzip curl) ;;
      pillow) pk+=(python3-pil) ;;
      polkit) if apt-cache show polkitd >/dev/null 2>&1; then pk+=(polkitd pkexec); else pk+=(policykit-1); fi ;;
    esac
  done
  say "Ставлю через apt-get: ${pk[*]}"
  apt-get install -y "${pk[@]}" || warn "apt-get не смог поставить часть пакетов."
  for m in "${MISSING[@]}"; do
    case "$m" in
      yt-dlp) have_bin pipx && { PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install yt-dlp || warn "yt-dlp не установлен."; } ;;
      deno)   f="$(mktemp)"; curl -fsSL https://deno.land/install.sh -o "$f" && DENO_INSTALL=/usr/local sh "$f" || warn "Deno не установлен."; rm -f "$f" ;;
    esac
  done
}

say "Готово. Запустите:  sudo nbots"
if [ "${#MISSING[@]}" -gt 0 ]; then
  if [ -n "$YES" ] && [ -z "$DEST" ]; then
    auto_install || true
  else
    echo "  Не хватает необязательных программ. Установите их при необходимости:"
    for m in "${MISSING[@]}"; do echo "    - $(hint_for "$m")"; done
    echo "  Или запустите установщик с ключом -y (NSUITE_YES=1): он поставит всё через apt-get."
  fi
fi
echo "  Прокси хранится в $SUITE_CONF/proxy.json (root:nbots, 640)."
