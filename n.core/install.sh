#!/usr/bin/env bash
# n.suite (менеджер набора) — установщик. Запуск: sudo bash install.sh
# Релизы в /opt/n-core/releases/<версия>, ссылка current, откат при провале самопроверки.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/nsuite/__init__.py")"
BASE="/opt/n-core"
REL="$BASE/releases/$VERSION"
BIN="/usr/local/bin"
MARK="# n-core launcher"

say()  { printf '%s\n' "▸ $*"; }
die()  { printf '%s\n' "! $*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Запустите установщик через sudo:  sudo bash install.sh"
command -v python3 >/dev/null || die "Не найден python3. Установите: sudo apt install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Нужен Python 3.10 или новее."
if [[ -e "$BIN/nsuite" ]] && ! grep -q "$MARK" "$BIN/nsuite" 2>/dev/null; then
  die "$BIN/nsuite уже существует и не принадлежит n.suite. Ничего не изменено."
fi

NUI_SRC=""
for c in "$ROOT/nui" "$ROOT/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."

say "Копирую файлы в $REL"
mkdir -p "$BASE/releases"
rm -rf "$REL.new"; mkdir -p "$REL.new"
cp -a "$ROOT/nsuite" "$REL.new/nsuite"
cp -a "$NUI_SRC" "$REL.new/nui"
find "$REL.new" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$REL.new"; chmod -R go-w,a+rX "$REL.new"
rm -rf "$REL"; mv "$REL.new" "$REL"

PREV=""; [[ -L "$BASE/current" ]] && PREV="$(readlink "$BASE/current")"
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"

if [[ -e "$BIN/nhelp" ]] && ! grep -q "$MARK" "$BIN/nhelp" 2>/dev/null; then
  die "$BIN/nhelp уже существует и не принадлежит n.suite. Ничего не изменено."
fi

cat > "$BIN/nhelp" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m nsuite nhelp "\$@"
LAUNCH
chmod 755 "$BIN/nhelp"

cat > "$BIN/nsuite" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m nsuite "\$@"
LAUNCH
chmod 755 "$BIN/nsuite"

say "Самопроверка…"
if ! "$BIN/nsuite" --selftest; then
  if [[ -n "$PREV" && -d "$PREV" ]]; then ln -sfn "$PREV" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; say "Возвращена предыдущая версия."; fi
  exit 1
fi
ls -1dv "$BASE"/releases/* 2>/dev/null | head -n -3 | xargs -r rm -rf
say "Готово: команды  nsuite  и  nhelp (краткая справка)"
