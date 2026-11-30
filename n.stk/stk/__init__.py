"""n. VPS STK 2 — Simple ToolKit для Ubuntu VPS."""

__version__ = "2.3.0"
__codename__ = "Aurora"
PRODUCT = "n. VPS STK 2"

# n.ui — общая библиотека интерфейса. В установленном релизе она лежит рядом (кладёт установщик);
# при запуске из репозитория берём соседнюю папку n.ui.
import os as _os
import sys as _sys
try:
    import nui as _nui  # noqa: F401
except ImportError:  # pragma: no cover
    _repo_ui = _os.path.normpath(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "n.ui"))
    if _os.path.isdir(_os.path.join(_repo_ui, "nui")):
        _sys.path.insert(0, _repo_ui)
