"""n.panel — веб-панель администрирования сервера в стиле классического рабочего стола."""

__version__ = "1.0.0"
PRODUCT = "n.panel"

import os as _os
import sys as _sys
try:
    import nui as _nui  # noqa: F401
except ImportError:  # pragma: no cover
    _repo_ui = _os.path.normpath(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "n.ui"))
    if _os.path.isdir(_os.path.join(_repo_ui, "nui")):
        _sys.path.insert(0, _repo_ui)
