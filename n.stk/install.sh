#!/usr/bin/env bash
# n. VPS STK 2 — установщик. Запуск: sudo bash install.sh
# Безопасно ставится рядом с VPS STK 1: другие каталоги и другие команды (stk, dummy-nginx).
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/stk/__init__.py")"
BASE="/opt/n-vps-stk"
REL="$BASE/releases/$VERSION"
BIN="/usr/local/bin"
MARK="# n-vps-stk launcher"

c_ok=$'\e[38;5;183m'; c_err=$'\e[38;5;204m'; c_dim=$'\e[38;5;245m'; c_off=$'\e[0m'
say()  { printf '%s\n' "${c_ok}▸${c_off} $*"; }
warn() { printf '%s\n' "${c_err}!${c_off} $*" >&2; }
die()  { warn "$*"; exit 1; }

[[ $EUID -eq 0 ]] || die "Запусти установщик через sudo:  sudo bash install.sh"

echo
echo "  n. VPS STK 2 — установка (версия $VERSION)"
echo

# ── проверки окружения ──
command -v python3 >/dev/null || die "Не найден python3. Установи: sudo apt install python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Нужен Python 3.10 или новее (в Ubuntu 22.04+ он есть)."
if [[ -r /etc/os-release ]]; then . /etc/os-release; say "Система: ${PRETTY_NAME:-unknown}"; [[ "${ID:-}" == "ubuntu" ]] || warn "Это не Ubuntu — должно работать, но проверялось на Ubuntu 22.04/24.04."; fi
command -v systemctl >/dev/null || warn "systemctl не найден — разделы про службы работать не будут."
command -v nginx >/dev/null && say "nginx найден" || warn "nginx не установлен — dummy-nginx попросит его поставить (sudo apt install nginx)."
if [[ -d /opt/vps-toolkit ]]; then say "Найден VPS STK 1 (/opt/vps-toolkit) — он не будет затронут и останется доступен из меню STK 2."; fi

# ── защита от перезаписи чужих файлов ──
for name in stk dummy-nginx; do
  if [[ -e "$BIN/$name" ]] && ! grep -q "$MARK" "$BIN/$name" 2>/dev/null; then
    die "$BIN/$name уже существует и не принадлежит STK 2. Ничего не изменено."
  fi
done

# ── проверка синтаксиса на этой версии Python (до любых изменений) ──
say "Проверяю код на этой версии Python…"
python3 -B - "$ROOT/stk" <<'PY'
import sys, pathlib
bad = 0
for p in pathlib.Path(sys.argv[1]).rglob("*.py"):
    try:
        compile(p.read_text(encoding="utf-8"), str(p), "exec")
    except SyntaxError as e:
        print(f"  ошибка в {p}: {e}"); bad += 1
sys.exit(1 if bad else 0)
PY

# ── установка релиза ──
say "Копирую файлы в $REL"
mkdir -p "$BASE/releases"
rm -rf "$REL.new"; mkdir -p "$REL.new"
# n.ui — общая библиотека интерфейса: из репозитория (../n.ui) или из собранного пакета (./nui)
NUI_SRC=""
for c in "$ROOT/nui" "$ROOT/../n.ui/nui"; do [[ -d "$c" ]] && { NUI_SRC="$c"; break; }; done
[[ -n "$NUI_SRC" ]] || die "Не найдена библиотека n.ui (ожидалась рядом: ../n.ui/nui)."
cp -a "$ROOT/stk" "$REL.new/stk"
cp -a "$NUI_SRC" "$REL.new/nui"
cp -a "$ROOT/README.md" "$ROOT/CHANGELOG.md" "$REL.new/" 2>/dev/null || true
find "$REL.new" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$REL.new"; chmod -R go-w,a+rX "$REL.new"
rm -rf "$REL"; mv "$REL.new" "$REL"

PREV=""; [[ -L "$BASE/current" ]] && PREV="$(readlink "$BASE/current")"
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"

# ── лаунчеры ──
write_launcher() {  # имя  модуль
  cat > "$BIN/$1" <<LAUNCH
#!/bin/sh
$MARK
export PYTHONPATH="$BASE/current\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 -B -m $2 "\$@"
LAUNCH
  chmod 755 "$BIN/$1"
}
write_launcher stk stk
write_launcher dummy-nginx stk.nginx

# ── автодополнение bash ──
if [[ -d /etc/bash_completion.d ]]; then
  cat > /etc/bash_completion.d/n-vps-stk <<'COMP'
_stk() { COMPREPLY=( $(compgen -W "status sites services ports firewall doctor backup scripts run legacy version help" -- "${COMP_WORDS[COMP_CWORD]}") ); }
_dnx() { COMPREPLY=( $(compgen -W "list add start stop reload test show probe ports remove logs" -- "${COMP_WORDS[COMP_CWORD]}") ); }
complete -F _stk stk
complete -F _dnx dummy-nginx
COMP
fi

# ── каталоги и конфиг (существующий config.json НЕ перезаписывается) ──
mkdir -p /etc/n-vps-stk /var/lib/n-vps-stk/scripts /var/log/n-vps-stk
chmod 700 /var/lib/n-vps-stk /var/lib/n-vps-stk/scripts
if [[ ! -f /etc/n-vps-stk/config.json ]]; then
  PYTHONPATH="$BASE/current" python3 -B - <<'PY'
import json
from stk import core
cfg = {k: v for k, v in core.DEFAULT_CONFIG.items()}
open("/etc/n-vps-stk/config.json", "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
  chmod 644 /etc/n-vps-stk/config.json
  say "Создан конфиг /etc/n-vps-stk/config.json (значения под твой VPS: Управдом, пути, проверки)"
else
  say "Конфиг /etc/n-vps-stk/config.json уже есть — настройки сохранены"
fi

# ── миграция: Управдом больше не часть STK 2 (убираем из конфига, если остался от версии 2.0.0) ──
PYTHONPATH="$BASE/current" python3 -B - <<'PY'
import json
p = "/etc/n-vps-stk/config.json"
cfg = json.load(open(p, encoding="utf-8"))
changed = False
if "upravdom" in cfg.get("services", []):
    cfg["services"].remove("upravdom"); changed = True
for key in ("backup_profiles", "app_updaters"):
    if "upravdom" in cfg.get(key, {}):
        del cfg[key]["upravdom"]; changed = True
hc = cfg.get("health_checks", [])
keep = [h for h in hc if "правдом" not in h.get("name", "")]
if len(keep) != len(hc):
    cfg["health_checks"] = keep; changed = True
if not cfg.get("backup_profiles"):
    from stk import core
    cfg["backup_profiles"] = core.DEFAULT_CONFIG["backup_profiles"]; changed = True
cfg.setdefault("ui", {}).setdefault("mode", "auto"); cfg["ui"].setdefault("mouse", True)
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
print("MIGRATED" if changed else "")
PY

# ── самопроверка; при провале откат на прошлую версию ──
say "Самопроверка…"
if ! "$BIN/stk" --selftest; then
  warn "Самопроверка не пройдена."
  if [[ -n "$PREV" && -d "$PREV" ]]; then ln -sfn "$PREV" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; warn "Возвращена предыдущая версия."; fi
  exit 1
fi

echo
say "Готово! n. VPS STK 2 установлен."
echo "   ${c_dim}Меню:${c_off}          stk"
echo "   ${c_dim}Сайты (как IIS):${c_off} dummy-nginx"
echo "   ${c_dim}Справка:${c_off}       stk help"
echo "   ${c_dim}С телефона:${c_off}    открой stk в Termius — вид подстроится сам (или в меню: «Вид»)"
echo
