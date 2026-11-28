# n.proxy 1.0.0

Общая библиотека HTTP/HTTPS-прокси для программ n.suite. Только стандартная библиотека Python 3.10+.

## Возможности

- HTTP proxy с HTTPS CONNECT.
- Авторизация Basic (логин/пароль).
- Единая конфигурация для процессов, работающих от root и группы `nbots`.
- Безопасная запись конфигурации: `root:nbots`, права `640`.
- Проверка доступа к Telegram Bot API без токена.
- SOCKS5 намеренно не поддерживается в первой версии: `urllib` не предоставляет SOCKS-клиент из стандартной библиотеки.

## Конфигурация

Файл по умолчанию: `/etc/n-suite/proxy.json`.

Управление через `sudo nbots proxy`. Пароль не передаётся в аргументах командной строки и не выводится в интерфейс.

## Использование из Python

```python
from nproxy import build_opener

opener = build_opener()
with opener.open("https://api.telegram.org", timeout=15) as response:
    print(response.status)
```

Переменная `NPROXY_CONFIG` позволяет указать альтернативный путь к конфигурации, например в тестах.
