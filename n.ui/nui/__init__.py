"""n.ui — общая библиотека визуала n.suite (терминальный UI без зависимостей).

Использование:
    from nui import term as ui
    ui.configure("n.bots", "1.0.0", "Telegram-боты", config_loader=my_loader)
    with ui.Term() as t:
        ui.menu(t, "Главное меню", [("a", "Пункт", "описание")])
"""
__version__ = "1.0.0"
from . import term  # noqa: E402,F401
