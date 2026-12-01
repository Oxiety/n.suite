#!/usr/bin/env bash
# n. mail — установщик. Запуск: sudo bash install.sh [--no-service] [-y]
#   -y (или NSUITE_YES=1) — без вопросов доустановить недостающее через apt-get (python3, Postfix, Dovecot).
# Ставится рядом с n. VPS STK 2 по тем же правилам: релизы в /opt/n-mail/releases/<версия>, ссылка current,
# откат при провале самопроверки, чужие файлы не перезаписываются. Повторный запуск = обновление.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/nmail/__init__.py")"
BASE="/opt/n-mail"
REL="$BASE/releases/$VERSION"
BIN="/usr/local/bin"
MARK="# n-mail launcher"
UNIT="/etc/systemd/system/n-mail.service"
WITH_SERVICE=1
ASSUME_YES=0
[[ "${NSUITE_YES:-}" == "1" ]] && ASSUME_YES=1
for arg in "$@"; do
  case "$arg" in
    --no-service) WITH_SERVICE=0 ;;
    -y|--yes) ASSUME_YES=1 ;;
    -h|--help) sed -n '2,3p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "Неизвестный параметр: $arg (допустимы: --no-service, -y)" >&2; exit 2 ;;
  esac
done

c_ok=$'\e[38;5;183m'; c_err=$'\e[38;5;204m'; c_dim=$'\e[38;5;245m'; c_off=$'\e[0m'
say()  { printf '%s\n' "${c_ok}▸${c_off} $*"; }
warn() { printf '%s\n' "${c_err}!${c_off} $*" >&2; }
die()  { warn "$*"; exit 1; }

[[ $EUID -eq 0 ]] || die "Запустите установщик через sudo:  sudo bash install.sh"
echo; echo "  n. mail — установка (версия $VERSION)"; echo

command -v python3 >/dev/null || die "Не найден python3. Установите: sudo apt-get install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Нужен Python 3.10 или новее (в Ubuntu 22.04+ он есть)."
command -v systemctl >/dev/null || { warn "systemctl не найден — веб-служба не будет установлена."; WITH_SERVICE=0; }

