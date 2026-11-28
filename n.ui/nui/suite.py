"""Связь программ n.suite: манифест набора, реестр установленного, общий конфиг.

Только стандартная библиотека. Все пути можно сдвинуть переменной NSUITE_ROOT (для тестов),
каталог настроек набора — NSUITE_ETC (по умолчанию /etc/n-suite).

    from nui import suite
    suite.config().get("domain")        # общий конфиг набора (если есть)
    suite.detect()["mail"].version      # что реально стоит на машине
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

_MANIFEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "suite.json")


def root_prefix() -> str:
    return os.environ.get("NSUITE_ROOT", "")


def R(path: str) -> str:
    """Системный путь с учётом NSUITE_ROOT."""
    return root_prefix() + path if path.startswith("/") else path


def etc_dir() -> str:
    return os.environ.get("NSUITE_ETC") or R("/etc/n-suite")


# ───────────────────────── манифест ─────────────────────────

def manifest() -> Dict[str, Any]:
    with open(_MANIFEST, encoding="utf-8") as f:
        return json.load(f)


def components() -> Dict[str, Dict[str, Any]]:
    return manifest()["components"]


def resolve(selected: List[str]) -> List[str]:
    """Выбранные программы + всё, что им нужно, в порядке установки (зависимости раньше)."""
    comps = components()
    out: List[str] = []
    seen: set = set()

    def visit(cid: str, chain: tuple = ()) -> None:
        if cid not in comps:
            raise KeyError(cid)
        if cid in chain:
            raise ValueError("циклическая зависимость: " + " → ".join(chain + (cid,)))
        if cid in seen:
            return
        for dep in comps[cid].get("requires", []):
            visit(dep, chain + (cid,))
        seen.add(cid)
        out.append(cid)

    for c in selected:
        visit(c)
    return out


def source_version(repo_root: str, cid: str) -> str:
    """Версия компонента из его исходников в репозитории (единственный источник правды)."""
    return _version_in(os.path.join(repo_root, components()[cid]["pkgpath"]))


def _version_in(pkg_dir: str) -> str:
    try:
        with open(os.path.join(pkg_dir, "__init__.py"), encoding="utf-8") as f:
            m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


# ───────────────────────── общий конфиг и реестр ─────────────────────────

def _read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: str, data: Dict[str, Any], mode: int = 0o644) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def config_path() -> str:
    return os.path.join(etc_dir(), "config.json")


def config() -> Dict[str, Any]:
    """Общий конфиг набора: {"domain": "...", "admin": "...", ...}. Нет файла — пустой словарь."""
    return _read_json(config_path())


def save_config(data: Dict[str, Any]) -> None:
    _write_json(config_path(), data)


def registry_path() -> str:
    return os.path.join(etc_dir(), "installed.json")


def registry() -> Dict[str, Any]:
    return _read_json(registry_path())


def register(cid: str, version: str) -> None:
    reg = registry()
    reg[cid] = {"version": version, "installed_at": time.strftime("%Y-%m-%d %H:%M")}
    _write_json(registry_path(), reg)


def unregister(cid: str) -> None:
    reg = registry()
    if reg.pop(cid, None) is not None:
        _write_json(registry_path(), reg)


# ───────────────────────── что реально стоит на машине ─────────────────────────

@dataclass
class State:
    id: str
    title: str
    installed: bool = False
    version: str = ""
    active: Optional[bool] = None        # None — у программы нет службы / systemctl недоступен
    services: List[str] = field(default_factory=list)


def _unit_active(unit: str) -> Optional[bool]:
    if not shutil.which("systemctl") or root_prefix():
        return None
    try:
        r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() == "active"


def detect(with_services: bool = True) -> Dict[str, State]:
    """Сверяет манифест с диском: установленные программы находятся по /opt/<…>/current, а не по реестру,
    поэтому программы, поставленные вручную до единого установщика, тоже видны."""
    out: Dict[str, State] = {}
    for cid, c in components().items():
        st = State(cid, c["title"])
        if c.get("kind") == "lib":
            try:
                from . import __version__ as v
                st.installed, st.version = True, v
            except Exception:  # noqa: BLE001
                pass
            out[cid] = st
            continue
        base = R(c.get("base", ""))
        st.version = _version_in(os.path.join(base, "current", c["pkg"]))
        st.installed = bool(st.version)
        if st.installed and with_services and c.get("units"):
            states = [(u, _unit_active(u)) for u in c["units"]]
            known = [(u, a) for u, a in states if a is not None]
            if known:
                st.services = [u for u, a in known if a]
                st.active = bool(st.services)
        out[cid] = st
    return out
