"""n.bots — менеджер и ядро Telegram-ботов n.suite."""
__version__ = "1.4.1"
PRODUCT = "n.bots"

import os as _os
import sys as _sys
try:
    import nui as _nui
except ImportError:  # pragma: no cover
    _repo_ui = _os.path.normpath(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "n.ui"))
    if _os.path.isdir(_os.path.join(_repo_ui, "nui")):
        _sys.path.insert(0, _repo_ui)

try:
    import nproxy as _nproxy
except ImportError:  # pragma: no cover
    _repo_proxy = _os.path.normpath(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "n.proxy"))
    if _os.path.isdir(_os.path.join(_repo_proxy, "nproxy")):
        _sys.path.insert(0, _repo_proxy)