# Недостающие службы: Dovecot (IMAP) и Postfix (SMTP). С -y ставим через apt-get; без сети или без apt — только предупреждение.
MISSING=()
command -v dovecot >/dev/null || MISSING+=(dovecot-imapd)
{ command -v postfix >/dev/null || [[ -x /usr/sbin/postfix ]]; } || MISSING+=(postfix)
if [[ ${#MISSING[@]} -eq 0 ]]; then
  say "Dovecot и Postfix найдены"
else
  warn "Не найдено: ${MISSING[*]}. Без них n. mail не сможет читать и отправлять письма на этой машине."
  if [[ $ASSUME_YES -eq 1 ]]; then
    if ! command -v apt-get >/dev/null; then
      warn "apt-get недоступен: установите ${MISSING[*]} вручную. Установка n. mail продолжается."
    elif DEBIAN_FRONTEND=noninteractive apt-get install -y "${MISSING[@]}" >/dev/null 2>&1 \
         || { DEBIAN_FRONTEND=noninteractive apt-get update >/dev/null 2>&1 && DEBIAN_FRONTEND=noninteractive apt-get install -y "${MISSING[@]}" >/dev/null 2>&1; }; then
      say "Установлено через apt-get: ${MISSING[*]} (их настройка выполняется отдельно, см. README.md)"
    else
      warn "Не удалось установить ${MISSING[*]} (нет доступа к сети или репозиторию). Установите вручную: sudo apt-get install ${MISSING[*]}. Установка n. mail продолжается."
    fi
  else
    warn "Для автоматической установки запустите с -y:  sudo bash install.sh -y   (или укажите почтовый сервер на другой машине в nmail setup)."
  fi
fi

if [[ -e "$BIN/nmail" ]] && ! grep -q "$MARK" "$BIN/nmail" 2>/dev/null; then
  die "$BIN/nmail уже существует и не принадлежит n. mail. Ничего не изменено."
fi
if [[ $WITH_SERVICE -eq 1 && -e "$UNIT" ]] && ! grep -q "n. mail" "$UNIT" 2>/dev/null; then
  die "$UNIT уже существует и не принадлежит n. mail. Ничего не изменено."
fi

say "Проверка кода на этой версии Python"
python3 -B - "$ROOT/nmail" <<'PY'
import sys, pathlib
bad = 0
for p in pathlib.Path(sys.argv[1]).rglob("*.py"):
    try:
        compile(p.read_text(encoding="utf-8"), str(p), "exec")
    except SyntaxError as e:
        print(f"  ошибка в {p}: {e}"); bad += 1
sys.exit(1 if bad else 0)
PY

say "Копирую файлы в $REL"
mkdir -p "$BASE/releases"
rm -rf "$REL.new"; mkdir -p "$REL.new"
# n.ui — общая библиотека интерфейса: из репозитория (../n.ui) или из собранного пакета (./nui)
NUI_SRC=""
for c in "$ROOT/nui" "$ROOT/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."
cp -a "$ROOT/nmail" "$REL.new/nmail"
cp -a "$NUI_SRC" "$REL.new/nui"
cp -a "$ROOT/README.md" "$ROOT/CHANGELOG.md" "$REL.new/" 2>/dev/null || true
mkdir -p "$REL.new/packaging"; cp -a "$ROOT/packaging/." "$REL.new/packaging/"
find "$REL.new" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$REL.new"; chmod -R go-w,a+rX "$REL.new"
rm -rf "$REL"; mv "$REL.new" "$REL"

PREV=""; [[ -L "$BASE/current" ]] && PREV="$(readlink "$BASE/current")"
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"

cat > "$BIN/nmail" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m nmail "\$@"
LAUNCH
chmod 755 "$BIN/nmail"

if [[ -d /etc/bash_completion.d ]]; then
  cat > /etc/bash_completion.d/n-mail <<'COMP'
_nmail() { COMPREPLY=( $(compgen -W "web setup list send version help" -- "${COMP_WORDS[COMP_CWORD]}") ); }
complete -F _nmail nmail
COMP
fi

mkdir -p /etc/n-mail
NEED_SETUP=0
if [[ ! -f /etc/n-mail/config.json ]]; then
  cp "$ROOT/packaging/config.example.json" /etc/n-mail/config.json
  chmod 644 /etc/n-mail/config.json
  NEED_SETUP=1
  say "Создан пример конфигурации /etc/n-mail/config.json (домен example.com, список пользователей пуст)"
else
  say "Конфигурация /etc/n-mail/config.json уже есть, оставлена без изменений"
  python3 - <<'PYC' || NEED_SETUP=1
import json, sys
c = json.load(open("/etc/n-mail/config.json", encoding="utf-8"))
sys.exit(0 if c.get("allowed_users") and str(c.get("domain", "")).lower() not in ("", "example.com") else 1)
PYC
fi

say "Самопроверка"
if ! "$BIN/nmail" --selftest; then
  warn "Самопроверка не пройдена."
  if [[ -n "$PREV" && -d "$PREV" ]]; then ln -sfn "$PREV" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; warn "Возвращена предыдущая версия."; fi
  exit 1
fi

if [[ $WITH_SERVICE -eq 1 ]]; then
  cp "$ROOT/packaging/n-mail.service" "$UNIT"; chmod 644 "$UNIT"
  systemctl daemon-reload
  systemctl enable n-mail.service >/dev/null 2>&1 || true
  systemctl restart n-mail.service
  sleep 1
  if python3 -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:8090/healthz", timeout=5).read()==b"ok" else 1)' 2>/dev/null; then
    say "Веб-служба n-mail запущена (127.0.0.1:8090)"
  else
    warn "Веб-служба не отвечает на 127.0.0.1:8090. Подробности: journalctl -u n-mail -n 50"
  fi
fi

echo
say "Готово. n. mail установлен."
echo "   ${c_dim}Терминал:${c_off}      nmail"
echo "   ${c_dim}Веб (локально):${c_off} http://127.0.0.1:8090 (наружу через nginx: см. README.md, разделы DNS и сертификат)"
echo "   ${c_dim}Журнал веба:${c_off}    journalctl -u n-mail -f"
if [[ $NEED_SETUP -eq 1 ]]; then
  echo
  warn "Конфигурация не завершена: сейчас указан домен-пример example.com и не заданы пользователи."
  echo "   Укажите свой домен и пользователей командой:  sudo nmail setup"
  echo "   (или отредактируйте /etc/n-mail/config.json и выполните: sudo systemctl restart n-mail)"
fi
echo
