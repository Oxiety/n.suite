"""Минимальные фальшивые IMAP и SMTP серверы для тестов (в духе fakebin в STK): без Dovecot/Postfix."""
import base64
import re
import socketserver
import threading
from email import message_from_bytes

FLAGS_FOR = {"INBOX": "", "Sent": "\\Sent", "Junk": "\\Junk", "Trash": "\\Trash"}


class Store:
    def __init__(self, user="northling", password="secret", flagged=True):
        self.user, self.password = user, password
        self.flagged = flagged
        self.folders = {n: [] for n in FLAGS_FOR}
        self.next = {n: 1 for n in FLAGS_FOR}
        self.lock = threading.RLock()

    def add(self, folder, raw, flags=()):
        with self.lock:
            self.folders.setdefault(folder, [])
            u = self.next.get(folder, 1)
            self.next[folder] = u + 1
            self.folders[folder].append({"uid": u, "flags": set(flags), "raw": raw})
            return u


def _split_headers(raw):
    head, _, body = raw.partition(b"\r\n\r\n")
    return head, body


def _filter_headers(raw, names):
    head, _ = _split_headers(raw)
    lines, cur = [], b""
    for ln in head.split(b"\r\n"):
        if ln[:1] in (b" ", b"\t") and cur:
            cur += b"\r\n" + ln
        else:
            if cur:
                lines.append(cur)
            cur = ln
    if cur:
        lines.append(cur)
    want = {n.lower() for n in names}
    keep = [x for x in lines if x.split(b":", 1)[0].decode().lower() in want]
    return b"\r\n".join(keep) + b"\r\n\r\n"


def _uidset(spec, msgs):
    out = []
    for part in spec.split(","):
        if ":" in part:
            a, b = part.split(":")
            lo, hi = int(a), (10 ** 9 if b == "*" else int(b))
            out += [m for m in msgs if lo <= m["uid"] <= hi]
        else:
            out += [m for m in msgs if m["uid"] == int(part)]
    return out


