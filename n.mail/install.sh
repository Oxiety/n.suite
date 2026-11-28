#!/usr/bin/env bash
# n. mail — установщик. Запуск: sudo bash install.sh [--no-service]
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
[[ "${1:-}" == "--no-service" ]] && WITH_SERVICE=0

c_ok=$'\e[38;5;183m'; c_err=$'\e[38;5;204m'; c_dim=$'\e[38;5;245m'; c_off=$'\e[0m'
say()  { printf '%s\n' "${c_ok}▸${c_off} $*"; }
warn() { printf '%s\n' "${c_err}!${c_off} $*" >&2; }
die()  { warn "$*"; exit 1; }

[[ $EUID -eq 0 ]] || die "Запусти установщик через sudo:  sudo bash install.sh"
echo; echo "  n. mail — установка (версия $VERSION)"; echo

command -v python3 >/dev/null || die "Не найден python3. Установи: sudo apt install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Нужен Python 3.10 или новее (в Ubuntu 22.04+ он есть)."
command -v systemctl >/dev/null || { warn "systemctl не найден — веб-служба не будет установлена."; WITH_SERVICE=0; }
if command -v dovecot >/dev/null; then say "Dovecot найден"; else warn "Dovecot не найден на этой машине — клиент рассчитан на IMAP на 127.0.0.1:993."; fi

if [[ -e "$BIN/nmail" ]] && ! grep -q "$MARK" "$BIN/nmail" 2>/dev/null; then
  die "$BIN/nmail уже существует и не принадлежит n. mail. Ничего не изменено."
fi
if [[ $WITH_SERVICE -eq 1 && -e "$UNIT" ]] && ! grep -q "n. mail" "$UNIT" 2>/dev/null; then
  die "$UNIT уже существует и не принадлежит n. mail. Ничего не изменено."
fi

say "Проверяю код на этой версии Python…"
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
_nmail() { COMPREPLY=( $(compgen -W "web list send version help" -- "${COMP_WORDS[COMP_CWORD]}") ); }
complete -F _nmail nmail
COMP
fi

mkdir -p /etc/n-mail
if [[ ! -f /etc/n-mail/config.json ]]; then
  cp "$ROOT/packaging/config.example.json" /etc/n-mail/config.json
  chmod 644 /etc/n-mail/config.json
  say "Создан конфиг /etc/n-mail/config.json (значения под northling.space)"
else
  say "Конфиг /etc/n-mail/config.json уже есть — оставлен без изменений"
fi

say "Самопроверка…"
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
    warn "Веб-служба не отвечает на 127.0.0.1:8090. Смотри: journalctl -u n-mail -n 50"
  fi
fi

echo
say "Готово! n. mail установлен."
echo "   ${c_dim}Терминал:${c_off}      nmail"
echo "   ${c_dim}Веб (локально):${c_off} http://127.0.0.1:8090  — наружу через nginx, см. README.md (DNS + сертификат)"
echo "   ${c_dim}Журнал веба:${c_off}    journalctl -u n-mail -f"
echo
