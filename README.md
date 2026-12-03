<div align="center">

# n.suite

**A self-hosted toolkit for your own VPS: server dashboard, nginx manager, webmail, Telegram bots.**
**Набор программ для собственного VPS: пульт сервера, менеджер nginx, веб-почта, Telegram-боты.**

Python 3.10+ · standard library only · Ubuntu 22.04 / 24.04

[English](#english) · [Русский](#русский)

</div>

---

# English

- [What is n.suite](#what-is-nsuite)
- [Installation](#installation)
- [Managing the suite (`nsuite`)](#managing-the-suite-nsuite)
- [How the pieces fit together](#how-the-pieces-fit-together)
- [n.stk — VPS STK 2](#nstk--vps-stk-2)
- [n.exp — file manager](#nexp--file-manager)
- [n.mail](#nmail)
- [n.bots](#nbots)
- [n.proxy, n.ui, n.core](#nproxy-nui-ncore)
- [Security model](#security-model)
- [Development and tests](#development-and-tests)
- [Troubleshooting](#troubleshooting)

## What is n.suite

A set of programs for one small server. Each program works on its own; together they share one interface library, one
config and one installer. There are **no external Python packages** — only the standard library.

| Program | What it does | Version |
|---|---|---|
| **n.proxy** | Shared HTTP/HTTPS proxy library for network modules | 1.0.1 |
| **n.ui** | Shared library: terminal UI, suite manifest, shared config | 1.2.0 |
| **n.core** (`nsuite`) | Suite manager: install, update, remove, status, dependency check, `nhelp` | 1.2.0 |
| **n.exp** (`nexp`) | Terminal file manager: browse, copy, move, trash, archives, permissions; touch-friendly | 1.2.0 |
| **n.panel** (`npanel`) | Web control panel for the server (dark n.ui theme by default, XP/98 themes optional): files, services, processes, users, network, logs | 1.1.0 |
| **n.stk** (VPS STK 2) | Server control panel: nginx, services, ports, backups, firewall, users & SSH, diagnostics | 2.5.0 |
| **n.mail** | Mail client (terminal + web) on top of Postfix/Dovecot | 1.2.0 |
| **n.bots** | Telegram bots: Sentinel (server watcher), n.music, Notes, website uploader | 1.4.1 |

Requirements: Ubuntu 22.04/24.04, Python 3.10+ (preinstalled), `sudo`. Optional extras are named where they matter
(`certbot`, `ufw`, `ffmpeg` + `yt-dlp`, Pillow).

## Installation

Clone and pick programs (dependencies such as n.ui and n.proxy are pulled in automatically):

```bash
git clone https://github.com/Oxiety/n.suite && cd n.suite
sudo ./install.sh                 # interactive: toggle with digits, I to install
sudo ./install.sh mail bots       # only the chosen ones
sudo ./install.sh --all           # everything
./install.sh status               # what is installed and which versions
```

Without cloning — only the selected programs are downloaded (git sparse-checkout):

```bash
curl -fsSL https://raw.githubusercontent.com/Oxiety/n.suite/main/get.sh | sudo bash -s -- mail
```

Options for `install`/`update`: `-o mail:no-service` (terminal client only, no web service), `-y` (no questions),
`--dry-run` (print the plan only). The installer stops on the first error, and each program's installer rolls back to the
previous release if its self-test fails. Running an installer again is an update; configuration is kept.

## Managing the suite (`nsuite`)

After installation the `nsuite` command is available:

| Command | Action |
|---|---|
| `nsuite` | interactive picker |
| `nsuite status` / `nsuite list` | installed versions / what the suite contains |
| `nsuite install mail bots` / `--all` | install selected / everything |
| `nsuite update [programs]` | update installed programs whose version in the repository is newer |
| `nsuite remove mail [--purge]` | remove (`--purge` also removes configs) |
| `nsuite doctor [--fix] [-y]` | check program dependencies (acl, nginx, nano, ffmpeg …); `--fix` installs what is missing via apt-get |
| `nhelp [program]` | short list of every command in the suite and what it is for |

**Updating** is just `sudo nsuite update`. It compares the version in the repository with what is installed, so a change
only ships when the program's version number is bumped. After an n.bots update, running bots are restarted
automatically; stopped bots are left alone. Programs installed by hand before `nsuite` existed are detected via
`/opt/…/current`.

## How the pieces fit together

- **n.ui** and **n.proxy** are shared libraries; installers copy their packages into each release, so every program is
  self-contained. Sources live in `n.ui/` and `n.proxy/`.
- **Manifest** `n.ui/nui/suite.json` describes the programs; versions are read from the packages themselves.
- **Shared config** `/etc/n-suite/config.json` (no secrets): `{"domain": "...", "admin": "..."}`. n.mail reads it today
  (domain and who may log into the web part); a program's own config always wins. Proxy secrets are stored separately
  in `/etc/n-suite/proxy.json` (`640 root:nbots`).
- **Registry** `/etc/n-suite/installed.json`.
- **STK** shows suite programs (section `n`, `stk suite`) and reports stopped services in diagnostics.
- UI environment variables: `NUI_MODE`, `NUI_ASCII`, `NUI_TRUECOLOR` (legacy `STK_*` still work).

---

## n.stk — VPS STK 2

**Simple ToolKit** for an Ubuntu VPS: a terminal control panel with a real interface, wizards, rollbacks and guard rails.
Installs next to VPS STK 1 and does not touch it.

| Section | What it does |
|---|---|
| **Status panel** | CPU/RAM/disks/network/services with gradient bars, live refresh |
| **dummy-nginx** | "IIS Manager" in the terminal: site wizard, start/stop, reload, ports, settings, config view/edit, logs, HTTPS (Let's Encrypt), config rollback |
| **Services** | start/stop/restart/autostart/status/journal; SSH is protected from accidental stop |
| **Ports** | who listens, what is exposed to the internet, which nginx site owns which port |
| **Disks & projects** | usage and the heaviest directories |
| **Logs** | services, nginx, system errors, live follow (`f`) |
| **Docker** | containers, logs, compose projects |
| **Backups** | profiles, sha256, archive check, extract into a sandbox, prune old ones |
| **Permissions** | for people who never learned `chmod`: a **tree of directories** to pick any folder or file (or type the path), rights explained as a house — owner / family (group) / guests × look · change · enter/run. Give a person access (via ACL, without changing the owner), presets («only me», «everyone reads»), a 3×3 checkbox table, change owner, check what a user can *really* do (including a parent folder that blocks the way). Shows a preview with the exact commands, protects system directories, **undo** for the last 20 changes |
| **Firewall** | ufw rules, quick open of 80/443, on/off; **SSH self-lockout protection** |
| **Updates** | `apt upgrade` with confirmation and your own app updaters; **never reboots by itself** |
| **My scripts** | your own `.sh` files inside STK: create, edit, run |
| **Diagnostics** | full health check (replaces `vps-check`) |
| **VPS STK 1** | launches the old menu from inside STK 2 |

Hotkeys work in the Russian keyboard layout too.

**Mobile mode** (Termius and other phone SSH clients). A phone does not identify itself over SSH, so STK detects it by
window width: under 80 columns means compact view. Lists become two-line cards, tapping a menu item opens it (in lists
the first tap selects, the second opens), tapping a bottom hint (`N New site`, `Esc back`) presses that key, long log
lines wrap. Switch manually via **menu → View** (auto → mobile → desktop) or `stk --mobile | --desktop | --auto`.

**Install:** via the suite (`sudo ./install.sh stk`) or standalone from `n.stk/` with `sudo bash install.sh`. Commands
`stk` and `dummy-nginx` are placed in `/usr/local/bin`, the program in `/opt/n-vps-stk/releases/<version>` (symlink
`current`), config in `/etc/n-vps-stk/config.json`. The installer self-tests and rolls back on failure; it never
overwrites foreign files with the same names. STK 1 uses `/opt/vps-toolkit` and `vps*` commands — no overlap.
Uninstall: `sudo bash uninstall.sh` (`--purge` also removes settings and your scripts). nginx sites, backups and STK 1
are never touched.

### dummy-nginx quick start

`dummy-nginx` → **N** (new site). The wizard asks step by step: type (static / app on a port / redirect), name,
domains, port, folder or app port, HTTPS; then checks for conflicts and previews the config.

| Key | Action |
|---|---|
| `Enter` | action menu for the selected site |
| `N` | new site (wizard) |
| `S` | start / stop the site |
| `R` | check the config and apply (graceful reload) |
| `E` | site settings via wizard |
| `C` / `X` | view config / edit in editor (with validation and auto-rollback) |
| `L` | access/error logs, `f` to follow live |
| `T` / `H` / `B` | test response / HTTPS / roll config back |
| `D` | delete site (site files stay; a config copy is kept) |
| `P` / `G` | port map and free port / nginx service |
| `/` | search the list |

**Safe by design.** Every change is: copy of the old config → write → `nginx -t` → `reload`. If the check fails the file
is restored automatically. "Stop" removes the site from `sites-enabled` (files intact). nginx has no per-site restart, so
"Restart" = check + graceful reload without dropping connections. Pre-existing configs show up as "external": you can
start/stop/view/edit them, but the wizard never overwrites them.

**Scripting** (no UI):

```bash
dummy-nginx list
dummy-nginx add blog --type static --domain blog.example.com
dummy-nginx add api  --type proxy  --domain api.example.com --app-port 3000 --websocket
dummy-nginx stop blog ; dummy-nginx start blog ; dummy-nginx reload
```

**HTTPS.** Needs `sudo apt install certbot` and a domain pointing at the server (port 80 open, including any cloud
security group). The wizard issues the certificate (webroot method), enables HTTPS and the redirect; renewal is handled by
certbot's timer.

**Firewall (ufw).** Menu → Firewall or `stk firewall`. Needs `sudo apt install ufw` (installed disabled). `N` rule wizard,
`O` quickly open 80/443/SSH, `D` delete, `E` enable/disable. When enabling, STK first allows your SSH port; a rule that
carries SSH is removed only after typing `SSH`; blocking the SSH port is forbidden. dummy-nginx knows about the firewall
and offers to open a new site's port. Remember: cloud security groups work separately and above ufw, and Docker-published
ports bypass ufw.

**Sites from GitHub.** In Sites press `U` on a static site: *Update* (pulls new files, leaves anything the repo never had, e.g. server-side uploads),
*Force update* (site becomes an exact copy of the repo) or *Undo last update*. `I` creates a site straight from a repo; preset: `owner/repo → example.com`.
CLI: `stk sites git add mysite owner/repo`, `git update|status|undo|unlink|list`. The repo is cloned to a service folder (no `.git` on the site), symlinks are not
published, a failed copy rolls itself back. Public repos only; no tokens are stored.

**What happened? / Users / SSH access.** `W` (or `stk whatsup`) checks load, memory, disks, inodes, failed services, OOM kills and the
nginx error log and explains what is wrong in plain words with a suggested next step; it changes nothing. `U` (`stk users`) lists users with
their groups and SSH keys, creates a user (no password — key login only), adds/removes groups (warns what `sudo`/`docker` really give; refuses
`root`/`shadow`/`disk`; will not strip your own `sudo` if you are the only admin). `K` (`stk ssh`) is the SSH wizard: add a public key (validated;
a private key pasted by mistake is rejected), or generate one on the server (private half shown once, never stored), check and fix `~/.ssh`
permissions, and turn password login off — **only** if your own user has a working key and sshd accepts the config (`sshd -t`, verified, rolled back
on any failure; the setting lives in `sshd_config.d/00-stk-no-password.conf`, so turning it back on is one menu item).

**Permissions.** Menu → Permissions (`P`) or `stk perms [PATH]`; `stk perms --show PATH` prints the explanation as plain text.
Move through the tree (`→` expand, `←` collapse, `/` type a path, `H` hidden files), press Enter on any folder or file. Rights are
described as a house: the folder is a room, the file is a thing in it; the owner, family (the group) and guests can each be
allowed to look, change, enter (a folder) or run (a file). Actions: **give a person access** (ACL: read / change / full,
the owner stays untouched, new files inherit it; needs `sudo apt install acl`), **ready presets** (only me · me and the family ·
everyone reads · everyone can do everything — with a warning), a **3×3 checkbox table**, **change owner/group**, **take access back**,
**check access** — a real test as that user that also finds a *parent* folder blocking the way (the classic "I gave rights but
it still says denied") and offers to open the passage. Before anything runs you see the plain-language effect and the exact
commands. Safety: system directories (`/etc`, `/usr`, `/bin`…) are refused for recursive changes and `/`, `/home`, `/var`
themselves are refused outright; symlinks are never followed; setuid/setgid/sticky bits are kept; files do not become executable
by themselves. **Undo:** a snapshot of modes and owners is stored for each change (last 20, up to 20 000 objects; ACLs are
restored when `getfacl` is available). Every change goes to the audit log.

**CLI:** `stk status [--live]` · `stk sites` · `stk services` · `stk ports` · `stk firewall` · `stk doctor` (exit code 1 on
problems) · `stk suite` · `stk backup [profile]` · `stk scripts` · `stk run NAME` · `stk legacy` · `stk version`.

**Configuration:** `/etc/n-vps-stk/config.json` — watched services, backup profiles, app updaters, HTTP health checks,
port range for apps, screen mode (`ui.mode`). A default backup profile `stk-configs` (nginx + STK configs) exists; add your
own under Backups → `A`.

**Files:** program `/opt/n-vps-stk/current` · config `/etc/n-vps-stk/config.json` · your scripts and nginx config
backups `/var/lib/n-vps-stk/` · audit log `/var/log/n-vps-stk/audit.log`.

**Deliberate limits:** STK does not change SSH settings, DNS, CDN or cloud security groups. There is no automatic
"restore over the top": archives are extracted to a separate folder and you decide what to put back. Do not give `sudo` or
`docker` group access to others — STK works with root rights.

---

## n.exp — file manager

`nexp [PATH]` is a file manager for the terminal and for a phone (Termius): rows are tappable, long names wrap instead of
being cut, and the key hints at the bottom are tappable too. Install: `sudo nsuite install exp`.

| Action | Key / tap |
|---|---|
| Open folder or file, go up | Enter or tap · `..` row, Left, Backspace |
| Copy / cut / paste | `C` / `X` / `V` |
| Mark several | `M` or Space |
| Move to trash / rename / new | `D` / `R` / `N` |
| Properties (folder size, owner, mode) | `I` |
| More (go to path, edit, archives, permissions, sort, trash) | `O` |
| Filter, help, quit | `/`, `?`, Esc |

Deleted items go to a trash first; system folders cannot be removed or renamed; copying never overwrites; archives with
paths outside the target are rejected. Editing uses `$EDITOR` or `nano` (`nsuite doctor --fix` installs it).
Folder and file icons are the only place in the suite where emoji are used (`NUI_ASCII=1` switches them to text).

## n.mail

A mail client in two forms: **web** (e.g. `webmail.example.com`) and **terminal** (`nmail`). It runs on top of an
already configured Postfix + Dovecot, with no database and no external Python packages.

**Install:** `sudo ./install.sh mail` (service on `127.0.0.1:8090`) or `sudo ./install.sh mail -o mail:no-service` for the
terminal client only. Uninstall with `nsuite remove mail [--purge]`.

### Terminal

```
nmail                  two-pane client
nmail list [folder] [N]  latest messages (inbox|sent|junk|trash)
nmail send -t TO -s SUBJECT [-a FILE] < body.txt     for scripts and cron
```

| Key | Action |
|---|---|
| `↑↓` / `J K` | messages · `PgUp/PgDn`, `Space` scroll the text |
| `Tab`, `1`–`4` | folders: Inbox / Sent / Junk / Trash |
| `Enter` | open full screen (`R` reply, `A` attachments) |
| `N` / `R` / `Shift+R` | new / reply / reply all (text in `$EDITOR`) |
| `D` | delete (to Trash; from Trash — permanently, with confirmation) |
| `M` / `S` | read/unread / spam/back |
| `A` / `U` / `Q` | save attachments / refresh / quit |

The password is asked at startup, or set `password_file` (chmod 600) in `~/.config/nmail/config.toml`
(example: `n.mail/packaging/config.example.toml`).

### Web

1. **DNS:** an A record `webmail` → your server IP.
2. **nginx, step 1:** `n.mail/packaging/nginx-webmail-http.conf` → `/etc/nginx/sites-available/<webmail-domain>`, symlink into
   `sites-enabled`, `sudo nginx -t && sudo systemctl reload nginx`.
3. **Certificate:** `sudo certbot certonly --webroot -w /var/www/letsencrypt -d <webmail-domain>`.
4. **nginx, step 2:** replace the file with `n.mail/packaging/nginx-webmail.conf` (HTTPS, proxy to 8090, rate limit on
   `/api/login`), `nginx -t`, reload.

Or use STK: `dummy-nginx add webmail --type proxy --domain <webmail-domain> --app-port 8090`, then HTTPS (`H`).
Service: `systemctl status n-mail`, logs `journalctl -u n-mail -f`; it runs as `DynamicUser` with strict sandboxing.

**Security.** Login is a real Dovecot login attempt; only `allowed_users` may enter. The session is a random token in a
signed `HttpOnly; Secure; SameSite=Strict` cookie; the password lives **only in service memory** (restart = everyone logs
in again). Brute force: 5 failures → 15-minute lockout (per IP and per login) plus an nginx rate limit. CSRF: `X-NMail`
header + Origin check. HTML mail: tag allow-list, sandboxed iframe, CSP; scripts/forms/frames are stripped and **remote
images are off by default**. Attachments always download, never open in the browser. In the terminal, control characters
are stripped so a message cannot draw into your terminal. Sending goes through `127.0.0.1:587` (STARTTLS, login), and a copy
is stored in Sent.

**Configuration:** `/etc/n-mail/config.json` (example: `n.mail/packaging/config.example.json`) — domain, IMAP/SMTP
hosts and ports, `imap_verify`, `allowed_users`, attachment limit (20 MB), `secure_cookie`. Restart after edits:
`sudo systemctl restart n-mail`.

**Limits (v1.x):** no message search, drafts, multiple accounts, or folders beyond the four; the terminal loads the last
~100 messages of a folder.

---

## n.bots

Three Telegram bots and a manager in the style of STK. Every bot has a **persistent keyboard** under the input field,
a short command menu (5–6 entries) and button-driven dialogs. Only private chats and only whitelisted Telegram IDs are
served; everyone else gets an answer only to `/id`.

| Bot | What it does |
|---|---|
| **Sentinel** | A Swiss-army knife for the VPS. Summary shows load, RAM, disk, swap, services, network, SSL, SSH brute-force, OOM, updates, temperature — and turns the checkmarks into a **health score from 1.0 to 5.0 ★** (*Все отлично!* · *Минорные сбои* · *Умеренные сбои* · *Серьезные сбои* · *VPS'у очень плохо*). Sends alerts, **notifications when the VPS boots or shuts down** (reboot vs. power-off; a crash is detected too), new SSH logins, optional quiet hours and a morning digest. Settings (in the chat): every alert toggle, thresholds/, SSL domains, watched services. More: network, SSL, updates, hardware, errors, OOM. Read-only, except for a Restart button for services the root admin explicitly allowed (`sudo nbots sentinel allow nginx docker`, enforced by a polkit rule). |
| **Notes** | Send text, files, photos or voice — it is saved. "напомни завтра в 9 …", "через 2 часа", "каждый понедельник" sets a reminder with / snooze buttons. Tags, search, export. |
| **n.music** | Cover (max-size album art via Apple/iTunes Search, no key) · Lyrics (links to Genius/Google, a short snippet via Musixmatch if you set a key) · Audio (YouTube search → native m4a, cached) · uwu mode. Just type a title and the bot asks what to do with it; a YouTube link works directly. |
| **Site bot** | An everyday tool for a static site stored in GitHub: Art · Photo · Music · Edit · Status — or just send a picture. Details below. |

All bots talk to you like a person ("вы", warm, no dry robot phrases) and still do their job. n.music has a switchable
**uwu mode** (`/uwu`, the button, or option `uwu = yes`): when on, it speaks very cutely (`:3`, `>:3`, `UwU`…) and "loves you as a user".
Code blocks, links and numbers are never touched by the mode.

### Setup

```bash
sudo ./install.sh bots
sudo nbots
```

Pick a bot → **C** (configure): paste the token from @BotFather (input hidden, validated with `getMe`); set your Telegram
ID (message the bot `/id` — before an ID is set it only answers `/id`); fill the options; agree to start (autostart is
enabled). Tokens live only on the server: `/etc/n-bots/bots/*.json`, mode `640 root:nbots`.

Manager keys: **C** configure · **S** start · **X** stop · **R** restart · **L** logs · **T** connectivity test · **D** delete
settings. **A** adds your own bot, **K** removes a custom one. CLI: `nbots list | start ID | stop ID | restart ID | logs ID [N] | run ID | proxy [off] | new | music setup|doctor|bench | version`.
Services run as user `nbots` under systemd hardening (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`);
Sentinel additionally gets the `adm` and `systemd-journal` groups, read-only.

### Your own bots

`sudo nbots` → **A** (or `sudo nbots new`). Two kinds, both run as ordinary n.bots services (keyboard, whitelist, `/id`, systemd, logs):
**buttons and replies** (no code — edit the `buttons` list in the JSON) and **Python script** (a template with a `Custom(Bot)` class;
edit it and `sudo nbots restart <id>`). Definitions live in `/etc/n-bots/custom-bots/`, so they survive `nsuite update`.
**K** deletes a custom bot (service, token, script). Custom scripts run with the rights of user `nbots`.

### The site bot

Designed for a site whose content is JSON in a GitHub repository (set your own `owner/repo`, branch `main`). It writes
**only** to `data/arts.json`, `data/photos.json`, `data/music.json` and `img/uploads/`; everything else — site texts and
headings included — is impossible by design (the path allow-list is in the code). Each action is **one atomic commit**
(image + JSON together), so a host such as Vercel rebuilds once. If someone commits in parallel, the bot re-reads the data
and retries, so other edits are never overwritten.

- **Art / Photo:** picture → title → description → date (a "Today" button; `28.11`, `28.11.2026`, "yesterday" also
  work) → preview card → **Upload**. Every step can be skipped. Send the picture *as a file* (paperclip → File) to avoid
  Telegram compression. HEIC is rejected (browsers cannot show it).
- **Music:** artist → album (or create one: title, year, cover) → tracks as lines `Title | https://audio.host/…`. A bare
  link makes the bot ask for the title. A picture sent at that moment becomes the album cover. Duplicate links are skipped.
- **Edit:** latest arts/photos → edit title, description, date, place, caption, or delete the entry (the image file stays
  in the repo). Send `-` to clear a field.
- A picture sent without pressing a button asks where to put it.
- With Pillow installed, pictures over 2400 px are downscaled; without it they are uploaded as-is.
- New items are appended to the end of the list; option `new_first = yes` puts them on top.

Options: GitHub token (fine-grained, repository access to the site repo, **Contents: Read and write**), `repo`, `branch`,
`site_url`, `new_first`, `tz` (for dates, default `Europe/Vilnius`). Expected data shape:

```jsonc
// data/arts.json, data/photos.json
{ "items": [ { "title": "…", "image": "/img/uploads/<file>", "alt": "…", "date": "28.11.2026", "location": "…", "caption": "…" } ] }
// data/music.json
{ "artists": [ { "name": "…", "albums": [ { "title": "…", "year": "…", "cover": "/img/uploads/…", "tracks": [ { "title": "…", "file": "https://…" } ] } ] } ] }
```

### n.music audio

**cookies.txt is mandatory.** Without it the bot refuses to work and says why. The repository ships only an **empty template**
(`n.bots/music/cookies.txt`); the installer copies it to `/var/lib/n-bots/music/cookies.txt` only if no file exists and never overwrites yours.
Export YouTube cookies yourself (Netscape format) — and **never commit them**: they are a key to the account (a throwaway account is wise).

Needs `yt-dlp`, `Deno` (YouTube's JS challenge) and `ffmpeg`. The easiest way is the wizard:

```bash
sudo nbots music setup     # dependencies → proxy → cookies → config → real check → apply
sudo nbots music doctor    # PASS / WARN / FAIL for everything, no secrets shown
sudo nbots music bench     # measure search / cold download / cached re-send on THIS server
```

**Wizard.** 1) checks yt-dlp, Deno, FFmpeg, the `nbots` user and offers to install what's missing (it shows the exact commands first);
2) proxy: none / HTTP / HTTPS / SOCKS5 — host, port, login, password (special characters are URL-encoded); it does a **real**
check (login accepted and a tunnel to YouTube opens), not just "port is open"; 3) cookies: path to your file, checked for existence,
Netscape format, YouTube domain and session cookies, then copied to `/var/lib/n-bots/music/cookies.txt`, `nbots:nbots`, mode `600`
(contents are never printed); 4) one central config `/var/lib/n-bots/music/yt-dlp.conf` (proxy, cookies, `--remote-components ejs:github`,
cache dir; your other lines and comments are kept, the old file becomes `.bak`; `music.py` repeats none of it);
5) a real test (proxy + cookies + JS challenge + audio link) against a **candidate** config — only if it passes are the files swapped
and the service restarted (and only if something actually changed). On any error it shows the cause and keeps the previous working config.
An existing working `yt-dlp.conf`/`cookies.txt` keeps working as-is.

**Speed.** One yt-dlp launch per new track (metadata arrives with the file, no pre-fetch); native **m4a** without re-encoding
(mp3 VBR only when no m4a exists); files cached by video id with atomic writes, a size limit (`cache_mb`, default 500, least recently used go first)
and a per-track lock (parallel requests for one track download it once; at most 2 downloads at a time); search results cached for 6 h;
and the Telegram **`file_id`** is remembered after the first send — a repeat is just "send this file_id" (if Telegram rejects it,
the bot falls back to the local cache, then to a re-download). Search and downloads run in threads, the bot stays responsive.
Every stage is timed in the journal (`[perf] …`); passwords, cookies and tokens are scrubbed from logs and messages.

Limits: search results up to 15 min, direct links up to 12 min, file up to 50 MB. YouTube breaks yt-dlp from time to time —
`sudo PIPX_HOME=/opt/pipx pipx upgrade yt-dlp`. Full lyrics are never sent (copyright). Download only what you have the right to download.

### Shared HTTP proxy

`sudo nbots proxy` configures one HTTP proxy with HTTPS CONNECT (host, port, optional login/password); the connection to
Telegram is checked before saving, and running bots restart automatically. `sudo nbots proxy off` disables it. Used for
token validation, the bots, GitHub and yt-dlp. Config: `/etc/n-suite/proxy.json`, `640 root:nbots`.

**Limits:** Telegram gives bots files up to 20 MB; a deploy platform rebuilds the site a couple of minutes after a commit.

---

## n.proxy, n.ui, n.core

- **n.proxy** — shared proxy library: HTTP proxy with HTTPS CONNECT and Basic auth, one config for root and the `nbots`
  group, safe config writes, a Telegram reachability check. SOCKS5 is intentionally unsupported (the standard library has no
  SOCKS client). `NPROXY_CONFIG` overrides the config path (useful in tests).

  ```python
  from nproxy import build_opener
  with build_opener().open("https://api.telegram.org", timeout=15) as r:
      print(r.status)
  ```
- **n.ui** — shared terminal UI library taken from STK: palette (black → blue → violet → lavender), frames, gradient bars,
  menus, action lists, pager, input wizards, dialogs, spinner; truecolor / 256 / no colour, UTF-8 and ASCII; mobile mode;
  Russian-layout hotkeys.

  ```python
  from nui import term as ui
  ui.configure("n.bots", "1.1.0", "Telegram bots", config_loader=lambda: {"ui": {"mode": "auto"}})
  with ui.Term() as t:
      key = ui.menu(t, "Main menu", [("a", "Item", "description"), ("q", "Quit", "")])
  ```
- **n.core** (`nsuite`) — the suite manager described above; keeps the registry and does sparse downloads of only what you
  selected.

## Security model

- Bots: private chats only, Telegram-ID allow-list, tokens masked in logs/UI, config `640 root:nbots`, hardened systemd units.
- Sentinel is read-only except restarting services allow-listed by root (polkit rule: `restart` verb only, those units only); the site bot can write only to a fixed list of data files and the uploads folder.
- n.mail: signed cookies, brute-force lockout, CSRF protection, sanitised HTML, remote images off, password only in memory.
- STK: every config change is validated and rolled back on failure; SSH and firewall guard rails; audit log.
- STK and `nsuite` run with root rights — do not give `sudo` to people you do not trust.

## Development and tests

```bash
for d in n.ui n.proxy n.core n.stk n.mail n.bots; do (cd $d && [ -d tests ] && python3 -m unittest discover -s tests); done
```

Tests install nothing on the system (isolated roots, fake nginx/ufw/IMAP/SMTP/Telegram/GitHub/yt-dlp). `n.core/tests`
cross-checks the manifest against the repository (folders, versions, script permissions, that installers bundle n.ui), so
drift is caught immediately. Every change ships with a changelog entry and a version bump. The plan is in
[ROADMAP.md](ROADMAP.md).

## Troubleshooting

| Symptom | What to check |
|---|---|
| `nsuite update` does nothing | The change is not on `main` yet, or the program's version number was not bumped. |
| A bot does not answer | `sudo nbots logs ID`; is your Telegram ID in the allow-list (send `/id`)? Is the token valid (a 401 stops the bot)? |
| Site bot says "Write: NO" | The GitHub token lacks **Contents: Read and write** for the site repository. |
| Uploaded art is not on the site | Wait for the rebuild (a couple of minutes); check `Status` and the commit link the bot sent. |
| "yt-dlp is not installed" | See [n.music audio](#nmusic-audio); upgrade yt-dlp if YouTube changed. |
| Telegram unreachable from the server | Configure a proxy with `sudo nbots proxy`. |
| Web mail login fails | `journalctl -u n-mail -f`; the user must be in `allowed_users`; after a service restart everyone logs in again. |
| nginx change rejected | That is the guard rail: the old config was restored; read the `nginx -t` message STK shows. |

---

# Русский

- [Что такое n.suite](#что-такое-nsuite)
- [Установка](#установка)
- [Управление набором (`nsuite`)](#управление-набором-nsuite)
- [Как всё связано](#как-всё-связано)
- [n.stk — VPS STK 2](#nstk--vps-stk-2-1)
- [n.exp — файловый менеджер](#nexp--файловый-менеджер)
- [n.mail](#nmail-1)
- [n.bots](#nbots-1)
- [n.proxy, n.ui, n.core](#nproxy-nui-ncore-1)
- [Безопасность](#безопасность)
- [Разработка и тесты](#разработка-и-тесты)
- [Если что-то не работает](#если-что-то-не-работает)

## Что такое n.suite

Набор программ для одного небольшого сервера. Каждая работает сама по себе, вместе они делят общую библиотеку интерфейса,
общий конфиг и единый установщик. **Внешних Python-пакетов нет** — только стандартная библиотека.

| Программа | Что делает | Версия |
|---|---|---|
| **n.proxy** | Общая библиотека HTTP/HTTPS-прокси для сетевых модулей | 1.0.1 |
| **n.ui** | Общая библиотека: терминальный интерфейс, манифест набора, общий конфиг | 1.2.0 |
| **n.core** (`nsuite`) | Менеджер набора: установка, обновление, удаление, статус, проверка зависимостей, справка `nhelp` | 1.1.0 |
| **n.exp** (`nexp`) | Файловый менеджер в терминале: просмотр, копирование, перенос, корзина, архивы, права; удобен с телефона | 1.1.0 |
| **n.panel** (`npanel`) | Веб-панель управления сервером (фирменная тёмная тема n.ui, есть XP/98): файлы, службы, процессы, пользователи, сеть, журналы | 1.1.0 |
| **n.stk** (VPS STK 2) | Пульт управления сервером: nginx, службы, порты, бэкапы, файрвол, пользователи и SSH, диагностика | 2.5.0 |
| **n.mail** | Почтовый клиент (терминал + веб) поверх Postfix/Dovecot | 1.2.0 |
| **n.bots** | Telegram-боты: Сторож, n.music, Заметки, загрузка на сайт | 1.4.1 |

Нужны: Ubuntu 22.04/24.04, Python 3.10+ (уже есть), `sudo`. Необязательные дополнения названы там, где они нужны
(`certbot`, `ufw`, `ffmpeg` + `yt-dlp`, Pillow).

## Установка

Клонировать и выбрать программы (зависимости вроде n.ui и n.proxy подтянутся сами):

```bash
git clone https://github.com/Oxiety/n.suite && cd n.suite
sudo ./install.sh                 # интерактивно: отметить цифрами, I — установить
sudo ./install.sh mail bots       # только выбранные
sudo ./install.sh --all           # всё
./install.sh status               # что стоит и какие версии
```

Без клона — скачивается **только выбранное** (git sparse-checkout):

```bash
curl -fsSL https://raw.githubusercontent.com/Oxiety/n.suite/main/get.sh | sudo bash -s -- mail
```

Опции `install`/`update`: `-o mail:no-service` (только терминальный клиент, без веб-службы), `-y` (без вопросов),
`--dry-run` (только показать план). Установщик останавливается на первой ошибке, а установщик каждой программы откатывает
её на прошлую версию, если самопроверка не прошла. Повторный запуск = обновление, конфиги сохраняются.

## Управление набором (`nsuite`)

После установки доступна команда `nsuite`:

| Команда | Действие |
|---|---|
| `nsuite` | интерактивный выбор |
| `nsuite status` / `nsuite list` | что стоит и какие версии / что входит в набор |
| `nsuite install mail bots` / `--all` | поставить выбранные / всё |
| `nsuite update [программы]` | обновить установленные, у которых версия в репозитории новее |
| `nsuite remove mail [--purge]` | удалить (`--purge` — вместе с конфигами) |
| `nsuite doctor [--fix] [-y]` | проверить зависимости программ (acl, nginx, nano, ffmpeg …); `--fix` доустановит недостающее через apt-get |
| `nhelp [программа]` | краткий список всех команд набора и зачем они нужны |

**Обновление** — это просто `sudo nsuite update`. Он сравнивает версию в репозитории с установленной, поэтому изменения
доезжают только после повышения номера версии программы. После обновления n.bots работающие боты перезапускаются сами,
остановленные не трогаются. Программы, поставленные вручную до `nsuite`, находятся по `/opt/…/current`.

## Как всё связано

- **n.ui** и **n.proxy** — общие библиотеки: установщики копируют их пакеты внутрь релиза, поэтому каждая программа
  самодостаточна. Исходники лежат в `n.ui/` и `n.proxy/`.
- **Манифест** `n.ui/nui/suite.json` описывает программы; версии берутся из самих пакетов.
- **Общий конфиг** `/etc/n-suite/config.json` (без секретов): `{"domain": "...", "admin": "..."}`. Сейчас его читает n.mail
  (домен и кто может входить в веб); свой конфиг программы всегда сильнее. Секреты прокси лежат отдельно:
  `/etc/n-suite/proxy.json` (`640 root:nbots`).
- **Реестр** `/etc/n-suite/installed.json`.
- **STK** показывает программы набора (раздел `n`, команда `stk suite`) и ловит в диагностике остановленные службы.
- Переменные окружения интерфейса: `NUI_MODE`, `NUI_ASCII`, `NUI_TRUECOLOR` (старые `STK_*` работают).

---

## n.stk — VPS STK 2

**Simple ToolKit** для Ubuntu VPS: пульт управления сервером в терминале — с нормальным интерфейсом, мастерами, откатами и
защитой от ошибок. Ставится **рядом** с VPS STK 1 и его не трогает.

| Раздел | Что делает |
|---|---|
| **Панель состояния** | CPU/RAM/диски/сеть/службы с градиентными шкалами, живое обновление |
| **dummy-nginx** | «IIS Manager» в терминале: мастер выкатки сайта, старт/стоп, reload, порты, настройки, просмотр и правка конфига, логи, HTTPS (Let's Encrypt), откат конфига |
| **Службы** | старт/стоп/рестарт/автозапуск/статус/журнал; защита SSH от случайной остановки |
| **Порты** | кто слушает, что виден из интернета, какой сайт nginx за что отвечает |
| **Диски и проекты** | заполнение и самые тяжёлые каталоги |
| **Журналы** | службы, nginx, системные ошибки, режим слежения онлайн (`f`) |
| **Docker** | контейнеры, логи, compose-проекты |
| **Резервные копии** | профили, sha256, проверка архива, распаковка в «песочницу», очистка старых |
| **Права** | для тех, кто не учил `chmod`: **дерево каталогов** — выберите любую папку или файл (или введите путь); права объяснены как дом: хозяин / семья (группа) / гости × смотреть · менять · входить/запускать. Дать человеку доступ (ACL, хозяин не меняется), готовые режимы, таблица галочек, смена хозяина, проверка «что человек реально может» (в том числе родительская папка, которая не пускает). Предпросмотр с точными командами, защита системных каталогов, **откат** последних 20 изменений |
| **Файрвол** | ufw: правила, быстрое открытие 80/443, вкл/выкл; **защита SSH от самоблокировки** |
| **Обновления** | `apt upgrade` с подтверждением, свои обновлялки приложений; **перезагрузку сам не делает** |
| **Мои скрипты** | свои `.sh` внутри STK: создать, править, запускать |
| **Диагностика** | комплексная проверка (замена `vps-check`) |
| **VPS STK 1** | запуск старого меню прямо из STK 2 |

Горячие клавиши работают и в **русской раскладке**.

**Мобильный режим** (Termius и другие SSH-клиенты на телефоне). Телефон по SSH не «представляется», поэтому STK
определяет его по ширине окна: уже 80 колонок = компактный вид. Списки превращаются в карточки из двух строк, тап по
пункту меню открывает его (в списке первый тап выделяет, второй открывает), тап по подсказке внизу (`N Новый сайт`,
`Esc назад`) = нажатие этой клавиши, длинные строки логов переносятся. Переключить вручную: **меню → «Вид»**
(авто → мобильный → компьютер) или `stk --mobile | --desktop | --auto`.

**Установка:** через набор (`sudo ./install.sh stk`) или отдельно из `n.stk/` командой `sudo bash install.sh`. Команды
`stk` и `dummy-nginx` попадают в `/usr/local/bin`, программа — в `/opt/n-vps-stk/releases/<версия>` (ссылка `current`),
конфиг — `/etc/n-vps-stk/config.json`. Установщик прогоняет самопроверку и откатывается при провале; чужие файлы с такими
же именами не перезаписывает. STK 1 использует `/opt/vps-toolkit` и команды `vps*` — пересечений нет. Удаление:
`sudo bash uninstall.sh` (`--purge` — ещё и настройки со своими скриптами). Сайты nginx, резервные копии и STK 1 не затрагиваются.

### dummy-nginx — быстрый старт

`dummy-nginx` → **N** (новый сайт). Мастер спрашивает по шагам: тип (статика / приложение на порту / редирект), имя, домены,
порт, папку или порт приложения, HTTPS; в конце — проверка конфликтов и предпросмотр конфига.

| Клавиша | Действие |
|---|---|
| `Enter` | меню действий для выбранного сайта |
| `N` | новый сайт (мастер) |
| `S` | запустить / остановить сайт |
| `R` | проверить конфиг и применить (мягкий reload) |
| `E` | настройки сайта через мастер |
| `C` / `X` | посмотреть конфиг / править в редакторе (с проверкой и автооткатом) |
| `L` | журналы доступа/ошибок, `f` — следить онлайн |
| `T` / `H` / `B` | проверить ответ / HTTPS / откат конфига к прежней версии |
| `D` | удалить сайт (файлы сайта не удаляются; копия конфига сохраняется) |
| `P` / `G` | карта портов и свободный порт / служба nginx |
| `/` | поиск по списку |

**Безопасно по построению.** Любое изменение: копия старого конфига → запись → `nginx -t` → `reload`. Если проверка не
прошла, файл автоматически возвращается как был. «Стоп» сайта = убрать его из `sites-enabled` (файлы целы). У nginx нет
«перезапуска сайта», поэтому «Restart» = проверка + мягкий reload без обрыва соединений. Уже существующие конфиги
показываются как «внешние»: их можно запускать/останавливать/смотреть/править, но мастер их не перезаписывает.

**Для скриптов** (без интерфейса):

```bash
dummy-nginx list
dummy-nginx add blog --type static --domain blog.example.com
dummy-nginx add api  --type proxy  --domain api.example.com --app-port 3000 --websocket
dummy-nginx stop blog ; dummy-nginx start blog ; dummy-nginx reload
```

**HTTPS.** Нужен `sudo apt install certbot` и домен, указывающий на сервер (порт 80 открыт, в том числе в Security Group
облака). Мастер сам выпустит сертификат (webroot-метод), включит HTTPS и редирект; продление — штатным таймером certbot.

**Файрвол (ufw).** Меню → Файрвол или `stk firewall`. Нужен `sudo apt install ufw` (ставится выключенным). `N` — мастер
правила, `O` — быстро открыть 80/443/SSH, `D` — удалить, `E` — вкл/выкл. При включении STK сам разрешит ваш SSH-порт;
правило с SSH удаляется только после ввода слова `SSH`; блокировка порта SSH запрещена. dummy-nginx знает про файрвол: если
порт нового сайта закрыт, предложит открыть. Помните: Security Group облака работает отдельно и выше ufw, а порты Docker
публикуются в обход ufw.

**Сайты из GitHub.** В разделе «Сайты» на статическом сайте нажмите `U`: **Обновить** (подтянуть новое; то, чего в репозитории никогда не было, например загрузки на сервере, не трогается),
**Принудительно** (сайт станет точной копией репозитория) или **Отменить** последнее обновление. `I` — создать сайт сразу из репозитория; готовый вариант:
`owner/repo → example.com`. Командная строка: `stk sites git add mysite owner/repo`, `git update|status|undo|unlink|list`. Репозиторий клонируется в
служебную папку (`.git` на сайт не попадает), символические ссылки не выкладываются, при сбое копирования всё откатывается само. Только публичные репозитории, токены не хранятся.

**Что случилось? / Пользователи / SSH-доступ.** `W` (или `stk whatsup`) смотрит нагрузку, память, диски, inodes, упавшие службы, убийства
по нехватке памяти и журнал ошибок nginx и объясняет по-человечески, что не так и что делать; ничего не меняет. `U` (`stk users`) — пользователи с
группами и SSH-ключами; создание пользователя (без пароля, вход только по ключу), добавление и снятие групп (предупреждает, что на самом деле
даёт `sudo`/`docker`; `root`/`shadow`/`disk` не выдаёт; не даст снять `sudo` у себя, если вы единственный админ). `K` (`stk ssh`) — мастер SSH:
добавить публичный ключ (проверяется; приватный, вставленный по ошибке, отвергается) или создать ключ на сервере (приватная часть показывается один раз и
нигде не хранится), проверить и починить права `~/.ssh`, выключить вход по паролю — **только** если у вашего пользователя есть рабочий ключ и
sshd принял конфиг (`sshd -t`, проверка результата, откат при любой ошибке; настройка лежит в `sshd_config.d/00-stk-no-password.conf`,
вернуть пароль — один пункт меню).

**Права.** Меню → Права на папки (`P`) или `stk perms [ПУТЬ]`; `stk perms --show ПУТЬ` печатает объяснение обычным текстом.
Перемещайтесь по дереву (`→` раскрыть, `←` свернуть, `/` ввести путь, `H` скрытые файлы), нажмите Enter на любой папке или файле.
Права описаны как дом: папка — комната, файл — вещь в ней; хозяину, семье (группе) и гостям можно разрешить смотреть,
менять, входить (в папку) или запускать (файл). Действия: **дать доступ человеку** (ACL: смотреть / менять / полный, хозяин не
меняется, новые файлы наследуют доступ; нужен `sudo apt install acl`), **готовые режимы** (только я · я и семья · все смотрят · все
могут всё — с предупреждением), **таблица галочек 3×3**, **сменить хозяина/группу**, **забрать доступ**, **проверить доступ** —
настоящая проверка от имени человека, которая находит и *родительскую* папку, мешающую пройти (классика «права выдал, а пишет
отказано»), и предлагает открыть проход. Перед применением видно, что изменится словами, и точные команды. Защита: в системных
каталогах (`/etc`, `/usr`, `/bin`…) рекурсивные изменения запрещены, а сами `/`, `/home`, `/var` менять нельзя вовсе; символические
ссылки не разыменовываются; биты setuid/setgid/sticky сохраняются; файлы сами не становятся запускаемыми. **Откат:** на каждое
изменение сохраняется снимок режимов и владельцев (последние 20, до 20 000 объектов; ACL восстанавливаются, если есть `getfacl`).
Каждое изменение пишется в журнал аудита.

**Команды `stk`:** `stk status [--live]` · `stk sites` · `stk services` · `stk ports` · `stk firewall` · `stk doctor`
(код выхода 1, если есть проблемы) · `stk suite` · `stk backup [профиль]` · `stk scripts` · `stk run ИМЯ` · `stk legacy` ·
`stk version`.

**Настройка:** `/etc/n-vps-stk/config.json` — отслеживаемые службы, профили бэкапов, обновлялки приложений, HTTP-проверки
здоровья, диапазон портов для приложений, режим экрана (`ui.mode`). По умолчанию есть профиль «stk-configs» (конфиги nginx и
STK); свои добавляются в разделе «Резервные копии» (`A`).

**Где что лежит:** программа `/opt/n-vps-stk/current` · конфиг `/etc/n-vps-stk/config.json` · свои скрипты и бэкапы конфигов
nginx `/var/lib/n-vps-stk/` · журнал изменений `/var/log/n-vps-stk/audit.log`.

**Намеренные ограничения:** STK не меняет настройки SSH, DNS, CDN и Security Groups облака. Автоматического «восстановления
поверх» нет: архив распаковывается в отдельную папку, а что вернуть на место, решаете вы. Не выдавай `sudo` и доступ к
группе `docker` посторонним — STK работает с правами root.

---

## n.exp — файловый менеджер

`nexp [ПУТЬ]` — файловый менеджер для терминала и телефона (Termius): строки нажимаются пальцем, длинные имена
переносятся, а не обрезаются, подсказки клавиш внизу тоже нажимаются. Установка: `sudo nsuite install exp`.

| Действие | Клавиша / касание |
|---|---|
| Открыть папку или файл, подняться выше | Enter или касание · строка `..`, стрелка влево, Backspace |
| Копировать / вырезать / вставить | `C` / `X` / `V` |
| Отметить несколько | `M` или пробел |
| В корзину / переименовать / создать | `D` / `R` / `N` |
| Свойства (размер папки, владелец, права) | `I` |
| Ещё (перейти по пути, правка, архивы, права, сортировка, корзина) | `O` |
| Фильтр, подсказка, выход | `/`, `?`, Esc |

Удалённое сначала попадает в корзину; системные папки нельзя удалить или переименовать; копирование не перезаписывает;
архивы с путями за пределами целевой папки отвергаются. Для правки нужен `$EDITOR` или `nano`
(`nsuite doctor --fix` его доустановит). Значки папок и файлов (как и боты Telegram) — места в наборе, где используются эмодзи
(`NUI_ASCII=1` заменяет значки проводника текстом).

## n.mail

Почтовый клиент в двух видах: **веб** (например, `webmail.example.com`) и **терминал** (`nmail`). Работает поверх уже
настроенных Postfix + Dovecot, без базы данных и без внешних Python-пакетов.

**Установка:** `sudo ./install.sh mail` (служба на `127.0.0.1:8090`) или `sudo ./install.sh mail -o mail:no-service` — только
терминальный клиент. Удаление: `nsuite remove mail [--purge]`.

### Терминал

```
nmail                    двухпанельный клиент
nmail list [папка] [N]   последние письма (inbox|sent|junk|trash)
nmail send -t КОМУ -s ТЕМА [-a ФАЙЛ] < текст.txt     для скриптов и cron
```

| Клавиша | Действие |
|---|---|
| `↑↓` / `J K` | письма · `PgUp/PgDn`, `Space` — прокрутка текста |
| `Tab`, `1`–`4` | папки: Входящие / Отправленные / Спам / Корзина |
| `Enter` | открыть письмо на весь экран (`R` ответить, `A` вложения) |
| `N` / `R` / `Shift+R` | новое / ответить / ответить всем (текст — в `$EDITOR`) |
| `D` | удалить (в корзину; из корзины — навсегда, с подтверждением) |
| `M` / `S` | прочитано/непрочитано / в спам/назад |
| `A` / `U` / `Q` | сохранить вложения / обновить / выход |

Пароль спрашивается при старте; либо `password_file` (chmod 600) в `~/.config/nmail/config.toml`
(пример: `n.mail/packaging/config.example.toml`).

### Веб

1. **DNS:** A-запись `webmail` → IP вашего сервера.
2. **nginx, шаг 1:** `n.mail/packaging/nginx-webmail-http.conf` → `/etc/nginx/sites-available/<домен-вебпочты>`, ссылка в
   `sites-enabled`, `sudo nginx -t && sudo systemctl reload nginx`.
3. **Сертификат:** `sudo certbot certonly --webroot -w /var/www/letsencrypt -d <домен-вебпочты>`.
4. **nginx, шаг 2:** заменить файл на `n.mail/packaging/nginx-webmail.conf` (HTTPS, прокси на 8090, лимит на `/api/login`),
   `nginx -t`, reload.

Либо через STK: `dummy-nginx add webmail --type proxy --domain <домен-вебпочты> --app-port 8090`, потом HTTPS (`H`).
Служба: `systemctl status n-mail`, журнал `journalctl -u n-mail -f`; работает от `DynamicUser` с жёсткой изоляцией.

**Безопасность.** Вход = реальная попытка логина в Dovecot; пускаются только `allowed_users`. Сессия — случайный токен в
подписанной cookie `HttpOnly; Secure; SameSite=Strict`; пароль хранится **только в памяти** службы (перезапуск = все входят
заново). Подбор пароля: 5 неудач → блокировка на 15 минут (по IP и по логину) + лимит в nginx. CSRF: заголовок `X-NMail` +
проверка Origin. HTML-письма: белый список тегов, `iframe sandbox`, CSP; скрипты, формы и фреймы вырезаются, **внешние
картинки по умолчанию выключены**. Вложения всегда скачиваются, не открываются в браузере. В терминале из писем вырезаются
управляющие символы, чтобы письмо не могло «нарисовать» что-то в вашем терминале. Отправка идёт через `127.0.0.1:587`
(STARTTLS, логин), копия кладётся в «Отправленные».

**Настройка:** `/etc/n-mail/config.json` (пример — `n.mail/packaging/config.example.json`): домен, хосты/порты IMAP и SMTP,
`imap_verify`, `allowed_users`, лимит вложений (20 МБ), `secure_cookie`. После правки: `sudo systemctl restart n-mail`.

**Ограничения (v1.x):** нет поиска по письмам, черновиков, нескольких аккаунтов и папок, кроме четырёх; в терминале грузятся
последние ~100 писем папки.

---

## n.bots

Три Telegram-бота и менеджер в стиле STK. У каждого бота **постоянная клавиатура** под полем ввода, короткое меню команд
(5–6 пунктов) и диалоги на кнопках. Отвечают только в личных чатах и только ID из белого списка; чужим — лишь на `/id`.

| Бот | Что делает |
|---|---|
| **Сторож** | Швейцарский нож для VPS. Сводка показывает нагрузку, RAM, диск, swap, службы, сеть, SSL, подбор SSH, OOM, обновления, температуру — и по галочкам строит **оценку здоровья от 1.0 до 5.0 ★** (*Все отлично!* · *Минорные сбои* · *Умеренные сбои* · *Серьезные сбои* · *VPS'у очень плохо*). Шлёт тревоги, **уведомления о включении и выключении VPS** (перезагрузка или выключение; внезапный сбой тоже заметит), о новых SSH-входах, есть тихие часы и утренняя сводка. Настройки (прямо в чате): каждая тревога, пороги/, SSL-домены, какие службы отслеживать. Ещё: сеть, SSL, обновления, железо, ошибки, OOM. Только читает; единственное исключение — кнопка для служб, которые вы разрешил сам (`sudo nbots sentinel allow nginx docker`, держится на правиле polkit). |
| **Заметки** | Пиши, пересылай, кидай фото/файлы/голосовые — всё сохраняется. «напомни завтра в 9 …», «через 2 часа», «каждый понедельник» — придёт напоминание с кнопками / отложить. Теги, поиск, экспорт. |
| **n.music** | Обложка (максимальный размер, Apple/iTunes Search, ключ не нужен) · Текст (ссылки на Genius/Google, короткий фрагмент через Musixmatch, если задан ключ) · Аудио (поиск на YouTube → родной m4a, с кэшем) · uwu-режим. Можно просто написать название — бот спросит, что с ним сделать; ссылку на YouTube можно кинуть сразу. |
| **Site bot** | Ежедневная тулза для статического сайта в GitHub: Арт · Фотка · Музыка · Править · Статус — или просто отправьте картинку. Подробно ниже. |

Все боты говорят с вами как человек («на вы», тепло, без сухих роботских фраз) и при этом исправно делают свою работу.
У n.music есть переключаемый **uwu-режим** (`/uwu`, кнопка или параметр `uwu = yes`): когда он включён, бот говорит очень мило
(`:3`, `>:3`, `UwU`…) и «любит вас как пользователя». Код, ссылки и числа режим не трогает.

### Настройка

```bash
sudo ./install.sh bots
sudo nbots
```

Выберите бота → **C** (настроить): вставьте токен от @BotFather (ввод скрыт, токен проверяется через `getMe`); укажите свой Telegram
ID (напишите боту `/id` — пока ID не задан, бот отвечает только на `/id`); заполни параметры; согласись на запуск (включится
автозапуск). Токены лежат только на сервере: `/etc/n-bots/bots/*.json`, права `640 root:nbots`.

Клавиши менеджера: **C** настроить · **S** старт · **X** стоп · **R** рестарт · **L** журнал · **T** проверка связи · **D**
удалить настройки, **A** добавить свой бот, **K** убрать свой. Из командной строки: `nbots list | start ID | stop ID | restart ID | logs ID [N] | run ID | proxy [off] |
new | music setup|doctor|bench | version`. Службы работают от пользователя `nbots` с ограничениями systemd (`NoNewPrivileges`, `ProtectSystem=strict`,
`ProtectHome`); Сторож дополнительно получает группы `adm` и `systemd-journal` только на чтение.

### Свои боты

`sudo nbots` → **A** (или `sudo nbots new`). Два вида, оба работают как обычные службы n.bots (клавиатура, белый список, `/id`,
systemd, журнал): **кнопки и ответы** (без кода — правите список `buttons` в JSON) и **Python-скрипт** (шаблон с классом
`Custom(Bot)`; правите и делаете `sudo nbots restart <id>`). Описания лежат в `/etc/n-bots/custom-bots/`, поэтому переживают
`nsuite update`. **K** удаляет свой бот (службу, токен, скрипт). Скрипты выполняются с правами пользователя `nbots`.

### Бот для сайта

Рассчитан на сайт, контент которого лежит в JSON внутри репозитория GitHub (укажите свой `владелец/репозиторий`, ветка `main`).
Пишет **только** в `data/arts.json`, `data/photos.json`, `data/music.json` и `img/uploads/`; всё остальное, включая тексты и
заголовки сайта, технически невозможно — список путей зашит в код. Каждое действие — **один атомарный коммит** (картинка +
JSON вместе), поэтому хостинг вроде Vercel пересобирает сайт один раз. Если кто-то закоммитил параллельно, бот перечитывает
данные и повторяет — чужие правки не затираются.

- **Арт / Фотка:** картинка → название → описание → дата (кнопка «Сегодня»; подойдут и `28.11`, `28.11.2026`, «вчера») →
  карточка → **Залить**. Любой шаг можно пропустить. Лучше слать «как файл» (скрепка → Файл): фото Telegram сжимает. HEIC не
  берётся — браузеры его не показывают.
- **Музыка:** исполнитель → альбом (или новый: название, год, обложка) → треки строками `Название | https://audio.host/…`.
  Просто ссылка — бот спросит название. Картинка, присланная в этот момент, станет обложкой альбома. Дубли по ссылке пропускаются.
- **Править:** последние арты/фотки → название, описание, дата, место, подпись; удаление пункта (файл картинки остаётся в
  репозитории). `-` очищает поле.
- Картинка, присланная без кнопки, спросит, куда её положить.
- Если установлен Pillow, картинки больше 2400 px ужимаются; без него заливаются как есть.
- Новые пункты добавляются в конец списка; опция `new_first = yes` кладёт их наверх.

Параметры: GitHub-токен (fine-grained, доступ к репозиторию сайта, **Contents: Read and write**), `repo`, `branch`,
`site_url`, `new_first`, `tz` (для дат, по умолчанию `Europe/Vilnius`). Ожидаемая форма данных:

```jsonc
// data/arts.json, data/photos.json
{ "items": [ { "title": "…", "image": "/img/uploads/<файл>", "alt": "…", "date": "28.11.2026", "location": "…", "caption": "…" } ] }
// data/music.json
{ "artists": [ { "name": "…", "albums": [ { "title": "…", "year": "…", "cover": "/img/uploads/…", "tracks": [ { "title": "…", "file": "https://…" } ] } ] } ] }
```

### n.music: аудио

**cookies.txt обязателен.** Без него бот не работает и прямо говорит почему. В репозитории лежит только **пустой шаблон**
(`n.bots/music/cookies.txt`); установщик кладёт его в `/var/lib/n-bots/music/cookies.txt`, только если файла ещё нет, и
никогда не перезаписывает ваш. Cookies YouTube экспортируй сам (формат Netscape) и **никогда не коммить**: это ключ к аккаунту
(разумно использовать отдельный аккаунт).

Нужны `yt-dlp`, `Deno` (JS-проверка YouTube) и `ffmpeg`. Проще всего мастером:

```bash
sudo nbots music setup     # зависимости → прокси → cookies → конфиг → настоящая проверка → применение
sudo nbots music doctor    # PASS / WARN / FAIL по всему, секреты не показываются
sudo nbots music bench     # замер поиска / холодной загрузки / повторной выдачи на ЭТОМ сервере
```

**Мастер.** 1) проверяет yt-dlp, Deno, FFmpeg, пользователя `nbots` и предлагает доставить недостающее (сначала показывает команды);
2) прокси: нет / HTTP / HTTPS / SOCKS5 — адрес, порт, логин, пароль (спецсимволы кодируются); проверка **настоящая** (логин принят
и туннель до YouTube открывается), а не «порт открыт»; 3) cookies: путь к вашему файлу, проверка существования, формата Netscape,
домена YouTube и сессионных cookie, затем копия в `/var/lib/n-bots/music/cookies.txt`, `nbots:nbots`, права `600` (содержимое
не выводится); 4) один центральный конфиг `/var/lib/n-bots/music/yt-dlp.conf` (прокси, cookies, `--remote-components ejs:github`,
папка кэша; прочие ваши строки и комментарии сохраняются, старый файл уходит в `.bak`; в `music.py` ничего не дублируется);
5) настоящий тест (прокси + cookies + JS-проверка + ссылка на звук) на **кандидате** — только если он прошёл, файлы подменяются
и служба перезапускается (и лишь если что-то изменилось). При любой ошибке — причина и совет, прежний рабочий конфиг цел.
Уже работающие `yt-dlp.conf` и `cookies.txt` продолжают работать как есть.

**Скорость.** Один запуск yt-dlp на новый трек (метаданные приходят вместе с файлом, без предварительного запроса); родной **m4a**
без перекодирования (mp3 VBR — только если m4a нет); кэш файлов по id видео с атомарной записью, лимитом размера (`cache_mb`, по умолчанию
500, первыми уходят давно не использованные) и блокировкой на трек (параллельные запросы одного трека качают его один раз; не больше
2 загрузок одновременно); кэш поиска на 6 часов; а **`file_id`** Telegram запоминается после первой отправки — повтор это просто
«отправьте этот file_id» (если Telegram его отверг — берётся локальный кэш, затем перекачка). Поиск и загрузки идут в потоках,
бот не зависает. Каждый этап замеряется в журнале (`[perf] …`); пароли, cookies и токены вырезаются из логов и сообщений.

Лимиты: в поиске ролики до 15 минут, по прямой ссылке до 12, файл до 50 МБ. YouTube периодически ломает yt-dlp —
`sudo PIPX_HOME=/opt/pipx pipx upgrade yt-dlp`. Полные тексты песен бот не выдаёт (авторское право). Скачивай только то,
что имеете право скачивать.

### Общий HTTP-прокси

`sudo nbots proxy` настраивает один HTTP-прокси с HTTPS CONNECT (хост, порт, при необходимости логин/пароль); перед
сохранением проверяется соединение с Telegram, работающие боты перезапускаются сами. `sudo nbots proxy off` отключает прокси.
Используется при проверке токена, в ботах, для GitHub и yt-dlp. Конфиг: `/etc/n-suite/proxy.json`, права `640 root:nbots`.

**Ограничения:** Telegram отдаёт боту файлы до 20 МБ; хостинг пересобирает сайт через пару минут после коммита.

---

## n.proxy, n.ui, n.core

- **n.proxy** — общая библиотека прокси: HTTP-прокси с HTTPS CONNECT и Basic-авторизацией, один конфиг для root и группы
  `nbots`, безопасная запись конфигурации, проверка доступа к Telegram. SOCKS5 намеренно не поддерживается (в стандартной
  библиотеке нет SOCKS-клиента). `NPROXY_CONFIG` задаёт другой путь к конфигу (например, в тестах).

  ```python
  from nproxy import build_opener
  with build_opener().open("https://api.telegram.org", timeout=15) as r:
      print(r.status)
  ```
- **n.ui** — общая терминальная библиотека, вынесенная из STK: палитра (чёрный → синий → фиолетовый → лаванда), рамки,
  градиентные шкалы, меню, списки с действиями, пейджер, мастера ввода, диалоги, спиннер; truecolor / 256 цветов / без цвета,
  UTF-8 и ASCII; мобильный режим; горячие клавиши в русской раскладке.

  ```python
  from nui import term as ui
  ui.configure("n.bots", "1.1.0", "Telegram-боты", config_loader=lambda: {"ui": {"mode": "auto"}})
  with ui.Term() as t:
      key = ui.menu(t, "Главное меню", [("a", "Пункт", "описание"), ("q", "Выход", "")])
  ```
- **n.core** (`nsuite`) — менеджер набора, описанный выше: ведёт реестр и докачивает только выбранные программы.

## Безопасность

- Боты: только личные чаты, белый список Telegram ID, токены маскируются в логах и интерфейсе, конфиги `640 root:nbots`,
  усиленные юниты systemd.
- Сторож только читает, кроме перезапуска служб из списка root (правило polkit: только `restart`, только эти службы); бот сайта пишет лишь в фиксированный список файлов данных и папку загрузок.
- n.mail: подписанные cookie, блокировка подбора, защита от CSRF, очистка HTML, внешние картинки выключены, пароль только в памяти.
- STK: каждое изменение конфигов проверяется и откатывается при ошибке; защита SSH и файрвола; журнал изменений.
- STK и `nsuite` работают с правами root — не выдавай `sudo` тем, кому не доверяете.

## Разработка и тесты

```bash
for d in n.ui n.proxy n.core n.stk n.mail n.bots; do (cd $d && [ -d tests ] && python3 -m unittest discover -s tests); done
```

Тесты ничего не ставят в систему (изолированные корни, фейковые nginx/ufw/IMAP/SMTP/Telegram/GitHub/yt-dlp). `n.core/tests`
сверяет манифест с репозиторием (папки, версии, права на скрипты, что установщики кладут n.ui), так что расхождения ловятся
сразу. Каждое изменение идёт с записью в ченджлоге и повышением версии. План развития — в [ROADMAP.md](ROADMAP.md).

## Если что-то не работает

| Симптом | Что проверить |
|---|---|
| `nsuite update` ничего не делает | Изменения ещё не в `main` или не повышен номер версии программы. |
| Бот не отвечает | `sudo nbots logs ID`; есть ли ваш Telegram ID в белом списке (напишите `/id`)? Токен жив (ошибка 401 останавливает бота)? |
| Бот сайта пишет «Запись: НЕТ» | У GitHub-токена нет **Contents: Read and write** на репозиторий сайта. |
| Залитого арта нет на сайте | Подождите пересборку (пара минут); глянь `Статус` и ссылку на коммит, которую прислал бот. |
| «yt-dlp не установлен» | См. [n.music: аудио](#nmusic-аудио); обновите yt-dlp, если YouTube что-то поменял. |
| С сервера недоступен Telegram | Настройте прокси: `sudo nbots proxy`. |
| Не пускает в веб-почту | `journalctl -u n-mail -f`; пользователь должен быть в `allowed_users`; после перезапуска службы все входят заново. |
| Изменение nginx отклонено | Так и задумано: прежний конфиг возвращён; прочти сообщение `nginx -t`, которое показал STK. |
