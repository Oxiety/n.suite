#!/usr/bin/env bash
# n.panel (веб-панель управления сервером) — установщик. Запуск: sudo bash install.sh [-y] [--no-service]
#   -y (или NSUITE_YES=1)  без вопросов: если учётных записей нет, будет создана «admin» со случайным паролем (он выводится один раз)
#   --no-service           только файлы и команда npanel, systemd-служба не создаётся
#   --ip АДРЕС             внешний адрес сервера для сертификата (можно несколько раз); без него берутся адреса интерфейсов
#   --local-only           слушать только 127.0.0.1 без HTTPS (для доступа через SSH-туннель или nginx)
#   По умолчанию панель слушает все адреса по HTTPS (самоподписанный сертификат) и пускает по ключу SSH (Ed25519).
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
LOCAL_ONLY=0
IPS=()
[[ "${NSUITE_YES:-}" == "1" ]] && ASSUME_YES=1
ARGS=("$@"); i=0
while [[ $i -lt ${#ARGS[@]} ]]; do
  a="${ARGS[$i]}"; i=$((i+1))
  [[ "$a" == "--ip" && $i -lt ${#ARGS[@]} ]] && { a="--ip=${ARGS[$i]}"; i=$((i+1)); }
  case "$a" in
    -y|--yes) ASSUME_YES=1 ;;
    --no-service) WITH_SERVICE=0 ;;
    --local-only) LOCAL_ONLY=1 ;;
    --ip=*) IPS+=("${a#--ip=}") ;;
    *) printf '%s\n' "! Неизвестный параметр: $a (доступно: -y, --no-service, --ip АДРЕС, --local-only)" >&2; exit 2 ;;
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

# Нужны ss (открытые порты) и crontab (планировщик); без них остальное работает, окна покажут кнопку «Установить».
for pair in "ss:iproute2" "crontab:cron"; do
  tool=${pair%%:*}; pkg=${pair##*:}
  command -v "$tool" >/dev/null && continue
  if [[ $ASSUME_YES -eq 1 ]] && command -v apt-get >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y "$pkg" >/dev/null 2>&1 \
      || warn "Не удалось установить $pkg (нет сети?). Позже: sudo apt-get install $pkg. Установка продолжается."
  else
    warn "Не найдена программа $tool. Установите: sudo apt-get install $pkg (или кнопкой в окне панели)."
  fi
done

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
NEW_CONFIG=0
if [[ ! -f "$ETC/config.json" ]]; then
  NEW_CONFIG=1
  if [[ $LOCAL_ONLY -eq 1 ]]; then
    printf '{\n  "host": "127.0.0.1",\n  "port": 8765\n}\n' > "$ETC/config.json"
  else
    printf '{\n  "host": "0.0.0.0",\n  "port": 8765,\n  "tls": true\n}\n' > "$ETC/config.json"
  fi
  chmod 640 "$ETC/config.json"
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

PORT="$(python3 -c 'import json;print(json.load(open("/etc/n-panel/config.json")).get("port",8765))' 2>/dev/null || echo 8765)"
TLS_ON="$(python3 -c 'import json;print(1 if json.load(open("/etc/n-panel/config.json")).get("tls") else 0)' 2>/dev/null || echo 0)"

# Сертификат HTTPS и вход по ключу
KEYS_IMPORTED=0
if [[ "$TLS_ON" == "1" ]]; then
  if [[ ! -f "$ETC/tls/cert.pem" ]]; then
    if [[ ${#IPS[@]} -eq 0 ]]; then
      for ip in $(hostname -I 2>/dev/null); do case "$ip" in *:*) ;; *) IPS+=("$ip") ;; esac; done
    fi
    "$BIN/npanel" cert ${IPS[@]+"${IPS[@]}"} || die "Не удалось выпустить сертификат HTTPS (нужен openssl: apt-get install openssl)."
  fi
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q '^Status: active'; then
    ufw allow "$PORT/tcp" >/dev/null 2>&1 && say "Файрвол ufw: порт $PORT/tcp открыт."
  fi
fi
if [[ $NEW_CONFIG -eq 1 && -z "$("$BIN/npanel" keys "$("$BIN/npanel" users | head -n1)" 2>/dev/null)" ]]; then
  FIRST="$("$BIN/npanel" users | head -n1)"
  for ak in /root/.ssh/authorized_keys; do
    [[ -f "$ak" ]] && "$BIN/npanel" addkey "$FIRST" --from-authorized "$ak" >/dev/null 2>&1 || true
  done
  if [[ -n "$("$BIN/npanel" keys "$FIRST" 2>/dev/null)" ]]; then
    KEYS_IMPORTED=1
    "$BIN/npanel" password off >/dev/null
    say "Ключи Ed25519 из /root/.ssh/authorized_keys добавлены для входа в панель (учётная запись $FIRST); вход по паролю выключен."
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

say "Готово: n.panel $VERSION"
if [[ "$TLS_ON" == "1" ]]; then
  SHOWIP="${IPS[0]:-АДРЕС_СЕРВЕРА}"
  echo "   Откройте https://$SHOWIP:$PORT  (браузер предупредит о своём сертификате: сверьте отпечаток из вывода выше и продолжите)."
  echo "   Если сервер в облаке, откройте входящий TCP-порт $PORT в группе безопасности или файрволе хостинга."
  if [[ $KEYS_IMPORTED -eq 1 ]]; then
    echo "   Вход: выберите на странице файл приватного ключа (тот же id_ed25519, что и для SSH). Он без парольной фразы? Иначе сделайте отдельный:"
  else
    echo "   Вход по паролю включён. Чтобы входить по ключу, создайте на своём устройстве отдельный ключ без парольной фразы:"
  fi
  echo "      ssh-keygen -t ed25519 -N '' -f panel_key     (на сервере: sudo npanel addkey admin panel_key.pub; потом sudo npanel password off)"
  echo "   Ключ подписывает запрос в браузере и на сервер не уходит. Сеанс закрывается через 10 минут без действий и через минуту после закрытия вкладки."
  echo "   Заперли себя: по SSH выполните  sudo npanel password on"
else
  echo "   Панель слушает только 127.0.0.1:$PORT (из интернета недоступна): откройте через SSH-туннель или опубликуйте через nginx с HTTPS."
fi
