"""Внешние зависимости n.bots: что нужно, зачем и какой командой ставить (Ubuntu 22.04/24.04).

Единое место для подсказок: любое сообщение «не найден X» должно говорить, что поставить и как.
Установщик (install.sh) ставит то же самое автоматически при -y / NSUITE_YES=1.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from typing import Dict, List, Optional

EXTRA_PATH = ["/usr/local/bin", "/opt/deno/bin", "/usr/local/deno/bin", "/snap/bin"]
PIPX_INSTALL = "sudo apt install -y pipx && sudo PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install yt-dlp"
DENO_INSTALL = "sudo apt install -y unzip curl && curl -fsSL https://deno.land/install.sh | sudo DENO_INSTALL=/usr/local sh"

# имя -> (зачем нужно, команда установки)
INFO: Dict[str, Dict[str, str]] = {
    "ffmpeg": {"why": "перекодирование звука в n.music", "cmd": "sudo apt install -y ffmpeg"},
    "yt-dlp": {"why": "поиск и скачивание треков в n.music", "cmd": PIPX_INSTALL},
    "deno": {"why": "JS-проверка YouTube для yt-dlp (n.music)", "cmd": DENO_INSTALL},
    "pillow": {"why": "сжатие больших картинок перед загрузкой на сайт (без него они грузятся как есть)",
               "cmd": "sudo apt install -y python3-pil"},
    "polkit": {"why": "кнопка «Перезапустить» у Сторожа",
               "cmd": "sudo apt install -y polkitd pkexec   (на Ubuntu 22.04: sudo apt install -y policykit-1)"},
}


def find_bin(name: str) -> Optional[str]:
    return shutil.which(name, path=os.pathsep.join([os.environ.get("PATH", ""), *EXTRA_PATH]))


def has_pillow() -> bool:
    return importlib.util.find_spec("PIL") is not None


def has_polkit() -> bool:
    return bool(find_bin("pkaction") or find_bin("pkexec") or os.path.isdir("/usr/lib/polkit-1")
                or os.path.isdir("/usr/libexec/polkitd"))


def hint(name: str) -> str:
    """«Установите: <команда>» для зависимости."""
    return "Установите: " + INFO[name]["cmd"]


def need(name: str) -> str:
    """Готовая фраза «<имя> не найден (<зачем>). Установите: <команда>»."""
    label = {"pillow": "Pillow (python3-pil)", "polkit": "polkit"}.get(name, name)
    return f"{label} не найден ({INFO[name]['why']}). {hint(name)}"


def missing(names: List[str]) -> List[str]:
    probe = {"ffmpeg": lambda: find_bin("ffmpeg"), "deno": lambda: find_bin("deno"),
             "yt-dlp": lambda: find_bin("yt-dlp") or importlib.util.find_spec("yt_dlp"),
             "pillow": has_pillow, "polkit": has_polkit}
    return [n for n in names if not probe[n]()]
