#!/usr/bin/env bash
# n.suite — единый установщик из клона репозитория.
#   sudo ./install.sh                   интерактивный выбор программ
#   sudo ./install.sh mail bots         поставить выбранные
#   sudo ./install.sh --all             поставить всё
#   ./install.sh status | list | help
# Без клона: curl -fsSL https://raw.githubusercontent.com/Oxiety/n.suite/main/get.sh | sudo bash -s -- mail bots
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
command -v python3 >/dev/null || { echo "Не найден python3: sudo apt install python3" >&2; exit 1; }
export PYTHONPATH="$ROOT/n.core:$ROOT/n.ui${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -B -m nsuite "$@"
