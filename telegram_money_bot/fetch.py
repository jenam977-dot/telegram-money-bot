from __future__ import annotations

import html
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

MAX_BYTES = 200_000
TIMEOUT = 6


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.parts = []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        t = data.strip()
        if not t:
            return
        if self._in_title:
            self.title = (self.title + " " + t).strip()
        else:
            self.parts.append(t)


def _host_is_public(host: str) -> bool:
    """SSRF guard: every resolved address must be a public IP."""
    if not host or host.lower() in ("localhost",):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return False
    return True


def validate_public_url(url: str) -> bool:
    p = urlparse(url)
    return p.scheme in ("http", "https") and _host_is_public(p.hostname or "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def fetch_page_text(url: str) -> tuple[str, str]:
    """Fetch (title, text) safely: SSRF guard per hop, timeout, size cap.

    Raises ValueError for blocked/non-text pages, OSError/URLError on
    network failure. Redirects are followed manually (max 3) so each
    hop is re-validated against the SSRF guard."""
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    for _ in range(4):
        if not validate_public_url(current):
            raise ValueError("blocked or non-public URL")
        req = urllib.request.Request(
            current, headers={"User-Agent": "ManasLinkAI/1.0 (+telegram bot)"})
        try:
            resp = opener.open(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                loc = exc.headers.get("Location", "")
                if not loc:
                    raise ValueError("redirect without location")
                current = urljoin(current, loc)
                continue
            raise
        with resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and not any(t in ctype for t in
                                 ("text/html", "text/plain", "application/xhtml")):
                raise ValueError("not a readable text page")
            raw = resp.read(MAX_BYTES + 1)[:MAX_BYTES]
        text = raw.decode("utf-8", "ignore")
        if "<" in text and ">" in text:
            parser = _Text()
            try:
                parser.feed(text)
            except Exception:
                pass
            body = " ".join(parser.parts)
            title = html.unescape(parser.title)
        else:
            body, title = text, ""
        body = re.sub(r"\s+", " ", html.unescape(body)).strip()
        return title[:200], body[:6000]
    raise ValueError("too many redirects")
