"""Безопасный рендер HTML-писем: белый список тегов/атрибутов + cid: → data: (без скриптов, форм, фреймов).

Это «второй рубеж»: основной — sandbox у iframe и CSP на ответе сервера (см. web.py).
"""
from __future__ import annotations

import base64
import html
import re
from html.parser import HTMLParser
from typing import Dict, List, Tuple

TAGS = {
    "a", "abbr", "b", "big", "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup", "dd", "del",
    "div", "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "ins", "li", "ol", "p",
    "pre", "s", "small", "span", "strike", "strong", "style", "sub", "sup", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "tt", "u", "ul",
}
VOID = {"br", "hr", "img", "col"}
# теги без закрывающей пары: их содержимое отбрасывать не нужно, достаточно пропустить сам тег
DROP_VOID = {"embed", "input", "source", "track", "base", "link", "meta", "param"}
DROP_CONTENT = {"script", "title", "iframe", "object", "embed", "template", "noscript", "head", "svg", "math",
                "form", "select", "textarea", "button", "audio", "video", "canvas", "applet", "frameset"}
ATTRS = {"href", "src", "alt", "title", "width", "height", "align", "valign", "bgcolor", "color", "border",
         "cellpadding", "cellspacing", "colspan", "rowspan", "style", "class", "dir", "lang", "face", "size",
         "nowrap", "start", "type"}
BAD_CSS = re.compile(r"@import|expression\s*\(|behaviou?r\s*:|-moz-binding|javascript:|vbscript:|url\s*\(", re.I)
SAFE_HREF = re.compile(r"^(https?:|mailto:|tel:)", re.I)
MAX_INLINE = 3 * 1024 * 1024


_CSS_ESC = re.compile(r"\\[0-9a-fA-F]{1,6}\s?|\\.", re.S)


def clean_css(css: str) -> str:
    css = _CSS_ESC.sub("", css)              # \75rl( и подобные обходы фильтра
    css = re.sub(r"@import[^;]*;?", "", css, flags=re.I)
    css = re.sub(r"expression\s*\(", "(", css, flags=re.I)
    return css.replace("</", "<\\/")


class _San(HTMLParser):
    def __init__(self, cids: Dict[str, Tuple[str, bytes]]) -> None:
        super().__init__(convert_charrefs=True)
        self.cids = cids
        self.out: List[str] = []
        self.skip = 0
        self.in_style = False

    def _src(self, v: str) -> str:
        v = (v or "").strip()
        if v.lower().startswith("cid:"):
            ctype, data = self.cids.get(v[4:].strip("<>"), ("", b""))
            if data and len(data) <= MAX_INLINE and ctype in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"):
                return f"data:{ctype};base64," + base64.b64encode(data).decode("ascii")
            return ""
        if v.lower().startswith("data:image/") and "svg" not in v[:30].lower():
            return v
        if re.match(r"^https?://", v, re.I):
            return v          # реальную загрузку по умолчанию режет CSP (img-src data:)
        return ""

    def handle_starttag(self, tag, attrs):
        if tag in DROP_VOID:
            return
        if tag in DROP_CONTENT:
            self.skip += 1
            return
        if self.skip or tag not in TAGS:
            return
        parts = [tag]
        for k, v in attrs:
            k = (k or "").lower()
            v = v or ""
            if k not in ATTRS:
                continue
            if k == "href":
                if tag != "a" or not SAFE_HREF.match(v.strip()):
                    continue
            elif k == "src":
                if tag != "img":
                    continue
                v = self._src(v)
                if not v:
                    continue
            elif k == "style":
                if BAD_CSS.search(v) or "\\" in v:
                    continue
            parts.append(f'{k}="{html.escape(v, quote=True)}"')
        if tag == "a":
            parts.append('target="_blank"')
            parts.append('rel="noopener noreferrer nofollow"')
        if tag == "style":
            self.in_style = True
        self.out.append("<" + " ".join(parts) + (" />" if tag in VOID else ">"))

    def handle_startendtag(self, tag, attrs):
        if tag in DROP_CONTENT or tag in DROP_VOID:
            return          # <iframe/> без содержимого: счётчик пропуска увеличивать нельзя, иначе пропадёт всё письмо
        self.handle_starttag(tag, attrs)
        if tag not in VOID and tag in TAGS and not self.skip:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in DROP_CONTENT:
            self.skip = max(self.skip - 1, 0)
            return
        if self.skip or tag not in TAGS or tag in VOID:
            return
        if tag == "style":
            self.in_style = False
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self.skip:
            return
        self.out.append(clean_css(data) if self.in_style else html.escape(data, quote=False))


WRAP = """<!doctype html><html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<base target="_blank"><style>html{background:#fff;color:#16161d}
body{margin:14px 16px;font:14px/1.5 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;overflow-wrap:anywhere}
img{max-width:100%;height:auto}table{max-width:100%}pre{white-space:pre-wrap}blockquote{margin:.6em 0;padding-left:.8em;border-left:3px solid #c9c4ee;color:#4a4a63}
a{color:#5b3fd6}</style></head><body>@@BODY@@</body></html>"""


def render(src: str, cids: Dict[str, Tuple[str, bytes]]) -> str:
    p = _San(cids)
    try:
        p.feed(src)
        p.close()
    except Exception:  # noqa: BLE001 — если разбор упал, показываем как обычный текст
        return WRAP.replace("@@BODY@@", "<pre>" + html.escape(re.sub(r"<[^>]+>", " ", src)) + "</pre>")
    return WRAP.replace("@@BODY@@", "".join(p.out))
