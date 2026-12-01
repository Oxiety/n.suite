"""Командная строка nbots."""
from __future__ import annotations

import sys
from typing import List, Optional

from . import PRODUCT, __version__, core, registry

HELP = f"""\
{PRODUCT} — менеджер Telegram-ботов n.suite.

  nbots                 интерактивный менеджер
  nbots list            состояние ботов
  nbots start|stop|restart ID    управление службой
  nbots logs ID [N]     последние N строк журнала
  nbots run ID          запустить бота в foreground (для отладки)
  nbots new             добавить своего бота
  nbots sentinel allow СЛУЖБЫ   разрешить Сторожу кнопку «Перезапустить» для этих служб
  nbots music setup|doctor|bench   мастер, диагностика и замер n.music
  nbots proxy           настроить общий HTTP-прокси
  nbots proxy off       отключить прокси
  nbots version

Боты: {', '.join(s.id for s in registry.all_specs())}
"""


def main(argv: Optional[List[str]] = None) -> int:
    argv = core.consume_mode_flags(list(sys.argv[1:] if argv is None else argv))
    cmd = argv[0] if argv else "menu"
    if cmd in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if cmd in ("version", "--version"):
        print(f"{PRODUCT} {__version__}")
        return 0
    if cmd == "--selftest":
        return selftest()
    if cmd == "run":                      # служба работает под пользователем nbots — sudo не нужен
        return run_bot(argv[1:])
    core.ensure_root(["nbots"] + argv)
    from . import manager
    if cmd == "proxy":
        from nui import term as ui
        ui.configure("bots", __version__, "Сетевые настройки")
        try:
            with ui.Term() as term:
                manager.configure_proxy(term, disable=len(argv) > 1 and argv[1] == "off")
        except ui.NotInteractive as exc:
            sys.stderr.write(str(exc) + "\n")
            return 2
        except (KeyboardInterrupt, EOFError):
            pass
        return 0
    if cmd == "sentinel":
        from . import restart_acl
        return restart_acl.cli(argv[1:])
    if cmd == "music":
        return music_cmd(argv[1:])
    if cmd == "new":
        from nui import term as ui
        ui.configure("bots", __version__, "Новый бот")
        try:
            with ui.Term() as term:
                manager.add_bot(term)
        except ui.NotInteractive as exc:
            sys.stderr.write(str(exc) + "\n")
            return 2
        except (KeyboardInterrupt, EOFError):
            pass
        return 0
    if cmd == "menu":
        from nui import term as ui
        ui.configure("bots", __version__, "Telegram-боты")
        try:
            with ui.Term() as term:
                manager.run_app(term)
        except ui.NotInteractive as exc:
            sys.stderr.write(str(exc) + "\n")
            return 2
        except (KeyboardInterrupt, EOFError):
            pass
        return 0
    if cmd == "list":
        for r in manager.rows():
            print(f"{r['id']:<12}{manager.state_text(r):<14}автозапуск: {r['enabled']:<10}{r['desc']}")
        return 0
    if cmd in ("start", "stop", "restart") and len(argv) > 1:
        r = manager.ctl(cmd, argv[1])
        print(r.text or "ok")
        return r.rc
    if cmd == "logs" and len(argv) > 1:
        print("\n".join(manager.logs(argv[1], int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else 100)))
        return 0
    print(f"Неизвестная команда: {cmd}\n\n{HELP}")
    return 2


def music_cmd(args: List[str]) -> int:
    from . import music_setup
    from .audio import Engine
    sub = args[0] if args else "help"
    if sub in ("setup", "doctor"):
        from nui import term as ui
        ui.configure("bots", __version__, "n.music")
        try:
            with ui.Term() as term:
                (music_setup.tui_setup if sub == "setup" else music_setup.tui_doctor)(term, ui)
        except ui.NotInteractive:                      # без терминала доктор печатает отчёт обычным текстом
            if sub == "doctor":
                lines = music_setup.doctor(Engine(log=lambda s: None), core.BotConfig.load("music"))
                print(music_setup.format_doctor(lines))
                return 1 if any(s == music_setup.FAIL for s, _, _ in lines) else 0
            sys.stderr.write("music setup нужен интерактивный терминал\n")
            return 2
        except (KeyboardInterrupt, EOFError):
            pass
        return 0
    if sub == "bench":
        q = " ".join(args[1:]) or "oasis live forever"
        e = Engine(log=lambda s: None)
        try:
            rows = music_setup.bench(e, q, print)
        except Exception as exc:  # noqa: BLE001
            print("Замер не удался: " + e.explain(str(exc)))
            return 1
        print("\nЗамер на этом сервере (без отправки в Telegram):")
        for name, ms in rows:
            print(f"  {name:<40}{ms:>8} мс")
        return 0
    print("Использование: nbots music setup | doctor | bench [запрос]")
    return 2


def run_bot(args: List[str]) -> int:
    if not args:
        print("Использование: nbots run ID")
        return 2
    try:
        spec = registry.spec(args[0])
    except KeyError:
        print("Нет такого бота: " + args[0])
        return 2
    cfg = core.BotConfig.load(spec.id)
    if not cfg.configured:
        print(f"Бот {spec.id} не настроен (нет токена в {cfg.path}). Запустите: sudo nbots")
        return 78
    from .tg import Telegram
    return spec.cls()(cfg, Telegram(cfg.token)).run()


def selftest() -> int:
    ok = True
    for s in registry.all_specs():
        try:
            s.cls()
            print(f"[ OK ] бот {s.id}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"[FAIL] бот {s.id}: {exc}")
    try:
        import nproxy  # noqa: F401
        print(f"[ OK ] n.proxy {nproxy.__version__}")
    except ImportError as exc:
        ok = False
        print(f"[FAIL] n.proxy: {exc}")
    try:
        import nui  # noqa: F401
        print(f"[ OK ] n.ui {nui.__version__}")
    except ImportError as exc:
        ok = False
        print(f"[FAIL] n.ui: {exc}")
    return 0 if ok else 1
