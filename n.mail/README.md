# n. mail

Почтовый клиент **n.suite** в двух видах: **веб** (`webmail.northling.space`) и **терминал** (`nmail`).
Работает поверх уже настроенных Postfix + Dovecot, без баз данных и без внешних Python-пакетов
(только стандартная библиотека; Python 3.10+, на Ubuntu 22.04/24.04 он уже есть).
Ставится по тем же правилам, что и n. VPS STK 2.

## Установка
Из репозитория набора (нужна папка `n.ui` рядом) или через единый установщик: `sudo ./install.sh mail` в корне репо.
```bash
unzip n-mail-1.0.0.zip && cd n-mail-1.0.0
sudo bash install.sh              # программа + служба n-mail (127.0.0.1:8090)
sudo bash install.sh --no-service # только терминальный клиент
```
Повторный запуск = обновление (конфиг сохраняется). При провале самопроверки возвращается прошлая версия.
Удаление: `sudo bash uninstall.sh` (`--purge` — вместе с `/etc/n-mail`).

## Терминал
```
nmail                  двухпанельный клиент
nmail list [папка] [N] последние письма (inbox|sent|junk|trash)
nmail send -t КОМУ -s ТЕМА [-a ФАЙЛ] < текст.txt     для скриптов и cron
```
| Клавиша | Действие |
|---|---|
| `↑↓` / `J K` | письма · `PgUp/PgDn`, `Space` — прокрутка текста |
| `Tab`, `1`–`4` | папки: Входящие / Отправленные / Спам / Корзина |
| `Enter` | открыть письмо на весь экран (там `R` ответить, `A` вложения) |
| `N` / `R` / `Shift+R` | новое / ответить / ответить всем (текст — в `$EDITOR`) |
| `D` | удалить (в корзину; из корзины — навсегда, с подтверждением) |
| `M` / `S` | прочитано↔непрочитано / в спам↔назад |
| `A` | сохранить вложения · `U` — обновить · `Q` — выход |

Пароль: спрашивается при старте. Можно `~/.config/nmail/config.toml` (пример: `packaging/config.example.toml`)
с `password_file` (chmod 600). Горячие клавиши работают в русской раскладке.

## Веб: сайт webmail.northling.space
1. **DNS:** A-запись `webmail` → `51.250.4.5` (STK DNS не трогает).
2. **nginx, шаг 1:** `packaging/nginx-webmail-http.conf` → `/etc/nginx/sites-available/webmail.northling.space`, ссылка в `sites-enabled`, `sudo nginx -t && sudo systemctl reload nginx`.
3. **Сертификат:** `sudo certbot certonly --webroot -w /var/www/letsencrypt -d webmail.northling.space`
4. **nginx, шаг 2:** заменить файл на `packaging/nginx-webmail.conf` (HTTPS, прокси на 8090, лимит на `/api/login`), `nginx -t`, reload.

Либо через STK: `dummy-nginx add webmail --type proxy --domain webmail.northling.space --app-port 8090`, потом HTTPS (`H`).
Основной сайт `northling.space` и `mail.northling.space` не затрагиваются.

Служба: `systemctl status n-mail`, журнал `journalctl -u n-mail -f`. Работает от `DynamicUser` с жёсткой изоляцией.

## Как это устроено и что безопасно
- Вход = реальная попытка логина в Dovecot; пускаются только `allowed_users` (по умолчанию `northling`).
- Сессия — случайный токен в `HttpOnly; Secure; SameSite=Strict` cookie с подписью. Пароль хранится **только в памяти** службы; перезапуск службы = все входят заново.
- Блокировка подбора: 5 неудач → 15 минут (по IP и по логину) + лимит в nginx. CSRF: заголовок `X-NMail` + проверка Origin.
- HTML-письма: белый список тегов, `iframe sandbox`, CSP; скрипты, формы, фреймы вырезаются, **внешние картинки по умолчанию выключены** (кнопка «Показать картинки»). Вложения всегда скачиваются, не открываются в браузере.
- Терминал: из писем вырезаются управляющие символы, чтобы письмо не могло «нарисовать» что-то в твоём терминале.
- Отправка идёт через `127.0.0.1:587` (STARTTLS, логин/пароль), копия кладётся в «Отправленные» (Postfix сам этого не делает). Тело письма кодируется в 7-bit, адреса только ASCII/IDN — под `smtputf8_enable = no`.

## Настройка
`/etc/n-mail/config.json` (пример — `packaging/config.example.json`): домен, хосты/порты IMAP и SMTP, `imap_verify: false` (сертификат на `mail.northling.space`, а ходим на 127.0.0.1), `allowed_users`, лимит вложений (20 МБ), `secure_cookie` и т.д. После правки: `sudo systemctl restart n-mail`.

## Тесты
`python3 -m unittest discover -s tests` — фальшивые IMAP/SMTP, на сервере ничего не трогает.
`python3 tests/tui_smoke.py` — прогон терминала в pty.

## Ограничения (v1.0)
Нет поиска по письмам, черновиков, нескольких аккаунтов, папок кроме четырёх. В терминале грузятся последние ~100 писем папки.
