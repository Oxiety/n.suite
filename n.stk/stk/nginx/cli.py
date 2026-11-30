"""dummy-nginx: командная строка (для скриптов) и запуск интерфейса."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from .. import PRODUCT, __version__, core
from nui import term as ui
from . import engine as E

HELP_EPILOG = """\
Без аргументов запускается интерактивный интерфейс (как IIS Manager, но в терминале).

Примеры:
  dummy-nginx                         интерфейс
  dummy-nginx list                    таблица сайтов
  dummy-nginx add blog --type static --domain blog.example.com
  dummy-nginx add api --type proxy --domain api.example.com --app-port 3000 --websocket
  dummy-nginx stop blog               остановить сайт
  dummy-nginx start blog              запустить сайт
  dummy-nginx reload                  проверить конфиг и применить
  dummy-nginx show blog               показать конфиг
  dummy-nginx logs blog --error -n 50
  dummy-nginx git add northling       сайт northling.space из GitHub (Oxiety/northling)
  dummy-nginx git update northling    подтянуть новое  (--force — принудительно, --yes без вопросов)
  dummy-nginx git undo northling      отменить последнее обновление
"""


def _p(msg: str = "") -> None:
    print(msg)


def _need_nginx() -> None:
    if not E.nginx_bin():
        sys.stderr.write("nginx не установлен: sudo apt install nginx\n")
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="dummy-nginx", description=f"dummy-nginx — менеджер сайтов nginx · {PRODUCT}",
                                 epilog=HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"dummy-nginx {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    l = sub.add_parser("list", help="список сайтов")
    l.add_argument("--json", action="store_true")
    for n, h in (("start", "запустить сайт"), ("stop", "остановить сайт"), ("show", "показать конфиг"),
                 ("probe", "проверить ответ сайта")):
        x = sub.add_parser(n, help=h)
        x.add_argument("name")
    sub.add_parser("reload", help="проверить конфигурацию и применить (reload)")
    sub.add_parser("test", help="nginx -t")
    sub.add_parser("ports", help="какие порты заняты, свободный порт")
    rm = sub.add_parser("remove", help="удалить сайт из nginx (файлы сайта не трогаются)")
    rm.add_argument("name")
    rm.add_argument("--yes", action="store_true", help="не спрашивать подтверждения")
    lg = sub.add_parser("logs", help="последние строки журнала сайта")
    lg.add_argument("name")
    lg.add_argument("--error", action="store_true", help="журнал ошибок (по умолчанию — доступа)")
    lg.add_argument("-n", type=int, default=50)
    ad = sub.add_parser("add", help="создать сайт без мастера")
    ad.add_argument("name")
    ad.add_argument("--type", choices=["static", "proxy", "redirect"], default="static")
    ad.add_argument("--domain", action="append", default=[], help="домен (можно несколько раз)")
    ad.add_argument("--port", type=int, default=80, help="порт nginx для сайта (по умолчанию 80)")
    ad.add_argument("--root", help="папка статического сайта (по умолчанию /var/www/<имя>)")
    ad.add_argument("--app-port", type=int, help="порт приложения для type=proxy")
    ad.add_argument("--websocket", action="store_true")
    ad.add_argument("--spa", action="store_true")
    ad.add_argument("--to", help="адрес для type=redirect")
    ad.add_argument("--no-start", action="store_true", help="создать, но не запускать")
    g = sub.add_parser("git", help="сайты из GitHub: add / status / update / undo / unlink / list")
    g.add_argument("action", choices=["list", "add", "status", "update", "undo", "unlink"])
    g.add_argument("name", nargs="?")
    g.add_argument("repo", nargs="?", help="владелец/репо; для готовых (northling) можно не указывать")
    g.add_argument("--branch", default=None)
    g.add_argument("--domain", action="append", default=[])
    g.add_argument("--force", action="store_true", help="принудительно: сайт станет точной копией репозитория")
    g.add_argument("--yes", action="store_true", help="не спрашивать подтверждения")
    return ap


def _git_cmd(args) -> int:
    from . import gitsite as G
    from .gittui import plan_lines
    a, name = args.action, args.name
    if a == "list":
        d = G.load()
        for n, c in sorted(d.items()):
            print(f"{n:<16}{G.short_repo(c['url']):<34}{c['branch']:<10}{(c.get('deployed') or '—')[:7]}")
        if not d:
            print("Пока нет сайтов из GitHub. Добавить: dummy-nginx git add northling")
        return 0
    if not name:
        sys.stderr.write("Укажи имя сайта.\n")
        return 2
    if a == "add":
        pre = G.PRESETS.get(name, {})
        repo = args.repo or pre.get("repo")
        branch = args.branch or pre.get("branch", "main")
        if not repo:
            sys.stderr.write("Укажи репозиторий: dummy-nginx git add NAME владелец/репо\n")
            return 2
        if E.get_site(name):
            ok, msg = G.link(name, repo, branch)
            if ok:
                _p(f"Сайт «{name}» привязан к {repo}. Обновить: dummy-nginx git update {name}")
                return 0
        else:
            doms = [d.lower() for d in (args.domain or pre.get("domains", []))]
            ok, msg = G.create_site(name, repo, branch, doms)
        _p(msg) if ok else sys.stderr.write(msg + "\n")
        return 0 if ok else 1
    if a == "undo":
        ok, msg = G.undo(name)
        _p(msg) if ok else sys.stderr.write(msg + "\n")
        return 0 if ok else 1
    if a == "unlink":
        G.unlink(name)
        _p("Отвязано, файлы сайта остались.")
        return 0
    if a == "status":
        d = G.describe(name)
        if not d:
            sys.stderr.write("Сайт не привязан к GitHub.\n")
            return 1
        _p(f"{d['repo']} · ветка {d['branch']} · на сайте {d['deployed'] or '—'} {d['subject']}")
    plan, err = G.make_plan(name, force=args.force)
    if not plan:
        sys.stderr.write(err + "\n")
        return 1
    for ln in plan_lines(plan):
        _p(ln)
    if a == "status" or plan.empty:
        _p("Сайт актуален." if plan.empty else "Применить: dummy-nginx git update " + name)
        return 0
    if args.force and not args.yes:
        sys.stderr.write("Принудительное обновление удаляет лишние файлы и правки на сервере. Добавь --yes, если уверен.\n")
        return 1
    ok, msg = G.apply(plan)
    _p(msg) if ok else sys.stderr.write(msg + "\n")
    return 0 if ok else 1


def _find(name: str) -> E.Site:
    s = E.get_site(name)
    if not s:
        sys.stderr.write(f"Сайт «{name}» не найден. Список: dummy-nginx list\n")
        sys.exit(1)
    return s


def _report(out: E.Outcome) -> int:
    if out.ok:
        _p(out.message)
        if out.detail:
            _p(out.detail)
        return 0
    sys.stderr.write(out.message + "\n")
    if out.detail:
        sys.stderr.write(out.detail + "\n")
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    argv = core.consume_mode_flags(list(sys.argv[1:] if argv is None else argv))
    core.setup_ui()
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.cmd is None:
        core.ensure_root(["stk.nginx"] + argv)
        from nui import term as U
        from . import tui
        try:
            with U.Term() as term:
                tui.run(term)
        except U.NotInteractive as exc:
            sys.stderr.write(f"{exc}\nДля скриптов используй подкоманды: dummy-nginx --help\n")
            return 2
        except (KeyboardInterrupt, EOFError):
            pass
        return 0
    if args.cmd in ("--help",):
        ap.print_help()
        return 0
    core.ensure_root(["stk.nginx"] + argv)
    _need_nginx()
    if args.cmd == "git":
        return _git_cmd(args)
    if args.cmd == "list":
        sites = E.list_sites()
        if args.json:
            print(json.dumps([{**s.meta(), "enabled": s.enabled, "managed": s.managed, "file": s.file} for s in sites],
                             ensure_ascii=False, indent=2))
            return 0
        if not sites:
            _p("Сайтов нет. Создай: dummy-nginx add NAME --domain example.com")
            return 0
        _p(f"{'СОСТОЯНИЕ':<12}{'САЙТ':<20}{'ДОМЕНЫ':<30}{'ПОРТ':<8}ЦЕЛЬ")
        for s in sites:
            port = ",".join(map(str, s.ports_seen or [s.port]))
            target = s.root if s.type == "static" else (f"127.0.0.1:{s.upstream_port}" if s.type == "proxy" else (s.redirect_to or s.target_seen))
            _p(f"{s.state:<12}{s.name:<20}{(' '.join(s.domains) or '—'):<30}{port:<8}{target}")
        return 0
    if args.cmd in ("start", "stop"):
        _find(args.name)
        return _report(E.set_enabled(args.name, args.cmd == "start"))
    if args.cmd == "reload":
        return _report(E.reload_site(""))
    if args.cmd == "test":
        r = E.nginx_test()
        _p(r.text)
        return r.rc
    if args.cmd == "show":
        sys.stdout.write(core.read_text(_find(args.name).file))
        return 0
    if args.cmd == "probe":
        s = _find(args.name)
        ok, desc = E.probe(s)
        _p(desc)
        return 0 if ok else 1
    if args.cmd == "ports":
        for l in sorted(E.listeners(), key=lambda x: x.port):
            if l.proto.startswith("tcp"):
                _p(f"{l.port:<7}{'public' if l.public else 'local':<8}{l.process}")
        _p(f"\nСвободный порт: {E.free_port()}")
        return 0
    if args.cmd == "remove":
        s = _find(args.name)
        if not args.yes:
            if input(f"Удалить сайт «{s.name}»? Введи имя для подтверждения: ").strip() != s.name:
                _p("Отменено.")
                return 1
        return _report(E.delete_site(args.name))
    if args.cmd == "logs":
        s = _find(args.name)
        path = s.log_paths()[1 if args.error else 0]
        from .tui import tail_lines
        for ln in tail_lines(core.P(path), args.n):
            _p(ln)
        return 0
    if args.cmd == "add":
        err = E.validate_name(args.name, [s.name for s in E.list_sites()])
        if err:
            sys.stderr.write(err + "\n")
            return 2
        doms = [d.lower() for d in args.domain]
        for d in doms:
            e2 = E.validate_domains(d)
            if e2:
                sys.stderr.write(e2 + "\n")
                return 2
        site = E.Site(name=args.name, file="", managed=True, type=args.type, domains=doms, port=args.port,
                      websocket=args.websocket, spa=args.spa)
        if args.type == "static":
            site.root = args.root or (E.web_root().rstrip("/") + "/" + args.name)
            e3 = E.validate_path(site.root)
            if e3:
                sys.stderr.write(e3 + "\n")
                return 2
        elif args.type == "proxy":
            if not args.app_port:
                sys.stderr.write("Для type=proxy укажи --app-port\n")
                return 2
            site.upstream_port = args.app_port
        else:
            if not args.to or E.validate_url(args.to):
                sys.stderr.write("Для type=redirect укажи корректный --to https://...\n")
                return 2
            site.redirect_to = args.to
        for it in E.check_issues(site):
            sys.stderr.write(("ОШИБКА: " if it.level == "error" else "Внимание: ") + it.text + "\n")
        return _report(E.save_site(site, start=not args.no_start, creating=True))
    ap.print_help()
    return 0