class ImapHandler(socketserver.StreamRequestHandler):
    def w(self, b):
        self.wfile.write(b if isinstance(b, bytes) else b.encode())
        self.wfile.flush()

    def handle(self):
        st: Store = self.server.store
        self.sel = None
        authed = False
        self.w("* OK fake IMAP ready\r\n")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            tag, _, rest = line.partition(" ")
            cmd, _, args = rest.partition(" ")
            cmd = cmd.upper()
            tok = re.findall(r'"(?:[^"\\]|\\.)*"|\([^)]*\)|\{\d+\}|[^\s]+', args)
            unq = lambda s: re.sub(r"\\(.)", r"\1", s[1:-1]) if s.startswith('"') else s
            if cmd == "CAPABILITY":
                self.w("* CAPABILITY IMAP4rev1 UIDPLUS\r\n" + f"{tag} OK done\r\n")
            elif cmd == "LOGIN":
                if unq(tok[0]) == st.user and unq(tok[1]) == st.password:
                    authed = True
                    self.w(f"{tag} OK [CAPABILITY IMAP4rev1 UIDPLUS] Logged in\r\n")
                else:
                    self.w(f"{tag} NO [AUTHENTICATIONFAILED] Authentication failed.\r\n")
            elif cmd == "LOGOUT":
                self.w(f"* BYE bye\r\n{tag} OK done\r\n")
                return
            elif not authed:
                self.w(f"{tag} BAD login first\r\n")
            elif cmd == "NOOP":
                self.w(f"{tag} OK done\r\n")
            elif cmd == "LIST":
                for n in st.folders:
                    fl = "\\HasNoChildren" + ((" " + FLAGS_FOR.get(n, "")) if st.flagged and FLAGS_FOR.get(n) else "")
                    nm = f'"{n}"' if " " in n else n
                    self.w(f'* LIST ({fl}) "/" {nm}\r\n')
                self.w(f"{tag} OK done\r\n")
            elif cmd == "STATUS":
                n = unq(tok[0])
                if n not in st.folders:
                    self.w(f"{tag} NO no such mailbox\r\n")
                else:
                    msgs = st.folders[n]
                    un = sum(1 for m in msgs if "\\Seen" not in m["flags"])
                    self.w(f'* STATUS "{n}" (MESSAGES {len(msgs)} UNSEEN {un})\r\n{tag} OK done\r\n')
            elif cmd in ("SELECT", "EXAMINE"):
                n = unq(tok[0])
                if n not in st.folders:
                    self.w(f"{tag} NO no such mailbox\r\n")
                else:
                    self.sel = n
                    self.w(f"* {len(st.folders[n])} EXISTS\r\n* FLAGS (\\Seen \\Deleted \\Flagged)\r\n{tag} OK [READ-WRITE] done\r\n")
            elif cmd in ("CREATE",):
                n = unq(tok[0])
                with st.lock:
                    st.folders.setdefault(n, [])
                    st.next.setdefault(n, 1)
                self.w(f"{tag} OK done\r\n")
            elif cmd == "SUBSCRIBE":
                self.w(f"{tag} OK done\r\n")
            elif cmd == "APPEND":
                n = unq(tok[0])
                size = int(re.search(r"\{(\d+)\}", args).group(1))
                flags = set(re.findall(r"\\\w+", next((t for t in tok[1:] if t.startswith("(")), "")))
                self.w("+ go ahead\r\n")
                data = self.rfile.read(size)
                self.rfile.readline()
                if n not in st.folders:
                    self.w(f"{tag} NO [TRYCREATE] no such mailbox\r\n")
                else:
                    u = st.add(n, data, flags)
                    self.w(f"{tag} OK [APPENDUID 1 {u}] done\r\n")
            elif cmd == "EXPUNGE":
                self._expunge(None)
                self.w(f"{tag} OK done\r\n")
            elif cmd == "CLOSE":
                self.w(f"{tag} OK done\r\n")
            elif cmd == "UID":
                sub, _, a2 = args.partition(" ")
                self.uid(tag, sub.upper(), a2)
            else:
                self.w(f"{tag} BAD unknown {cmd}\r\n")

    def _expunge(self, only):
        st: Store = self.server.store
        with st.lock:
            msgs = st.folders[self.sel]
            for i in range(len(msgs) - 1, -1, -1):
                m = msgs[i]
                if "\\Deleted" in m["flags"] and (only is None or m["uid"] in only):
                    del msgs[i]
                    self.w(f"* {i + 1} EXPUNGE\r\n")

    def uid(self, tag, sub, a2):
        st: Store = self.server.store
        if not self.sel:
            return self.w(f"{tag} BAD no mailbox selected\r\n")
        msgs = st.folders[self.sel]
        if sub == "SEARCH":
            self.w("* SEARCH " + " ".join(str(m["uid"]) for m in msgs) + f"\r\n{tag} OK done\r\n")
        elif sub == "FETCH":
            spec, _, items = a2.partition(" ")
            for m in _uidset(spec, msgs):
                seq = msgs.index(m) + 1
                out = [f"* {seq} FETCH (UID {m['uid']}".encode()]
                if "FLAGS" in items.split("BODY")[0]:
                    out.append(f" FLAGS ({' '.join(sorted(m['flags']))})".encode())
                if "RFC822.SIZE" in items:
                    out.append(f" RFC822.SIZE {len(m['raw'])}".encode())
                mh = re.search(r"BODY\.PEEK\[HEADER\.FIELDS \(([^)]*)\)\]", items)
                if mh:
                    data = _filter_headers(m["raw"], mh.group(1).split())
                    out.append(f" BODY[HEADER.FIELDS ({mh.group(1)})] {{{len(data)}}}\r\n".encode())
                    out.append(data)
                mt = re.search(r"BODY\.PEEK\[TEXT\]<0\.(\d+)>", items)
                if mt:
                    data = _split_headers(m["raw"])[1][: int(mt.group(1))]
                    out.append(f" BODY[TEXT]<0> {{{len(data)}}}\r\n".encode())
                    out.append(data)
                if "BODY.PEEK[]" in items:
                    out.append(f" BODY[] {{{len(m['raw'])}}}\r\n".encode())
                    out.append(m["raw"])
                out.append(b")\r\n")
                self.w(b"".join(out))
            self.w(f"{tag} OK done\r\n")
        elif sub == "STORE":
            spec, op, fl = a2.split(" ", 2)
            flags = set(re.findall(r"\\\w+", fl))
            for m in _uidset(spec, msgs):
                if op.startswith("+"):
                    m["flags"] |= flags
                else:
                    m["flags"] -= flags
                self.w(f"* {msgs.index(m) + 1} FETCH (UID {m['uid']} FLAGS ({' '.join(sorted(m['flags']))}))\r\n")
            self.w(f"{tag} OK done\r\n")
        elif sub == "COPY":
            spec, _, dest = a2.partition(" ")
            dest = re.sub(r"\\(.)", r"\1", dest[1:-1]) if dest.startswith('"') else dest
            if dest not in st.folders:
                return self.w(f"{tag} NO [TRYCREATE] no such mailbox\r\n")
            for m in _uidset(spec, msgs):
                st.add(dest, m["raw"], m["flags"] - {"\\Deleted"})
            self.w(f"{tag} OK done\r\n")
        elif sub == "EXPUNGE":
            self._expunge({m["uid"] for m in _uidset(a2, msgs)})
            self.w(f"{tag} OK done\r\n")
        else:
            self.w(f"{tag} BAD unknown UID {sub}\r\n")


