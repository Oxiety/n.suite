#!/usr/bin/env bash
# n.exp (файловый менеджер) — установщик. Запуск: sudo bash install.sh [-y]
#   -y (или NSUITE_YES=1) — без вопросов доустановить через apt-get текстовый редактор nano (для клавиши E).
# Релизы в /opt/n-exp/releases/<версия>, ссылка current, откат при провале самопроверки.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/nexp/__init__.py")"
BASE="/opt/n-exp"
REL="$BASE/releases/$VERSION"
BIN="/usr/local/bin"
MARK="# n-exp launcher"
ASSUME_YES=0
[[ "${NSUITE_YES:-}" == "1" ]] && ASSUME_YES=1
for a in "$@"; do
  case "$a" in
    -y|--yes) ASSUME_YES=1 ;;
    *) printf '%s\n' "! Неизвестный параметр: $a (доступно: -y)" >&2; exit 2 ;;
  esac
done

say()  { printf '%s\n' "▸ $*"; }
warn() { printf '%s\n' "! $*" >&2; }
die()  { printf '%s\n' "! $*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Запустите установщик через sudo:  sudo bash install.sh"
command -v python3 >/dev/null || die "Не найден python3. Установите: sudo apt-get install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Нужен Python 3.10 или новее."
if [[ -e "$BIN/nexp" ]] && ! grep -q "$MARK" "$BIN/nexp" 2>/dev/null; then
  die "$BIN/nexp уже существует и не принадлежит n.exp. Ничего не изменено."
fi

# Текстовый редактор нужен только для клавиши E (правка файла); без него остальное работает.
if ! command -v nano >/dev/null && ! command -v vim >/dev/null && ! command -v vi >/dev/null && [[ -z "${EDITOR:-}" ]]; then
  if [[ $ASSUME_YES -eq 1 ]] && command -v apt-get >/dev/null; then
    if DEBIAN_FRONTEND=noninteractive apt-get install -y nano >/dev/null 2>&1 \
       || { DEBIAN_FRONTEND=noninteractive apt-get update >/dev/null 2>&1 && DEBIAN_FRONTEND=noninteractive apt-get install -y nano >/dev/null 2>&1; }; then
      say "Установлен текстовый редактор nano"
    else
      warn "Не удалось установить nano (нет сети?). Позже: sudo apt-get install nano. Установка n.exp продолжается."
    fi
  else
    warn "Текстовый редактор не найден: клавиша E (правка файла) не заработает. Установите: sudo apt-get install nano (или запустите установщик с -y)."
  fi
fi

NUI_SRC=""
for c in "$ROOT/nui" "$ROOT/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."

say "Копирую файлы в $REL"
mkdir -p "$BASE/releases"
rm -rf "$REL.new"; mkdir -p "$REL.new"
cp -a "$ROOT/nexp" "$REL.new/nexp"
cp -a "$NUI_SRC" "$REL.new/nui"
find "$REL.new" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$REL.new"; chmod -R go-w,a+rX "$REL.new"
rm -rf "$REL"; mv "$REL.new" "$REL"

PREV=""; [[ -L "$BASE/current" ]] && PREV="$(readlink "$BASE/current")"
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"

cat > "$BIN/nexp" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m nexp "\$@"
LAUNCH
chmod 755 "$BIN/nexp"

say "Самопроверка"
if ! "$BIN/nexp" --selftest; then
  if [[ -n "$PREV" && -d "$PREV" ]]; then ln -sfn "$PREV" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; say "Возвращена предыдущая версия."; fi
  exit 1
fi
ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf
say "Готово: команда  nexp"
