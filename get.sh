#!/usr/bin/env bash
# n.suite — установка без клона репозитория: скачивается только то, что выбрано.
#   curl -fsSL https://raw.githubusercontent.com/Oxiety/n.suite/main/get.sh | sudo bash -s -- mail bots
#   curl -fsSL …/get.sh | sudo bash -s -- --all
#   curl -fsSL …/get.sh | sudo bash              (без аргументов — интерактивный выбор, нужен терминал)
set -Eeuo pipefail
URL="${NSUITE_URL:-https://github.com/Oxiety/n.suite}"
command -v git >/dev/null || { echo "Нужен git: sudo apt install git" >&2; exit 1; }
command -v python3 >/dev/null || { echo "Нужен python3: sudo apt install python3" >&2; exit 1; }
SRC="${NSUITE_SRC:-/var/cache/n-suite/src}"
mkdir -p "$(dirname "$SRC")"
if [[ -d "$SRC/.git" ]]; then
  git -C "$SRC" fetch --depth 1 origin -q && git -C "$SRC" reset --hard FETCH_HEAD -q
else
  rm -rf "$SRC"
  git clone --depth 1 --filter=blob:none --sparse "$URL" "$SRC" -q
fi
git -C "$SRC" sparse-checkout add n.ui n.core >/dev/null
# узнаём, какие каталоги нужны выбранным программам, и докачиваем только их
DIRS="$(PYTHONPATH="$SRC/n.core:$SRC/n.ui" python3 -B -m nsuite dirs "$@" 2>/dev/null || true)"
[[ -n "$DIRS" ]] && git -C "$SRC" sparse-checkout add $DIRS >/dev/null
# менеджер сам себя ставит, чтобы потом работали  nsuite update / status / remove
NSUITE_REPO="$SRC" bash "$SRC/n.core/install.sh"
if [[ $# -eq 0 ]]; then
  NSUITE_REPO="$SRC" exec nsuite </dev/tty      # интерактивный выбор (stdin занят конвейером)
fi
NSUITE_REPO="$SRC" exec nsuite install "$@"