class SmtpHandler(socketserver.StreamRequestHandler):
    def w(self, s):
        self.wfile.write(s.encode())
        self.wfile.flush()

    def handle(self):
        srv = self.server
        self.w("220 fake ESMTP\r\n")
        mail_from, rcpts, authed = None, [], False
        while True:
            line = self.rfile.readline()
            if not line:
                return
            s = line.decode("utf-8", "replace").rstrip("\r\n")
            u = s.upper()
            if u.startswith("EHLO") or u.startswith("HELO"):
                self.w("250-fake\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n")
            elif u.startswith("AUTH PLAIN"):
                try:
                    _, user, pw = base64.b64decode(s.split()[2]).split(b"\0")
                except Exception:
                    self.w("501 bad\r\n")
                    continue
                if user.decode() == srv.user and pw.decode() == srv.password:
                    authed = True
                    self.w("235 2.7.0 ok\r\n")
                else:
                    self.w("535 5.7.8 auth failed\r\n")
            elif u.startswith("MAIL FROM"):
                if not authed:
                    self.w("530 auth required\r\n")
                    continue
                mail_from, rcpts = re.search(r"<([^>]*)>", s).group(1), []
                self.w("250 ok\r\n")
            elif u.startswith("RCPT TO"):
                r = re.search(r"<([^>]*)>", s).group(1)
                if r in srv.bad_rcpts:
                    self.w("550 5.1.1 no such user\r\n")
                else:
                    rcpts.append(r)
                    self.w("250 ok\r\n")
            elif u == "DATA":
                self.w("354 go\r\n")
                buf = b""
                while True:
                    ln = self.rfile.readline()
                    if ln == b".\r\n" or not ln:
                        break
                    buf += ln[1:] if ln.startswith(b"..") else ln
                srv.received.append((mail_from, rcpts, buf))
                self.w("250 2.0.0 queued\r\n")
            elif u == "RSET":
                self.w("250 ok\r\n")
            elif u == "QUIT":
                self.w("221 bye\r\n")
                return
            else:
                self.w("502 unknown\r\n")


class _TCP(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_imap(store):
    s = _TCP(("127.0.0.1", 0), ImapHandler)
    s.store = store
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def start_smtp(user="northling", password="secret"):
    s = _TCP(("127.0.0.1", 0), SmtpHandler)
    s.user, s.password, s.received, s.bad_rcpts = user, password, [], set()
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s
