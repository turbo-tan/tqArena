"""Bounded public-web page fetches for chat attachments."""
from email.message import Message
from html.parser import HTMLParser
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlsplit, urlunsplit

from .redact import parse_ip

MAX_LINK_BYTES = 4 * 1024 * 1024
MAX_LINK_TEXT = 120_000
MAX_REDIRECTS = 4
TIMEOUT = 8


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.text = []
        self.skip = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"}:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "section"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"} and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"}:
            self.text.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.skip:
            self.text.append(data)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, hostname, address, port):
        super().__init__(hostname, port, timeout=TIMEOUT)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, hostname, address, port):
        super().__init__(hostname, port, timeout=TIMEOUT, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def _safe_target(url, allow_local=False):
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("Link must be a URL under 2048 characters")
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Use a public http or https link")
    if parsed.username or parsed.password:
        raise ValueError("Links containing credentials are not supported")
    scheme = parsed.scheme.lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    if port != (443 if scheme == "https" else 80) and not allow_local:
        raise ValueError("Only standard HTTP and HTTPS ports are supported")
    host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".lan")):
        raise ValueError("Private network links are not supported")
    literal = parse_ip(host)
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = list(dict.fromkeys(
                str(ip) for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                if (ip := parse_ip(result[4][0])) is not None
            ))
        except OSError as exc:
            raise ValueError("Could not resolve the link host") from exc
    if not addresses:
        raise ValueError("Could not resolve the link host")
    parsed_addresses = [ipaddress.ip_address(address) for address in addresses]
    if allow_local:
        if any(not address.is_loopback for address in parsed_addresses):
            raise ValueError("The test link exception is limited to loopback hosts")
    elif any(not address.is_global for address in parsed_addresses):
        raise ValueError("Private network links are not supported")
    path = parsed.path or "/"
    default_port = 443 if scheme == "https" else 80
    authority = host if port == default_port else f"{host}:{port}"
    target = urlunsplit((scheme, authority, path, parsed.query, ""))
    return target, host, port, addresses[0], scheme


def _read_body(response):
    length = response.getheader("Content-Length")
    if length:
        try:
            if int(length) > MAX_LINK_BYTES:
                raise ValueError("Link content exceeds the 4 MiB limit")
        except ValueError as exc:
            if "exceeds" in str(exc):
                raise
            raise ValueError("Invalid content length") from exc
    body = bytearray()
    while True:
        chunk = response.read(min(65536, MAX_LINK_BYTES + 1 - len(body)))
        if not chunk:
            return bytes(body)
        body.extend(chunk)
        if len(body) > MAX_LINK_BYTES:
            raise ValueError("Link content exceeds the 4 MiB limit")


def fetch_public_link(url, *, allow_local=False):
    current = url.strip()
    for redirect in range(MAX_REDIRECTS + 1):
        target, hostname, port, address, scheme = _safe_target(current, allow_local=allow_local)
        parsed = urlsplit(target)
        connection_type = _PinnedHTTPS if scheme == "https" else _PinnedHTTP
        connection = connection_type(hostname, address, port)
        try:
            connection.request("GET", urlunsplit(("", "", parsed.path or "/", parsed.query, "")), headers={
                "Host": parsed.netloc,
                "User-Agent": "TQArena-link-reader/1.0",
                "Accept": "text/html, text/plain, application/pdf",
                "Accept-Encoding": "identity",
                "Connection": "close",
            })
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location or redirect >= MAX_REDIRECTS:
                    raise ValueError("Link redirected too many times")
                current = urljoin(target, location)
                continue
            if response.status != 200:
                raise ValueError(f"Link returned HTTP {response.status}")
            content_type = Message()
            content_type["content-type"] = response.getheader("Content-Type", "application/octet-stream")
            mime = content_type.get_content_type().lower()
            if mime not in {"text/html", "application/xhtml+xml", "text/plain", "application/pdf"}:
                raise ValueError("Link must contain an HTML page, plain text or PDF")
            return target, mime, _read_body(response), content_type.get_content_charset()
        finally:
            connection.close()
    raise ValueError("Link redirected too many times")


def page_text(data, charset=None):
    try:
        html = data.decode(charset or "utf-8", errors="replace")
    except LookupError:
        html = data.decode("utf-8", errors="replace")
    parser = PageText()
    parser.feed(html)
    title = " ".join(" ".join(parser.title).split())[:200]
    text = "\n".join(" ".join(line.split()) for line in "".join(parser.text).splitlines() if line.strip())
    if not text:
        raise ValueError("Link has no readable page text")
    if len(text) > MAX_LINK_TEXT:
        text = text[:MAX_LINK_TEXT] + "\n[Page text truncated]"
    return title, text
