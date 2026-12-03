#!/usr/bin/env bash
# n.panel (веб-панель управления сервером) — установщик. Запуск: sudo bash install.sh [-y] [--no-service]
#   -y (или NSUITE_YES=1)  без вопросов: если учётных записей нет, будет создана «admin» со случайным паролем (он выводится один раз)
#   --no-service           только файлы и команда npanel, systemd-служба не создаётся
# Релизы в /opt/n-panel/releases/<версия>, ссылка current, откат при провале самопроверки.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/npanel/__init__.py")"
BASE="/opt/n-panel"
REL="$BASE/releases/$VERSION"
BIN="/usr/local/bin"
MARK="# n-panel launcher"
UNIT="/etc/systemd/system/n-panel.service"
ETC="/etc/n-panel"
ASSUME_YES=0
WITH_SERVICE=1
[[ "${NSUITE_YES:-}" == "1" ]] && ASSUME_YES=1
for a in "$@"; do
  case "$a" in
    -y|--yes) ASSUME_YES=1 ;;
    --no-service) WITH_SERVICE=0 ;;
    *) printf '%s\n' "! Неизвестный параметр: $a (доступно: -y, --no-service)" >&2; exit 2 ;;
  esac
done

say()  { printf '%s\n' "▸ $*"; }
warn() { printf '%s\n' "! $*" >&2; }
die()  { printf '%s\n' "! $*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Запустите установщик через sudo:  sudo bash install.sh"
command -v python3 >/dev/null || die "Не найден python3. Установите: sudo apt-get install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' || die "Нужен Python 3.9 или новее."
command -v systemctl >/dev/null || { warn "systemctl не найден: служба не будет создана."; WITH_SERVICE=0; }
if [[ -e "$BIN/npanel" ]] && ! grep -q "$MARK" "$BIN/npanel" 2>/dev/null; then
  die "$BIN/npanel уже существует и не принадлежит n.panel. Ничего не изменено."
fi

# Нужна программа ss для вкладки «Открытые порты»; без неё остальное работает.
if ! command -v ss >/dev/null; then
  if [[ $ASSUME_YES -eq 1 ]] && command -v apt-get >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y iproute2 >/dev/null 2>&1 \
      || warn "Не удалось установить iproute2 (нет сети?). Позже: sudo apt-get install iproute2. Установка продолжается."
  else
    warn "Не найдена программа ss: вкладка «Открытые порты» не заработает. Установите: sudo apt-get install iproute2"
  fi
fi

NUI_SRC=""
for c in "$ROOT/nui" "$ROOT/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."

say "Копирую файлы в $REL"
mkdir -p "$BASE/releases"
rm -rf "$REL.new"; mkdir -p "$REL.new"
cp -a "$ROOT/npanel" "$REL.new/npanel"
cp -a "$NUI_SRC" "$REL.new/nui"
find "$REL.new" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$REL.new"; chmod -R go-w,a+rX "$REL.new"
rm -rf "$REL"; mv "$REL.new" "$REL"

PREV=""; [[ -L "$BASE/current" ]] && PREV="$(readlink "$BASE/current")"
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"

cat > "$BIN/npanel" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m npanel "\$@"
LAUNCH
chmod 755 "$BIN/npanel"

rollback() {
  if [[ -n "$PREV" && -d "$PREV" ]]; then ln -sfn "$PREV" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; say "Возвращена предыдущая версия."; fi
}
say "Самопроверка"
"$BIN/npanel" --selftest || { rollback; exit 1; }

mkdir -p "$ETC"; chmod 750 "$ETC"
if [[ ! -f "$ETC/config.json" ]]; then
  printf '{\n  "host": "127.0.0.1",\n  "port": 8765\n}\n' > "$ETC/config.json"; chmod 640 "$ETC/config.json"
fi

# Первая учётная запись панели
if [[ -z "$("$BIN/npanel" users 2>/dev/null)" ]]; then
  if [[ $ASSUME_YES -eq 1 || ! -t 0 ]]; then
    PW="$(python3 -c 'import secrets,string; a=string.ascii_letters+string.digits; print("".join(secrets.choice(a) for _ in range(16)))')"
    NPANEL_PASSWORD="$PW" "$BIN/npanel" passwd admin >/dev/null
    say "Создана учётная запись панели: admin  пароль: $PW  (записать сейчас: повторно он не показывается; сменить: sudo npanel passwd admin)"
  else
    say "Создайте первую учётную запись панели."
    read -r -p "Имя [admin]: " NAME; NAME="${NAME:-admin}"
    until "$BIN/npanel" passwd "$NAME"; do warn "Попробуйте ещё раз."; done
  fi
fi

if [[ $WITH_SERVICE -eq 1 ]]; then
  cat > "$UNIT" <<SVC
[Unit]
Description=n.panel — веб-панель управления сервером
After=network.target

[Service]
Type=simple
Environment=PYTHONPATH=$BASE/current
ExecStart=/usr/bin/env python3 -B -m npanel serve
Restart=on-failure
RestartSec=3
UMask=0077
LimitNOFILE=8192

[Install]
WantedBy=multi-user.target
SVC
  systemctl daemon-reload
  systemctl enable n-panel.service >/dev/null 2>&1 || true
  systemctl restart n-panel.service
  sleep 1
  systemctl is-active --quiet n-panel.service || { warn "Служба n-panel не запустилась. Смотрите: journalctl -u n-panel -n 30"; rollback; exit 1; }
fi
ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf

PORT="$(python3 -c 'import json;print(json.load(open("/etc/n-panel/config.json")).get("port",8765))' 2>/dev/null || echo 8765)"
say "Готово: n.panel $VERSION"
echo "   Панель слушает только 127.0.0.1:$PORT (из интернета недоступна)."
echo "   С компьютера или телефона: ssh -L $PORT:127.0.0.1:$PORT ПОЛЬЗОВАТЕЛЬ@СЕРВЕР  и откройте http://127.0.0.1:$PORT"
echo "   Публикация по HTTPS через nginx описана в README (раздел «Доступ из интернета»)."
